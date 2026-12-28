#!/usr/bin/env python3
"""Single source of truth for lookup web search routing order.

Consumers derive from this module instead of keeping their own copy:
  - scripts/lookup_mcp.py   search_web and WeChat fallback chains, filters, tool description, capabilities
  - scripts/web-search.py   provider sets and `multi --group` presets

Human-facing chains (SKILL.md, references/search-routing.md, README.md and the routing diagram
source in assets/src/) carry a hidden `<!-- search-route:<name> -->` marker and are pinned to ROUTES
by tests/test_search_routes_contract.py. To change the order: edit ROUTES here, then update every
marked line; the contract test fails until code, MCP and docs agree again.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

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


TIME_RANGES: dict[str, int] = {"day": 1, "week": 7, "month": 30, "year": 365}


def since_date(time_range: str, now: datetime | None = None) -> str:
    return f"{(now or datetime.now(timezone.utc)) - timedelta(days=TIME_RANGES[time_range]):%Y-%m-%d}"


def filter_args(provider: str, time_range: str = "any", include: tuple[str, ...] = (),
                exclude: tuple[str, ...] = (), now: datetime | None = None) -> tuple[list[str], str] | None:
    """web-search.py arguments and query suffix for a filter; None when the provider cannot honour it."""
    args: list[str] = []
    suffix = ""
    timed = time_range != "any"
    if provider in ("exa", "tavily"):
        if timed:
            args += ["--days", str(TIME_RANGES[time_range])] if provider == "exa" else ["--time-range", time_range]
        for option, domains in (("--include-domain", include), ("--exclude-domain", exclude)):
            for domain in domains:
                args += [option, domain]
    elif provider == "yuanbao":
        if len(include) > 1 or (include and exclude):
            return None
        if timed:
            args += ["--freshness", {"day": "d1", "week": "d7", "month": "m1", "year": "y1"}[time_range]]
        if include or exclude:
            args += ["--site", include[0] if include else "exclude:" + "|".join(exclude)]
    elif provider == "keenable":
        if len(include) > 1 or exclude:
            return None
        if timed:
            args += ["--published-after", since_date(time_range, now)]
        if include:
            args += ["--site", include[0]]
    elif provider in ("ddg", "bing"):
        if timed:
            if provider == "bing" and time_range == "year":
                return None
            args += ["--timelimit", time_range[0]]
        parts = ["(" + " OR ".join("site:" + d for d in include) + ")" if len(include) > 1 else "site:" + include[0]] \
            if include else []
        suffix = " ".join([*parts, *("-site:" + d for d in exclude)])
    elif timed or include or exclude:
        return None
    return args, suffix


def _self_check() -> None:
    known = set(KEYED_PROVIDERS) | set(KEYLESS_PROVIDERS)
    for name, chain in {**ROUTES, **MULTI_GROUPS}.items():
        unknown = [p for p in chain if p not in known]
        if unknown or len(set(chain)) != len(chain):
            raise ValueError(f"invalid search route {name!r}: {chain}")
    if set(DISPLAY_NAMES) != known:
        raise ValueError("DISPLAY_NAMES must cover exactly the known providers")


_self_check()
