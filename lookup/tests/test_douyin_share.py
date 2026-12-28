import argparse
import json
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import douyin_read as cli
import douyin_share as dy
import lookup_mcp as m

WORK = "9123456789012345678"
OTHER = "9123456789012345679"
TITLE = "示例 ABC 这是一篇长文"
SHARE = "1:/ a@B.cD 01/01 【" + TITLE + "】长按复制打开抖音，即可阅读文章 ǚǚFakeValue98765ŠŠ"
URL = "https://www.douyin.com/article/" + WORK
SHORT = "https://v.douyin.com/aB_c-123/"
ROW = {"aweme_id": WORK, "title": TITLE, "author": "合成", "created": 123, "text": "第一段\n\n结束\n", "status": "article"}


def response(*rows):
    return 0, json.dumps({"ok": True, "data": list(rows)}).encode(), b""


class ShareTest(unittest.TestCase):
    def test_pure_code_no_search_or_disclosure(self):
        obfuscated = "1- a@b.Cd :0pm 01/01 【" + TITLE + "】长按复:/ 制打开抖音，即可阅读文章 ˇˇFakeValue98765︽︽"
        for text in [SHARE, SHARE.replace("ǚǚ", "︽︽").replace("ŠŠ", "︽︽"), obfuscated]:
            parsed = dy.parse(text)
            self.assertEqual((parsed.title, parsed.code, parsed.article), (TITLE, "FakeValue98765", True))
            with patch.object(m, "execute") as run, patch.object(m, "fetch_public") as fetch:
                out = m.read_url(text)
            self.assertEqual(out["error"], "DOUYIN_SHARE_UNRESOLVED")
            self.assertFalse(out["identity_verified"])
            self.assertNotIn(parsed.code, repr(out) + repr(parsed))
            run.assert_not_called()
            fetch.assert_not_called()

    def test_duplicate_or_invalid(self):
        for value in [SHARE + " ︽︽BadFake98765︽︽", SHARE + " " + SHORT + " " + URL,
                      URL + "?modal_id=" + OTHER, URL + "?modal_id=" + WORK + "&modal_id=" + WORK,
                      SHARE + " https://www.douyin.com.evil.invalid/article/" + WORK,
                      SHARE + " https://name@www.douyin.com/video/" + WORK,
                      "https://v.douyin.com/bad/extra", "http://www.douyin.com/video/" + WORK,
                      SHARE + "\0", "【测试】长按复制打开抖音，即可阅读文章"]:
            with self.subTest(value=value), patch.object(m, "execute") as run, patch.object(m, "fetch_public") as fetch:
                self.assertFalse(m.read_url(value)["success"])
                run.assert_not_called()
                fetch.assert_not_called()

    def test_link_formats(self):
        for value in [URL + "?utm_source=test", "https://www.douyin.com/?modal_id=" + WORK,
                      "https://www.douyin.com/note/" + WORK, "https://www.douyin.com/video/" + WORK,
                      "https://m.douyin.com/share/video/" + WORK + "/",
                      "https://m.iesdouyin.com/share/article/" + WORK + "/",
                      "https://www.douyin.com:443/video/" + WORK,
                      "https://www.iesdouyin.com/share/slides/" + WORK + "/",
                      "复制打开抖音，看看【一条介绍】 " + URL + "，末尾",
                      "复制此链接，打开Dou音搜索 " + URL + "复制此链接"]:
            self.assertEqual(dy.parse(value).target, WORK)
        tight_short = dy.parse("复制此链接，打开Dou音搜索，" + SHORT + "直接观看视频")
        self.assertEqual((tight_short.kind, tight_short.target), ("short", SHORT))
        # CJK reduplication or ordinary punctuation around an ASCII span is not a share code.
        prose_url = dy.parse("复制打开抖音，看看FakeValue98765好好 --Another12345-- " + URL)
        self.assertEqual(prose_url.code, "")
        self.assertEqual(prose_url.target, WORK)
        # Tabs in titles are normalized to spaces so downstream adapter validation succeeds.
        tab_share = dy.parse("【示例\t标题】长按复制打开抖音，即可阅读文章 ǚǚFakeValue98765ŠŠ")
        self.assertEqual(tab_share.title, "示例 标题")
        self.assertIsNone(dy.parse("https://example.com"))
        self.assertIsNone(dy.parse("https://example.com/page?note=抖音复制"))
        self.assertIsNone(dy.parse("https://[bad"))

    def test_redirect_allowlist_before_dns(self):
        for target, allowed in [("https://www.iesdouyin.com/share/note/" + WORK + "/?foo=x", True),
                                ("https://www.douyin.com/", False), ("https://other.invalid/", False),
                                ("http://www.douyin.com/video/" + WORK, False),
                                ("https://127.0.0.1/", False), ("https://www.douyin.com.evil.invalid/", False)]:
            with self.subTest(target=target), patch.object(m, "public_addresses", return_value=["8.8.8.8"]) as dns, \
                    patch.object(m, "PinnedHTTPS") as https, patch.object(m, "execute", return_value=response(ROW)) as run:
                res = https.return_value.getresponse.return_value
                res.status = 302
                res.getheader.return_value = target
                out = m.read_url("复制打开抖音 " + SHORT + "?track=ignored")
                dns.assert_called_once_with("v.douyin.com")
                self.assertEqual(https.return_value.request.call_args.args[1], "/aB_c-123/")
                self.assertEqual(out["success"], allowed)
                self.assertEqual(run.call_count, int(allowed))

    def test_search_results_never_prove_a_code(self):
        rows = [{"desc": TITLE, "aweme_id": WORK}, {"desc": "其他", "aweme_id": OTHER}]
        with patch.object(m, "execute", return_value=response(*rows)) as run:
            out = m.read_url(SHARE, douyin_discover=True)
            self.assertEqual(run.call_count, 1)
            self.assertNotIn("FakeValue", repr(run.call_args))
            self.assertIn("title:" + TITLE, run.call_args.args[0])
            self.assertFalse(out["success"])
            self.assertEqual([r["aweme_id"] for r in out["candidates"]], [WORK])

    def test_login_or_security_no_second_route(self):
        for error in ("AUTH_REQUIRED", "SECURITY_BLOCK", "BROWSER_CONNECT", "OUTCOME_UNKNOWN"):
            with patch.object(m, "execute", return_value=(1, json.dumps({"error":{"code":error}}).encode(), b"")) as proc:
                self.assertEqual(m.read_url(SHARE, douyin_discover=True)["error"], error)
                proc.assert_called_once()

    def test_article_page_uses_its_own_path_and_preserves_paragraphs(self):
        body = "合成首段\n\n" * 6000 + "署名"
        with patch.object(m, "execute", return_value=response(dict(ROW, status="article_dom", text=body))) as run:
            out = m.read_url(URL)
            self.assertIn("article:" + WORK, run.call_args.args[0])
            self.assertEqual(out["status"], "ok")
            self.assertEqual(out["evidence_scope"], "article_rendered_text")
            self.assertEqual(out["data"]["text"], body)
            self.assertEqual(out["data"]["url"], URL)
            self.assertEqual(out["data"]["characters"], len(body))

    def test_markdown_not_generic_snippet(self):
        body = "甲\n\n" * 18000 + "末尾\n"
        with patch.object(m, "execute", return_value=response(dict(ROW, text=body, cookie="private", token="private"))):
            out = m.read_url(SHARE + "\n" + URL)
        self.assertEqual(out["status"], "partial")
        self.assertFalse(out["identity_verified"])
        self.assertIn("code_binding_unverified", out["missing_fields"])
        self.assertEqual(out["data"]["url"], URL)
        self.assertEqual(out["data"]["text"], body)
        self.assertNotIn("private", repr(out))
        self.assertEqual(out["data"]["characters"], len(body))
        self.assertFalse(out["truncated"])

    def test_video_fallback_only_for_uninstalled_adapter(self):
        with patch.object(m, "opencli", side_effect=[m.fail("test", "DOUYIN_ADAPTER_MISSING"),
                                                   m.result("legacy", [{"desc": "metadata"}])]) as action:
            out = m.read_url(URL.replace("article", "video"))
            self.assertEqual(out["source"], "legacy")
            self.assertEqual(action.call_count, 2)
        with patch.object(m, "opencli", return_value=m.fail("test", "AUTH_REQUIRED")) as action:
            self.assertEqual(m.read_url(URL.replace("article", "video"))["error"], "AUTH_REQUIRED")
            action.assert_called_once()

    def test_identity_missing_preview_or_size(self):
        for delta, code in [({"aweme_id": OTHER}, "ARTICLE_ID_MISMATCH"),
                            ({"title": "同题改编"}, "ARTICLE_TITLE_MISMATCH"),
                            ({"status": "preview"}, "ARTICLE_PREVIEW_ONLY"),
                            ({"text": "字" * 499}, "ARTICLE_PREVIEW_ONLY"),
                            ({"text": "字" * 200001}, "OUTPUT_TOO_LARGE"),
                            ({"text": ""}, "ARTICLE_BODY_UNAVAILABLE")]:
            with patch.object(m, "execute", return_value=response(dict(ROW, **delta))):
                self.assertEqual(m.read_url(SHARE + " " + URL)["error"], code)
        with patch.object(m, "execute", return_value=response({"aweme_id": WORK, "desc": "文字"})):
            self.assertEqual(m.read_url(URL)["error"], "ARTICLE_BODY_UNAVAILABLE")
            self.assertEqual(m.read_url(URL.replace("article", "video"))["status"], "partial")
        with patch.object(m, "execute", return_value=response(dict(ROW, created=None))):
            self.assertEqual(m.read_url(URL)["missing_fields"], ["created"])

    def test_provider_distinguishes_article_and_work(self):
        for item in [{"share_info":{"aweme_id":WORK,"article_id":OTHER}}, {"item_id":int(WORK)},
                     {"schema":"snssdk1128://aweme/detail/" + WORK}]:
            self.assertEqual(dy.provider_item({"code":200,"data":item}), WORK)
        for item in [{"aweme_id":WORK,"share_info":{"item_id":OTHER}}, {"article_id":WORK}, {"user_id":WORK}, {"group_id":WORK}]:
            with self.assertRaises(ValueError):
                dy.provider_item({"code":200,"data":item})

    def test_local_resolver_requires_explicit_choice_and_key(self):
        args = argparse.Namespace(tikhub=False, discover=False)
        with patch.object(m, "public_addresses") as dns, patch.object(m, "execute") as run:
            self.assertFalse(cli.run(args, SHARE, "unused")["success"])
            args.tikhub = True
            with self.assertRaisesRegex(ValueError, "SHARE_PROVIDER_KEY_REQUIRED"):
                cli.run(args, SHARE, "")
            dns.assert_not_called()
            run.assert_not_called()

    def test_provider_data_minimized_and_no_redirect(self):
        with patch.object(m, "public_addresses", return_value=["8.8.8.8"]), patch.object(m, "PinnedHTTPS") as client, \
                patch.object(m, "execute", return_value=response(ROW)) as run:
            res = client.return_value.getresponse.return_value
            res.status = 302
            with self.assertRaisesRegex(ValueError, "SHARE_PROVIDER_ERROR"):
                cli.resolve_tikhub(SHARE, "synthetic")
            client.return_value.request.assert_called_once()
            res.status = 200
            res.read.return_value = json.dumps({"code":200,"data":{"aweme_id":WORK, "sharer":"private"}}).encode()
            out = cli.run(argparse.Namespace(tikhub=True, discover=False), SHARE, "synthetic")
            self.assertEqual(out["data"]["text"], ROW["text"])
            self.assertNotIn("private", repr(out))
            self.assertNotIn("synthetic", repr(run.call_args))

    def test_article_short_link_and_read_media_routing(self):
        with patch.object(m, "public_addresses", return_value=["8.8.8.8"]), \
                patch.object(m, "PinnedHTTPS") as https, \
                patch.object(m, "execute", return_value=response(dict(ROW, status="article_dom", has_media=True))) as run:
            res = https.return_value.getresponse.return_value
            res.status = 302
            res.getheader.return_value = "https://www.iesdouyin.com/share/video/" + WORK + "/"
            out = m.read_url("【" + TITLE + "】长按复制打开抖音，即可阅读文章 " + SHORT)
            self.assertIn("article:" + WORK, run.call_args.args[0])
            self.assertEqual(out["status"], "partial")
            self.assertIn("article_media_omitted", out["missing_fields"])
        with patch.object(m, "public_addresses", return_value=["8.8.8.8"]), \
                patch.object(m, "PinnedHTTPS") as https, \
                patch.object(m, "execute", return_value=response({"aweme_id": WORK, "desc": "视频说明"})) as run:
            res = https.return_value.getresponse.return_value
            res.status = 302
            res.getheader.return_value = "https://www.iesdouyin.com/share/video/" + WORK + "/"
            media = m.read_media(SHORT)
            self.assertTrue(media["success"])
            self.assertEqual(media["evidence_scope"], "metadata_or_subtitles_only")
            self.assertEqual(run.call_count, 1)

    def test_login_is_local_pending_not_successful_auth(self):
        with patch.object(m, "execute", return_value=(0,b'{"ok":true,"space":"fixture"}',b"")) as proc:
            out = cli.login()
            self.assertEqual((out["status"], out["space"]), ("login_pending", "fixture"))
            argv = proc.call_args.args[0]
            self.assertTrue(argv[1].endswith("/ego-login.mjs"))
            self.assertEqual(argv[2], "https://www.douyin.com/")
        with patch.object(m, "execute", return_value=(1, b'{"ok":false,"error":{"code":"EGO_SPACE_UNAVAILABLE"}}', b"")):
            self.assertFalse(cli.login()["success"])
        stderr = b'{"error":{"code":"OPENCLI_PROFILE_REJECTED"}}\n'
        with patch.object(m, "execute", return_value=(78, b"non-json stdout", stderr)):
            err = cli.login()
            self.assertFalse(err["success"])
            self.assertEqual(err["error"], "OPENCLI_PROFILE_REJECTED")


if __name__ == "__main__":
    unittest.main()
