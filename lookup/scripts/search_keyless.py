#!/usr/bin/env python3
"""Extensible stdlib-only keyless web search engines protected by HostRateLimiter.

Registered engines:
  - keenable: REST JSON public endpoint (per-IP hourly limit, figure unpublished; optional KEENABLE_API_KEY)
  - ddg:      DuckDuckGo HTML search (no key, redirect uddg= unwrapped, 2s host pacing)
  - bing:     Bing CN web search (no key, Base64 u=a1... unwrapped, 2s host pacing)
  - wikipedia: Official MediaWiki search API (no key, compliant Wikimedia User-Agent)

All engines share HostRateLimiter (SQLite WAL pacing + 429/CAPTCHA cooldown) and
search_results.canonical_url / clean_text normalization.
"""

from __future__ import annotations

from dataclasses import dataclass
from html.parser import HTMLParser
import json
from typing import Any, Callable
import urllib.parse

from search_ratelimit import (
    HostRateLimiter,
    SearchDeadline,
    guarded_http_request,
    validate_http_url,
)
from search_results import canonical_url, clean_text


KEENABLE_PUBLIC_ENDPOINT = "https://api.keenable.ai/v1/search/public"
KEENABLE_KEYED_ENDPOINT = "https://api.keenable.ai/v1/search"
KEENABLE_APP_TITLE = "lookup-web-search"
KEENABLE_MAX_RESULTS = 50
KEENABLE_MAX_OBJECTIVE_CHARS = 1000

DDG_HTML_ENDPOINT = "https://html.duckduckgo.com/html/"
BING_CN_ENDPOINT = "https://cn.bing.com/search"
WIKIPEDIA_API_TEMPLATE = "https://{lang}.wikipedia.org/w/api.php"

BROWSER_USER_AGENT = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)
LOOKUP_USER_AGENT = "lookup-web-search/2.8"
WIKIMEDIA_USER_AGENT = f"{LOOKUP_USER_AGENT} (+https://github.com/ldl8818/skills)"


@dataclass(frozen=True)
class KeylessEngineSpec:
    name: str
    description: str
    min_interval_s: float
    supports_optional_key: bool
    runner: Callable[..., tuple[list[dict[str, Any]], dict[str, Any]]]


def _has_class(attrs: dict[str, str], target: str) -> bool:
    cls = attrs.get("class", "")
    return target in cls.split()


class _DdgHtmlParser(HTMLParser):
    """Stdlib HTML parser for DuckDuckGo /html/ result blocks."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.items: list[dict[str, str]] = []
        self._in_result = False
        self._result_depth = 0
        self._current: dict[str, str] | None = None
        self._capture: str | None = None
        self._capture_depth = 0
        self._buf: list[str] = []

    def handle_starttag(self, tag: str, attrs_list) -> None:
        attrs = dict(attrs_list)
        if tag == "div" and _has_class(attrs, "result") and not _has_class(attrs, "result--ad"):
            if not self._in_result:
                self._in_result = True
                self._result_depth = 1
                self._current = {"title": "", "url": "", "snippet": ""}
                return
        if not self._in_result:
            return
        if tag == "div":
            self._result_depth += 1

        if self._capture is not None:
            self._capture_depth += 1
            return

        if tag == "a" and _has_class(attrs, "result__a") and self._current is not None:
            self._current["url"] = attrs.get("href", "")
            self._capture = "title"
            self._capture_depth = 1
            self._buf = []
        elif _has_class(attrs, "result__snippet") and self._current is not None:
            self._capture = "snippet"
            self._capture_depth = 1
            self._buf = []

    def handle_endtag(self, tag: str) -> None:
        if not self._in_result:
            return
        if self._capture is not None:
            self._capture_depth -= 1
            if self._capture_depth <= 0 and self._current is not None:
                self._current[self._capture] = clean_text("".join(self._buf))
                self._capture = None
                self._buf = []
        if tag == "div":
            self._result_depth -= 1
            if self._result_depth <= 0:
                if self._current and self._current.get("title") and self._current.get("url"):
                    self.items.append(self._current)
                self._in_result = False
                self._current = None

    def handle_data(self, data: str) -> None:
        if self._capture is not None:
            self._buf.append(data)


class _BingHtmlParser(HTMLParser):
    """Stdlib HTML parser for Bing organic `li.b_algo` results."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.items: list[dict[str, str]] = []
        self._in_algo = False
        self._algo_depth = 0
        self._in_h2 = False
        self._in_caption = False
        self._caption_depth = 0
        self._current: dict[str, str] | None = None
        self._capture: str | None = None
        self._capture_depth = 0
        self._buf: list[str] = []

    def handle_starttag(self, tag: str, attrs_list) -> None:
        attrs = dict(attrs_list)
        if tag == "li" and _has_class(attrs, "b_algo") and not self._in_algo:
            self._in_algo = True
            self._algo_depth = 1
            self._current = {"title": "", "url": "", "snippet": ""}
            return
        if not self._in_algo:
            return
        if tag == "li":
            self._algo_depth += 1

        if self._capture is not None:
            self._capture_depth += 1
            return

        if tag == "h2":
            self._in_h2 = True
            return
        if tag == "a" and self._in_h2 and self._current is not None and not self._current["url"]:
            self._current["url"] = attrs.get("href", "")
            self._capture = "title"
            self._capture_depth = 1
            self._buf = []
            return
        if tag == "div" and _has_class(attrs, "b_caption"):
            self._in_caption = True
            self._caption_depth = 1
            return
        if self._in_caption and tag == "div":
            self._caption_depth += 1
        if (
            self._in_caption
            and tag == "p"
            and self._current is not None
            and not self._current["snippet"]
        ):
            self._capture = "snippet"
            self._capture_depth = 1
            self._buf = []

    def handle_endtag(self, tag: str) -> None:
        if not self._in_algo:
            return
        if self._capture is not None:
            self._capture_depth -= 1
            if self._capture_depth <= 0 and self._current is not None:
                self._current[self._capture] = clean_text("".join(self._buf))
                self._capture = None
                self._buf = []
        if tag == "h2":
            self._in_h2 = False
        if self._in_caption and tag == "div":
            self._caption_depth -= 1
            if self._caption_depth <= 0:
                self._in_caption = False
        if tag == "li":
            self._algo_depth -= 1
            if self._algo_depth <= 0:
                if self._current and self._current.get("title") and self._current.get("url"):
                    self.items.append(self._current)
                self._in_algo = False
                self._in_h2 = False
                self._in_caption = False
                self._current = None

    def handle_data(self, data: str) -> None:
        if self._capture is not None:
            self._buf.append(data)


def parse_ddg_html(html_text: str, limit: int) -> list[dict[str, Any]]:
    parser = _DdgHtmlParser()
    parser.feed(html_text)
    parser.close()
    results: list[dict[str, Any]] = []
    for row in parser.items:
        try:
            url = canonical_url(row["url"])
        except ValueError:
            continue
        title = clean_text(row.get("title", ""))
        if not title:
            continue
        results.append({
            "title": title,
            "url": url,
            "published_at": None,
            "author": None,
            "snippet": clean_text(row.get("snippet", "")),
        })
        if len(results) >= limit:
            break
    return results


def parse_bing_html(html_text: str, limit: int) -> list[dict[str, Any]]:
    parser = _BingHtmlParser()
    parser.feed(html_text)
    parser.close()
    results: list[dict[str, Any]] = []
    for row in parser.items:
        try:
            url = canonical_url(row["url"])
        except ValueError:
            continue
        title = clean_text(row.get("title", ""))
        if not title:
            continue
        results.append({
            "title": title,
            "url": url,
            "published_at": None,
            "author": None,
            "snippet": clean_text(row.get("snippet", "")),
        })
        if len(results) >= limit:
            break
    return results


def search_keenable_raw(
    query: str,
    *,
    limit: int = 5,
    api_key: str | None = None,
    endpoint: str | None = None,
    site: str | None = None,
    published_after: str | None = None,
    published_before: str | None = None,
    objective: str | None = None,
    timeout_s: float = 25.0,
    deadline: SearchDeadline | None = None,
    limiter: HostRateLimiter | None = None,
    min_interval: float = 0.2,
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """Query Keenable public (no-key) or keyed REST JSON API."""
    if endpoint:
        target_url = validate_http_url(endpoint)
    else:
        target_url = KEENABLE_KEYED_ENDPOINT if api_key else KEENABLE_PUBLIC_ENDPOINT

    clamped_limit = max(1, min(int(limit), KEENABLE_MAX_RESULTS))
    body: dict[str, Any] = {
        "query": query.strip(),
        "max_results": clamped_limit,
    }
    if site:
        body["site"] = site.strip()
    if published_after:
        body["published_after"] = published_after.strip()
    if published_before:
        body["published_before"] = published_before.strip()
    if objective:
        trimmed = objective.strip()[:KEENABLE_MAX_OBJECTIVE_CHARS].strip()
        if trimmed:
            body["objective"] = trimmed

    headers = {
        "Content-Type": "application/json",
        "Accept": "application/json",
        "Accept-Encoding": "gzip",
        "User-Agent": LOOKUP_USER_AGENT,
    }
    if api_key:
        headers["X-API-Key"] = api_key
    else:
        headers["X-Keenable-Title"] = KEENABLE_APP_TITLE

    resp = guarded_http_request(
        "POST",
        target_url,
        headers=headers,
        body=json.dumps(body, ensure_ascii=False).encode("utf-8"),
        timeout_s=timeout_s,
        deadline=deadline,
        limiter=limiter,
        min_interval=min_interval,
        check_captcha=False,
    )
    payload = json.loads(resp.text())
    raw_results = payload.get("results") if isinstance(payload, dict) else None
    if not isinstance(raw_results, list):
        raise ValueError("keenable response missing 'results' list")

    items: list[dict[str, Any]] = []
    for entry in raw_results:
        if not isinstance(entry, dict):
            continue
        raw_url = str(entry.get("url") or "").strip()
        if not raw_url:
            continue
        try:
            url = canonical_url(raw_url)
        except ValueError:
            continue
        title = clean_text(str(entry.get("title") or url))
        snippet = clean_text(str(entry.get("snippet") or entry.get("description") or ""))
        items.append({
            "title": title,
            "url": url,
            "published_at": entry.get("published_at") or None,
            "author": entry.get("author") or None,
            "snippet": snippet,
        })
        if len(items) >= clamped_limit:
            break
    meta: dict[str, Any] = {"transport": resp.transport}
    usage = payload.get("usage")
    if isinstance(usage, dict):
        # Present only on keyed calls: paid=true means credits came from the purchased balance.
        meta["billed_credits"] = usage.get("credits")
        meta["credits_remaining"] = usage.get("credits_remaining")
        if usage.get("paid") is True:
            meta["paid_usage_detected"] = True
    return items, meta


def search_ddg_raw(
    query: str,
    *,
    limit: int = 5,
    endpoint: str | None = None,
    timelimit: str | None = None,
    timeout_s: float = 20.0,
    deadline: SearchDeadline | None = None,
    limiter: HostRateLimiter | None = None,
    min_interval: float = 2.0,
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """Query DuckDuckGo HTML endpoint with host pacing and CAPTCHA detection."""
    base = validate_http_url(endpoint) if endpoint else DDG_HTML_ENDPOINT
    params: dict[str, str] = {"q": query.strip()}
    if timelimit in ("d", "w", "m", "y"):
        params["df"] = timelimit
    sep = "&" if "?" in base else "?"
    target_url = f"{base}{sep}{urllib.parse.urlencode(params)}"

    headers = {
        "User-Agent": BROWSER_USER_AGENT,
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
        "Accept-Language": "en-US,en;q=0.9,zh-CN;q=0.8",
        "Accept-Encoding": "gzip",
    }
    resp = guarded_http_request(
        "GET",
        target_url,
        headers=headers,
        timeout_s=timeout_s,
        deadline=deadline,
        limiter=limiter,
        min_interval=min_interval,
        check_captcha=True,
        prefer_impersonate=True,
    )
    items = parse_ddg_html(resp.text(), limit)
    return items, {"transport": resp.transport}


def search_bing_raw(
    query: str,
    *,
    limit: int = 5,
    endpoint: str | None = None,
    timelimit: str | None = None,
    timeout_s: float = 20.0,
    deadline: SearchDeadline | None = None,
    limiter: HostRateLimiter | None = None,
    min_interval: float = 2.0,
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """Query Bing CN HTML endpoint with Base64 redirect unwrapping and anti-bot cooldown."""
    base = validate_http_url(endpoint) if endpoint else BING_CN_ENDPOINT
    params: dict[str, str] = {"q": query.strip()}
    freshness_map = {"d": 'ex1:"ez1"', "w": 'ex1:"ez2"', "m": 'ex1:"ez3"'}
    if timelimit in freshness_map:
        params["filters"] = freshness_map[timelimit]
    sep = "&" if "?" in base else "?"
    target_url = f"{base}{sep}{urllib.parse.urlencode(params)}"

    headers = {
        "User-Agent": BROWSER_USER_AGENT,
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
        "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8",
        "Accept-Encoding": "gzip",
    }
    resp = guarded_http_request(
        "GET",
        target_url,
        headers=headers,
        timeout_s=timeout_s,
        deadline=deadline,
        limiter=limiter,
        min_interval=min_interval,
        check_captcha=True,
        prefer_impersonate=True,
    )
    items = parse_bing_html(resp.text(), limit)
    return items, {"transport": resp.transport}


def search_wikipedia_raw(
    query: str,
    *,
    limit: int = 5,
    lang: str = "en",
    endpoint: str | None = None,
    timeout_s: float = 20.0,
    deadline: SearchDeadline | None = None,
    limiter: HostRateLimiter | None = None,
    min_interval: float = 1.0,
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """Query official MediaWiki search API with Wikimedia-compliant User-Agent."""
    safe_lang = (lang or "en").strip().lower()
    if not safe_lang.isalpha() or len(safe_lang) > 8:
        raise ValueError(f"invalid wikipedia language code: {lang!r}")
    base = validate_http_url(endpoint) if endpoint else WIKIPEDIA_API_TEMPLATE.format(lang=safe_lang)
    params = {
        "action": "query",
        "list": "search",
        "srsearch": query.strip(),
        "srlimit": str(max(1, min(int(limit), 20))),
        "utf8": "1",
        "format": "json",
    }
    sep = "&" if "?" in base else "?"
    target_url = f"{base}{sep}{urllib.parse.urlencode(params)}"

    headers = {
        "User-Agent": WIKIMEDIA_USER_AGENT,
        "Accept": "application/json",
        "Accept-Encoding": "gzip",
    }
    resp = guarded_http_request(
        "GET",
        target_url,
        headers=headers,
        timeout_s=timeout_s,
        deadline=deadline,
        limiter=limiter,
        min_interval=min_interval,
        check_captcha=False,
    )
    payload = json.loads(resp.text())
    rows = ((payload.get("query") or {}).get("search") or []) if isinstance(payload, dict) else []
    parsed_base = urllib.parse.urlsplit(base)
    wiki_origin = f"{parsed_base.scheme}://{parsed_base.netloc}"

    items: list[dict[str, Any]] = []
    for entry in rows:
        if not isinstance(entry, dict):
            continue
        title = clean_text(str(entry.get("title") or ""))
        if not title:
            continue
        page_url = f"{wiki_origin}/wiki/{urllib.parse.quote(title.replace(' ', '_'))}"
        items.append({
            "title": title,
            "url": canonical_url(page_url),
            "published_at": entry.get("timestamp") or None,
            "author": f"wikipedia:{safe_lang}",
            "snippet": clean_text(str(entry.get("snippet") or "")),
        })
        if len(items) >= limit:
            break
    return items, {"lang": safe_lang, "transport": resp.transport}


KEYLESS_ENGINES: dict[str, KeylessEngineSpec] = {
    "keenable": KeylessEngineSpec(
        name="keenable",
        description="Keenable web search (keyless public endpoint or optional KEENABLE_API_KEY)",
        min_interval_s=0.2,
        supports_optional_key=True,
        runner=search_keenable_raw,
    ),
    "ddg": KeylessEngineSpec(
        name="ddg",
        description="DuckDuckGo HTML keyless search with host pacing and CAPTCHA cooldown",
        min_interval_s=2.0,
        supports_optional_key=False,
        runner=search_ddg_raw,
    ),
    "bing": KeylessEngineSpec(
        name="bing",
        description="Bing CN keyless web search with Base64 redirect unwrapping and CAPTCHA cooldown",
        min_interval_s=2.0,
        supports_optional_key=False,
        runner=search_bing_raw,
    ),
    "wikipedia": KeylessEngineSpec(
        name="wikipedia",
        description="Wikipedia official MediaWiki API keyless search (en/zh)",
        min_interval_s=1.0,
        supports_optional_key=False,
        runner=search_wikipedia_raw,
    ),
}
