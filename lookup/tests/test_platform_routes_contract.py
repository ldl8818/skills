"""The MCP must not fall behind the local Skill: every action the Skill relies on is exposed or excluded with a reason."""
import importlib.util
import json
import os
from pathlib import Path
import re
import sys
import tempfile
import unittest

LOOKUP = Path(__file__).parents[1]
sys.path.insert(0, str(LOOKUP / "scripts"))
import lookup_mcp
import platform_routes as R


class PlatformRoutesContract(unittest.TestCase):
    def test_skill_ledger_actions_are_exposed_or_excluded(self):
        ledger = json.loads((LOOKUP / "references/providers.json").read_text(encoding="utf-8"))
        for action in ledger["actions"].values():
            for provider in action["providers"]:
                if provider["type"] == "opencli":
                    site, name = provider["command"].split("/")
                    self.assertTrue((site, name) in R.ALLOWED or name in R.LOCAL_ONLY.get(site, {}), provider["command"])

    def test_private_and_file_writing_actions_stay_out(self):
        for site, name in R.ALLOWED:
            self.assertNotRegex(name, r"download|history|bookmark|notification|whoami|saved|inbox|chat|draft|timeline$")

    def test_mcp_derives_from_the_table(self):
        caps = lookup_mcp.get_capabilities()
        self.assertEqual(caps["platform_search"], list(R.SEARCH))
        self.assertEqual(caps["user_posts"], list(R.USER_POSTS))
        for name in R.SEARCH:
            self.assertIn(f"{name}: ", lookup_mcp.search_platform.__doc__)
        source = (LOOKUP / "scripts/lookup_mcp.py").read_text(encoding="utf-8")
        self.assertIsNone(re.search(r"--(?:product|publish-time|note-type|upload)", source),
                          "CLI options belong in platform_routes.py")

    def test_installed_check_reports_each_kind_of_drift(self):
        action = R.SEARCH["hackernews"]
        names = [n for s, n in R.ALLOWED if s == "hackernews"]
        def registry():
            return [{"name": n, "access": "read", "command_options": [
                {"name": o, **({"choices": ["relevance", "date"]} if o == "sort" else {})}
                for a in R.ALLOWED.values() if a.key == ("hackernews", n) for o in R.used_options(a) | a.unused]} for n in names]
        self.assertEqual(R.check_site("hackernews", registry()), ([], []))
        search = names.index(action.name)
        def drift(change):
            commands = registry(); change(commands); return R.check_site("hackernews", commands)
        # Additions stay closed and are only reported; losing something in use is a problem.
        self.assertEqual(drift(lambda c: c.append({"name": "brand-new", "access": "read"})),
                         ([], ["hackernews/brand-new: new read action"]))
        self.assertEqual(drift(lambda c: c[search]["command_options"].append({"name": "since"})),
                         ([], ["hackernews/search: new option --since"]))
        for expected, change in {
                "no longer exists": lambda c: c[search].update(command_options=[]),
                "no longer read-only": lambda c: c[search].update(access="write"),
                "no longer accepts date": lambda c: next(
                    o for o in c[search]["command_options"] if o["name"] == "sort").update(choices=["relevance"])}.items():
            with self.subTest(expected=expected):
                self.assertIn(expected, " ".join(drift(change)[0]))


class LiveReload(unittest.TestCase):
    def test_running_server_picks_up_updates_and_survives_broken_files(self):
        spec = importlib.util.spec_from_file_location("lookup_mcp_entry", LOOKUP / "scripts/lookup-mcp.py")
        entry = importlib.util.module_from_spec(spec); spec.loader.exec_module(entry)
        ours = {n: sys.modules.pop(n) for n in ("lookup_mcp", "platform_routes") if n in sys.modules}
        path, bytecode = list(sys.path), sys.dont_write_bytecode
        sys.dont_write_bytecode = True
        try:
            with tempfile.TemporaryDirectory() as tmp:
                scripts = Path(tmp).resolve(); sys.path.insert(0, str(scripts))
                def write(name, text):
                    (scripts / name).write_text(text); os.utime(scripts / name, ns=(write.t, write.t)); write.t += 10 ** 9
                write.t = 10 ** 18
                write("platform_routes.py", "VALUE = 1\n")
                write("lookup_mcp.py", "import platform_routes\ndef build_server(): return platform_routes.VALUE\n")
                live = entry.LiveTools(scripts)
                self.assertEqual((live.refresh(), live.server), (False, 1))
                write("platform_routes.py", "VALUE = 2\n")
                self.assertEqual((live.refresh(), live.server), (True, 2))
                from unittest.mock import patch
                with patch.object(sys, "stderr"):
                    write("platform_routes.py", "VALUE = (\n")
                    self.assertEqual((live.refresh(), live.server), (False, 2))
                self.assertEqual(sys.modules["platform_routes"].VALUE, 2)
                write("platform_routes.py", "VALUE = 3\n")
                self.assertEqual((live.refresh(), live.server), (True, 3))
        finally:
            for name in ("lookup_mcp", "platform_routes"):
                sys.modules.pop(name, None)
            sys.modules.update(ours); sys.path[:] = path; sys.dont_write_bytecode = bytecode


if __name__ == "__main__":
    unittest.main()
