#!/usr/bin/env python3
"""URL canonicalization, cross-channel deduplication, compact view projection, and local archive readback.

100% pure Python stdlib (no lxml dependency).
Archives live under resolve_state_root() / "search-archives" with 0700/0600 permissions,
atomic replacement, and bounded retention pruning.
"""

from __future__ import annotations

import base64
from copy import deepcopy
from datetime import datetime, timezone
from html import unescape
from html.parser import HTMLParser
import json
import os
from pathlib import Path
import re
import secrets
import tempfile
from typing import Any
from urllib.parse import unquote, urlsplit, urlunsplit

from quota_guard import resolve_state_root


MAX_ARCHIVE_BYTES = 10_000_000
DEFAULT_ARCHIVE_RETENTION = 100
DEFAULT_PREVIEW_CHARS = 240

_TRACKING_PARAMS = frozenset({
    "gclid",
    "fbclid",
    "msclkid",
    "spm",
    "spm_id_from",
    "ref_src",
    "igshid",
    "yclid",
    "mc_cid",
    "mc_eid",
})


class ArchiveError(ValueError):
    """Structured error raised during archive readback or validation."""

    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code


class _TagStripper(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self._chunks: list[str] = []
        self._skip_depth = 0

    def handle_starttag(self, tag: str, attrs) -> None:
        t = tag.lower()
        if t in ("script", "style"):
            self._skip_depth += 1
        elif t in ("br", "p", "div", "li", "tr") and not self._skip_depth:
            self._chunks.append(" ")

    def handle_endtag(self, tag: str) -> None:
        if tag.lower() in ("script", "style") and self._skip_depth > 0:
            self._skip_depth -= 1

    def handle_data(self, data: str) -> None:
        if not self._skip_depth:
            self._chunks.append(data)

    def text(self) -> str:
        return "".join(self._chunks)


def clean_text(value: Any) -> str:
    """Strip HTML tags/scripts, unescape entities, and collapse whitespace."""
    if value is None:
        return ""
    if not isinstance(value, str):
        raise TypeError("search text field must be a string")
    text = value
    if "<" in text and ">" in text:
        stripper = _TagStripper()
        stripper.feed(text)
        stripper.close()
        text = stripper.text()
    return " ".join(unescape(text).split())


def _query_value(query: str, key: str) -> str:
    target = key.lower()
    for part in query.split("&"):
        name, sep, val = part.partition("=")
        if sep and name.lstrip("!").lower() == target:
            return unquote(val)
    return ""


def _unwrap_once(url: str) -> str:
    raw = (url or "").strip()
    if raw.startswith("//"):
        raw = "https:" + raw
    parsed = urlsplit(raw)
    host = (parsed.hostname or "").lower()

    # DuckDuckGo redirect: //duckduckgo.com/l/?uddg=<encoded_url>
    if (host == "duckduckgo.com" or host.endswith(".duckduckgo.com")) and parsed.path.rstrip("/") == "/l":
        target = _query_value(parsed.query, "uddg")
        if target:
            return target

    # Yahoo search redirect: r.search.yahoo.com/.../RU=<encoded>/RK=... or ?ru=
    if host.endswith("search.yahoo.com"):
        target = _query_value(parsed.query, "ru")
        if not target:
            match = re.search(r"/RU=([^/]+)/RK=", parsed.path)
            if match:
                target = unquote(match.group(1))
        if target:
            return target

    # Bing click redirect: bing.com/ck/a?...&u=a1<urlsafe_base64>
    if host == "bing.com" or host.endswith(".bing.com"):
        token = _query_value(parsed.query, "u")
        if token:
            payload = token[2:] if token.startswith("a1") else token
            cleaned = re.sub(r"[^A-Za-z0-9+/=_-]", "", payload)
            if cleaned:
                padded = cleaned + "=" * ((4 - len(cleaned) % 4) % 4)
                for decoder in (base64.urlsafe_b64decode, base64.b64decode):
                    try:
                        decoded = decoder(padded.encode("ascii")).decode("utf-8")
                        if decoded.startswith(("http://", "https://")):
                            return decoded
                    except (ValueError, UnicodeDecodeError):
                        continue
    return raw


def canonical_url(url: str) -> str:
    """Unwrap search redirects, validate HTTP(S) without credentials, and strip tracking params."""
    current = (url or "").strip()
    if not current or any(ord(c) < 32 or ord(c) == 127 for c in current):
        raise ValueError("URL must be a non-empty string without control characters")

    for _ in range(2):
        unwrapped = _unwrap_once(current)
        if unwrapped == current:
            break
        current = unwrapped

    parsed = urlsplit(current)
    if parsed.scheme.lower() not in ("http", "https") or not parsed.hostname:
        raise ValueError("search result URL must be an absolute HTTP(S) URL")
    if parsed.username is not None or parsed.password is not None:
        raise ValueError("search result URL must not contain embedded credentials")

    kept_parts: list[str] = []
    for part in parsed.query.split("&"):
        if not part:
            continue
        key = part.split("=", 1)[0].lstrip("!").lower()
        if not key.startswith("utm_") and key not in _TRACKING_PARAMS:
            kept_parts.append(part)

    scheme = parsed.scheme.lower()
    host = parsed.hostname.lower().rstrip(".")
    if host.startswith("www."):
        host = host[4:]

    port_suffix = ""
    if parsed.port is not None:
        if not ((scheme == "http" and parsed.port == 80) or (scheme == "https" and parsed.port == 443)):
            port_suffix = f":{parsed.port}"

    path = parsed.path.rstrip("/") or "/"
    return urlunsplit((scheme, host + port_suffix, path, "&".join(kept_parts), ""))


def _first_str(item: dict[str, Any], keys: tuple[str, ...]) -> str:
    for key in keys:
        val = item.get(key)
        if isinstance(val, str) and val.strip():
            return val
    return ""


def normalize_item(item: dict[str, Any], provider: str, rank: int) -> dict[str, Any]:
    """Normalize one raw provider result into lookup's canonical search result shape."""
    raw_url = _first_str(item, ("html_url", "url", "href", "link", "permalink", "source_url"))
    title = clean_text(_first_str(item, ("title", "name", "full_name")))
    if not title:
        raise ValueError(f"{provider} item missing title")
    norm_url = canonical_url(raw_url)
    snippet = clean_text(_first_str(item, ("snippet", "content", "body", "description", "summary")))

    published_at = None
    for key in ("published_at", "published", "publishedDate", "publish_date", "date"):
        val = item.get(key)
        if val:
            published_at = str(val).strip()
            break

    author = None
    for key in ("author", "site", "source_name"):
        val = item.get(key)
        if isinstance(val, str) and val.strip():
            author = clean_text(val)
            break

    raw_sources = item.get("sources")
    if isinstance(raw_sources, list) and raw_sources:
        sources = list(raw_sources)
    else:
        sources = [{"provider": provider, "rank": int(rank)}]

    return {
        "title": title,
        "url": norm_url,
        "published_at": published_at,
        "author": author,
        "snippet": snippet,
        "sources": sources,
    }


def merge_items(items: list[dict[str, Any]], *, deduplicate: bool = True) -> tuple[list[dict[str, Any]], int]:
    """Merge normalized items by canonical URL without fuzzy title collapsing."""
    merged: list[dict[str, Any]] = []
    by_url: dict[str, dict[str, Any]] = {}
    removed = 0

    for item in items:
        key = item["url"]
        if deduplicate and key in by_url:
            existing = by_url[key]
            for src in item.get("sources") or []:
                if src not in existing["sources"]:
                    existing["sources"].append(src)
            if len(item.get("snippet") or "") > len(existing.get("snippet") or ""):
                existing["snippet"] = item["snippet"]
            if not existing.get("published_at") and item.get("published_at"):
                existing["published_at"] = item["published_at"]
            if not existing.get("author") and item.get("author"):
                existing["author"] = item["author"]
            removed += 1
        else:
            row = dict(item)
            row["sources"] = list(item.get("sources") or [])
            merged.append(row)
            by_url[key] = row

    for idx, row in enumerate(merged, 1):
        row["id"] = idx
    return merged, removed


def default_archive_dir() -> Path:
    return resolve_state_root() / "search-archives"


def _prune_old_archives(directory: Path, max_keep: int) -> None:
    if max_keep <= 0:
        return
    try:
        files = sorted(
            (p for p in directory.glob("*.json") if p.is_file() and not p.is_symlink()),
            key=lambda p: p.stat().st_mtime,
            reverse=True,
        )
        for old in files[max_keep:]:
            try:
                old.unlink()
            except OSError:
                pass
    except OSError:
        pass


def archive_search_result(
    envelope: dict[str, Any],
    *,
    archive_dir: Path | None = None,
    archive_path: Path | None = None,
    max_keep: int = DEFAULT_ARCHIVE_RETENTION,
) -> Path:
    """Atomically write full search results to a private local archive JSON file."""
    if archive_path is not None:
        target = Path(archive_path).expanduser().resolve()
        if target.exists():
            raise FileExistsError(f"archive file already exists, refusing to overwrite: {target}")
        target.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        should_prune = False
    else:
        directory = Path(archive_dir).expanduser() if archive_dir is not None else default_archive_dir()
        directory.mkdir(parents=True, exist_ok=True, mode=0o700)
        stamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
        target = (directory / f"{stamp}-{secrets.token_hex(4)}.json").resolve()
        should_prune = True

    stored = deepcopy(envelope)
    stored["archive_file"] = str(target)
    payload = json.dumps(stored, ensure_ascii=False, indent=2) + "\n"

    fd, tmp_name = tempfile.mkstemp(prefix=".archive-", suffix=".tmp", dir=str(target.parent))
    try:
        os.chmod(tmp_name, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(payload)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp_name, target)
    except Exception:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise

    if should_prune:
        _prune_old_archives(target.parent, max_keep)
    return target


def project_search_view(
    envelope: dict[str, Any],
    *,
    view: str = "compact",
    content_mode: str = "preview",
    preview_chars: int = DEFAULT_PREVIEW_CHARS,
) -> dict[str, Any]:
    """Project a full search envelope into compact/full view and full/preview/none content mode."""
    if view not in ("compact", "full"):
        raise ValueError(f"unsupported view: {view!r}")
    if content_mode not in ("full", "preview", "none"):
        raise ValueError(f"unsupported content_mode: {content_mode!r}")

    projected = deepcopy(envelope)
    if view == "compact":
        projected.pop("channel_results", None)

    results = projected.get("results") or []
    for idx, row in enumerate(results, 1):
        row.setdefault("id", idx)
        if content_mode == "none":
            row.pop("snippet", None)
        elif content_mode == "preview":
            snippet = row.get("snippet") or ""
            if len(snippet) > preview_chars:
                row["snippet"] = snippet[:preview_chars].rstrip() + "..."
                row["snippet_truncated"] = True

    projected["view"] = view
    projected["content_mode"] = content_mode
    return projected


def read_archived_items(
    source_path: str | Path,
    ids: list[int],
    *,
    max_bytes: int = MAX_ARCHIVE_BYTES,
) -> dict[str, Any]:
    """Read full unclipped items by 1-based ID from a local search archive (0 network/API cost)."""
    if not ids:
        raise ArchiveError("INVALID_ARGUMENTS", "at least one --ids value is required")
    if any(not isinstance(i, int) or isinstance(i, bool) or i < 1 for i in ids):
        raise ArchiveError("INVALID_ARGUMENTS", "result IDs must be positive integers")

    path = Path(source_path).expanduser().resolve()
    if not path.exists() or not path.is_file():
        raise ArchiveError("ARCHIVE_NOT_FOUND", f"archive file not found: {path}")
    size = path.stat().st_size
    if size > max_bytes:
        raise ArchiveError("ARCHIVE_TOO_LARGE", f"archive file exceeds {max_bytes} bytes limit")

    try:
        envelope = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise ArchiveError("ARCHIVE_INVALID", f"failed to parse archive JSON: {exc}") from exc

    if not isinstance(envelope, dict):
        raise ArchiveError("ARCHIVE_INVALID", "archive root must be a JSON object")

    # Follow archive_file pointer if user passed a compact projection file saved elsewhere.
    # Only follow it to a genuine lookup archive: archive_search_result() stamps each archive with
    # its own path, so a file whose archive_file names itself proves it is one; anything else
    # (an arbitrary JSON file elsewhere on disk) is ignored.
    pointed = envelope.get("archive_file")
    if isinstance(pointed, str) and pointed.strip():
        pointed_path = Path(pointed).expanduser().resolve()
        if pointed_path != path and pointed_path.is_file() and pointed_path.stat().st_size <= max_bytes:
            try:
                full_env = json.loads(pointed_path.read_text(encoding="utf-8"))
                self_ref = full_env.get("archive_file") if isinstance(full_env, dict) else None
                if (
                    isinstance(self_ref, str)
                    and Path(self_ref).expanduser().resolve() == pointed_path
                    and isinstance(full_env.get("results"), list)
                ):
                    envelope = full_env
                    path = pointed_path
            except (OSError, ValueError):
                pass

    rows = envelope.get("results")
    if not isinstance(rows, list):
        raise ArchiveError("ARCHIVE_INVALID", "archive JSON is missing 'results' list")

    indexed: dict[int, dict[str, Any]] = {}
    for idx, row in enumerate(rows, 1):
        if isinstance(row, dict):
            rid = row.get("id", idx)
            if isinstance(rid, int) and not isinstance(rid, bool):
                indexed[rid] = row

    missing = [i for i in ids if i not in indexed]
    if missing:
        raise ArchiveError("UNKNOWN_RESULT_IDS", f"unknown result IDs: {missing}")

    selected = []
    seen: set[int] = set()
    for i in ids:
        if i in seen:
            continue
        seen.add(i)
        selected.append({**indexed[i], "id": i})

    return {
        "service": envelope.get("service") or "archive",
        "query": envelope.get("query") or "",
        "archive_file": str(path),
        "total_archived": len(rows),
        "results": selected,
    }
