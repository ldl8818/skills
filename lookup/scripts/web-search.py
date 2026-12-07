#!/usr/bin/env python3
"""Unified stdlib-only web search CLI for Exa, Tavily, AnySearch, and Tencent Yuanbao (WSA).

Reads only the required key(s) for the chosen service from:
  1. Process environment variables
  2. Explicit --env-file <path>
  3. ${LOOKUP_CONFIG_DIR}/search.env
  4. ${XDG_CONFIG_HOME:-$HOME/.config}/lookup/search.env
  5. ${AGY_REAL_HOME}/.config/lookup/search.env (read-only fallback for profile-isolated clients)

Never mutates os.environ, never prints secrets, and never passes all keys to third-party processes.
Exit codes: 0 ok/empty, 1 request/auth/quota/config error, 2 invalid arguments, 3 bounded preview (truncated).
Exactly one JSON status object is written to stderr after a valid invocation.
"""

from __future__ import annotations

import argparse
from datetime import datetime, timedelta, timezone
import fcntl
import hashlib
import hmac
import http.client
import json
import math
import os
from pathlib import Path
import sys
import tempfile
import urllib.error
import urllib.parse
import urllib.request

DEFAULT_TIMEOUT_SECS = 25.0
DEFAULT_MAX_OUTPUT_CHARS = 40_000
MAX_RESPONSE_BYTES = 5_000_000
USER_AGENT = "lookup-web-search/1.0"

EXA_ENDPOINT = "https://api.exa.ai/search"
TAVILY_ENDPOINT = "https://api.tavily.com/search"
ANYSEARCH_ENDPOINT = "https://api.anysearch.com/v1/search"
DEFAULT_ANYSEARCH_DAILY_LIMIT = 2000
DEFAULT_ANYSEARCH_ANON_DAILY_LIMIT = 20
DEFAULT_ANYSEARCH_DAILY_RESERVE = 15
YUANBAO_ENDPOINT = "https://wsa.tencentcloudapi.com"
YUANBAO_SERVICE = "wsa"
YUANBAO_ACTION = "SearchPro"
YUANBAO_QUOTA_ACTION = "GetFreeQuota"
YUANBAO_VERSION = "2025-05-08"
DEFAULT_YUANBAO_FREE_RESERVE = 15
DOUBAO_GLOBAL_ENDPOINT = "https://open.feedcoopapi.com/search_api/global_search"
DOUBAO_CUSTOM_ENDPOINT = "https://open.feedcoopapi.com/search_api/web_search"

SENSITIVE_HEADERS = ("authorization", "x-api-key")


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


def post_json(url: str, payload: dict, headers: dict[str, str], timeout: float) -> tuple[dict, dict]:
    validate_endpoint(url)
    body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    req_headers = {"Content-Type": "application/json; charset=utf-8", "User-Agent": USER_AGENT, **headers}
    req = urllib.request.Request(url, data=body, headers=req_headers, method="POST")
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


def search_exa(args: argparse.Namespace) -> tuple[list[dict], dict, str, str]:
    key, key_source = resolve_secret("EXA_API_KEY", args.env_file)
    if not key:
        raise SearchError("KEY_NOT_CONFIGURED", "EXA_API_KEY is not configured in env or search.env")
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
    if isinstance(data.get("costDollars"), dict) and "total" in data["costDollars"]:
        extra["cost_dollars"] = data["costDollars"]["total"]
    return items, extra, "api_key", key_source


def search_tavily(args: argparse.Namespace) -> tuple[list[dict], dict, str, str]:
    key, key_source = resolve_secret("TAVILY_API_KEY", args.env_file)
    if not key:
        raise SearchError("KEY_NOT_CONFIGURED", "TAVILY_API_KEY is not configured in env or search.env")
    # Default cost guard: always use basic (1 credit) instead of advanced (2 credits).
    payload: dict = {
        "query": args.query,
        "search_depth": "basic",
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
    extra = {"search_depth": "basic"}
    return items, extra, "api_key", key_source


def _anysearch_is_disabled(env_file: Path | None) -> bool:
    for var in ("ANYSEARCH_DISABLE", "LOOKUP_DISABLE_ANYSEARCH"):
        val, _ = resolve_secret(var, env_file)
        if val and val.strip().lower() in ("1", "true", "yes", "on"):
            return True
    return False


def _anysearch_limits(env_file: Path | None, auth_mode: str) -> tuple[int, int]:
    raw_limit, _ = resolve_secret("ANYSEARCH_DAILY_LIMIT", env_file)
    if auth_mode == "anonymous":
        limit = DEFAULT_ANYSEARCH_ANON_DAILY_LIMIT
    elif not raw_limit:
        limit = DEFAULT_ANYSEARCH_DAILY_LIMIT
    else:
        try:
            limit = int(raw_limit.strip())
        except ValueError as exc:
            raise SearchError("INVALID_CONFIG", "ANYSEARCH_DAILY_LIMIT must be a positive integer") from exc
        if limit < 1:
            raise SearchError("INVALID_CONFIG", "ANYSEARCH_DAILY_LIMIT must be >= 1")

    raw_reserve, _ = resolve_secret("ANYSEARCH_DAILY_RESERVE", env_file)
    if not raw_reserve:
        reserve = DEFAULT_ANYSEARCH_DAILY_RESERVE if auth_mode != "anonymous" else min(2, max(1, limit // 5))
    else:
        try:
            reserve = int(raw_reserve.strip())
        except ValueError as exc:
            raise SearchError("INVALID_CONFIG", "ANYSEARCH_DAILY_RESERVE must be a non-negative integer") from exc
        if reserve < 0:
            raise SearchError("INVALID_CONFIG", "ANYSEARCH_DAILY_RESERVE must be >= 0")
    return limit, reserve


def _anysearch_quota_ledger_path() -> Path:
    explicit = os.environ.get("LOOKUP_STATE_DIR", "").strip()
    if explicit:
        return Path(explicit).expanduser() / "anysearch-daily-quota.json"
    xdg_state = os.environ.get("XDG_STATE_HOME", "").strip()
    base = Path(xdg_state).expanduser() if xdg_state else (Path.home() / ".local" / "state")
    return base / "lookup" / "anysearch-daily-quota.json"


def _anysearch_utc_today() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%d")


def _update_anysearch_ledger(
    auth_mode: str,
    limit: int,
    reserve: int,
    *,
    increment: int = 0,
    mark_exhausted: str | None = None,
) -> dict:
    ledger_path = _anysearch_quota_ledger_path()
    today = _anysearch_utc_today()
    try:
        ledger_path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        lock_path = ledger_path.parent / ".anysearch-daily-quota.lock"
        lock_fd = os.open(str(lock_path), os.O_CREAT | os.O_RDWR, 0o600)
    except OSError as exc:
        raise SearchError(
            "QUOTA_CHECK_FAILED",
            "Refusing AnySearch because daily quota ledger is unavailable; switch to OpenCLI or stop",
        ) from exc
    try:
        fcntl.flock(lock_fd, fcntl.LOCK_EX)
        data: dict = {"version": 1, "buckets": {}}
        if ledger_path.exists():
            try:
                loaded = json.loads(ledger_path.read_text(encoding="utf-8"))
                if not isinstance(loaded, dict) or not isinstance(loaded.get("buckets"), dict):
                    raise ValueError("invalid ledger schema")
                data = loaded
            except (OSError, ValueError) as exc:
                raise SearchError(
                    "QUOTA_CHECK_FAILED",
                    f"Refusing AnySearch because daily quota ledger is unreadable ({ledger_path}); switch to OpenCLI or stop",
                ) from exc
        bucket = data["buckets"].get(auth_mode)
        if not isinstance(bucket, dict) or bucket.get("date_utc") != today:
            bucket = {"date_utc": today, "used": 0, "exhausted": False, "exhausted_reason": None}
        used = bucket.get("used", 0)
        exhausted = bool(bucket.get("exhausted", False))
        reason = bucket.get("exhausted_reason")
        if isinstance(used, bool) or not isinstance(used, int) or used < 0:
            raise SearchError(
                "QUOTA_CHECK_FAILED",
                "Refusing AnySearch because daily quota counter is corrupted; switch to OpenCLI or stop",
            )
        changed = False
        if increment:
            used += increment
            changed = True
        if mark_exhausted:
            exhausted = True
            reason = mark_exhausted
            changed = True
        if changed:
            bucket = {"date_utc": today, "used": used, "exhausted": exhausted, "exhausted_reason": reason}
            data["buckets"][auth_mode] = bucket
            fd, tmp_name = tempfile.mkstemp(prefix=".anysearch-quota-", dir=str(ledger_path.parent))
            try:
                with os.fdopen(fd, "w", encoding="utf-8") as handle:
                    json.dump(data, handle, ensure_ascii=False, indent=2)
                    handle.write("\n")
                    handle.flush()
                    os.fsync(handle.fileno())
                os.chmod(tmp_name, 0o600)
                os.replace(tmp_name, ledger_path)
            finally:
                if os.path.exists(tmp_name):
                    os.unlink(tmp_name)
        remaining = 0 if exhausted else max(0, limit - used)
        return {
            "daily_date_utc": today,
            "daily_used": used,
            "daily_limit": limit,
            "daily_remaining": remaining,
            "daily_reserve": reserve,
            "daily_exhausted": exhausted,
            "exhausted_reason": reason,
        }
    finally:
        try:
            fcntl.flock(lock_fd, fcntl.LOCK_UN)
        finally:
            os.close(lock_fd)


def search_anysearch(args: argparse.Namespace) -> tuple[list[dict], dict, str, str]:
    if _anysearch_is_disabled(args.env_file):
        raise SearchError(
            "SERVICE_DISABLED",
            "AnySearch is disabled by ANYSEARCH_DISABLE/LOOKUP_DISABLE_ANYSEARCH; switch to OpenCLI channel or stop",
        )
    key: str | None = None
    key_source = "none"
    if not args.no_key:
        key, key_source = resolve_secret("ANYSEARCH_API_KEY", args.env_file)
    auth_mode = "api_key" if key else "anonymous"
    limit, reserve = _anysearch_limits(args.env_file, auth_mode)
    quota = _update_anysearch_ledger(auth_mode, limit, reserve)
    if quota["daily_exhausted"] or quota["daily_remaining"] <= reserve:
        raise SearchError(
            "QUOTA_EXCEEDED",
            f"AnySearch daily free quota reached safety floor (date_utc={quota['daily_date_utc']}, used={quota['daily_used']}, limit={limit}, remaining={quota['daily_remaining']}, reserve={reserve}); refusing request to prevent charges. Switch to OpenCLI channel if applicable, or stop/use another free provider.",
            extra=quota,
        )
    headers = {"Authorization": f"Bearer {key}"} if key else {}
    payload: dict = {"query": args.query, "max_results": args.limit}
    endpoint = args.endpoint or ANYSEARCH_ENDPOINT
    try:
        data, resp_headers = post_json(endpoint, payload, headers, args.timeout)
    except urllib.error.HTTPError as exc:
        if exc.code == 402:
            locked = _update_anysearch_ledger(auth_mode, limit, reserve, mark_exhausted="http_402")
            raise SearchError(
                "QUOTA_EXCEEDED",
                "AnySearch returned HTTP 402 (daily free quota exhausted); locked for remainder of UTC day (resets 08:00 Asia/Shanghai). Switch to OpenCLI channel if applicable, or stop.",
                extra=locked,
            ) from exc
        raise
    if data.get("code") not in (0, None):
        msg = str(data.get("message") or f"AnySearch returned code {data.get('code')}")
        if data.get("code") == 402 or any(tok in msg.lower() for tok in ("quota", "credit", "insufficient")):
            locked = _update_anysearch_ledger(auth_mode, limit, reserve, mark_exhausted=f"code_{data.get('code')}")
            raise SearchError("QUOTA_EXCEEDED", msg, extra=locked)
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
    # Official rule: AnySearch deducts 1 credit for successful non-empty results.
    updated_quota = _update_anysearch_ledger(auth_mode, limit, reserve, increment=(1 if items else 0))
    extra: dict = {
        "daily_date_utc": updated_quota["daily_date_utc"],
        "daily_used": updated_quota["daily_used"],
        "daily_limit": updated_quota["daily_limit"],
        "daily_remaining": updated_quota["daily_remaining"],
        "daily_reserve": updated_quota["daily_reserve"],
    }
    if "x-ratelimit-remaining" in resp_headers:
        try:
            extra["ratelimit_remaining"] = int(resp_headers["x-ratelimit-remaining"])
        except ValueError:
            pass
    return items, extra, auth_mode, key_source


def _yuanbao_is_disabled(env_file: Path | None) -> bool:
    for var in ("YUANBAO_DISABLE", "LOOKUP_DISABLE_YUANBAO"):
        val, _ = resolve_secret(var, env_file)
        if val and val.strip().lower() in ("1", "true", "yes", "on"):
            return True
    return False


def _yuanbao_reserve(env_file: Path | None) -> int:
    raw, _ = resolve_secret("YUANBAO_FREE_QUOTA_RESERVE", env_file)
    if not raw:
        return DEFAULT_YUANBAO_FREE_RESERVE
    try:
        value = int(raw.strip())
    except ValueError as exc:
        raise SearchError("INVALID_CONFIG", "YUANBAO_FREE_QUOTA_RESERVE must be a non-negative integer") from exc
    if value < 0:
        raise SearchError("INVALID_CONFIG", "YUANBAO_FREE_QUOTA_RESERVE must be >= 0")
    return value


def _yuanbao_post(
    secret_id: str,
    secret_key: str,
    endpoint: str,
    action: str,
    payload: dict,
    timeout: float,
) -> dict:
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
            else "RATE_LIMITED" if "RequestLimitExceeded" in code
            else "QUOTA_EXCEEDED" if "ResourceInsufficient" in code or "Quota" in code
            else "UPSTREAM_ERROR"
        )
        raise SearchError(mapped, f"{code}: {msg[:200]}")
    return response


def fetch_yuanbao_quota(
    secret_id: str,
    secret_key: str,
    endpoint: str,
    timeout: float,
    reserve: int,
) -> dict:
    try:
        response = _yuanbao_post(secret_id, secret_key, endpoint, YUANBAO_QUOTA_ACTION, {}, timeout)
    except SearchError as exc:
        if exc.code in ("AUTH_ERROR", "RATE_LIMITED", "QUOTA_EXCEEDED"):
            raise
        raise SearchError(
            "QUOTA_CHECK_FAILED",
            f"Refusing Yuanbao SearchPro because GetFreeQuota check failed ({exc.code}); switch to OpenCLI or another free provider",
        ) from exc
    except (urllib.error.HTTPError, TimeoutError, urllib.error.URLError, http.client.HTTPException, OSError) as exc:
        raise SearchError(
            "QUOTA_CHECK_FAILED",
            "Refusing Yuanbao SearchPro because GetFreeQuota check failed; switch to OpenCLI or another free provider",
        ) from exc
    total = response.get("QuotaCount")
    used = response.get("UsedCount")
    remaining = response.get("RemainingCount")
    if (
        isinstance(total, bool) or not isinstance(total, int)
        or isinstance(used, bool) or not isinstance(used, int)
        or isinstance(remaining, bool) or not isinstance(remaining, int)
        or total < 0 or used < 0 or remaining < 0
    ):
        raise SearchError(
            "QUOTA_CHECK_FAILED",
            "Refusing Yuanbao SearchPro because GetFreeQuota returned invalid quota fields; switch to OpenCLI or another free provider",
        )
    return {
        "quota_total": total,
        "quota_used": used,
        "quota_remaining": remaining,
        "quota_reserve": reserve,
    }


def search_yuanbao(args: argparse.Namespace) -> tuple[list[dict], dict, str, str]:
    if _yuanbao_is_disabled(args.env_file):
        raise SearchError(
            "SERVICE_DISABLED",
            "Tencent Yuanbao WSA is disabled by YUANBAO_DISABLE/LOOKUP_DISABLE_YUANBAO; switch to OpenCLI (opencli-run.mjs weixin search) or another free provider",
        )
    secret_id, id_source = resolve_secret("TENCENT_WSA_SECRET_ID", args.env_file)
    secret_key, key_source = resolve_secret("TENCENT_WSA_SECRET_KEY", args.env_file)
    if not secret_id or not secret_key:
        raise SearchError(
            "KEY_NOT_CONFIGURED",
            "TENCENT_WSA_SECRET_ID and TENCENT_WSA_SECRET_KEY must both be configured in env or search.env",
        )
    endpoint = validate_endpoint(args.endpoint or YUANBAO_ENDPOINT)
    reserve = _yuanbao_reserve(args.env_file)
    quota = fetch_yuanbao_quota(secret_id, secret_key, endpoint, args.timeout, reserve)
    if quota["quota_remaining"] <= reserve:
        raise SearchError(
            "QUOTA_EXCEEDED",
            f"Tencent WSA free quota reached safety floor (remaining={quota['quota_remaining']}, reserve={reserve}, total={quota['quota_total']}); refusing SearchPro to prevent pay-as-you-go charges. Switch to OpenCLI (opencli-run.mjs weixin search) or another free provider.",
            extra=quota,
        )
    # SearchPro Cnt accepts 10, 20, 30, 40, 50.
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
    extra: dict = {
        "quota_total": quota["quota_total"],
        "quota_used": quota["quota_used"] + 1,
        "quota_remaining": max(0, quota["quota_remaining"] - 1),
        "quota_reserve": reserve,
    }
    if response.get("RequestId"):
        extra["request_id"] = response.get("RequestId")
    return items, extra, "tc3_key", (id_source if id_source == key_source else "mixed")


def search_doubao(args: argparse.Namespace) -> tuple[list[dict], dict, str, str]:
    key, key_source = resolve_secret("DOUBAO_SEARCH_API_KEY", args.env_file)
    if not key:
        raise SearchError("KEY_NOT_CONFIGURED", "DOUBAO_SEARCH_API_KEY is not configured in env or search.env")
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
        mapped = (
            "AUTH_ERROR" if "Auth" in code or "Unauthorized" in code
            else "RATE_LIMITED" if "Limit" in code or "Throttl" in code
            else "QUOTA_EXCEEDED" if "Quota" in code or "Insufficient" in code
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
    return items, {"version": version}, "api_key", key_source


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


def positive_timeout(raw: str) -> float:
    try:
        value = float(raw)
    except ValueError as exc:
        raise argparse.ArgumentTypeError("must be a number") from exc
    if not math.isfinite(value) or value <= 0 or value > 120:
        raise argparse.ArgumentTypeError("must be between 0 and 120 seconds")
    return value


def positive_limit(raw: str) -> int:
    try:
        value = int(raw)
    except ValueError as exc:
        raise argparse.ArgumentTypeError("must be an integer") from exc
    if value < 1 or value > 20:
        raise argparse.ArgumentTypeError("must be between 1 and 20")
    return value


def positive_chars(raw: str) -> int:
    try:
        value = int(raw)
    except ValueError as exc:
        raise argparse.ArgumentTypeError("must be an integer") from exc
    if value < 256:
        raise argparse.ArgumentTypeError("must be at least 256")
    return value


def run_status(env_file: Path | None) -> int:
    checked = [str(p) for p in candidate_env_files(env_file)]
    existing_files = [str(p) for p in candidate_env_files(env_file) if p.is_file()]
    exa_val, exa_src = resolve_secret("EXA_API_KEY", env_file)
    tav_val, tav_src = resolve_secret("TAVILY_API_KEY", env_file)
    any_val, any_src = resolve_secret("ANYSEARCH_API_KEY", env_file)
    tc_id, tc_id_src = resolve_secret("TENCENT_WSA_SECRET_ID", env_file)
    tc_key, tc_key_src = resolve_secret("TENCENT_WSA_SECRET_KEY", env_file)
    doubao_val, doubao_src = resolve_secret("DOUBAO_SEARCH_API_KEY", env_file)
    report = {
        "provider": "lookup/web-search",
        "env_files_checked": checked,
        "env_files_present": existing_files,
        "services": {
            "exa": {"configured": bool(exa_val), "key_source": exa_src, "anonymous_supported": False},
            "tavily": {"configured": bool(tav_val), "key_source": tav_src, "anonymous_supported": False},
            "anysearch": {
                "configured": bool(any_val),
                "key_source": any_src,
                "anonymous_supported": True,
                "disabled": _anysearch_is_disabled(env_file),
                "daily_limit": _anysearch_limits(env_file, "api_key" if any_val else "anonymous")[0],
                "daily_reserve": _anysearch_limits(env_file, "api_key" if any_val else "anonymous")[1],
            },
            "yuanbao": {
                "configured": bool(tc_id and tc_key),
                "key_source": tc_id_src if (tc_id and tc_key) else "none",
                "anonymous_supported": False,
                "disabled": _yuanbao_is_disabled(env_file),
                "free_quota_reserve": _yuanbao_reserve(env_file),
            },
            "doubao": {"configured": bool(doubao_val), "key_source": doubao_src, "anonymous_supported": False},
        },
    }
    sys.stdout.write(json.dumps(report, ensure_ascii=False, indent=2) + "\n")
    return 0


def parse_args(argv: list[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Unified stdlib web search for Exa, Tavily, AnySearch, and Tencent Yuanbao.")
    sub = parser.add_subparsers(dest="service", required=True)

    p_status = sub.add_parser("status", help="Offline check of configured search keys (never prints secret values)")
    p_status.add_argument("--env-file", type=Path, default=None)

    def add_common(p: argparse.ArgumentParser) -> None:
        p.add_argument("query", help="Search query")
        p.add_argument("--limit", type=positive_limit, default=5, help="Max results (1-20, default: 5)")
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
    p_tav.add_argument("--include-domain", action="append", default=[])
    p_tav.add_argument("--exclude-domain", action="append", default=[])

    p_any = sub.add_parser("anysearch", help="Search via AnySearch REST API (Bearer or anonymous)")
    add_common(p_any)
    p_any.add_argument("--no-key", action="store_true", help="Force anonymous mode")

    p_anyq = sub.add_parser("anysearch-quota", help="Check local AnySearch UTC-day quota ledger (0 search cost)")
    p_anyq.add_argument("--env-file", type=Path, default=None)
    p_anyq.add_argument("--no-key", action="store_true", help="Inspect anonymous bucket instead of api_key bucket")

    p_yb = sub.add_parser("yuanbao", help="Search via Tencent Yuanbao WSA SearchPro API (TC3-HMAC-SHA256)")
    add_common(p_yb)
    p_yb.add_argument("--mode", type=int, choices=(0, 1, 2), default=0, help="0=public web, 1=vertical, 2=mixed")
    p_yb.add_argument("--site", default=None, help="Target domain or exclude:a.com|b.com")
    p_yb.add_argument("--freshness", default=None, help="Freshness filter such as d7, m3, y2, or YYYY-MM-DD")

    p_ybq = sub.add_parser("yuanbao-quota", help="Check live Tencent Yuanbao WSA free quota (read-only, 0 search cost)")
    p_ybq.add_argument("--timeout", type=positive_timeout, default=DEFAULT_TIMEOUT_SECS)
    p_ybq.add_argument("--env-file", type=Path, default=None)
    p_ybq.add_argument("--endpoint", default=None, help="Override API endpoint (testing only)")

    p_db = sub.add_parser("doubao", help="Search via Volcengine Doubao Search API (global/custom)")
    add_common(p_db)
    p_db.add_argument("--version", choices=("global", "custom"), default="global", help="API version (default: global)")

    args = parser.parse_args(argv)
    if args.service not in ("status", "yuanbao-quota", "anysearch-quota"):
        if not args.query.strip():
            parser.error("query must not be empty")
        if args.service == "exa" and args.days is not None and args.days < 1:
            parser.error("--days must be >= 1")
    return args


def run_yuanbao_quota(args: argparse.Namespace) -> int:
    fetched_at = datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")
    try:
        disabled = _yuanbao_is_disabled(args.env_file)
        secret_id, id_source = resolve_secret("TENCENT_WSA_SECRET_ID", args.env_file)
        secret_key, key_source = resolve_secret("TENCENT_WSA_SECRET_KEY", args.env_file)
        if not secret_id or not secret_key:
            raise SearchError(
                "KEY_NOT_CONFIGURED",
                "TENCENT_WSA_SECRET_ID and TENCENT_WSA_SECRET_KEY must both be configured in env or search.env",
            )
        endpoint = validate_endpoint(args.endpoint or YUANBAO_ENDPOINT)
        reserve = _yuanbao_reserve(args.env_file)
        quota = fetch_yuanbao_quota(secret_id, secret_key, endpoint, args.timeout, reserve)
        payload = {
            "provider": "lookup/web-search",
            "service": "yuanbao",
            "status": "disabled" if disabled else ("quota_floor" if quota["quota_remaining"] <= reserve else "ok"),
            "disabled": disabled,
            "can_search_free": (not disabled) and (quota["quota_remaining"] > reserve),
            "key_source": id_source if id_source == key_source else "mixed",
            "fetched_at": fetched_at,
            **quota,
        }
        sys.stdout.write(json.dumps(payload, ensure_ascii=False, indent=2) + "\n")
        return 0
    except SearchError as exc:
        emit_status(
            service="yuanbao",
            status="error",
            fetched_at=fetched_at,
            truncated=False,
            **exc.extra,
            error={"code": exc.code, "message": str(exc)},
        )
        return 1


def run_anysearch_quota(args: argparse.Namespace) -> int:
    fetched_at = datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")
    try:
        disabled = _anysearch_is_disabled(args.env_file)
        key = None
        key_source = "none"
        if not args.no_key:
            key, key_source = resolve_secret("ANYSEARCH_API_KEY", args.env_file)
        auth_mode = "api_key" if key else "anonymous"
        limit, reserve = _anysearch_limits(args.env_file, auth_mode)
        quota = _update_anysearch_ledger(auth_mode, limit, reserve)
        blocked = disabled or quota["daily_exhausted"] or quota["daily_remaining"] <= reserve
        payload = {
            "provider": "lookup/web-search",
            "service": "anysearch",
            "auth_mode": auth_mode,
            "key_source": key_source,
            "status": "disabled" if disabled else ("quota_floor" if blocked else "ok"),
            "disabled": disabled,
            "can_search_free": not blocked,
            "resets_at": "00:00 UTC (08:00 Asia/Shanghai)",
            "note": "Local per-machine ledger; multi-device sharing of the same key should set a conservative ANYSEARCH_DAILY_LIMIT.",
            "fetched_at": fetched_at,
            **quota,
        }
        sys.stdout.write(json.dumps(payload, ensure_ascii=False, indent=2) + "\n")
        return 0
    except SearchError as exc:
        emit_status(
            service="anysearch",
            status="error",
            fetched_at=fetched_at,
            truncated=False,
            **exc.extra,
            error={"code": exc.code, "message": str(exc)},
        )
        return 1


def main(argv: list[str] | None = None) -> int:
    args = parse_args(sys.argv[1:] if argv is None else argv)
    if args.service == "status":
        return run_status(args.env_file)
    if args.service == "yuanbao-quota":
        return run_yuanbao_quota(args)
    if args.service == "anysearch-quota":
        return run_anysearch_quota(args)

    fetched_at = datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")
    auth_mode = "unknown"
    key_source = "none"
    try:
        dispatch = {
            "exa": search_exa,
            "tavily": search_tavily,
            "anysearch": search_anysearch,
            "yuanbao": search_yuanbao,
            "doubao": search_doubao,
        }
        items, extra, auth_mode, key_source = dispatch[args.service](args)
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
    except urllib.error.HTTPError as exc:
        code = (
            "AUTH_ERROR" if exc.code in (401, 403)
            else "QUOTA_EXCEEDED" if exc.code == 402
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
    except (TimeoutError, urllib.error.URLError, http.client.HTTPException, OSError):
        emit_status(
            service=args.service,
            status="error",
            auth_mode=auth_mode,
            key_source=key_source,
            fetched_at=fetched_at,
            truncated=False,
            error={"code": "REQUEST_FAILED", "message": f"{args.service} request failed or timed out"},
        )
        return 1


if __name__ == "__main__":
    sys.exit(main())
