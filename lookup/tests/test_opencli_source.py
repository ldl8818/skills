"""Complete command coverage and source recovery, without accounts or network."""
import contextlib
import importlib.util
import io
import json
import os
from pathlib import Path
import tarfile
import tempfile
import types
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location('opencli_sources', ROOT / 'scripts/opencli-source.py')
source = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(source)


def archive_fixture(name='docs/guide.md', data=b'Complete original guide.\n'):
    stream = io.BytesIO()
    with tarfile.open(fileobj=stream, mode='w:gz') as archive:
        entry = tarfile.TarInfo('source/' + name)
        entry.size, entry.mode = len(data), 0o644
        archive.addfile(entry, io.BytesIO(data))
    payload = stream.getvalue()
    manifest = {'commit': 'synthetic', 'version': '2.0.2', 'archive_url': 'https://example.com/source.tar.gz',
                'archive_sha256': source.sha256(payload)}
    return manifest, payload


def page(commands, **extra):
    return types.SimpleNamespace(stdout=json.dumps({'ok': True, 'data': {'commands': commands, **extra}}))


class SourceTests(unittest.TestCase):
    def test_receipt_pins_one_release_and_only_one_skill_is_discoverable(self):
        manifest = source.metadata()
        self.assertTrue(manifest['archive_url'].endswith(manifest['commit']))
        self.assertRegex(manifest['archive_sha256'], '^[0-9a-f]{64}$')
        self.assertEqual(list(ROOT.rglob('SKILL.md')), [ROOT / 'SKILL.md'])

    def test_needed_commands_come_from_what_lookup_uses(self):
        needed = source.needed()
        self.assertEqual(needed['twitter search'], 'read')
        self.assertIsNone(needed['twitter bookmarks'], 'extended, but no route relies on its access')
        self.assertNotIn('douyin lookup-read', needed, 'ships with lookup')
        self.assertNotIn('12306 orders', needed)

    def test_changed_archive_is_rejected(self):
        manifest, payload = archive_fixture()
        self.assertEqual(source.source_files(payload, manifest)['docs/guide.md'], b'Complete original guide.\n')
        with self.assertRaisesRegex(source.SourceError, 'archive_changed'):
            source.source_files(payload + b'changed', manifest)

    def test_contract_rejects_an_adapter_that_only_warns_when_it_cannot_load(self):
        broken = page([{'command': 'sample read', 'access': 'read'}])
        broken.stderr = "notice\n⚠  Failed to load module /synthetic/clis/sample/read.js: Cannot find module './helper.js'\n"
        with patch.object(source.subprocess, 'run', return_value=broken):
            with self.assertRaisesRegex(source.SourceError, 'adapter_load_failed: /synthetic/clis/sample/read.js'):
                source.contract('synthetic', {'sample read': 'read'})

    def test_parent_traversal_cannot_be_imported(self):
        manifest, payload = archive_fixture('../outside')
        with self.assertRaisesRegex(source.SourceError, 'unsafe_source_member'):
            source.source_files(payload, manifest)

    def test_download_is_verified_and_second_reference_uses_same_complete_source(self):
        manifest, payload = archive_fixture()
        with tempfile.TemporaryDirectory() as temporary, patch.dict(os.environ, XDG_CACHE_HOME=temporary), \
             patch.object(source.urllib.request, 'urlopen', return_value=io.BytesIO(payload)) as fetch, \
             patch.object(source, 'metadata', return_value=manifest):
            for _ in range(2):
                with contextlib.redirect_stdout(io.StringIO()) as output:
                    self.assertEqual(source.main(['reference', 'docs/guide.md']), 0)
                self.assertTrue(output.getvalue().endswith('Complete original guide.\n\n'))
            self.assertEqual(fetch.call_count, 1)
            cached = Path(temporary) / 'lookup/opencli/synthetic/source.tar.gz'
            cached.write_bytes(b'unknown user content')
            with self.assertRaisesRegex(source.SourceError, 'archive_changed'):
                source.cached_files(manifest)
            self.assertEqual(cached.read_bytes(), b'unknown user content')
            self.assertEqual(fetch.call_count, 1)

    def test_unknown_reference_never_downloads(self):
        manifest, _ = archive_fixture()
        with patch.object(source, 'metadata', return_value=manifest), \
             patch.object(source.urllib.request, 'urlopen') as fetch, \
             contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(source.main(['reference', '../private.md']), 78)
        fetch.assert_not_called()

    def test_reference_verifies_the_complete_archive_once_per_invocation(self):
        manifest, payload = archive_fixture()
        with tempfile.TemporaryDirectory() as temporary, patch.dict(os.environ, XDG_CACHE_HOME=temporary), \
             patch.object(source.urllib.request, 'urlopen', return_value=io.BytesIO(payload)), \
             patch.object(source, 'metadata', return_value=manifest), \
             patch.object(source, 'source_files', wraps=source.source_files) as verify:
            for _ in range(2):
                verify.reset_mock()
                with contextlib.redirect_stdout(io.StringIO()) as output:
                    self.assertEqual(source.main(['reference', 'docs/guide.md']), 0)
                self.assertIn('Complete original guide.', output.getvalue())
                self.assertEqual(verify.call_count, 1)

    def test_symlinked_cache_parent_is_rejected_without_download_or_external_write(self):
        manifest, payload = archive_fixture()
        with tempfile.TemporaryDirectory() as temporary, patch.dict(os.environ, XDG_CACHE_HOME=temporary), \
             patch.object(source.urllib.request, 'urlopen', return_value=io.BytesIO(payload)) as fetch:
            root = Path(temporary)
            outside = root / 'outside'
            outside.mkdir()
            (root / 'lookup').symlink_to(outside, target_is_directory=True)
            with self.assertRaisesRegex(source.SourceError, 'source_cache_symlink'):
                source.cached_files(manifest)
            fetch.assert_not_called()
            self.assertEqual(list(outside.iterdir()), [])

    def test_cache_file_created_during_download_is_never_overwritten(self):
        manifest, payload = archive_fixture()
        with tempfile.TemporaryDirectory() as temporary, patch.dict(os.environ, XDG_CACHE_HOME=temporary):
            target = Path(temporary) / 'lookup/opencli/synthetic/source.tar.gz'
            def concurrent_write(*args, **kwargs):
                target.parent.mkdir(parents=True)
                target.write_bytes(b'concurrent unknown content')
                return io.BytesIO(payload)
            with patch.object(source.urllib.request, 'urlopen', side_effect=concurrent_write):
                with self.assertRaisesRegex(source.SourceError, 'archive_changed'):
                    source.cached_files(manifest)
            self.assertEqual(target.read_bytes(), b'concurrent unknown content')
            self.assertEqual([path.name for path in target.parent.iterdir()], ['source.tar.gz'])

    def test_user_selected_cache_root_can_be_a_symlink(self):
        manifest, payload = archive_fixture()
        with tempfile.TemporaryDirectory() as temporary:
            actual = Path(temporary) / 'actual'
            actual.mkdir()
            configured = Path(temporary) / 'configured'
            configured.symlink_to(actual, target_is_directory=True)
            with patch.dict(os.environ, XDG_CACHE_HOME=str(configured)), \
                 patch.object(source.urllib.request, 'urlopen', return_value=io.BytesIO(payload)):
                self.assertEqual(source.cached_files(manifest)['docs/guide.md'], b'Complete original guide.\n')
            self.assertTrue((actual / 'lookup/opencli/synthetic/source.tar.gz').is_file())

    def test_concurrent_valid_cache_is_reused_and_temporary_file_is_removed(self):
        manifest, payload = archive_fixture()
        with tempfile.TemporaryDirectory() as temporary, patch.dict(os.environ, XDG_CACHE_HOME=temporary):
            target = Path(temporary) / 'lookup/opencli/synthetic/source.tar.gz'
            def concurrent_write(*args, **kwargs):
                target.parent.mkdir(parents=True)
                target.write_bytes(payload)
                return io.BytesIO(payload)
            with patch.object(source.urllib.request, 'urlopen', side_effect=concurrent_write):
                self.assertEqual(source.cached_files(manifest)['docs/guide.md'], b'Complete original guide.\n')
            self.assertEqual(target.read_bytes(), payload)
            self.assertEqual([path.name for path in target.parent.iterdir()], ['source.tar.gz'])

    def contract(self, expected, *pages, guides=source.GUIDES, text='---\nname: {}\n---\nFull native guide.'):
        listed = types.SimpleNamespace(stdout=json.dumps({'ok': True, 'data': [{'name': name} for name in guides]}))
        texts = [types.SimpleNamespace(stdout=text.format(name)) for name in guides]
        with patch.object(source.subprocess, 'run', side_effect=[*pages, listed, *texts]) as self.run_command:
            return source.contract('/synthetic/opencli', expected)

    def test_every_page_is_read_and_unrelated_commands_may_come_and_go(self):
        result = self.contract({'example read': 'read', 'skills read': None},
                               page([{'command': 'example read', 'access': 'read'}], total=4, nextOffset=1),
                               page([{'command': 'skills read'}, {'command': 'new action', 'access': 'write'},
                                     {'command': 'twitter brand-new', 'access': 'read'}], total=4))
        self.assertEqual((result['needed_commands'], result['actual_commands']), (2, 4))
        self.assertEqual(result['undecided_reads'], ['twitter/brand-new'])
        self.assertEqual(self.run_command.call_args_list[1].args[0],
                         ['/synthetic/opencli', 'list', '--limit', '100', '--offset', '1', '-f', 'json'])

    def test_missing_and_read_to_write_changes_are_rejected(self):
        for commands in ([], [{'command': 'example read', 'access': 'write'}]):
            with self.subTest(commands=commands), self.assertRaisesRegex(source.SourceError, 'example read'):
                self.contract({'example read': 'read'}, page(commands))

    def test_incomplete_or_stalled_pagination_is_rejected(self):
        for response in (page([], nextOffset=0), page([], total=1)):
            with self.assertRaisesRegex(source.SourceError, 'pagination'):
                self.contract({}, response)

    def test_upgrade_must_keep_every_native_execution_guide(self):
        registry = page([], total=0)
        self.assertTrue(self.contract({}, registry)['ok'])
        with self.assertRaisesRegex(source.SourceError, 'bundled_guides_missing:opencli-usage'):
            self.contract({}, registry, guides=source.GUIDES[:-1])
        with self.assertRaisesRegex(source.SourceError, 'bundled_guide_invalid'):
            self.contract({}, registry, text='truncated')


if __name__ == '__main__':
    unittest.main()
