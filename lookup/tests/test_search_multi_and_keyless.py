#!/usr/bin/env python3
"""Integration tests for keyless channels, multi concurrent search, and archive readback in web-search.py."""

from __future__ import annotations

import base64
from http.server import BaseHTTPRequestHandler, HTTPServer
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
import unittest
from unittest.mock import patch
from urllib.parse import quote

SCRIPTS_DIR = Path(__file__).resolve().parents[1] / "scripts"
WEB_SEARCH_SCRIPT = SCRIPTS_DIR / "web-search.py"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))


def _load_web_search():
    spec = importlib.util.spec_from_file_location("lookup_web_search_multi_test", WEB_SEARCH_SCRIPT)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


WS = _load_web_search()


class _KeylessFixtureHandler(BaseHTTPRequestHandler):
    last_headers = {}
    last_body = {}

    def log_message(self, fmt, *args):
        return

    def do_POST(self):
        length = int(self.headers.get("Content-Length", "0"))
        raw = self.rfile.read(length) if length else b"{}"
        type(self).last_headers = {k.lower(): v for k, v in self.headers.items()}
        type(self).last_body = json.loads(raw.decode("utf-8"))
        if self.path == "/keenable/public" or self.path == "/keenable/keyed":
            payload = {
                "results": [
                    {
                        "title": "SQLite WAL Guide",
                        "url": "https://sqlite.org/wal.html?utm_source=keenable",
                        "snippet": "Short keenable summary",
                        "published_at": "2026-06-01",
                    },
                    {
                        "title": "Keenable Exclusive",
                        "url": "https://example.org/keenable-only",
                        "snippet": "Full detailed body from keenable " + ("x" * 300),
                    },
                ]
            }
            data = json.dumps(payload).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)
        elif self.path == "/keenable/429":
            self.send_response(429)
            self.send_header("Retry-After", "90")
            self.end_headers()
            self.wfile.write(b"rate limited")
        else:
            self.send_response(404)
            self.end_headers()

    def do_GET(self):
        type(self).last_headers = {k.lower(): v for k, v in self.headers.items()}
        if self.path.startswith("/ddg"):
            target_wal = quote("https://www.sqlite.org/wal.html", safe="")
            target_py = quote("https://docs.python.org/3/library/sqlite3.html", safe="")
            body = f"""
            <html><head><title>DDG</title></head><body>
              <div class="result result--ad">
                <a class="result__a" href="//duckduckgo.com/l/?uddg=https%3A%2F%2Fad.example.com">Ad Result</a>
              </div>
              <div class="result results_links">
                <a class="result__a" href="//duckduckgo.com/l/?uddg={target_wal}">SQLite WAL Guide</a>
                <a class="result__snippet">Much longer DuckDuckGo snippet about Write-Ahead Logging concurrency.</a>
              </div>
              <div class="result results_links">
                <a class="result__a" href="//duckduckgo.com/l/?uddg={target_py}">Python sqlite3 Docs</a>
                <a class="result__snippet">Official Python stdlib sqlite3 module reference.</a>
              </div>
            </body></html>
            """.encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
        elif self.path.startswith("/bing"):
            b64 = base64.urlsafe_b64encode(b"https://sqlite.org/wal.html?spm=123").decode("ascii").rstrip("=")
            body = f"""
            <html><head><title>Bing</title></head><body>
              <ol id="b_results">
                <li class="b_algo">
                  <h2><a href="https://cn.bing.com/ck/a?u=a1{b64}">SQLite WAL on Bing</a></h2>
                  <div class="b_caption"><p>Bing caption for SQLite WAL.</p></div>
                </li>
              </ol>
            </body></html>
            """.encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
        elif self.path.startswith("/wiki"):
            payload = {
                "query": {
                    "search": [
                        {
                            "title": "SQLite",
                            "snippet": "<span class='searchmatch'>SQLite</span> is a database engine.",
                            "timestamp": "2026-05-01T00:00:00Z",
                        }
                    ]
                }
            }
            data = json.dumps(payload).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)
        else:
            self.send_response(404)
            self.end_headers()


class SearchMultiAndKeylessTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = HTTPServer(("127.0.0.1", 0), _KeylessFixtureHandler)
        cls.port = cls.server.server_address[1]
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()

    def _run_cli(self, args: list[str], env_extra: dict[str, str] | None = None) -> tuple[int, str, dict]:
        env = {
            k: v
            for k, v in os.environ.items()
            if not k.startswith(("LOOKUP_", "KEENABLE_", "EXA_", "TAVILY_", "ANYSEARCH_", "TENCENT_", "DOUBAO_", "AGY_REAL_HOME", "XDG_"))
        }
        if env_extra:
            env.update(env_extra)
        proc = subprocess.run(
            [sys.executable, str(WEB_SEARCH_SCRIPT), *args],
            capture_output=True,
            text=True,
            env=env,
            timeout=20,
            check=False,
        )
        status = {}
        for line in reversed(proc.stderr.splitlines()):
            try:
                status = json.loads(line)
                break
            except ValueError:
                continue
        return proc.returncode, proc.stdout, status

    def test_keenable_public_keyed_and_429_cooldown_no_charge(self):
        with tempfile.TemporaryDirectory() as tmp:
            env = {"LOOKUP_STATE_DIR": tmp, "LOOKUP_CONFIG_DIR": tmp}
            rc, out, st = self._run_cli(
                [
                    "keenable",
                    "sqlite wal",
                    "--endpoint", f"http://127.0.0.1:{self.port}/keenable/public",
                    "--site", "sqlite.org",
                    "--objective", "Find WAL concurrency docs",
                    "--format", "json",
                ],
                env,
            )
            self.assertEqual(rc, 0, st)
            self.assertEqual(st["status"], "ok")
            self.assertEqual(st["auth_mode"], "anonymous")
            self.assertEqual(st["quota_used"], 1)
            self.assertEqual(_KeylessFixtureHandler.last_headers.get("x-keenable-title"), "lookup-web-search")
            self.assertEqual(_KeylessFixtureHandler.last_body.get("site"), "sqlite.org")
            data = json.loads(out)
            self.assertEqual(len(data["results"]), 2)
            # URL normalized (utm_source stripped)
            self.assertEqual(data["results"][0]["url"], "https://sqlite.org/wal.html")

            # 429 must trigger cooldown and NOT increment quota_used!
            rc429, _, st429 = self._run_cli(
                [
                    "keenable",
                    "sqlite wal",
                    "--endpoint", f"http://127.0.0.1:{self.port}/keenable/429",
                ],
                env,
            )
            self.assertEqual(rc429, 1)
            self.assertEqual(st429["error"]["code"], "RATE_LIMITED")

            # Cooldown status reports 127.0.0.1; clear resets it.
            rc_cd, out_cd, _ = self._run_cli(["cooldown", "status"], env)
            self.assertEqual(rc_cd, 0)
            self.assertEqual(json.loads(out_cd)["active_cooldowns"][0]["host"], "127.0.0.1")

            rc_clr, out_clr, _ = self._run_cli(["cooldown", "clear", "127.0.0.1"], env)
            self.assertEqual(rc_clr, 0)
            self.assertEqual(json.loads(out_clr)["cleared_hosts"], 1)

            # Verify quota_used stayed 1 (no_charge on 429)
            rc_q, out_q, _ = self._run_cli(["quota", "keenable", "--no-probe"], env)
            self.assertEqual(rc_q, 0)
            self.assertEqual(json.loads(out_q)["used"], 1)

            # Keyed mode sends X-API-Key
            rc_k, _, st_k = self._run_cli(
                [
                    "keenable",
                    "sqlite wal",
                    "--endpoint", f"http://127.0.0.1:{self.port}/keenable/keyed",
                ],
                {**env, "KEENABLE_API_KEY": "kn_test_key_123"},
            )
            self.assertEqual(rc_k, 0, st_k)
            self.assertEqual(st_k["auth_mode"], "api_key")
            self.assertEqual(_KeylessFixtureHandler.last_headers.get("x-api-key"), "kn_test_key_123")

    def test_ddg_bing_wikipedia_parsers_and_cli(self):
        with tempfile.TemporaryDirectory() as tmp:
            env = {"LOOKUP_STATE_DIR": tmp, "LOOKUP_CONFIG_DIR": tmp}
            rc_ddg, out_ddg, st_ddg = self._run_cli(
                ["ddg", "sqlite wal", "--endpoint", f"http://127.0.0.1:{self.port}/ddg", "--format", "json"],
                env,
            )
            self.assertEqual(rc_ddg, 0, st_ddg)
            ddg_rows = json.loads(out_ddg)["results"]
            self.assertEqual(len(ddg_rows), 2)
            # Ad skipped, uddg unwrapped
            self.assertEqual(ddg_rows[0]["url"], "https://sqlite.org/wal.html")

            rc_bing, out_bing, st_bing = self._run_cli(
                ["bing", "sqlite wal", "--endpoint", f"http://127.0.0.1:{self.port}/bing", "--format", "json"],
                env,
            )
            self.assertEqual(rc_bing, 0, st_bing)
            bing_rows = json.loads(out_bing)["results"]
            self.assertEqual(bing_rows[0]["url"], "https://sqlite.org/wal.html")

            rc_wiki, out_wiki, st_wiki = self._run_cli(
                ["wikipedia", "SQLite", "--lang", "en", "--endpoint", f"http://127.0.0.1:{self.port}/wiki", "--format", "json"],
                env,
            )
            self.assertEqual(rc_wiki, 0, st_wiki)
            wiki_rows = json.loads(out_wiki)["results"]
            self.assertEqual(wiki_rows[0]["title"], "SQLite")
            self.assertIn("lookup-web-search", _KeylessFixtureHandler.last_headers.get("user-agent", ""))
            self.assertEqual(wiki_rows[0]["snippet"], "SQLite is a database engine.")

    def test_multi_concurrent_dedup_partial_failure_archive_and_readback(self):
        with tempfile.TemporaryDirectory() as tmp:
            env_patch = {"LOOKUP_STATE_DIR": tmp, "LOOKUP_CONFIG_DIR": tmp}

            def fake_keenable(args, guard):
                time.sleep(0.12)
                return (
                    [
                        {"title": "SQLite WAL", "url": "https://sqlite.org/wal.html?utm_source=a", "snippet": "Short"},
                        {"title": "Long Entry", "url": "https://example.org/long", "snippet": "Detail " * 60},
                    ],
                    {"transport": "stdlib"},
                    "anonymous",
                    "none",
                )

            def fake_ddg(args, guard):
                time.sleep(0.12)
                return (
                    [
                        {"title": "SQLite WAL", "url": "https://www.sqlite.org/wal.html", "snippet": "Longer merged snippet from DDG"},
                    ],
                    {"transport": "stdlib"},
                    "anonymous",
                    "none",
                )

            def fake_bing_fail(args, guard):
                raise WS.HostBlockedError("CAPTCHA_BLOCKED", "cn.bing.com", "captcha challenge", remaining_s=900.0, reason="captcha")

            with patch.dict(os.environ, env_patch, clear=False), \
                 patch.dict(WS.SEARCH_DISPATCH, {"keenable": fake_keenable, "ddg": fake_ddg, "bing": fake_bing_fail}):
                out_buf, err_buf = io.StringIO(), io.StringIO()
                t0 = time.monotonic()
                with patch.object(sys, "stdout", out_buf), patch.object(sys, "stderr", err_buf):
                    rc = WS.main([
                        "multi", "sqlite wal",
                        "--providers", "keenable,ddg,bing",
                        "--view", "compact",
                        "--content", "preview",
                        "--preview-chars", "80",
                        "--format", "json",
                    ])
                elapsed = time.monotonic() - t0
                self.assertEqual(rc, 0)
                # Both 0.12s tasks ran concurrently -> well under 0.24s + overhead
                self.assertLess(elapsed, 0.23)

                payload = json.loads(out_buf.getvalue())
                status = json.loads(err_buf.getvalue().strip().splitlines()[-1])

                # Partial because bing hit CAPTCHA, while keenable + ddg succeeded
                self.assertEqual(status["status"], "partial")
                self.assertEqual(status["dedup_removed"], 1)
                self.assertNotIn("channel_results", payload)
                self.assertEqual(len(payload["results"]), 2)
                self.assertEqual(payload["results"][0]["snippet"], "Longer merged snippet from DDG")
                self.assertEqual(len(payload["results"][0]["sources"]), 2)
                self.assertTrue(payload["results"][1]["snippet_truncated"])
                archive_file = payload["archive_file"]
                self.assertTrue(Path(archive_file).is_file())

                # Zero-cost readback returns FULL unclipped snippet for ID 2
                read_out, read_err = io.StringIO(), io.StringIO()
                with patch.object(sys, "stdout", read_out), patch.object(sys, "stderr", read_err):
                    rc_read = WS.main(["read", "--from-file", archive_file, "--ids", "2", "--format", "json"])
                self.assertEqual(rc_read, 0)
                read_data = json.loads(read_out.getvalue())
                read_status = json.loads(read_err.getvalue().strip().splitlines()[-1])
                self.assertEqual(read_status["network_calls"], 0)
                self.assertEqual(read_data["results"][0]["snippet"], ("Detail " * 60).strip())

    def test_multi_group_global_skips_unconfigured_keyed_providers(self):
        with tempfile.TemporaryDirectory() as tmp:
            clean_env = {
                "PATH": os.environ.get("PATH", ""),
                "HOME": tmp,
                "XDG_CONFIG_HOME": tmp,
                "LOOKUP_STATE_DIR": tmp,
                "LOOKUP_CONFIG_DIR": tmp,
            }

            def fake_keyless(args, guard):
                return ([{"title": "OK", "url": "https://example.com/ok", "snippet": "ok"}], {}, "anonymous", "none")

            with patch.dict(os.environ, clean_env, clear=True), \
                 patch.dict(WS.SEARCH_DISPATCH, {"keenable": fake_keyless, "ddg": fake_keyless}):
                out_buf, err_buf = io.StringIO(), io.StringIO()
                with patch.object(sys, "stdout", out_buf), patch.object(sys, "stderr", err_buf):
                    rc = WS.main(["multi", "test query", "--group", "global", "--format", "json"])
                self.assertEqual(rc, 0)
                payload = json.loads(out_buf.getvalue())
                by_prov = {c["provider"]: c for c in payload["channels"]}
                self.assertEqual(by_prov["exa"]["status"], "skipped")
                self.assertEqual(by_prov["tavily"]["status"], "skipped")
                self.assertEqual(by_prov["keenable"]["status"], "ok")
                self.assertEqual(by_prov["ddg"]["status"], "ok")


if __name__ == "__main__":
    unittest.main()
