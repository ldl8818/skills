#!/usr/bin/env python3
"""Comprehensive regression matrix for scripts/quota_guard.py and web-search.py integration."""

from __future__ import annotations

import importlib.util
import json
import os
from pathlib import Path
import sys
import tempfile
import threading
import time
import unittest

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "scripts"
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

import quota_guard as qg  # noqa: E402


def _load_web_search():
    spec = importlib.util.spec_from_file_location("lookup_web_search_mod", SCRIPTS / "web-search.py")
    mod = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(mod)
    return mod


WS = _load_web_search()


class QuotaGuardMatrixTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory(prefix="lookup-qguard-test-")
        self.addCleanup(self._tmp.cleanup)
        self.state_root = Path(self._tmp.name) / "state"
        self.env_overrides: dict[str, str] = {}
        self.now_ts = 1_800_000_000.0

    def _make_guard(self, policies: dict[str, qg.ProviderPolicy] | None = None) -> qg.QuotaGuard:
        return qg.QuotaGuard(
            policies or WS.PROVIDER_POLICIES,
            lambda k: (self.env_overrides.get(k), "env" if k in self.env_overrides else "none"),
            state_root=self.state_root,
            clock=lambda: self.now_ts,
        )

    def test_every_registered_dispatch_provider_has_policy_and_reason_map_is_complete(self):
        for name in WS.SEARCH_DISPATCH:
            self.assertIn(name, WS.PROVIDER_POLICIES, f"missing ProviderPolicy for {name}")
        for reason in qg.GUARD_REASONS:
            self.assertIn(reason, qg.REASON_TO_ERROR_CODE)
            err = qg.GuardError(reason, "msg")
            d = err.to_error_dict()
            self.assertEqual(d["code"], qg.REASON_TO_ERROR_CODE[reason])
            self.assertEqual(d["guard_reason"], reason)
            self.assertEqual(d["retriable"], reason in qg.RETRIABLE_REASONS)

    def test_config_can_only_tighten_clamping_and_invalid_values_fail_closed(self):
        # Attempt to loosen yuanbao reserve below min_reserve (3) -> clamped to 3
        self.env_overrides["YUANBAO_FREE_QUOTA_RESERVE"] = "0"
        guard = self._make_guard()
        fp = qg.account_fingerprint("key-a")
        info = guard.inspect_provider(
            "yuanbao", fp,
            probe_fn=lambda: qg.ProbeResult(total=2000, used=1996, remaining=4, started_at=self.now_ts),
        )
        self.assertEqual(info["reserve"], 3)
        self.assertTrue(info["reserve_clamped"])
        self.assertTrue(info["can_search_free"])

        # Attempt to raise doubao limit above 500 -> clamped to 500
        self.env_overrides["DOUBAO_LIMIT"] = "99999"
        db_info = guard.inspect_provider("doubao", fp)
        self.assertEqual(db_info["allowance"], 500)
        self.assertTrue(db_info["limit_clamped"])
        self.assertEqual(db_info["reserve"], 5)

        # Typo in disable switch -> SERVICE_DISABLED + invalid_switch
        self.env_overrides.clear()
        self.env_overrides["DOUBAO_DISABLE"] = "ture"
        with self.assertRaises(qg.GuardError) as ctx:
            guard.reserve("doubao", fp, 1)
        self.assertEqual(ctx.exception.code, "SERVICE_DISABLED")
        self.assertEqual(ctx.exception.reason, "invalid_switch")

        # Non-numeric reserve -> SERVICE_DISABLED + invalid_switch
        self.env_overrides.clear()
        self.env_overrides["DOUBAO_RESERVE"] = "abc"
        with self.assertRaises(qg.GuardError) as ctx2:
            guard.reserve("doubao", fp, 1)
        self.assertEqual(ctx2.exception.code, "SERVICE_DISABLED")
        self.assertEqual(ctx2.exception.reason, "invalid_switch")

    def test_concurrent_inflight_reservation_never_crosses_floor(self):
        # Doubao allowance=10, reserve=5 -> exactly 5 concurrent reservations may succeed
        self.env_overrides["DOUBAO_LIMIT"] = "10"
        guard = self._make_guard()
        fp = qg.account_fingerprint("conc-key")
        results: list[str] = []
        lock = threading.Lock()

        def worker():
            try:
                t = guard.reserve("doubao", fp, 1)
                with lock:
                    results.append(f"ok:{t.ticket_id}")
            except qg.GuardError as exc:
                with lock:
                    results.append(f"blocked:{exc.reason}")

        threads = [threading.Thread(target=worker) for _ in range(12)]
        for th in threads:
            th.start()
        for th in threads:
            th.join()

        ok_count = sum(1 for r in results if r.startswith("ok:"))
        blocked_count = sum(1 for r in results if r == "blocked:floor")
        self.assertEqual(ok_count, 5)
        self.assertEqual(blocked_count, 7)

    def test_ambiguous_timeout_counts_as_spent_and_crashed_inflight_reaped_after_ttl(self):
        self.env_overrides["DOUBAO_LIMIT"] = "10"
        guard = self._make_guard()
        fp = qg.account_fingerprint("timeout-key")

        t1 = guard.reserve("doubao", fp, 1)
        m1 = t1.settle("ambiguous")
        self.assertEqual(m1["used"], 1)
        self.assertEqual(m1["unknown_outcomes"], 1)

        # Reserve without settling (simulates crashed process), then advance clock past TTL
        _ = guard.reserve("doubao", fp, 2)
        self.now_ts += qg.INFLIGHT_TTL_SECS + 5.0
        info = guard.inspect_provider("doubao", fp)
        self.assertEqual(info["used"], 3)
        self.assertEqual(info["inflight"], 0)
        self.assertEqual(info["unknown_outcomes"], 2)

    def test_tavily_non_free_plan_auto_tightens_and_multi_credit_boundary_and_paygo_breaker(self):
        guard = self._make_guard()
        fp = qg.account_fingerprint("tav-key-1")

        # Non-Researcher plan -> reserve auto-tightens from 0 to 3; remaining=3 blocks 1-credit call
        with self.assertRaises(qg.GuardError) as ctx:
            guard.reserve(
                "tavily", fp, 1,
                probe_fn=lambda: qg.ProbeResult(
                    total=1000, used=997, remaining=3, started_at=self.now_ts,
                    paid_fallback_detected=True, plan="Project",
                ),
            )
        self.assertEqual(ctx.exception.reason, "floor")
        self.assertEqual(ctx.exception.extra["reserve"], 3)
        self.assertTrue(ctx.exception.extra["paid_fallback_detected"])

        # Free Researcher plan with remaining=1 allows 1 credit, blocks 2-credit advanced call
        fp2 = qg.account_fingerprint("tav-key-2")
        with self.assertRaises(qg.GuardError) as ctx2:
            guard.reserve(
                "tavily", fp2, 2,
                probe_fn=lambda: qg.ProbeResult(
                    total=1000, used=999, remaining=1, started_at=self.now_ts,
                    paid_fallback_detected=False, plan="Researcher",
                ),
            )
        self.assertEqual(ctx2.exception.reason, "floor")

        # 1 credit succeeds on exact last free credit (reserve=0)
        t = guard.reserve("tavily", fp2, 1)
        m = t.settle("ok", actual_units=1)
        self.assertEqual(m["effective_remaining"], 0)

        # paygo_usage > 0 trips permanent breaker immediately
        fp3 = qg.account_fingerprint("tav-key-3")
        with self.assertRaises(qg.GuardError) as ctx3:
            guard.reserve(
                "tavily", fp3, 1,
                probe_fn=lambda: qg.ProbeResult(
                    total=1000, used=1000, remaining=0, started_at=self.now_ts,
                    paygo_detected=True, paid_fallback_detected=True, plan="Researcher",
                ),
            )
        self.assertEqual(ctx3.exception.reason, "paygo_detected")

        # Subsequent call blocked immediately without calling probe
        probe_called = False
        def _should_not_run():
            nonlocal probe_called
            probe_called = True
            return qg.ProbeResult(total=1000, used=0, remaining=1000, started_at=self.now_ts)
        with self.assertRaises(qg.GuardError) as ctx4:
            guard.reserve("tavily", fp3, 1, probe_fn=_should_not_run)
        self.assertEqual(ctx4.exception.reason, "paygo_detected")
        self.assertFalse(probe_called)

        # Manual `guard enable tavily` clears permanent breaker
        guard.set_persistent_switch("tavily", disabled=False)
        t_ok = guard.reserve(
            "tavily", fp3, 1,
            probe_fn=lambda: qg.ProbeResult(
                total=1000, used=10, remaining=990, started_at=self.now_ts, plan="Researcher",
            ),
        )
        t_ok.settle("ok", actual_units=1)

    def test_yuanbao_three_tier_breakers_and_hysteresis_window(self):
        guard = self._make_guard()
        fp = qg.account_fingerprint("yb-key")

        # Tier 1: Paid overage evidence (UsedCount > QuotaCount) -> permanent breaker
        with self.assertRaises(qg.GuardError) as ctx:
            guard.reserve(
                "yuanbao", fp, 1,
                probe_fn=lambda: qg.ProbeResult(
                    total=2000, used=2001, remaining=0, started_at=self.now_ts, paygo_detected=True,
                ),
            )
        self.assertEqual(ctx.exception.reason, "paygo_detected")

        # Tier 2: Upstream exhausted cooldown self-heals after 5 minutes when remote recovers
        fp2 = qg.account_fingerprint("yb-key-2")
        t = guard.reserve(
            "yuanbao", fp2, 1,
            probe_fn=lambda: qg.ProbeResult(total=2000, used=10, remaining=1990, started_at=self.now_ts),
        )
        t.settle("exhausted", breaker_reason="ResourceInsufficient")
        with self.assertRaises(qg.GuardError) as ctx_cd:
            guard.reserve("yuanbao", fp2, 1, probe_fn=lambda: qg.ProbeResult(total=2000, used=10, remaining=1990, started_at=self.now_ts))
        self.assertEqual(ctx_cd.exception.reason, "breaker")

        # Advance past 5-minute cooldown -> remote probe recovers and clears breaker
        self.now_ts += qg.YUANBAO_COOLDOWN_SECS + 5.0
        t2 = guard.reserve(
            "yuanbao", fp2, 1,
            probe_fn=lambda: qg.ProbeResult(total=2000, used=10, remaining=1990, started_at=self.now_ts),
        )
        t2.settle("ok", actual_units=1)

        # Hysteresis window: settled event within 120s is subtracted from lagged remote remaining
        # Suppose remote lags and still says remaining=4, while we settled 1 unit 10s ago -> effective=3 == reserve(3) -> blocked
        self.now_ts += 10.0
        with self.assertRaises(qg.GuardError) as ctx_hyst:
            guard.reserve(
                "yuanbao", fp2, 1,
                probe_fn=lambda: qg.ProbeResult(total=2000, used=1996, remaining=4, started_at=self.now_ts),
            )
        self.assertEqual(ctx_hyst.exception.reason, "floor")

    def test_persistent_switches_and_legacy_anysearch_migration_and_isolated_state_root(self):
        # Legacy migration preserves same-day usage and exhausted state
        today_key, _ = qg.period_key_and_reset("utc_day")
        self.state_root.mkdir(parents=True, exist_ok=True)
        (self.state_root / "anysearch-daily-quota.json").write_text(
            json.dumps({
                "version": 1,
                "buckets": {"api_key": {"date_utc": today_key, "used": 123, "exhausted": False, "exhausted_reason": None}},
            }),
            encoding="utf-8",
        )
        guard = self._make_guard()
        fp = qg.account_fingerprint("any-migrated")
        info = guard.inspect_provider("anysearch", fp)
        self.assertEqual(info["used"], 123)
        self.assertEqual(info["effective_remaining"], 1877)

        # Persistent guard disable blocks all processes until re-enabled
        guard.set_persistent_switch("anysearch", disabled=True)
        with self.assertRaises(qg.GuardError) as ctx:
            guard.reserve("anysearch", fp, 1)
        self.assertEqual(ctx.exception.reason, "disabled")
        guard.set_persistent_switch("anysearch", disabled=False)
        t = guard.reserve("anysearch", fp, 1)
        t.settle("ok", actual_units=1)

        # Isolated HOME with AGY_REAL_HOME routes state_root to real home
        real_h = Path(self._tmp.name) / "real-home"
        iso_h = Path(self._tmp.name) / "iso-home"
        real_h.mkdir()
        iso_h.mkdir()
        old_env = {k: os.environ.get(k) for k in ("HOME", "XDG_STATE_HOME", "AGY_REAL_HOME", "LOOKUP_STATE_DIR")}
        try:
            os.environ.pop("LOOKUP_STATE_DIR", None)
            os.environ["HOME"] = str(iso_h)
            os.environ["XDG_STATE_HOME"] = str(iso_h / ".local/state")
            os.environ["AGY_REAL_HOME"] = str(real_h)
            resolved = qg.resolve_state_root()
            self.assertEqual(resolved.resolve(), (real_h / ".local/state/lookup").resolve())
        finally:
            for k, v in old_env.items():
                if v is None:
                    os.environ.pop(k, None)
                else:
                    os.environ[k] = v

    def test_exa_actual_cost_settlement_and_ratchet_estimate(self):
        guard = self._make_guard()
        fp = qg.account_fingerprint("exa-key")
        t = guard.reserve("exa", fp, 10_000)
        # Actual response cost ($0.035 = 35_000 micro) exceeds estimate -> stored as observed_max_unit
        m = t.settle("ok", actual_units=35_000)
        self.assertEqual(m["used"], 35_000)
        self.assertEqual(m["observed_max_unit"], 35_000)
        self.assertEqual(WS._exa_estimate_micro(5, guard.read_observed_max_unit("exa", fp)), 35_000)


if __name__ == "__main__":
    unittest.main()
