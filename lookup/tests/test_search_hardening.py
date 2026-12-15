#!/usr/bin/env python3
"""Regression tests for the lookup 2.8.0 review fixes.

Covers: keyed Keenable paid-usage breaker, quota probes not cooling down search hosts, JSON status
contract on malformed responses, pre-network argument rejection, multi batch deadline, archive
overwrite / pointer hardening, shared redirect rules, and the optional curl_cffi transport logic.
"""

from __future__ import annotations

from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import importlib.util
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import time
import types
import unittest
from unittest.mock import patch
import urllib.error

SCRIPTS_DIR = Path(__file__).resolve().parents[1] / "scripts"
WEB_SEARCH_SCRIPT = SCRIPTS_DIR / "web-search.py"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import search_ratelimit as RL  # noqa: E402
import search_results as SR  # noqa: E402


def _load_web_search():
    spec = importlib.util.spec_from_file_location("lookup_web_search_hardening_test", WEB_SEARCH_SCRIPT)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


WS = _load_web_search()

KEENABLE_ROWS = [{"title": "SQLite WAL", "url": "https://sqlite.org/wal.html", "snippet": "wal"}]


class _Handler(BaseHTTPRequestHandler):
    last_headers: dict[str, str] = {}

    def log_message(self, fmt, *args):
        return

    def _json(self, status: int, payload: dict) -> None:
        data = json.dumps(payload).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def _route(self) -> None:
        length = int(self.headers.get("Content-Length", "0") or 0)
        if length:
            self.rfile.read(length)
        type(self).last_headers = {k.lower(): v for k, v in self.headers.items()}
        port = self.server.server_address[1]
        if self.path == "/keenable/paid":
            self._json(200, {
                "results": KEENABLE_ROWS,
                "usage": {"sku": "search.pro", "amount": 1, "credits": 1, "paid": True, "credits_remaining": 10},
            })
        elif self.path == "/keenable/free":
            self._json(200, {
                "results": KEENABLE_ROWS,
                "usage": {"sku": "search.pro", "amount": 1, "credits": 1, "paid": False, "credits_remaining": 99},
            })
        elif self.path == "/keenable/html":
            body = b"<html><title>blocked by waf</title></html>"
            self.send_response(200)
            self.send_header("Content-Type", "text/html")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
        elif self.path == "/usage":
            self.send_response(429)
            self.send_header("Content-Length", "0")
            self.end_headers()
        elif self.path == "/search":
            self._json(200, {"ok": True})
        elif self.path == "/redirect-cross":
            self.send_response(302)
            self.send_header("Location", f"http://localhost:{port}/echo")
            self.send_header("Content-Length", "0")
            self.end_headers()
        elif self.path == "/redirect-cred":
            self.send_response(302)
            self.send_header("Location", f"http://user:pw@127.0.0.1:{port}/echo")
            self.send_header("Content-Length", "0")
            self.end_headers()
        elif self.path == "/echo":
            self._json(200, {"authorization": self.headers.get("Authorization")})
        else:
            self.send_response(404)
            self.send_header("Content-Length", "0")
            self.end_headers()

    do_GET = _route
    do_POST = _route


def _clean_env(tmp: str, **extra: str) -> dict[str, str]:
    env = {
        k: v
        for k, v in os.environ.items()
        if not k.startswith(("LOOKUP_", "KEENABLE_", "EXA_", "TAVILY_", "ANYSEARCH_", "TENCENT_", "DOUBAO_", "AGY_REAL_HOME", "XDG_"))
    }
    env.update({"LOOKUP_STATE_DIR": tmp, "LOOKUP_CONFIG_DIR": tmp, **extra})
    return env


class SearchHardeningTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
        cls.port = cls.server.server_address[1]
        cls.base = f"http://127.0.0.1:{cls.port}"
        threading.Thread(target=cls.server.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()

    def _run_cli(self, args: list[str], env: dict[str, str]) -> tuple[int, str, str]:
        proc = subprocess.run(
            [sys.executable, str(WEB_SEARCH_SCRIPT), *args],
            capture_output=True, text=True, env=env, timeout=30, check=False,
        )
        return proc.returncode, proc.stdout, proc.stderr

    @staticmethod
    def _status(stderr: str) -> dict:
        return json.loads(stderr.strip().splitlines()[-1])

    # P1-1 ------------------------------------------------------------------
    def test_keyed_keenable_policy_is_monthly_free_allowance(self):
        policy = WS.PROVIDER_POLICIES["keenable"]
        self.assertEqual(policy.period, "utc_month")
        self.assertEqual(policy.official_allowance, 100_000)
        self.assertGreaterEqual(policy.min_reserve, 1000)
        # Keyless public endpoint is free and keeps its own hourly local cap.
        self.assertEqual(WS.PROVIDER_POLICIES["keenable_public"].period, "utc_hour")

    def test_keyed_keenable_paid_usage_trips_permanent_breaker(self):
        with tempfile.TemporaryDirectory() as tmp:
            env = _clean_env(tmp, KEENABLE_API_KEY="kn_synthetic_test_key")
            rc_free, _, err_free = self._run_cli(
                ["keenable", "sqlite wal", "--endpoint", f"{self.base}/keenable/free", "--format", "json"], env)
            self.assertEqual(rc_free, 0, err_free)
            self.assertNotIn("paid_usage_detected", self._status(err_free))

            rc_paid, out_paid, err_paid = self._run_cli(
                ["keenable", "sqlite wal", "--endpoint", f"{self.base}/keenable/paid", "--format", "json"], env)
            self.assertEqual(rc_paid, 0, err_paid)
            st_paid = self._status(err_paid)
            self.assertTrue(st_paid["paid_usage_detected"])
            self.assertIn("permanent breaker", st_paid["warning"])
            self.assertEqual(len(json.loads(out_paid)["results"]), 1)  # already paid for: results kept

            # Any later keyed call is refused before reaching the network, even a "free" one.
            rc_next, _, err_next = self._run_cli(
                ["keenable", "sqlite wal", "--endpoint", f"{self.base}/keenable/free"], env)
            self.assertEqual(rc_next, 1)
            st_next = self._status(err_next)
            self.assertTrue(st_next["error"]["guard_blocked"])
            self.assertIn("paid_usage_detected", st_next["error"]["message"])

            # Keyless mode is a separate ledger and stays usable.
            rc_pub, _, err_pub = self._run_cli(
                ["keenable", "sqlite wal", "--no-key", "--endpoint", f"{self.base}/keenable/free"], env)
            self.assertEqual(rc_pub, 0, err_pub)

            # Manual re-enable clears the permanent breaker.
            rc_en, _, _ = self._run_cli(["guard", "enable", "keenable"], env)
            self.assertEqual(rc_en, 0)
            rc_after, _, err_after = self._run_cli(
                ["keenable", "sqlite wal", "--endpoint", f"{self.base}/keenable/free"], env)
            self.assertEqual(rc_after, 0, err_after)

    # P1-2 ------------------------------------------------------------------
    def test_tavily_usage_probe_429_does_not_cool_down_search_host(self):
        with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ, {"LOOKUP_STATE_DIR": tmp}):
            probe = WS._probe_tavily("tvly-synthetic", f"{self.base}/usage", 5)
            self.assertTrue(probe.rate_limited)
            self.assertEqual(RL.HostRateLimiter().inspect_active_cooldowns(), [])
            data, _ = WS.post_json(f"{self.base}/search", {}, {}, 5)
            self.assertEqual(data, {"ok": True})

            # Search traffic itself still records 429 cooldowns.
            with self.assertRaises(urllib.error.HTTPError):
                WS.get_json(f"{self.base}/usage", {}, 5)
            active = RL.HostRateLimiter().inspect_active_cooldowns()
            self.assertEqual([row["host"] for row in active], ["127.0.0.1"])

    # P1-3 ------------------------------------------------------------------
    def test_malformed_response_emits_exactly_one_json_status(self):
        with tempfile.TemporaryDirectory() as tmp:
            rc, out, err = self._run_cli(
                ["keenable", "sqlite wal", "--no-key", "--endpoint", f"{self.base}/keenable/html"], _clean_env(tmp))
            self.assertEqual(rc, 1)
            self.assertEqual(out, "")
            self.assertNotIn("Traceback", err)
            lines = err.strip().splitlines()
            self.assertEqual(len(lines), 1, err)
            status = json.loads(lines[0])
            self.assertEqual(status["status"], "error")
            self.assertEqual(status["error"]["code"], "INVALID_JSON")

    def test_invalid_arguments_rejected_before_network(self):
        with tempfile.TemporaryDirectory() as tmp:
            env = _clean_env(tmp)
            rc_lang, _, err_lang = self._run_cli(["wikipedia", "SQLite", "--lang", "en.evil"], env)
            self.assertEqual(rc_lang, 2)
            self.assertIn("--lang", err_lang)

            existing = Path(tmp) / "keep.json"
            existing.write_text("{\"keep\": true}", encoding="utf-8")
            rc_arc, _, err_arc = self._run_cli(
                ["multi", "q", "--providers", "wikipedia", "--archive-file", str(existing)], env)
            self.assertEqual(rc_arc, 2)
            self.assertIn("refusing to overwrite", err_arc)
            self.assertEqual(existing.read_text(encoding="utf-8"), "{\"keep\": true}")

    # P2-1 ------------------------------------------------------------------
    def test_multi_returns_at_batch_deadline_and_cancels_unstarted_channels(self):
        started: list[str] = []

        def slow(args, guard):
            started.append("ddg")
            time.sleep(2.5)
            return ([], {}, "anonymous", "none")

        def never(args, guard):
            started.append("bing")
            return ([{"title": "x", "url": "https://example.com/x", "snippet": ""}], {}, "anonymous", "none")

        with tempfile.TemporaryDirectory() as tmp, \
                patch.dict(os.environ, {"LOOKUP_STATE_DIR": tmp, "LOOKUP_CONFIG_DIR": tmp}), \
                patch.dict(WS.SEARCH_DISPATCH, {"ddg": slow, "bing": never}):
            out_buf, err_buf = io.StringIO(), io.StringIO()
            t0 = time.monotonic()
            with patch.object(sys, "stdout", out_buf), patch.object(sys, "stderr", err_buf):
                rc = WS.main(["multi", "q", "--providers", "ddg,bing", "--max-workers", "1",
                              "--timeout", "1", "--no-archive", "--format", "json"])
            elapsed = time.monotonic() - t0
        self.assertLess(elapsed, 1.8)
        self.assertEqual(rc, 1)
        by_prov = {c["provider"]: c for c in self._status(err_buf.getvalue())["channels"]}
        self.assertEqual(by_prov["ddg"]["error"]["code"], "TIMEOUT")
        self.assertIn("quota still settles", by_prov["ddg"]["error"]["message"])
        self.assertEqual(by_prov["bing"]["error"]["code"], "TIMEOUT")
        self.assertIn("not started", by_prov["bing"]["error"]["message"])
        self.assertEqual(started, ["ddg"])

    def test_multi_channel_args_carry_shared_deadline(self):
        deadline = RL.SearchDeadline(5)
        ns = WS._build_channel_args("ddg", WS.parse_args(["multi", "q"]), 5, deadline)
        self.assertIs(ns.deadline, deadline)

    # P2-6 ------------------------------------------------------------------
    def test_archive_refuses_overwrite_and_read_ignores_non_archive_pointer(self):
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / "a.json"
            envelope = {"service": "multi", "query": "q", "results": [{"id": 1, "title": "t", "url": "https://e.com", "snippet": "full"}]}
            SR.archive_search_result(envelope, archive_path=target)
            with self.assertRaises(FileExistsError):
                SR.archive_search_result(envelope, archive_path=target)

            # A JSON file that is not a self-stamped lookup archive must not be followed.
            foreign = Path(tmp) / "foreign.json"
            foreign.write_text(json.dumps({"results": [{"id": 1, "title": "foreign", "url": "https://x.com"}]}), encoding="utf-8")
            compact = Path(tmp) / "compact.json"
            compact.write_text(json.dumps({
                "archive_file": str(foreign),
                "results": [{"id": 1, "title": "compact", "url": "https://e.com"}],
            }), encoding="utf-8")
            out = SR.read_archived_items(compact, [1])
            self.assertEqual(out["results"][0]["title"], "compact")
            self.assertEqual(out["archive_file"], str(compact.resolve()))

            # A genuine archive pointer is still followed.
            compact.write_text(json.dumps({"archive_file": str(target), "results": []}), encoding="utf-8")
            self.assertEqual(SR.read_archived_items(compact, [1])["results"][0]["snippet"], "full")

    # P2-5 ------------------------------------------------------------------
    def test_shared_redirect_rules(self):
        self.assertEqual(RL.redirect_violation("https://a.com/x", "http://a.com/y")[0], "REDIRECT_DOWNGRADE")
        self.assertEqual(RL.redirect_violation("http://a.com/x", "http://u:p@a.com/y")[0], "REDIRECT_REJECTED")
        self.assertEqual(RL.redirect_violation("http://a.com/x", "ftp://a.com/y")[0], "REDIRECT_REJECTED")
        self.assertIsNone(RL.redirect_violation("http://a.com/x", "https://b.com/y"))

        with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ, {"LOOKUP_STATE_DIR": tmp}):
            data, _ = WS.get_json(f"{self.base}/redirect-cross", {"Authorization": "Bearer synthetic"}, 5)
            self.assertIsNone(data["authorization"])  # stripped on cross-origin hop
            with self.assertRaises(WS.SearchError) as ctx:
                WS.get_json(f"{self.base}/redirect-cred", {}, 5)
            self.assertEqual(ctx.exception.code, "REDIRECT_REJECTED")

    # P2-4 ------------------------------------------------------------------
    def test_curl_cffi_transport_enforces_redirect_and_size_rules(self):
        calls: list[dict] = []
        script: list = []

        class FakeResp:
            def __init__(self, status, headers=None, chunks=()):
                self.status_code = status
                self.headers = headers or {}
                self._chunks = list(chunks)
                self.encoding = "utf-8"
                self.closed = False

            def iter_content(self):
                yield from self._chunks

            def close(self):
                self.closed = True

        class FakeSession:
            def __init__(self, impersonate=None):
                pass

            def __enter__(self):
                return self

            def __exit__(self, *exc):
                return False

            def request(self, method, url, **kw):
                calls.append({"method": method, "url": url, **kw})
                item = script.pop(0)
                if isinstance(item, BaseException):
                    raise item
                return item

        curl_err = type("RequestsError", (Exception,), {"__module__": "curl_cffi.requests.exceptions"})
        fake_requests = types.SimpleNamespace(Session=FakeSession)
        fake_pkg = types.ModuleType("curl_cffi")
        fake_pkg.requests = fake_requests

        def run(url="https://a.com/s", method="GET", headers=None, max_bytes=100):
            return RL._try_curl_cffi_request(
                method, url, headers=headers or {}, body=None,
                deadline=RL.SearchDeadline(5), max_bytes=max_bytes,
            )

        with patch.dict(sys.modules, {"curl_cffi": fake_pkg, "curl_cffi.requests": fake_requests}):
            # Downgrade redirect is refused.
            script[:] = [FakeResp(302, {"Location": "http://a.com/plain"})]
            with self.assertRaises(urllib.error.URLError):
                run()

            # Cross-origin hop strips auth; POST->GET on 302; Accept-Encoding never forwarded.
            calls.clear()
            script[:] = [FakeResp(302, {"Location": "https://b.com/next"}), FakeResp(200, {}, [b"ok"])]
            resp = run(method="POST", headers={"X-API-Key": "k", "Accept-Encoding": "gzip", "Accept": "*/*"})
            self.assertEqual(resp.body, b"ok")
            self.assertEqual(resp.url, "https://b.com/next")
            self.assertEqual(resp.transport, "curl_cffi")
            self.assertNotIn("Accept-Encoding", calls[0]["headers"])
            self.assertIn("X-API-Key", calls[0]["headers"])
            self.assertNotIn("X-API-Key", calls[1]["headers"])
            self.assertEqual(calls[1]["method"], "GET")
            self.assertTrue(all(c["allow_redirects"] is False and c["stream"] is True for c in calls))

            # Oversized streamed body is cut off.
            script[:] = [FakeResp(200, {}, [b"x" * 60, b"x" * 60])]
            with self.assertRaises(ValueError):
                run(max_bytes=100)

            # Redirect loops are bounded.
            script[:] = [FakeResp(302, {"Location": "https://a.com/s"}) for _ in range(RL.MAX_REDIRECTS + 1)]
            with self.assertRaises(urllib.error.URLError):
                run()

            # curl_cffi's own exceptions are mapped onto URLError.
            script[:] = [curl_err("connection reset")]
            with self.assertRaises(urllib.error.URLError):
                run()


if __name__ == "__main__":
    unittest.main()
