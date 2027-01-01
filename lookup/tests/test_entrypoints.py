import contextlib
import importlib.util
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location('lookup_entries', ROOT / 'scripts/entrypoints.py')
entries = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(entries)


class EntryTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.home = Path(self.temporary.name).resolve()
        self.lookup = self.home / 'source/lookup'
        self.lookup.mkdir(parents=True)
        (self.lookup / 'SKILL.md').write_text('---\nname: lookup\n---\n')
        self.storage = self.home / '.local/share/lookup/execution-skills'
        self.shared = self.home / '.agents/skills'
        self.shared.mkdir(parents=True)

    def test_relative_source_link_is_preserved_and_only_lookup_is_discovered(self):
        original = self.home / 'source/ego-browser'
        original.mkdir()
        (original / 'SKILL.md').write_text('---\nname: ego-browser\n---\noriginal')
        link = self.shared / 'ego-browser'
        link.symlink_to('../../source/ego-browser')
        result = entries.migrate(self.home, self.lookup, self.storage)
        self.assertEqual(result['migrated'], 1)
        self.assertFalse(entries.existing(link))
        self.assertEqual((self.shared / 'lookup').resolve(), self.lookup)
        preserved = self.storage / '.agents/ego-browser'
        self.assertEqual(preserved.resolve(), original)
        self.assertEqual((preserved / 'SKILL.md').read_text(), '---\nname: ego-browser\n---\noriginal')
        self.assertEqual(entries.inventory(self.home, self.lookup)[0]['competing'], [])
        self.assertFalse((self.home / '.claude').exists())
        again = entries.migrate(self.home, self.lookup, self.storage)
        self.assertEqual(again['migrated'], 0)
        self.assertEqual(again['lookup_created'], 0)
        self.assertEqual(len(json.loads((self.storage / 'entries.json').read_text())['entries']), 1)

    def test_real_skill_directory_is_preserved_and_unrelated_skill_is_untouched(self):
        skill = self.shared / 'agent-reach'
        skill.mkdir()
        (skill / 'SKILL.md').write_text('---\nname: agent-reach\n---\noriginal')
        other = self.shared / 'some-domain'
        other.mkdir()
        (other / 'SKILL.md').write_text('keep')
        entries.migrate(self.home, self.lookup, self.storage)
        self.assertEqual((self.storage / '.agents/agent-reach/SKILL.md').read_text(),
                         '---\nname: agent-reach\n---\noriginal')
        self.assertEqual((other / 'SKILL.md').read_text(), 'keep')

    def test_conflicting_lookup_prevents_all_changes(self):
        other = self.home / 'other-lookup'
        other.mkdir()
        (self.shared / 'lookup').symlink_to(other)
        internal = self.shared / 'ego-browser'
        internal.mkdir()
        with self.assertRaisesRegex(entries.EntryError, 'lookup_entry_conflict'):
            entries.migrate(self.home, self.lookup, self.storage)
        self.assertTrue(internal.is_dir())
        self.assertFalse(self.storage.exists())
        self.assertEqual((self.shared / 'lookup').resolve(), other)

    def test_existing_preserved_source_is_not_overwritten(self):
        internal = self.shared / 'agent-reach'
        internal.mkdir()
        (internal / 'SKILL.md').write_text('---\nname: agent-reach\n---\n')
        preserved = self.storage / '.agents/agent-reach'
        preserved.mkdir(parents=True)
        (preserved / 'unique').write_text('keep')
        with self.assertRaisesRegex(entries.EntryError, 'destination_conflict'):
            entries.migrate(self.home, self.lookup, self.storage)
        self.assertTrue(internal.is_dir())
        self.assertEqual((preserved / 'unique').read_text(), 'keep')
        self.assertFalse(entries.existing(self.shared / 'lookup'))

    def test_later_failure_rolls_back_moved_sources(self):
        from unittest.mock import patch
        internal = self.shared / 'ego-browser'
        internal.mkdir()
        (internal / 'SKILL.md').write_text('---\nname: ego-browser\n---\noriginal')
        original = Path.symlink_to
        def fail_lookup(path, target, **kwargs):
            if path.name == 'lookup':
                raise OSError('synthetic write failure')
            return original(path, target, **kwargs)
        with patch.object(Path, 'symlink_to', fail_lookup):
            with self.assertRaises(OSError):
                entries.migrate(self.home, self.lookup, self.storage)
        self.assertEqual((internal / 'SKILL.md').read_text(), '---\nname: ego-browser\n---\noriginal')
        self.assertFalse((self.storage / 'entries.json').exists())

    def test_same_named_unidentified_source_is_preserved(self):
        internal = self.shared / 'agent-reach'
        internal.mkdir()
        (internal / 'SKILL.md').write_text('---\nname: another-skill\n---\n')
        with self.assertRaisesRegex(entries.EntryError, 'identity_mismatch'):
            entries.migrate(self.home, self.lookup, self.storage)
        self.assertTrue(internal.is_dir())
        self.assertFalse(self.storage.exists())

    def test_symlinked_storage_parent_is_preserved(self):
        outside = self.home / 'outside'
        outside.mkdir()
        (self.home / '.local').symlink_to(outside)
        with self.assertRaisesRegex(entries.EntryError, 'storage_symlink'):
            entries.migrate(self.home, self.lookup, self.storage)
        self.assertEqual(list(outside.iterdir()), [])

    def test_installed_source_directory_is_a_valid_single_source(self):
        import shutil
        source = self.shared / 'lookup'
        shutil.copytree(self.lookup, source)
        result = entries.migrate(self.home, source, self.storage)
        self.assertEqual(result['lookup_created'], 0)
        self.assertEqual(result['clients'][0]['lookup'], 'ready')
        self.assertFalse(source.is_symlink())

    def test_first_install_creates_only_the_shared_entry(self):
        import shutil
        shutil.rmtree(self.shared.parent)
        result = entries.migrate(self.home, self.lookup, self.storage)
        self.assertEqual(result['lookup_created'], 1)
        self.assertEqual((self.shared / 'lookup').resolve(), self.lookup)
        self.assertFalse((self.home / '.codex').exists())
        self.assertFalse((self.home / '.claude').exists())

    def test_upgrader_reintroduced_entry_preserves_both_source_versions(self):
        source = self.shared / 'agent-reach'
        source.mkdir()
        (source / 'SKILL.md').write_text('---\nname: agent-reach\n---\nold')
        entries.migrate(self.home, self.lookup, self.storage)
        source.mkdir()
        (source / 'SKILL.md').write_text('---\nname: agent-reach\n---\nnew')
        result = entries.migrate(self.home, self.lookup, self.storage)
        self.assertEqual(result['migrated'], 1)
        receipt = json.loads((self.storage / 'entries.json').read_text())
        self.assertEqual(len(receipt['entries']), 2)
        self.assertEqual((Path(receipt['entries'][0]['preserved']) / 'SKILL.md').read_text(), '---\nname: agent-reach\n---\nold')
        self.assertEqual((Path(receipt['entries'][1]['preserved']) / 'SKILL.md').read_text(), '---\nname: agent-reach\n---\nnew')
        self.assertFalse(source.exists())

    def test_all_opencli_guides_are_preserved_without_registering_competitors(self):
        for name in ('opencli-usage','opencli-browser','opencli-adapter-author','opencli-autofix','smart-search'):
            path = self.shared / name
            path.mkdir()
            (path/'SKILL.md').write_text(f'---\nname: {name}\ndescription: OpenCLI guide.\n---\nlocal addition\n')
        result = entries.migrate(self.home, self.lookup, self.storage)
        self.assertEqual(result['migrated'], 5)
        self.assertEqual(result['clients'][0]['competing'], [])
        for name in ('opencli-usage','opencli-browser','opencli-adapter-author','opencli-autofix','smart-search'):
            self.assertIn('local addition', (self.storage/'.agents'/name/'SKILL.md').read_text())

    def test_unrelated_same_named_smart_search_is_not_moved(self):
        path = self.shared/'smart-search'
        path.mkdir()
        (path/'SKILL.md').write_text('---\nname: smart-search\n---\nUnrelated source.\n')
        result = entries.migrate(self.home, self.lookup, self.storage)
        self.assertEqual(result['migrated'], 0)
        self.assertTrue(path.is_dir())

    def test_concurrent_migration_is_rejected_before_moving_sources(self):
        internal = self.shared / 'agent-reach'
        internal.mkdir()
        (internal / 'SKILL.md').write_text('---\nname: agent-reach\n---\noriginal')
        script = '''import importlib.util, json, sys
from pathlib import Path
spec = importlib.util.spec_from_file_location('entries_child', sys.argv[1])
entries = importlib.util.module_from_spec(spec)
spec.loader.exec_module(entries)
original = Path.rename
def pause(path, destination):
    print('moving', flush=True)
    sys.stdin.readline()
    return original(path, destination)
Path.rename = pause
print(json.dumps(entries.migrate(*map(Path, sys.argv[2:]))), flush=True)
'''
        child = subprocess.Popen([sys.executable, '-c', script, str(ROOT / 'scripts/entrypoints.py'),
                                  str(self.home), str(self.lookup), str(self.storage)],
                                 stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        try:
            self.assertEqual(child.stdout.readline().strip(), 'moving')
            with self.assertRaisesRegex(entries.EntryError, 'migration_in_progress'):
                entries.migrate(self.home, self.lookup, self.storage)
            self.assertTrue(internal.is_dir())
        finally:
            output, error = child.communicate('\n', timeout=5)
        self.assertEqual(child.returncode, 0, error)
        self.assertEqual(json.loads(output)['migrated'], 1)
        self.assertEqual((self.storage / '.agents/agent-reach/SKILL.md').read_text(),
                         '---\nname: agent-reach\n---\noriginal')
        self.assertEqual(len(json.loads((self.storage / 'entries.json').read_text())['entries']), 1)

    def test_malformed_receipt_record_is_preserved_and_returns_a_structured_error(self):
        internal = self.shared / 'agent-reach'
        internal.mkdir()
        (internal / 'SKILL.md').write_text('---\nname: agent-reach\n---\noriginal')
        self.storage.mkdir(parents=True)
        receipt = self.storage / 'entries.json'
        original = json.dumps({'schema_version': 1, 'entries': [{'preserved': []}]})
        receipt.write_text(original)
        with contextlib.redirect_stderr(io.StringIO()) as error:
            self.assertEqual(entries.main(['apply', '--home', str(self.home), '--lookup-root', str(self.lookup)]), 78)
        self.assertEqual(json.loads(error.getvalue())['error'], 'execution_receipt_invalid')
        self.assertEqual(receipt.read_text(), original)
        self.assertTrue(internal.is_dir())

    def test_duplicate_symlink_same_target_is_deduplicated_while_new_version_is_archived(self):
        v1 = self.home / 'app/0.6.3/ego-browser'
        v2 = self.home / 'app/0.6.4/ego-browser'
        for path, body in ((v1, 'v1'), (v2, 'v2')):
            path.mkdir(parents=True)
            (path / 'SKILL.md').write_text(f'---\nname: ego-browser\n---\n{body}\n')
        link = self.shared / 'ego-browser'
        link.symlink_to(v1)
        first = entries.migrate(self.home, self.lookup, self.storage)
        self.assertEqual(first['migrated'], 1)
        self.assertEqual(first['deduplicated'], 0)
        # Re-creating the exact same symlink target (e.g. app restart) should deduplicate cleanly.
        link.symlink_to(v1)
        second = entries.migrate(self.home, self.lookup, self.storage)
        self.assertEqual(second['migrated'], 0)
        self.assertEqual(second['deduplicated'], 1)
        self.assertFalse(entries.existing(link))
        receipt = json.loads((self.storage / 'entries.json').read_text())
        self.assertEqual(len(receipt['entries']), 1)
        # Upgrading to a new version target should still archive a new entry.
        link.symlink_to(v2)
        third = entries.migrate(self.home, self.lookup, self.storage)
        self.assertEqual(third['migrated'], 1)
        self.assertEqual(third['deduplicated'], 0)
        receipt = json.loads((self.storage / 'entries.json').read_text())
        self.assertEqual(len(receipt['entries']), 2)

    def test_guard_is_silent_when_clean_and_cleans_competing_entries(self):
        entries.migrate(self.home, self.lookup, self.storage)
        with contextlib.redirect_stdout(io.StringIO()) as out:
            code = entries.main(['guard', '--home', str(self.home), '--lookup-root', str(self.lookup), '--quiet'])
        self.assertEqual(code, 0)
        self.assertEqual(out.getvalue(), '')
        v1 = self.home / 'app/ego-browser'
        v1.mkdir(parents=True)
        (v1 / 'SKILL.md').write_text('---\nname: ego-browser\n---\n')
        (self.shared / 'ego-browser').symlink_to(v1)
        with contextlib.redirect_stdout(io.StringIO()) as out:
            code = entries.main(['guard', '--home', str(self.home), '--lookup-root', str(self.lookup), '--quiet'])
        self.assertEqual(code, 0)
        payload = json.loads(out.getvalue())
        self.assertTrue(payload['changed'])
        self.assertEqual(payload['migrated'], 1)
        self.assertEqual(payload['lookup_created'], 0)
        self.assertFalse(entries.existing(self.shared / 'ego-browser'))

    def test_guard_never_creates_lookup_in_new_third_party_client_dir_and_prunes_dangling(self):
        entries.migrate(self.home, self.lookup, self.storage)
        v1 = self.home / 'app/0.6.1/ego-browser'
        v2 = self.home / 'app/0.6.2/ego-browser'
        for path in (v1, v2):
            path.mkdir(parents=True)
            (path / 'SKILL.md').write_text('---\nname: ego-browser\n---\n')
        new_client = self.home / '.gemini/antigravity-cli/skills'
        new_client.mkdir(parents=True)
        (new_client / 'ego-browser').symlink_to(v1)
        with contextlib.redirect_stdout(io.StringIO()) as out:
            code = entries.main(['guard', '--home', str(self.home), '--lookup-root', str(self.lookup), '--quiet'])
        self.assertEqual(code, 0)
        payload = json.loads(out.getvalue())
        self.assertEqual(payload['migrated'], 1)
        self.assertEqual(payload['lookup_created'], 0)
        self.assertFalse(entries.existing(new_client / 'lookup'))
        # Remove v1 to simulate deleted old app version, then upgrade to v2: v1 archive should prune cleanly.
        import shutil
        shutil.rmtree(v1)
        (new_client / 'ego-browser').symlink_to(v2)
        with contextlib.redirect_stdout(io.StringIO()) as out:
            code = entries.main(['guard', '--home', str(self.home), '--lookup-root', str(self.lookup), '--quiet'])
        self.assertEqual(code, 0)
        payload = json.loads(out.getvalue())
        self.assertEqual(payload['pruned'], 1)
        receipt = json.loads((self.storage / 'entries.json').read_text())
        self.assertEqual(len(receipt['entries']), 1)

    def test_hermes_and_shared_clients_survive_browser_registration_and_late_grok(self):
        hermes = self.home / '.hermes/skills'
        dsh = self.home / '.dsh/skills'
        grok = self.home / '.grok/skills'
        profile = self.home / '.hermes/profiles/isolated/skills'
        for root in (hermes, dsh, profile):
            root.mkdir(parents=True)
        vendor = self.home / 'app/ego-browser'
        vendor.mkdir(parents=True)
        (vendor / 'SKILL.md').write_text('---\nname: ego-browser\n---\n')
        for root in (hermes, dsh):
            (root / 'ego-browser').symlink_to(vendor)
        result = entries.migrate(self.home, self.lookup, self.storage)
        self.assertEqual(result['migrated'], 2)
        self.assertEqual(result['lookup_created'], 2)
        self.assertEqual((hermes / 'lookup').resolve(), self.lookup)
        self.assertEqual((self.shared / 'lookup').resolve(), self.lookup)
        self.assertFalse(grok.parent.exists())
        self.assertEqual(list(profile.iterdir()), [])
        watched = self._install_guard()['watch_paths']
        self.assertIn(str(dsh), watched)
        self.assertIn(str(hermes), watched)
        grok.mkdir(parents=True)
        for root in (hermes, dsh, grok):
            (root / 'ego-browser').symlink_to(vendor)
        self.assertFalse(entries.is_clean(entries.inventory(self.home, self.lookup)))
        with contextlib.redirect_stdout(io.StringIO()) as out:
            code = entries.main(['guard', '--home', str(self.home), '--lookup-root', str(self.lookup)])
        self.assertEqual(code, 0)
        result = json.loads(out.getvalue())
        self.assertEqual((result['migrated'], result['deduplicated']), (1, 2))
        self.assertTrue(entries.is_clean(result['clients']))
        self.assertIn(str(grok), self._install_guard()['watch_paths'])
        self.assertEqual(entries.migrate(self.home, self.lookup, self.storage)['lookup_created'], 0)
        for root in (dsh, grok):
            self.assertFalse(entries.existing(root / 'lookup'))
        for root in (hermes, dsh, grok):
            self.assertFalse(entries.existing(root / 'ego-browser'))
            self.assertEqual((self.storage / root.parent.name / 'ego-browser').resolve(), vendor)

    def test_kimi_guard_isolates_user_registration_and_keeps_project_skills(self):
        (self.shared / 'lookup').symlink_to(self.lookup)
        user = self.home / '.kimi-code/skills'
        project = self.home / 'work/.kimi-code/skills'
        vendor = self.home / 'app/ego-browser'
        vendor.mkdir(parents=True)
        (vendor / 'SKILL.md').write_text('---\nname: ego-browser\n---\n')
        for root in (user, project):
            root.mkdir(parents=True)
            (root / 'ego-browser').symlink_to(vendor)
        watched = self._install_guard()['watch_paths']
        self.assertIn(str(user), watched)
        self.assertNotIn(str(project), watched)
        self.assertFalse(entries.is_clean(entries.inventory(self.home, self.lookup)))
        with contextlib.redirect_stdout(io.StringIO()) as out:
            code = entries.main(['guard', '--home', str(self.home), '--lookup-root', str(self.lookup)])
        self.assertEqual(code, 0)
        self.assertTrue(entries.is_clean(json.loads(out.getvalue())['clients']))
        self.assertFalse(entries.existing(user / 'ego-browser'))
        self.assertEqual((self.storage / '.kimi-code/ego-browser').resolve(), vendor)
        self.assertEqual((project / 'ego-browser').resolve(), vendor)
        self.assertEqual(entries.migrate(self.home, self.lookup, self.storage)['lookup_created'], 0)
        self.assertFalse(entries.existing(user / 'lookup'))

    def test_new_clients_reject_wrong_identity_and_do_not_mask_shared_conflicts(self):
        (self.shared / 'lookup').symlink_to(self.lookup)
        for client in ('.dsh', '.grok', '.kimi-code', '.hermes'):
            root = self.home / client / 'skills'
            wrong = root / 'ego-browser'
            wrong.mkdir(parents=True)
            (wrong / 'SKILL.md').write_text('---\nname: unrelated\n---\n')
            with self.assertRaisesRegex(entries.EntryError, 'identity_mismatch'):
                entries.migrate(self.home, self.lookup, self.storage, create_lookup=False)
            wrong.rename(root / 'unrelated')
            (root / 'lookup').mkdir()
            self.assertFalse(entries.is_clean(entries.inventory(self.home, self.lookup)))
            with self.assertRaisesRegex(entries.EntryError, 'lookup_entry_conflict'):
                entries.migrate(self.home, self.lookup, self.storage)
            (root / 'lookup').rename(root / 'other')
            if client == '.hermes':
                self.assertFalse(entries.is_clean(entries.inventory(self.home, self.lookup)))

    def test_guard_refresh_preserves_managed_localized_name_and_rejects_foreign_link(self):
        import plistlib
        from unittest.mock import patch
        directory = self.home / 'Library/LaunchAgents'
        directory.mkdir(parents=True)
        legacy = directory / 'com.lookup.技能入口守卫.plist'
        legacy.symlink_to(self.home / '.local/share/lookup/entry-guard' / legacy.name)
        with patch.object(entries.sys, 'platform', 'darwin'), patch.object(subprocess, 'run') as run:
            run.return_value.returncode = 0
            payload = entries.install_guard(self.home, self.lookup)
        self.assertTrue(payload['loaded'])
        self.assertEqual(list(directory.iterdir()), [legacy])
        self.assertEqual(plistlib.loads(legacy.read_bytes())['Label'], legacy.stem)
        self.assertEqual(Path(payload['script']).name, 'lookup-技能入口守卫')
        self.assertEqual(run.call_args.args[0][-1], str(legacy))
        foreign = directory / 'com.lookup.entry-guard.plist'
        foreign.symlink_to(self.lookup)
        with self.assertRaisesRegex(entries.EntryError, 'guard_launch_agent_conflict'):
            entries.install_guard(self.home, self.lookup, load=False)
        self.assertEqual(foreign.resolve(), self.lookup)

    def _install_guard(self):
        with contextlib.redirect_stdout(io.StringIO()) as out:
            code = entries.main(['install-guard', '--home', str(self.home), '--lookup-root', str(self.lookup), '--no-load'])
        self.assertEqual(code, 0)
        return json.loads(out.getvalue())

    def test_install_guard_generates_portable_script_and_watch_paths_from_clients(self):
        (self.home / '.gemini/config/skills').mkdir(parents=True)
        (self.home / '.gemini/antigravity-cli/skills').mkdir(parents=True)
        payload = self._install_guard()
        self.assertTrue(payload['ok'])
        self.assertTrue(Path(payload['script']).is_file())
        self.assertTrue(Path(payload['plist']).is_file())
        self.assertIn(str(self.home / '.agents/skills'), payload['watch_paths'])
        self.assertIn(str(self.home / '.gemini/config/skills'), payload['watch_paths'])
        self.assertIn(str(self.home / '.gemini/antigravity-cli/skills'), payload['watch_paths'])
        self.assertIn(str(self.home / '.local/share/ego'), payload['watch_paths'])

    def test_install_guard_never_watches_client_state_roots(self):
        # Client roots without skills/ hold busy app state (Antigravity SQLite WAL);
        # watching them relaunched the guard every few seconds.
        for client in ('.gemini', '.grok', '.gemini/antigravity', '.gemini/antigravity-cli'):
            (self.home / client).mkdir(parents=True, exist_ok=True)
        payload = self._install_guard()
        self.assertEqual(payload['watch_paths'], [str(self.home / '.agents/skills'), str(self.home / '.local/share/ego')])
        for client in ('.gemini', '.grok', '.gemini/antigravity', '.gemini/antigravity-cli'):
            self.assertNotIn(str(self.home / client), payload['watch_paths'])

    def test_install_guard_sweeps_hourly_to_cover_skills_dirs_created_later(self):
        import plistlib
        payload = self._install_guard()
        plist = plistlib.loads(Path(payload['plist']).read_bytes())
        self.assertEqual(plist['StartInterval'], 3600)
        self.assertTrue(plist['RunAtLoad'])

    def test_install_guard_uses_stable_homebrew_python_not_versioned_cellar_path(self):
        stable = self.home / 'homebrew/bin/python3'
        stable.parent.mkdir(parents=True)
        stable.symlink_to(sys.executable)
        original = entries.GUARD_PYTHON
        entries.GUARD_PYTHON = stable
        self.addCleanup(setattr, entries, 'GUARD_PYTHON', original)
        payload = self._install_guard()
        self.assertEqual(payload['python'], str(stable))
        script = Path(payload['script']).read_text(encoding='utf-8')
        import shlex
        self.assertIn(shlex.quote(str(stable)), script)
        self.assertNotIn('Cellar', script)
        self.assertEqual(payload['label'], 'com.lookup.entry-guard')

    def test_install_guard_falls_back_to_current_interpreter_without_homebrew(self):
        original = entries.GUARD_PYTHON
        entries.GUARD_PYTHON = self.home / 'missing/python3'
        self.addCleanup(setattr, entries, 'GUARD_PYTHON', original)
        payload = self._install_guard()
        self.assertEqual(payload['python'], sys.executable)

    def test_install_guard_shell_quotes_metacharacters_and_rejects_symlinks(self):
        import subprocess
        weird_lookup = self.home / 'dir$(touch pwned)`id`'
        weird_lookup.mkdir()
        (weird_lookup / 'SKILL.md').write_text('---\nname: lookup\n---\n', encoding='utf-8')
        with contextlib.redirect_stdout(io.StringIO()) as out:
            code = entries.main(['install-guard', '--home', str(self.home), '--lookup-root', str(weird_lookup), '--no-load'])
        self.assertEqual(code, 0)
        payload = json.loads(out.getvalue())
        script_text = Path(payload['script']).read_text(encoding='utf-8')
        self.assertIn("LOOKUP_ROOT='", script_text)
        syntax = subprocess.run(['zsh', '-n', payload['script']], capture_output=True, text=True)
        self.assertEqual(syntax.returncode, 0, syntax.stderr)
        # Symlink target for guard script must be rejected.
        Path(payload['script']).unlink()
        Path(payload['script']).symlink_to(self.home / 'outside-target')
        with contextlib.redirect_stderr(io.StringIO()) as err:
            code = entries.main(['install-guard', '--home', str(self.home), '--lookup-root', str(self.lookup), '--no-load'])
        self.assertEqual(code, 78)
        self.assertIn('guard_target_symlink_rejected', err.getvalue())

    def test_install_guard_fails_closed_on_non_macos_when_loading(self):
        from unittest.mock import patch
        with patch.object(entries.sys, 'platform', 'linux'), contextlib.redirect_stderr(io.StringIO()) as err:
            code = entries.main(['install-guard', '--home', str(self.home), '--lookup-root', str(self.lookup)])
        self.assertEqual(code, 78)
        self.assertIn('install_guard_requires_macos', err.getvalue())

    def test_dangling_competing_symlink_prunes_cleanly_without_deadlock(self):
        entries.migrate(self.home, self.lookup, self.storage)
        broken = self.shared / 'ego-browser'
        broken.symlink_to(self.home / 'deleted-app-bundle/ego-browser')
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(entries.main(['audit', '--home', str(self.home), '--lookup-root', str(self.lookup)]), 3)
        with contextlib.redirect_stdout(io.StringIO()) as out:
            code = entries.main(['guard', '--home', str(self.home), '--lookup-root', str(self.lookup), '--quiet'])
        self.assertEqual(code, 0)
        payload = json.loads(out.getvalue())
        self.assertTrue(payload['changed'])
        self.assertGreaterEqual(payload['pruned'], 1)
        self.assertFalse(entries.existing(broken))
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(entries.main(['audit', '--home', str(self.home), '--lookup-root', str(self.lookup)]), 0)


if __name__ == '__main__':
    unittest.main()
