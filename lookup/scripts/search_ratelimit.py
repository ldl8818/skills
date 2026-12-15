#!/usr/bin/env python3
"""Cross-process host rate limiter, 429/CAPTCHA cooldown guard, and safe HTTP transport.

Stdlib-only by default (sqlite3 WAL + urllib.request), with an optional pluggable
curl_cffi transport when installed in the runtime environment.

Design invariants:
  - State lives under resolve_state_root() / "host_ratelimit.sqlite" (0700 dir, 0600 db),
    never inside the repository working tree.
  - Every host reservation uses atomic BEGIN IMMEDIATE and respects the caller deadline.
  - HTTP 429 records a clamped cooldown respecting Retry-After (both origin and final host).
  - CAPTCHA / anti-bot challenge responses immediately trigger CAPTCHA_COOLDOWN and fail
    with CAPTCHA_BLOCKED; this module never retries or attempts to bypass challenges.
  - Redirects (stdlib and curl_cffi alike) block HTTPS->HTTP downgrades, reject credentialed
    URLs, and strip sensitive auth headers across origins; this module is the single source of
    those rules for web-search.py too.
"""

from __future__ import annotations

from contextlib import closing
from dataclasses import dataclass
from datetime import timezone
from email.utils import parsedate_to_datetime
import gzip
import http.client
import math
import os
from pathlib import Path
import re
import sqlite3
import threading
import time
from typing import Any, Mapping
import urllib.error
import urllib.parse
import urllib.request
import zlib

from quota_guard import resolve_state_root


DEFAULT_MIN_INTERVAL_SECS = 2.0
RATE_LIMIT_COOLDOWN_SECS = 300.0
CAPTCHA_COOLDOWN_SECS = 900.0
MAX_COOLDOWN_SECS = 3600.0
MAX_RESPONSE_BYTES = 5_000_000
SENSITIVE_HEADERS = frozenset({"authorization", "x-api-key", "cookie"})

_BLOCKED_PATH_MARKERS = (
    "/captcha",
    "/showcaptcha",
    "/antispider",
    "/sorry/",
    "/wappass/captcha",
)

_BLOCKED_HTML_PATTERNS = (
    re.compile(r'<form\b[^>]*(?:id=["\']challenge-form["\']|action=["\'][^"\']*captcha)', re.I),
    re.compile(r'<input\b[^>]*name=["\']captcha["\']', re.I),
    re.compile(r'<iframe\b[^>]*src=["\'][^"\']*captcha', re.I),
    re.compile(r'<script\b[^>]*(?:x5sec|_____tmd_____/|window\._config_)', re.I),
)

_BLOCKED_TITLE_MARKERS = (
    "验证码",
    "用户验证",
    "安全验证",
    "访问异常",
    "just a moment",
    "attention required",
    "are you a robot",
    "unusual traffic",
)

_TITLE_RE = re.compile(r"<title\b[^>]*>(.*?)</title>", re.I | re.S)


class HostBlockedError(RuntimeError):
    """Structured error raised when a host is in cooldown, rate-limited, or blocked by CAPTCHA."""

    def __init__(
        self,
        code: str,
        host: str,
        message: str,
        *,
        remaining_s: float = 0.0,
        reason: str = "",
        retry_after_s: float | None = None,
    ):
        super().__init__(message)
        self.code = code
        self.host = host
        self.remaining_s = max(0.0, float(remaining_s))
        self.reason = reason
        self.retry_after_s = retry_after_s

    def to_extra(self) -> dict[str, Any]:
        out: dict[str, Any] = {
            "blocked_host": self.host,
            "cooldown_remaining_s": round(self.remaining_s, 1),
            "block_reason": self.reason,
        }
        if self.retry_after_s is not None:
            out["retry_after_s"] = round(self.retry_after_s, 1)
        return out


class SearchDeadline:
    """Monotonic deadline tracker shared across retries, waits, and network I/O."""

    def __init__(self, timeout_s: float):
        if not math.isfinite(timeout_s) or timeout_s <= 0:
            raise ValueError("timeout_s must be a positive finite number")
        self.end = time.monotonic() + float(timeout_s)

    def remaining(self) -> float:
        budget = self.end - time.monotonic()
        if budget <= 0:
            raise TimeoutError("search request exceeded deadline")
        return budget


@dataclass(frozen=True)
class HttpResponseData:
    url: str
    status: int
    headers: dict[str, str]
    body: bytes
    encoding: str
    transport: str = "stdlib"

    def text(self) -> str:
        try:
            return self.body.decode(self.encoding or "utf-8", errors="replace")
        except LookupError:
            return self.body.decode("utf-8", errors="replace")


def default_ratelimit_db_path() -> Path:
    return resolve_state_root() / "host_ratelimit.sqlite"


def normalize_host(url_or_host: str) -> str:
    raw = (url_or_host or "").strip()
    if "://" in raw:
        host = urllib.parse.urlsplit(raw).hostname or ""
    else:
        host = raw.split("/", 1)[0].split(":", 1)[0]
    host = host.strip().lower().rstrip(".")
    if not host:
        raise ValueError("request target must include a valid host")
    return host


def retry_after_seconds(
    value: str | None,
    *,
    default: float = RATE_LIMIT_COOLDOWN_SECS,
    max_seconds: float = MAX_COOLDOWN_SECS,
) -> float:
    """Parse HTTP Retry-After header (seconds or HTTP-date), clamped to [0, max_seconds]."""
    if value is None or not str(value).strip():
        return min(default, max_seconds)
    raw = str(value).strip()
    if raw.isascii() and raw.isdigit():
        return min(float(int(raw)), max_seconds)
    try:
        parsed = parsedate_to_datetime(raw)
    except (TypeError, ValueError, OverflowError):
        return min(default, max_seconds)
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    delta = max(0.0, parsed.timestamp() - time.time())
    return min(delta, max_seconds)


def _header_get(headers: Mapping[str, str], name: str) -> str:
    target = name.lower()
    for key, val in headers.items():
        if key.lower() == target:
            return str(val)
    return ""


def detect_block(
    url: str,
    status_code: int,
    headers: Mapping[str, str],
    html_text: str = "",
) -> tuple[str, str] | None:
    """Detect CAPTCHA / anti-bot blocks. Returns (code, reason) or None."""
    if _header_get(headers, "x-yandex-captcha").lower() == "captcha":
        return ("CAPTCHA_BLOCKED", "x-yandex-captcha header")

    location = _header_get(headers, "location")
    candidates = [url]
    if location:
        candidates.append(urllib.parse.urljoin(url, location))
    for candidate in candidates:
        path_lower = (urllib.parse.urlsplit(candidate).path or "").lower()
        for marker in _BLOCKED_PATH_MARKERS:
            if marker in path_lower:
                return ("CAPTCHA_BLOCKED", f"blocked path marker {marker}")

    if html_text:
        snippet = html_text[:65536]
        for pattern in _BLOCKED_HTML_PATTERNS:
            if pattern.search(snippet):
                return ("CAPTCHA_BLOCKED", "anti-bot challenge markup")
        title_match = _TITLE_RE.search(snippet[:16384])
        if title_match:
            title_lower = " ".join(title_match.group(1).split()).lower()
            for marker in _BLOCKED_TITLE_MARKERS:
                if marker in title_lower:
                    return ("CAPTCHA_BLOCKED", f"blocked title marker {marker}")

    if status_code == 429:
        return ("RATE_LIMITED", "HTTP 429")
    return None


class HostRateLimiter:
    """Cross-process per-host pacing and cooldown state machine backed by SQLite WAL."""

    _PROC_LOCK = threading.Lock()

    def __init__(
        self,
        db_path: Path | None = None,
        *,
        default_interval: float = DEFAULT_MIN_INTERVAL_SECS,
    ):
        if not math.isfinite(default_interval) or default_interval < 0:
            raise ValueError("default_interval must be a non-negative finite number")
        self.path = Path(db_path) if db_path is not None else default_ratelimit_db_path()
        self.default_interval = float(default_interval)

    def _connect(self, budget_s: float) -> sqlite3.Connection:
        self.path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        existed = self.path.exists()
        wait_s = max(0.5, min(float(budget_s), 30.0))
        conn = sqlite3.connect(
            str(self.path),
            timeout=wait_s,
            isolation_level=None,
        )
        if not existed:
            try:
                os.chmod(self.path, 0o600)
            except OSError:
                pass
        conn.execute(f"PRAGMA busy_timeout={int(wait_s * 1000)}")
        try:
            conn.execute("PRAGMA journal_mode=WAL")
            conn.execute("PRAGMA synchronous=NORMAL")
        except sqlite3.OperationalError:
            # Another process may be toggling WAL simultaneously; busy_timeout still protects transactions.
            pass
        return conn

    def _run_tx(self, budget_s: float, fn):
        deadline_at = time.monotonic() + max(0.5, min(float(budget_s), 30.0))
        while True:
            try:
                with self._PROC_LOCK:
                    with closing(self._connect(max(0.5, deadline_at - time.monotonic()))) as conn:
                        conn.execute("BEGIN IMMEDIATE")
                        try:
                            self._ensure_schema(conn)
                            result = fn(conn)
                            conn.execute("COMMIT")
                            return result
                        except Exception:
                            try:
                                conn.execute("ROLLBACK")
                            except sqlite3.Error:
                                pass
                            raise
            except sqlite3.OperationalError as exc:
                msg = str(exc).lower()
                if ("locked" in msg or "busy" in msg) and time.monotonic() < deadline_at:
                    time.sleep(0.02)
                    continue
                raise

    def _ensure_schema(self, conn: sqlite3.Connection) -> None:
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS host_state (
                host TEXT PRIMARY KEY,
                next_request REAL NOT NULL DEFAULT 0,
                cooldown_until REAL NOT NULL DEFAULT 0,
                reason TEXT NOT NULL DEFAULT '',
                updated_at REAL NOT NULL DEFAULT 0
            )
            """
        )

    def _check_locked(self, conn: sqlite3.Connection, host: str) -> tuple[float, float, str] | None:
        row = conn.execute(
            "SELECT next_request, cooldown_until, reason FROM host_state WHERE host = ?",
            (host,),
        ).fetchone()
        now = time.time()
        if row is not None and float(row[1]) > now:
            rem = float(row[1]) - now
            reason = str(row[2] or "cooldown")
            raise HostBlockedError(
                "HOST_COOLDOWN",
                host,
                f"host {host} is in cooldown for {rem:.1f}s ({reason})",
                remaining_s=rem,
                reason=reason,
                retry_after_s=rem,
            )
        return row

    def check(self, host_or_url: str, deadline: SearchDeadline | None = None) -> None:
        host = normalize_host(host_or_url)
        budget = deadline.remaining() if deadline is not None else 5.0
        self._run_tx(budget, lambda conn: self._check_locked(conn, host))

    def reserve(
        self,
        host_or_url: str,
        deadline: SearchDeadline,
        *,
        min_interval: float | None = None,
    ) -> float:
        """Reserve the next request slot for host and sleep until eligible. Returns waited seconds."""
        host = normalize_host(host_or_url)
        interval = self.default_interval if min_interval is None else float(min_interval)
        if not math.isfinite(interval) or interval < 0:
            raise ValueError("min_interval must be a non-negative finite number")

        budget = deadline.remaining()

        def _reserve_tx(conn: sqlite3.Connection) -> float:
            row = self._check_locked(conn, host)
            now = time.time()
            slot = max(now, float(row[0]) if row else now)
            delay_s = slot - now
            if delay_s >= deadline.remaining():
                raise TimeoutError(
                    f"host {host} pacing wait {delay_s:.2f}s exceeds search deadline"
                )
            conn.execute(
                """
                INSERT INTO host_state(host, next_request, updated_at)
                VALUES (?, ?, ?)
                ON CONFLICT(host) DO UPDATE SET
                    next_request = excluded.next_request,
                    updated_at = excluded.updated_at
                """,
                (host, slot + interval, now),
            )
            return delay_s

        delay = self._run_tx(budget, _reserve_tx)

        waited = 0.0
        if delay > 0:
            wake = time.monotonic() + delay
            while True:
                wait = wake - time.monotonic()
                if wait <= 0:
                    break
                step = min(wait, deadline.remaining(), 5.0)
                time.sleep(step)
                waited += step
            # Re-check in case another process tripped cooldown while we waited.
            self.check(host, deadline)
        deadline.remaining()
        return waited

    def record_cooldown(
        self,
        host_or_url: str,
        duration_s: float,
        reason: str,
    ) -> float:
        """Record or extend cooldown window for host. Clamped to [0, MAX_COOLDOWN_SECS]."""
        host = normalize_host(host_or_url)
        if not math.isfinite(duration_s) or duration_s < 0:
            raise ValueError("duration_s must be a non-negative finite number")
        clamped = min(float(duration_s), MAX_COOLDOWN_SECS)
        now = time.time()
        until = now + clamped

        def _cd_tx(conn: sqlite3.Connection) -> float:
            conn.execute(
                """
                INSERT INTO host_state(host, cooldown_until, reason, updated_at)
                VALUES (?, ?, ?, ?)
                ON CONFLICT(host) DO UPDATE SET
                    cooldown_until = MAX(host_state.cooldown_until, excluded.cooldown_until),
                    reason = CASE
                        WHEN excluded.cooldown_until >= host_state.cooldown_until
                        THEN excluded.reason
                        ELSE host_state.reason
                    END,
                    updated_at = excluded.updated_at
                """,
                (host, until, str(reason)[:200], now),
            )
            return until

        return self._run_tx(5.0, _cd_tx)

    def clear_cooldown(self, host_or_url: str | None = None) -> int:
        """Clear cooldown for one host or all hosts. Returns affected rows."""
        if not self.path.exists():
            return 0

        def _clear_tx(conn: sqlite3.Connection) -> int:
            if host_or_url is None or host_or_url == "all":
                cur = conn.execute("UPDATE host_state SET cooldown_until = 0, reason = ''")
            else:
                host = normalize_host(host_or_url)
                cur = conn.execute(
                    "UPDATE host_state SET cooldown_until = 0, reason = '' WHERE host = ?",
                    (host,),
                )
            return cur.rowcount

        return self._run_tx(5.0, _clear_tx)

    def inspect_active_cooldowns(self) -> list[dict[str, Any]]:
        """Return currently active cooldown entries without mutating state."""
        if not self.path.exists():
            return []
        now = time.time()

        def _inspect_tx(conn: sqlite3.Connection) -> list[dict[str, Any]]:
            rows = conn.execute(
                """
                SELECT host, cooldown_until, reason
                FROM host_state
                WHERE cooldown_until > ?
                ORDER BY cooldown_until DESC
                """,
                (now,),
            ).fetchall()
            return [
                {
                    "host": str(host),
                    "remaining_s": round(float(until) - now, 1),
                    "reason": str(reason),
                }
                for host, until, reason in rows
            ]

        return self._run_tx(3.0, _inspect_tx)


def validate_http_url(url: str) -> str:
    raw = (url or "").strip()
    if not raw or any(ord(c) < 32 or ord(c) == 127 for c in raw):
        raise ValueError("URL must be a non-empty string without control characters")
    parsed = urllib.parse.urlsplit(raw)
    if parsed.scheme not in ("http", "https") or not parsed.hostname:
        raise ValueError("only HTTP(S) URLs are supported")
    if parsed.username is not None or parsed.password is not None:
        raise ValueError("URLs containing embedded credentials are not supported")
    return raw


def redirect_violation(old_url: str, new_url: str) -> tuple[str, str] | None:
    """Return (code, message) if a redirect hop is unsafe, else None. Shared by all transports."""
    raw = new_url or ""
    if any(ord(c) < 32 or ord(c) == 127 for c in raw):
        return ("REDIRECT_REJECTED", "redirect target contains control characters")
    new_parsed = urllib.parse.urlsplit(raw)
    if new_parsed.scheme not in ("http", "https") or not new_parsed.hostname:
        return ("REDIRECT_REJECTED", "redirect target must be a valid HTTP(S) URL")
    if new_parsed.username is not None or new_parsed.password is not None:
        return ("REDIRECT_REJECTED", "redirect target must not contain credentials")
    if urllib.parse.urlsplit(old_url).scheme == "https" and new_parsed.scheme != "https":
        return ("REDIRECT_DOWNGRADE", "refused HTTPS to HTTP redirect")
    return None


def is_same_origin(url_a: str, url_b: str) -> bool:
    a = urllib.parse.urlsplit(url_a)
    b = urllib.parse.urlsplit(url_b)
    return (
        a.scheme.lower() == b.scheme.lower()
        and (a.hostname or "").lower() == (b.hostname or "").lower()
        and a.port == b.port
    )


def strip_sensitive_headers(headers: Mapping[str, str]) -> dict[str, str]:
    return {k: v for k, v in headers.items() if k.lower() not in SENSITIVE_HEADERS}


class SafeRedirectHandler(urllib.request.HTTPRedirectHandler):
    """Block HTTPS->HTTP downgrades and credentialed targets; strip auth headers cross-origin.

    Subclasses may override reject() to raise their own error type.
    """

    def reject(self, code: str, message: str):
        raise urllib.error.URLError(message)

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        violation = redirect_violation(req.full_url, newurl)
        if violation is not None:
            self.reject(*violation)
        redirected = super().redirect_request(req, fp, code, msg, headers, newurl)
        if redirected is not None and not is_same_origin(req.full_url, newurl):
            redirected.headers = strip_sensitive_headers(redirected.headers)
            redirected.unredirected_hdrs = strip_sensitive_headers(redirected.unredirected_hdrs)
        return redirected


def _decompress_body(raw: bytes, content_encoding: str) -> bytes:
    enc = (content_encoding or "").strip().lower()
    if not raw or not enc or enc == "identity":
        return raw
    if "gzip" in enc:
        try:
            return gzip.decompress(raw)
        except (OSError, EOFError, zlib.error):
            return raw
    if "deflate" in enc:
        try:
            return zlib.decompress(raw)
        except zlib.error:
            try:
                return zlib.decompress(raw, -zlib.MAX_WBITS)
            except zlib.error:
                return raw
    return raw


MAX_REDIRECTS = 5


def _try_curl_cffi_request(
    method: str,
    url: str,
    *,
    headers: dict[str, str],
    body: bytes | None,
    deadline: SearchDeadline,
    max_bytes: int,
) -> HttpResponseData | None:
    """Optional TLS-impersonating transport when curl_cffi is installed; returns None if absent.

    Redirects are followed manually so every hop gets the same checks as the stdlib path
    (no HTTPS->HTTP downgrade, no credentialed targets, auth headers stripped cross-origin),
    and the body is streamed so max_bytes is enforced before buffering the whole response.
    """
    try:
        from curl_cffi import requests as cffi_requests  # type: ignore
    except ImportError:
        return None

    # libcurl negotiates and decodes Content-Encoding itself; a caller-supplied header would
    # make it hand back still-compressed bytes.
    current_headers = {k: v for k, v in headers.items() if k.lower() != "accept-encoding"}
    current_url, current_method, current_body = url, method, body
    try:
        with cffi_requests.Session(impersonate="chrome") as session:
            for _ in range(MAX_REDIRECTS + 1):
                resp = session.request(
                    current_method,
                    current_url,
                    headers=current_headers,
                    data=current_body,
                    timeout=deadline.remaining(),
                    allow_redirects=False,
                    stream=True,
                )
                try:
                    status = int(resp.status_code)
                    resp_headers = {str(k): str(v) for k, v in resp.headers.items()}
                    location = _header_get(resp_headers, "location")
                    if status in (301, 302, 303, 307, 308) and location:
                        next_url = urllib.parse.urljoin(current_url, location)
                        violation = redirect_violation(current_url, next_url)
                        if violation is not None:
                            raise urllib.error.URLError(violation[1])
                        if not is_same_origin(current_url, next_url):
                            current_headers = strip_sensitive_headers(current_headers)
                        if status == 303 or (status in (301, 302) and current_method.upper() == "POST"):
                            current_method, current_body = "GET", None
                        current_url = next_url
                        continue
                    chunks: list[bytes] = []
                    total = 0
                    for chunk in resp.iter_content():
                        total += len(chunk)
                        if total > max_bytes:
                            raise ValueError(f"response exceeds {max_bytes} byte limit")
                        chunks.append(bytes(chunk))
                        deadline.remaining()
                    return HttpResponseData(
                        url=validate_http_url(current_url),
                        status=status,
                        headers=resp_headers,
                        body=b"".join(chunks),
                        encoding=str(getattr(resp, "encoding", "") or "utf-8"),
                        transport="curl_cffi",
                    )
                finally:
                    resp.close()
            raise urllib.error.URLError(f"more than {MAX_REDIRECTS} redirects")
    except (ValueError, TimeoutError, urllib.error.URLError):
        raise
    except Exception as exc:
        # Map curl_cffi's own exception hierarchy onto the stdlib errors callers already handle.
        if type(exc).__module__.startswith("curl_cffi"):
            raise urllib.error.URLError(f"curl_cffi transport error: {exc}") from exc
        raise


def guarded_http_request(
    method: str,
    url: str,
    *,
    headers: Mapping[str, str] | None = None,
    body: bytes | None = None,
    timeout_s: float = 20.0,
    deadline: SearchDeadline | None = None,
    limiter: HostRateLimiter | None = None,
    min_interval: float | None = None,
    check_captcha: bool = True,
    prefer_impersonate: bool = False,
    max_bytes: int = MAX_RESPONSE_BYTES,
) -> HttpResponseData:
    """Execute a rate-limited, anti-bot-aware, redirect-hardened HTTP request."""
    validated_url = validate_http_url(url)
    origin_host = normalize_host(validated_url)
    active_deadline = deadline if deadline is not None else SearchDeadline(timeout_s)
    active_limiter = limiter if limiter is not None else HostRateLimiter()

    active_limiter.reserve(origin_host, active_deadline, min_interval=min_interval)

    req_headers = dict(headers or {})
    resp_data: HttpResponseData | None = None

    if prefer_impersonate:
        resp_data = _try_curl_cffi_request(
            method,
            validated_url,
            headers=req_headers,
            body=body,
            deadline=active_deadline,
            max_bytes=max_bytes,
        )

    if resp_data is None:
        req = urllib.request.Request(validated_url, data=body, headers=req_headers, method=method)
        opener = urllib.request.build_opener(SafeRedirectHandler())
        try:
            with opener.open(req, timeout=active_deadline.remaining()) as resp:
                final_url = validate_http_url(resp.geturl())
                raw = resp.read(max_bytes + 1)
                if len(raw) > max_bytes:
                    raise ValueError(f"response exceeds {max_bytes} byte limit")
                resp_headers = {k: v for k, v in resp.headers.items()}
                content_enc = _header_get(resp_headers, "content-encoding")
                decoded_bytes = _decompress_body(raw, content_enc)
                charset = resp.headers.get_content_charset() or "utf-8"
                resp_data = HttpResponseData(
                    url=final_url,
                    status=int(getattr(resp, "status", 200) or 200),
                    headers=resp_headers,
                    body=decoded_bytes,
                    encoding=charset,
                    transport="stdlib",
                )
        except urllib.error.HTTPError as exc:
            err_headers = {k: v for k, v in exc.headers.items()} if exc.headers else {}
            final_url = getattr(exc, "url", validated_url) or validated_url
            if exc.code == 429:
                cd = retry_after_seconds(_header_get(err_headers, "retry-after"))
                active_limiter.record_cooldown(origin_host, cd, "HTTP 429")
                final_host = normalize_host(final_url) if "://" in str(final_url) else origin_host
                if final_host != origin_host:
                    active_limiter.record_cooldown(final_host, cd, "HTTP 429")
                raise HostBlockedError(
                    "RATE_LIMITED",
                    origin_host,
                    f"{origin_host} returned HTTP 429; cooled down for {cd:.0f}s",
                    remaining_s=cd,
                    reason="HTTP 429",
                    retry_after_s=cd,
                ) from exc
            raise
        except http.client.HTTPException:
            raise

    final_host = normalize_host(resp_data.url)
    if resp_data.status == 429:
        cd = retry_after_seconds(_header_get(resp_data.headers, "retry-after"))
        active_limiter.record_cooldown(origin_host, cd, "HTTP 429")
        if final_host != origin_host:
            active_limiter.record_cooldown(final_host, cd, "HTTP 429")
        raise HostBlockedError(
            "RATE_LIMITED",
            origin_host,
            f"{origin_host} returned HTTP 429; cooled down for {cd:.0f}s",
            remaining_s=cd,
            reason="HTTP 429",
            retry_after_s=cd,
        )

    if check_captcha:
        ctype = _header_get(resp_data.headers, "content-type").lower()
        body_text = resp_data.text() if ("html" in ctype or not ctype) else ""
        blocked = detect_block(resp_data.url, resp_data.status, resp_data.headers, body_text)
        if blocked is not None:
            code, reason = blocked
            cd = CAPTCHA_COOLDOWN_SECS if code == "CAPTCHA_BLOCKED" else RATE_LIMIT_COOLDOWN_SECS
            active_limiter.record_cooldown(origin_host, cd, reason)
            if final_host != origin_host:
                active_limiter.record_cooldown(final_host, cd, reason)
            raise HostBlockedError(
                code,
                final_host,
                f"{final_host} triggered anti-bot challenge ({reason}); cooled down for {cd:.0f}s",
                remaining_s=cd,
                reason=reason,
                retry_after_s=cd,
            )

    if resp_data.status >= 400:
        raise urllib.error.HTTPError(
            resp_data.url,
            resp_data.status,
            f"HTTP {resp_data.status}",
            resp_data.headers,
            None,
        )

    active_deadline.remaining()
    return resp_data
