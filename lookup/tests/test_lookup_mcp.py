import sys
from pathlib import Path
from unittest.mock import patch
import unittest

sys.path.insert(0, str(Path(__file__).parents[1] / "scripts"))
import lookup_mcp as m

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

if __name__=="__main__":
    unittest.main()
