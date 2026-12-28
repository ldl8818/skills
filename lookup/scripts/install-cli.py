#!/usr/bin/env python3
"""Install user-local command links. Existing unrelated commands are protected."""
import sys
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parent


def link(name, source, replaceable, home=None):
    target = (Path(home) if home is not None else Path.home()) / '.local/bin' / name
    if target.is_symlink() or target.exists():
        if target.is_symlink() and target.resolve() == source:
            return target
        if not (target.is_symlink() and replaceable(target)):
            raise RuntimeError(f'{name.upper()}_COMMAND_EXISTS: inspect its owner before replacing it')
        target.unlink()
    target.parent.mkdir(parents=True, exist_ok=True)
    target.symlink_to(source)
    return target


def install(home=None):
    return link('lookup', SCRIPTS / 'lookup', lambda target: False, home)


def install_opencli(home=None):
    """Make a typed `opencli` follow the same Space rule. npm's own files stay in place;
    reinstalling OpenCLI with npm may put its link back, so run this again afterwards."""
    stock = 'node_modules/@jackwener/opencli/dist/src/main.js'
    return link('opencli', SCRIPTS / 'opencli-run.mjs',
                lambda target: target.resolve().as_posix().endswith('/' + stock), home)


if __name__ == '__main__':
    print(install_opencli() if sys.argv[1:] == ['--opencli'] else install())
