"""Deploy lookup's OpenCLI adapters and prove they are the ones that run. Standard library only.

`adapters/` in this repository is the only source. OpenCLI reads user adapters from
~/.opencli/clis, so the files are copied there; a changed source is copied again before the
next command. Stock OpenCLI files are never edited.
"""
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor

ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / 'adapters'
RECEIPT = 'adapters.json'
# Helper files written by lookup releases that still copied stock adapters.
RETIRED = ('twitter/engagement.js', 'xiaohongshu/engagement.js')
MARK = '[lookup]'  # Set by adapters/_lookup/layer.js.
EXTENDS = re.compile(r"^extend\('([a-z0-9-]+)/([a-z0-9-]+)'", re.M)


class AdapterError(ValueError):
    pass


def owned():
    """Relative names of every file lookup deploys."""
    return sorted(path.relative_to(SOURCE).as_posix() for path in SOURCE.rglob('*.js'))


def commands():
    return sorted('/'.join(match) for path in SOURCE.glob('*/lookup.js') for match in EXTENDS.findall(path.read_text()))


def sites():
    return {name.split('/')[0] for name in owned()} - {'_lookup'}


def live_directory(home=None):
    return Path(home or Path.home()) / '.opencli/clis'


def fingerprint(directory, names=None):
    directory = Path(directory)
    names = names if names is not None else sorted(
        path.relative_to(directory).as_posix() for path in directory.rglob('*.js')) if directory.is_dir() else []
    state = [(name, hashlib.sha256((directory / name).read_bytes()).hexdigest() if (directory / name).is_file() else None)
             for name in names]
    return hashlib.sha256(json.dumps(state).encode()).hexdigest()


def package_root(binary):
    for directory in Path(binary).resolve().parents:
        if (directory / 'cli-manifest.json').is_file():
            return directory
    raise AdapterError('OPENCLI_PACKAGE_UNRECOGNIZED')


def shadows(binary, home=None):
    """Whole-file copies that hide a stock file of a site lookup extends."""
    live, stock = live_directory(home), package_root(binary) / 'clis'
    if not live.is_dir():
        return []
    mine, covered = set(owned()), sites() | {'_shared'}
    names = (path.relative_to(live).as_posix() for path in live.rglob('*.js'))
    return sorted(name for name in names if name not in mine and name.split('/')[0] in covered
                  and ((stock / name).is_file() or name in RETIRED))


def deploy(home=None, previous=()):
    live = live_directory(home)
    names = owned()
    for name in names:
        source, target = SOURCE / name, live / name
        if target.is_file() and target.read_bytes() == source.read_bytes():
            continue
        target.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(dir=target.parent, prefix='.lookup-', delete=False) as stream:
            stream.write(source.read_bytes())
        os.chmod(stream.name, 0o644)
        os.replace(stream.name, target)
    for name in set(previous) - set(names):
        (live / name).unlink(missing_ok=True)
    return names


def replace_shadows(binary, backup, home=None):
    """Move the copies aside, keeping their layout for recovery."""
    moved = shadows(binary, home)
    for name in moved:
        target = Path(backup) / name
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.move(live_directory(home) / name, target)
    return moved


def active(binary, home=None):
    """Every extended command must be ours; OpenCLI only warns when a file fails to load."""
    env = dict(os.environ, CI='1', **({'HOME': str(home)} if home else {}))
    ours = set()
    for site in sorted({name.split('/')[0] for name in commands()}):
        result = subprocess.run([str(binary), 'list', '--site', site, '--limit', '100', '-f', 'json'],
                                env=env, text=True, capture_output=True, timeout=30)
        broken = [line for line in result.stderr.splitlines() if 'Failed to load module' in line]
        if broken:
            raise AdapterError('ADAPTER_LOAD_FAILED:' + broken[0].split('Failed to load module', 1)[1].strip())
        try:
            page = json.loads(result.stdout)['data']
            rows, more = page['commands'], page.get('nextOffset')
        except (ValueError, KeyError, TypeError) as error:
            raise AdapterError('ADAPTER_REGISTRY_UNAVAILABLE:' + site) from error
        if more is not None:
            raise AdapterError('ADAPTER_REGISTRY_INCOMPLETE:' + site)
        ours |= {row['command'].replace(' ', '/') for row in rows if row.get('description', '').endswith(MARK)}
    missing = sorted(set(commands()) - ours)
    if missing:
        raise AdapterError('ADAPTER_NOT_ACTIVE:' + ','.join(missing))
    return commands()


def fit(binary, node=None):
    """Compare the script passages our adapters change with this OpenCLI's own files, offline."""
    node = node or shutil.which('node')
    if not node:
        raise AdapterError('NODE_UNAVAILABLE')
    package = package_root(binary)
    with tempfile.TemporaryDirectory(prefix='lookup-adapters-') as temporary:
        runtime = Path(temporary)
        shutil.copytree(SOURCE, runtime / 'clis')
        (runtime / 'package.json').write_text('{"type": "module"}\n')
        link = runtime / 'node_modules/@jackwener/opencli'
        link.parent.mkdir(parents=True)
        link.symlink_to(package, target_is_directory=True)
        result = subprocess.run([node, str(ROOT / 'scripts/adapters-check.mjs'), str(package), str(runtime)],
                                text=True, capture_output=True, timeout=30)
    try:
        report = json.loads(result.stdout)
    except ValueError as error:
        raise AdapterError('ADAPTER_CHECK_FAILED:' + result.stderr.strip()[-300:]) from error
    if not report['problems'] and set(report['commands']) != set(commands()):
        raise AdapterError('ADAPTER_CHECK_INCOMPLETE')
    return report


def ensure(store, binary, site):
    """Before a command of an extended site: current files deployed, loaded and not hidden."""
    if site not in sites():
        return
    live = live_directory()
    state = {'binary': str(Path(binary).resolve()), 'source': fingerprint(SOURCE, owned()), 'live': fingerprint(live)}
    if store.read(RECEIPT).get('state') == state:
        return
    install(store, binary)


def install(store, binary, replace=False):
    with adapters_lock(store):
        backup = None
        if replace and shadows(binary):
            backup = Path(tempfile.mkdtemp(prefix='replaced-adapters-', dir=store.root))
            moved = replace_shadows(binary, backup)
        else:
            moved = []
        hidden = shadows(binary)
        if hidden:
            raise AdapterError('STOCK_COPIES_HIDE_ADAPTERS: run `python3 scripts/upstream.py adapters install --replace` '
                               'to move them to a backup: ' + ', '.join(hidden))
        names = deploy(previous=store.read(RECEIPT).get('files', []))
        extended = active(binary)
        store.write(RECEIPT, {'files': names, 'state': {
            'binary': str(Path(binary).resolve()), 'source': fingerprint(SOURCE, names),
            'live': fingerprint(live_directory())}})
        return {'status': 'installed', 'commands': len(extended), 'moved': moved,
                'backup': str(backup) if backup else None}


def adapters_lock(store):
    path = store.root / 'adapters.lock'
    if not path.exists():
        path.touch(mode=0o600)
    return store.lock('adapters')


# One read-only request per kind of customization. `field` must hold a value in some row.
LIVE = {
    'x-search': (['twitter', 'search', 'OpenAI', '--limit', '3'], 'quotes'),
    'x-posts': (['twitter', 'tweets', 'OpenAI', '--limit', '3'], 'bookmarks'),
    'xiaohongshu-filter': (['xiaohongshu', 'search', '露营', '--sort', 'latest', '--limit', '3'], 'published_at'),
    'youtube-captions': (['youtube', 'transcript', 'dQw4w9WgXcQ', '--mode', 'raw', '--lang', 'en'], 'text'),
    'bilibili-search': (['bilibili', 'search', 'Python 教程', '--limit', '3'], 'bvid'),
    'wechat-search': (['weixin', 'search', '人工智能', '--limit', '3'], 'author'),
}


def live_case(name, runner=None):
    args, field = LIVE[name]
    started = time.monotonic()
    result = subprocess.run([shutil.which('node') or 'node', str(runner or ROOT / 'scripts/opencli-run.mjs'), *args, '-f', 'json'],
                            env=dict(os.environ, CI='1'), text=True, capture_output=True, timeout=100)
    try:
        response = json.loads(result.stdout[result.stdout.index('{'):])
        rows = response.get('data') if response.get('ok') else None
        ok = isinstance(rows, list) and any(row.get(field) not in (None, '') for row in rows)
        problem = '' if ok else str(response.get('error') or f'no {field}')[:300]
    except ValueError:
        ok, problem = False, (result.stderr.strip() or 'no output')[-300:]
    return {'ok': ok, 'seconds': round(time.monotonic() - started, 1), **({} if ok else {'problem': problem})}


def live(names=None):
    """Real read-only requests. Sites run side by side, requests to one site one after another."""
    groups = {}
    for name in names if names is not None else LIVE:
        groups.setdefault(LIVE[name][0][0], []).append(name)

    def group(items):
        return {name: live_case(name) for name in items}
    with ThreadPoolExecutor(max_workers=3) as pool:
        return {name: value for result in pool.map(group, groups.values()) for name, value in result.items()}
