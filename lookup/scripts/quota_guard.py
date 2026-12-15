#!/usr/bin/env python3
"""Unified stdlib-only anti-overage quota guard for lookup search providers.

Provides a single declarative policy + reserve/request/settle lifecycle:
  1. Short-locked pre-check (switches, breaker, period reset, inflight TTL, probe lease)
  2. Lock-free remote probe (single-flight) when needed
  3. Short-locked re-check & inflight reservation (no network I/O under flock)
  4. Lock-free provider request execution
  5. Short-locked settlement (ok / no_charge / exhausted / ambiguous / paid_detected)

Design invariants:
  - Fail-closed on corrupt ledger, lock timeout, invalid switches, invalid numeric config,
    or failed required live probes on postpaid providers.
  - Config can only tighten protection (reserve >= min_reserve, limit <= official_allowance).
  - Separate per-provider per-account ledger files (key fingerprint only, never plaintext keys).
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
import fcntl
import hashlib
import json
import os
from pathlib import Path
import secrets
import tempfile
import time
from typing import Any, Callable

SHANGHAI_TZ = timezone(timedelta(hours=8))
INFLIGHT_TTL_SECS = 600.0
LOCK_TIMEOUT_SECS = 5.0
REMOTE_CACHE_HARD_TTL_SECS = 1800.0
YUANBAO_COOLDOWN_SECS = 300.0
RECENT_EVENT_RETENTION_SECS = 600.0

TRUE_VALUES = frozenset({"1", "true", "yes", "on"})
FALSE_VALUES = frozenset({"0", "false", "no", "off"})

GUARD_REASONS = (
    "disabled",
    "invalid_switch",
    "floor",
    "breaker",
    "ledger_error",
    "probe_failed",
    "paygo_detected",
)

REASON_TO_ERROR_CODE: dict[str, str] = {
    "disabled": "SERVICE_DISABLED",
    "invalid_switch": "SERVICE_DISABLED",
    "floor": "QUOTA_EXCEEDED",
    "breaker": "QUOTA_EXCEEDED",
    "paygo_detected": "QUOTA_EXCEEDED",
    "ledger_error": "QUOTA_CHECK_FAILED",
    "probe_failed": "QUOTA_CHECK_FAILED",
}

RETRIABLE_REASONS = frozenset({"ledger_error"})


class GuardError(Exception):
    """Structured error raised when the quota guard blocks or trips a breaker."""

    def __init__(
        self,
        reason: str,
        message: str,
        *,
        guard_blocked: bool = True,
        breaker_tripped: bool = False,
        extra: dict[str, Any] | None = None,
    ):
        if reason not in REASON_TO_ERROR_CODE:
            raise ValueError(f"unknown guard reason: {reason!r}")
        super().__init__(message)
        self.reason = reason
        self.code = REASON_TO_ERROR_CODE[reason]
        self.guard_blocked = guard_blocked
        self.breaker_tripped = breaker_tripped
        self.retriable = reason in RETRIABLE_REASONS
        self.extra = dict(extra or {})

    def to_error_dict(self) -> dict[str, Any]:
        return {
            "code": self.code,
            "message": str(self),
            "guard_blocked": self.guard_blocked,
            "breaker_tripped": self.breaker_tripped,
            "guard_reason": self.reason,
            "retriable": self.retriable,
        }


@dataclass(frozen=True)
class ProviderPolicy:
    name: str
    unit: str  # "call" | "credit" | "usd_micro"
    period: str  # "utc_hour" | "utc_day" | "utc_month" | "cst_month" | "remote"
    official_allowance: int
    default_reserve: int
    min_reserve: int
    overage: str  # "postpaid_charge" | "hard_stop" | "prepaid_then_stop"
    truth: str  # "remote_live" | "remote_cached" | "local_ledger"
    probe_min_interval_s: int = 0
    probe_near_floor_interval_s: int = 0
    near_floor_margin: int = 0
    hysteresis_window_s: int = 120
    disable_env_vars: tuple[str, ...] = ()
    limit_env_vars: tuple[str, ...] = ()
    reserve_env_vars: tuple[str, ...] = ()
    paid_fallback_verifiable: bool = False
    verified_at: str = "2026-12-07"


@dataclass
class ProbeResult:
    total: int
    used: int
    remaining: int
    started_at: float
    paygo_detected: bool = False
    paid_fallback_detected: bool = False
    plan: str | None = None
    rate_limited: bool = False


def account_fingerprint(key_material: str | None, *, anonymous_label: str = "anonymous") -> str:
    if not key_material or not key_material.strip():
        return anonymous_label
    return hashlib.sha256(key_material.strip().encode("utf-8")).hexdigest()[:12]


def resolve_state_root() -> Path:
    """Resolve lookup state root consistently across normal and profile-isolated clients."""
    explicit = os.environ.get("LOOKUP_STATE_DIR", "").strip()
    if explicit:
        return Path(explicit).expanduser()
    xdg_state = os.environ.get("XDG_STATE_HOME", "").strip()
    real_home = os.environ.get("AGY_REAL_HOME", "").strip()
    current_home = os.environ.get("HOME", "").strip()
    if real_home and Path(real_home).is_absolute():
        real_resolved = Path(real_home).resolve()
        # If running under an isolated HOME (different from AGY_REAL_HOME) and XDG_STATE_HOME
        # is either unset or inside the isolated HOME, route state to real_home to prevent split ledgers.
        cur_resolved = Path(current_home).resolve() if current_home else Path.home().resolve()
        if real_resolved != cur_resolved:
            if not xdg_state:
                return real_resolved / ".local" / "state" / "lookup"
            try:
                if Path(xdg_state).expanduser().resolve().is_relative_to(cur_resolved):
                    return real_resolved / ".local" / "state" / "lookup"
            except OSError:
                pass
    base = Path(xdg_state).expanduser() if xdg_state else (Path.home() / ".local" / "state")
    return base / "lookup"


def period_key_and_reset(period: str, now: datetime | None = None) -> tuple[str, str | None]:
    """Return (period_key, next_reset_iso_shanghai)."""
    dt_utc = (now or datetime.now(timezone.utc)).astimezone(timezone.utc)
    if period == "utc_hour":
        key = dt_utc.strftime("%Y-%m-%dT%H")
        nxt_utc = datetime(dt_utc.year, dt_utc.month, dt_utc.day, dt_utc.hour, tzinfo=timezone.utc) + timedelta(hours=1)
        return key, nxt_utc.astimezone(SHANGHAI_TZ).isoformat()
    if period == "utc_day":
        key = dt_utc.strftime("%Y-%m-%d")
        nxt_utc = datetime(dt_utc.year, dt_utc.month, dt_utc.day, tzinfo=timezone.utc) + timedelta(days=1)
        return key, nxt_utc.astimezone(SHANGHAI_TZ).isoformat()
    if period == "utc_month":
        key = dt_utc.strftime("%Y-%m")
        y, m = (dt_utc.year + 1, 1) if dt_utc.month == 12 else (dt_utc.year, dt_utc.month + 1)
        nxt_utc = datetime(y, m, 1, tzinfo=timezone.utc)
        return key, nxt_utc.astimezone(SHANGHAI_TZ).isoformat()
    if period == "cst_month":
        dt_cst = dt_utc.astimezone(SHANGHAI_TZ)
        key = dt_cst.strftime("%Y-%m")
        y, m = (dt_cst.year + 1, 1) if dt_cst.month == 12 else (dt_cst.year, dt_cst.month + 1)
        nxt_cst = datetime(y, m, 1, tzinfo=SHANGHAI_TZ)
        return key, nxt_cst.isoformat()
    if period == "remote":
        return "remote", None
    raise ValueError(f"unsupported period: {period!r}")


def _acquire_lock(lock_path: Path, timeout_s: float = LOCK_TIMEOUT_SECS) -> int:
    try:
        lock_path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        fd = os.open(str(lock_path), os.O_CREAT | os.O_RDWR, 0o600)
    except OSError as exc:
        raise GuardError("ledger_error", f"Cannot open quota lock file: {exc}") from exc
    deadline = time.monotonic() + timeout_s
    while True:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            return fd
        except BlockingIOError:
            if time.monotonic() >= deadline:
                os.close(fd)
                raise GuardError("ledger_error", f"Timed out waiting for quota lock ({lock_path.name})")
            time.sleep(0.02)
        except OSError as exc:
            os.close(fd)
            raise GuardError("ledger_error", f"Quota lock failed: {exc}") from exc


def _release_lock(fd: int) -> None:
    try:
        fcntl.flock(fd, fcntl.LOCK_UN)
    finally:
        os.close(fd)


def _atomic_write_json(path: Path, data: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    fd, tmp_name = tempfile.mkstemp(prefix=f".{path.name}.", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(data, handle, ensure_ascii=False, indent=2)
            handle.write("\n")
            handle.flush()
            os.fsync(handle.fileno())
        os.chmod(tmp_name, 0o600)
        os.replace(tmp_name, path)
    finally:
        if os.path.exists(tmp_name):
            os.unlink(tmp_name)


def _read_json_strict(path: Path, default_factory: Callable[[], dict[str, Any]]) -> dict[str, Any]:
    if not path.exists():
        return default_factory()
    try:
        loaded = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(loaded, dict):
            raise ValueError("root JSON must be an object")
        return loaded
    except (OSError, ValueError) as exc:
        raise GuardError("ledger_error", f"Quota state file is unreadable or corrupt ({path.name})") from exc


def _parse_bool_switch(raw: str | None, var_name: str) -> bool:
    if raw is None or not raw.strip():
        return False
    norm = raw.strip().lower()
    if norm in TRUE_VALUES:
        return True
    if norm in FALSE_VALUES:
        return False
    raise GuardError(
        "invalid_switch",
        f"Invalid boolean value for {var_name!r}; failing closed (disabled) for safety",
    )


def _parse_int_setting(raw: str | None, var_name: str, *, allow_zero: bool) -> int | None:
    if raw is None or not raw.strip():
        return None
    try:
        val = int(raw.strip())
    except ValueError as exc:
        raise GuardError(
            "invalid_switch",
            f"Invalid integer value for {var_name!r}; failing closed (disabled) for safety",
        ) from exc
    if val < (0 if allow_zero else 1):
        raise GuardError(
            "invalid_switch",
            f"Out-of-range value for {var_name!r}; failing closed (disabled) for safety",
        )
    return val


class QuotaTicket:
    """Represents a single reserved inflight quota slot."""

    def __init__(
        self,
        guard: "QuotaGuard",
        policy: ProviderPolicy,
        fp: str,
        ticket_id: str,
        est_units: int,
        snapshot_meta: dict[str, Any],
    ):
        self._guard = guard
        self._policy = policy
        self._fp = fp
        self.ticket_id = ticket_id
        self.est_units = est_units
        self.snapshot_meta = snapshot_meta
        self._settled = False

    def settle(
        self,
        outcome: str,
        *,
        actual_units: int | None = None,
        breaker_reason: str | None = None,
    ) -> dict[str, Any]:
        if self._settled:
            return self.snapshot_meta
        self._settled = True
        return self._guard._settle_ticket(
            self._policy,
            self._fp,
            self.ticket_id,
            self.est_units,
            outcome,
            actual_units=actual_units,
            breaker_reason=breaker_reason,
        )


class QuotaGuard:
    """Unified multi-provider anti-overage quota manager."""

    def __init__(
        self,
        policies: dict[str, ProviderPolicy],
        secret_resolver: Callable[[str], tuple[str | None, str]],
        *,
        state_root: Path | None = None,
        clock: Callable[[], float] = time.time,
        now_utc: Callable[[], datetime] | None = None,
    ):
        self.policies = dict(policies)
        self._resolve_secret = secret_resolver
        self.state_root = state_root or resolve_state_root()
        self.quota_dir = self.state_root / "quota"
        self.switches_path = self.quota_dir / "switches.json"
        self._clock = clock
        self._now_utc = now_utc or (lambda: datetime.now(timezone.utc))

    def _ledger_path(self, provider: str, fp: str) -> Path:
        return self.quota_dir / f"{provider}-{fp}.json"

    def _lock_path(self, provider: str, fp: str) -> Path:
        return self.quota_dir / f".{provider}-{fp}.lock"

    def _switches_lock_path(self) -> Path:
        return self.quota_dir / ".switches.lock"

    def _read_switches(self) -> dict[str, Any]:
        data = _read_json_strict(self.switches_path, lambda: {"version": 1, "disabled": {}})
        disabled = data.get("disabled")
        if not isinstance(disabled, dict):
            raise GuardError("ledger_error", "Persistent guard switches file is corrupt")
        return data

    def set_persistent_switch(self, target: str, disabled: bool, *, reason: str = "manual") -> dict[str, Any]:
        if target != "all" and target not in self.policies:
            raise GuardError("invalid_switch", f"Unknown provider for guard switch: {target!r}")
        fd = _acquire_lock(self._switches_lock_path())
        try:
            data = self._read_switches()
            entries = dict(data["disabled"])
            now_iso = self._now_utc().astimezone(SHANGHAI_TZ).isoformat()
            if disabled:
                entries[target] = {"disabled_at": now_iso, "reason": reason}
            else:
                entries.pop(target, None)
            data["disabled"] = entries
            _atomic_write_json(self.switches_path, data)
            # Enabling a provider also clears manual/permanent breakers on all existing ledgers for that provider.
            cleared_breakers: list[str] = []
            if not disabled and self.quota_dir.is_dir():
                prefixes = [f"{p}-" for p in (self.policies if target == "all" else (target,))]
                for path in sorted(self.quota_dir.glob("*.json")):
                    if path.name == "switches.json":
                        continue
                    if not any(path.name.startswith(pref) for pref in prefixes):
                        continue
                    stem = path.stem
                    prov, _, fp = stem.partition("-")
                    lfd = _acquire_lock(self._lock_path(prov, fp))
                    try:
                        ledger = _read_json_strict(path, lambda: {})
                        if ledger.get("breaker") or ledger.get("cooldown_until"):
                            ledger["breaker"] = None
                            ledger["cooldown_until"] = 0.0
                            ledger["remote"] = None
                            _atomic_write_json(path, ledger)
                            cleared_breakers.append(path.name)
                    finally:
                        _release_lock(lfd)
            return {
                "target": target,
                "disabled": disabled,
                "updated_at": now_iso,
                "cleared_breakers": cleared_breakers,
            }
        finally:
            _release_lock(fd)

    def _resolve_effective_config(self, policy: ProviderPolicy) -> dict[str, Any]:
        # L0 global kill switch
        global_raw, _ = self._resolve_secret("LOOKUP_DISABLE_ALL")
        if _parse_bool_switch(global_raw, "LOOKUP_DISABLE_ALL"):
            return {"disabled": True, "disable_source": "env:LOOKUP_DISABLE_ALL"}

        # L1 per-provider env switch
        for var in policy.disable_env_vars:
            raw, _ = self._resolve_secret(var)
            if _parse_bool_switch(raw, var):
                return {"disabled": True, "disable_source": f"env:{var}"}

        # L2 persistent switches file
        switches = self._read_switches()
        disabled_map = switches.get("disabled", {})
        if "all" in disabled_map:
            return {"disabled": True, "disable_source": "persistent:all"}
        if policy.name in disabled_map:
            return {"disabled": True, "disable_source": f"persistent:{policy.name}"}

        # Limit (can only tighten: <= official_allowance)
        allowance = policy.official_allowance
        limit_clamped = False
        for var in policy.limit_env_vars:
            raw, _ = self._resolve_secret(var)
            parsed = _parse_int_setting(raw, var, allow_zero=False)
            if parsed is not None:
                if parsed > policy.official_allowance:
                    allowance = policy.official_allowance
                    limit_clamped = True
                else:
                    allowance = parsed
                break

        # Reserve (can only tighten: >= min_reserve)
        reserve = policy.default_reserve
        reserve_clamped = False
        for var in policy.reserve_env_vars:
            raw, _ = self._resolve_secret(var)
            parsed = _parse_int_setting(raw, var, allow_zero=True)
            if parsed is not None:
                if parsed < policy.min_reserve:
                    reserve = policy.min_reserve
                    reserve_clamped = True
                else:
                    reserve = parsed
                break

        return {
            "disabled": False,
            "disable_source": None,
            "allowance": allowance,
            "limit_clamped": limit_clamped,
            "reserve": reserve,
            "reserve_clamped": reserve_clamped,
        }

    def _default_ledger(self, period_key: str) -> dict[str, Any]:
        return {
            "version": 2,
            "period_key": period_key,
            "used": 0,
            "inflight": [],
            "recent_events": [],
            "remote": None,
            "probe_lease_until": 0.0,
            "breaker": None,
            "cooldown_until": 0.0,
            "unknown_outcomes": 0,
            "observed_max_unit": 0,
            "migrated_legacy": False,
        }

    def _maybe_migrate_legacy_anysearch(
        self, policy: ProviderPolicy, fp: str, ledger: dict[str, Any], period_key: str
    ) -> bool:
        if policy.name != "anysearch" or ledger.get("migrated_legacy"):
            return False
        legacy_path = self.state_root / "anysearch-daily-quota.json"
        ledger["migrated_legacy"] = True
        if not legacy_path.is_file():
            return True
        try:
            legacy = json.loads(legacy_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return True
        bucket_name = "anonymous" if fp == "anonymous" else "api_key"
        bucket = (legacy.get("buckets") or {}).get(bucket_name) if isinstance(legacy, dict) else None
        if isinstance(bucket, dict) and bucket.get("date_utc") == period_key:
            old_used = bucket.get("used", 0)
            if isinstance(old_used, int) and not isinstance(old_used, bool) and old_used > ledger["used"]:
                ledger["used"] = old_used
            if bucket.get("exhausted") and not ledger.get("breaker"):
                _, reset_iso = period_key_and_reset(policy.period, self._now_utc())
                ledger["breaker"] = {
                    "kind": "period",
                    "reason": str(bucket.get("exhausted_reason") or "migrated_exhausted"),
                    "until": reset_iso,
                }
        return True

    def _normalize_and_reap_ledger(
        self, policy: ProviderPolicy, fp: str, ledger: dict[str, Any], now_ts: float
    ) -> tuple[dict[str, Any], bool, str, str | None]:
        period_key, reset_iso = period_key_and_reset(policy.period, self._now_utc())
        changed = False
        if not ledger:
            ledger = self._default_ledger(period_key)
            changed = True
        if ledger.get("version") != 2:
            raise GuardError("ledger_error", f"Unsupported quota ledger version for {policy.name}")

        # Validate core fields strictly (fail-closed on corruption)
        used = ledger.get("used")
        inflight = ledger.get("inflight")
        recent_events = ledger.get("recent_events")
        if (
            isinstance(used, bool) or not isinstance(used, int) or used < 0
            or not isinstance(inflight, list)
            or not isinstance(recent_events, list)
        ):
            raise GuardError("ledger_error", f"Quota ledger fields corrupted for {policy.name}")

        # Period rollover for local-period providers
        if policy.period != "remote" and ledger.get("period_key") != period_key:
            old_breaker = ledger.get("breaker")
            keep_breaker = old_breaker if isinstance(old_breaker, dict) and old_breaker.get("kind") == "permanent" else None
            keep_obs = ledger.get("observed_max_unit", 0)
            ledger = self._default_ledger(period_key)
            ledger["breaker"] = keep_breaker
            ledger["observed_max_unit"] = keep_obs if isinstance(keep_obs, int) and not isinstance(keep_obs, bool) else 0
            ledger["migrated_legacy"] = True
            changed = True

        if self._maybe_migrate_legacy_anysearch(policy, fp, ledger, period_key):
            changed = True

        # Reap crashed inflight reservations conservatively (count as spent)
        kept_inflight = []
        for item in ledger["inflight"]:
            if not isinstance(item, dict):
                raise GuardError("ledger_error", f"Corrupt inflight entry for {policy.name}")
            ts = item.get("ts", 0.0)
            units = item.get("units", 0)
            if isinstance(units, bool) or not isinstance(units, int) or units < 0:
                raise GuardError("ledger_error", f"Corrupt inflight units for {policy.name}")
            if now_ts - float(ts) > INFLIGHT_TTL_SECS:
                ledger["used"] += units
                ledger["unknown_outcomes"] = int(ledger.get("unknown_outcomes", 0)) + 1
                ledger["recent_events"].append({"ts": now_ts, "units": units})
                changed = True
            else:
                kept_inflight.append(item)
        if len(kept_inflight) != len(ledger["inflight"]):
            ledger["inflight"] = kept_inflight
            changed = True

        # Trim old recent_events beyond retention window
        trimmed = [
            ev for ev in ledger["recent_events"]
            if isinstance(ev, dict) and now_ts - float(ev.get("ts", 0.0)) <= RECENT_EVENT_RETENTION_SECS
        ]
        if len(trimmed) != len(ledger["recent_events"]):
            ledger["recent_events"] = trimmed
            changed = True

        # Expire time-limited breakers when period/until elapsed
        breaker = ledger.get("breaker")
        if isinstance(breaker, dict) and breaker.get("kind") == "period" and breaker.get("until"):
            try:
                until_dt = datetime.fromisoformat(str(breaker["until"]))
                if self._now_utc() >= until_dt.astimezone(timezone.utc):
                    ledger["breaker"] = None
                    changed = True
            except ValueError:
                pass

        return ledger, changed, period_key, reset_iso

    def _compute_metrics(
        self,
        policy: ProviderPolicy,
        ledger: dict[str, Any],
        cfg: dict[str, Any],
        now_ts: float,
        period_key: str,
        reset_iso: str | None,
    ) -> dict[str, Any]:
        allowance = cfg["allowance"]
        reserve = cfg["reserve"]
        reserve_clamped = cfg["reserve_clamped"]
        inflight_units = sum(int(x["units"]) for x in ledger["inflight"])
        local_remaining = max(0, allowance - int(ledger["used"]) - inflight_units)

        remote = ledger.get("remote") if isinstance(ledger.get("remote"), dict) else None
        paid_fallback_detected = False
        remote_remaining = None
        remote_age_s = None
        recent_since_probe = 0

        if remote is not None:
            started_at = float(remote.get("started_at", 0.0))
            remote_age_s = max(0.0, now_ts - started_at)
            window_start = started_at - policy.hysteresis_window_s
            recent_since_probe = sum(
                int(ev["units"]) for ev in ledger["recent_events"]
                if float(ev.get("ts", 0.0)) >= window_start
            )
            remote_remaining = max(0, int(remote["remaining"]) - recent_since_probe - inflight_units)
            if remote.get("paid_fallback_detected"):
                paid_fallback_detected = True
                # Consensus patch: Tavily non-free plan auto-tightens reserve to >= 3.
                if policy.name == "tavily" and reserve < 3:
                    reserve = 3

        if policy.truth == "remote_live":
            effective_remaining = remote_remaining if remote_remaining is not None else 0
        elif policy.truth == "remote_cached":
            effective_remaining = min(local_remaining, remote_remaining) if remote_remaining is not None else local_remaining
        else:
            effective_remaining = local_remaining

        paid_fallback_status: str
        if policy.overage == "postpaid_charge":
            paid_fallback_status = "postpaid_risk"
        elif paid_fallback_detected:
            paid_fallback_status = "detected"
        elif policy.paid_fallback_verifiable and remote is not None:
            paid_fallback_status = "none_observed"
        else:
            paid_fallback_status = "unverified"

        return {
            "provider": policy.name,
            "unit": policy.unit,
            "period": policy.period,
            "period_key": period_key,
            "resets_at": reset_iso,
            "allowance": allowance,
            "limit_clamped": cfg["limit_clamped"],
            "used": int(ledger["used"]),
            "inflight": inflight_units,
            "remote_remaining": remote_remaining,
            "remote_fetched_at": remote.get("fetched_at_iso") if remote else None,
            "remote_age_s": round(remote_age_s, 1) if remote_age_s is not None else None,
            "effective_remaining": effective_remaining,
            "reserve": reserve,
            "reserve_clamped": reserve_clamped,
            "paid_fallback": paid_fallback_status,
            "paid_fallback_detected": paid_fallback_detected,
            "breaker": ledger.get("breaker"),
            "unknown_outcomes": int(ledger.get("unknown_outcomes", 0)),
            "observed_max_unit": int(ledger.get("observed_max_unit", 0)),
            "policy_verified_at": policy.verified_at,
        }

    def _should_probe(
        self,
        policy: ProviderPolicy,
        ledger: dict[str, Any],
        metrics: dict[str, Any],
        now_ts: float,
    ) -> bool:
        if policy.truth == "local_ledger":
            return False
        remote = ledger.get("remote") if isinstance(ledger.get("remote"), dict) else None
        if remote is None:
            return True
        age = now_ts - float(remote.get("started_at", 0.0))
        if policy.truth == "remote_live":
            # Always live-probe on remote_live (Yuanbao), especially near floor.
            return True
        # remote_cached (Tavily): 300s normally, 130s when approaching floor.
        near = metrics["effective_remaining"] <= (metrics["reserve"] + policy.near_floor_margin)
        interval = policy.probe_near_floor_interval_s if near else policy.probe_min_interval_s
        return age >= interval

    def reserve(
        self,
        provider_name: str,
        fp: str,
        est_units: int,
        *,
        probe_fn: Callable[[], ProbeResult] | None = None,
        probe_timeout_s: float = 15.0,
    ) -> QuotaTicket:
        if provider_name not in self.policies:
            raise GuardError("invalid_switch", f"Unregistered provider rejected by quota guard: {provider_name!r}")
        policy = self.policies[provider_name]
        if isinstance(est_units, bool) or not isinstance(est_units, int) or est_units < 1:
            raise GuardError("invalid_switch", f"Invalid estimated cost units: {est_units!r}")

        ledger_path = self._ledger_path(policy.name, fp)
        lock_path = self._lock_path(policy.name, fp)

        # ---- Step 1: Short-locked pre-check & single-flight probe lease ----
        need_probe = False
        has_probe_lease = False
        fd = _acquire_lock(lock_path)
        try:
            now_ts = self._clock()
            cfg = self._resolve_effective_config(policy)
            if cfg["disabled"]:
                raise GuardError(
                    "disabled",
                    f"{policy.name} is disabled ({cfg['disable_source']}); switch to next free channel",
                    extra={"disable_source": cfg["disable_source"]},
                )
            ledger = _read_json_strict(ledger_path, dict)
            ledger, changed, period_key, reset_iso = self._normalize_and_reap_ledger(policy, fp, ledger, now_ts)

            breaker = ledger.get("breaker")
            if isinstance(breaker, dict):
                kind = breaker.get("kind")
                if kind == "permanent":
                    reason = "paygo_detected" if breaker.get("reason") == "paygo_detected" else "breaker"
                    raise GuardError(
                        reason,
                        f"{policy.name} is permanently tripped ({breaker.get('reason')}); inspect billing and run 'web-search.py guard enable {policy.name}' only after verifying zero overage risk",
                        extra={"breaker": breaker},
                    )
                if kind == "period":
                    raise GuardError(
                        "breaker",
                        f"{policy.name} quota exhausted for current period ({breaker.get('reason')}); resets at {breaker.get('until')}",
                        extra={"breaker": breaker, "resets_at": breaker.get("until")},
                    )
                if kind == "cooldown":
                    cooldown_until = float(breaker.get("until_ts", 0.0))
                    if now_ts < cooldown_until:
                        raise GuardError(
                            "breaker",
                            f"{policy.name} is in cooldown after quota error ({breaker.get('reason')}); wait or use next free channel",
                            extra={"breaker": breaker},
                        )

            cooldown_until = float(ledger.get("cooldown_until", 0.0))
            if policy.truth == "remote_live" and now_ts < cooldown_until:
                metrics = self._compute_metrics(policy, ledger, cfg, now_ts, period_key, reset_iso)
                raise GuardError(
                    "floor",
                    f"{policy.name} free quota recently hit floor (cooldown active); switch to next free channel",
                    extra=metrics,
                )

            metrics = self._compute_metrics(policy, ledger, cfg, now_ts, period_key, reset_iso)
            want_probe = self._should_probe(policy, ledger, metrics, now_ts)
            if want_probe:
                if probe_fn is None:
                    if policy.truth == "remote_live":
                        raise GuardError("probe_failed", f"{policy.name} requires a live quota probe")
                else:
                    lease_until = float(ledger.get("probe_lease_until", 0.0))
                    if now_ts >= lease_until:
                        ledger["probe_lease_until"] = now_ts + probe_timeout_s + 5.0
                        need_probe = True
                        has_probe_lease = True
                        changed = True
            if changed:
                _atomic_write_json(ledger_path, ledger)
        finally:
            _release_lock(fd)

        # ---- Step 2: Lock-free remote probe (single-flight) ----
        probe_res: ProbeResult | None = None
        probe_err: Exception | None = None
        if need_probe and probe_fn is not None:
            started = self._clock()
            try:
                probe_res = probe_fn()
                if probe_res.started_at <= 0:
                    probe_res.started_at = started
            except Exception as exc:  # noqa: BLE001
                probe_err = exc

        # ---- Step 3: Short-locked full re-check & inflight reservation ----
        fd = _acquire_lock(lock_path)
        try:
            now_ts = self._clock()
            cfg = self._resolve_effective_config(policy)
            if cfg["disabled"]:
                raise GuardError(
                    "disabled",
                    f"{policy.name} was disabled before dispatch ({cfg['disable_source']})",
                    extra={"disable_source": cfg["disable_source"]},
                )
            ledger = _read_json_strict(ledger_path, dict)
            ledger, changed, period_key, reset_iso = self._normalize_and_reap_ledger(policy, fp, ledger, now_ts)

            if has_probe_lease:
                ledger["probe_lease_until"] = 0.0
                changed = True

            # Apply probe result (newer-only overwrite)
            if probe_res is not None and not probe_res.rate_limited:
                prev_remote = ledger.get("remote") if isinstance(ledger.get("remote"), dict) else None
                prev_started = float(prev_remote.get("started_at", 0.0)) if prev_remote else 0.0
                if probe_res.started_at >= prev_started:
                    ledger["remote"] = {
                        "total": probe_res.total,
                        "used": probe_res.used,
                        "remaining": probe_res.remaining,
                        "started_at": probe_res.started_at,
                        "fetched_at_iso": self._now_utc().astimezone(SHANGHAI_TZ).isoformat(),
                        "plan": probe_res.plan,
                        "paid_fallback_detected": probe_res.paid_fallback_detected,
                    }
                    changed = True

                # Permanent breaker on hard evidence of paid/overage spend
                if probe_res.paygo_detected:
                    ledger["breaker"] = {
                        "kind": "permanent",
                        "reason": "paygo_detected",
                        "detected_at": self._now_utc().astimezone(SHANGHAI_TZ).isoformat(),
                    }
                    _atomic_write_json(ledger_path, ledger)
                    raise GuardError(
                        "paygo_detected",
                        f"{policy.name} reported paid/overage usage; tripped permanent breaker to stop further charges",
                        extra={"breaker": ledger["breaker"]},
                    )

                # Auto-clear cooldown breaker if live probe proves quota recovered
                breaker = ledger.get("breaker")
                if (
                    isinstance(breaker, dict)
                    and breaker.get("kind") == "cooldown"
                    and probe_res.remaining > cfg["reserve"] + est_units
                ):
                    ledger["breaker"] = None
                    changed = True
            elif probe_err is not None:
                if changed:
                    _atomic_write_json(ledger_path, ledger)
                if policy.truth == "remote_live":
                    if isinstance(probe_err, GuardError):
                        raise probe_err
                    raise GuardError(
                        "probe_failed",
                        f"Refusing {policy.name} because live quota probe failed ({type(probe_err).__name__}); switch to next free channel",
                    ) from probe_err
                # For remote_cached (Tavily), allow cached fallback up to hard TTL (30m)
                prev_remote = ledger.get("remote") if isinstance(ledger.get("remote"), dict) else None
                if prev_remote is None or (now_ts - float(prev_remote.get("started_at", 0.0))) > REMOTE_CACHE_HARD_TTL_SECS:
                    raise GuardError(
                        "probe_failed",
                        f"Refusing {policy.name} because quota probe failed and cache is absent/stale (>30m)",
                    ) from probe_err

            # Re-check breaker after probe update
            breaker = ledger.get("breaker")
            if isinstance(breaker, dict):
                kind = breaker.get("kind")
                if kind == "permanent":
                    reason = "paygo_detected" if breaker.get("reason") == "paygo_detected" else "breaker"
                    raise GuardError(
                        reason,
                        f"{policy.name} is permanently tripped ({breaker.get('reason')})",
                        extra={"breaker": breaker},
                    )
                if kind == "period":
                    raise GuardError(
                        "breaker",
                        f"{policy.name} quota exhausted for current period ({breaker.get('reason')})",
                        extra={"breaker": breaker},
                    )

            metrics = self._compute_metrics(policy, ledger, cfg, now_ts, period_key, reset_iso)

            # Enforce hard cache expiry on remote_cached if another process held lease or 429 persisted >30m
            if policy.truth == "remote_cached":
                if metrics["remote_age_s"] is None or metrics["remote_age_s"] > REMOTE_CACHE_HARD_TTL_SECS:
                    if changed:
                        _atomic_write_json(ledger_path, ledger)
                    raise GuardError(
                        "probe_failed",
                        f"Refusing {policy.name} because remote quota snapshot is missing or older than 30 minutes",
                        extra=metrics,
                    )

            # For remote_live, if we didn't get a fresh snapshot (e.g. another process held lease) and remote is absent, fail closed
            if policy.truth == "remote_live" and metrics["remote_remaining"] is None:
                if changed:
                    _atomic_write_json(ledger_path, ledger)
                raise GuardError("probe_failed", f"Refusing {policy.name} without a valid live quota snapshot", extra=metrics)

            # Core capacity check: after spending est_units, remaining must stay >= reserve
            if metrics["effective_remaining"] - est_units < metrics["reserve"]:
                if policy.truth == "remote_live":
                    ledger["cooldown_until"] = now_ts + YUANBAO_COOLDOWN_SECS
                _atomic_write_json(ledger_path, ledger)
                raise GuardError(
                    "floor",
                    f"{policy.name} free quota reached safety floor (remaining={metrics['effective_remaining']}, est={est_units}, reserve={metrics['reserve']}, unit={policy.unit}); refusing request to prevent charges",
                    extra=metrics,
                )

            # Reserve inflight slot
            ticket_id = secrets.token_hex(8)
            ledger["inflight"].append({"id": ticket_id, "units": est_units, "ts": now_ts})
            ledger["cooldown_until"] = 0.0
            _atomic_write_json(ledger_path, ledger)

            post_metrics = self._compute_metrics(policy, ledger, cfg, now_ts, period_key, reset_iso)
            return QuotaTicket(self, policy, fp, ticket_id, est_units, post_metrics)
        finally:
            _release_lock(fd)

    def _settle_ticket(
        self,
        policy: ProviderPolicy,
        fp: str,
        ticket_id: str,
        est_units: int,
        outcome: str,
        *,
        actual_units: int | None = None,
        breaker_reason: str | None = None,
    ) -> dict[str, Any]:
        ledger_path = self._ledger_path(policy.name, fp)
        lock_path = self._lock_path(policy.name, fp)
        fd = _acquire_lock(lock_path)
        try:
            now_ts = self._clock()
            cfg = self._resolve_effective_config(policy)
            ledger = _read_json_strict(ledger_path, dict)
            ledger, _, period_key, reset_iso = self._normalize_and_reap_ledger(policy, fp, ledger, now_ts)

            # Remove matching inflight ticket
            ledger["inflight"] = [x for x in ledger["inflight"] if x.get("id") != ticket_id]

            if outcome == "ok":
                spent = est_units if actual_units is None else max(0, int(actual_units))
                ledger["used"] += spent
                if spent > 0:
                    ledger["recent_events"].append({"ts": now_ts, "units": spent})
                if spent > int(ledger.get("observed_max_unit", 0)):
                    ledger["observed_max_unit"] = spent
            elif outcome == "paid_detected":
                # The call succeeded but the provider reported it was billed to a paid balance:
                # count it and trip a permanent breaker so no further paid calls can happen.
                spent = est_units if actual_units is None else max(0, int(actual_units))
                ledger["used"] += spent
                if spent > 0:
                    ledger["recent_events"].append({"ts": now_ts, "units": spent})
                ledger["breaker"] = {
                    "kind": "permanent",
                    "reason": breaker_reason or "paid_usage_detected",
                    "detected_at": self._now_utc().astimezone(SHANGHAI_TZ).isoformat(),
                }
            elif outcome == "no_charge":
                pass
            elif outcome == "ambiguous":
                ledger["used"] += est_units
                ledger["unknown_outcomes"] = int(ledger.get("unknown_outcomes", 0)) + 1
                ledger["recent_events"].append({"ts": now_ts, "units": est_units})
            elif outcome == "exhausted":
                reason = breaker_reason or "quota_exhausted"
                if policy.truth == "remote_live":
                    ledger["breaker"] = {
                        "kind": "cooldown",
                        "reason": reason,
                        "until_ts": now_ts + YUANBAO_COOLDOWN_SECS,
                        "tripped_at": self._now_utc().astimezone(SHANGHAI_TZ).isoformat(),
                    }
                else:
                    ledger["breaker"] = {
                        "kind": "period",
                        "reason": reason,
                        "until": reset_iso,
                        "tripped_at": self._now_utc().astimezone(SHANGHAI_TZ).isoformat(),
                    }
            else:
                raise ValueError(f"unsupported settle outcome: {outcome!r}")

            _atomic_write_json(ledger_path, ledger)
            if cfg["disabled"]:
                return {"provider": policy.name, "disabled": True}
            return self._compute_metrics(policy, ledger, cfg, now_ts, period_key, reset_iso)
        finally:
            _release_lock(fd)

    def inspect_provider(
        self,
        provider_name: str,
        fp: str,
        *,
        est_units: int = 1,
        probe_fn: Callable[[], ProbeResult] | None = None,
    ) -> dict[str, Any]:
        """Read-only status summary for `quota` / `status` commands (never raises traceback)."""
        policy = self.policies[provider_name]
        now_ts = self._clock()
        try:
            cfg = self._resolve_effective_config(policy)
        except GuardError as exc:
            return {
                "provider": policy.name,
                "status": "error",
                "can_search_free": False,
                "error": exc.to_error_dict(),
            }
        if cfg["disabled"]:
            return {
                "provider": policy.name,
                "unit": policy.unit,
                "period": policy.period,
                "status": "disabled",
                "disabled": True,
                "disable_source": cfg["disable_source"],
                "can_search_free": False,
            }

        ledger_path = self._ledger_path(policy.name, fp)
        lock_path = self._lock_path(policy.name, fp)
        probe_res: ProbeResult | None = None
        probe_err: str | None = None

        # Read ledger once to decide if read-only inspection wants a fresh probe
        fd = _acquire_lock(lock_path)
        try:
            ledger = _read_json_strict(ledger_path, dict)
            ledger, changed, period_key, reset_iso = self._normalize_and_reap_ledger(policy, fp, ledger, now_ts)
            if changed:
                _atomic_write_json(ledger_path, ledger)
            metrics = self._compute_metrics(policy, ledger, cfg, now_ts, period_key, reset_iso)
            want_probe = probe_fn is not None and self._should_probe(policy, ledger, metrics, now_ts)
        except GuardError as exc:
            return {
                "provider": policy.name,
                "status": "error",
                "can_search_free": False,
                "error": exc.to_error_dict(),
            }
        finally:
            _release_lock(fd)

        if want_probe and probe_fn is not None:
            started = self._clock()
            try:
                probe_res = probe_fn()
                if probe_res.started_at <= 0:
                    probe_res.started_at = started
            except Exception as exc:  # noqa: BLE001
                probe_err = f"{type(exc).__name__}: {exc}"

        fd = _acquire_lock(lock_path)
        try:
            now_ts = self._clock()
            ledger = _read_json_strict(ledger_path, dict)
            ledger, _, period_key, reset_iso = self._normalize_and_reap_ledger(policy, fp, ledger, now_ts)
            if probe_res is not None and not probe_res.rate_limited:
                prev_remote = ledger.get("remote") if isinstance(ledger.get("remote"), dict) else None
                prev_started = float(prev_remote.get("started_at", 0.0)) if prev_remote else 0.0
                if probe_res.started_at >= prev_started:
                    ledger["remote"] = {
                        "total": probe_res.total,
                        "used": probe_res.used,
                        "remaining": probe_res.remaining,
                        "started_at": probe_res.started_at,
                        "fetched_at_iso": self._now_utc().astimezone(SHANGHAI_TZ).isoformat(),
                        "plan": probe_res.plan,
                        "paid_fallback_detected": probe_res.paid_fallback_detected,
                    }
                    if probe_res.paygo_detected:
                        ledger["breaker"] = {
                            "kind": "permanent",
                            "reason": "paygo_detected",
                            "detected_at": self._now_utc().astimezone(SHANGHAI_TZ).isoformat(),
                        }
                    _atomic_write_json(ledger_path, ledger)
            metrics = self._compute_metrics(policy, ledger, cfg, now_ts, period_key, reset_iso)
            breaker = metrics["breaker"]
            blocked_reason = None
            if isinstance(breaker, dict):
                blocked_reason = breaker.get("reason") or "breaker"
            elif probe_err and policy.truth == "remote_live":
                blocked_reason = "probe_failed"
            elif metrics["effective_remaining"] - est_units < metrics["reserve"]:
                blocked_reason = "floor"
            return {
                **metrics,
                "status": "blocked" if blocked_reason else "ok",
                "disabled": False,
                "can_search_free": blocked_reason is None,
                "blocked_reason": blocked_reason,
                "probe_error": probe_err,
            }
        except GuardError as exc:
            return {
                "provider": policy.name,
                "status": "error",
                "can_search_free": False,
                "error": exc.to_error_dict(),
            }
        finally:
            _release_lock(fd)

    def read_observed_max_unit(self, provider_name: str, fp: str) -> int:
        path = self._ledger_path(provider_name, fp)
        if not path.is_file():
            return 0
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            val = data.get("observed_max_unit", 0)
            return val if isinstance(val, int) and not isinstance(val, bool) and val > 0 else 0
        except (OSError, ValueError):
            return 0
