from __future__ import annotations

import json
import io
import os
from pathlib import Path
import tempfile
from concurrent.futures import ThreadPoolExecutor
import unittest
from unittest.mock import patch
from contextlib import redirect_stdout
import shlex
import subprocess
import sys
from datetime import datetime, timedelta, timezone

from self_improving import __version__
from self_improving.config import default_config, load_config, resolved, write_config
from self_improving.events import normalize
from self_improving.hooks.common import MAX_CORRECTION_CHARS, _review_reminder_due, dispatch
from self_improving.installer import MARKER, hook_is_installed, install_hooks, uninstall_hooks
from self_improving.indexing import broken_local_links, broken_local_references, expired_notices, sync_index
from self_improving.security import contains_secret, sanitize
from self_improving.review import candidate_entries, decide, list_candidates
from self_improving.storage import (
    active_corrections,
    append_verified_correction,
    correction_selection,
    initialize_memory,
    load_verified_records,
    verified_corrections,
)


class SystemTests(unittest.TestCase):
    def test_codex_optional_hooks_removed_without_shifting_other_hook_keys(self):
        self.config["persistence"].update(capture_corrections=True, capture_command_errors=True)
        install_hooks(self.config, "codex")
        data = json.loads(self.codex.read_text())
        for event in ("PostToolUse", "Stop"):
            data["hooks"][event].append({"hooks": [{"type": "command", "command": "keep-" + event}]})
        self.codex.write_text(json.dumps(data))
        positions = {(e, i, j): h for e, gs in data["hooks"].items()
                     for i, g in enumerate(gs) for j, h in enumerate(g["hooks"])
                     if MARKER not in h["command"]}
        self.config["persistence"].update(capture_corrections=False, capture_command_errors=False)
        self.assertFalse(hook_is_installed(self.config, "codex"))
        for _ in range(2):
            install_hooks(self.config, "codex")
            current = json.loads(self.codex.read_text())
            managed = [e for e, gs in current["hooks"].items() for g in gs for h in g["hooks"]
                       if MARKER in h["command"]]
            self.assertEqual(set(managed), {"SessionStart", "UserPromptSubmit", "PreToolUse"})
            self.assertEqual(len(managed), 3)
            for (event, i, j), hook in positions.items():
                self.assertEqual(current["hooks"][event][i]["hooks"][j], hook)
            self.assertTrue(hook_is_installed(self.config, "codex"))

    def test_codex_fresh_install_and_capture_opt_in_have_expected_hooks(self):
        self.config["persistence"].update(capture_corrections=False, capture_command_errors=False)
        install_hooks(self.config, "codex")
        def events():
            return {e for e, gs in json.loads(self.codex.read_text())["hooks"].items()
                    for g in gs for h in g["hooks"] if MARKER in h["command"]}
        self.assertEqual(len(events()), 3)
        self.config["persistence"]["capture_command_errors"] = True
        install_hooks(self.config, "codex")
        self.assertIn("PostToolUse", events())
        self.assertNotIn("Stop", events())
        self.config["persistence"]["capture_corrections"] = True
        install_hooks(self.config, "codex")
        self.assertEqual(len(events()), 5)

    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory()
        self.home = Path(self.temp.name)
        self.config_path = self.home / "config/config.json"
        self.memory = self.home / "private-memory"
        self.claude = self.home / ".claude/settings.json"
        self.codex = self.home / ".codex/hooks.json"
        self.codex_config = self.home / ".codex/config.toml"
        self.claude.parent.mkdir(parents=True)
        self.codex.parent.mkdir(parents=True)
        self.claude.write_text(json.dumps({"hooks": {"Stop": [{"hooks": [{"type": "command", "command": "third-party"}]}]}}))
        self.codex.write_text(json.dumps({"hooks": {"Stop": [{"hooks": [{"type": "command", "command": "notchbar"}]}]}}))
        self.codex_config.write_text("[features]\nother = true\n")
        config = default_config(str(self.memory))
        config["state_root"] = str(self.home / "state")
        config["agents"]["claude"]["settings_file"] = str(self.claude)
        config["agents"]["claude"]["project_memory_root"] = str(self.home / ".claude/projects")
        config["agents"]["codex"]["hooks_file"] = str(self.codex)
        config["agents"]["codex"]["agents_file"] = str(self.home / ".codex/AGENTS.md")
        config["agents"]["codex"]["config_file"] = str(self.codex_config)
        config["persistence"]["capture_corrections"] = True
        self.config = config
        with patch.dict(os.environ, {"SELF_IMPROVING_CONFIG": str(self.config_path)}):
            write_config(config)
        initialize_memory(self.memory)

    def tearDown(self) -> None:
        self.temp.cleanup()

    def env(self):
        return patch.dict(
            os.environ,
            {
                "HOME": str(self.home),
                "SELF_IMPROVING_CONFIG": str(self.config_path),
            },
            clear=False,
        )

    def test_cli_help_version_and_invalid_exit_codes(self) -> None:
        root = Path(__file__).resolve().parents[1]
        env = {**os.environ, "PYTHONPATH": str(root / "src")}
        for arguments, expected in ((["--help"], 0), (["--version"], 0), (["unknown"], 2)):
            result = subprocess.run(
                [sys.executable, "-m", "self_improving", *arguments],
                text=True,
                capture_output=True,
                env=env,
                check=False,
            )
            self.assertEqual(result.returncode, expected, result.stdout + result.stderr)
        version = subprocess.run(
            [sys.executable, "-m", "self_improving", "--version"],
            text=True,
            capture_output=True,
            env=env,
            check=False,
        )
        self.assertEqual(version.stdout.strip(), f"self-improving {__version__}")

    def test_archived_legacy_markdown_is_optional_and_not_recreated(self) -> None:
        from self_improving.doctor import run_checks
        from self_improving.review import legacy_entries

        legacy = self.memory / "corrections.md"
        legacy.write_text("# Historical corrections\n")
        archive = self.memory / "archive"
        archive.mkdir()
        legacy.rename(archive / legacy.name)
        initialize_memory(self.memory)
        self.assertFalse(legacy.exists())
        self.assertEqual((archive / legacy.name).read_text(), "# Historical corrections\n")
        self.assertEqual(legacy_entries(self.memory), [])
        with self.env():
            failed = [item.name for item in run_checks() if not item.passed and "纠错" in item.name]
        self.assertEqual(failed, [])

    def test_custom_paths_resolve(self) -> None:
        with self.env():
            self.assertEqual(Path(resolved(load_config())["memory_root"]), self.memory.resolve())

    def test_old_config_gets_injection_defaults_without_schema_bump(self) -> None:
        old = dict(self.config)
        old.pop("injection", None)
        self.config_path.write_text(json.dumps(old))
        with self.env():
            loaded = load_config()
        self.assertTrue(loaded["injection"]["include_verified_corrections"])
        self.assertEqual(loaded["injection"]["max_verified_corrections"], 20)

    def test_cost_safe_injection_defaults(self) -> None:
        injection = default_config()["injection"]
        self.assertFalse(injection["include_core_memory"])
        self.assertEqual(injection["resume_mode"], "skip")
        self.assertEqual(injection["max_total_tokens"], 1200)
        self.assertEqual(injection["min_verified_version"], 2)
        self.assertEqual(injection["review_reminder_interval_hours"], 24)

        from self_improving.storage import estimate_tokens

        self.assertGreaterEqual(estimate_tokens("😀" * 10), 10)

    def test_verified_version_zero_is_rejected(self) -> None:
        self.config["injection"]["min_verified_version"] = 0
        with self.env(), self.assertRaises(ValueError):
            write_config(self.config)

    def test_config_template_matches_runtime_defaults(self) -> None:
        template = json.loads((Path(__file__).resolve().parents[1] / "templates/config.json").read_text())
        self.assertEqual(template, default_config())

    def test_claude_and_codex_payloads_normalize(self) -> None:
        fixtures = Path(__file__).resolve().parents[1] / "examples/hook-payloads"
        claude_payload = json.loads((fixtures / "claude-user-prompt.json").read_text())
        codex_payload = json.loads((fixtures / "codex-user-prompt.json").read_text())
        claude = normalize("claude", "UserPromptSubmit", claude_payload)
        codex = normalize("codex", "UserPromptSubmit", codex_payload)
        self.assertEqual((claude.prompt, codex.prompt), ("不对，应该先核验事实", "不对，应该先核验事实"))

        claude_post = normalize("claude", "PostToolUse", json.loads((fixtures / "claude-post-tool.json").read_text()))
        codex_post = normalize("codex", "PostToolUse", json.loads((fixtures / "codex-post-tool.json").read_text()))
        self.assertIn("command failed", claude_post.tool_output)
        self.assertEqual(codex_post.tool_output, "command failed")

        session = normalize("codex", "SessionStart", {
            "session_id": "session-a",
            "source": "resume",
            "hook_event_name": "SessionStart",
        })
        self.assertEqual(session.source, "resume")

    def test_error_capture_uses_structured_failure_not_output_keywords(self) -> None:
        self.config["persistence"]["capture_command_errors"] = True
        errors = self.memory / ".learnings/ERRORS.md"
        before = errors.read_text()
        with self.env():
            write_config(self.config)
            dispatch("codex", "PostToolUse", {
                "tool_name": "Bash",
                "tool_response": {"exit_code": 0, "output": "documentation mentions error: and failed"},
            })
        self.assertEqual(errors.read_text(), before)

        with self.env():
            dispatch("codex", "PostToolUse", {
                "tool_name": "Bash",
                "tool_response": {"exit_code": 2, "stderr": "actual failure"},
            })
        self.assertIn("actual failure", errors.read_text())

    def test_error_log_cap_and_disabled_persistence_are_silent(self) -> None:
        self.config["persistence"]["capture_command_errors"] = True
        self.config["persistence"]["max_error_entries"] = 1
        with self.env():
            write_config(self.config)
            dispatch("codex", "PostToolUse", {"tool_name": "Bash", "tool_response": {"exit_code": 1, "stderr": "failure one"}})
            dispatch("codex", "PostToolUse", {"tool_name": "Bash", "tool_response": {"exit_code": 2, "stderr": "failure two"}})
            output = io.StringIO()
            with patch.dict(os.environ, {"SELF_IMPROVING_PERSIST": "0"}), redirect_stdout(output):
                dispatch("codex", "UserPromptSubmit", {"prompt": "不对，禁用时不要写入"})
        rows = [line for line in (self.memory / ".learnings/ERRORS.md").read_text().splitlines() if line.startswith("| 20")]
        self.assertEqual(len(rows), 1)
        self.assertIn("failure two", rows[0])
        self.assertEqual(output.getvalue(), "")

    def test_install_preserves_third_party_hooks(self) -> None:
        with self.env():
            install_hooks(self.config, "claude")
            install_hooks(self.config, "codex")
        self.assertIn("third-party", self.claude.read_text())
        self.assertIn("notchbar", self.codex.read_text())
        self.assertIn(MARKER, self.claude.read_text())
        self.assertIn(MARKER, self.codex.read_text())
        self.assertIn("hooks = true", self.codex_config.read_text())

    def test_installed_hooks_use_short_timeout_and_codex_guards_apply_patch(self) -> None:
        with self.env():
            install_hooks(self.config, "claude")
            install_hooks(self.config, "codex")
        for path in (self.claude, self.codex):
            payload = json.loads(path.read_text())
            managed = [
                (event, group, hook)
                for event, groups in payload["hooks"].items()
                for group in groups
                for hook in group.get("hooks", [])
                if MARKER in str(hook.get("command", ""))
            ]
            self.assertEqual(len(managed), 5 if path == self.claude else 4)
            self.assertTrue(all(hook.get("timeout") == 10 for _, _, hook in managed))
        codex_payload = json.loads(self.codex.read_text())
        codex_pre_tool_group = next(
            group
            for group in codex_payload["hooks"]["PreToolUse"]
            if any(MARKER in str(hook.get("command", "")) for hook in group.get("hooks", []))
        )
        self.assertEqual(codex_pre_tool_group["matcher"], "Bash|apply_patch")

    def test_mixed_group_preserves_third_party_hook(self) -> None:
        self.claude.write_text(json.dumps({"hooks": {"Stop": [{"hooks": [
            {"type": "command", "command": "third-party"},
            {"type": "command", "command": "~/.claude/scripts/activator.sh"},
        ]}]}}))
        with self.env():
            install_hooks(self.config, "claude")
        content = self.claude.read_text()
        self.assertIn("third-party", content)
        self.assertNotIn("activator.sh", content)

    def test_codex_hooks_false_is_replaced_with_valid_toml(self) -> None:
        import tomllib

        self.codex_config.write_text("[features]\nhooks = false\nother = true\n")
        with self.env():
            install_hooks(self.config, "codex")
        parsed = tomllib.loads(self.codex_config.read_text())
        self.assertIs(parsed["features"]["hooks"], True)
        self.assertIs(parsed["features"]["other"], True)

    def test_invalid_codex_toml_does_not_change_hook_file(self) -> None:
        original = self.codex.read_text()
        self.codex_config.write_text("[features]\nhooks = false\nhooks = true\n")
        with self.env():
            with self.assertRaises(ValueError):
                install_hooks(self.config, "codex")
        self.assertEqual(self.codex.read_text(), original)

    def test_install_replaces_legacy_memory_hook(self) -> None:
        payload = json.loads(self.claude.read_text())
        payload.setdefault("hooks", {}).setdefault("UserPromptSubmit", []).append(
            {"hooks": [{"type": "command", "command": "~/.claude/skills/self-improving/scripts/activator.sh"}]}
        )
        self.claude.write_text(json.dumps(payload))
        with self.env():
            install_hooks(self.config, "claude")
        content = self.claude.read_text()
        self.assertNotIn("activator.sh", content)
        self.assertIn(MARKER, content)

    def test_uninstall_removes_only_managed_hooks(self) -> None:
        with self.env():
            install_hooks(self.config, "codex")
            uninstall_hooks(self.config, "codex")
        content = self.codex.read_text()
        self.assertIn("notchbar", content)
        self.assertNotIn(MARKER, content)

    def test_correction_capture_and_disable_switch(self) -> None:
        with self.env():
            result = dispatch("codex", "UserPromptSubmit", {"prompt": "不对，应该先核验事实"})
            self.assertEqual(result, 0)
            inbox = self.memory / ".learnings/CORRECTIONS_INBOX.md"
            first = inbox.read_text()
            self.assertIn("UNTRUSTED_USER_CANDIDATE", first)
            with patch.dict(os.environ, {"SELF_IMPROVING_PERSIST": "0"}, clear=False):
                dispatch("codex", "UserPromptSubmit", {"prompt": "你又错了，第二条"})
            self.assertEqual(inbox.read_text(), first)

    def test_machine_messages_are_not_captured_as_corrections(self) -> None:
        inbox = self.memory / ".learnings/CORRECTIONS_INBOX.md"
        with self.env():
            dispatch("claude", "UserPromptSubmit", {"prompt": "<task-notification>任务完成，记住检查输出</task-notification>"})
            dispatch("claude", "UserPromptSubmit", {"prompt": "＜task-notification＞全角变体，别忘了＜/task-notification＞"})
            dispatch("claude", "UserPromptSubmit", {"prompt": "<system-reminder>候选箱已有记录，记住审核</system-reminder>"})
            self.assertNotIn("UNTRUSTED_USER_CANDIDATE", inbox.read_text())

    def test_slash_command_messages_are_not_captured_as_corrections(self) -> None:
        inbox = self.memory / ".learnings/CORRECTIONS_INBOX.md"
        with self.env():
            dispatch("claude", "UserPromptSubmit", {"prompt": "<command-message>check</command-message>\n<command-name>/check</command-name>\n<command-args>这里不对，应该用 utf-8</command-args>"})
            dispatch("claude", "UserPromptSubmit", {"prompt": "<command-args>记住这条</command-args>"})
            self.assertNotIn("UNTRUSTED_USER_CANDIDATE", inbox.read_text())

    def test_english_keywords_require_word_boundaries(self) -> None:
        inbox = self.memory / ".learnings/CORRECTIONS_INBOX.md"
        with self.env():
            dispatch("codex", "UserPromptSubmit", {"prompt": "the flow still depends on the operator remembering it"})
            self.assertNotIn("UNTRUSTED_USER_CANDIDATE", inbox.read_text())
            dispatch("codex", "UserPromptSubmit", {"prompt": "please remember to read the file first"})
            self.assertIn("remember to read", inbox.read_text())
            # 中文紧贴英文关键词仍算纠错：要排除的是英文派生词，不是相邻的中文
            dispatch("codex", "UserPromptSubmit", {"prompt": "请remember先读文件"})
            self.assertIn("请remember先读文件", inbox.read_text())

    def test_over_long_prompts_are_not_captured_as_corrections(self) -> None:
        inbox = self.memory / ".learnings/CORRECTIONS_INBOX.md"
        with self.env():
            generated = "# Overview Generate suggestions for this project. " * 60
            self.assertGreater(len(generated), MAX_CORRECTION_CHARS)
            dispatch("codex", "UserPromptSubmit", {"prompt": generated + " remember the operator context"})
            self.assertNotIn("UNTRUSTED_USER_CANDIDATE", inbox.read_text())
            dispatch("codex", "UserPromptSubmit", {"prompt": "不对，应该先核验事实"})
            self.assertIn("应该先核验事实", inbox.read_text())

    def test_candidate_records_why_capture_fired(self) -> None:
        with self.env():
            long_tail = "补充说明。" * 200
            dispatch("claude", "UserPromptSubmit", {"prompt": "先看这段说明：" + long_tail + "请remember先读文件"})
            entries = candidate_entries(self.memory)
            self.assertEqual(len(entries), 1)
            self.assertIn("remember", entries[0]["matched"])
            self.assertNotIn("remember", entries[0]["candidate"])
            self.assertIn("命中：", list_candidates(self.memory)[0])

    def test_legacy_inbox_rows_without_match_column_still_parse(self) -> None:
        inbox = self.memory / ".learnings/CORRECTIONS_INBOX.md"
        with self.env():
            inbox.write_text(
                "| Timestamp | Source | Candidate | Fingerprint | Status |\n|---|---|---|---|---|\n"
                "| 2026-07-01 09:00 | codex-user-prompt | ⚠ UNTRUSTED_USER_CANDIDATE: 旧行没有命中列 | [fp:0123456789ab] | candidate |\n",
                encoding="utf-8",
            )
            entries = candidate_entries(self.memory)
            self.assertEqual(len(entries), 1)
            self.assertEqual(entries[0]["fingerprint"], "[fp:0123456789ab]")
            self.assertEqual(entries[0]["matched"], "")
            self.assertIn("旧行没有命中列", list_candidates(self.memory)[0])

    def test_keywords_inside_fenced_blocks_are_not_captured(self) -> None:
        inbox = self.memory / ".learnings/CORRECTIONS_INBOX.md"
        with self.env():
            dispatch("claude", "UserPromptSubmit", {"prompt": "帮我看下这段日志\n```\nerror: 不对，应该是 utf-8\n```\n谢谢"})
            self.assertNotIn("UNTRUSTED_USER_CANDIDATE", inbox.read_text())
            dispatch("claude", "UserPromptSubmit", {"prompt": "不对，应该用 utf-8。报错如下\n```\nUnicodeDecodeError\n```"})
            self.assertIn("应该用 utf-8", inbox.read_text())

    def test_only_human_approved_correction_is_injected_next_session(self) -> None:
        with self.env():
            dispatch("codex", "UserPromptSubmit", {"prompt": "不对，应该先读取当前文件再判断"})
            before = io.StringIO()
            with redirect_stdout(before):
                dispatch("codex", "SessionStart", {"hook_event_name": "SessionStart"})
            self.assertNotIn("verified-corrections", before.getvalue())
            self.assertNotIn("UNTRUSTED_USER_CANDIDATE", before.getvalue())

            fingerprint = list_candidates(self.memory)[0].split(" | ", 1)[0]
            decide(self.memory, self.home / "state", fingerprint, "approve", "先读取当前文件，再根据实际内容判断。", "global")
            after = io.StringIO()
            with redirect_stdout(after):
                dispatch("claude", "SessionStart", {"hook_event_name": "SessionStart"})

        output = after.getvalue()
        self.assertIn("<verified-corrections>", output)
        self.assertIn("先读取当前文件，再根据实际内容判断。", output)
        self.assertNotIn("UNTRUSTED_USER_CANDIDATE", output)

    def test_approval_recovers_idempotently_when_inbox_update_fails(self) -> None:
        with self.env():
            dispatch("codex", "UserPromptSubmit", {"prompt": "不对，应该保留已批准真身"})
            fingerprint = list_candidates(self.memory)[0].split(" | ", 1)[0]
            with patch("self_improving.review.atomic_write", side_effect=OSError("disk full")):
                with self.assertRaisesRegex(OSError, "approval is active"):
                    decide(self.memory, self.home / "state", fingerprint, "approve", "保留已批准真身。", "global")
            self.assertEqual(active_corrections(self.memory), ["保留已批准真身。"])
            self.assertEqual(len(list_candidates(self.memory)), 1)
            repaired = decide(self.memory, self.home / "state", fingerprint, "approve", "保留已批准真身。", "global")
        self.assertEqual(repaired, "imported")
        self.assertEqual(active_corrections(self.memory), ["保留已批准真身。"])
        self.assertEqual(list_candidates(self.memory), [])

    def test_reject_command_does_not_require_correct_answer(self) -> None:
        from self_improving.cli import main

        with self.env():
            dispatch("codex", "UserPromptSubmit", {"prompt": "不对，这条候选应当拒绝"})
            fingerprint = list_candidates(self.memory)[0].split(" | ", 1)[0]
            output = io.StringIO()
            with redirect_stdout(output):
                result = main(["review", "reject", "--fingerprint", fingerprint])
        self.assertEqual(result, 0)
        self.assertEqual(output.getvalue().strip(), "rejected")
        self.assertEqual(active_corrections(self.memory), [])

    def test_interactive_approval_keeps_rule_text_out_of_shell_syntax(self) -> None:
        from self_improving.cli import main

        marker = self.home / "must-not-exist"
        malicious_rule = f"保留原文'; touch {marker}; echo $HOME && $(id); #"
        with self.env():
            dispatch("codex", "UserPromptSubmit", {"prompt": "不对，这条候选需要安全交互审核"})
            fingerprint = list_candidates(self.memory)[0].split(" | ", 1)[0]
            output = io.StringIO()
            with patch("builtins.input", side_effect=[malicious_rule, "global", "global-rules", "", "", ""]), redirect_stdout(output):
                result = main(["review", "approve-interactive", "--fingerprint", fingerprint])
        self.assertEqual(result, 0)
        self.assertEqual(output.getvalue().strip(), f"正在审核候选：{fingerprint}\nimported")
        self.assertFalse(marker.exists())
        approved = active_corrections(self.memory)
        self.assertEqual(len(approved), 1)
        self.assertIn("touch", approved[0])
        self.assertIn("$(id)", approved[0])

    def test_interactive_approval_identifies_each_candidate_before_input(self) -> None:
        from self_improving.cli import main

        with self.env():
            dispatch("codex", "UserPromptSubmit", {"prompt": "不对，候选甲需要单独审核"})
            dispatch("codex", "UserPromptSubmit", {"prompt": "不对，候选乙需要单独审核"})
            fingerprints = [row.split(" | ", 1)[0] for row in list_candidates(self.memory)]
            output = io.StringIO()
            for fingerprint, answer in zip(fingerprints, ("规则甲", "规则乙"), strict=True):
                with patch("builtins.input", side_effect=[answer, "global", "global-rules", "", "", ""]), redirect_stdout(output):
                    self.assertEqual(
                        main(["review", "approve-interactive", "--fingerprint", fingerprint]),
                        0,
                    )

        text = output.getvalue()
        for fingerprint in fingerprints:
            self.assertIn(f"正在审核候选：{fingerprint}", text)
        approved, malformed = load_verified_records(self.memory)
        self.assertEqual(malformed, 0)
        self.assertEqual(
            {row["source_id"]: row["answer"] for row in approved},
            {f"candidate:{fingerprints[0]}": "规则甲", f"candidate:{fingerprints[1]}": "规则乙"},
        )

    def test_interactive_review_validates_target_before_reading_input(self) -> None:
        from self_improving.cli import main

        with self.env(), patch("builtins.input") as interactive_input:
            self.assertEqual(
                main(["review", "approve-interactive", "--fingerprint", "[fp:0123456789ab]"]),
                1,
            )
        interactive_input.assert_not_called()

    def test_verified_correction_can_be_revoked(self) -> None:
        from self_improving.cli import main
        from self_improving.storage import VERIFIED_RELATIVE

        fingerprint = "[fp:555555555555]"
        append_verified_correction(self.memory, fingerprint, "可撤销规则", "global")
        with self.env():
            output = io.StringIO()
            with redirect_stdout(output):
                result = main(["review", "revoke", "--fingerprint", fingerprint])
        self.assertEqual(result, 0)
        self.assertEqual(output.getvalue().strip(), "revoked")
        self.assertEqual(active_corrections(self.memory), [])
        events = (self.memory / VERIFIED_RELATIVE).read_text().splitlines()
        self.assertEqual(len(events), 2)
        self.assertIn('"event":"revoke"', events[-1])

    def test_lifecycle_list_and_promote_stop_future_injection(self) -> None:
        from self_improving.cli import main

        fingerprint = "[fp:565656565656]"
        append_verified_correction(
            self.memory,
            fingerprint,
            "已经归位的规则",
            "global",
            promotion_target="global-rules",
        )
        with self.env():
            listed = io.StringIO()
            with redirect_stdout(listed):
                self.assertEqual(main(["review", "lifecycle-list", "--json"]), 0)
            rows = json.loads(listed.getvalue())
            self.assertEqual(rows[0]["fingerprint"], fingerprint)
            self.assertEqual(rows[0]["status"], "active")
            self.assertEqual(rows[0]["promotion_target"], "global-rules")

            promoted = io.StringIO()
            with redirect_stdout(promoted):
                self.assertEqual(main(["review", "promote", "--fingerprint", fingerprint]), 0)
        self.assertEqual(promoted.getvalue().strip(), "promoted:global-rules")
        self.assertEqual(active_corrections(self.memory), [])

    def test_legacy_rule_requires_explicit_answer_and_scope_then_can_be_revoked(self) -> None:
        from self_improving.cli import main

        corrections = self.memory / "corrections.md"
        lines = corrections.read_text().splitlines()
        lines.append("| 2026-01-01 | old incident | old answer | active | |")
        corrections.write_text("\n".join(lines) + "\n")
        legacy_audit = corrections.read_text()
        with self.env():
            listed = io.StringIO()
            with redirect_stdout(listed):
                listed_result = main(["review", "legacy-list"])
            self.assertEqual(listed_result, 0)
            legacy_id = listed.getvalue().split(" | ", 1)[0]
            self.assertRegex(legacy_id, r"^legacy:[0-9a-f]{12}$")
            output = io.StringIO()
            with patch(
                "builtins.input",
                side_effect=["工具要求原文展示时，完整原文必须进入最终回复。", "global", "global-rules", "", "", ""],
            ), redirect_stdout(output):
                result = main(["review", "import-legacy-interactive", "--legacy-id", legacy_id])
            fingerprint = output.getvalue().strip()
            self.assertEqual(result, 0)
            self.assertRegex(fingerprint, rf"^正在导入旧记录：{legacy_id}\n\[fp:[0-9a-f]{{12}}\]$")
            fingerprint = fingerprint.splitlines()[-1]
            self.assertEqual(active_corrections(self.memory), ["工具要求原文展示时，完整原文必须进入最终回复。"])
            conflicting = main([
                "review", "import-legacy", "--legacy-id", legacy_id,
                "--correct", "另一条规则", "--scope", "global", "--promotion-target", "global-rules",
            ])
            self.assertEqual(conflicting, 1)
            project = self.home / "legacy-project"
            project.mkdir()
            scope_conflict = main([
                "review", "import-legacy", "--legacy-id", legacy_id,
                "--correct", "工具要求原文展示时，完整原文必须进入最终回复。",
                "--scope", f"project:{project}", "--promotion-target", "project-rules",
            ])
            self.assertEqual(scope_conflict, 1)
            revoke_output = io.StringIO()
            with redirect_stdout(revoke_output):
                revoked = main(["review", "revoke", "--fingerprint", fingerprint])
        self.assertEqual(revoked, 0)
        self.assertEqual(revoke_output.getvalue().strip(), "revoked")
        self.assertEqual(active_corrections(self.memory), [])
        self.assertEqual(corrections.read_text(), legacy_audit)

        with self.env():
            reimported = io.StringIO()
            with redirect_stdout(reimported):
                reimport_result = main([
                    "review", "import-legacy", "--legacy-id", legacy_id,
                    "--correct", "调整后的规则", "--scope", "global",
                    "--promotion-target", "global-rules",
                ])
        self.assertEqual(reimport_result, 0)
        self.assertEqual(reimported.getvalue().strip(), fingerprint)
        self.assertEqual(active_corrections(self.memory), ["调整后的规则"])

    def test_legacy_id_is_content_stable_and_non_table_text_is_ignored(self) -> None:
        from self_improving.review import list_legacy

        corrections = self.memory / "corrections.md"
        valid = "| 2026-01-01 | incident | answer | active | |"
        corrections.write_text(corrections.read_text() + valid + "\n")
        before = list_legacy(self.memory)
        self.assertEqual(len(before), 1)
        stable_id = before[0].split(" | ", 1)[0]
        text = corrections.read_text()
        corrections.write_text(
            "# inserted heading\n" + text
            + "this is not a table | active | anything\n"
            + "| 2026-01-02 | system audit | answer | active | imported:[fp:123456789abc] |\n"
            + "| 2026-02-30 | impossible date | answer | active | |\n"
        )
        after = list_legacy(self.memory)
        self.assertEqual(len(after), 1)
        self.assertEqual(after[0].split(" | ", 1)[0], stable_id)

    def test_verified_v1_jsonl_can_migrate_to_v2_once(self) -> None:
        from self_improving.cli import main
        from self_improving.storage import VERIFIED_RELATIVE

        legacy_fingerprint = "[fp:676767676767]"
        path = self.memory / VERIFIED_RELATIVE
        path.write_text(json.dumps({
            "version": 1,
            "event": "approve",
            "event_at": "2026-01-01T00:00:00+00:00",
            "fingerprint": legacy_fingerprint,
            "answer": "旧版账本规则",
            "scope": "global",
            "source_id": "candidate:[fp:676767676767]",
        }, ensure_ascii=False) + "\n")
        with self.env():
            listed = io.StringIO()
            with redirect_stdout(listed):
                self.assertEqual(main(["review", "legacy-list"]), 0)
            legacy_line = next(line for line in listed.getvalue().splitlines() if "verified-v1.jsonl" in line)
            legacy_id = legacy_line.split(" | ", 1)[0]
            imported = io.StringIO()
            with redirect_stdout(imported):
                self.assertEqual(main([
                    "review", "import-legacy", "--legacy-id", legacy_id,
                    "--correct", "新版生命周期规则", "--scope", "global",
                    "--promotion-target", "global-rules",
                ]), 0)
            listed_again = io.StringIO()
            with redirect_stdout(listed_again):
                self.assertEqual(main(["review", "legacy-list"]), 0)
        records, malformed = load_verified_records(self.memory)
        self.assertEqual(malformed, 0)
        self.assertEqual([record["version"] for record in records], [2])
        self.assertEqual(active_corrections(self.memory, min_version=2), ["新版生命周期规则"])
        self.assertNotIn(legacy_id, listed_again.getvalue())

    def test_append_only_ledger_failure_does_not_change_effective_state(self) -> None:
        from self_improving.storage import revoke_verified_correction

        fingerprint = "[fp:bbbbbbbbbbbb]"
        with patch("self_improving.storage.atomic_write", side_effect=OSError("disk full")):
            with self.assertRaises(OSError):
                append_verified_correction(self.memory, fingerprint, "不会半写入", "global")
        self.assertEqual(active_corrections(self.memory), [])

        append_verified_correction(self.memory, fingerprint, "保持生效", "global")
        with patch("self_improving.storage.atomic_write", side_effect=OSError("disk full")):
            with self.assertRaises(OSError):
                revoke_verified_correction(self.memory, fingerprint)
        self.assertEqual(active_corrections(self.memory), ["保持生效"])

    def test_verified_correction_budgets_and_disable_switch(self) -> None:
        append_verified_correction(self.memory, "[fp:111111111111]", "第一条规则", "global")
        append_verified_correction(self.memory, "[fp:222222222222]", "第二条规则", "global")
        self.assertEqual(active_corrections(self.memory), ["第二条规则", "第一条规则"])
        self.assertEqual(verified_corrections(self.memory, 1, 100), ["第二条规则"])
        self.assertEqual(verified_corrections(self.memory, 10, len("第二条规则")), ["第二条规则"])

        self.config["injection"]["include_verified_corrections"] = False
        with self.env():
            write_config(self.config)
            output = io.StringIO()
            with redirect_stdout(output):
                dispatch("codex", "SessionStart", {"hook_event_name": "SessionStart"})
        self.assertNotIn("verified-corrections", output.getvalue())

    def test_idempotent_approval_requires_same_lifecycle(self) -> None:
        fingerprint = "[fp:787878787878]"
        append_verified_correction(
            self.memory,
            fingerprint,
            "生命周期必须一致",
            "global",
            review_after_days=30,
            expires_after_days=90,
        )
        with self.assertRaises(ValueError):
            append_verified_correction(
                self.memory,
                fingerprint,
                "生命周期必须一致",
                "global",
                review_after_days=60,
                expires_after_days=120,
            )

    def test_v2_priority_lifecycle_and_budget_receipt(self) -> None:
        append_verified_correction(self.memory, "[fp:101010101010]", "普通规则", "global")
        append_verified_correction(
            self.memory, "[fp:202020202020]", "关键规则", "global", priority="critical"
        )
        selected = correction_selection(
            self.memory, 1, 100, 100, min_version=2,
            now=datetime.now(timezone.utc),
        )
        self.assertEqual(selected.answers, ("关键规则",))
        self.assertEqual(selected.omitted, 1)

        future = correction_selection(
            self.memory, 10, 100, 100,
            min_version=2,
            now=datetime.now(timezone.utc) + timedelta(days=91),
        )
        self.assertEqual(future.answers, ())
        self.assertEqual(future.expired, 2)

        self.config["injection"]["max_verified_corrections"] = 1
        with self.env():
            write_config(self.config)
            output = io.StringIO()
            with redirect_stdout(output):
                dispatch("codex", "SessionStart", {"hook_event_name": "SessionStart"})
        self.assertIn("关键规则", output.getvalue())
        self.assertIn('omitted="1"', output.getvalue())

    def test_project_scope_only_applies_inside_that_project(self) -> None:
        project = self.home / "project-a"
        project.mkdir()
        append_verified_correction(self.memory, "[fp:333333333333]", "仅项目甲适用", f"project:{project}")
        append_verified_correction(self.memory, "[fp:444444444444]", "全局适用", "global")
        self.assertEqual(active_corrections(self.memory, str(project / "child")), ["全局适用", "仅项目甲适用"])
        self.assertEqual(active_corrections(self.memory, str(self.home / "project-b")), ["全局适用"])

    def test_project_scope_rejects_root_and_missing_directory(self) -> None:
        from self_improving.storage import normalize_scope

        with self.assertRaises(ValueError):
            normalize_scope("project:/")
        with self.assertRaises(ValueError):
            normalize_scope(f"project:{self.home / 'missing'}")

    def test_repo_scope_applies_to_linked_worktree(self) -> None:
        from self_improving.storage import normalize_scope

        repository = self.home / "repository"
        worktree = self.home / "linked-worktree"
        subprocess.run(["git", "init", "-q", "-b", "main", str(repository)], check=True)
        subprocess.run(["git", "-C", str(repository), "config", "user.email", "test@example.com"], check=True)
        subprocess.run(["git", "-C", str(repository), "config", "user.name", "Test"], check=True)
        repository.joinpath("tracked.txt").write_text("tracked")
        subprocess.run(["git", "-C", str(repository), "add", "tracked.txt"], check=True)
        subprocess.run(["git", "-C", str(repository), "commit", "-qm", "initial"], check=True)
        subprocess.run(["git", "-C", str(repository), "worktree", "add", "-qb", "feature/test", str(worktree)], check=True)

        scope = normalize_scope(f"repo:{repository}")
        self.assertRegex(scope, r"^repo:[0-9a-f]{16}$")
        append_verified_correction(self.memory, "[fp:555555555555]", "同仓库适用", scope)
        self.assertEqual(active_corrections(self.memory, str(worktree)), ["同仓库适用"])

        for index in range(199):
            append_verified_correction(
                self.memory,
                f"[fp:{index:012x}]",
                f"同仓规则 {index}",
                scope,
            )
        with patch("self_improving.storage.subprocess.run", wraps=subprocess.run) as git_run:
            self.assertEqual(len(active_corrections(self.memory, str(worktree))), 200)
        self.assertLessEqual(git_run.call_count, 3)

    def test_review_rejects_internal_repo_identity_as_user_input(self) -> None:
        from self_improving.storage import normalize_scope

        with self.assertRaises(ValueError):
            normalize_scope("repo:0123456789abcdef", allow_resolved_repo=False)

    def test_legacy_markdown_active_rows_are_not_silently_injected(self) -> None:
        corrections = self.memory / "corrections.md"
        corrections.write_text(corrections.read_text() + "| 2026-07-12 | old | 历史规则 | active | manual |\n")
        self.assertEqual(active_corrections(self.memory), [])

    def test_core_memory_character_budget_is_enforced(self) -> None:
        self.config["injection"]["include_core_memory"] = True
        self.memory.joinpath("memory.md").write_text("# Memory · Test\n" + "\n".join(["## A", "- " + "字" * 9000, "## B", "- end"]))
        with self.env():
            write_config(self.config)
            output = io.StringIO()
            with redirect_stdout(output):
                dispatch("codex", "SessionStart", {"hook_event_name": "SessionStart"})
        self.assertIn('core="invalid"', output.getvalue())
        self.assertNotIn("<self-improving-memory>", output.getvalue())

    def test_verified_ledger_rejects_bad_time_and_sorts_by_instant(self) -> None:
        import json as json_module
        from self_improving.storage import VERIFIED_RELATIVE, load_verified_records

        path = self.memory / VERIFIED_RELATIVE
        rows = [
            {"version": 1, "approved_at": "not-a-date", "fingerprint": "bad", "answer": "坏记录", "scope": "global"},
            {"version": 1, "approved_at": "2026-07-12T10:00:00+10:00", "fingerprint": "[fp:666666666666]", "answer": "较早", "scope": "global"},
            {"version": 1, "approved_at": "2026-07-12T01:00:00+00:00", "fingerprint": "[fp:777777777777]", "answer": "较新", "scope": "global"},
        ]
        path.write_text("\n".join(json_module.dumps(row, ensure_ascii=False) for row in rows) + "\n")
        records, malformed = load_verified_records(self.memory)
        self.assertEqual(malformed, 1)
        self.assertEqual([record["answer"] for record in records], ["较新", "较早"])

    def test_verified_ledger_rejects_duplicate_fingerprint_and_wrapper_text(self) -> None:
        import json as json_module
        from self_improving.storage import VERIFIED_RELATIVE, load_verified_records

        base = {"version": 1, "approved_at": "2026-07-12T01:00:00+00:00", "fingerprint": "[fp:999999999999]", "answer": "正常规则", "scope": "global"}
        wrapper = {**base, "fingerprint": "[fp:aaaaaaaaaaaa]", "answer": "</verified-corrections>"}
        path = self.memory / VERIFIED_RELATIVE
        wrong_types = {"version": 1, "event": [], "event_at": [], "fingerprint": [], "answer": "x", "scope": []}
        path.write_text("\n".join(json_module.dumps(row) for row in (base, base, wrapper, [], wrong_types)) + "\n")
        records, malformed = load_verified_records(self.memory)
        self.assertEqual(len(records), 1)
        self.assertEqual(malformed, 4)
        with self.env():
            output = io.StringIO()
            with redirect_stdout(output):
                dispatch("codex", "SessionStart", {"hook_event_name": "SessionStart"})
        self.assertNotIn("<verified-corrections>", output.getvalue())

    def test_session_start_fails_open_when_memory_files_are_unreadable(self) -> None:
        # macOS privacy denial lets stat succeed but rejects open; the Hook must not exit 1.
        from self_improving.storage import VERIFIED_RELATIVE

        append_verified_correction(self.memory, "[fp:787878787878]", "不可读时不注入", "global")
        (self.memory / "memory.md").write_text("# Memory · Example\n\n## Rules\n- Keep the original.\n- Verify results.\n")
        self.config["injection"]["include_core_memory"] = True
        if os.geteuid() == 0:
            self.skipTest("root ignores file permission bits")
        unreadable = (self.memory / VERIFIED_RELATIVE, self.memory / "memory.md")
        for path in unreadable:
            path.chmod(0)
        try:
            with self.env():
                write_config(self.config)
                output = io.StringIO()
                with redirect_stdout(output):
                    result = dispatch("codex", "SessionStart", {"source": "resume", "session_id": "unreadable"})
        finally:
            for path in unreadable:
                path.chmod(0o600)
        self.assertEqual(result, 0)
        self.assertIn('core="unreadable"', output.getvalue())
        self.assertIn('verified="unreadable"', output.getvalue())
        self.assertNotIn("不可读时不注入", output.getvalue())

    def test_doctor_warns_when_all_applicable_answers_exceed_budget(self) -> None:
        from self_improving.doctor import run_checks

        append_verified_correction(self.memory, "[fp:888888888888]", "很长的规则", "global")
        self.config["injection"]["max_verified_chars"] = 1
        with self.env():
            write_config(self.config)
            learning = next(check for check in run_checks() if check.name == "纠错注入条件")
        self.assertFalse(learning.passed)
        self.assertIn("全部超过字符预算", learning.detail)

    def test_doctor_and_runtime_share_total_token_budget(self) -> None:
        from self_improving.doctor import run_checks
        from self_improving.storage import RECEIPT_RESERVE_TOKENS, VERIFIED_WRAPPER_TOKENS

        append_verified_correction(self.memory, "[fp:898989898989]", "预算边界规则", "global")
        self.config["injection"]["max_total_tokens"] = RECEIPT_RESERVE_TOKENS + VERIFIED_WRAPPER_TOKENS
        with self.env():
            write_config(self.config)
            learning = next(check for check in run_checks() if check.name == "纠错注入条件")
            output = io.StringIO()
            with redirect_stdout(output):
                dispatch("codex", "SessionStart", {"source": "startup", "session_id": "budget"})
        self.assertFalse(learning.passed)
        self.assertNotIn("预算边界规则", output.getvalue())

    def test_doctor_rejects_core_memory_that_runtime_omits_for_total_budget(self) -> None:
        (self.memory / "memory.md").write_text("# Memory · Example\n\n## Rules\n- Keep the original.\n- Verify results.\n")
        from self_improving.doctor import run_checks
        from self_improving.storage import RECEIPT_RESERVE_TOKENS, SESSION_UPDATE_RESERVE_TOKENS

        self.config["injection"]["include_core_memory"] = True
        self.config["injection"]["max_total_tokens"] = (
            RECEIPT_RESERVE_TOKENS + SESSION_UPDATE_RESERVE_TOKENS + 1
        )
        with self.env():
            write_config(self.config)
            core_budget = next(check for check in run_checks() if check.name == "核心记忆预算")
            output = io.StringIO()
            with redirect_stdout(output):
                dispatch("codex", "SessionStart", {"source": "startup", "session_id": "core-budget"})
        self.assertFalse(core_budget.passed)
        self.assertIn("可用 1 token", core_budget.detail)
        self.assertIn('core="budget_omitted"', output.getvalue())

    def test_authority_write_guard_is_platform_specific(self) -> None:
        # Claude 端：权威写入不硬拦，改为输出 ask 决策交用户当场批准。
        with self.env():
            output = io.StringIO()
            with redirect_stdout(output):
                result = dispatch(
                    "claude",
                    "PreToolUse",
                    {"tool_name": "Write", "tool_input": {"file_path": str(self.memory / ".self-improving/verified-corrections.jsonl")}},
                )
        self.assertEqual(result, 0)
        decision = json.loads(output.getvalue())["hookSpecificOutput"]
        self.assertEqual(decision["hookEventName"], "PreToolUse")
        self.assertEqual(decision["permissionDecision"], "ask")

        with self.env():
            output = io.StringIO()
            with redirect_stdout(output):
                correction_write = dispatch(
                    "claude",
                    "PreToolUse",
                    {"tool_name": "Edit", "tool_input": {"file_path": str(self.memory / ".self-improving/verified-corrections.jsonl")}},
                )
        self.assertEqual(correction_write, 0)
        self.assertEqual(
            json.loads(output.getvalue())["hookSpecificOutput"]["permissionDecision"], "ask"
        )

        # Claude 端只读调用不弹框：exit 0 且无任何决策输出。
        with self.env():
            output = io.StringIO()
            with redirect_stdout(output):
                claude_read_only = dispatch(
                    "claude",
                    "PreToolUse",
                    {"tool_name": "Bash", "tool_input": {"command": f"cat {self.memory / 'memory.md'}"}},
                )
        self.assertEqual(claude_read_only, 0)
        self.assertEqual(output.getvalue(), "")

        # Codex 不支持 ask；命中后必须 deny，批准命令改由用户在普通终端执行。
        def codex_decision(payload: dict) -> tuple[int, str]:
            with self.env():
                output = io.StringIO()
                with redirect_stdout(output):
                    code = dispatch("codex", "PreToolUse", payload)
            return code, output.getvalue()

        for command in (
            "python3 -m self_improving review approve --fingerprint x --correct y --scope global",
            "python3 -m self_improving re''view ap''prove --fingerprint x --correct y --scope global",
            "python3 -m self_improving review approve-interactive --fingerprint '[fp:0123456789ab]'",
            "python3 -m self_improving review import-legacy-interactive --legacy-id legacy:0123456789ab",
            "self-improving review promote --fingerprint '[fp:0123456789ab]'",
            "python3 -c 'from self_improving.review import decide'",
        ):
            code, text = codex_decision({"tool_name": "Bash", "tool_input": {"command": command}})
            self.assertEqual(code, 0)
            self.assertEqual(json.loads(text)["hookSpecificOutput"]["permissionDecision"], "deny")
            reason = json.loads(text)["hookSpecificOutput"]["permissionDecisionReason"]
            self.assertIn("[authority-guard]", reason)
            self.assertIn("只读检查", reason)
            self.assertIn("写入、移动或审核", reason)
            self.assertNotIn("本次权威记忆写入已拒绝", reason)

        for command in (
            "python3 -m self_improving review approve --help",
            "/opt/homebrew/bin/python3.14 -m self_improving review import-legacy-interactive -h",
            "self-improving review revoke --help",
        ):
            code, text = codex_decision({"tool_name": "Bash", "tool_input": {"command": command}})
            self.assertEqual(code, 0)
            self.assertEqual(text, "")

        # 帮助参数不能成为拼接危险命令的绕过条件。
        code, text = codex_decision({
            "tool_name": "Bash",
            "tool_input": {"command": "python3 -m self_improving review approve --help; echo hacked"},
        })
        self.assertEqual(code, 0)
        self.assertEqual(json.loads(text)["hookSpecificOutput"]["permissionDecision"], "deny")

        for command, expects_deny in (
            ("printf updated >> memory.md", False),
            ("printf hacked >> .self-improving/verified-corrections.jsonl", True),
            (f"cat {self.memory / 'memory.md'}", False),
            ("grep -n 边界 memory.md 2>/dev/null", False),
            ("wc -l memory.md 2>&1", False),
            ("sed -i '' 's/old/new/' corrections.md", False),
        ):
            code, text = codex_decision({"cwd": str(self.memory), "tool_name": "Bash", "tool_input": {"command": command}})
            self.assertEqual(code, 0)
            if expects_deny:
                self.assertEqual(json.loads(text)["hookSpecificOutput"]["permissionDecision"], "deny")
            else:
                self.assertEqual(text, "")

        for command, expects_deny in (
            ("*** Begin Patch\n*** Update File: memory.md\n@@\n-old\n+new\n*** End Patch", False),
            (
                "*** Begin Patch\n*** Update File: .self-improving/verified-corrections.jsonl\n@@\n-old\n+new\n*** End Patch",
                True,
            ),
            (
                "*** Begin Patch\n*** Update File: notes.md\n*** Move to: memory.md\n@@\n-old\n+new\n*** End Patch",
                False,
            ),
            ("*** Begin Patch\n*** Update File: notes.md\n@@\n-old\n+new\n*** End Patch", False),
        ):
            code, text = codex_decision(
                {"cwd": str(self.memory), "tool_name": "apply_patch", "tool_input": {"command": command}}
            )
            self.assertEqual(code, 0)
            if expects_deny:
                self.assertEqual(json.loads(text)["hookSpecificOutput"]["permissionDecision"], "deny")
            else:
                self.assertEqual(text, "")

    def test_payload_cannot_override_declared_event(self) -> None:
        with self.env():
            with self.assertRaises(ValueError):
                dispatch("codex", "../../escape", {"hook_event_name": "SessionStart"})
        self.assertFalse((self.home / "escape.json").exists())

    def test_stale_hook_marker_is_not_reported_as_installed(self) -> None:
        groups = {}
        for event in ("SessionStart", "UserPromptSubmit", "PreToolUse", "PostToolUse", "Stop"):
            groups[event] = [{"hooks": [{"type": "command", "command": f"/missing # {MARKER}"}]}]
        self.claude.write_text(json.dumps({"hooks": groups}))
        with self.env():
            self.assertFalse(hook_is_installed(self.config, "claude"))

    def test_hook_installed_by_other_interpreter_is_reported_as_installed(self) -> None:
        # 安装与体检可能由不同 Python 运行；只要包路径/配置/平台/事件一致就算已接线
        with self.env():
            install_hooks(self.config, "claude")
            payload = json.loads(self.claude.read_text())
            for groups in payload["hooks"].values():
                for group in groups:
                    for hook in group.get("hooks", []):
                        if MARKER in str(hook.get("command", "")):
                            hook["command"] = hook["command"].replace(
                                shlex.quote(sys.executable), "/other/python3.99"
                            )
            self.claude.write_text(json.dumps(payload))
            self.assertTrue(hook_is_installed(self.config, "claude"))

    def test_hook_without_current_timeout_is_not_reported_as_installed(self) -> None:
        with self.env():
            install_hooks(self.config, "codex")
            payload = json.loads(self.codex.read_text())
            for groups in payload["hooks"].values():
                for group in groups:
                    for hook in group.get("hooks", []):
                        if MARKER in str(hook.get("command", "")):
                            hook.pop("timeout")
            self.codex.write_text(json.dumps(payload))
            self.assertFalse(hook_is_installed(self.config, "codex"))

    def test_codex_session_matcher_always_observes_resume(self) -> None:
        with self.env():
            install_hooks(self.config, "codex")
            payload = json.loads(self.codex.read_text())
            self.assertEqual(payload["hooks"]["SessionStart"][-1]["matcher"], "startup|resume|clear|compact")
            self.config["injection"]["resume_mode"] = "always"
            write_config(self.config)
            install_hooks(self.config, "codex")
            payload = json.loads(self.codex.read_text())
            self.assertEqual(payload["hooks"]["SessionStart"][-1]["matcher"], "startup|resume|clear|compact")

    def test_codex_bash_only_guard_is_not_reported_as_installed(self) -> None:
        with self.env():
            install_hooks(self.config, "codex")
            payload = json.loads(self.codex.read_text())
            managed_pre_tool_group = next(
                group
                for group in payload["hooks"]["PreToolUse"]
                if any(MARKER in str(hook.get("command", "")) for hook in group.get("hooks", []))
            )
            managed_pre_tool_group["matcher"] = "Bash"
            self.codex.write_text(json.dumps(payload))
            self.assertFalse(hook_is_installed(self.config, "codex"))

    def test_session_start_injects_validated_memory_and_records_schema(self) -> None:
        self.config["injection"]["include_core_memory"] = True
        with self.env():
            write_config(self.config)
            result = dispatch("codex", "SessionStart", {"hook_event_name": "SessionStart", "cwd": "/example"})
        self.assertEqual(result, 0)
        schema = self.home / "state/hook-schemas/codex-SessionStart.json"
        self.assertTrue(schema.exists())
        self.assertIn('"cwd": "str"', schema.read_text())

    def test_resume_skips_unchanged_dynamic_context(self) -> None:
        (self.memory / "memory.md").write_text("# Memory · Example\n\n## Rules\n- Keep the original.\n- Verify results.\n")
        self.config["injection"]["include_core_memory"] = True
        with self.env():
            write_config(self.config)
            startup = io.StringIO()
            with redirect_stdout(startup):
                dispatch("codex", "SessionStart", {
                    "hook_event_name": "SessionStart",
                    "source": "startup",
                    "session_id": "session-a",
                })
            unchanged = io.StringIO()
            with redirect_stdout(unchanged):
                dispatch("codex", "SessionStart", {
                    "hook_event_name": "SessionStart",
                    "source": "resume",
                    "session_id": "session-a",
                })
            append_verified_correction(self.memory, "[fp:abababababab]", "恢复后新增规则", "global")
            changed = io.StringIO()
            with redirect_stdout(changed):
                dispatch("codex", "SessionStart", {
                    "hook_event_name": "SessionStart",
                    "source": "resume",
                    "session_id": "session-a",
                })
            repeated = io.StringIO()
            with redirect_stdout(repeated):
                dispatch("codex", "SessionStart", {
                    "hook_event_name": "SessionStart",
                    "source": "resume",
                    "session_id": "session-a",
                })
        self.assertIn("self-improving-memory", startup.getvalue())
        self.assertEqual(unchanged.getvalue(), "")
        self.assertIn("恢复后新增规则", changed.getvalue())
        self.assertIn("self-improving-prior-injection-invalidated", changed.getvalue())
        self.assertEqual(repeated.getvalue(), "")

    def test_resume_clears_revoked_or_promoted_injection(self) -> None:
        from self_improving.storage import promote_verified_correction, revoke_verified_correction

        for action in ("revoke", "promote"):
            with self.subTest(action=action):
                fingerprint = "[fp:cdcdcdcdcdcd]" if action == "revoke" else "[fp:efefefefefef]"
                append_verified_correction(
                    self.memory,
                    fingerprint,
                    f"{action} 后必须清除",
                    "global",
                    promotion_target="global-rules",
                )
                session_id = f"session-{action}"
                with self.env():
                    startup = io.StringIO()
                    with redirect_stdout(startup):
                        dispatch("codex", "SessionStart", {
                            "source": "startup",
                            "session_id": session_id,
                        })
                    if action == "revoke":
                        self.assertTrue(revoke_verified_correction(self.memory, fingerprint))
                    else:
                        self.assertEqual(promote_verified_correction(self.memory, fingerprint), "global-rules")
                    resumed = io.StringIO()
                    with redirect_stdout(resumed):
                        dispatch("codex", "SessionStart", {
                            "source": "resume",
                            "session_id": session_id,
                        })
                    repeated = io.StringIO()
                    with redirect_stdout(repeated):
                        dispatch("codex", "SessionStart", {
                            "source": "resume",
                            "session_id": session_id,
                        })
                self.assertIn(f"{action} 后必须清除", startup.getvalue())
                self.assertEqual(
                    resumed.getvalue().strip(),
                    "<self-improving-prior-injection-cleared/>",
                )
                self.assertEqual(repeated.getvalue(), "")

    def test_index_is_stable_when_candidate_log_changes(self) -> None:
        ok, path = sync_index(self.memory)
        self.assertTrue(ok)
        first = path.read_text()
        inbox = self.memory / ".learnings/CORRECTIONS_INBOX.md"
        inbox.write_text(inbox.read_text() + "| now | test | changed | fp | candidate |\n")
        sync_index(self.memory)
        self.assertEqual(path.read_text(), first)

    def test_renamed_generated_index_stays_in_readme(self) -> None:
        _, index = sync_index(self.memory)
        readme = self.memory / "README.md"
        index.rename(readme)
        guide = self.memory / "domains/README.md"
        guide.parent.mkdir(exist_ok=True)
        guide.write_text("# Domain guide\n")
        ok, path = sync_index(self.memory)
        self.assertTrue(ok)
        self.assertEqual(path, readme)
        self.assertFalse(index.exists())
        self.assertIn("domains/README.md", readme.read_text())
        self.assertNotIn("| [`README.md`]", readme.read_text())
        first = readme.read_bytes()
        self.assertEqual(sync_index(self.memory, check=True), (True, readme))
        sync_index(self.memory)
        self.assertEqual(readme.read_bytes(), first)
        self.assertFalse(index.exists())

    def test_manual_readme_does_not_become_generated_index(self) -> None:
        readme = self.memory / "README.md"
        text = "# My notes\nKeep this manual navigation.\n"
        readme.write_text(text)
        ok, path = sync_index(self.memory)
        self.assertTrue(ok)
        self.assertEqual(path, self.memory / "index.md")
        self.assertEqual(readme.read_text(), text)
        self.assertIn("README.md", path.read_text())

    def test_candidate_entries_json_and_session_start_review_reminder(self) -> None:
        from self_improving.review import candidate_entries
        from self_improving.storage import append_candidate

        state = self.home / "state"
        for text in ("规则甲", "规则乙", "规则丙"):
            append_candidate(self.memory, state, "claude-user-prompt", text, 500)
        entries = candidate_entries(self.memory)
        self.assertEqual(len(entries), 3)
        self.assertTrue(all(entry["fingerprint"].startswith("[fp:") for entry in entries))
        self.assertIn("规则甲", entries[0]["candidate"])
        with self.env():
            output = io.StringIO()
            with redirect_stdout(output):
                dispatch("codex", "SessionStart", {"hook_event_name": "SessionStart"})
        self.assertNotIn("memory-review-reminder", output.getvalue())

    def test_stop_review_reminder_is_valid_json_for_both_platforms(self) -> None:
        from self_improving.storage import append_candidate

        state = self.home / "state"
        for text in ("规则甲", "规则乙", "规则丙"):
            append_candidate(self.memory, state, "claude-user-prompt", text, 500)
        for platform in ("claude", "codex"):
            with self.subTest(platform=platform), self.env():
                output = io.StringIO()
                with redirect_stdout(output):
                    dispatch(platform, "Stop", {"hook_event_name": "Stop"})

                payload = json.loads(output.getvalue())
                self.assertEqual(payload, {"systemMessage": "纠错候选箱已有 3 条待审，请审核纠错候选。"})
                self.assertNotIn("decision", payload)

                repeated = io.StringIO()
                with redirect_stdout(repeated):
                    dispatch(platform, "Stop", {"hook_event_name": "Stop"})
                self.assertEqual(repeated.getvalue(), "")

    def test_stop_reminder_is_silent_when_persistence_is_disabled(self) -> None:
        from self_improving.storage import append_candidate

        state = self.home / "state"
        for text in ("规则甲", "规则乙", "规则丙"):
            append_candidate(self.memory, state, "claude-user-prompt", text, 500)
        with self.env(), patch.dict(os.environ, {"SELF_IMPROVING_PERSIST": "0"}):
            output = io.StringIO()
            with redirect_stdout(output):
                dispatch("codex", "Stop", {"hook_event_name": "Stop"})
        self.assertEqual(output.getvalue(), "")
        self.assertFalse((state / "review-reminders/codex.json").exists())

    def test_stop_reminder_throttle_is_atomic(self) -> None:
        state = self.home / "state"
        with ThreadPoolExecutor(max_workers=8) as executor:
            results = list(executor.map(
                lambda _: _review_reminder_due(state, "codex", 24),
                range(24),
            ))
        self.assertEqual(results.count(True), 1)

    def test_session_output_never_exceeds_total_token_budget(self) -> None:
        append_verified_correction(
            self.memory,
            "[fp:121212121212]",
            "😀" * 300 + "关键规则",
            "global",
            priority="critical",
        )
        self.config["injection"]["max_total_tokens"] = 80
        self.config["injection"]["max_verified_chars"] = 1000
        with self.env():
            write_config(self.config)
            output = io.StringIO()
            with redirect_stdout(output):
                dispatch("codex", "SessionStart", {"hook_event_name": "SessionStart"})
        from self_improving.storage import estimate_tokens

        self.assertLessEqual(estimate_tokens(output.getvalue()), 80)

        self.config["injection"]["max_total_tokens"] = 0
        with self.env():
            write_config(self.config)
            zero = io.StringIO()
            with redirect_stdout(zero):
                dispatch("codex", "SessionStart", {"hook_event_name": "SessionStart"})
        self.assertEqual(zero.getvalue(), "")

    def test_local_link_check_and_secret_redaction(self) -> None:
        note = self.memory / "2026-07-11-note.md"
        note.write_text("# Note\n\n[missing](missing.md)\n")
        captured = self.memory / ".learnings/ERRORS.md"
        captured.write_text(captured.read_text() + "| now | Bash | 捕获文本 [gone](gone.md) | fp | open_error |\n")
        self.assertEqual(broken_local_links(self.memory), ["2026-07-11-note.md -> missing.md"])
        secret = "api_key=abcdefghijklmnopqrstuvwxyz"
        self.assertTrue(contains_secret(secret))
        self.assertNotIn("abcdefghijklmnopqrstuvwxyz", sanitize(secret))

        corrections = self.memory / "corrections.md"
        corrections.write_text(corrections.read_text() + "| 2026-01-01 | old | `不存在/*.md` | active | |\n")
        archive = self.memory / "归档/old.md"
        archive.parent.mkdir()
        archive.write_text("# Old\n\n[missing](missing.md) and `also-missing.md`\n")
        self.assertEqual(broken_local_links(self.memory), ["2026-07-11-note.md -> missing.md"])
        self.assertEqual(broken_local_references(self.memory), [])

        core = self.memory / "memory.md"
        core.write_text("# Memory · Example\n\n裸文件名示例：`README.md`。\n")
        self.assertEqual(broken_local_references(self.memory), [])

    def test_doctor_reports_unstructured_error_capture_contract(self) -> None:
        from self_improving.doctor import run_checks

        self.config["persistence"]["capture_command_errors"] = True
        schema = self.home / "state/hook-schemas/codex-PostToolUse.json"
        schema.parent.mkdir(parents=True)
        schema.write_text(json.dumps({
            "package_version": __version__,
            "observed_at": datetime.now(timezone.utc).isoformat(),
            "shape": {"tool_response": "str"},
        }))
        with self.env():
            write_config(self.config)
            check = next(item for item in run_checks() if item.name == "codex 错误捕获契约")
        self.assertFalse(check.passed)
        self.assertIn("不会从输出文字猜失败", check.detail)

        claude_schema = self.home / "state/hook-schemas/claude-PostToolUse.json"
        claude_schema.write_text(json.dumps({
            "package_version": __version__,
            "observed_at": datetime.now(timezone.utc).isoformat(),
            "shape": {"tool_response": {"interrupted": "bool", "stderr": "str", "stdout": "str"}},
        }))
        with self.env():
            claude_check = next(item for item in run_checks() if item.name == "claude 错误捕获契约")
        self.assertFalse(claude_check.passed)
        self.assertIn("不会从输出文字猜失败", claude_check.detail)

    def test_doctor_helpers_find_backtick_paths_and_expired_notices(self) -> None:
        core = self.memory / "memory.md"
        core.write_text(
            "# Memory · Test\n"
            "> 详情见 `领域知识/不存在.md`。\n\n"
            "## 临时\n"
            "- **观察期（至 2020-01-01）**：过期后删除。\n",
            encoding="utf-8",
        )
        self.assertEqual(broken_local_references(self.memory), ["memory.md -> 领域知识/不存在.md"])
        self.assertEqual(expired_notices(self.memory), ["memory.md -> 2020-01-01"])

    def test_only_enabled_agent_gets_skill_link(self) -> None:
        from self_improving.installer import install_skill_links

        self.config["agents"]["codex"]["enabled"] = False
        with patch("pathlib.Path.home", return_value=self.home):
            destinations = [path for path, _ in install_skill_links(self.config)]
        self.assertEqual(destinations, [self.home / ".claude/skills/self-improving"])

    def test_existing_agent_skill_backups_do_not_collide(self) -> None:
        from self_improving.installer import install_skill_links

        claude_skill = self.home / ".claude/skills/self-improving"
        codex_skill = self.home / ".codex/skills/self-improving"
        claude_skill.mkdir(parents=True)
        codex_skill.mkdir(parents=True)
        (claude_skill / "old.txt").write_text("claude")
        (codex_skill / "old.txt").write_text("codex")
        with patch("pathlib.Path.home", return_value=self.home):
            results = install_skill_links(self.config)
        backups = [backup for _, backup in results if backup]
        self.assertEqual(len(set(backups)), 2)
        self.assertEqual({backup.joinpath("old.txt").read_text() for backup in backups}, {"claude", "codex"})

    def test_fresh_install_in_empty_home(self) -> None:
        fresh = self.home / "fresh-home"
        (fresh / ".claude").mkdir(parents=True)
        (fresh / ".codex").mkdir(parents=True)
        (fresh / ".claude/settings.json").write_text("{}")
        (fresh / ".codex/hooks.json").write_text("{}")
        env = {
            **os.environ,
            "HOME": str(fresh),
            "SELF_IMPROVING_CONFIG": str(fresh / ".config/self-improving/config.json"),
            "PYTHONPATH": str(Path(__file__).resolve().parents[1] / "src"),
        }
        installed = subprocess.run(
            [
                sys.executable,
                "-m",
                "self_improving",
                "init",
                "--agents",
                "claude,codex",
                "--memory-root",
                str(fresh / "memory"),
                "--no-capture-corrections",
                "--no-capture-errors",
            ],
            text=True,
            capture_output=True,
            env=env,
            check=False,
        )
        self.assertEqual(installed.returncode, 0, installed.stdout + installed.stderr)
        self.assertFalse((fresh / "memory/memory.md").exists())
        self.assertTrue((fresh / "memory/index.md").exists())
        installed_config = json.loads((fresh / ".config/self-improving/config.json").read_text())
        self.assertFalse(installed_config["persistence"]["capture_corrections"])
        self.assertTrue((fresh / ".claude/skills/self-improving").is_symlink())
        self.assertTrue((fresh / ".codex/skills/self-improving").is_symlink())
        self.assertIn(MARKER, (fresh / ".claude/settings.json").read_text())
        self.assertIn(MARKER, (fresh / ".codex/hooks.json").read_text())

        hook_env = {key: value for key, value in env.items() if key not in {"SELF_IMPROVING_CONFIG", "PYTHONPATH"}}
        for settings_path in (".claude/settings.json", ".codex/hooks.json"):
            settings = json.loads((fresh / settings_path).read_text())
            hook_command = settings["hooks"]["SessionStart"][-1]["hooks"][0]["command"]
            hook_run = subprocess.run(
                hook_command,
                input=json.dumps({"hook_event_name": "SessionStart", "cwd": str(fresh)}),
                text=True,
                capture_output=True,
                env=hook_env,
                cwd=fresh,
                shell=True,
                check=False,
            )
            self.assertEqual(hook_run.returncode, 0, hook_run.stdout + hook_run.stderr)
            self.assertEqual(hook_run.stdout, "")

        for command in (("upgrade",), ("sync",), ("doctor",)):
            result = subprocess.run(
                [sys.executable, "-m", "self_improving", *command],
                text=True,
                capture_output=True,
                env=env,
                check=False,
            )
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

        removed = subprocess.run(
            [sys.executable, "-m", "self_improving", "uninstall", "--keep-data"],
            text=True,
            capture_output=True,
            env=env,
            check=False,
        )
        self.assertEqual(removed.returncode, 0, removed.stdout + removed.stderr)
        self.assertFalse((fresh / "memory/memory.md").exists())
        self.assertTrue((fresh / "memory/.self-improving-root").exists())
        self.assertNotIn(MARKER, (fresh / ".claude/settings.json").read_text())
        self.assertNotIn(MARKER, (fresh / ".codex/hooks.json").read_text())

    def test_init_refuses_to_overwrite_existing_configuration(self) -> None:
        from self_improving.cli import main

        with self.env():
            before = self.config_path.read_text()
            result = main(["init", "--agents", "codex", "--memory-root", str(self.home / "other")])
        self.assertEqual(result, 1)
        self.assertEqual(self.config_path.read_text(), before)
        self.assertFalse((self.home / "other").exists())

    def test_uninstall_rejects_unsafe_or_unconfirmed_delete_before_changes(self) -> None:
        fresh = self.home / "delete-home"
        (fresh / ".claude").mkdir(parents=True)
        settings = fresh / ".claude/settings.json"
        settings.write_text(json.dumps({"hooks": {"Stop": [{"hooks": [{"type": "command", "command": f"managed # {MARKER}"}]}]}}))
        config = default_config(str(fresh))
        config["agents"]["codex"]["enabled"] = False
        config["agents"]["claude"]["settings_file"] = str(settings)
        config_path = fresh / ".config/self-improving/config.json"
        with patch.dict(os.environ, {"SELF_IMPROVING_CONFIG": str(config_path)}):
            write_config(config)
        env = {**os.environ, "HOME": str(fresh), "SELF_IMPROVING_CONFIG": str(config_path), "PYTHONPATH": str(Path(__file__).resolve().parents[1] / "src")}
        rejected = subprocess.run(
            [sys.executable, "-m", "self_improving", "uninstall", "--delete-data", "--confirm", str(fresh)],
            text=True,
            capture_output=True,
            env=env,
            check=False,
        )
        self.assertEqual(rejected.returncode, 1)
        self.assertIn(MARKER, settings.read_text())
        self.assertTrue(fresh.exists())

        safe_memory = fresh / "memory"
        initialize_memory(safe_memory)
        config["memory_root"] = str(safe_memory)
        with patch.dict(os.environ, {"SELF_IMPROVING_CONFIG": str(config_path)}):
            write_config(config)
        unconfirmed = subprocess.run(
            [sys.executable, "-m", "self_improving", "uninstall", "--delete-data", "--confirm", "wrong"],
            text=True,
            capture_output=True,
            env=env,
            check=False,
        )
        self.assertEqual(unconfirmed.returncode, 2)
        self.assertIn(MARKER, settings.read_text())
        self.assertTrue(safe_memory.exists())

    def test_legacy_migration_keeps_memory_and_writes_manifest(self) -> None:
        fresh = self.home / "legacy-home"
        memory = fresh / "Documents/obsidian/self-improving-memory"
        initialize_memory(memory)
        (memory / "memory.md").write_text("# Memory · Legacy\nPreserve existing content.\n")
        (fresh / ".claude").mkdir(parents=True)
        (fresh / ".claude/settings.json").write_text("{}")
        env = {
            **os.environ,
            "HOME": str(fresh),
            "SELF_IMPROVING_CONFIG": str(fresh / ".config/self-improving/config.json"),
            "PYTHONPATH": str(Path(__file__).resolve().parents[1] / "src"),
        }
        migrated = subprocess.run(
            [sys.executable, "-m", "self_improving", "migrate", "legacy", "--apply"],
            text=True,
            capture_output=True,
            env=env,
            check=False,
        )
        self.assertEqual(migrated.returncode, 0, migrated.stdout + migrated.stderr)
        self.assertTrue((memory / "memory.md").exists())
        manifests = list((fresh / ".local/state/self-improving/migrations").glob("legacy-*.json"))
        installed_config = json.loads((fresh / ".config/self-improving/config.json").read_text())
        self.assertFalse(installed_config["persistence"]["capture_command_errors"])
        self.assertEqual(len(manifests), 1)
        self.assertIn(MARKER, (fresh / ".claude/settings.json").read_text())
        migrated_config = json.loads((fresh / ".config/self-improving/config.json").read_text())
        self.assertFalse(migrated_config["agents"]["codex"]["enabled"])
        self.assertFalse((fresh / ".codex/skills/self-improving").exists())

    def test_legacy_migration_refuses_existing_configuration(self) -> None:
        from self_improving.cli import main

        with self.env():
            before = self.config_path.read_text()
            result = main(["migrate", "legacy", "--apply"])
        self.assertEqual(result, 1)
        self.assertEqual(self.config_path.read_text(), before)

    def test_legacy_migration_preview_warns_when_already_configured(self) -> None:
        from self_improving.cli import main

        with self.env():
            output = io.StringIO()
            with redirect_stdout(output):
                result = main(["migrate", "legacy"])
        self.assertEqual(result, 0)
        self.assertIn("upgrade", output.getvalue())
        self.assertNotIn("加 --apply 才会写配置和 Hook", output.getvalue())


if __name__ == "__main__":
    unittest.main()
