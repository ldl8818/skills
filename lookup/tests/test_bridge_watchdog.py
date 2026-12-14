"""Offline only. All process, app, Bridge and notification boundaries are synthetic."""
import io
import json
import os
from contextlib import redirect_stdout
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import bridge_status as status
import bridge_watchdog as w

DOWN = (w.DOWN, "bound", "idle")
READY = ("ready", "bound", "unchecked")
IDENTITY = (Path("fixture.app"), Path("fixture"), 42)
TARGET = (Path("fixture.app"), "42", IDENTITY)


class Watchdog(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name)
        self.enterContext(patch.dict(os.environ, HOME=tmp.name, XDG_STATE_HOME=tmp.name,
                                     AGENT_AUTOLOOP_RUN=""))
        self.store = w.upstream.Store(self.home / "lookup/bridge-watchdog")
        self.probe = self.enterContext(patch.object(w, "probe", return_value=DOWN))
        self.idle = self.enterContext(patch.object(w, "idle", return_value=TARGET))
        self.restart = self.enterContext(patch.object(w, "restart", return_value=True))
        self.enterContext(patch.object(w.time, "sleep"))
        self.slot = self.enterContext(patch.object(w, "scheduled_slot", return_value=600))
        self.now = self.enterContext(patch.object(w.time, "time", return_value=10000))

    def run_once(self, action="--run", rc=0):
        if action == "--run" and self.slot.return_value is not None:
            self.slot.return_value += 600
        output = io.StringIO()
        with patch.object(sys, "argv", ["test", action]), redirect_stdout(output):
            self.assertEqual(w.main(), rc)
        self.assertTrue(output.getvalue())
        return output.getvalue()

    def test_ready_no_notice_and_readonly(self):
        self.probe.return_value = READY
        for mode in ("--dry-run", "--status"):
            json.loads(self.run_once(mode))
            self.assertFalse(list(self.store.root.iterdir()))
        for _ in range(3):
            self.assertNotIn("agent-autoloop", self.run_once())
        self.restart.assert_not_called()
        self.idle.assert_not_called()

    def test_original_binding_two_probes_precharged_and_locked(self):
        def check(target, key):
            self.assertEqual((target, key), (TARGET, "bound"))
            state = w.load(self.store)
            self.assertEqual(state["attempts"], [10000])
            self.assertTrue(state["circuit"])
            self.assertEqual(state["events"][-1]["result"], "restart_pending")
            with self.assertRaises(w.upstream.MaintenanceError):
                with w.upstream.Store().lock("usage", shared=True, blocking=False):
                    self.fail("lost usage lock")
            return True
        self.restart.side_effect = check
        self.run_once()
        self.restart.assert_not_called()
        self.assertNotIn("notice", self.run_once())
        self.assertFalse(w.load(self.store)["circuit"])
        self.restart.assert_called_once()

    def test_interrupted_streak_or_changed_binding(self):
        for result in [DOWN, ("unknown", None, "unknown"), DOWN, (w.DOWN, "other", "idle"), READY]:
            self.probe.return_value = result
            self.run_once()
        self.restart.assert_not_called()

    def test_busy_takeover_foreground_and_unknown(self):
        self.run_once()
        for reason in ("busy", "user_control", "foreground", "unknown"):
            self.idle.return_value = reason
            out = self.run_once()
            self.assertEqual("notice" in out, reason == "busy")
            self.assertEqual(w.load(self.store)["last"]["result"], reason)
        self.restart.assert_not_called()

    def test_concurrent_and_shared_lock(self):
        with self.store.lock("run"):
            self.run_once()
            self.probe.assert_not_called()
        self.run_once()
        with w.upstream.Store().lock("usage", shared=True):
            self.assertIn("notice", self.run_once())
        self.idle.assert_not_called()
        self.restart.assert_not_called()

    def test_autoloop_duplicate_run(self):
        os.environ["AGENT_AUTOLOOP_RUN"] = "100"
        self.run_once()
        self.run_once()
        self.probe.assert_called_once()
        self.restart.assert_not_called()

    def test_recovered_or_busy_at_final_check(self):
        self.probe.side_effect = [DOWN, DOWN, READY, DOWN, DOWN, (w.DOWN, "bound", "busy")]
        self.run_once()
        self.assertNotIn("notice", self.run_once())
        self.run_once()
        self.assertIn("notice", self.run_once())
        self.restart.assert_not_called()

    def test_missing_or_manual_round_does_not_restart(self):
        self.run_once()
        self.slot.return_value += 600
        self.assertIn("observing", self.run_once())
        self.slot.return_value = None
        self.assertIn("unconfirmed_schedule", self.run_once())
        self.slot.return_value = 3000
        self.assertIn("observing", self.run_once())
        self.restart.assert_not_called()

    def test_takeover_or_reconnect_at_final_check(self):
        self.run_once()
        self.idle.side_effect = [TARGET, "user_control"]
        self.assertIn("notice", self.run_once())
        self.idle.side_effect = None
        self.probe.side_effect = [DOWN, DOWN, DOWN, READY]
        self.run_once()
        self.assertIn("reconnected", self.run_once())
        self.assertFalse(w.load(self.store)["attempts"])
        self.restart.assert_not_called()

    def test_interrupted_recovery_and_duplicate_receipt(self):
        os.environ["AGENT_AUTOLOOP_RUN"] = "101"
        self.run_once()
        os.environ["AGENT_AUTOLOOP_RUN"] = "102"
        self.restart.side_effect = KeyboardInterrupt
        with self.assertRaises(KeyboardInterrupt):
            self.run_once()
        receipt = self.run_once()
        self.assertIn("interrupted", receipt)
        self.assertEqual(self.run_once(), receipt)
        os.environ["AGENT_AUTOLOOP_RUN"] = "103"
        self.assertNotIn("notice", self.run_once())
        self.probe.return_value = ("ready", "other", "unchecked")
        self.run_once("--clear-circuit", 78)
        self.assertTrue(w.load(self.store)["circuit"])
        self.restart.assert_called_once()

    def test_rolling_window_and_cooldown(self):
        self.run_once()
        self.run_once()
        self.now.return_value = 11799
        self.run_once()
        self.assertIn("30 分钟冷却", self.run_once())
        self.assertEqual(w.load(self.store)["last"]["result"], "cooldown")
        self.now.return_value = 11800
        self.run_once()
        self.now.return_value = 13599
        self.run_once()
        self.assertIn("1 小时内", self.run_once())
        self.assertEqual(w.load(self.store)["last"]["result"], "rate_limit")
        self.assertEqual(self.restart.call_count, 2)
        self.now.return_value = 13600
        self.run_once()
        self.assertEqual(w.load(self.store)["attempts"], [11800, 13600])

    def test_failure_circuit_and_notice(self):
        self.restart.side_effect = OSError("sensitive diagnostic")
        self.run_once()
        out = self.run_once()
        self.assertNotIn("sensitive", out + (self.store.root / w.STATE).read_text())
        receipt = json.loads(out.split("agent-autoloop\n")[1].splitlines()[0])
        self.assertEqual(list(receipt), ["notice"])
        self.assertTrue(receipt["notice"][0]["fyi"])
        self.assertNotIn("notice", self.run_once())
        self.probe.return_value = READY
        self.assertNotIn("notice", self.run_once())
        self.assertTrue(w.load(self.store)["circuit"])
        self.run_once("--clear-circuit")
        self.assertFalse(w.load(self.store)["circuit"])
        self.assertEqual(w.load(self.store)["attempts"], [10000])
        self.restart.assert_called_once()

    def test_corrupt_ledger_preserved_and_bounded_journal(self):
        s = w.load(self.store)
        with redirect_stdout(io.StringIO()):
            for i in range(90):
                w.record(self.store, s, str(i))
        self.assertEqual(len(w.load(self.store)["events"]), 64)
        self.store.write(w.STATE, {})
        self.assertIn("notice", self.run_once())
        self.assertNotIn("notice", self.run_once())
        self.assertEqual(self.store.read(w.STATE), {})
        self.restart.assert_not_called()


class Boundaries(unittest.TestCase):
    def test_only_fresh_single_scheduled_context_qualifies(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(w.time, "time", return_value=1210), patch.dict(os.environ):
            path = Path(tmp) / "context"
            os.environ.update(AGENT_AUTOLOOP_RUN="10", AGENT_AUTOLOOP_CONTEXT=str(path))
            event = dict(source="schedule", type="schedule.tick", id="lookup-bridge-watchdog@1970-01-01T00:20:00.000Z")
            path.write_text(json.dumps({"events": [event]}))
            self.assertEqual(w.scheduled_slot(), 1200)
            for events in ([], [event, event], [dict(event, type="run.manual")],
                           [dict(event, id=event["id"].replace("20:", "10:"))],
                           [dict(event, id="other@1970-01-01T00:20:00Z")]):
                path.write_text(json.dumps({"events": events}))
                self.assertIsNone(w.scheduled_slot())

    def test_ego_cli_holds_usage_until_exit(self):
        with tempfile.TemporaryDirectory() as tmp:
            binary = Path(tmp) / "fixture"
            binary.write_text("#!" + sys.executable + """
import fcntl, os, pathlib, sys
assert sys.argv[1:] == ["nodejs"]
with (pathlib.Path.home()/".local/state/lookup/upstream/usage.lock").open("rb") as lock:
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        print("locked")
""")
            binary.chmod(0o700)
            cmd = [sys.executable, "-B", ROOT / "scripts/upstream.py", "ego-use", binary]
            for _ in range(2):
                self.assertEqual(subprocess.check_output(cmd, env=dict(HOME=tmp), timeout=5), b"locked\n")

    def test_unwritable_state_uses_hub_deduplication(self):
        with tempfile.TemporaryDirectory() as tmp:
            (Path(tmp) / "lookup").write_text("conflict")
            out = subprocess.check_output([sys.executable, "-B", ROOT / "scripts/bridge_watchdog.py", "--run"],
                                          env=dict(HOME=tmp, XDG_STATE_HOME=tmp), timeout=5, text=True)
            notice, = json.loads(out.split("agent-autoloop\n")[1].splitlines()[0])["notice"]
            self.assertEqual(notice["key"], "lookup-bridge-storage")
            self.assertFalse(notice["fyi"])

    def test_passive_report(self):
        report = dict(ok=True, daemonVersion="2.0.3", contextId="fixture", profileRequired=False,
                      extensionConnected=False, profileDisconnected=True, profiles=[], sessionLeases=[],
                      siteSlots=[], pending=0)
        def inspect(**kwargs):
            return status.classify({**report, **kwargs}, "fixture", "2.0.3")
        self.assertEqual(inspect(), (w.DOWN, "idle"))
        for change in [dict(pending=1), dict(sessionLeases=[{}]), dict(siteSlots=[dict(runId=None, waiting=1)])]:
            self.assertEqual(inspect(**change), (w.DOWN, "busy"))
        self.assertEqual(inspect(profiles=[dict(contextId="other", extensionConnected=True)]), (w.DOWN, "busy"))
        profile = dict(contextId="fixture", extensionConnected=True)
        for change in [dict(ok=False), dict(pending=False), dict(profileRequired=True),
                       dict(contextId="other"), dict(daemonVersion="2.0.2"), dict(profiles=[profile]),
                       dict(siteSlots=[{}]), dict(profileDisconnected=None)]:
            self.assertEqual(inspect(**change)[1], "unknown")
        self.assertEqual(inspect(profiles=[profile], extensionConnected=True, profileDisconnected=False)[0], "ready")

    def test_taskspace_and_foreground_guard(self):
        with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ, XDG_STATE_HOME=tmp):
            app = Path(tmp).resolve() / "fixture.app"
            binary = app / "Helpers/ego-browser"
            exe = app / "Contents/MacOS/ego lite"
            for path in (binary, exe):
                path.parent.mkdir(parents=True)
                path.touch()
            identity = (app, binary, 42)
            with patch.object(w, "installation", return_value=identity), patch.object(w, "application") as active, patch.object(w, "output") as output:
                active.return_value = "foreground"
                self.assertEqual(w.idle(), "foreground")
                output.assert_not_called()
                active.return_value = "42"
                for owner, reason in [("agent", "busy"), ("user", "user_control"),
                                      ("agentDelegatedToUser", "user_control"), ("unknown", "busy")]:
                    output.side_effect = [str(exe), str(exe), json.dumps(dict(mode="diagnostic", spaces=[dict(ownership=owner)]))]
                    self.assertEqual(w.idle(), reason)
                output.side_effect = [str(exe), str(exe), '{"mode":"diagnostic","spaces":[]}']
                self.assertEqual(w.idle(), (app, "42", identity))
                output.side_effect = [str(exe), str(exe), json.dumps(dict(mode="diagnostic", spaces=[dict(id=0, name="", ownership="user", defaultBlank=True)]))]
                self.assertEqual(w.idle(), (app, "42", identity))
                output.side_effect = [str(exe), str(exe), json.dumps(dict(mode="diagnostic", spaces=[dict(id=0, name="", ownership="user", defaultBlank=False)]))]
                self.assertEqual(w.idle(), "user_control")
                active.return_value = "absent"
                output.side_effect = ["other\n"]
                self.assertEqual(w.idle(), (app, None, identity))
                output.side_effect = [str(exe)]
                self.assertEqual(w.idle(), "unknown")
                output.side_effect = ["ego-browser\n"]
                self.assertEqual(w.idle(), "busy")
                job = Path(tmp) / "lookup/ego-opencli/job-1"
                job.mkdir(parents=True)
                (job / "lease.json").write_text(json.dumps({"state": "user_control"}))
                output.side_effect = ["other\n"]
                self.assertEqual(w.idle(), "user_control")

    def test_graceful_only_and_verify_same_binding(self):
        with patch.object(w, "installation", return_value=IDENTITY) as installed, patch.object(w, "application") as app, patch.object(w, "output") as out, patch.object(w, "probe") as probe, patch.object(w.time, "sleep"):
            installed.side_effect = [IDENTITY, None]
            app.side_effect = ["requested", "absent"]
            probe.return_value = DOWN
            self.assertFalse(w.restart(TARGET, "bound"))
            out.assert_not_called()
            installed.side_effect = None
            app.side_effect = ["refused"]
            self.assertFalse(w.restart(TARGET, "bound"))
            app.side_effect = ["requested"] + ["42"] * 20
            self.assertFalse(w.restart(TARGET, "bound"))
            out.assert_not_called()
            app.side_effect = ["requested", "absent", "absent", "hidden"]
            probe.side_effect = [DOWN, READY]
            self.assertTrue(w.restart(TARGET, "bound"))
            out.assert_called_once_with(["/usr/bin/open", "-g", "-j", str(TARGET[0])], timeout=10)
            self.assertEqual(app.call_args_list[-1].args, (TARGET[0], "hide"))

    def test_absent_launch_skips_terminate_and_hides_best_effort(self):
        absent_target = (TARGET[0], None, IDENTITY)
        with patch.object(w, "installation", return_value=IDENTITY), patch.object(w, "application") as app, patch.object(w, "output") as out, patch.object(w, "probe") as probe, patch.object(w.time, "sleep"):
            app.side_effect = ["absent", "hidden"]
            probe.side_effect = [DOWN, READY]
            self.assertTrue(w.restart(absent_target, "bound"))
            out.assert_called_once_with(["/usr/bin/open", "-g", "-j", str(TARGET[0])], timeout=10)
            self.assertEqual([call.args for call in app.call_args_list],
                             [(TARGET[0],), (TARGET[0], "hide")])
            out.reset_mock()
            app.reset_mock()
            # If the app appeared before launch, refuse to start a second instance.
            app.side_effect = ["42"]
            probe.side_effect = [DOWN]
            self.assertFalse(w.restart(absent_target, "bound"))
            out.assert_not_called()
            # Hide errors after launch must not mark an already-ready Bridge as failed.
            app.side_effect = ["absent", OSError("hide unavailable"), OSError("hide unavailable")]
            probe.side_effect = [DOWN, READY]
            self.assertTrue(w.restart(absent_target, "bound"))
            out.assert_called_once_with(["/usr/bin/open", "-g", "-j", str(TARGET[0])], timeout=10)

    def test_receipt_uses_specific_messages_for_known_reasons(self):
        self.assertIn("共享 daemon", w.receipt("status_unavailable"))
        self.assertIn("发生变化", w.receipt("changed"))
        self.assertIn("无法确认原绑定的连接或安全空闲状态", w.receipt("unknown"))

    def test_actual_command_clean_home_invalid_binding_deduplicates(self):
        fragment = json.loads((ROOT / "config/autoloop.json").read_text())
        name = "lookup-bridge-watchdog"
        agent = fragment["agents"][name]
        self.assertEqual((agent["worker"], agent["use"]), ("local-business", "command"))
        self.assertNotIn("model", agent)
        rule, = fragment["rules"]
        self.assertEqual((rule["to"],rule["tell"],rule["channels"],rule["when"]),
                         (name,"needed",["feishu"],{"cron": "*/10 * * * *"}))
        with tempfile.TemporaryDirectory() as tmp:
            for i in range(2):
                env = dict(HOME=tmp, PATH="/usr/bin:/bin", AGENT_AUTOLOOP_RUN=str(i+1))
                result = subprocess.run([sys.executable, *agent["command"][1:]], cwd=ROOT, env=env,
                                        capture_output=True, text=True, check=True)
                self.assertTrue(result.stdout)
                self.assertEqual("notice" in result.stdout, i == 0)
                self.assertNotIn(tmp, result.stdout)
                self.assertFalse(result.stderr)
