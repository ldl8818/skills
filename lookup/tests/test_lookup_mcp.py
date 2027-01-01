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

    def test_xhs_search_result_link_can_be_read_back(self):
        bare = f"https://www.xiaohongshu.com/search_result/{NOTE}"
        data = {"ok": True, "data": [{"title": "synthetic", "access_url": bare + "?xsec_token=synthetic&xsec_source="}]}
        with patch.object(m, "execute", return_value=(0, json.dumps(data).encode(), b"")) as run:
            url = m.search_platform("xiaohongshu", "test", 1)["data"][0]["url"]
            self.assertEqual(url, bare)
            m.read_url(url)
            self.assertIn("xsec_token=synthetic", str(run.call_args))
            m.read_comments(url, 3)
            self.assertIn("xsec_token=synthetic", str(run.call_args))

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
        data={"ok":True,"data":[{"desc":"video","plays":None,"likes":5,"shares":0} for _ in range(3)]}
        with patch.object(m,"execute",return_value=(0,json.dumps(data).encode(),b"")):
            out=m.search_platform("douyin","test",1)
        self.assertEqual(out["source_rows"],3)
        self.assertEqual(out["returned_rows"],1)
        self.assertIn("truncated_rows",out["missing_fields"])
        self.assertEqual([out["data"][0][k] for k in ("plays","likes","shares")],[None,5,0],"a zero that arrives here is real")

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
        self.assertEqual(m.read_comments("https://mp.weixin.qq.com/s/example")["error"],"COMMENTS_NOT_SUPPORTED")
        self.assertFalse(m.read_url(CANONICAL)["success"])
        for url,expected in [
            ("https://www.youtube.com/shorts/abcdefghijk",("youtube","https://www.youtube.com/watch?v=abcdefghijk")),
            ("https://x.com/i/article/99",("x_article","https://x.com/i/article/99")),
            ("https://x.com/example/article/99",("x_article","https://x.com/i/article/99")),
            ("https://www.reddit.com/r/test/comments/1abc23/title/",("reddit","1abc23")),
            ("https://www.v2ex.com/t/42#reply1",("v2ex","42")),
            ("https://news.ycombinator.com/item?id=42",("hackernews","42")),
            ("https://www.reddit.com/r/test/",("web","https://www.reddit.com/r/test/"))]:
            self.assertEqual(m.route(url),expected)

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
                (b'', b'{"error":{"code":"EGO_SPACE_UNAVAILABLE"}}', "EGO_SPACE_UNAVAILABLE"),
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
        original = threading.Lock()
        class Gate:
            def acquire(self, timeout):
                entered.set()
                return original.acquire(timeout=timeout)
            def release(self):
                original.release()
        async def exercise():
            with original:
                task = asyncio.create_task(m._tool(m.read_x_post)("https://x.com/example/status/123"))
                self.assertTrue(await asyncio.to_thread(entered.wait, 2))
                task.cancel()
                with self.assertRaises(asyncio.CancelledError):
                    await task
        with patch.dict(m.SITE_LOCKS, twitter=Gate()), patch.object(m.subprocess, "Popen") as popen:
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
        with m.browser_turn("twitter"):
            with patch.object(m,"BROWSER_WAIT",0.01),patch.object(m,"execute") as run:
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

    def test_sites_run_side_by_side_up_to_the_cap_and_slots_are_returned(self):
        with patch.object(m, "BROWSER_WAIT", 0.01):
            with m.browser_turn("a"), m.browser_turn("b"), m.browser_turn("c"):
                for site in ("a", "d"):
                    with self.assertRaises(m.BrowserBusy), m.browser_turn(site):
                        self.fail("entered")
            for _ in range(5):
                with self.assertRaises(ZeroDivisionError), m.browser_turn("a"):
                    1 / 0
            with m.browser_turn("a"), m.browser_turn("b"), m.browser_turn("d"):
                pass

    def test_space_problems_keep_their_code_and_say_what_to_do(self):
        import asyncio
        for code in ("EGO_SPACE_UNAVAILABLE", "EGO_COOKIE_READ_BLOCKED"):
            reply = (1, b'{"ok":false,"error":{"code":"COMMAND_EXEC","message":"x"}}', json.dumps({"error": {"code": code}}).encode())
            for call in ((m.search_platform, "youtube", "q", 1), (m.read_x_post, "https://x.com/alice/status/123")):
                with self.subTest(code=code, tool=call[0].__name__), patch.object(m, "execute", return_value=reply), \
                        patch.object(m._x, "execute", return_value=reply):
                    out = asyncio.run(m._tool(call[0])(*call[1:]))
                    self.assertEqual(out["error"], code)
                    self.assertIn("sign in again" if "COOKIE" in code else "open ego-lite", out["next"])

    def test_get_docs_uses_current_python_executable(self):
        with patch.object(m,"execute",return_value=(0,b"doc body",b'{"status":"ok"}\n')) as run:
            out=m.get_docs("fastmcp")
        self.assertTrue(out["success"])
        self.assertEqual(run.call_args.args[0][0],sys.executable)

    def test_tools_are_async_named_and_attach_next_step(self):
        import asyncio, inspect
        wrapped=m._tool(m.read_url)
        self.assertTrue(inspect.iscoroutinefunction(wrapped))
        self.assertEqual(wrapped.__name__,"read_url")
        self.assertEqual(list(inspect.signature(wrapped).parameters),["url","douyin_discover","offset","lang"])
        with patch.object(m,"execute",return_value=(1,b'{"ok":false,"error":{"code":"AUTH_REQUIRED"}}',b"")):
            out=asyncio.run(m._tool(m.search_platform)("x","test"))
        self.assertEqual((out["error"],out["next"]),("AUTH_REQUIRED",m.NEXT_STEPS["AUTH_REQUIRED"]))
        self.assertNotIn("next",asyncio.run(m._tool(m.get_capabilities)()))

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

class PlatformParityTests(unittest.TestCase):
    def setUp(self):
        m.READ_CACHE.clear(); m.XHS_CACHE.clear(); m.WEIXIN_CACHE.clear()

    def call(self, fn, *args, rows=None, **kwargs):
        """Run a tool against a synthetic upstream; returns (output, argv lists)."""
        payload = json.dumps({"ok": True, "data": rows if rows is not None else [{"id": "1", "title": "t"}]}).encode()
        with patch.object(m, "execute", return_value=(0, payload, b"")) as run:
            out = fn(*args, **kwargs)
        return out, [c.args[0][2:] for c in run.call_args_list]

    def test_cache_expires_and_drops_the_least_recently_used(self):
        cache = m.TTLCache(2, 10)
        with patch.object(m.time, "monotonic", side_effect=lambda: now[0]):
            now = [0.0]
            cache.put("a", 1); cache.put("b", 2)
            cache.put("a", 3)  # a refreshed entry is no longer the oldest
            cache.put("c", 4)
            self.assertEqual([cache.fresh(k) for k in "abc"], [3, None, 4])
            now[0] = 10.0
            self.assertIsNone(cache.fresh("a"))

    def test_filters_reach_the_cli(self):
        window = ["--window", "background", "-f", "json"]
        cases = [
            (("x", "q", 3, "latest"), {}, ["twitter", "search", "q", "--limit", "3", "--product", "live", *window]),
            (("x", "q", 3), {"author": "@example", "content_type": "video"},
             ["twitter", "search", "q", "--limit", "3", "--has", "videos", "--from", "example", *window]),
            (("xiaohongshu", "q", 3, "popular", "week"), {},
             ["xiaohongshu", "search", "q", "--limit", "3", "--sort", "most-liked", "--publish-time", "week", *window]),
            (("reddit", "q", 3, "latest", "day"), {"community": "test"},
             ["reddit", "search", "q", "--limit", "3", "--sort", "new", "--time", "day", "--subreddit", "test", *window]),
            (("bilibili", "q", 3), {"page": 2}, ["bilibili", "search", "q", "--limit", "3", "--page", "2", *window]),
            (("bilibili", "q", 3), {"time_range": "week"},
             ["bilibili", "search", "q", "--limit", "3", "--within-days", "7", *window]),
            (("hackernews", "q", 3, "latest"), {}, ["hackernews", "search", "q", "--limit", "3", "--sort", "date", "-f", "json"]),
        ]
        for args, kwargs, expected in cases:
            out, argv = self.call(m.search_platform, *args, **kwargs)
            self.assertTrue(out["success"], args)
            self.assertEqual(argv, [expected])
        _, argv = self.call(m.search_platform, "x", "q", time_range="week")
        self.assertRegex(argv[0][2], r"^q since:\d{4}-\d{2}-\d{2}$")

    def test_unsupported_filters_are_refused_not_ignored(self):
        for kwargs in ({"platform": "douyin", "sort": "latest"}, {"platform": "xiaohongshu", "time_range": "year"},
                       {"platform": "youtube", "author": "a"}, {"platform": "x", "page": 2},
                       {"platform": "weixin", "sort": "latest"}):
            out, argv = self.call(m.search_platform, query="q", **kwargs)
            self.assertEqual(out["error"], "UNSUPPORTED_FILTER", kwargs)
            self.assertIn("max_limit", out["supported"])
            self.assertEqual(argv, [])
        for kwargs in ({"author": "--profile"}, {"limit": 51}, {"page": 0}, {"page": True}):
            out, argv = self.call(m.search_platform, "x", "q", **kwargs)
            self.assertEqual((out["error"], argv), ("INVALID_ARGUMENTS", []), kwargs)

    def test_short_list_and_kept_fields(self):
        rows = [{"id": "1", "text": "t", "is_retweet": True, "cookie": "secret",
                 "quoted_tweet": {"id": "2", "text": "quoted", "url": "https://x.com/a/status/2"}}]
        out, _ = self.call(m.get_user_posts, "x", "example", 5, "latest", rows=rows)
        self.assertIn("fewer_rows_than_requested", out["missing_fields"])
        self.assertTrue(out["data"][0]["is_retweet"])
        self.assertEqual(out["data"][0]["quoted_tweet"]["text"], "quoted")
        self.assertNotIn("secret", str(out))

    def test_x_comments_exclude_post_and_parents_and_mark_author(self):
        rows = [{"id": "50", "author": "parent", "text": "p"}, {"id": "100", "author": "a", "text": "post"},
                {"id": "101", "author": "a", "text": "thread"}, {"id": "102", "author": "b", "text": "reply"}]
        out, argv = self.call(m.read_comments, "https://x.com/a/status/100", 5, rows=rows)
        self.assertEqual([(r["id"], r["is_author"]) for r in out["data"]], [("101", True), ("102", False)])
        self.assertEqual(argv[0][:5], ["twitter", "thread", "100", "--limit", "10"])
        out, _ = self.call(m.read_comments, "https://x.com/a/status/999", 5, rows=rows)
        self.assertEqual(out["error"], "TARGET_NOT_VERIFIED")

    def test_comments_nested_replies_and_limits(self):
        url = "https://www.reddit.com/r/test/comments/1abc23/t/"
        rows = [{"type": "L0", "text": str(i)} for i in range(9)]
        out, argv = self.call(m.read_comments, url, 2, True, rows=rows)
        self.assertEqual(argv[0][:7], ["reddit", "read", "1abc23", "--limit", "2", "--depth", "3"])
        self.assertEqual(len(out["data"]), 9)  # nested rows are not cut at the top-level limit
        out, argv = self.call(m.read_comments, "https://www.youtube.com/watch?v=abcdefghijk", 2, True)
        self.assertEqual((out["error"], argv), ("UNSUPPORTED_FILTER", []))
        _, argv = self.call(m.read_comments, "https://www.douyin.com/video/7000000000000000000", 2, rows=[{"text": "a"}, {"text": "b"}])
        self.assertEqual(argv[0][:7], ["douyin", "comments", "7000000000000000000", "--limit", "2", "--timeout", "25"])

    def test_x_article_is_read_behind_a_bare_link_post(self):
        post = {"id": "7", "url": "https://x.com/a/status/7", "author": "a", "text": "https://t.co/abc",
                "created_at": "2026-12-01", "has_media": False}
        article = {"title": "T", "author": "a", "content": "body", "url": post["url"]}
        replies = [(0, json.dumps({"ok": True, "data": [d]}).encode(), b"") for d in (post, article)]
        with patch.object(m, "execute", side_effect=replies[1:]) as run, patch.object(m._x, "execute", side_effect=replies[:1]):
            out = m.read_url(post["url"])
        self.assertEqual(run.call_args.args[0][2:5], ["twitter", "article", post["url"]])
        self.assertEqual((out["data"]["title"], out["data"]["text"], out["data"]["published_at"]), ("T", "body", "2026-12-01"))
        # A failed article read must not lose the verified post.
        with patch.object(m, "execute", return_value=(1, b"{}", b"")), patch.object(m._x, "execute", side_effect=replies[:1]):
            out = m.read_url(post["url"])
        self.assertEqual((out["success"], out["data"]["text"]), (True, "https://t.co/abc"))

    def test_long_bodies_and_transcripts_page_without_refetching(self):
        body = "".join(chr(0x4e00 + i % 500) for i in range(m.MAX_TEXT * 2 + 5))
        page = m.fetch_local.FetchedPage(body, "text/plain", "https://example.com/long")
        with patch.object(m, "fetch_public", return_value=(page, page.final_url)) as fetch:
            first = m.read_url(page.final_url)
            text, out = first["data"]["text"], first
            while "next_offset" in out:
                self.assertIn("truncated_text", out["missing_fields"])
                out = m.read_url(page.final_url, offset=out["next_offset"])
                text += out["data"]["text"]
            beyond = m.read_url(page.final_url, offset=10 ** 7)
            fetch.assert_called_once()
        self.assertEqual(text, body)
        self.assertNotIn("truncated_text", out["missing_fields"])
        self.assertEqual(beyond["error"], "OFFSET_OUT_OF_RANGE")
        lines = [{"index": i, "from": f"{i}s", "content": f"line {i}"} for i in range(m.PAGE_ROWS + 30)]
        first, argv = self.call(m.read_url, "https://www.bilibili.com/video/BVabcdefghij?p=2", lang="ai-zh", rows=lines)
        self.assertEqual(argv[0][:7], ["bilibili", "subtitle", "BVabcdefghij", "--lang", "ai-zh", "--page", "2"])
        rest, argv = self.call(m.read_url, "https://www.bilibili.com/video/BVabcdefghij?p=2", offset=first["next_offset"], lang="ai-zh")
        self.assertEqual((len(first["data"]) + len(rest["data"]), argv), (len(lines), []))
        for bad in ({"offset": -1}, {"offset": True}, {"lang": "--x"}):
            self.assertEqual(m.read_url("https://example.com/", **bad)["error"], "INVALID_ARGUMENTS")

    def test_video_metadata_and_channel_are_records(self):
        rows = [{"field": "title", "value": "T"}, {"field": "publishDate", "value": "2026-12-01"}, {"field": "cookie", "value": "secret"}]
        out, argv = self.call(m.read_media, "https://youtu.be/abcdefghijk", rows=rows)
        self.assertEqual(out["data"], {"title": "T", "publishDate": "2026-12-01"})
        self.assertEqual(argv[0][:2], ["youtube", "video"])
        rows = [{"field": "name", "value": "C"}, {"field": "---", "value": "--- Recent Videos ---"},
                {"field": "V", "value": "1:03 | C | https://www.youtube.com/watch?v=abcdefghijk"}]
        out, _ = self.call(m.get_user_posts, "youtube", "@example", rows=rows)
        self.assertEqual(out["data"]["recent_videos"], [{"title": "V", "duration": "1:03", "url": "https://www.youtube.com/watch?v=abcdefghijk"}])

    def test_trending_and_community(self):
        out, argv = self.call(m.get_trending, "v2ex", 3)
        self.assertEqual(argv, [["v2ex", "hot", "--limit", "3", "-f", "json"]])
        out, argv = self.call(m.get_trending, "reddit", 3, "test", "latest")
        self.assertEqual(argv[0][:7], ["reddit", "subreddit", "test", "--limit", "3", "--sort", "new"])
        for args in (("reddit", 3, "../x"), ("shell",)):
            out, argv = self.call(m.get_trending, *args)
            self.assertEqual((out["error"], argv), ("INVALID_ARGUMENTS", []))
        self.assertEqual(self.call(m.get_trending, "x", 3, "test")[0]["error"], "UNSUPPORTED_FILTER")

    def test_upstream_errors_are_specific_and_empty_is_not_a_failure(self):
        for error, expected in [({"code": "COMMAND_EXEC", "message": "HTTP 429: private"}, "RATE_LIMITED"),
                                ({"code": "COMMAND_EXEC", "message": "HTTP 404: private"}, "NOT_FOUND"),
                                ({"code": "COMMAND_EXEC", "message": "private"}, "COMMAND_EXEC"),
                                ({"code": "LOGIN_WALL", "message": "private"}, "LOGIN_WALL")]:
            with patch.object(m, "execute", return_value=(1, json.dumps({"ok": False, "error": error}).encode(), b"")):
                for platform in ("x", "youtube"):
                    out = m.search_platform(platform, "q")
                    self.assertEqual(out["error"], expected)
                    self.assertNotIn("private", str(out))
        with patch.object(m, "execute", return_value=(66, b'{"ok":false,"error":{"code":"EMPTY_RESULT"}}', b"")):
            out = m.search_platform("youtube", "q")
        self.assertEqual((out["data"], out["missing_fields"]), ([], ["unverified_empty"]))

    def test_short_links_stay_on_their_own_platform(self):
        from unittest.mock import MagicMock
        def follow(url, location):
            conn = MagicMock(); res = conn.getresponse.return_value
            res.status = 302; res.getheader.return_value = location
            with patch.object(m, "public_addresses", return_value=["8.8.8.8"]), patch.object(m, "PinnedHTTPS", return_value=conn) as pinned:
                try: return m.route(url), pinned.call_count
                except ValueError as exc: return str(exc), pinned.call_count
        self.assertEqual(follow("http://b23.tv/abc", "https://www.bilibili.com/video/BVabcdefghij?p=1"), (("bilibili", "BVabcdefghij"), 1))
        routed, _ = follow("https://xhslink.com/a/abc", SIGNED)
        self.assertEqual((routed[0], "xsec_token" in routed[1]), ("xiaohongshu", True))
        for location in ("https://evil.example/", "https://127.0.0.1/", None):
            routed, calls = follow("https://b23.tv/abc", location)
            self.assertIsInstance(routed, str)
            self.assertEqual(calls, 1)

    def test_signed_weixin_result_is_usable_but_never_returned(self):
        from unittest.mock import MagicMock
        signed = "https://mp.weixin.qq.com/s?src=11&timestamp=1&ver=1&signature=synthetic-value&new=1"
        out, _ = self.call(m.search_platform, "weixin", "q", 1, page=2, rows=[{"title": "t", "url": signed}])
        bare = out["data"][0]["url"]
        self.assertNotIn("synthetic-value", str(out))
        self.assertEqual(m.route(bare), ("weixin", signed))
        # WeChat may answer with its verification page; that is a block, not a malformed URL.
        conn = MagicMock(); res = conn.getresponse.return_value
        res.status = 302; res.getheader.return_value = "https://mp.weixin.qq.com/mp/wappoc_appmsgcaptcha?poc_token=synthetic-value"
        with patch.object(m, "public_addresses", return_value=["8.8.8.8"]), patch.object(m, "PinnedHTTPS", return_value=conn) as pinned:
            out = m.read_url(bare)
        self.assertEqual((out["error"], pinned.call_count), ("SECURITY_BLOCK", 1))
        self.assertNotIn("synthetic-value", str(out))

    def test_weixin_follows_skill_route_then_opencli(self):
        article = {"title": "a", "url": "https://mp.weixin.qq.com/s/example", "summary": "s"}
        other = {"title": "b", "url": "https://mp.weixin.qq.com.evil.example/s/x", "summary": "s"}
        def run(results, **kwargs):
            with patch.object(m, "search_disabled", return_value=False), patch.object(m, "keyed_configured", return_value=True), \
                    patch.object(m, "keyed_search", side_effect=results) as keyed, \
                    patch.object(m, "opencli", return_value=m.result("opencli/weixin/search", [article])) as cli:
                return m.search_platform("weixin", "q", 3, **kwargs), keyed, cli
        order = search_routes.ROUTES["weixin"]
        out, keyed, cli = run([([article], "OK")])
        self.assertEqual((out["source"], keyed.call_args.args[0]), (order[0], order[0]))
        self.assertIn("mp.weixin.qq.com", keyed.call_args.args[3])
        cli.assert_not_called()
        out, keyed, cli = run([(None, "QUOTA_EXCEEDED"), ([other], "OK")])
        self.assertEqual([c.args[0] for c in keyed.call_args_list], list(order))
        self.assertEqual([c.get("error") for c in out["fallback_chain"]], ["QUOTA_EXCEEDED", "NO_MATCHING_DOMAIN", None])
        cli.assert_called_once()
        out, _, cli = run([(None, "OUTCOME_UNKNOWN")])
        self.assertEqual(out["error"], "OUTCOME_UNKNOWN"); cli.assert_not_called()
        out, _, cli = run([(None, "QUOTA_EXCEEDED")], time_range="week")
        self.assertEqual(out["error"], "UNSUPPORTED_FILTER"); cli.assert_not_called()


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

    def run_filtered(self, results, **kwargs):
        import asyncio
        from unittest.mock import AsyncMock
        calls = []
        def fake(provider, q, n, extra=()):
            calls.append((provider, q, extra))
            return results(provider)
        configured = kwargs.pop("configured", True)
        with patch.object(m, "search_disabled", return_value=False), patch.object(m, "keyed_configured", return_value=configured), \
                patch.object(m, "keyed_search", side_effect=fake), \
                patch.object(m, "keyless_search", new=AsyncMock(side_effect=keyless_ok)) as anon:
            return asyncio.run(m.search_web("q", 3, **kwargs)), calls, anon

    def test_web_filters_reach_capable_providers_and_rows_are_verified(self):
        hit = {**ROW, "url": "https://docs.example.com/a"}
        out, calls, _ = self.run_filtered(lambda p: ([ROW, hit, {**ROW, "url": "https://notdocs.example.com.evil.org/"}], "OK"),
                                          include_domains=["docs.example.com"], time_range="week")
        self.assertEqual(out["data"], [hit])
        self.assertEqual(calls, [("exa", "q", ("--days", "7", "--include-domain", "docs.example.com"))])
        out, calls, _ = self.run_filtered(lambda p: ([ROW], "OK"), include_domains=["other.org"], region="china")
        self.assertFalse(out["success"])
        errors = {c["provider"]: c["error"] for c in out["fallback_chain"]}
        self.assertEqual((errors["anysearch"], errors["tavily"]), ("UNSUPPORTED_FILTER", "NO_MATCHING_DOMAIN"))
        self.assertNotIn("anysearch", [c[0] for c in calls])

    def test_filtered_search_never_uses_unfiltered_anonymous_endpoints(self):
        out, calls, anon = self.run_filtered(lambda p: (None, "RATE_LIMITED"), configured=False, time_range="day")
        self.assertFalse(out["success"])
        anon.assert_not_called()
        self.assertEqual([c[0] for c in calls], ["keenable", "ddg"])

    def test_pinned_provider_and_invalid_filters(self):
        out, calls, _ = self.run_filtered(lambda p: ([ROW], "OK"), configured=False, provider="wikipedia")
        self.assertEqual((out["source"], [c[0] for c in calls]), ("wikipedia", ["wikipedia"]))
        out, calls, anon = self.run_filtered(lambda p: ([ROW], "OK"), configured=False, provider="doubao")
        self.assertEqual((out["error"], calls, anon.call_count), ("KEY_NOT_CONFIGURED", [], 0))
        for kwargs in ({"provider": "shell"}, {"include_domains": ["https://a.com"]}, {"include_domains": ["a.com --x"]},
                       {"time_range": "hour"}, {"mode": "all"}):
            out, calls, _ = self.run_filtered(lambda p: ([ROW], "OK"), **kwargs)
            self.assertEqual((out["error"], calls), ("INVALID_ARGUMENTS", []), kwargs)
        self.assertEqual(self.run_filtered(None, mode="multi", time_range="day")[0]["error"], "UNSUPPORTED_FILTER")

    def test_multi_mode_merges_and_reports_channels(self):
        import asyncio
        payload = {"results": [{"title": "t", "url": "https://example.com/a?token=fixture", "snippet": "s",
                                "sources": [{"provider": "exa", "rank": 1}]}],
                   "channels": [{"provider": "exa", "status": "ok", "count": 1, "error": None},
                                {"provider": "ddg", "status": "failed", "count": 0, "error": {"code": "RATE_LIMITED", "message": "fixture"}}]}
        with patch.object(m, "execute", return_value=(0, json.dumps(payload).encode(), b"")) as run:
            out = asyncio.run(m.search_web("q", 3, "china", mode="multi"))
        self.assertEqual(run.call_args.args[0][2:5], ["multi", "--group", "china"])
        self.assertEqual(out["data"][0]["sources"], [{"provider": "exa", "rank": 1}])
        self.assertEqual(out["channels"][1], {"provider": "ddg", "status": "failed", "count": 0, "error": "RATE_LIMITED"})
        self.assertNotIn("fixture", str(out))
        # The assembled command must satisfy the real CLI parser, not only the mock.
        cli = m._web_search_module()
        with patch.object(cli, "run_multi_cmd", return_value=0) as parsed:
            self.assertEqual(cli.main(run.call_args.args[0][2:]), 0)
        self.assertEqual(parsed.call_args.args[0].group, "china")
        with patch.object(m, "execute", return_value=(2, b"", b"usage error fixture")):
            self.assertEqual(m.multi_search("q", 3, "china")["error"], "EXECUTION_FAILED")

    def test_filter_arguments_satisfy_the_real_cli_parser(self):
        cli = m._web_search_module()
        providers = (*search_routes.KEYED_PROVIDERS, *search_routes.KEYLESS_PROVIDERS)
        checked = 0
        for provider in providers:
            for time_range in ("any", *search_routes.TIME_RANGES):
                for include, exclude in (((), ()), (("a.com",), ()), (("a.com", "b.com"), ()), ((), ("a.com", "b.com"))):
                    translated = search_routes.filter_args(provider, time_range, include, exclude)
                    if translated is None:
                        continue
                    with patch.dict(cli.SEARCH_DISPATCH, {provider: lambda args, guard: ([], {}, "anonymous", "none")}), \
                            patch.object(sys, "stderr"), patch.object(sys, "stdout"):
                        self.assertEqual(cli.main([provider, *translated[0], "q"]), 0, (provider, translated))
                    checked += 1
        self.assertGreater(checked, 50)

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
