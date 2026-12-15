#!/usr/bin/env python3
"""Unit tests for lookup/scripts/search_results.py."""

from __future__ import annotations

import base64
import json
import os
from pathlib import Path
import sys
import tempfile
import time
import unittest
from urllib.parse import quote

SCRIPTS_DIR = Path(__file__).resolve().parents[1] / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import search_results as SR  # noqa: E402


class SearchResultsTests(unittest.TestCase):
    def test_clean_text_strips_html_and_scripts(self):
        raw = "<p>Hello <b>World</b><script>alert(1)</script> &amp; SQLite</p>"
        self.assertEqual(SR.clean_text(raw), "Hello World & SQLite")
        self.assertEqual(SR.clean_text(None), "")
        with self.assertRaises(TypeError):
            SR.clean_text(123)

    def test_canonical_url_unwraps_bing_yahoo_ddg_and_strips_tracking(self):
        target = "https://www.Example.com:443/docs/sqlite/?utm_source=x&fbclid=1&id=42#top"
        expected = "https://example.com/docs/sqlite?id=42"
        self.assertEqual(SR.canonical_url(target), expected)

        # Bing Base64 redirect (a1 + urlsafe base64)
        b64 = base64.urlsafe_b64encode(target.encode("utf-8")).decode("ascii").rstrip("=")
        bing_url = f"https://www.bing.com/ck/a?!&&p=123&u=a1{b64}&ntb=1"
        self.assertEqual(SR.canonical_url(bing_url), expected)

        # DuckDuckGo redirect
        ddg_url = f"//duckduckgo.com/l/?uddg={quote(target, safe='')}&rut=abc"
        self.assertEqual(SR.canonical_url(ddg_url), expected)

        # Yahoo redirect (path RU=.../RK=...)
        yahoo_url = f"https://r.search.yahoo.com/_ylt=1/RV=2/RE=3/RO=10/RU={quote(target, safe='')}/RK=2/RS=abc"
        self.assertEqual(SR.canonical_url(yahoo_url), expected)

        # Reject credentialed and non-HTTP(S) URLs
        with self.assertRaises(ValueError):
            SR.canonical_url("https://alice:secret@example.com/a")
        with self.assertRaises(ValueError):
            SR.canonical_url("javascript:alert(1)")

    def test_merge_items_deduplicates_by_canonical_url_and_keeps_best_snippet(self):
        item1 = SR.normalize_item(
            {"title": "SQLite WAL", "url": "https://www.sqlite.org/wal.html?utm_medium=cpc", "snippet": "Short"},
            "keenable",
            1,
        )
        item2 = SR.normalize_item(
            {
                "title": "SQLite WAL",
                "url": "https://sqlite.org/wal.html",
                "snippet": "A much longer and more informative snippet about WAL mode.",
                "published_at": "2026-01-10",
            },
            "ddg",
            2,
        )
        item3 = SR.normalize_item(
            {"title": "SQLite WAL", "url": "https://docs.python.org/3/library/sqlite3.html", "snippet": "Distinct URL"},
            "bing",
            1,
        )
        merged, removed = SR.merge_items([item1, item2, item3], deduplicate=True)
        self.assertEqual(removed, 1)
        self.assertEqual(len(merged), 2)
        self.assertEqual(merged[0]["id"], 1)
        self.assertEqual(merged[0]["snippet"], "A much longer and more informative snippet about WAL mode.")
        self.assertEqual(merged[0]["published_at"], "2026-01-10")
        self.assertEqual(len(merged[0]["sources"]), 2)
        # Same title, different URL must NOT be merged.
        self.assertEqual(merged[1]["id"], 2)
        self.assertEqual(merged[1]["url"], "https://docs.python.org/3/library/sqlite3.html")

    def test_archive_compact_projection_retention_and_readback(self):
        with tempfile.TemporaryDirectory() as tmp:
            archive_dir = Path(tmp) / "archives"
            long_snippet = "SQLite WAL detail " * 30
            envelope = {
                "service": "multi",
                "query": "sqlite wal",
                "channel_results": {"keenable": [{"id": 1}], "ddg": [{"id": 1}]},
                "results": [
                    {"id": 1, "title": "First", "url": "https://example.com/1", "snippet": long_snippet},
                    {"id": 2, "title": "Second", "url": "https://example.com/2", "snippet": "Second full text"},
                ],
            }
            saved = SR.archive_search_result(envelope, archive_dir=archive_dir, max_keep=3)
            self.assertTrue(saved.is_file())
            self.assertEqual(os.stat(saved).st_mode & 0o777, 0o600)

            # Compact + preview drops channel_results and trims long snippet
            compact = SR.project_search_view(
                {**envelope, "archive_file": str(saved)},
                view="compact",
                content_mode="preview",
                preview_chars=80,
            )
            self.assertNotIn("channel_results", compact)
            self.assertTrue(compact["results"][0].get("snippet_truncated"))
            self.assertLessEqual(len(compact["results"][0]["snippet"]), 83)

            # Content none omits snippet completely
            none_view = SR.project_search_view(envelope, view="compact", content_mode="none")
            self.assertNotIn("snippet", none_view["results"][0])

            # Readback from compact file follows archive_file pointer and returns FULL unclipped snippet!
            compact_file = Path(tmp) / "compact.json"
            compact_file.write_text(json.dumps(compact), encoding="utf-8")
            read_out = SR.read_archived_items(compact_file, [2, 1])
            self.assertEqual([r["id"] for r in read_out["results"]], [2, 1])
            self.assertEqual(read_out["results"][1]["snippet"], long_snippet)

            # Invalid IDs and missing archive raise ArchiveError
            with self.assertRaises(SR.ArchiveError) as ctx:
                SR.read_archived_items(saved, [99])
            self.assertEqual(ctx.exception.code, "UNKNOWN_RESULT_IDS")
            with self.assertRaises(SR.ArchiveError) as ctx2:
                SR.read_archived_items(Path(tmp) / "missing.json", [1])
            self.assertEqual(ctx2.exception.code, "ARCHIVE_NOT_FOUND")

            # Retention pruning keeps only max_keep newest files
            for idx in range(4):
                time.sleep(0.01)
                SR.archive_search_result(envelope, archive_dir=archive_dir, max_keep=3)
            kept = list(archive_dir.glob("*.json"))
            self.assertEqual(len(kept), 3)


if __name__ == "__main__":
    unittest.main()
