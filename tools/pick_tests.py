"""Print the test modules that cover what changed since a Git ref.

Developer tool for quick rounds; the full suite still runs before every
release candidate. A test module is picked when:
- it changed itself;
- it imports a changed e7_*/E7* module directly;
- a locale file changed (i18n and engine-text checks), or a module the GUI
  imports changed (test_e7_i18n checks every key in the GUI's t() calls).
Uncommitted and untracked files count as changed.

    python tools/pick_tests.py            # since HEAD (uncommitted work only)
    python tools/pick_tests.py main       # everything on this branch
    python tools/pick_tests.py --all-if-unsure main

With --all-if-unsure, a change to a file no rule covers (a build script, say)
picks every module. Prints one module per line; nothing when nothing applies.
"""
import argparse
import ast
from pathlib import Path
import subprocess
import sys

ROOT = Path(__file__).resolve().parent.parent
ALWAYS_WITH_LOCALES = ('test_e7_i18n', 'test_e7_engine_text')
IGNORED_PREFIXES = ('docs/', '.github/', 'scratch/', 'tools/', 'e7_gui_assets/')
IGNORED_SUFFIXES = ('.md', '.txt')


def changed_files(since):
    def git(*args):
        result = subprocess.run(['git', *args], cwd=ROOT, capture_output=True, text=True, check=True)
        return [line.strip() for line in result.stdout.splitlines() if line.strip()]
    base = git('merge-base', since, 'HEAD')[0] if since != 'HEAD' else 'HEAD'
    names = set(git('diff', '--name-only', base))
    names.update(git('ls-files', '--others', '--exclude-standard'))
    return sorted(name.replace('\\', '/') for name in names)


def imported_modules(path):
    try:
        tree = ast.parse(path.read_text(encoding='utf-8'))
    except (OSError, SyntaxError, UnicodeDecodeError):
        return set()
    found = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            found.update(alias.name.split('.')[0] for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module and not node.level:
            found.add(node.module.split('.')[0])
    return found


def pick(changed, *, all_if_unsure=False):
    tests = {path.stem: imported_modules(path) for path in ROOT.glob('test_*.py')}
    gui_imports = imported_modules(ROOT / 'e7_shop_refresh_gui.py') | {'e7_shop_refresh_gui'}
    picked, unsure = set(), False
    for name in changed:
        path = Path(name)
        if path.parent == Path('.') and path.suffix == '.py':
            module = path.stem
            if module.startswith('test_'):
                if module in tests:
                    picked.add(module)
                continue
            picked.update(test for test, imports in tests.items() if module in imports)
            if module in gui_imports:
                picked.add('test_e7_i18n')
        elif name.startswith('locales/'):
            picked.update(ALWAYS_WITH_LOCALES)
        elif name.startswith('tools/') and path.suffix == '.py':
            tool_test = f'test_{path.stem}'
            if (ROOT / 'tools' / f'{tool_test}.py').is_file():
                picked.add(f'tools.{tool_test}')
        elif name.startswith(IGNORED_PREFIXES) or name.endswith(IGNORED_SUFFIXES):
            continue
        else:
            unsure = True
    if unsure and all_if_unsure:
        return sorted(tests)
    return sorted(picked)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument('since', nargs='?', default='HEAD', help='Git ref to compare with (default HEAD)')
    parser.add_argument('--all-if-unsure', action='store_true')
    args = parser.parse_args(argv)
    for module in pick(changed_files(args.since), all_if_unsure=args.all_if_unsure):
        print(module)
    return 0


if __name__ == '__main__':
    sys.exit(main())
