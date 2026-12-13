#!/usr/bin/env python3
"""Unified stdlib-only web search CLI for Exa, Tavily, AnySearch, Tencent Yuanbao (WSA), and Doubao.

All 5 providers are enforced through the single QuotaGuard pipeline (scripts/quota_guard.py):
  reserve (short lock) -> optional single-flight probe (no lock) -> re-check & inflight (short lock)
  -> HTTP search (no lock) -> settle (short lock)

Reads only the required key(s) for the chosen service from:
  1. Process environment variables
  2. Explicit --env-file <path>
  3. ${LOOKUP_CONFIG_DIR}/search.env
  4. ${XDG_CONFIG_HOME:-$HOME/.config}/lookup/search.env
  5. ${AGY_REAL_HOME}/.config/lookup/search.env (read-only fallback for profile-isolated clients)

Never mutates os.environ, never prints secrets, and never passes all keys to third-party processes.
Exit codes: 0 ok/empty, 1 request/auth/quota/config error, 2 invalid arguments, 3 bounded preview (truncated).
Exactly one JSON status object is written to stderr after a valid search invocation.
"""

from __future__ import annotations

import argparse
from datetime import datetime, timedelta, timezone
import hashlib
import hmac
import http.client
import json
import math
import os
from pathlib import Path
import socket
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

# Ensure sibling quota_guard.py is importable regardless of cwd.
_SCRIPTS_DIR = str(Path(__file__).resolve().parent)
if _SCRIPTS_DIR not in sys.path:
    sys.path.insert(0, _SCRIPTS_DIR)

from quota_guard import (  # noqa: E402
    GuardError,
    ProbeResult,
    ProviderPolicy,
    QuotaGuard,
    account_fingerprint,
)

DEFAULT_TIMEOUT_SECS = 25.0
DEFAULT_MAX_OUTPUT_CHARS = 40_000
MAX_RESPONSE_BYTES = 5_000_000
USER_AGENT = "lookup-web-search/2.0"

EXA_ENDPOINT = "https://api.exa.ai/search"
TAVILY_ENDPOINT = "https://api.tavily.com/search"
TAVILY_USAGE_ENDPOINT = "https://api.tavily.com/usage"
ANYSEARCH_ENDPOINT = "https://api.anysearch.com/v1/search"
YUANBAO_ENDPOINT = "https://wsa.tencentcloudapi.com"
YUANBAO_SERVICE = "wsa"
YUANBAO_ACTION = "SearchPro"
YUANBAO_QUOTA_ACTION = "GetFreeQuota"
YUANBAO_VERSION = "2025-05-08"
DOUBAO_GLOBAL_ENDPOINT = "https://open.feedcoopapi.com/search_api/global_search"
DOUBAO_CUSTOM_ENDPOINT = "https://open.feedcoopapi.com/search_api/web_search"

SENSITIVE_HEADERS = ("authorization", "x-api-key")

PROVIDER_POLICIES: dict[str, ProviderPolicy] = {
    "anysearch": ProviderPolicy(
        name="anysearch",
        unit="call",
        period="utc_day",
        official_allowance=2000,
        default_reserve=0,
        min_reserve=0,
        overage="prepaid_then_stop",
        truth="local_ledger",
        disable_env_vars=("LOOKUP_DISABLE_ANYSEARCH", "ANYSEARCH_DISABLE"),
        limit_env_vars=("LOOKUP_ANYSEARCH_LIMIT", "ANYSEARCH_DAILY_LIMIT", "ANYSEARCH_LIMIT"),
        reserve_env_vars=("LOOKUP_ANYSEARCH_RESERVE", "ANYSEARCH_DAILY_RESERVE", "ANYSEARCH_RESERVE"),
        paid_fallback_verifiable=False,
        verified_at="2026-12-07",
    ),
    "anysearch_anon": ProviderPolicy(
        name="anysearch_anon",
        unit="call",
        period="utc_day",
        official_allowance=20,
        default_reserve=0,
        min_reserve=0,
        overage="hard_stop",
        truth="local_ledger",
        disable_env_vars=("LOOKUP_DISABLE_ANYSEARCH", "ANYSEARCH_DISABLE"),
        limit_env_vars=("LOOKUP_ANYSEARCH_ANON_LIMIT",),
        reserve_env_vars=("LOOKUP_ANYSEARCH_ANON_RESERVE",),
        paid_fallback_verifiable=False,
        verified_at="2026-12-07",
    ),
    "yuanbao": ProviderPolicy(
        name="yuanbao",
        unit="call",
        period="remote",
        official_allowance=2000,
        default_reserve=3,
        min_reserve=3,
        overage="postpaid_charge",
        truth="remote_live",
        hysteresis_window_s=120,
        disable_env_vars=("LOOKUP_DISABLE_YUANBAO", "YUANBAO_DISABLE"),
        limit_env_vars=("LOOKUP_YUANBAO_LIMIT", "YUANBAO_LIMIT"),
        reserve_env_vars=("LOOKUP_YUANBAO_RESERVE", "YUANBAO_FREE_QUOTA_RESERVE", "YUANBAO_RESERVE"),
        paid_fallback_verifiable=False,
        verified_at="2026-12-07",
    ),
    "doubao": ProviderPolicy(
        name="doubao",
        unit="call",
        period="cst_month",
        official_allowance=500,
        default_reserve=5,
        min_reserve=5,
        overage="postpaid_charge",
        truth="local_ledger",
        disable_env_vars=("LOOKUP_DISABLE_DOUBAO", "DOUBAO_DISABLE"),
        limit_env_vars=("LOOKUP_DOUBAO_LIMIT", "DOUBAO_LIMIT"),
        reserve_env_vars=("LOOKUP_DOUBAO_RESERVE", "DOUBAO_RESERVE"),
        paid_fallback_verifiable=False,
        verified_at="2026-12-07",
    ),
    "tavily": ProviderPolicy(
        name="tavily",
        unit="credit",
        period="utc_month",
        official_allowance=1000,
        default_reserve=0,
        min_reserve=0,
        overage="hard_stop",
        truth="remote_cached",
        probe_min_interval_s=300,
        probe_near_floor_interval_s=130,
        near_floor_margin=30,
        hysteresis_window_s=120,
        disable_env_vars=("LOOKUP_DISABLE_TAVILY", "TAVILY_DISABLE"),
        limit_env_vars=("LOOKUP_TAVILY_LIMIT", "TAVILY_LIMIT"),
        reserve_env_vars=("LOOKUP_TAVILY_RESERVE", "TAVILY_RESERVE"),
        paid_fallback_verifiable=True,
        verified_at="2026-12-07",
    ),
    "exa": ProviderPolicy(
        name="exa",
        unit="usd_micro",
        period="utc_month",
        official_allowance=10_000_000,  # $10.00/month free Starter tier
        default_reserve=0,
        min_reserve=0,
        overage="hard_stop",
        truth="local_ledger",
        disable_env_vars=("LOOKUP_DISABLE_EXA", "EXA_DISABLE"),
        limit_env_vars=("LOOKUP_EXA_LIMIT", "EXA_LIMIT"),
        reserve_env_vars=("LOOKUP_EXA_RESERVE", "EXA_RESERVE"),
        paid_fallback_verifiable=False,
        verified_at="2026-12-07",
    ),
}

PUBLIC_PROVIDERS = ("anysearch", "yuanbao", "doubao", "tavily", "exa")


class SearchError(Exception):
    def __init__(self, code: str, message: str, extra: dict | None = None):
        super().__init__(message)
        self.code = code
        self.extra = extra or {}


class _SafeRedirectHandler(urllib.request.HTTPRedirectHandler):
    """Block HTTPS->HTTP downgrades and strip auth headers on cross-origin redirects."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        old_parsed = urllib.parse.urlsplit(req.full_url)
        new_parsed = urllib.parse.urlsplit(newurl)
        if new_parsed.scheme not in ("http", "https") or not new_parsed.hostname:
            raise SearchError("REDIRECT_REJECTED", "redirect target must be a valid HTTP(S) URL")
        if new_parsed.username is not None or new_parsed.password is not None:
            raise SearchError("REDIRECT_REJECTED", "redirect target must not contain credentials")
        if old_parsed.scheme == "https" and new_parsed.scheme != "https":
            raise SearchError("REDIRECT_DOWNGRADE", "refused HTTPS to HTTP redirect")
        redirected = super().redirect_request(req, fp, code, msg, headers, newurl)
        if redirected is not None:
            same_origin = (
                old_parsed.scheme.lower() == new_parsed.scheme.lower()
                and (old_parsed.hostname or "").lower() == (new_parsed.hostname or "").lower()
                and old_parsed.port == new_parsed.port
            )
            if not same_origin:
                redirected.headers = {
                    k: v for k, v in redirected.headers.items() if k.lower() not in SENSITIVE_HEADERS
                }
                redirected.unredirected_hdrs = {
                    k: v for k, v in redirected.unredirected_hdrs.items() if k.lower() not in SENSITIVE_HEADERS
                }
        return redirected


def candidate_env_files(explicit: Path | None = None) -> list[Path]:
    if explicit is not None:
        return [explicit]
    candidates: list[Path] = []
    lookup_dir = os.environ.get("LOOKUP_CONFIG_DIR", "").strip()
    if lookup_dir:
        candidates.append(Path(lookup_dir) / "search.env")
    xdg = os.environ.get("XDG_CONFIG_HOME", "").strip()
    base = Path(xdg) if xdg else (Path.home() / ".config")
    candidates.append(base / "lookup" / "search.env")
    real_home = os.environ.get("AGY_REAL_HOME", "").strip()
    if real_home:
        fallback = Path(real_home) / ".config" / "lookup" / "search.env"
        if fallback not in candidates:
            candidates.append(fallback)
    return candidates


def read_env_value(path: Path, key_name: str) -> str | None:
    if not path.is_file():
        return None
    try:
        with path.open("r", encoding="utf-8") as handle:
            for raw_line in handle:
                line = raw_line.strip()
                if not line or line.startswith("#"):
                    continue
                if line.startswith("export "):
                    line = line[len("export "):].strip()
                if "=" not in line:
                    continue
                name, value = line.split("=", 1)
                if name.strip() == key_name:
                    cleaned = value.strip()
                    if len(cleaned) >= 2 and cleaned[0] == cleaned[-1] and cleaned[0] in ("'", '"'):
                        cleaned = cleaned[1:-1].strip()
                    return cleaned or None
    except OSError as exc:
        raise SearchError("ENV_FILE_UNREADABLE", f"could not read env file for {key_name}") from exc
    return None


def resolve_secret(key_name: str, env_file: Path | None = None) -> tuple[str | None, str]:
    env_val = os.environ.get(key_name, "").strip()
    if env_val:
        return env_val, "env"
    for path in candidate_env_files(env_file):
        val = read_env_value(path, key_name)
        if val:
            return val, "env_file"
    return None, "none"


def validate_endpoint(url: str) -> str:
    if any(ord(ch) < 32 or ord(ch) == 127 for ch in url):
        raise SearchError("INVALID_URL", "endpoint URL contains control characters")
    parsed = urllib.parse.urlsplit(url)
    if parsed.scheme not in ("http", "https") or not parsed.hostname:
        raise SearchError("INVALID_URL", "only HTTP(S) endpoints are supported")
    if parsed.username is not None or parsed.password is not None:
        raise SearchError("CREDENTIAL_URL", "endpoint URL must not contain credentials")
    return url


def _http_json(method: str, url: str, headers: dict[str, str], timeout: float, payload: dict | None = None) -> tuple[dict, dict]:
    validate_endpoint(url)
    body = json.dumps(payload, ensure_ascii=False).encode("utf-8") if payload is not None else None
    req_headers = {"User-Agent": USER_AGENT, **headers}
    if body is not None:
        req_headers.setdefault("Content-Type", "application/json; charset=utf-8")
    req = urllib.request.Request(url, data=body, headers=req_headers, method=method)
    opener = urllib.request.build_opener(_SafeRedirectHandler())
    with opener.open(req, timeout=timeout) as resp:
        raw = resp.read(MAX_RESPONSE_BYTES + 1)
        if len(raw) > MAX_RESPONSE_BYTES:
            raise SearchError("RESPONSE_LIMIT", "response exceeds 5 MB safety limit")
        resp_headers = {k.lower(): v for k, v in resp.headers.items()}
    try:
        parsed = json.loads(raw.decode("utf-8", errors="replace"))
    except ValueError as exc:
        raise SearchError("INVALID_JSON", "service returned malformed JSON") from exc
    if not isinstance(parsed, dict):
        raise SearchError("INVALID_JSON", "service returned unexpected JSON root")
    return parsed, resp_headers


def post_json(url: str, payload: dict, headers: dict[str, str], timeout: float) -> tuple[dict, dict]:
    return _http_json("POST", url, headers, timeout, payload)


def get_json(url: str, headers: dict[str, str], timeout: float) -> tuple[dict, dict]:
    return _http_json("GET", url, headers, timeout, None)


def _tc3_sign(secret_id: str, secret_key: str, host: str, service: str, action: str,
              version: str, payload_bytes: bytes, timestamp: int) -> dict[str, str]:
    date = datetime.fromtimestamp(timestamp, tz=timezone.utc).strftime("%Y-%m-%d")
    content_type = "application/json; charset=utf-8"
    canonical_headers = f"content-type:{content_type}\nhost:{host}\nx-tc-action:{action.lower()}\n"
    signed_headers = "content-type;host;x-tc-action"
    hashed_payload = hashlib.sha256(payload_bytes).hexdigest()
    canonical_request = f"POST\n/\n\n{canonical_headers}\n{signed_headers}\n{hashed_payload}"
    credential_scope = f"{date}/{service}/tc3_request"
    string_to_sign = (
        f"TC3-HMAC-SHA256\n{timestamp}\n{credential_scope}\n"
        + hashlib.sha256(canonical_request.encode("utf-8")).hexdigest()
    )

    def _hmac(key: bytes, msg: str) -> bytes:
        return hmac.new(key, msg.encode("utf-8"), hashlib.sha256).digest()

    secret_date = _hmac(("TC3" + secret_key).encode("utf-8"), date)
    secret_service = _hmac(secret_date, service)
    secret_signing = _hmac(secret_service, "tc3_request")
    signature = hmac.new(secret_signing, string_to_sign.encode("utf-8"), hashlib.sha256).hexdigest()
    authorization = (
        f"TC3-HMAC-SHA256 Credential={secret_id}/{credential_scope}, "
        f"SignedHeaders={signed_headers}, Signature={signature}"
    )
    return {
        "Authorization": authorization,
        "Content-Type": content_type,
        "Host": host,
        "X-TC-Action": action,
        "X-TC-Timestamp": str(timestamp),
        "X-TC-Version": version,
    }


def _yuanbao_post(
    secret_id: str,
    secret_key: str,
    endpoint: str,
    action: str,
    payload: dict,
    timeout: float,
) -> dict:
    validate_endpoint(endpoint)
    host = urllib.parse.urlsplit(endpoint).netloc
    payload_bytes = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    ts = int(datetime.now(timezone.utc).timestamp())
    tc_headers = _tc3_sign(
        secret_id, secret_key, host, YUANBAO_SERVICE, action, YUANBAO_VERSION, payload_bytes, ts
    )
    req = urllib.request.Request(
        endpoint, data=payload_bytes, headers={"User-Agent": USER_AGENT, **tc_headers}, method="POST"
    )
    opener = urllib.request.build_opener(_SafeRedirectHandler())
    with opener.open(req, timeout=timeout) as resp:
        raw = resp.read(MAX_RESPONSE_BYTES + 1)
        if len(raw) > MAX_RESPONSE_BYTES:
            raise SearchError("RESPONSE_LIMIT", "response exceeds 5 MB safety limit")
    try:
        envelope = json.loads(raw.decode("utf-8", errors="replace"))
    except ValueError as exc:
        raise SearchError("INVALID_JSON", "Tencent WSA returned malformed JSON") from exc
    response = envelope.get("Response") if isinstance(envelope, dict) else None
    if not isinstance(response, dict):
        raise SearchError("INVALID_JSON", "Tencent WSA response missing Response object")
    if isinstance(response.get("Error"), dict):
        err = response["Error"]
        code = str(err.get("Code") or "UPSTREAM_ERROR")
        msg = str(err.get("Message") or "Tencent WSA returned an error")
        mapped = (
            "AUTH_ERROR" if "AuthFailure" in code
            else "QUOTA_EXCEEDED" if "ResourceInsufficient" in code or "Quota" in code
            else "RATE_LIMITED" if "RequestLimitExceeded" in code
            else "UPSTREAM_ERROR"
        )
        raise SearchError(mapped, f"{code}: {msg[:200]}")
    return response


def _probe_yuanbao(secret_id: str, secret_key: str, endpoint: str, timeout: float) -> ProbeResult:
    started = time.time()
    response = _yuanbao_post(secret_id, secret_key, endpoint, YUANBAO_QUOTA_ACTION, {}, timeout)
    total = response.get("QuotaCount")
    used = response.get("UsedCount")
    remaining = response.get("RemainingCount")
    if (
        isinstance(total, bool) or not isinstance(total, int)
        or isinstance(used, bool) or not isinstance(used, int)
        or isinstance(remaining, bool) or not isinstance(remaining, int)
        or total < 0 or used < 0 or remaining < 0
    ):
        raise GuardError("probe_failed", "Tencent WSA GetFreeQuota returned invalid quota fields")
    return ProbeResult(
        total=total,
        used=used,
        remaining=remaining,
        started_at=started,
        paygo_detected=(used > total),
        paid_fallback_detected=True,
    )


def _probe_tavily(api_key: str, usage_endpoint: str, timeout: float) -> ProbeResult:
    started = time.time()
    try:
        data, _ = get_json(usage_endpoint, {"Authorization": f"Bearer {api_key}"}, timeout)
    except urllib.error.HTTPError as exc:
        if exc.code == 429:
            return ProbeResult(total=0, used=0, remaining=0, started_at=started, rate_limited=True)
        raise
    acct = data.get("account") if isinstance(data.get("account"), dict) else None
    if acct is None:
        raise GuardError("probe_failed", "Tavily /usage response missing account object")
    plan_usage = acct.get("plan_usage")
    plan_limit = acct.get("plan_limit")
    paygo_usage = acct.get("paygo_usage", 0)
    plan = str(acct.get("current_plan") or "").strip() or None
    if (
        isinstance(plan_usage, bool) or not isinstance(plan_usage, int) or plan_usage < 0
        or isinstance(plan_limit, bool) or not isinstance(plan_limit, int) or plan_limit < 0
    ):
        raise GuardError("probe_failed", "Tavily /usage returned invalid plan_usage/plan_limit")
    paygo_num = 0 if paygo_usage is None else paygo_usage
    paygo_active = (not isinstance(paygo_num, bool)) and isinstance(paygo_num, (int, float)) and paygo_num > 0
    paid_fallback = paygo_active or (plan is not None and plan != "Researcher")
    remaining = max(0, plan_limit - plan_usage)
    return ProbeResult(
        total=plan_limit,
        used=plan_usage,
        remaining=remaining,
        started_at=started,
        paygo_detected=paygo_active,
        paid_fallback_detected=paid_fallback,
        plan=plan,
    )


def _exa_estimate_micro(limit: int, observed_max: int) -> int:
    # Base worst-case estimate: $0.005 search + $0.001 per highlighted result.
    formula = 5_000 + 1_000 * max(1, limit)
    return max(formula, observed_max)


def _is_preconnect_error(exc: BaseException) -> bool:
    if isinstance(exc, (socket.gaierror, ConnectionRefusedError)):
        return True
    if isinstance(exc, urllib.error.URLError):
        reason = exc.reason
        if isinstance(reason, (socket.gaierror, ConnectionRefusedError)):
            return True
    return False


def _build_guard(env_file: Path | None) -> QuotaGuard:
    return QuotaGuard(PROVIDER_POLICIES, lambda name: resolve_secret(name, env_file))


def _resolve_tavily_usage_endpoint(args: argparse.Namespace) -> str:
    explicit = getattr(args, "usage_endpoint", None)
    if explicit:
        return explicit
    ep = getattr(args, "endpoint", None)
    if ep:
        return f"{ep.rstrip('/')}/usage"
    return TAVILY_USAGE_ENDPOINT


def _run_guarded_search(
    guard: QuotaGuard,
    policy_name: str,
    fp: str,
    est_units: int,
    call_fn,
    *,
    probe_fn=None,
    probe_timeout_s: float = 15.0,
) -> tuple[list[dict], dict, str, str]:
    ticket = guard.reserve(
        policy_name,
        fp,
        est_units,
        probe_fn=probe_fn,
        probe_timeout_s=probe_timeout_s,
    )
    try:
        items, extra, auth_mode, key_source, actual_units = call_fn()
    except urllib.error.HTTPError as exc:
        if exc.code in (402, 432):
            settled = ticket.settle("exhausted", breaker_reason=f"http_{exc.code}")
            raise GuardError(
                "breaker",
                f"{policy_name} returned HTTP {exc.code} (quota exhausted); tripped period breaker",
                guard_blocked=False,
                breaker_tripped=True,
                extra=settled,
            ) from exc
        if exc.code in (401, 403, 429) or (400 <= exc.code < 500):
            ticket.settle("no_charge")
        else:
            ticket.settle("ambiguous")
        raise
    except SearchError as exc:
        if exc.code == "QUOTA_EXCEEDED":
            settled = ticket.settle("exhausted", breaker_reason=exc.code)
            raise GuardError(
                "breaker",
                str(exc),
                guard_blocked=False,
                breaker_tripped=True,
                extra=settled,
            ) from exc
        if exc.code in ("AUTH_ERROR", "RATE_LIMITED", "INVALID_URL", "CREDENTIAL_URL", "REDIRECT_REJECTED", "REDIRECT_DOWNGRADE"):
            ticket.settle("no_charge")
        else:
            ticket.settle("ambiguous")
        raise
    except (TimeoutError, urllib.error.URLError, http.client.HTTPException, OSError) as exc:
        if _is_preconnect_error(exc):
            ticket.settle("no_charge")
        else:
            ticket.settle("ambiguous")
        raise
    except Exception:
        ticket.settle("ambiguous")
        raise

    settled_meta = ticket.settle("ok", actual_units=actual_units)
    merged_extra = dict(extra)
    merged_extra["quota_unit"] = settled_meta.get("unit")
    merged_extra["quota_used"] = settled_meta.get("used")
    merged_extra["quota_remaining"] = settled_meta.get("effective_remaining")
    merged_extra["quota_reserve"] = settled_meta.get("reserve")
    if policy_name == "anysearch":
        merged_extra["daily_date_utc"] = settled_meta.get("period_key")
        merged_extra["daily_used"] = settled_meta.get("used")
        merged_extra["daily_limit"] = settled_meta.get("allowance")
        merged_extra["daily_remaining"] = settled_meta.get("effective_remaining")
        merged_extra["daily_reserve"] = settled_meta.get("reserve")
    elif policy_name == "yuanbao":
        merged_extra["quota_total"] = settled_meta.get("allowance")
    return items, merged_extra, auth_mode, key_source


def search_exa(args: argparse.Namespace, guard: QuotaGuard) -> tuple[list[dict], dict, str, str]:
    key, key_source = resolve_secret("EXA_API_KEY", args.env_file)
    if not key:
        raise SearchError("KEY_NOT_CONFIGURED", "EXA_API_KEY is not configured in env or search.env")
    fp = account_fingerprint(key)
    est = _exa_estimate_micro(args.limit, guard.read_observed_max_unit("exa", fp))

    def _call():
        payload: dict = {
            "query": args.query,
            "type": "auto",
            "numResults": args.limit,
            "contents": {"highlights": {"maxCharacters": 2000}},
        }
        if args.days is not None:
            since = (datetime.now(timezone.utc) - timedelta(days=args.days)).strftime("%Y-%m-%dT%H:%M:%SZ")
            payload["startPublishedDate"] = since
        if args.include_domain:
            payload["includeDomains"] = args.include_domain
        if args.exclude_domain:
            payload["excludeDomains"] = args.exclude_domain
        endpoint = args.endpoint or EXA_ENDPOINT
        data, _ = post_json(endpoint, payload, {"x-api-key": key}, args.timeout)
        items = []
        for row in data.get("results") or []:
            if not isinstance(row, dict):
                continue
            highlights = row.get("highlights")
            snippet = "\n".join(str(x).strip() for x in highlights if str(x).strip()) if isinstance(highlights, list) else str(row.get("text") or "").strip()
            items.append({
                "title": str(row.get("title") or "").strip(),
                "url": str(row.get("url") or "").strip(),
                "published_at": row.get("publishedDate") or None,
                "author": row.get("author") or None,
                "snippet": snippet,
            })
        extra: dict = {}
        actual_micro: int | None = None
        if isinstance(data.get("costDollars"), dict) and "total" in data["costDollars"]:
            try:
                cost_usd = float(data["costDollars"]["total"])
                if math.isfinite(cost_usd) and cost_usd >= 0:
                    extra["cost_dollars"] = cost_usd
                    actual_micro = int(round(cost_usd * 1_000_000))
            except (TypeError, ValueError):
                pass
        return items, extra, "api_key", key_source, actual_micro

    return _run_guarded_search(guard, "exa", fp, est, _call)


def search_tavily(args: argparse.Namespace, guard: QuotaGuard) -> tuple[list[dict], dict, str, str]:
    key, key_source = resolve_secret("TAVILY_API_KEY", args.env_file)
    if not key:
        raise SearchError("KEY_NOT_CONFIGURED", "TAVILY_API_KEY is not configured in env or search.env")
    fp = account_fingerprint(key)
    search_depth = getattr(args, "search_depth", "basic") or "basic"
    est_credits = 2 if search_depth == "advanced" else 1
    usage_ep = _resolve_tavily_usage_endpoint(args)

    def _call():
        payload: dict = {
            "query": args.query,
            "search_depth": search_depth,
            "max_results": args.limit,
            "topic": args.topic,
        }
        if args.time_range:
            payload["time_range"] = args.time_range
        if args.include_domain:
            payload["include_domains"] = args.include_domain
        if args.exclude_domain:
            payload["exclude_domains"] = args.exclude_domain
        endpoint = args.endpoint or TAVILY_ENDPOINT
        data, _ = post_json(endpoint, payload, {"Authorization": f"Bearer {key}"}, args.timeout)
        items = []
        for row in data.get("results") or []:
            if not isinstance(row, dict):
                continue
            items.append({
                "title": str(row.get("title") or "").strip(),
                "url": str(row.get("url") or "").strip(),
                "published_at": row.get("published_date") or None,
                "author": None,
                "snippet": str(row.get("content") or "").strip(),
            })
        return items, {"search_depth": search_depth}, "api_key", key_source, est_credits

    return _run_guarded_search(
        guard,
        "tavily",
        fp,
        est_credits,
        _call,
        probe_fn=lambda: _probe_tavily(key, usage_ep, min(args.timeout, 10.0)),
        probe_timeout_s=min(args.timeout, 10.0),
    )


def search_anysearch(args: argparse.Namespace, guard: QuotaGuard) -> tuple[list[dict], dict, str, str]:
    key: str | None = None
    key_source = "none"
    if not args.no_key:
        key, key_source = resolve_secret("ANYSEARCH_API_KEY", args.env_file)
    auth_mode = "api_key" if key else "anonymous"
    policy_name = "anysearch" if key else "anysearch_anon"
    fp = account_fingerprint(key) if key else "anonymous"

    def _call():
        headers = {"Authorization": f"Bearer {key}"} if key else {}
        payload: dict = {"query": args.query, "max_results": args.limit}
        endpoint = args.endpoint or ANYSEARCH_ENDPOINT
        data, resp_headers = post_json(endpoint, payload, headers, args.timeout)
        if data.get("code") not in (0, None):
            msg = str(data.get("message") or f"AnySearch returned code {data.get('code')}")
            if data.get("code") == 402 or any(tok in msg.lower() for tok in ("quota", "credit", "insufficient")):
                raise SearchError("QUOTA_EXCEEDED", msg)
            raise SearchError("UPSTREAM_ERROR", msg)
        inner = data.get("data") if isinstance(data.get("data"), dict) else data
        items = []
        for row in inner.get("results") or []:
            if not isinstance(row, dict):
                continue
            snippet = str(row.get("content") or row.get("snippet") or "").strip()
            items.append({
                "title": str(row.get("title") or "").strip(),
                "url": str(row.get("url") or "").strip(),
                "published_at": row.get("published_at") or None,
                "author": None,
                "snippet": snippet,
            })
        extra: dict = {}
        if "x-ratelimit-remaining" in resp_headers:
            try:
                extra["ratelimit_remaining"] = int(resp_headers["x-ratelimit-remaining"])
            except ValueError:
                pass
        # Official rule: AnySearch charges 1 call for successful non-empty results.
        return items, extra, auth_mode, key_source, (1 if items else 0)

    return _run_guarded_search(guard, policy_name, fp, 1, _call)


def search_yuanbao(args: argparse.Namespace, guard: QuotaGuard) -> tuple[list[dict], dict, str, str]:
    secret_id, id_source = resolve_secret("TENCENT_WSA_SECRET_ID", args.env_file)
    secret_key, key_source = resolve_secret("TENCENT_WSA_SECRET_KEY", args.env_file)
    if not secret_id or not secret_key:
        raise SearchError(
            "KEY_NOT_CONFIGURED",
            "TENCENT_WSA_SECRET_ID and TENCENT_WSA_SECRET_KEY must both be configured in env or search.env",
        )
    fp = account_fingerprint(secret_id)
    endpoint = validate_endpoint(args.endpoint or YUANBAO_ENDPOINT)

    def _call():
        cnt = min(50, max(10, ((args.limit + 9) // 10) * 10))
        payload: dict = {"Query": args.query, "Mode": args.mode, "Cnt": cnt}
        if args.site:
            payload["Site"] = args.site
        if args.freshness:
            payload["Freshness"] = args.freshness
        response = _yuanbao_post(secret_id, secret_key, endpoint, YUANBAO_ACTION, payload, args.timeout)
        items = []
        for raw_page in (response.get("Pages") or [])[: args.limit]:
            page = None
            if isinstance(raw_page, str):
                try:
                    page = json.loads(raw_page)
                except ValueError:
                    continue
            elif isinstance(raw_page, dict):
                page = raw_page
            if not isinstance(page, dict):
                continue
            snippet = str(page.get("passage") or page.get("content") or "").strip()
            items.append({
                "title": str(page.get("title") or "").strip(),
                "url": str(page.get("url") or "").strip(),
                "published_at": page.get("date") or None,
                "author": page.get("site") or None,
                "snippet": snippet,
            })
        extra = {"request_id": response["RequestId"]} if response.get("RequestId") else {}
        return items, extra, "tc3_key", (id_source if id_source == key_source else "mixed"), 1

    return _run_guarded_search(
        guard,
        "yuanbao",
        fp,
        1,
        _call,
        probe_fn=lambda: _probe_yuanbao(secret_id, secret_key, endpoint, min(args.timeout, 12.0)),
        probe_timeout_s=min(args.timeout, 12.0),
    )


def search_doubao(args: argparse.Namespace, guard: QuotaGuard) -> tuple[list[dict], dict, str, str]:
    key, key_source = resolve_secret("DOUBAO_SEARCH_API_KEY", args.env_file)
    if not key:
        raise SearchError("KEY_NOT_CONFIGURED", "DOUBAO_SEARCH_API_KEY is not configured in env or search.env")
    fp = account_fingerprint(key)

    def _call():
        version = args.version
        if version == "custom":
            endpoint = args.endpoint or DOUBAO_CUSTOM_ENDPOINT
            payload: dict = {"Query": args.query, "SearchType": "web", "Count": args.limit}
        else:
            endpoint = args.endpoint or DOUBAO_GLOBAL_ENDPOINT
            payload = {
                "query": args.query,
                "doc_count": args.limit,
                "max_snippet_length": 1500,
                "max_image_count_per_doc": 0,
            }
        data, _ = post_json(endpoint, payload, {"Authorization": f"Bearer {key}"}, args.timeout)
        meta = data.get("ResponseMetadata") if isinstance(data.get("ResponseMetadata"), dict) else {}
        err = meta.get("Error") if isinstance(meta.get("Error"), dict) else None
        if err:
            code = str(err.get("Code") or "UPSTREAM_ERROR")
            msg = str(err.get("Message") or "Doubao Search API returned an error")
            # Important: check Quota/Insufficient BEFORE Limit so QuotaLimitExceeded maps to QUOTA_EXCEEDED.
            mapped = (
                "AUTH_ERROR" if "Auth" in code or "Unauthorized" in code
                else "QUOTA_EXCEEDED" if "Quota" in code or "Insufficient" in code or "Balance" in code
                else "RATE_LIMITED" if "Limit" in code or "Throttl" in code
                else "UPSTREAM_ERROR"
            )
            raise SearchError(mapped, f"{code}: {msg[:200]}")
        result = data.get("Result") if isinstance(data.get("Result"), dict) else {}
        items = []
        if version == "custom":
            for row in (result.get("WebResults") or [])[: args.limit]:
                if not isinstance(row, dict):
                    continue
                text = str(row.get("Content") or row.get("Summary") or row.get("Snippet") or "").strip()
                if len(text) > 1500:
                    text = text[:1500] + "…"
                items.append({
                    "title": str(row.get("Title") or "").strip(),
                    "url": str(row.get("Url") or "").strip(),
                    "published_at": row.get("PublishTime") or None,
                    "author": row.get("SiteName") or None,
                    "snippet": text,
                })
        else:
            for doc in (result.get("Documents") or [])[: args.limit]:
                if not isinstance(doc, dict):
                    continue
                parts = []
                for part in doc.get("Snippet") or []:
                    if isinstance(part, dict) and part.get("Type") == "text" and part.get("Text"):
                        parts.append(str(part["Text"]).strip())
                host_info = doc.get("HostInfo") if isinstance(doc.get("HostInfo"), dict) else {}
                doc_info = doc.get("DocumentInfo") if isinstance(doc.get("DocumentInfo"), dict) else {}
                items.append({
                    "title": str(doc.get("Title") or "").strip(),
                    "url": str(doc.get("Url") or "").strip(),
                    "published_at": doc_info.get("PublishTime") or None,
                    "author": host_info.get("Hostname") or None,
                    "snippet": "\n".join(parts),
                })
        return items, {"version": version}, "api_key", key_source, 1

    return _run_guarded_search(guard, "doubao", fp, 1, _call)


SEARCH_DISPATCH = {
    "exa": search_exa,
    "tavily": search_tavily,
    "anysearch": search_anysearch,
    "yuanbao": search_yuanbao,
    "doubao": search_doubao,
}


def render_markdown(service: str, query: str, items: list[dict]) -> str:
    lines = [f"# {service} search: {query}", ""]
    for idx, item in enumerate(items, 1):
        title = item.get("title") or "(untitled)"
        url = item.get("url") or ""
        meta_parts = [p for p in (item.get("author"), item.get("published_at")) if p]
        lines.append(f"## {idx}. {title}")
        if url:
            lines.append(f"URL: {url}")
        if meta_parts:
            lines.append("Meta: " + " | ".join(str(p) for p in meta_parts))
        if item.get("snippet"):
            lines.append("")
            lines.append(item["snippet"])
        lines.append("")
    return "\n".join(lines).rstrip() + "\n"


def emit_status(**fields) -> None:
    payload = {"provider": "lookup/web-search", **fields}
    sys.stderr.write(json.dumps(payload, ensure_ascii=False) + "\n")


def _provider_key_and_fp(
    provider: str, env_file: Path | None, *, no_key: bool = False
) -> tuple[bool, str, str, str | None, tuple[str, str] | None]:
    """Return (configured, key_source, fp, raw_key, yuanbao_pair)."""
    if provider == "exa":
        val, src = resolve_secret("EXA_API_KEY", env_file)
        return bool(val), src, account_fingerprint(val), val, None
    if provider == "tavily":
        val, src = resolve_secret("TAVILY_API_KEY", env_file)
        return bool(val), src, account_fingerprint(val), val, None
    if provider == "anysearch":
        if no_key:
            return False, "none", "anonymous", None, None
        val, src = resolve_secret("ANYSEARCH_API_KEY", env_file)
        return bool(val), src, account_fingerprint(val), val, None
    if provider == "yuanbao":
        sid, sid_src = resolve_secret("TENCENT_WSA_SECRET_ID", env_file)
        skey, skey_src = resolve_secret("TENCENT_WSA_SECRET_KEY", env_file)
        ok = bool(sid and skey)
        src = (sid_src if sid_src == skey_src else "mixed") if ok else "none"
        return ok, src, account_fingerprint(sid), sid, ((sid, skey) if ok else None)
    if provider == "doubao":
        val, src = resolve_secret("DOUBAO_SEARCH_API_KEY", env_file)
        return bool(val), src, account_fingerprint(val), val, None
    raise ValueError(f"unknown provider: {provider!r}")


def _inspect_one(
    guard: QuotaGuard,
    provider: str,
    env_file: Path | None,
    *,
    live_probe: bool = True,
    no_key: bool = False,
    endpoint: str | None = None,
    usage_endpoint: str | None = None,
    timeout: float = 10.0,
) -> dict:
    configured, key_source, fp, raw_key, yb_pair = _provider_key_and_fp(provider, env_file, no_key=no_key)
    policy_name = "anysearch_anon" if (provider == "anysearch" and not configured) else provider
    probe_fn = None
    if live_probe and configured:
        if provider == "yuanbao" and yb_pair:
            ep = validate_endpoint(endpoint or YUANBAO_ENDPOINT)
            probe_fn = lambda: _probe_yuanbao(yb_pair[0], yb_pair[1], ep, timeout)
        elif provider == "tavily" and raw_key:
            uep = usage_endpoint or (f"{endpoint.rstrip('/')}/usage" if endpoint else TAVILY_USAGE_ENDPOINT)
            probe_fn = lambda: _probe_tavily(raw_key, uep, timeout)
    est = _exa_estimate_micro(5, guard.read_observed_max_unit("exa", fp)) if provider == "exa" else 1
    info = guard.inspect_provider(policy_name, fp, est_units=est, probe_fn=probe_fn)
    info["configured"] = configured
    info["key_source"] = key_source
    if provider == "anysearch":
        info["auth_mode"] = "api_key" if configured else "anonymous"
        info["daily_date_utc"] = info.get("period_key")
        info["daily_used"] = info.get("used")
        info["daily_limit"] = info.get("allowance")
        info["daily_remaining"] = info.get("effective_remaining")
        info["daily_reserve"] = info.get("reserve")
    if provider == "yuanbao":
        info["quota_total"] = info.get("allowance")
        info["quota_used"] = info.get("used")
        info["quota_remaining"] = info.get("effective_remaining")
        info["quota_reserve"] = info.get("reserve")
    return info


def run_status(env_file: Path | None) -> int:
    guard = _build_guard(env_file)
    checked = [str(p) for p in candidate_env_files(env_file)]
    existing_files = [str(p) for p in candidate_env_files(env_file) if p.is_file()]
    services = {}
    for prov in ("exa", "tavily", "anysearch", "yuanbao", "doubao"):
        try:
            configured, key_source, fp, _, _ = _provider_key_and_fp(prov, env_file)
            policy_name = "anysearch_anon" if (prov == "anysearch" and not configured) else prov
            snap = guard.inspect_provider(policy_name, fp, probe_fn=None)
            entry = {
                "configured": configured,
                "key_source": key_source,
                "anonymous_supported": (prov == "anysearch"),
                "disabled": bool(snap.get("disabled", False)),
                "status": snap.get("status"),
                "allowance": snap.get("allowance"),
                "reserve": snap.get("reserve"),
            }
            if snap.get("error"):
                entry["guard_error"] = snap["error"]
            services[prov] = entry
        except (SearchError, GuardError) as exc:
            services[prov] = {
                "configured": False,
                "key_source": "none",
                "anonymous_supported": (prov == "anysearch"),
                "status": "error",
                "guard_error": exc.to_error_dict() if isinstance(exc, GuardError) else {"code": exc.code, "message": str(exc)},
            }
    report = {
        "provider": "lookup/web-search",
        "env_files_checked": checked,
        "env_files_present": existing_files,
        "services": services,
    }
    sys.stdout.write(json.dumps(report, ensure_ascii=False, indent=2) + "\n")
    return 0


def run_quota(args: argparse.Namespace) -> int:
    guard = _build_guard(args.env_file)
    fetched_at = datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")
    target = args.target
    live_probe = not getattr(args, "no_probe", False)
    if target == "all":
        results = {}
        for prov in PUBLIC_PROVIDERS:
            results[prov] = _inspect_one(
                guard,
                prov,
                args.env_file,
                live_probe=live_probe,
                timeout=getattr(args, "timeout", 10.0),
            )
        payload = {
            "provider": "lookup/web-search",
            "fetched_at": fetched_at,
            "state_root": str(guard.state_root),
            "providers": results,
        }
        sys.stdout.write(json.dumps(payload, ensure_ascii=False, indent=2) + "\n")
        return 0

    info = _inspect_one(
        guard,
        target,
        args.env_file,
        live_probe=live_probe,
        no_key=getattr(args, "no_key", False),
        endpoint=getattr(args, "endpoint", None),
        usage_endpoint=getattr(args, "usage_endpoint", None),
        timeout=getattr(args, "timeout", 10.0),
    )
    payload = {"provider": "lookup/web-search", "service": target, "fetched_at": fetched_at, **info}
    sys.stdout.write(json.dumps(payload, ensure_ascii=False, indent=2) + "\n")
    return 0


def run_guard_cmd(args: argparse.Namespace) -> int:
    guard = _build_guard(args.env_file)
    try:
        res = guard.set_persistent_switch(args.target, disabled=(args.guard_action == "disable"))
        sys.stdout.write(json.dumps({"provider": "lookup/web-search", "status": "ok", **res}, ensure_ascii=False, indent=2) + "\n")
        return 0
    except GuardError as exc:
        emit_status(service="guard", status="error", error=exc.to_error_dict())
        return 1


def parse_args(argv: list[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Unified stdlib web search with QuotaGuard for Exa, Tavily, AnySearch, Yuanbao, and Doubao.")
    sub = parser.add_subparsers(dest="service", required=True)

    p_status = sub.add_parser("status", help="Offline check of configured search keys and guard state (never prints secrets)")
    p_status.add_argument("--env-file", type=Path, default=None)

    p_quota = sub.add_parser("quota", help="Inspect quota guard state across all or one provider (0 search cost)")
    p_quota.add_argument("target", nargs="?", default="all", choices=("all", *PUBLIC_PROVIDERS))
    p_quota.add_argument("--no-probe", action="store_true", help="Skip live remote probes (local cache/ledger only)")
    p_quota.add_argument("--no-key", action="store_true", help="Inspect AnySearch anonymous bucket")
    p_quota.add_argument("--timeout", type=float, default=10.0)
    p_quota.add_argument("--env-file", type=Path, default=None)
    p_quota.add_argument("--endpoint", default=None)
    p_quota.add_argument("--usage-endpoint", default=None)

    p_guard = sub.add_parser("guard", help="Persistent per-provider or global kill switch (does not modify .env)")
    p_guard.add_argument("guard_action", choices=("disable", "enable"))
    p_guard.add_argument("target", choices=("all", *PUBLIC_PROVIDERS))
    p_guard.add_argument("--env-file", type=Path, default=None)

    def positive_limit(raw: str) -> int:
        try:
            val = int(raw)
        except ValueError as exc:
            raise argparse.ArgumentTypeError("limit must be an integer") from exc
        if val < 1 or val > 20:
            raise argparse.ArgumentTypeError("limit must be between 1 and 20")
        return val

    def positive_timeout(raw: str) -> float:
        try:
            val = float(raw)
        except ValueError as exc:
            raise argparse.ArgumentTypeError("timeout must be a number") from exc
        if not math.isfinite(val) or val <= 0 or val > 120:
            raise argparse.ArgumentTypeError("timeout must be > 0 and <= 120")
        return val

    def positive_chars(raw: str) -> int:
        try:
            val = int(raw)
        except ValueError as exc:
            raise argparse.ArgumentTypeError("max-output-chars must be an integer") from exc
        if val < 500 or val > 200_000:
            raise argparse.ArgumentTypeError("max-output-chars must be between 500 and 200000")
        return val

    def add_common(p: argparse.ArgumentParser) -> None:
        p.add_argument("query", help="Search query")
        p.add_argument("--limit", type=positive_limit, default=5)
        p.add_argument("--format", dest="output_format", choices=("md", "json"), default="md")
        p.add_argument("--max-output-chars", type=positive_chars, default=DEFAULT_MAX_OUTPUT_CHARS)
        p.add_argument("--timeout", type=positive_timeout, default=DEFAULT_TIMEOUT_SECS)
        p.add_argument("--env-file", type=Path, default=None)
        p.add_argument("--endpoint", default=None, help="Override API endpoint (testing only)")

    p_exa = sub.add_parser("exa", help="Search via Exa REST API (x-api-key)")
    add_common(p_exa)
    p_exa.add_argument("--days", type=int, default=None, help="Only include pages published within the last N days")
    p_exa.add_argument("--include-domain", action="append", default=[])
    p_exa.add_argument("--exclude-domain", action="append", default=[])

    p_tav = sub.add_parser("tavily", help="Search via Tavily REST API (Bearer, basic depth)")
    add_common(p_tav)
    p_tav.add_argument("--time-range", choices=("day", "week", "month", "year"), default=None)
    p_tav.add_argument("--topic", choices=("general", "news"), default="general")
    p_tav.add_argument("--search-depth", choices=("basic", "advanced"), default="basic")
    p_tav.add_argument("--usage-endpoint", default=None, help="Override Tavily /usage endpoint (testing only)")
    p_tav.add_argument("--include-domain", action="append", default=[])
    p_tav.add_argument("--exclude-domain", action="append", default=[])

    p_any = sub.add_parser("anysearch", help="Search via AnySearch REST API (Bearer or anonymous)")
    add_common(p_any)
    p_any.add_argument("--no-key", action="store_true", help="Force anonymous mode")

    p_anyq = sub.add_parser("anysearch-quota", help="Alias for 'quota anysearch'")
    p_anyq.add_argument("--env-file", type=Path, default=None)
    p_anyq.add_argument("--no-key", action="store_true")

    p_yb = sub.add_parser("yuanbao", help="Search via Tencent Yuanbao WSA SearchPro API (TC3-HMAC-SHA256)")
    add_common(p_yb)
    p_yb.add_argument("--mode", type=int, choices=(0, 1, 2), default=0, help="0=public web, 1=vertical, 2=mixed")
    p_yb.add_argument("--site", default=None, help="Target domain or exclude:a.com|b.com")
    p_yb.add_argument("--freshness", default=None, help="Freshness filter such as d7, m3, y2, or YYYY-MM-DD")

    p_ybq = sub.add_parser("yuanbao-quota", help="Alias for 'quota yuanbao'")
    p_ybq.add_argument("--timeout", type=positive_timeout, default=DEFAULT_TIMEOUT_SECS)
    p_ybq.add_argument("--env-file", type=Path, default=None)
    p_ybq.add_argument("--endpoint", default=None)

    p_db = sub.add_parser("doubao", help="Search via Volcengine Doubao Search API (global/custom)")
    add_common(p_db)
    p_db.add_argument("--version", choices=("global", "custom"), default="global", help="API version (default: global)")

    args = parser.parse_args(argv)
    if args.service in ("yuanbao-quota", "anysearch-quota"):
        args.target = "yuanbao" if args.service == "yuanbao-quota" else "anysearch"
        args.no_probe = False
    if args.service not in ("status", "quota", "guard", "yuanbao-quota", "anysearch-quota"):
        if not args.query.strip():
            parser.error("query must not be empty")
        if args.service == "exa" and args.days is not None and args.days < 1:
            parser.error("--days must be >= 1")
    return args


def main(argv: list[str] | None = None) -> int:
    args = parse_args(sys.argv[1:] if argv is None else argv)
    if args.service == "status":
        return run_status(args.env_file)
    if args.service in ("quota", "yuanbao-quota", "anysearch-quota"):
        return run_quota(args)
    if args.service == "guard":
        return run_guard_cmd(args)

    fetched_at = datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")
    auth_mode = "unknown"
    key_source = "none"
    guard = _build_guard(args.env_file)
    try:
        items, extra, auth_mode, key_source = SEARCH_DISPATCH[args.service](args, guard)
        if not items:
            emit_status(
                service=args.service,
                status="empty",
                auth_mode=auth_mode,
                key_source=key_source,
                fetched_at=fetched_at,
                result_count=0,
                truncated=False,
                **extra,
            )
            return 0
        if args.output_format == "json":
            rendered = json.dumps({"service": args.service, "query": args.query, "results": items},
                                  ensure_ascii=False, indent=2) + "\n"
        else:
            rendered = render_markdown(args.service, args.query, items)
        truncated = len(rendered) > args.max_output_chars
        if truncated:
            marker = "\n[TRUNCATED: bounded preview; increase --max-output-chars for more.]\n"
            rendered = rendered[: args.max_output_chars - len(marker)].rstrip() + marker
        emit_status(
            service=args.service,
            status="partial" if truncated else "ok",
            auth_mode=auth_mode,
            key_source=key_source,
            fetched_at=fetched_at,
            result_count=len(items),
            output_chars=len(rendered),
            truncated=truncated,
            **extra,
        )
        sys.stdout.write(rendered)
        return 3 if truncated else 0
    except GuardError as exc:
        emit_status(
            service=args.service,
            status="error",
            auth_mode=auth_mode,
            key_source=key_source,
            fetched_at=fetched_at,
            truncated=False,
            **exc.extra,
            error=exc.to_error_dict(),
        )
        return 1
    except urllib.error.HTTPError as exc:
        code = (
            "AUTH_ERROR" if exc.code in (401, 403)
            else "QUOTA_EXCEEDED" if exc.code in (402, 432)
            else "RATE_LIMITED" if exc.code == 429
            else "HTTP_ERROR"
        )
        emit_status(
            service=args.service,
            status="error",
            auth_mode=auth_mode,
            key_source=key_source,
            http_status=exc.code,
            fetched_at=fetched_at,
            truncated=False,
            error={"code": code, "message": f"{args.service} returned HTTP {exc.code}"},
        )
        return 1
    except SearchError as exc:
        emit_status(
            service=args.service,
            status="error",
            auth_mode=auth_mode,
            key_source=key_source,
            fetched_at=fetched_at,
            truncated=False,
            **exc.extra,
            error={"code": exc.code, "message": str(exc)},
        )
        return 1
    except (TimeoutError, urllib.error.URLError, http.client.HTTPException, OSError) as exc:
        emit_status(
            service=args.service,
            status="error",
            auth_mode=auth_mode,
            key_source=key_source,
            fetched_at=fetched_at,
            truncated=False,
            error={"code": "REQUEST_FAILED" if _is_preconnect_error(exc) else "OUTCOME_UNKNOWN",
                   "message": f"{args.service} request failed or timed out"},
        )
        return 1


if __name__ == "__main__":
    sys.exit(main())
