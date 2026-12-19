"""Offline tests for agent-cast three-tier access modes (read / write / full)."""

from __future__ import annotations

import importlib.util
import io
import json
import os
import subprocess
import tempfile
import unittest
from unittest import mock


CAST_PATH = os.path.realpath(os.path.join(os.path.dirname(__file__), "..", "cast.py"))
SPEC = importlib.util.spec_from_file_location("agent_cast_mod", CAST_PATH)
assert SPEC and SPEC.loader
cast = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(cast)


class AccessModeTests(unittest.TestCase):
    def test_builtin_exec_scene_parses_as_full(self) -> None:
        scene = cast.scene_of("exec")
        self.assertEqual(scene["access"], "full")
        self.assertTrue(scene["write"])
        policy = cast.access_policy(scene)
        self.assertIn("已放开沙箱", policy)
        self.assertIn("跨目录", policy)
        self.assertIn("不再转交给别的助手", policy)

    def test_parse_scene_rejects_invalid_access(self) -> None:
        bad = "---\nname: bad\nwhen: test\naccess: root\n---\nbody\n"
        with self.assertRaises(cast.Fail) as ctx:
            cast.parse_scene_text("bad", bad)
        self.assertIn("read、write 或 full", str(ctx.exception))

    def test_access_policy_distinguishes_three_tiers(self) -> None:
        work = cast.scene_of("work")
        review = cast.scene_of("review")
        full = cast.scene_of("exec")
        self.assertEqual(work["access"], "write")
        self.assertEqual(review["access"], "read")
        self.assertIn("仅可修改当前项目目录内的文件", cast.access_policy(work))
        self.assertIn("只看不改", cast.access_policy(review))
        self.assertIn("已放开沙箱", cast.access_policy(full))

    def test_call_codex_switches_sandbox_mode_by_access(self) -> None:
        member = {"cmd": ["fake-codex"], "kind": "codex"}

        for access, expected_sandbox in (
            ("read", "workspace-write"),
            ("write", "workspace-write"),
            ("full", "danger-full-access"),
        ):
            captured: dict[str, object] = {}

            def fake_run(args, cwd, env, stdin_data, stderr, timeout):  # type: ignore[no-untyped-def]
                captured["args"] = args
                captured["env"] = env
                stderr.write(f"sandbox: {expected_sandbox}\nsession id: sess-1\n")
                out_idx = args.index("-o") + 1
                with open(args[out_idx], "w", encoding="utf-8") as fh:
                    fh.write("ok")
                return 0, ""

            with mock.patch.object(cast, "_run_subprocess", side_effect=fake_run):
                log = io.StringIO()
                res = cast.call_codex(member, "", "", "/tmp", "hi", access, None, log, 1e12)

            self.assertEqual(res["answer"], "ok")
            self.assertEqual(res["problems"], [])
            args = captured["args"]
            assert isinstance(args, list)
            self.assertIn(f'sandbox_mode="{expected_sandbox}"', args)
            env = captured["env"]
            assert isinstance(env, dict)
            self.assertEqual(env.get(cast.MARK), "1")

    def test_call_claude_switches_permission_mode_by_access(self) -> None:
        member = {"cmd": ["fake-claude"], "kind": "claude"}

        with mock.patch.object(cast.os, "name", "posix"):
            # write keeps sandbox enabled + acceptEdits
            captured_write: dict[str, object] = {}

            def fake_write(args, cwd, env, stdin_data, stderr, timeout):  # type: ignore[no-untyped-def]
                captured_write["args"] = args
                return 0, json.dumps({"result": "ok", "session_id": "s1"})

            with mock.patch.object(cast, "_run_subprocess", side_effect=fake_write):
                cast.call_claude(member, "", "", "/tmp", "hi", "write", None, io.StringIO(), 1e12)
            w_args = captured_write["args"]
            assert isinstance(w_args, list)
            self.assertIn("acceptEdits", w_args)
            self.assertIn("--settings", w_args)

            # full uses bypassPermissions and drops sandbox settings
            captured_full: dict[str, object] = {}

            def fake_full(args, cwd, env, stdin_data, stderr, timeout):  # type: ignore[no-untyped-def]
                captured_full["args"] = args
                return 0, json.dumps({"result": "ok", "session_id": "s2"})

            with mock.patch.object(cast, "_run_subprocess", side_effect=fake_full):
                cast.call_claude(member, "", "", "/tmp", "hi", "full", None, io.StringIO(), 1e12)
            f_args = captured_full["args"]
            assert isinstance(f_args, list)
            self.assertIn("bypassPermissions", f_args)
            self.assertNotIn("--settings", f_args)

    def test_run_dirty_repo_blocks_work_but_allows_exec(self) -> None:
        with tempfile.TemporaryDirectory(prefix="cast-unit-") as tmp:
            repo = os.path.join(tmp, "repo")
            os.makedirs(repo)
            subprocess.run(["git", "init", "-q"], cwd=repo, check=True)
            subprocess.run(["git", "config", "user.email", "test@example.com"], cwd=repo, check=True)
            subprocess.run(["git", "config", "user.name", "Test"], cwd=repo, check=True)
            tracked = os.path.join(repo, "a.txt")
            with open(tracked, "w", encoding="utf-8") as fh:
                fh.write("v1\n")
            subprocess.run(["git", "add", "a.txt"], cwd=repo, check=True)
            subprocess.run(["git", "commit", "-q", "-m", "init"], cwd=repo, check=True)
            # Make working tree dirty
            with open(tracked, "w", encoding="utf-8") as fh:
                fh.write("v2-dirty\n")

            cfg_path = os.path.join(tmp, "config.json")
            state_dir = os.path.join(tmp, "state")
            os.makedirs(state_dir)
            cfg = {
                "members": {
                    "mockgpt": {"kind": "codex", "cmd": ["fake-codex"], "label": "Mock", "short": "Mock"},
                },
                "tested": {"mockgpt": {"at": "2026-12-19", "answers": True, "writes": True}},
                "scenes": {},
            }
            with open(cfg_path, "w", encoding="utf-8") as fh:
                json.dump(cfg, fh)

            with (
                mock.patch.object(cast, "CONFIG", cfg_path),
                mock.patch.object(cast, "state_path", return_value=os.path.join(state_dir, "state.json")),
                mock.patch.object(cast, "lock_path", return_value=os.path.join(state_dir, "lock")),
            ):
                # work scene must reject dirty repo without --allow-dirty
                with self.assertRaises(cast.Fail) as ctx:
                    cast.run(["work", repo, "do task", "--to", "mockgpt", "--me", "other"])
                self.assertIn("存在未提交改动", str(ctx.exception))
                self.assertIn("exec 场景", str(ctx.exception))

                # exec scene allows dirty repo and passes access="full"
                seen_access: list[str] = []

                def fake_call(config, name, scene, folder, prompt, access, resume, log, once=None, limit_override=None):
                    seen_access.append(access)
                    return {"answer": "done", "session": "s-full", "problems": []}

                with mock.patch.object(cast, "call", side_effect=fake_call):
                    cast.run(["exec", repo, "do task", "--to", "mockgpt", "--me", "other"])
                self.assertEqual(seen_access, ["full"])


if __name__ == "__main__":
    unittest.main()
