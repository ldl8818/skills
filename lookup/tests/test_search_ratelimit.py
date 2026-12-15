#!/usr/bin/env python3
"""Unit tests for lookup/scripts/search_ratelimit.py."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from email.utils import format_datetime
from http.server import BaseHTTPRequestHandler, HTTPServer
import os
from pathlib import Path
import sys
import tempfile
import threading
import time
import unittest

SCRIPTS_DIR = Path(__file__).resolve().parents[1] / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import search_ratelimit as RL  # noqa: E402


class _MockHandler(BaseHTTPRequestHandler):
    hits = 0

    def log_message(self, fmt, *args):
        return

    def do_GET(self):
        type(self).hits += 1
        if self.path == "/ok":
            body = b"<html><head><title>Normal Page</title></head><body>Hello world</body></html>"
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
        elif self.path == "/rate-limit":
            body = b"Too Many Requests"
            self.send_response(429)
            self.send_header("Retry-After", "120")
            self.send_header("Content-Type", "text/plain")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
        elif self.path == "/captcha-page":
            body = "<html><head><title>百度安全验证</title></head><body><form id='challenge-form'></form></body></html>".encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
        elif self.path == "/redirect-captcha":
            self.send_response(302)
            self.send_header("Location", "/captcha/?m=1")
            self.end_headers()
        elif self.path.startswith("/captcha/"):
            body = b"<html><head><title>Verify</title></head><body>captcha</body></html>"
            self.send_response(200)
            self.send_header("Content-Type", "text/html")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
        else:
            self.send_response(404)
            self.end_headers()


class SearchRateLimitTests(unittest.TestCase):
    def setUp(self):
        self.tmpdir = tempfile.TemporaryDirectory()
        self.db_path = Path(self.tmpdir.name) / "ratelimit.sqlite"
        self.limiter = RL.HostRateLimiter(self.db_path, default_interval=0.05)

    def tearDown(self):
        self.tmpdir.cleanup()

    def test_retry_after_parsing_and_upper_clamping(self):
        self.assertEqual(RL.retry_after_seconds("45"), 45.0)
        self.assertEqual(RL.retry_after_seconds("999999"), RL.MAX_COOLDOWN_SECS)
        self.assertEqual(RL.retry_after_seconds("not-a-date", default=180.0), 180.0)
        future = datetime.now(timezone.utc) + timedelta(seconds=60)
        parsed = RL.retry_after_seconds(format_datetime(future))
        self.assertTrue(45.0 <= parsed <= 70.0)

    def test_detect_block_variants(self):
        self.assertEqual(
            RL.detect_block("https://example.com/search", 200, {"x-yandex-captcha": "captcha"}, ""),
            ("CAPTCHA_BLOCKED", "x-yandex-captcha header"),
        )
        self.assertIsNotNone(
            RL.detect_block("https://www.sogou.com/captcha/?m=1", 200, {}, "<html></html>")
        )
        self.assertIsNotNone(
            RL.detect_block("https://example.com/s", 200, {}, "<html><script src='x5sec.js'></script></html>")
        )
        self.assertIsNotNone(
            RL.detect_block("https://example.com/s", 200, {}, "<html><title>访问异常</title></html>")
        )
        self.assertIsNone(
            RL.detect_block("https://example.com/s", 200, {}, "<html><title>SQLite WAL</title><body>ok</body></html>")
        )

    def test_host_pacing_and_deadline_rejection(self):
        d1 = RL.SearchDeadline(5.0)
        w1 = self.limiter.reserve("example.com", d1, min_interval=0.15)
        self.assertEqual(w1, 0.0)
        # Immediate second reserve with tiny deadline must fail instead of hanging.
        d_short = RL.SearchDeadline(0.03)
        with self.assertRaises(TimeoutError):
            self.limiter.reserve("example.com", d_short, min_interval=0.15)
        # DB permissions should be private (0600).
        mode = os.stat(self.db_path).st_mode & 0o777
        self.assertEqual(mode, 0o600)

    def test_guarded_http_429_and_captcha_cooldown_fail_fast(self):
        server = HTTPServer(("127.0.0.1", 0), _MockHandler)
        port = server.server_address[1]
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            _MockHandler.hits = 0
            # 1) Normal OK request succeeds.
            resp = RL.guarded_http_request(
                "GET",
                f"http://127.0.0.1:{port}/ok",
                limiter=self.limiter,
                min_interval=0.0,
            )
            self.assertEqual(resp.status, 200)
            self.assertIn("Normal Page", resp.text())

            # 2) HTTP 429 trips cooldown with Retry-After=120.
            with self.assertRaises(RL.HostBlockedError) as ctx:
                RL.guarded_http_request(
                    "GET",
                    f"http://127.0.0.1:{port}/rate-limit",
                    limiter=self.limiter,
                    min_interval=0.0,
                )
            self.assertEqual(ctx.exception.code, "RATE_LIMITED")
            self.assertGreaterEqual(ctx.exception.remaining_s, 100.0)

            hits_after_429 = _MockHandler.hits
            # 3) Next request to same host must fail fast with HOST_COOLDOWN without hitting server!
            with self.assertRaises(RL.HostBlockedError) as ctx2:
                RL.guarded_http_request(
                    "GET",
                    f"http://127.0.0.1:{port}/ok",
                    limiter=self.limiter,
                    min_interval=0.0,
                )
            self.assertEqual(ctx2.exception.code, "HOST_COOLDOWN")
            self.assertEqual(_MockHandler.hits, hits_after_429)

            active = self.limiter.inspect_active_cooldowns()
            self.assertEqual(len(active), 1)
            self.assertEqual(active[0]["host"], "127.0.0.1")

            # 4) Clear cooldown, then verify CAPTCHA detection triggers CAPTCHA_BLOCKED.
            self.assertEqual(self.limiter.clear_cooldown("127.0.0.1"), 1)
            with self.assertRaises(RL.HostBlockedError) as ctx3:
                RL.guarded_http_request(
                    "GET",
                    f"http://127.0.0.1:{port}/captcha-page",
                    limiter=self.limiter,
                    min_interval=0.0,
                )
            self.assertEqual(ctx3.exception.code, "CAPTCHA_BLOCKED")
            self.assertGreaterEqual(ctx3.exception.remaining_s, 800.0)

            # 5) Clear cooldown, verify redirect to /captcha/ triggers CAPTCHA_BLOCKED.
            self.limiter.clear_cooldown("all")
            with self.assertRaises(RL.HostBlockedError) as ctx4:
                RL.guarded_http_request(
                    "GET",
                    f"http://127.0.0.1:{port}/redirect-captcha",
                    limiter=self.limiter,
                    min_interval=0.0,
                )
            self.assertEqual(ctx4.exception.code, "CAPTCHA_BLOCKED")
        finally:
            server.shutdown()
            server.server_close()

    def test_validate_http_url_rejects_credentials_and_bad_schemes(self):
        with self.assertRaises(ValueError):
            RL.validate_http_url("https://user:pass@example.com/a")
        with self.assertRaises(ValueError):
            RL.validate_http_url("file:///etc/passwd")
        with self.assertRaises(ValueError):
            RL.validate_http_url("https://example.com/\nfoo")

    def test_concurrent_cold_start_sqlite_init_never_locks(self):
        fresh_db = Path(self.tmpdir.name) / "fresh_concurrent.sqlite"
        errors: list[Exception] = []

        def worker(idx: int):
            try:
                lim = RL.HostRateLimiter(fresh_db, default_interval=0.01)
                lim.reserve(f"host-{idx}.example.com", RL.SearchDeadline(5.0), min_interval=0.01)
            except Exception as exc:
                errors.append(exc)

        threads = [threading.Thread(target=worker, args=(i,)) for i in range(8)]
        for t in threads:
            t.start()
        for t in threads:
            t.join(timeout=10)
        self.assertEqual(errors, [])


if __name__ == "__main__":
    unittest.main()
