"""Run the checks a branch must pass before it merges, in one command.

    python tools/premerge.py                  # compare with main, run the picked tests
    python tools/premerge.py origin/main --full -j 4
    python tools/premerge.py --skip test_e7_import_dialog

Steps, in order (every step runs; the exit status is 1 when any failed):
1. git diff --check against the merge base (whitespace errors, conflict markers);
2. python -m compileall -q over the project (skips .git, .venv, dist, build,
   scratch and .local-state);
3. the tests: tools/pick_tests.py --all-if-unsure BASE (or every module with
   --full), plus the translation-checker scenarios, through
   tools/run_tests_parallel.py.

GUI tests never use the real display. On Linux they run under `xvfb-run -a`
with single-threaded BLAS/OpenCV; on Windows under
tools/run_tests_hidden_desktop.py (not on CI runners, which have no user
desktop to protect). --skip leaves a module out (repeatable).
"""
import argparse
import os
from pathlib import Path
import shutil
import subprocess
import sys

ROOT = Path(__file__).resolve().parent.parent
TOOLS = ROOT / 'tools'
sys.path.insert(0, str(TOOLS))
import pick_tests  # noqa: E402
import run_tests_parallel  # noqa: E402

ALWAYS = ('tools.test_check_translation_pr',)
COMPILE_EXCLUDE = r'(^|[\\/])(\.git|\.venv|venv|dist|build|scratch|\.local-state)([\\/]|$)'
QUIET_THREADS = {'OPENBLAS_NUM_THREADS': '1', 'OMP_NUM_THREADS': '1', 'OPENCV_FOR_THREADS_NUM': '1',
                 'PYTHONDONTWRITEBYTECODE': '1'}
XVFB_SCREEN = '-screen 0 1920x1080x24'


def on_ci(environ=None):
    environ = os.environ if environ is None else environ
    return (environ.get('CI') or '').strip().lower() in ('1', 'true', 'yes')


def test_modules(base, *, full=False, skip=()):
    """The modules to run: picked (or all), plus ALWAYS, minus skip. Empty means nothing to test."""
    picked = run_tests_parallel.all_modules() if full else \
        pick_tests.pick(pick_tests.changed_files(base), all_if_unsure=True)
    skip = set(run_tests_parallel.normalise(skip))
    modules = [name for name in [*picked, *ALWAYS] if name not in skip]
    return list(dict.fromkeys(modules))


def test_command(modules, *, jobs=None, python=sys.executable, os_name=os.name, environ=None):
    """The runner command line and its environment, wrapped so no window reaches the user's desktop."""
    environ = dict(os.environ if environ is None else environ)
    runner = [python, str(TOOLS / 'run_tests_parallel.py'), *(['-j', str(jobs)] if jobs else []), *modules]
    if os_name == 'nt':
        if on_ci(environ):
            return runner, environ
        return [python, str(TOOLS / 'run_tests_hidden_desktop.py'), *runner], environ
    environ.update(QUIET_THREADS)
    return ['xvfb-run', '-a', '-s', XVFB_SCREEN, *runner], environ


def step(title, command, **kwargs):
    print(f'\n== {title}\n   {subprocess.list2cmdline(command)}', flush=True)
    code = subprocess.run(command, cwd=ROOT, **kwargs).returncode
    print(f'== {title}: {"ok" if code == 0 else f"FAILED (exit {code})"}', flush=True)
    return code == 0


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument('base', nargs='?', default='main', help='Git ref the branch merges into (default main)')
    parser.add_argument('--full', action='store_true', help='run every test module, not only the picked ones')
    parser.add_argument('--skip', action='append', default=[], metavar='MODULE', help='leave a test module out')
    parser.add_argument('-j', '--jobs', type=int, help='parallel test jobs (run_tests_parallel default)')
    args = parser.parse_args(argv)

    results = {}
    merge_base = subprocess.run(['git', 'merge-base', args.base, 'HEAD'], cwd=ROOT, capture_output=True,
                                text=True).stdout.strip()
    if not merge_base:
        print(f'premerge: no merge base between {args.base} and HEAD (fetch full history?)', file=sys.stderr)
        return 2
    results['diff check'] = step('git diff --check', ['git', 'diff', '--check', merge_base])
    results['compile'] = step('compileall', [sys.executable, '-m', 'compileall', '-q', '-x', COMPILE_EXCLUDE, '.'])

    modules = test_modules(args.base, full=args.full, skip=args.skip)
    command, environ = test_command(modules, jobs=args.jobs)
    if command[0] == 'xvfb-run' and not shutil.which('xvfb-run'):
        print('\npremerge: xvfb-run is missing (apt install xvfb); GUI tests never run on the real display.',
              file=sys.stderr)
        results['tests'] = False
    elif modules:
        results['tests'] = step(f'tests ({len(modules)} modules)', command, env=environ)

    print('\npremerge: ' + ', '.join(f'{name} {"ok" if ok else "FAILED"}' for name, ok in results.items())
          + (f' (skipped: {", ".join(args.skip)})' if args.skip else ''))
    return 0 if all(results.values()) else 1


if __name__ == '__main__':
    sys.exit(main())
