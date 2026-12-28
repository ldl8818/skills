#!/usr/bin/env python3
"""Contract: architecture diagrams are re-rendered whenever lookup's version or their source changes."""
import hashlib
from pathlib import Path
import re
import unittest

ROOT = Path(__file__).resolve().parents[1]
ASSETS = ROOT / 'assets'
SOURCES = sorted((ASSETS / 'src').glob('*.html'))
HINT = 'review its content, then run `node assets/src/render.mjs`'


def stamped(png):
    data, position = png.read_bytes(), 8
    while position < len(data):
        size = int.from_bytes(data[position:position + 4], 'big')
        body = data[position + 4:position + 8 + size]
        if body.startswith(b'tEXtlookup-source\0'):
            return body.split(b'\0', 1)[1].decode()
        position += size + 12
    return None


class DiagramTests(unittest.TestCase):
    def test_every_diagram_matches_the_current_version_and_source(self):
        version = 'v' + re.search(r'^\s+version: "([^"]+)"', (ROOT / 'SKILL.md').read_text(), re.M)[1]
        self.assertEqual({path.stem for path in SOURCES}, {path.stem for path in ASSETS.glob('*.png')})
        for source in SOURCES:
            with self.subTest(diagram=source.stem):
                expected = hashlib.sha256((version + '\n' + source.read_text()).encode()).hexdigest()
                self.assertEqual(stamped(ASSETS / (source.stem + '.png')), expected, f'{source.stem} is outdated: {HINT}')

    def test_sources_hold_nothing_that_silently_goes_stale(self):
        for source in SOURCES:
            with self.subTest(diagram=source.stem):
                body = source.read_text().split('<body>')[1]
                self.assertIn('{{version}}', body)
                self.assertNotRegex(body, r'\d+\.\d+\.\d+', 'no written-out versions')
                for name in re.findall(r'<code>([^<]+)</code>', body):
                    self.assertTrue((ROOT / name).is_file(), f'{name} no longer exists')


if __name__ == '__main__':
    unittest.main()
