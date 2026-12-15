#!/usr/bin/env python3
"""Single source of truth for lookup web search routing order.

Consumers derive from this module instead of keeping their own copy:
  - scripts/lookup_mcp.py   search_web fallback chain, tool description and capabilities
  - scripts/web-search.py   provider sets and `multi --group` presets

Human-facing chains (SKILL.md, references/search-routing.md, README.md and the routing diagram
source in assets/src/) carry a hidden `<!-- search-route:<name> -->` marker and are pinned to ROUTES
by tests/test_search_routes_contract.py. To change the order: edit ROUTES here, then update every
marked line; the contract test fails until code, MCP and docs agree again.
"""

from __future__ import annotations

# Ordered search *API* providers per scenario (all run through web-search.py + QuotaGuard).
# Non-API steps that docs place around them (OpenCLI platform adapters, ego-lite browser) are
# not listed here; they are recognised and skipped by the contract test.
ROUTES: dict[str, tuple[str, ...]] = {
    "china": ("anysearch", "yuanbao", "doubao", "tavily", "exa"),
    "global": ("exa", "tavily", "keenable", "anysearch", "ddg", "yuanbao"),
    "weixin": ("yuanbao", "anysearch"),
}

# Regions exposed by the MCP search_web tool.
MCP_REGIONS: tuple[str, ...] = ("china", "global")

KEYED_PROVIDERS: tuple[str, ...] = ("anysearch", "yuanbao", "doubao", "tavily", "exa")
# Providers that work without any key (Keenable additionally accepts an optional key).
KEYLESS_PROVIDERS: tuple[str, ...] = ("keenable", "ddg", "bing", "wikipedia")

# Providers whose official anonymous MCP endpoints lookup_mcp may try when their key is missing.
ANONYMOUS_MCP_FALLBACK: frozenset[str] = frozenset({"exa", "tavily"})

# Concurrent presets for `web-search.py multi --group` (parallel fan-out, not a fallback order).
MULTI_GROUPS: dict[str, tuple[str, ...]] = {
    "keyless": ("keenable", "ddg", "bing"),
    "global": ("exa", "tavily", "keenable", "ddg"),
    "china": ("anysearch", "yuanbao", "doubao", "bing", "keenable"),
    "wiki": ("wikipedia", "keenable"),
}

DISPLAY_NAMES: dict[str, str] = {
    "anysearch": "AnySearch",
    "yuanbao": "Yuanbao",
    "doubao": "Doubao",
    "tavily": "Tavily",
    "exa": "Exa",
    "keenable": "Keenable",
    "ddg": "DuckDuckGo",
    "bing": "Bing",
    "wikipedia": "Wikipedia",
}


def anonymous_fallback(region: str) -> tuple[str, ...]:
    """Official keyless MCP endpoints to try, in the region's own order."""
    return tuple(p for p in ROUTES[region] if p in ANONYMOUS_MCP_FALLBACK)


def describe(region: str) -> str:
    return "->".join(DISPLAY_NAMES[p] for p in ROUTES[region])


def _self_check() -> None:
    known = set(KEYED_PROVIDERS) | set(KEYLESS_PROVIDERS)
    for name, chain in {**ROUTES, **MULTI_GROUPS}.items():
        unknown = [p for p in chain if p not in known]
        if unknown or len(set(chain)) != len(chain):
            raise ValueError(f"invalid search route {name!r}: {chain}")
    if set(DISPLAY_NAMES) != known:
        raise ValueError("DISPLAY_NAMES must cover exactly the known providers")


_self_check()
