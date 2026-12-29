"""Passive OpenCLI status. Never use daemon lifecycle, commands or redirects."""
import http.client
import json
import os
from pathlib import Path
from urllib.parse import urlencode

import upstream


def fetch_status(profile):
    # Fixed loopback protocol from OpenCLI constants.js / daemon-transport.js.
    connection = http.client.HTTPConnection("127.0.0.1", 19825, timeout=3)
    try:
        connection.request("GET", "/status?" + urlencode({"contextId": profile}),
                           headers={"X-OpenCLI": "1"})
        response = connection.getresponse()
        if response.status == 200:
            body = response.read(1024 * 1024 + 1)
            if len(body) <= 1024 * 1024:
                return json.loads(body)
    finally:
        connection.close()


def classify(report, profile, version):
    unknown = ("diagnostic_inconclusive", "unknown")
    if (not isinstance(report, dict) or report.get("ok") is not True
            or report.get("daemonVersion") != version or report.get("contextId") != profile
            or report.get("profileRequired") is not False):
        return unknown
    profiles = report.get("profiles")
    if not isinstance(profiles, list) or any(
            not isinstance(p, dict) or not isinstance(p.get("contextId"), str)
            or not p["contextId"] or p.get("extensionConnected") is not True for p in profiles):
        return unknown
    ids = [p["contextId"] for p in profiles]
    if len(set(ids)) != len(ids):
        return unknown
    if (report.get("extensionConnected") is True and report.get("profileDisconnected") is False
            and profile in ids):
        return "ready", "unchecked"
    if (report.get("extensionConnected") is not False or report.get("profileDisconnected") is not True
            or profile in ids):
        return unknown
    pending, leases, slots = (report.get(k) for k in ("pending", "sessionLeases", "siteSlots"))
    if (type(pending) is not int or pending < 0 or not isinstance(leases, list)
            or not isinstance(slots, list) or any(not isinstance(s, dict) or "runId" not in s
            or type(s.get("waiting")) is not int or s["waiting"] < 0 for s in slots)):
        return unknown
    # A second connected context cannot prove the original app is unused.
    busy = profiles or pending or leases or any(s["runId"] is not None or s["waiting"] for s in slots)
    return "profile_disconnected", "busy" if busy else "idle"


def inspect_bridge(context):
    if context.get("effective_home") or os.environ.get("OPENCLI_DAEMON_PORT"):
        return "unsupported_context", "unknown"
    try:
        binary = upstream.resolve_opencli(upstream.Store(readonly=True))
        if not binary:
            return "opencli_missing", "unknown"
        package = json.loads((Path(binary).resolve().parents[2] / "package.json").read_text())
        if package["name"] != upstream.PACKAGE:
            return "unsupported_package", "unknown"
        profile = context["profile"]
        return classify(fetch_status(profile), profile, package["version"])
    except PermissionError:
        return "access_denied", "unknown"
    except ConnectionRefusedError:
        # Nothing listens on the port. Timeouts, resets and malformed answers
        # mean some process may own it, so they stay status_unavailable.
        return "daemon_refused", "unknown"
    except (OSError, http.client.HTTPException, ValueError, KeyError, IndexError,
            TypeError, AttributeError, RecursionError, upstream.MaintenanceError):
        return "status_unavailable", "unknown"
