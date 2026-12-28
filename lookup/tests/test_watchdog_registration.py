"""Exercise the installed registrar, rules parser and command receipt reader offline."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
SOURCE = Path.home() / ".local/share/chezmoi"
APP = Path.home() / ".agent-autoloop/app"


@unittest.skipUnless((SOURCE / "bin/restore").is_file() and (APP / "worker/contract.ts").is_file(),
                     "requires the managed Autoloop installation")
class Registration(unittest.TestCase):
    def test_isolated_business_command(self):
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp).resolve()
            cwd = home / "projects/skills/lookup"
            base = home / ".agent-autoloop"
            (base / "projects").mkdir(parents=True)
            (base / "app").symlink_to(APP)
            if (APP.parent / "installation.json").exists():
                record = json.loads((APP.parent / "installation.json").read_text())
                (base / "installation.json").write_text(json.dumps(
                    {key: record[key] for key in ("schema", "source", "commit", "checks")}))
            source = home / ".local/share/chezmoi"
            source.parent.mkdir(parents=True)
            source.symlink_to(SOURCE)
            for name in ("config/autoloop.json", "scripts/watchdog_registration.py",
                         "scripts/bridge_watchdog.py", "scripts/bridge_status.py",
                         "scripts/opencli-health.sh", "scripts/opencli-profile.mjs",
                         "scripts/upstream.py", "scripts/customization.py", "scripts/adapters.py",
                         "scripts/self_update.py", "scripts/owned_process.py"):
                (cwd / name).parent.mkdir(parents=True, exist_ok=True)
                shutil.copy(ROOT / name, cwd / name)
            rules = dict(sources={}, channels={"feishu": {"name": "fixture", "answerers": ["owner"]}},
                         agents={"other": dict(name="fixture", worker="local-business", use="command",
                                               command=["true"])},
                         rules=[dict(name="other", to="other", when={"cron": "0 9 * * *"}, cwd="~/")],
                         elsewhere=[], timezone="Asia/Shanghai")
            for file in ["base-rules.json", "rules.json"]:
                (base / file).write_text(json.dumps(rules))
            config = home / ".config/lookup"
            config.mkdir(parents=True)
            (config / "opencli-binding.json").write_text(json.dumps(
                dict(browser="ego-lite", version=1, context_id="fixture")))
            binary = home / "pkg/dist/src/main.js"
            binary.parent.mkdir(parents=True)
            binary.write_text("#!/bin/sh\nexit 99\n")
            binary.chmod(0o700)
            (home / "pkg/package.json").write_text('{"name":"@jackwener/opencli","version":"2.9.1"}')
            (home / ".local/bin").mkdir()
            (home / ".local/bin/opencli").symlink_to(binary)
            # Only replace HTTP transport. Refuse anything except the one pinned GET.
            (home / "sitecustomize.py").write_text("""
import http.client, os, json, time
if "FIXTURE_TIME" in os.environ:
    time.time = lambda: float(os.environ["FIXTURE_TIME"])
class Fake:
    status = 200
    def __init__(self, host, port, timeout):
        assert (host, port) == ("127.0.0.1", 19825)
    def request(self, method, path, headers):
        assert (method, path) == ("GET", "/status?contextId=fixture")
        assert headers == {"X-OpenCLI":"1"}
    def getresponse(self): return self
    def close(self): pass
    def read(self, size):
        ready = os.environ.get("FIXTURE") != "busy"
        return json.dumps(dict(ok=True, daemonVersion="2.9.1", contextId="fixture",
            extensionConnected=ready, profileRequired=False, profileDisconnected=not ready,
            profiles=[dict(contextId="fixture",extensionConnected=True)] if ready else [],
            sessionLeases=[],siteSlots=[],pending=1)).encode()
http.client.HTTPConnection = Fake
""")
            env = dict(HOME=str(home), PATH="/opt/homebrew/bin:/usr/bin:/bin", PYTHONPATH=str(home))
            def manage(action, rc=0):
                res = subprocess.run([sys.executable, "-B", "scripts/watchdog_registration.py", action],
                                     env=env, cwd=cwd, capture_output=True, text=True, timeout=20)
                self.assertEqual(res.returncode, rc, (res.stdout, res.stderr))
                return res.stdout
            live = base / "rules.json"
            live.write_text(json.dumps({**rules, "timezone": "UTC"}))
            self.assertIn("UTC", live.read_text())
            manage("install", 1)
            self.assertEqual(json.loads(live.read_text())["timezone"], "UTC")
            live.write_text(json.dumps(rules))
            self.assertIn("*/10", manage("check"))
            pending = base / "registration-pending.json"
            pending.write_text("{}")
            manage("install", 1)
            self.assertEqual(json.loads(live.read_text()), rules)
            pending.unlink()
            manage("install")
            installed = live.stat().st_ino
            manage("install")
            self.assertEqual(live.stat().st_ino, installed)
            combined = json.loads(live.read_text())
            self.assertEqual(len(combined["rules"]), 2)
            self.assertEqual(combined["rules"][0], rules["rules"][0])
            agent = combined["agents"]["lookup-bridge-watchdog"]
            parser = """
import command from './plugins/command/agent.ts'
import {readMessage, resultFrom} from './worker/contract.ts'
import {readFileSync} from 'node:fs'
const read = command.read(readFileSync(0,'utf8'),0,'')
console.log(JSON.stringify(resultFrom(readMessage(read.text),{})))
"""
            for run, health, alert in [(1,"ready",False),(2,"busy",False),(3,"busy",True),(4,"busy",False)]:
                from datetime import datetime, timezone
                stamp = datetime.fromtimestamp(run * 600, timezone.utc).isoformat().replace("+00:00", "Z")
                context = home / "context.json"
                context.write_text(json.dumps({"events": [dict(type="schedule.tick", source="schedule",
                    id="lookup-bridge-watchdog@" + stamp)]}))
                res = subprocess.run(agent["command"], cwd=cwd, check=True, text=True, capture_output=True,
                                     env=dict(env, AGENT_AUTOLOOP_RUN=str(run), FIXTURE=health,
                                              AGENT_AUTOLOOP_CONTEXT=str(context), FIXTURE_TIME=str(run * 600)), timeout=15)
                self.assertEqual(res.stderr, "")
                parsed = subprocess.check_output(["node", "--input-type=module", "-e", parser],
                                                 cwd=APP, env=env, input=res.stdout, text=True)
                result = json.loads(parsed)
                self.assertNotIn("problem", result)
                self.assertEqual(result["result"]["outcome"], "done")
                self.assertEqual(bool(result["result"].get("notice")), alert)
                if health == "ready":
                    self.assertIn("ready", result["result"]["summary"])
                if alert:
                    self.assertTrue(result["result"]["notice"][0]["fyi"])
            manage("uninstall")
            uninstalled = live.stat().st_ino
            manage("uninstall")
            self.assertEqual(live.stat().st_ino, uninstalled)
            self.assertEqual(json.loads(live.read_text()), rules)
            self.assertEqual(json.loads((base / "projects/lookup-bridge-watchdog.json").read_text()), {"rules":[]})
