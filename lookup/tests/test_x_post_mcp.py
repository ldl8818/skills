import importlib.util
from pathlib import Path
import unittest
from unittest.mock import patch

spec = importlib.util.spec_from_file_location("lookup_x_mcp", Path(__file__).parents[1] / "scripts" / "x-post-mcp.py")
mod = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mod)


class XPostTests(unittest.TestCase):
    def setUp(self):
        self.row = {"id": "123", "url": "https://x.com/example/status/123", "author": "example",
                    "text": "Example post", "created_at": "2025-01-01", "has_media": False}

    def test_valid_urls(self):
        for url in ("https://x.com/example/status/123?s=46", "https://twitter.com/i/web/status/123"):
            self.assertEqual(mod.post_id(url), "123")

    def test_reject_untrusted_urls(self):
        with patch.object(mod.subprocess, "run") as run:
            for url in ("https://x.com.evil.test/example/status/123", "file:///etc/passwd",
                        "https://x.com@evil.test/example/status/123", "https://x.com/example/status/123;ls",
                        "https://x.com/example/status/123\n"):
                self.assertFalse(mod.read_x_post(url)["success"])
            run.assert_not_called()

    def test_exact_post_not_first_reply(self):
        reply = dict(self.row, id="456", url="https://x.com/example/status/456")
        result = mod.normalize({"ok": True, "data": [reply, self.row]}, "123")
        self.assertTrue(result["success"])
        self.assertEqual(result["post_id"], "123")

    def test_wrong_target_and_outer_error(self):
        self.assertFalse(mod.normalize({"ok": True, "data": [self.row]}, "456")["success"])
        self.assertFalse(mod.normalize({"ok": False, "data": [self.row]}, "123")["success"])

    def test_quote_media_and_missing_time(self):
        quote = dict(self.row, id="456", url="https://x.com/example/status/456")
        row = dict(self.row, created_at=None, quoted_tweet=quote, has_media=True,
                   media_urls=["https://pbs.twimg.com/media/example.jpg", "https://video.twimg.com/example.mp4", "https://evil.test/secret"])
        result = mod.normalize({"ok": True, "data": [row]}, "123")
        self.assertEqual(result["quoted_post"]["post_id"], "456")
        self.assertEqual(len(result["images"]), 1)
        self.assertEqual(len(result["videos"]), 1)
        self.assertIn("published_at", result["missing_fields"])
        self.assertIn("media", result["missing_fields"])

    def test_incomplete(self):
        self.assertFalse(mod.normalize({"ok": True, "data": [dict(self.row, text="")]}, "123")["success"])


if __name__ == "__main__":
    unittest.main()
