#!/usr/bin/env python3
"""Contract: every place that states a web search order agrees with scripts/search_routes.py.

Docs mark a chain with a hidden `<!-- search-route:<name> -->` (full chain) or
`<!-- search-route-prefix:<name> -->` (leading part only) right before it. The diagram source marks
rows with data-route / data-step. MCP and `multi` must derive from the module, not copy it.
"""

from __future__ import annotations

from html.parser import HTMLParser
import importlib.util
from pathlib import Path
import re
import sys
import unittest

LOOKUP = Path(__file__).resolve().parents[1]
REPO = LOOKUP.parent
SCRIPTS = LOOKUP / "scripts"
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

import search_routes as SR  # noqa: E402

ALIASES = {
    "anysearch": "anysearch",
    "yuanbao": "yuanbao", "腾讯元宝": "yuanbao", "腾讯元宝 wsa": "yuanbao", "元宝": "yuanbao", "元宝 wsa": "yuanbao",
    "doubao": "doubao", "豆包": "doubao", "豆包搜索": "doubao",
    "tavily": "tavily",
    "exa": "exa",
    "keenable": "keenable",
    "ddg": "ddg", "duckduckgo": "ddg",
    "bing": "bing",
    "wikipedia": "wikipedia",
}
NON_API_PREFIXES = ("opencli", "ego-lite")

# Every file that states a search order, and the markers it must carry. A marker that disappears
# fails the test, so a chain cannot silently drop out of the contract.
REQUIRED_MARKERS = {
    "lookup/SKILL.md": {"china", "global", "weixin"},
    "lookup/references/search-routing.md": {"china", "global", "weixin"},
    "lookup/README.md": {"china", "global", "weixin", "prefix:china", "prefix:global"},
    "lookup/references/weixin-article.md": {"weixin"},
    "lookup/references/platform-routing.md": {"weixin"},
}
DIAGRAM_SOURCE = "lookup/assets/src/lookup-routing-architecture.html"

MARKER = re.compile(r"<!-- search-route(-prefix)?:([a-z]+) -->")
STOPS = ("**", "|", "；", "。", "\n")


def _clean(segment: str) -> str:
    seg = re.sub(r"（[^）]*）|\([^)]*\)", "", segment)
    return " ".join(seg.replace("`", "").replace("*", "").split()).lower()


def parse_chain(text: str) -> list[str]:
    """Return API provider ids of the chain at the start of text, skipping OpenCLI / ego-lite steps."""
    body = text.lstrip().lstrip("*")
    cut = min((i for i in (body.find(s) for s in STOPS) if i >= 0), default=len(body))
    steps: list[str] = []
    for raw in body[:cut].split("→"):
        seg = _clean(raw)
        if seg.startswith(NON_API_PREFIXES):
            continue
        if seg not in ALIASES:
            raise AssertionError(f"unrecognised route step {raw.strip()!r} in chain {body[:cut]!r}")
        steps.append(ALIASES[seg])
    return steps


def marked_chains(path: Path) -> list[tuple[str, bool, list[str], int]]:
    text = path.read_text(encoding="utf-8")
    out = []
    for m in MARKER.finditer(text):
        line = text.count("\n", 0, m.start()) + 1
        out.append((m.group(2), bool(m.group(1)), parse_chain(text[m.end():]), line))
    return out


class _DiagramRoutes(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.routes: dict[str, list[str]] = {}
        self._stack: list[str | None] = []

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        route = a.get("data-route")
        current = route or (self._stack[-1] if self._stack else None)
        if route:
            self.routes[route] = []
        if current and a.get("data-step"):
            self.routes[current].extend(a["data-step"].split())
        if tag not in ("br", "img", "meta", "link", "input", "hr"):
            self._stack.append(current)

    def handle_endtag(self, tag):
        if self._stack:
            self._stack.pop()


def _load_web_search():
    spec = importlib.util.spec_from_file_location("lookup_web_search_contract", SCRIPTS / "web-search.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


class SearchRoutesContractTests(unittest.TestCase):
    def test_parser_rejects_unknown_steps_and_skips_non_api_steps(self):
        self.assertEqual(parse_chain("Exa → OpenCLI（命中平台）→ `ego-lite`；x"), ["exa"])
        self.assertEqual(parse_chain("**腾讯元宝（WSA）→ AnySearch**；"), ["yuanbao", "anysearch"])
        with self.assertRaises(AssertionError):
            parse_chain("Exa → Brave → Tavily")

    def test_marked_doc_chains_match_routes(self):
        for rel, required in REQUIRED_MARKERS.items():
            path = REPO / rel
            seen = set()
            for name, is_prefix, chain, line in marked_chains(path):
                where = f"{rel}:{line}"
                self.assertIn(name, SR.ROUTES, f"{where}: unknown route {name!r}")
                route = list(SR.ROUTES[name])
                if is_prefix:
                    self.assertTrue(chain and route[:len(chain)] == chain,
                                    f"{where}: {chain} is not a prefix of search_routes.ROUTES[{name!r}] = {route}")
                    seen.add(f"prefix:{name}")
                else:
                    self.assertEqual(chain, route, f"{where}: chain drifted from search_routes.ROUTES[{name!r}]")
                    seen.add(name)
            self.assertEqual(seen, required, f"{rel}: route markers missing or unexpected")

    def test_diagram_source_matches_routes(self):
        parser = _DiagramRoutes()
        parser.feed((REPO / DIAGRAM_SOURCE).read_text(encoding="utf-8"))
        self.assertEqual(set(parser.routes), set(SR.ROUTES))
        for name, steps in parser.routes.items():
            api = [s for s in steps if not s.startswith(NON_API_PREFIXES)]
            self.assertEqual(api, list(SR.ROUTES[name]), f"diagram row {name!r} drifted")

    def test_mcp_derives_from_routes(self):
        import lookup_mcp
        # Every anonymous fallback provider needs a registered official MCP endpoint, or
        # keyless_search() would hit a KeyError at runtime.
        self.assertEqual(set(lookup_mcp.KEYLESS_PROVIDERS), set(SR.ANONYMOUS_MCP_FALLBACK))
        for region in SR.MCP_REGIONS:
            self.assertEqual(lookup_mcp.KEYED_ORDER[region], SR.ROUTES[region])
            self.assertEqual(lookup_mcp.KEYLESS_ORDER[region], SR.anonymous_fallback(region))
            self.assertIn(SR.describe(region), lookup_mcp.search_web.__doc__)
        src = (SCRIPTS / "lookup_mcp.py").read_text(encoding="utf-8")
        # No hand-written provider tuple may come back into the MCP adapter.
        self.assertIsNone(re.search(r'\(\s*"(?:anysearch|exa|tavily|yuanbao)"\s*,\s*"', src),
                          "lookup_mcp.py must not hard-code a provider order; derive from search_routes")

    def test_web_search_derives_from_routes(self):
        ws = _load_web_search()
        self.assertIs(ws.MULTI_GROUPS, SR.MULTI_GROUPS)
        self.assertEqual(set(ws.PUBLIC_PROVIDERS), set(SR.KEYED_PROVIDERS) | set(SR.KEYLESS_PROVIDERS))
        self.assertEqual(set(ws.SEARCH_DISPATCH), set(ws.PUBLIC_PROVIDERS))
        for provider in ws.PUBLIC_PROVIDERS:
            self.assertIn(provider, ws.PROVIDER_POLICIES)


if __name__ == "__main__":
    unittest.main()
