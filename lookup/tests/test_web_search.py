"""Offline unit tests for scripts/web-search.py using a local mock HTTP server."""

from __future__ import annotations

import http.server
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import unittest

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "web-search.py"


class MockSearchHandler(http.server.BaseHTTPRequestHandler):
    last_path = ""
    last_headers: dict[str, str] = {}
    last_body: dict = {}

    def do_GET(self):
        MockSearchHandler.last_path = self.path
        MockSearchHandler.last_headers = {k.lower(): v for k, v in self.headers.items()}
        if self.path == "/tavily/usage":
            self._send_json(200, {
                "account": {
                    "current_plan": "Researcher",
                    "plan_usage": 2,
                    "plan_limit": 1000,
                    "paygo_usage": 0,
                }
            })
            return
        if self.path == "/tavily-paid/usage":
            self._send_json(200, {
                "account": {
                    "current_plan": "Project",
                    "plan_usage": 997,
                    "plan_limit": 1000,
                    "paygo_usage": 0,
                }
            })
            return
        if self.path == "/tavily-paygo/usage":
            self._send_json(200, {
                "account": {
                    "current_plan": "Researcher",
                    "plan_usage": 1000,
                    "plan_limit": 1000,
                    "paygo_usage": 1,
                }
            })
            return
        self._send_json(404, {"error": "unknown GET endpoint"})

    def do_POST(self):
        length = int(self.headers.get("Content-Length", "0"))
        raw = self.rfile.read(length) if length else b"{}"
        MockSearchHandler.last_path = self.path
        MockSearchHandler.last_headers = {k.lower(): v for k, v in self.headers.items()}
        MockSearchHandler.last_body = json.loads(raw.decode("utf-8"))

        if self.path == "/exa":
            if MockSearchHandler.last_body.get("query") == "empty":
                self._send_json(200, {"results": []})
                return
            self._send_json(200, {
                "results": [{
                    "title": "Exa Official Result",
                    "url": "https://example.com/exa",
                    "publishedDate": "2026-12-01",
                    "author": "Exa Author",
                    "highlights": ["First highlight", "Second highlight"],
                }],
                "costDollars": {"total": 0.005},
            })
            return

        if self.path == "/tavily":
            self._send_json(200, {
                "results": [{
                    "title": "Tavily Result",
                    "url": "https://example.com/tavily",
                    "published_date": "2026-12-02",
                    "content": "Tavily clean snippet.",
                }],
            })
            return

        if self.path == "/anysearch":
            if MockSearchHandler.last_body.get("query") == "bad-auth":
                self._send_json(401, {"code": 401, "message": "invalid api key"})
                return
            if MockSearchHandler.last_body.get("query") == "quota-402":
                self._send_json(402, {"code": 402, "message": "daily free quota exhausted"})
                return
            if MockSearchHandler.last_body.get("query") == "app-err":
                self._send_json(200, {"code": 500, "message": "upstream gateway error"})
                return
            self._send_json(200, {
                "code": 0,
                "message": "success",
                "data": {
                    "results": [{
                        "title": "AnySearch Result",
                        "url": "https://example.com/anysearch",
                        "published_at": "2026-12-03",
                        "content": "AnySearch structured content.",
                    }],
                },
            }, extra_headers={"X-Ratelimit-Remaining": "999"})
            return

        if self.path in ("/yuanbao", "/yuanbao-low-quota", "/yuanbao-quota-broken"):
            action = MockSearchHandler.last_headers.get("x-tc-action")
            if action == "GetFreeQuota":
                if self.path == "/yuanbao-quota-broken":
                    self._send_json(500, {"error": "backend down"})
                    return
                if self.path == "/yuanbao-low-quota":
                    self._send_json(200, {
                        "Response": {
                            "QuotaCount": 2000,
                            "UsedCount": 1997,
                            "RemainingCount": 3,
                            "RequestId": "req-quota-low",
                        }
                    })
                    return
                self._send_json(200, {
                    "Response": {
                        "QuotaCount": 2000,
                        "UsedCount": 12,
                        "RemainingCount": 1988,
                        "RequestId": "req-quota-ok",
                    }
                })
                return
            if MockSearchHandler.last_body.get("Query") == "auth-err":
                self._send_json(200, {
                    "Response": {
                        "Error": {"Code": "AuthFailure.SignatureFailure", "Message": "invalid signature"},
                        "RequestId": "req-err-1",
                    }
                })
                return
            page1 = json.dumps({
                "title": "腾讯元宝结果",
                "url": "https://mp.weixin.qq.com/s/example",
                "passage": "公众号精选摘要",
                "date": "2026-12-04",
                "site": "微信公众号",
            }, ensure_ascii=False)
            self._send_json(200, {
                "Response": {
                    "Query": MockSearchHandler.last_body.get("Query"),
                    "Pages": [page1],
                    "RequestId": "req-ok-1",
                }
            })
            return

        if self.path == "/doubao-global":
            if MockSearchHandler.last_body.get("query") == "quota-err":
                self._send_json(200, {
                    "ResponseMetadata": {"Error": {"Code": "QuotaLimitExceeded", "Message": "monthly limit reached"}}
                })
                return
            self._send_json(200, {
                "Result": {
                    "Documents": [{
                        "Title": "豆包全局结果",
                        "Url": "https://example.cn/doubao-global",
                        "HostInfo": {"Hostname": "example.cn"},
                        "DocumentInfo": {"PublishTime": "2026-12-05"},
                        "Snippet": [{"Type": "text", "Text": "豆包摘要正文"}],
                    }]
                }
            })
            return

        if self.path == "/doubao-custom":
            self._send_json(200, {
                "Result": {
                    "WebResults": [{
                        "Title": "豆包定制结果",
                        "Url": "https://example.cn/doubao-custom",
                        "SiteName": "权威站点",
                        "PublishTime": "2026-12-06",
                        "Content": "豆包定制正文内容",
                    }]
                }
            })
            return

        self._send_json(404, {"error": "unknown endpoint"})

    def _send_json(self, code: int, payload: dict, extra_headers: dict[str, str] | None = None):
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        for k, v in (extra_headers or {}).items():
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, fmt, *args):
        return


class WebSearchTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), MockSearchHandler)
        cls.base_url = f"http://127.0.0.1:{cls.server.server_address[1]}"
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()

    def run_cli(self, *args: str, extra_env: dict[str, str] | None = None) -> subprocess.CompletedProcess[str]:
        env = {
            "PATH": os.environ.get("PATH", ""),
            "HOME": str(self.tmp_home),
            "XDG_CONFIG_HOME": str(self.tmp_home / ".config"),
        }
        if extra_env:
            env.update(extra_env)
        return subprocess.run(
            [sys.executable, "-B", str(SCRIPT), *args],
            capture_output=True, text=True, env=env, timeout=15, check=False,
        )

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory(prefix="lookup-websearch-test-")
        self.addCleanup(self._tmp.cleanup)
        self.tmp_home = Path(self._tmp.name)
        self.env_file = self.tmp_home / ".config/lookup/search.env"
        self.env_file.parent.mkdir(parents=True, exist_ok=True)
        self.env_file.write_text(
            "EXA_API_KEY=exa-synthetic-secret\n"
            "TAVILY_API_KEY=tvly-synthetic-secret\n"
            "ANYSEARCH_API_KEY=any-synthetic-secret\n"
            "TENCENT_WSA_SECRET_ID=AKIDsynthetic\n"
            "TENCENT_WSA_SECRET_KEY=TCKEYsynthetic\n"
            "DOUBAO_SEARCH_API_KEY=doubao-synthetic-secret\n",
            encoding="utf-8",
        )

    def test_status_reports_configured_services_without_leaking_secrets(self):
        res = self.run_cli("status")
        self.assertEqual(res.returncode, 0, res.stderr)
        for secret in ("exa-synthetic-secret", "tvly-synthetic-secret", "any-synthetic-secret",
                       "TCKEYsynthetic", "doubao-synthetic-secret"):
            self.assertNotIn(secret, res.stdout)
            self.assertNotIn(secret, res.stderr)
        data = json.loads(res.stdout)
        for svc in ("exa", "tavily", "anysearch", "yuanbao", "doubao"):
            self.assertTrue(data["services"][svc]["configured"])
            self.assertEqual(data["services"][svc]["key_source"], "env_file")

    def test_exa_uses_x_api_key_and_contents_highlights(self):
        res = self.run_cli("exa", "AI agents", "--limit", "3", "--days", "7", "--endpoint", f"{self.base_url}/exa")
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertEqual(MockSearchHandler.last_headers.get("x-api-key"), "exa-synthetic-secret")
        self.assertEqual(MockSearchHandler.last_body["contents"], {"highlights": {"maxCharacters": 2000}})
        self.assertIn("startPublishedDate", MockSearchHandler.last_body)
        meta = json.loads(res.stderr.strip())
        self.assertEqual(meta["status"], "ok")
        self.assertEqual(meta["cost_dollars"], 0.005)
        self.assertIn("Exa Official Result", res.stdout)

    def test_tavily_enforces_basic_depth_and_bearer_auth(self):
        res = self.run_cli("tavily", "MCP spec", "--time-range", "week", "--format", "json",
                           "--endpoint", f"{self.base_url}/tavily")
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertEqual(MockSearchHandler.last_headers.get("authorization"), "Bearer tvly-synthetic-secret")
        self.assertEqual(MockSearchHandler.last_body["search_depth"], "basic")
        self.assertEqual(MockSearchHandler.last_body["time_range"], "week")
        payload = json.loads(res.stdout)
        self.assertEqual(payload["results"][0]["url"], "https://example.com/tavily")

    def test_anysearch_keyed_anonymous_and_auth_error(self):
        res = self.run_cli("anysearch", "AI chips", "--endpoint", f"{self.base_url}/anysearch")
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertEqual(MockSearchHandler.last_headers.get("authorization"), "Bearer any-synthetic-secret")
        meta = json.loads(res.stderr.strip())
        self.assertEqual(meta["auth_mode"], "api_key")
        self.assertEqual(meta["ratelimit_remaining"], 999)

        anon = self.run_cli("anysearch", "AI chips", "--no-key", "--endpoint", f"{self.base_url}/anysearch")
        self.assertEqual(anon.returncode, 0, anon.stderr)
        self.assertIsNone(MockSearchHandler.last_headers.get("authorization"))
        self.assertEqual(json.loads(anon.stderr.strip())["auth_mode"], "anonymous")

        bad = self.run_cli("anysearch", "bad-auth", "--endpoint", f"{self.base_url}/anysearch")
        self.assertEqual(bad.returncode, 1)
        self.assertEqual(json.loads(bad.stderr.strip())["error"]["code"], "AUTH_ERROR")

        app_err = self.run_cli("anysearch", "app-err", "--endpoint", f"{self.base_url}/anysearch")
        self.assertEqual(app_err.returncode, 1)
        self.assertEqual(json.loads(app_err.stderr.strip())["error"]["code"], "UPSTREAM_ERROR")

    def test_anysearch_daily_quota_floor_http402_lock_disable_and_corrupt_ledger(self):
        # 1. Local daily safety floor (limit=17, reserve=15 -> allows 2 calls, blocks 3rd before network)
        lim_env = {"ANYSEARCH_DAILY_LIMIT": "17", "ANYSEARCH_DAILY_RESERVE": "15"}
        r1 = self.run_cli("anysearch", "query-1", "--endpoint", f"{self.base_url}/anysearch", extra_env=lim_env)
        self.assertEqual(r1.returncode, 0, r1.stderr)
        self.assertEqual(json.loads(r1.stderr.strip())["daily_used"], 1)

        r2 = self.run_cli("anysearch", "query-2", "--endpoint", f"{self.base_url}/anysearch", extra_env=lim_env)
        self.assertEqual(r2.returncode, 0, r2.stderr)
        self.assertEqual(json.loads(r2.stderr.strip())["daily_remaining"], 15)

        MockSearchHandler.last_body = None
        r3 = self.run_cli("anysearch", "query-3", "--endpoint", f"{self.base_url}/anysearch", extra_env=lim_env)
        self.assertEqual(r3.returncode, 1)
        self.assertEqual(json.loads(r3.stderr.strip())["error"]["code"], "QUOTA_EXCEEDED")
        self.assertIsNone(MockSearchHandler.last_body)

        # Read-only anysearch-quota reflects blocked floor
        q = self.run_cli("anysearch-quota", extra_env=lim_env)
        self.assertEqual(q.returncode, 0, q.stderr)
        q_data = json.loads(q.stdout)
        self.assertFalse(q_data["can_search_free"])
        self.assertEqual(q_data["daily_used"], 2)

        # 2. HTTP 402 locks remainder of UTC day even with higher limit
        high_env = {"ANYSEARCH_DAILY_LIMIT": "2000", "ANYSEARCH_DAILY_RESERVE": "15"}
        hit_402 = self.run_cli("anysearch", "quota-402", "--endpoint", f"{self.base_url}/anysearch", extra_env=high_env)
        self.assertEqual(hit_402.returncode, 1)
        self.assertEqual(json.loads(hit_402.stderr.strip())["error"]["code"], "QUOTA_EXCEEDED")

        MockSearchHandler.last_body = None
        after_402 = self.run_cli("anysearch", "normal-after-402", "--endpoint", f"{self.base_url}/anysearch", extra_env=high_env)
        self.assertEqual(after_402.returncode, 1)
        self.assertEqual(json.loads(after_402.stderr.strip())["error"]["code"], "QUOTA_EXCEEDED")
        self.assertIsNone(MockSearchHandler.last_body)

        # 3. Explicit disable switch blocks before ledger/network
        dis = self.run_cli(
            "anysearch", "blocked", "--endpoint", f"{self.base_url}/anysearch",
            extra_env={"ANYSEARCH_DISABLE": "1"},
        )
        self.assertEqual(dis.returncode, 1)
        self.assertEqual(json.loads(dis.stderr.strip())["error"]["code"], "SERVICE_DISABLED")

        # 4. Corrupt ledger fails closed without dispatching network call
        ledger_dir = self.tmp_home / ".local/state/lookup/quota"
        any_ledgers = list(ledger_dir.glob("anysearch-*.json"))
        self.assertTrue(any_ledgers)
        any_ledgers[0].write_text("{corrupt", encoding="utf-8")
        MockSearchHandler.last_body = None
        corrupt = self.run_cli("anysearch", "blocked-corrupt", "--endpoint", f"{self.base_url}/anysearch")
        self.assertEqual(corrupt.returncode, 1)
        self.assertEqual(json.loads(corrupt.stderr.strip())["error"]["code"], "QUOTA_CHECK_FAILED")
        self.assertIsNone(MockSearchHandler.last_body)

    def test_yuanbao_tc3_signing_double_json_pages_and_error_mapping(self):
        res = self.run_cli("yuanbao", "微信AI搜索", "--limit", "5", "--mode", "2", "--freshness", "d7",
                           "--endpoint", f"{self.base_url}/yuanbao")
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertEqual(MockSearchHandler.last_headers.get("x-tc-action"), "SearchPro")
        self.assertEqual(MockSearchHandler.last_headers.get("x-tc-version"), "2025-05-08")
        self.assertTrue((MockSearchHandler.last_headers.get("authorization") or "").startswith("TC3-HMAC-SHA256 Credential=AKIDsynthetic/"))
        self.assertEqual(MockSearchHandler.last_body["Cnt"], 10)
        self.assertEqual(MockSearchHandler.last_body["Mode"], 2)
        self.assertEqual(MockSearchHandler.last_body["Freshness"], "d7")
        self.assertIn("腾讯元宝结果", res.stdout)
        self.assertIn("公众号精选摘要", res.stdout)
        meta = json.loads(res.stderr.strip())
        self.assertEqual(meta["quota_total"], 2000)
        self.assertEqual(meta["quota_remaining"], 1987)
        self.assertEqual(meta["quota_reserve"], 3)

        err = self.run_cli("yuanbao", "auth-err", "--endpoint", f"{self.base_url}/yuanbao")
        self.assertEqual(err.returncode, 1)
        self.assertEqual(json.loads(err.stderr.strip())["error"]["code"], "AUTH_ERROR")

    def test_yuanbao_free_quota_hard_stop_and_disable_switch(self):
        # 1. Quota at safety floor (remaining=3 <= reserve=3) blocks SearchPro completely
        low = self.run_cli("yuanbao", "公众号搜索", "--endpoint", f"{self.base_url}/yuanbao-low-quota")
        self.assertEqual(low.returncode, 1)
        low_meta = json.loads(low.stderr.strip())
        self.assertEqual(low_meta["error"]["code"], "QUOTA_EXCEEDED")
        self.assertTrue(low_meta["error"]["guard_blocked"])
        self.assertEqual(low_meta["error"]["guard_reason"], "floor")
        self.assertEqual(low_meta["effective_remaining"], 3)
        self.assertEqual(MockSearchHandler.last_headers.get("x-tc-action"), "GetFreeQuota")

        # 2. Broken GetFreeQuota fails closed and never dispatches SearchPro (fresh key avoids step-1 cooldown)
        broken = self.run_cli(
            "yuanbao", "公众号搜索", "--endpoint", f"{self.base_url}/yuanbao-quota-broken",
            extra_env={"TENCENT_WSA_SECRET_ID": "AKIDbroken"},
        )
        self.assertEqual(broken.returncode, 1)
        self.assertEqual(json.loads(broken.stderr.strip())["error"]["code"], "QUOTA_CHECK_FAILED")
        self.assertEqual(MockSearchHandler.last_headers.get("x-tc-action"), "GetFreeQuota")

        # 3. Explicit YUANBAO_DISABLE=1 blocks before any network request
        disabled = self.run_cli(
            "yuanbao", "公众号搜索", "--endpoint", f"{self.base_url}/yuanbao",
            extra_env={"YUANBAO_DISABLE": "1"},
        )
        self.assertEqual(disabled.returncode, 1)
        self.assertEqual(json.loads(disabled.stderr.strip())["error"]["code"], "SERVICE_DISABLED")

        # 4. Read-only yuanbao-quota subcommand reports live remaining count (after clearing cooldown via new key)
        q = self.run_cli(
            "yuanbao-quota", "--endpoint", f"{self.base_url}/yuanbao",
            extra_env={"TENCENT_WSA_SECRET_ID": "AKIDfreshkey"},
        )
        self.assertEqual(q.returncode, 0, q.stderr)
        q_data = json.loads(q.stdout)
        self.assertTrue(q_data["can_search_free"])
        self.assertEqual(q_data["quota_remaining"], 1988)

    def test_doubao_global_custom_and_quota_error(self):
        g = self.run_cli("doubao", "国内政策", "--limit", "3", "--endpoint", f"{self.base_url}/doubao-global")
        self.assertEqual(g.returncode, 0, g.stderr)
        self.assertEqual(MockSearchHandler.last_headers.get("authorization"), "Bearer doubao-synthetic-secret")
        self.assertIn("豆包全局结果", g.stdout)
        self.assertEqual(json.loads(g.stderr.strip())["version"], "global")

        c = self.run_cli("doubao", "国内政策", "--version", "custom", "--endpoint", f"{self.base_url}/doubao-custom")
        self.assertEqual(c.returncode, 0, c.stderr)
        self.assertIn("豆包定制结果", c.stdout)
        self.assertEqual(json.loads(c.stderr.strip())["version"], "custom")

        q = self.run_cli("doubao", "quota-err", "--endpoint", f"{self.base_url}/doubao-global")
        self.assertEqual(q.returncode, 1)
        self.assertEqual(json.loads(q.stderr.strip())["error"]["code"], "QUOTA_EXCEEDED")

    def test_missing_key_fails_closed_and_agy_real_home_fallback_works(self):
        isolated_home = self.tmp_home / "isolated"
        isolated_home.mkdir()
        missing = self.run_cli(
            "exa", "hello", "--endpoint", f"{self.base_url}/exa",
            extra_env={"HOME": str(isolated_home), "XDG_CONFIG_HOME": str(isolated_home / ".config")},
        )
        self.assertEqual(missing.returncode, 1)
        self.assertEqual(json.loads(missing.stderr.strip())["error"]["code"], "KEY_NOT_CONFIGURED")

        fallback = self.run_cli(
            "exa", "hello", "--endpoint", f"{self.base_url}/exa",
            extra_env={
                "HOME": str(isolated_home),
                "XDG_CONFIG_HOME": str(isolated_home / ".config"),
                "AGY_REAL_HOME": str(self.tmp_home),
            },
        )
        self.assertEqual(fallback.returncode, 0, fallback.stderr)
        self.assertEqual(json.loads(fallback.stderr.strip())["key_source"], "env_file")


if __name__ == "__main__":
    unittest.main()
