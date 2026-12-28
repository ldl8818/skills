"""Deploying lookup's OpenCLI adapters and the update gates around them. Synthetic OpenCLI, no browser."""
import json
import os
from pathlib import Path
import shutil
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).parent))
import test_upstream  # noqa: E402

upstream, adapters = test_upstream.upstream, test_upstream.upstream.adapters
REGISTRY = """const all = new Map();
export const getRegistry = () => all;
export const cli = command => { all.set(command.site + '/' + command.name, command); return command; };
"""
SITE = """// Registered through cli() by extend().
import { extend } from '../_lookup/layer.js';
extend('demo/read', { scripts: [{ when: () => true, edit: [['read()', 'read(2)']] }] });
"""


class AdapterCase(unittest.TestCase):
    """A small adapter source, a synthetic OpenCLI package and a private HOME."""

    def setUp(self):
        self.base = Path(self.enterContext(tempfile.TemporaryDirectory(prefix='lookup-adapters-test-'))).resolve()
        self.source, self.home, self.package = self.base / 'adapters', self.base / 'home', self.base / 'package'
        shutil.copytree(adapters.SOURCE / '_lookup', self.source / '_lookup')
        self.write(self.source / 'demo/lookup.js', SITE)
        self.write(self.package / 'package.json', json.dumps({'type': 'module', 'exports': {
            './registry': './dist/src/registry-api.js', './errors': './dist/src/errors.js'}}))
        self.write(self.package / 'cli-manifest.json', json.dumps([{'site': 'demo', 'name': 'read'}]))
        self.write(self.package / 'dist/src/registry-api.js', REGISTRY)
        self.write(self.package / 'dist/src/errors.js', 'export class CommandExecutionError extends Error {}\n')
        self.write(self.package / 'clis/demo/read.js', "page.evaluate('read()');\n")
        self.live = self.home / '.opencli/clis'
        self.live.mkdir(parents=True)
        self.registry()
        self.enterContext(patch.object(adapters, 'SOURCE', self.source))
        self.enterContext(patch.dict(os.environ, HOME=str(self.home), CI='1'))
        self.store = upstream.Store(self.base / 'state')

    def write(self, path, text):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)
        return path

    def registry(self, description='Read [lookup]', warning='', output=None):
        page = {'ok': True, 'data': {'commands': [{'command': 'demo read', 'description': description}], 'total': 1}}
        self.binary = self.write(self.package / 'dist/src/main', f'#!{sys.executable}\nimport sys\n'
                                 'assert sys.argv[1:] == ["list", "--site", "demo", "--limit", "100", "-f", "json"]\n'
                                 f'print({(output or json.dumps(page))!r})\nsys.stderr.write({warning!r})\n')
        self.binary.chmod(0o700)


class DeployTests(AdapterCase):
    def test_install_deploys_reports_and_removes_files_it_no_longer_ships(self):
        old = self.write(self.source / 'demo/helper.js', '')
        self.assertEqual(adapters.install(self.store, self.binary)['commands'], 1)
        self.assertTrue((self.live / 'demo/helper.js').is_file())
        old.unlink()
        mine = self.write(self.live / 'demo/personal.js', '// a user file')
        adapters.install(self.store, self.binary)
        self.assertFalse((self.live / 'demo/helper.js').exists())
        self.assertEqual((self.live / 'demo/lookup.js').read_text(), SITE)
        self.assertTrue(mine.is_file())

    def test_copies_that_hide_adapters_stop_installation_until_moved_to_a_backup(self):
        copy = self.write(self.live / 'demo/read.js', '// an old whole-file copy')
        other = self.write(self.live / 'elsewhere/read.js', '// not a site lookup extends')
        with self.assertRaisesRegex(adapters.AdapterError, 'STOCK_COPIES_HIDE_ADAPTERS.*demo/read.js'):
            adapters.install(self.store, self.binary)
        self.assertTrue(copy.is_file())
        self.assertFalse((self.live / 'demo/lookup.js').exists())
        result = adapters.install(self.store, self.binary, replace=True)
        self.assertEqual(result['moved'], ['demo/read.js'])
        self.assertEqual((Path(result['backup']) / 'demo/read.js').read_text(), '// an old whole-file copy')
        self.assertTrue(other.is_file())

    def test_silent_load_failures_are_errors(self):
        for given, expected in (
                ({'description': 'Read'}, 'ADAPTER_NOT_ACTIVE:demo/read'),
                ({'warning': 'Failed to load module demo/lookup.js: x\n'}, 'ADAPTER_LOAD_FAILED:demo/lookup.js'),
                ({'output': '{"ok": false}'}, 'ADAPTER_REGISTRY_UNAVAILABLE:demo'),
                ({'output': '{"data": {"commands": [], "nextOffset": 100}}'}, 'ADAPTER_REGISTRY_INCOMPLETE:demo')):
            self.registry(**given)
            with self.subTest(expected=expected), self.assertRaisesRegex(adapters.AdapterError, expected):
                adapters.install(self.store, self.binary)
            self.assertEqual(self.store.read(adapters.RECEIPT), {})

    def test_dispatch_check_is_free_when_nothing_changed_and_repairs_drift(self):
        with patch.object(adapters, 'active', wraps=adapters.active) as active:
            adapters.ensure(self.store, self.binary, 'unrelated')
            self.assertEqual(active.call_count, 0)
            for _ in range(2):
                adapters.ensure(self.store, self.binary, 'demo')
            self.assertEqual(active.call_count, 1)
            (self.live / 'demo/lookup.js').write_text('// edited by hand')
            adapters.ensure(self.store, self.binary, 'demo')
            self.assertEqual((self.live / 'demo/lookup.js').read_text(), SITE)
            self.write(self.source / 'demo/lookup.js', SITE + '// updated\n')
            adapters.ensure(self.store, self.binary, 'demo')
            self.assertEqual(active.call_count, 3)
            self.write(self.live / 'demo/read.js', '// hides the adapter')
            with self.assertRaisesRegex(adapters.AdapterError, 'STOCK_COPIES'):
                adapters.ensure(self.store, self.binary, 'demo')


class FitTests(AdapterCase):
    def test_matching_release_passes_without_touching_the_user_directory(self):
        self.assertEqual(adapters.fit(self.binary), {'ok': True, 'commands': ['demo/read'], 'problems': [], 'unsigned': []})
        self.assertEqual(list(self.live.iterdir()), [])

    def test_changed_or_repeated_passage_names_the_command(self):
        for text in ("page.evaluate('load()');", "'read()'; 'read()';"):
            self.write(self.package / 'clis/demo/read.js', text)
            self.assertEqual(adapters.fit(self.binary)['problems'],
                             [{'command': 'demo/read', 'problem': 'stock script changed', 'passage': 'read()'}])

    def test_removed_stock_command_is_reported(self):
        self.write(self.package / 'cli-manifest.json', '[]')
        report = adapters.fit(self.binary)
        self.assertFalse(report['ok'])
        self.assertIn('no longer has demo/read', report['problems'][0]['problem'])

    def test_unknown_package_or_broken_layer_never_passes(self):
        with self.assertRaisesRegex(adapters.AdapterError, 'OPENCLI_PACKAGE_UNRECOGNIZED'):
            adapters.fit(self.write(self.base / 'loose/opencli', ''))
        self.write(self.source / '_lookup/layer.js', 'export const extensions = [')
        with self.assertRaisesRegex(adapters.AdapterError, 'ADAPTER_CHECK_FAILED'):
            adapters.fit(self.binary)


class LiveTests(AdapterCase):
    def runner(self, response):
        return self.write(self.base / 'runner.mjs', f'console.log({json.dumps(response)});')

    def test_a_live_case_needs_a_value_in_the_customized_field(self):
        rows = [{'quotes': None}, {'quotes': 0}]
        self.assertTrue(adapters.live_case('x-search', self.runner(json.dumps({'ok': True, 'data': rows})))['ok'])
        for response in (json.dumps({'ok': True, 'data': rows[:1]}), json.dumps({'ok': False, 'error': 'signed out'}), 'crashed'):
            result = adapters.live_case('x-search', self.runner(response))
            self.assertFalse(result['ok'])
            self.assertTrue(result['problem'])


    def test_a_live_case_that_hangs_or_cannot_start_is_a_failed_case_not_an_exception(self):
        slow = self.write(self.base / 'slow.mjs', 'setTimeout(() => {}, 20000);')
        self.assertEqual(adapters.live_case('x-search', slow, timeout=0.5)['problem'], 'TimeoutExpired')
        with patch.object(adapters.subprocess, 'run', side_effect=FileNotFoundError):
            self.assertFalse(adapters.live_case('x-search')['ok'])


class UpdateGateTests(test_upstream.UpdateTests):
    """The update lifecycle with real gate results instead of the permissive stubs."""

    def switch(self, live_requests=lambda _store, names=None: {}):
        with patch.object(upstream, 'latest', return_value=self.release), \
             patch.object(upstream, 'prepare_candidate', side_effect=self.candidate), \
             patch.object(upstream, 'live_requests', side_effect=live_requests):
            return upstream.update(self.store, 'opencli')

    def test_dispatch_checks_the_adapters_of_the_site_the_runner_names(self):
        for args, site in ((['--profile', 'fixture', 'twitter', 'search', 'x'], 'twitter'),
                           (['hackernews', 'search', 'youtube'], 'hackernews'), (['doctor'], '')):
            with self.subTest(args=args), patch.object(adapters, 'ensure') as ensure, \
                 patch.object(upstream.owned_process, 'call', return_value=0):
                self.assertEqual(upstream.use(self.store, str(self.baseline), args, site=site), 0)
                self.assertEqual(ensure.call_args.args[2], site)

    def test_changed_stock_script_keeps_the_current_version_and_lists_the_commands(self):
        problem = {'command': 'demo/read', 'problem': 'stock script changed', 'passage': 'read()'}
        with patch.object(adapters, 'fit', return_value={'ok': False, 'problems': [problem], 'commands': []}):
            result = self.switch()
        self.assertEqual((result['status'], result['reason']), ('manual_review', 'ADAPTERS_NEED_REVIEW'))
        self.assertEqual(result['problems'], [problem])
        self.assertEqual(Path(upstream.resolve_opencli(self.store)), self.baseline)

    def test_a_request_that_stopped_working_rolls_back_and_is_not_retried(self):
        answers = [{'x': {'ok': True}, 'down': {'ok': False}}, {'x': {'ok': False}}, {'x': {'ok': False}}]
        asked = []

        def live(_store, names=None):
            asked.append(names)
            return answers.pop(0)
        result = self.switch(live_requests=live)
        self.assertEqual((result['status'], result['regressions']), ('failed', ['x']))
        self.assertEqual(asked, [None, ['x'], ['x']], 'one retry, and only for requests that worked before')
        self.assertEqual(result['rollback']['status'], 'rolled_back')
        self.assertEqual(Path(upstream.resolve_opencli(self.store)), self.baseline)
        self.assertEqual(self.store.read('state.json')['failed_versions'], ['2.0.3'], 'recorded once')

    def test_a_site_that_was_already_down_or_recovers_does_not_block(self):
        answers = [{'x': {'ok': True}, 'down': {'ok': False}}, {'x': {'ok': False}}, {'x': {'ok': True}}]
        result = self.switch(live_requests=lambda _store, names=None: answers.pop(0))
        self.assertEqual(result['status'], 'updated')
        self.assertEqual(result['live']['after'], {'x': {'ok': True}})

    def test_tests_and_ci_never_send_live_requests(self):
        with patch.object(adapters, 'live') as live:
            self.assertEqual(upstream.live_requests(self.store), {})
            with patch.dict(os.environ, CI=''):
                self.assertEqual(upstream.live_requests(upstream.Store(self.base / 'elsewhere')), {})
        live.assert_not_called()


def load_tests(loader, _tests, _pattern):
    """The lifecycle cases UpdateGateTests inherits already run in test_upstream."""
    suite = unittest.TestSuite(map(loader.loadTestsFromTestCase, (DeployTests, FitTests, LiveTests)))
    suite.addTests(UpdateGateTests(name) for name in vars(UpdateGateTests) if name.startswith('test_'))
    return suite


if __name__ == '__main__':
    unittest.main()
