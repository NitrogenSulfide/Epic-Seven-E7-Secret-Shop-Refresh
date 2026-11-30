"""Print the test modules that cover what changed since a Git ref.

Developer tool for quick rounds; the full suite still runs before every
release candidate. A test module is picked when:
- it changed itself;
- it imports, directly or through other project modules, a changed module
  (a test of the GUI also covers every module the GUI imports);
- a locale file changed and the test uses e7_i18n or reads locales/.
Uncommitted and untracked files count as changed. A changed project module
that no test imports (run only as a script or subprocess) is reported on
stderr and counts as unsure.

    python tools/pick_tests.py            # since HEAD (uncommitted work only)
    python tools/pick_tests.py main       # everything on this branch
    python tools/pick_tests.py --all-if-unsure main

With --all-if-unsure, an unsure change (a build script, a module no test
imports) picks every module. Prints one module per line; nothing when
nothing applies.
"""
import argparse
import ast
from pathlib import Path
import subprocess
import sys

ROOT = Path(__file__).resolve().parent.parent
ALWAYS_WITH_LOCALES = ('test_e7_i18n', 'test_e7_engine_text')
IGNORED_PREFIXES = ('docs/', '.github/', 'scratch/')
IGNORED_SUFFIXES = ('.md',)


def changed_files(since):
    def git(*args):
        result = subprocess.run(['git', '-c', 'core.quotepath=false', *args], cwd=ROOT, capture_output=True,
                                text=True, encoding='utf-8', check=True)
        return [line.strip() for line in result.stdout.splitlines() if line.strip()]
    base = git('merge-base', since, 'HEAD')[0] if since != 'HEAD' else 'HEAD'
    names = set(git('diff', '--name-only', '--no-renames', base))  # a rename lists both paths
    names.update(git('ls-files', '--others', '--exclude-standard'))
    return sorted(name.replace('\\', '/') for name in names)


def imported_modules(path):
    try:
        tree = ast.parse(path.read_bytes())
    except (OSError, SyntaxError, ValueError):
        return set()
    found = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            found.update(alias.name.split('.')[0] for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module and not node.level:
            found.add(node.module.split('.')[0])
    return found


def reachable(imports, graph):
    """Every project module reachable from these imports."""
    seen, todo = set(), [name for name in imports if name in graph]
    while todo:
        name = todo.pop()
        if name not in seen:
            seen.add(name)
            todo.extend(child for child in graph[name] if child in graph and child not in seen)
    return seen


def test_files():
    files = {path.stem: path for path in ROOT.glob('test_*.py')}
    files.update({f'tools.{path.stem}': path for path in (ROOT / 'tools').glob('test_*.py')})
    return files


def pick(changed, *, all_if_unsure=False):
    graph = {path.stem: imported_modules(path) for path in ROOT.glob('*.py') if not path.stem.startswith('test_')}
    files = test_files()
    covers = {name: imported_modules(path) for name, path in files.items()}
    covers = {name: imports | reachable(imports, graph) for name, imports in covers.items()}
    picked, unsure = set(), False
    for name in changed:
        path = Path(name)
        if path.suffix == '.py' and (path.parent == Path('.') or path.parent == Path('tools')):
            dotted = path.stem if path.parent == Path('.') else f'tools.{path.stem}'
            if dotted in files:
                picked.add(dotted)
                continue
            module = path.stem
            hits = {test for test, imports in covers.items() if module in imports}
            if path.parent == Path('tools') and f'tools.test_{module}' in files:
                hits.add(f'tools.test_{module}')
            picked.update(hits)
            if not hits and path.parent == Path('.'):
                unsure = True
                print(f'pick_tests: no test imports {name}', file=sys.stderr)
        elif name.startswith('locales/'):
            picked.update(test for test, path in files.items()
                          if 'e7_i18n' in covers[test]
                          or 'locales' in path.read_text(encoding='utf-8-sig', errors='replace'))
            picked.update(test for test in ALWAYS_WITH_LOCALES if test in files)
        elif name.startswith(IGNORED_PREFIXES) or name.endswith(IGNORED_SUFFIXES) or name.startswith('tools/'):
            continue
        else:
            unsure = True
    if unsure and all_if_unsure:
        return sorted(files)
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
