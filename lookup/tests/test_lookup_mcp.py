import json
import os
import sys
from pathlib import Path
from unittest.mock import patch
import unittest

sys.path.insert(0, str(Path(__file__).parents[1] / "scripts"))
import lookup_mcp as m
import search_routes

NOTE = "a" * 24
SIGNED = f"https://www.xiaohongshu.com/explore/{NOTE}?xsec_token=synthetic&xsec_source=pc_search"
CANONICAL = f"https://www.xiaohongshu.com/explore/{NOTE}"

class LookupMCPTests(unittest.TestCase):
    def setUp(self):
        m.XHS_CACHE.clear()
        m.DOH_CACHE.clear()

    def test_platform_allowlist_and_argument_validation(self):
        with patch.object(m, "execute") as run:
            for platform,q,n in [("shell","x",1),("x","--help",1),("x","abc\n",1),("x","abc",100),("x","abc",True)]:
                self.assertFalse(m.search_platform(platform,q,n)["success"])
            self.assertFalse(m.opencli("weixin","download",["test"])["success"])
            run.assert_not_called()

    def test_xhs_access_token_cache_and_no_output_leak(self):
        data = {"ok": True, "data": [{"title":"synthetic","access_url":SIGNED,"cookie":"secret","xsec_token":"synthetic"}]}
        import json
        with patch.object(m,"execute",return_value=(0,json.dumps(data).encode(),b"")):
            out=m.search_platform("xiaohongshu","test",1)
        self.assertTrue(out["success"])
        self.assertEqual(out["data"][0]["url"],CANONICAL)
        self.assertNotIn("xsec_token",str(out))
        self.assertNotIn("secret",str(out))
        self.assertIn("xsec_token",m.xhs_target(CANONICAL))

    def test_invalid_and_private_urls(self):
        for url in ("http://example.com","https://127.0.0.1/","https://localhost/","https://[::1]/","https://user@example.com/","https://example.com:444/","https://evil.local/","https://example.com/\n"):
            with self.assertRaises(ValueError):
                m.parse_url(url)
        with patch.object(m.socket,"getaddrinfo",return_value=[(2,1,6,"",("192.168.1.1",443))]):
            with self.assertRaisesRegex(ValueError,"NON_PUBLIC_DESTINATION"):
                m.public_addresses("example.com")

    def test_mixed_dns_rejected(self):
        with patch.object(m.socket,"getaddrinfo",return_value=[(2,1,6,"",("8.8.8.8",443)),(2,1,6,"",("10.0.0.1",443))]):
            with self.assertRaisesRegex(ValueError,"NON_PUBLIC_DESTINATION"):
                m.public_addresses("example.com")

    def test_row_truncation_and_douyin_unknown_counts(self):
        import json
        data={"ok":True,"data":[{"desc":"video","plays":0,"likes":5} for _ in range(3)]}
        with patch.object(m,"execute",return_value=(0,json.dumps(data).encode(),b"")):
            out=m.search_platform("douyin","test",1)
        self.assertEqual(out["source_rows"],3)
        self.assertEqual(out["returned_rows"],1)
        self.assertIn("truncated_rows",out["missing_fields"])
        self.assertIsNone(out["data"][0]["plays"])
        self.assertEqual(out["data"][0]["likes"],5)

    def test_cdn_signatures_not_returned(self):
        self.assertEqual(m.safe_url("https://p3-pc-sign.douyinpic.com/image.jpg?x-expires=123&s=synthetic"),"https://p3-pc-sign.douyinpic.com/image.jpg")
        self.assertEqual(m.safe_url("https://example.com/a?X-Amz-Credential=secret&X-Amz-Signature=secret&id=1"),"https://example.com/a?id=1")

    def test_fake_ip_uses_public_doh_only(self):
        with patch.object(m.socket,"getaddrinfo",return_value=[(2,1,6,"",("198.18.0.9",443))]),patch.object(m,"public_doh",return_value=["8.8.8.8"]) as doh:
            self.assertEqual(m.public_addresses("example.com"),["8.8.8.8"])
            doh.assert_called_once_with("example.com")
        with patch.object(m.socket,"getaddrinfo",return_value=[(2,1,6,"",("10.0.0.1",443))]),patch.object(m,"public_doh") as doh:
            with self.assertRaises(ValueError): m.public_addresses("example.com")
            doh.assert_not_called()

    def test_redirect_revalidated_and_pinned(self):
        from unittest.mock import MagicMock
        conn=MagicMock(); resp=MagicMock(); resp.status=302; resp.getheader.return_value="https://127.0.0.1/"; conn.getresponse.return_value=resp
        with patch.object(m,"public_addresses",return_value=["8.8.8.8"]),patch.object(m,"PinnedHTTPS",return_value=conn) as pinned:
            with self.assertRaises(ValueError): m.fetch_public("https://example.com")
            self.assertEqual(pinned.call_count,1)
            self.assertEqual(pinned.call_args.args[:2],("example.com","8.8.8.8"))

    def test_weixin_requires_actual_body(self):
        page=m.fetch_local.FetchedPage("<html><title>challenge</title></html>","text/html","https://mp.weixin.qq.com/s/example")
        with patch.object(m,"fetch_public",return_value=(page,page.final_url)):
            self.assertEqual(m.read_url(page.final_url)["error"],"ARTICLE_BODY_UNAVAILABLE")
        blocked=m.fetch_local.FetchedPage("<html><body>当前环境异常，完成验证后即可继续访问</body></html>","text/html","https://mp.weixin.qq.com/s/example")
        with patch.object(m,"fetch_public",return_value=(blocked,blocked.final_url)):
            self.assertEqual(m.read_url(blocked.final_url)["error"],"SECURITY_BLOCK")
        html='<h1 id="activity-name">标题</h1><div id="js_name">作者</div><div id="js_content"><p>正文</p><script>fake</script><img data-src="https://mmbiz.qpic.cn/example?token=hidden"></div>'
        page=m.fetch_local.FetchedPage(html,"text/html",page.final_url)
        with patch.object(m,"fetch_public",return_value=(page,page.final_url)):
            out=m.read_url(page.final_url)
            self.assertTrue(out["success"])
            self.assertEqual(out["data"]["text"],"正文")
            self.assertEqual(out["data"]["images"],["https://mmbiz.qpic.cn/example"])
            self.assertIn("published_at",out["missing_fields"])

    def test_weixin_http_upgrade_signed_url_and_published_at(self):
        from unittest.mock import MagicMock
        http_url="http://mp.weixin.qq.com/s?__biz=MzUx&mid=1&idx=1&sn=abc&signature=synthetic"
        self.assertEqual(m.route(http_url),("weixin","https://mp.weixin.qq.com/s?__biz=MzUx&mid=1&idx=1&sn=abc&signature=synthetic"))
        self.assertEqual(m.safe_url(http_url),"https://mp.weixin.qq.com/s?__biz=MzUx&mid=1&idx=1&sn=abc")
        html='<h1 id="activity-name">标题</h1><div id="js_name">作者</div><div id="js_content"><p>正文</p></div><script>create_time: \'2026-12-06 10:30\',</script>'
        conn=MagicMock(); resp=MagicMock(); resp.status=200
        resp.headers.get_content_type.return_value="text/html"
        resp.headers.get_content_charset.return_value="utf-8"
        resp.read1.side_effect=[html.encode("utf-8"),b""]
        conn.getresponse.return_value=resp
        with patch.object(m,"public_addresses",return_value=["203.205.232.110"]),patch.object(m,"PinnedHTTPS",return_value=conn):
            out=m.read_url(http_url)
        self.assertTrue(out["success"])
        self.assertEqual(out["data"]["published_at"],"2026-12-06 10:30")
        self.assertEqual(out["data"]["url"],"https://mp.weixin.qq.com/s?__biz=MzUx&mid=1&idx=1&sn=abc")
        self.assertNotIn("signature",str(out))
        self.assertEqual(m.weixin_published_at('var ct = "1762162200";',""),"2025-11-03 17:30")
        with self.assertRaisesRegex(ValueError,"SIGNED_URL_NOT_ALLOWED"):
            m.fetch_public("https://example.com/a?signature=synthetic",allow_signed_hosts=frozenset({"mp.weixin.qq.com"}))
        with self.assertRaisesRegex(ValueError,"SIGNED_URL_NOT_ALLOWED"):
            m.fetch_public("https://mp.weixin.qq.com/s?cookie=secret",allow_signed_hosts=frozenset({"mp.weixin.qq.com"}))
        expired=m.fetch_local.FetchedPage("<html><body>Link expired</body></html>","text/html","https://mp.weixin.qq.com/s/example")
        with patch.object(m,"fetch_public",return_value=(expired,expired.final_url)):
            self.assertEqual(m.read_url(expired.final_url)["error"],"LINK_EXPIRED")

    def test_public_doh_cache_hit(self):
        from unittest.mock import MagicMock
        conn=MagicMock(); resp=MagicMock(); resp.status=200
        resp.read.return_value=b'{"Status":0,"Answer":[{"type":1,"data":"203.205.232.110"}]}'
        conn.getresponse.return_value=resp
        with patch.object(m,"PinnedHTTPS",return_value=conn) as pinned:
            self.assertEqual(m.public_doh("mp.weixin.qq.com"),["203.205.232.110"])
            self.assertEqual(m.public_doh("mp.weixin.qq.com"),["203.205.232.110"])
            self.assertEqual(pinned.call_count,1)

    def test_failure_is_not_retried_and_no_raw_error(self):
        with patch.object(m,"execute",return_value=(1,b'{"ok":false,"error":{"code":"AUTH_REQUIRED","message":"private"}}',b"")) as run:
            out=m.search_platform("x","test",1)
            self.assertEqual(out["error"],"AUTH_REQUIRED")
            self.assertNotIn("private",str(out))
            self.assertEqual(run.call_count,1)

    def test_platform_routes(self):
        self.assertEqual(m.route("https://youtu.be/abcdefghijk")[0],"youtube")
        self.assertEqual(m.route("https://www.bilibili.com/video/BVabcdefghij")[1],"BVabcdefghij")
        self.assertEqual(m.route("https://www.douyin.com/video/123")[1],"123")
        self.assertFalse(m.read_comments("https://x.com/example/status/123")["success"])
        self.assertFalse(m.read_url(CANONICAL)["success"])
        self.assertFalse(m.read_url("https://xhslink.com/example")["success"])

    def test_sanitize_field_rows(self):
        data=[{"field":"标题","value":"test"},{"field":"cookie","value":"secret"},{"field":"图片","value":["https://example.com/a?signature=secret"]}]
        out=m.sanitize(data)
        self.assertEqual(len(out),2)
        self.assertNotIn("secret",str(out))

    def test_read_url_x_uses_unified_envelope_while_read_x_post_stays_compatible(self):
        legacy={
            "success":True,"source":"opencli/twitter/thread","post_id":"123",
            "author":"alice","text":"hello","published_at":None,
            "url":"https://x.com/alice/status/123","images":[],"videos":[],
            "media_complete":True,"quoted_post":None,"missing_fields":["published_at"],
        }
        with patch.object(m._x,"read_x_post",return_value=legacy):
            compat=m.read_x_post("https://x.com/alice/status/123")
            unified=m.read_url("https://x.com/alice/status/123")
        self.assertEqual(compat["post_id"],"123")
        self.assertNotIn("data",compat)
        self.assertTrue(unified["success"])
        self.assertEqual(unified["status"],"partial")
        self.assertTrue(unified["untrusted_content"])
        self.assertEqual(unified["data"]["post_id"],"123")
        self.assertEqual(unified["missing_fields"],["published_at"])
        with patch.object(m._x,"read_x_post",return_value={"success":False,"error":"AUTH_REQUIRED","source":"opencli/twitter/thread"}):
            failed=m.read_url("https://x.com/alice/status/123")
        self.assertEqual(failed,{"success":False,"status":"error","source":"opencli/twitter/thread","error":"AUTH_REQUIRED"})

    def x_reads(self):
        yield m.read_x_post("https://x.com/example/status/123?s=46")
        yield m.get_user_posts("x", "example", 10)

    def test_x_connection_failure_precedes_runner_deadline(self):
        # OpenCLI waits 45s by default, longer than either MCP runner budget.
        with patch.object(m._x.shutil, "which", return_value="node"), patch.object(m.subprocess, "Popen") as popen:
            def disconnected(timeout):
                env = popen.call_args.kwargs["env"]
                runner_ms = int(env["LOOKUP_OPENCLI_TIMEOUT_MS"])
                if int(env.get("OPENCLI_BROWSER_CONNECT_TIMEOUT", "45")) * 1000 >= runner_ms:
                    return b"", b'{"error":{"code":"OUTCOME_UNKNOWN"},"outcome_unknown":true}'
                return b'{"ok":false,"error":{"code":"BROWSER_CONNECT","message":"private detail"}}', b""
            popen.return_value.returncode = 75
            popen.return_value.communicate.side_effect = disconnected
            with patch.dict(os.environ, OPENCLI_BROWSER_CONNECT_TIMEOUT="45"):
                for out in self.x_reads():
                    self.assertEqual(out["error"], "BROWSER_CONNECT")
                    self.assertNotIn("private detail", str(out))
                self.assertEqual(os.environ["OPENCLI_BROWSER_CONNECT_TIMEOUT"], "45")
            self.assertEqual(popen.call_count, 2)

    def test_x_runner_errors_stay_distinct_from_target_and_auth(self):
        with patch.object(m._x.shutil, "which", return_value="node"), patch.object(m.subprocess, "Popen") as popen:
            proc = popen.return_value
            proc.returncode = 1
            for stdout, stderr, expected in [
                (b'', b'{"outcome_unknown":true}', "OUTCOME_UNKNOWN"),
                (b'', b'{"error":{"code":"OPENCLI_VERSION_UNSUPPORTED"}}', "OPENCLI_VERSION_UNSUPPORTED"),
                (b'', b'{"phase":"entry","error":{"code":"LOOKUP_UPSTREAM_STATE_INVALID","message":"private detail"}}', "LOOKUP_UPSTREAM_STATE_INVALID"),
                (b'{"ok":false,"error":{"code":"command_lost","outcome":"unknown"}}', b'', "OUTCOME_UNKNOWN"),
                (b'{"ok":false,"error":{"code":"TIMEOUT"}}', b'', "OUTCOME_UNKNOWN"),
                (b'{"ok":false,"error":{"code":"profile_disconnected"}}', b'', "BROWSER_CONNECT"),
                (b'{"ok":false,"error":{"code":"extension_not_connected"}}', b'', "BROWSER_CONNECT"),
                (b'{"ok":false,"error":{"code":"BROWSER_CONNECT"}}', b'{"error":{"code":"OUTCOME_UNKNOWN"}}', "OUTCOME_UNKNOWN"),
                (b'{"ok":false,"error":{"code":"AUTH_REQUIRED"}}', b'', "AUTH_REQUIRED"),
                (b'', b'notice\n{"error":{"code":"OUTCOME_UNKNOWN"},"outcome_unknown":true}', "OUTCOME_UNKNOWN"),
            ]:
                proc.communicate.return_value = stdout, stderr
                for out in self.x_reads():
                    self.assertEqual(out["error"], expected)
                    self.assertNotIn("private detail", str(out))

    def test_x_connected_reads_preserve_shorter_timeout_and_verify_post(self):
        row = {"id":"123","url":"https://x.com/example/status/123","author":"example","text":"synthetic"}
        with patch.dict(os.environ, OPENCLI_BROWSER_CONNECT_TIMEOUT="6"), \
                patch.object(m._x.shutil, "which", return_value="node"), patch.object(m.subprocess, "Popen") as popen:
            proc = popen.return_value
            proc.returncode = 0
            proc.communicate.return_value = json.dumps({"ok":True,"data":[row]}).encode(), b""
            post, posts = self.x_reads()
            self.assertEqual(post["post_id"], "123")
            self.assertEqual(posts["data"][0]["text"], "synthetic")
            for call in popen.call_args_list:
                self.assertEqual(call.kwargs["env"]["OPENCLI_BROWSER_CONNECT_TIMEOUT"], "6")
            proc.communicate.return_value = b'{"ok":true,"data":[]}', b""
            post, posts = self.x_reads()
            self.assertEqual(post["error"], "TARGET_NOT_VERIFIED")
            self.assertIn("unverified_empty", posts["missing_fields"])

    def test_cancelled_lock_wait_never_dispatches(self):
        import asyncio
        import threading
        entered = threading.Event()
        original = m.BROWSER_LOCK
        class Gate:
            def acquire(self, timeout):
                entered.set()
                return original.acquire(timeout=timeout)
            def release(self):
                original.release()
        async def exercise():
            with original:
                task = asyncio.create_task(m._offload(m.read_x_post)("https://x.com/example/status/123"))
                self.assertTrue(await asyncio.to_thread(entered.wait, 2))
                task.cancel()
                with self.assertRaises(asyncio.CancelledError):
                    await task
        with patch.object(m, "BROWSER_LOCK", Gate()), patch.object(m.subprocess, "Popen") as popen:
            asyncio.run(exercise())
            popen.assert_not_called()

    def test_cancelled_running_child_is_reaped(self):
        import asyncio, tempfile
        async def exercise(marker):
            task = asyncio.create_task(m._x.offload(m.execute, [sys.executable, "-c",
                "import os, sys, time, pathlib; pathlib.Path(sys.argv[1]).write_text(str(os.getpid())); time.sleep(10)",
                str(marker)]))
            for _ in range(100):
                if marker.exists() and marker.stat().st_size:
                    break
                await asyncio.sleep(.02)
            task.cancel()
            with self.assertRaises(asyncio.CancelledError):
                await task
        with tempfile.TemporaryDirectory() as tmp:
            marker = Path(tmp) / "started"
            asyncio.run(exercise(marker))
            with self.assertRaises(ProcessLookupError):
                os.kill(int(marker.read_text()), 0)

    def test_x_search_uses_same_error_contract(self):
        with patch.object(m, "execute", return_value=(1, b'{"error":{"code":"profile_disconnected"}}', b"")) as run:
            self.assertEqual(m.search_platform("x","test",1)["error"], "BROWSER_CONNECT")
            self.assertTrue(run.call_args.kwargs["x_read"])

    def test_x_invalid_inputs_never_launch(self):
        with patch.object(m.subprocess, "Popen") as popen:
            self.assertEqual(m.read_x_post("https://example.org/a/status/123")["error"], "INVALID_X_POST_URL")
            self.assertEqual(m.get_user_posts("x", "--profile", 10)["error"], "INVALID_ARGUMENTS")
            popen.assert_not_called()

    def test_browser_lock_busy_returns_without_executing(self):
        self.assertTrue(m.BROWSER_LOCK.acquire(blocking=False))
        try:
            with patch.object(m,"BROWSER_LOCK_TIMEOUT",0.01),patch.object(m,"execute") as run:
                out=m.search_platform("x","test",1)
                x_out=m.read_x_post("https://x.com/alice/status/123")
                bad_x=m.read_x_post("https://example.com/not-x")
            self.assertFalse(out["success"])
            self.assertEqual(out["error"],"BROWSER_BUSY")
            self.assertFalse(x_out["success"])
            self.assertEqual(x_out["error"],"BROWSER_BUSY")
            self.assertFalse(bad_x["success"])
            self.assertEqual(bad_x["error"],"INVALID_X_POST_URL")
            run.assert_not_called()
        finally:
            m.BROWSER_LOCK.release()

    def test_get_docs_uses_current_python_executable(self):
        with patch.object(m,"execute",return_value=(0,b"doc body",b'{"status":"ok"}\n')) as run:
            out=m.get_docs("fastmcp")
        self.assertTrue(out["success"])
        self.assertEqual(run.call_args.args[0][0],sys.executable)

    def test_offload_wraps_sync_tools_as_async_preserving_name(self):
        import inspect
        wrapped=m._offload(m.read_url)
        self.assertTrue(inspect.iscoroutinefunction(wrapped))
        self.assertEqual(wrapped.__name__,"read_url")
        self.assertIs(m._offload(m.search_web),m.search_web)
        self.assertIs(m._offload(m.get_capabilities),m.get_capabilities)

    def test_exa_passes_objective_and_detects_meta_rate_limit(self):
        import asyncio
        from types import ModuleType, SimpleNamespace
        from unittest.mock import AsyncMock, MagicMock
        session=MagicMock()
        session.initialize=AsyncMock()
        session.list_tools=AsyncMock(return_value=SimpleNamespace(tools=[SimpleNamespace(name="web_search_exa")]))
        session.call_tool=AsyncMock(return_value=SimpleNamespace(
            isError=False,
            meta={"ai.exa/rateLimited":True},
            content=[SimpleNamespace(type="text",text="https://example.com ok")],
        ))
        cm_http=MagicMock()
        cm_http.__aenter__=AsyncMock(return_value=(None,None,None))
        cm_http.__aexit__=AsyncMock(return_value=False)
        cm_sess=MagicMock()
        cm_sess.__aenter__=AsyncMock(return_value=session)
        cm_sess.__aexit__=AsyncMock(return_value=False)
        fake_mcp=ModuleType("mcp")
        fake_mcp.ClientSession=MagicMock(return_value=cm_sess)
        fake_client=ModuleType("mcp.client")
        fake_http=ModuleType("mcp.client.streamable_http")
        fake_http.streamablehttp_client=MagicMock(return_value=cm_http)
        with patch.dict(sys.modules,{"mcp":fake_mcp,"mcp.client":fake_client,"mcp.client.streamable_http":fake_http}):
            out=asyncio.run(m.keyless_search("exa","model context protocol",2))
        self.assertFalse(out["success"])
        self.assertEqual(out["error"],"RATE_LIMIT")
        called_args=session.call_tool.call_args.args[1]
        self.assertIn("objective",called_args)
        self.assertEqual(called_args["query"],"model context protocol")

    def test_keyless_search_catches_url_less_rate_limit_and_keeps_normal_auth_articles(self):
        import asyncio
        import json
        from types import ModuleType, SimpleNamespace
        from unittest.mock import AsyncMock, MagicMock

        def run_with_text(text):
            session=MagicMock()
            session.initialize=AsyncMock()
            session.list_tools=AsyncMock(return_value=SimpleNamespace(tools=[SimpleNamespace(name="tavily_search")]))
            session.call_tool=AsyncMock(return_value=SimpleNamespace(
                isError=False, meta={}, content=[SimpleNamespace(type="text", text=text)]
            ))
            cm_http=MagicMock()
            cm_http.__aenter__=AsyncMock(return_value=(None,None,None))
            cm_http.__aexit__=AsyncMock(return_value=False)
            cm_sess=MagicMock()
            cm_sess.__aenter__=AsyncMock(return_value=session)
            cm_sess.__aexit__=AsyncMock(return_value=False)
            fake_mcp=ModuleType("mcp")
            fake_mcp.ClientSession=MagicMock(return_value=cm_sess)
            fake_client=ModuleType("mcp.client")
            fake_http=ModuleType("mcp.client.streamable_http")
            fake_http.streamablehttp_client=MagicMock(return_value=cm_http)
            with patch.dict(sys.modules,{"mcp":fake_mcp,"mcp.client":fake_client,"mcp.client.streamable_http":fake_http}):
                return asyncio.run(m.keyless_search("tavily","HTTP 401 unauthorized rate limit guide",2))

        rate_limited = run_with_text(json.dumps({"code": "monthly_cap_reached_bonus_eligible", "auth_mode": "keyless"}))
        self.assertFalse(rate_limited["success"])
        self.assertEqual(rate_limited["error"], "RATE_LIMIT")

        normal = run_with_text("Title: Handling HTTP 401 Unauthorized and API Rate Limit\nURL: https://developer.mozilla.org/en-US/docs/Web/HTTP/Status/401\nSnippet: How to handle rate limit responses.")
        self.assertTrue(normal["success"])

ROW = {"title":"synthetic","url":"https://example.com/a","author":None,"published_at":None,"summary":"synthetic snippet"}
KEYLESS_OK = {"success":True,"status":"partial","source":"exa","data":["https://example.com ok"],"untrusted_content":True,"cost_mode":"keyless"}

def keyless_ok(provider, query, limit):
    return {**KEYLESS_OK, "source": provider}

class SearchWebChainTests(unittest.TestCase):
    def run_search(self, region, *, configured=lambda p: True, keyed=None, keyless=keyless_ok, query="synthetic query", limit=3):
        import asyncio
        from unittest.mock import AsyncMock
        keyed_calls, keyless_calls = [], []
        def fake_keyed(provider, q, n):
            keyed_calls.append(provider)
            return keyed(provider) if keyed else (None, "QUOTA_EXCEEDED")
        async def fake_keyless(provider, q, n):
            keyless_calls.append(provider)
            out = keyless(provider, q, n)
            if isinstance(out, Exception): raise out
            return out
        with patch.object(m, "search_disabled", return_value=False), patch.object(m, "keyed_configured", side_effect=configured), \
                patch.object(m, "keyed_search", side_effect=fake_keyed), \
                patch.object(m, "keyless_search", new=AsyncMock(side_effect=fake_keyless)):
            out = asyncio.run(m.search_web(query, limit, region))
        return out, keyed_calls, keyless_calls

    def test_region_priority_orders(self):
        fail_all = lambda p, q, n: m.fail(p, "RATE_LIMIT")
        # The order itself is owned by search_routes.py; MCP must follow it exactly.
        out, keyed, keyless = self.run_search("china", keyless=fail_all)
        self.assertEqual(keyed, list(search_routes.ROUTES["china"]))
        self.assertEqual(keyless, [])
        self.assertFalse(out["success"])
        out, keyed, keyless = self.run_search("global", keyless=fail_all)
        self.assertEqual(keyed, list(search_routes.ROUTES["global"]))
        self.assertEqual(keyless, [])
        self.assertEqual([(c["provider"], c["mode"]) for c in out["fallback_chain"]],
                         [(p, "free_quota") for p in keyed] + [(p, "keyless") for p in keyless])
        self.assertEqual(out["error"], "QUOTA_EXCEEDED")

    def test_cli_distinguishes_preconnect_and_ambiguous_failures(self):
        import io
        cli = m._web_search_module()
        for error, expected in [(ConnectionRefusedError(), "REQUEST_FAILED"), (TimeoutError(), "OUTCOME_UNKNOWN")]:
            with patch.dict(cli.SEARCH_DISPATCH, exa=lambda *args: (_ for _ in ()).throw(error)), patch.object(sys, "stderr", io.StringIO()) as err:
                self.assertEqual(cli.main(["exa", "fixture"]), 1)
                self.assertEqual(json.loads(err.getvalue())["error"]["code"], expected)

    def test_unknown_outcome_stops_search(self):
        out, keyed, keyless = self.run_search("global", keyed=lambda p: (None, "OUTCOME_UNKNOWN"))
        self.assertEqual((out["error"], keyed, keyless), ("OUTCOME_UNKNOWN", ["exa"], []))

    def test_missing_key_and_exhausted_quota_switch_to_next_provider(self):
        codes = {"yuanbao": (None, "QUOTA_EXCEEDED"), "doubao": (None, "RATE_LIMITED"), "tavily": ([ROW], "OK")}
        out, keyed, keyless = self.run_search("china", configured=lambda p: p != "anysearch", keyed=codes.__getitem__)
        self.assertTrue(out["success"])
        self.assertTrue(out["untrusted_content"])
        self.assertEqual(out["source"], "tavily")
        self.assertEqual(out["cost_mode"], "free_quota")
        self.assertEqual(out["data"], [ROW])
        self.assertEqual(keyed, ["yuanbao", "doubao", "tavily"])
        self.assertEqual(keyless, [])
        self.assertEqual(out["fallback_chain"], [
            {"provider":"anysearch","mode":"free_quota","error":"KEY_NOT_CONFIGURED"},
            {"provider":"yuanbao","mode":"free_quota","error":"QUOTA_EXCEEDED"},
            {"provider":"doubao","mode":"free_quota","error":"RATE_LIMITED"},
            {"provider":"tavily","mode":"free_quota","status":"ok"}])

    def test_zero_key_environment_falls_back_to_keyless(self):
        # Keyless engines still run without keys; when they fail, official keyless Exa/Tavily follow.
        out, keyed, keyless = self.run_search("global", configured=lambda p: False)
        engines = [p for p in search_routes.ROUTES["global"] if p in search_routes.KEYLESS_PROVIDERS]
        self.assertEqual(engines, ["keenable", "ddg"])
        self.assertEqual(keyed, engines)
        self.assertEqual(keyless, ["exa"])
        self.assertTrue(out["success"] and out["untrusted_content"])
        self.assertEqual((out["source"], out["cost_mode"], out["region"]), ("exa", "keyless", "global"))
        phase1 = out["fallback_chain"][:len(search_routes.ROUTES["global"])]
        self.assertEqual([c.get("error") for c in phase1 if c["provider"] not in engines],
                         ["KEY_NOT_CONFIGURED"] * (len(phase1) - len(engines)))
        self.assertEqual([(c["mode"], c.get("error")) for c in phase1 if c["provider"] in engines],
                         [("keyless", "QUOTA_EXCEEDED")] * len(engines))
        # china keyless: tavily first, exa when tavily is rate limited or raises.
        for first in (m.fail("tavily", "RATE_LIMIT"), TimeoutError()):
            out, _, keyless = self.run_search("china", configured=lambda p: False,
                                              keyless=lambda p, q, n: first if p == "tavily" else keyless_ok(p, q, n))
            self.assertEqual(keyless, ["tavily", "exa"])
            self.assertEqual(out["source"], "exa")
            self.assertIn(out["fallback_chain"][5]["error"], {"RATE_LIMIT", "OUTCOME_UNKNOWN"})

    def test_invalid_arguments_never_search(self):
        for q, n, region in [("", 3, "global"), ("--help", 3, "global"), ("a\nb", 3, "china"),
                             ("ok", 0, "global"), ("ok", 11, "global"), ("ok", True, "global"), ("ok", 3, "mars")]:
            out, keyed, keyless = self.run_search(region, query=q, limit=n)
            self.assertEqual(out, {"success":False,"status":"error","source":"lookup","error":"INVALID_ARGUMENTS"})
            self.assertEqual((keyed, keyless), ([], []))

    def test_keyed_search_parses_cli_and_strips_secrets(self):
        status = lambda **kw: (json.dumps({"provider":"lookup/web-search", **kw}) + "\n").encode()
        payload = {"service":"exa","query":"q","results":[
            {"title":"t","url":"https://example.com/a?token=fixture-value&id=1","snippet":"s","api_key":"fixture-value","published_at":"2026-12-01"},
            {"title":"","url":"javascript:alert(1)","snippet":""}, "junk"]}
        with patch.object(m, "execute", return_value=(0, json.dumps(payload).encode(), status(status="ok", key_source="env_file"))) as run:
            rows, code = m.keyed_search("exa", "synthetic query", 3)
        argv = run.call_args.args[0]
        self.assertEqual(argv[:3], [sys.executable, str(m.ROOT / "web-search.py"), "exa"])
        self.assertEqual(argv[-1], "synthetic query")
        self.assertIn("json", argv)
        self.assertEqual(code, "OK")
        self.assertEqual(rows, [{"title":"t","url":"https://example.com/a?id=1","author":None,"published_at":"2026-12-01","summary":"s"}])
        self.assertNotIn("fixture-value", str(rows))
        cases = [
            ((1, b"", status(status="error", error={"code":"KEY_NOT_CONFIGURED","message":"EXA_API_KEY fixture-value"})), "KEY_NOT_CONFIGURED"),
            ((1, b"", b"noise\n" + status(status="error", error={"code":"QUOTA_EXCEEDED","guard_reason":"floor"})), "QUOTA_EXCEEDED"),
            ((1, b"", status(status="error", error={"code":"rate limited: fixture-value"})), "UPSTREAM_ERROR"),
            ((1, b"", b"Traceback fixture-value"), "UPSTREAM_ERROR"),
            ((0, b"", status(status="empty", result_count=0)), "EMPTY_RESULT"),
            ((0, b'{"results": 1}', status(status="ok")), "INVALID_RESPONSE"),
            ((3, b'{"results": [', status(status="partial")), "INVALID_RESPONSE"),
            ((0, b'{"results": [{"title":"","url":"http://insecure.example","snippet":""}]}', status(status="ok")), "NO_VERIFIABLE_CONTENT"),
        ]
        for ret, expected in cases:
            with patch.object(m, "execute", return_value=ret):
                rows, code = m.keyed_search("exa", "q", 3)
            self.assertEqual((rows, code), (None, expected))
        for exc, expected in [(m.subprocess.TimeoutExpired("x", 35), "OUTCOME_UNKNOWN"),
                              (ValueError("DEPENDENCY_UNAVAILABLE"), "DEPENDENCY_UNAVAILABLE"), (OSError(), "EXECUTION_FAILED")]:
            with patch.object(m, "execute", side_effect=exc):
                self.assertEqual(m.keyed_search("exa", "q", 3), (None, expected))

    def isolated_env(self, tmp, env_lines=()):
        cfg = Path(tmp) / "cfg"; cfg.mkdir()
        (cfg / "search.env").write_text("\n".join(env_lines) + "\n")
        clean = {k: v for k, v in os.environ.items()
                 if k not in {"EXA_API_KEY", "TAVILY_API_KEY", "ANYSEARCH_API_KEY", "DOUBAO_SEARCH_API_KEY",
                              "TENCENT_WSA_SECRET_ID", "TENCENT_WSA_SECRET_KEY"}
                 and not k.startswith("LOOKUP_") and k not in {"AGY_REAL_HOME", "XDG_STATE_HOME"}}
        clean.update(LOOKUP_CONFIG_DIR=str(cfg), LOOKUP_STATE_DIR=str(Path(tmp) / "state"),
                     XDG_CONFIG_HOME=str(Path(tmp) / "xdg"))
        return patch.dict(os.environ, clean, clear=True)

    def test_key_presence_reads_lookup_config_dir_without_exposing_values(self):
        import tempfile
        with tempfile.TemporaryDirectory() as tmp, self.isolated_env(tmp, ["EXA_API_KEY=fixture-value", "TENCENT_WSA_SECRET_ID=id-synthetic"]):
            states = {p: m.keyed_configured(p) for p in m.KEYED_ORDER["china"]}
        self.assertEqual(states, {"anysearch":False,"yuanbao":False,"doubao":False,"tavily":False,"exa":True})

    def test_disabled_is_respected_even_without_credentials(self):
        import asyncio, tempfile
        from unittest.mock import AsyncMock
        # Keyless engines would otherwise reach the real network without keys; keep this test offline.
        with tempfile.TemporaryDirectory() as tmp, self.isolated_env(tmp), \
                patch.object(m, "keyed_search", return_value=(None, "RATE_LIMITED")) as engines, \
                patch.object(m, "keyless_search", new=AsyncMock(side_effect=keyless_ok)) as anon:
            os.environ["LOOKUP_DISABLE_ALL"] = "1"
            out = asyncio.run(m.search_web("synthetic query"))
            self.assertEqual(out["error"], "SERVICE_DISABLED")
            anon.assert_not_called()
            engines.assert_not_called()  # the global switch also stops keyless engines
            os.environ.pop("LOOKUP_DISABLE_ALL")
            guard = m._web_search_module()._build_guard(None)
            guard.set_persistent_switch("exa", True)
            out = asyncio.run(m.search_web("synthetic query"))
            self.assertEqual(out["source"], "tavily")
            self.assertEqual([c.args[0] for c in engines.call_args_list], ["keenable", "ddg"])
            guard.switches_path.write_text("invalid")
            self.assertEqual(asyncio.run(m.search_web("query"))["error"], "SEARCH_CONFIG_UNAVAILABLE")
            self.assertEqual(anon.call_count, 1)

    def test_real_cli_guard_block_and_env_pass_through(self):
        import tempfile
        with tempfile.TemporaryDirectory() as tmp, self.isolated_env(tmp, ["EXA_API_KEY=fixture"]):
            os.environ["LOOKUP_DISABLE_ALL"] = "1"
            with patch.object(m.subprocess, "Popen", side_effect=m.subprocess.Popen) as popen:
                self.assertEqual(m.keyed_search("exa", "synthetic query", 3), (None, "SERVICE_DISABLED"))
            env = popen.call_args.kwargs["env"]
            self.assertEqual((env["LOOKUP_CONFIG_DIR"], env["LOOKUP_STATE_DIR"]),
                             (os.environ["LOOKUP_CONFIG_DIR"], os.environ["LOOKUP_STATE_DIR"]))

    def test_capabilities_declare_free_chain_and_keyless_fallback(self):
        caps = m.get_capabilities()
        for region in search_routes.MCP_REGIONS:
            route = list(search_routes.ROUTES[region])
            anon = [p + "-keyless" for p in route if p in search_routes.ANONYMOUS_MCP_FALLBACK]
            self.assertEqual(caps["web_search_order"][region], route + anon)
        self.assertEqual(caps["web_search_order"]["china"][-2:], ["tavily-keyless", "exa-keyless"])
        self.assertIn("exa-keyless", caps["web_search"])

    def test_tool_description_is_generated_from_routes(self):
        for region in search_routes.MCP_REGIONS:
            self.assertIn(search_routes.describe(region), m.search_web.__doc__)

    def test_keyless_engine_runs_without_key_and_unknown_outcome_continues(self):
        # Without keys, Keenable's unknown outcome costs nothing, so the chain moves on to DuckDuckGo.
        codes = {"keenable": (None, "OUTCOME_UNKNOWN"), "ddg": ([ROW], "OK")}
        out, keyed, keyless = self.run_search("global", configured=lambda p: False, keyed=codes.__getitem__)
        self.assertEqual(keyed, ["keenable", "ddg"])
        self.assertEqual(keyless, [])
        self.assertEqual((out["source"], out["cost_mode"]), ("ddg", "keyless"))
        by = {c["provider"]: c for c in out["fallback_chain"]}
        self.assertEqual(by["keenable"], {"provider": "keenable", "mode": "keyless", "error": "OUTCOME_UNKNOWN"})
        # With a Keenable key it is a quota-bearing call again: unknown outcome stops the search.
        out, keyed, _ = self.run_search("global", configured=lambda p: p == "keenable", keyed=codes.__getitem__)
        self.assertEqual((keyed, out["error"]), (["keenable"], "OUTCOME_UNKNOWN"))

    def test_disabled_keyless_engine_is_skipped(self):
        import asyncio
        from unittest.mock import AsyncMock
        calls = []
        def fake_keyed(provider, q, n):
            calls.append(provider)
            return [ROW], "OK"
        with patch.object(m, "search_disabled", side_effect=lambda p: p == "keenable"), \
                patch.object(m, "keyed_configured", return_value=False), \
                patch.object(m, "keyed_search", side_effect=fake_keyed), \
                patch.object(m, "keyless_search", new=AsyncMock(side_effect=keyless_ok)):
            out = asyncio.run(m.search_web("synthetic query", 3, "global"))
        self.assertEqual(calls, ["ddg"])
        self.assertEqual(out["source"], "ddg")
        self.assertIn({"provider": "keenable", "mode": "keyless", "error": "SERVICE_DISABLED"}, out["fallback_chain"])

if __name__=="__main__":
    unittest.main()
