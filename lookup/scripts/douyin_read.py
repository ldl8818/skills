#!/usr/bin/env python3
"""Read Douyin shares from stdin. Cloud read_url never contacts a paid resolver."""
from __future__ import annotations

import argparse
from dataclasses import replace
import http.client
import json
import os
import secrets
import subprocess
import sys
from urllib.parse import urlencode

import douyin_share as dy
import lookup_mcp as lookup


def resolve_tikhub(share_text: str, token: str) -> str:
    """One explicitly approved local lookup. No redirects, retries, or raw replies."""
    if not token or not token.isascii() or not token.isprintable() or " " in token:
        raise ValueError("SHARE_PROVIDER_KEY_REQUIRED")
    host = "api.tikhub.io"
    conn = lookup.PinnedHTTPS(host, lookup.public_addresses(host)[0], 12)
    try:
        target = "/api/v1/douyin/app/v3/fetch_share_info_by_share_code?"
        conn.request("GET", target + urlencode({"share_code": share_text}),
                     headers={"Authorization": "Bearer " + token, "Accept": "application/json"})
        res = conn.getresponse()
        if res.status != 200:
            raise ValueError("SHARE_PROVIDER_DENIED" if res.status in (401, 402, 403) else "SHARE_PROVIDER_ERROR")
        raw = res.read(262145)
        if len(raw) > 262144:
            raise ValueError("OUTPUT_TOO_LARGE")
        return dy.provider_item(json.loads(raw))
    finally:
        conn.close()


def login() -> dict:
    """Open a new isolated tab in the confirmed profile, leaving control to the user."""
    session = "lookup-douyin-" + secrets.token_hex(6)
    args = ["node", str(lookup.ROOT / "opencli-run.mjs"), "browser", "tab", "new",
            "https://www.douyin.com/", "--session", session, "--window", "foreground"]
    rc, raw, err = lookup.execute(args)
    try:
        payload = json.loads(raw or b"{}")
    except (ValueError, RecursionError):
        payload = {}
    if rc or not isinstance(payload, dict) or not payload.get("ok"):
        return lookup.fail("lookup/douyin", lookup._x.error_code(payload, err, "LOGIN_HANDOFF_FAILED"))
    return {"success": True, "status": "login_pending", "session": session,
            "next": "请在绑定的 Ego Lite 上完成登录，随后用原始作品或标题复核。不要发送验证码。"}


def run(args, value: str, key: str = "") -> dict:
    share = dy.parse(value)
    if not share:
        raise ValueError("INVALID_DOUYIN_SHARE")
    if args.tikhub:
        if share.kind != "code":
            raise ValueError("SHARE_CODE_REQUIRED")
        item = resolve_tikhub(value.strip(), key)
        share = replace(share, kind="provider", target=item, code="")
    return lookup._douyin_read(share, discover=args.discover)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--login", action="store_true", help="Open the bound main-site login page for manual sign-in")
    mode.add_argument("--discover", action="store_true", help="Search for title candidates without claiming identity")
    mode.add_argument("--tikhub", action="store_true", help="Send this share to TikHub once (paid, TIKHUB_API_KEY required)")
    args = parser.parse_args()
    # Never pass a provider key to the browser subprocess.
    key = os.environ.pop("TIKHUB_API_KEY", "")
    try:
        out = login() if args.login else run(args, sys.stdin.read(4097), key)
    except ValueError as exc:
        code = str(exc)
        out = lookup.fail("lookup/douyin", code if lookup.ERROR_CODE.fullmatch(code) else "INVALID_RESPONSE")
    except (OSError, http.client.HTTPException, subprocess.TimeoutExpired, RecursionError):
        out = lookup.fail("lookup/douyin", "OUTCOME_UNKNOWN")
    print(json.dumps(out, ensure_ascii=False))
    return 0 if out.get("status") == "ok" else 3 if out.get("success") else 1


if __name__ == "__main__":
    sys.exit(main())
