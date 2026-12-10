"""Run test modules in parallel processes and print one summary.

Developer tool. Each test module runs as its own `python -m unittest MODULE`
process, several at a time, longest first (timings from the previous run are
kept in .local-state/test-timings.json). Modules slower than --split-over
seconds run one test per process. Script-style checks (no TestCase, checks
under __main__) run as scripts. On Windows, run it under
tools/run_tests_hidden_desktop.py; child processes inherit the hidden desktop.

    python tools/run_tests_parallel.py                 # every test_*.py and tools/test_*.py
    python tools/run_tests_parallel.py -j 6 test_e7_i18n test_e7_polish.FollowSystemThemeTests
    python tools/run_tests_parallel.py $(python tools/pick_tests.py main)

With no modules (including an empty picker result) it runs the full suite.
A script-style module that ends on an uncaught unittest.SkipTest (a
Windows-only check elsewhere) counts as skipped; the script runs through a
small wrapper that catches that exception type, so no output text can fake it. Each job may run E7_TEST_JOB_TIMEOUT
seconds (default 1800, or 300 when CI is set) before it fails as hung.
Exit status is 0 only when every job passed or was skipped.
"""
import argparse
import json
import os
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
import re
import secrets
import subprocess
import sys
import time

ROOT = Path(__file__).resolve().parent.parent
TIMINGS = ROOT / '.local-state' / 'test-timings.json'
# Fallback timings for a fresh checkout (CI has no timings file), so the slowest module is
# still split per test instead of running whole against the per-job timeout.
SEED_TIMINGS = {'test_e7_shared_flow': 260.0, 'test_e7_input_trace': 40.0, 'test_e7_shop_refresh_gui': 36.0}
SUMMARY = re.compile(r'^(Ran \d+ tests? in [\d.]+s|OK.*|FAILED.*|NO TESTS RAN|SKIPPED.*)$', re.M)
NO_TESTS = 5  # unittest's exit status (Python 3.12+) when nothing was collected
# Script-style modules have no unittest runner, so they run under this wrapper: only a real,
# uncaught unittest.SkipTest gives the reserved exit status plus a line carrying this job's
# private token (a script exiting with that status, or printing such a line, cannot know it).
SCRIPT_SKIPPED = 75
SCRIPT_SKIP_TOKEN = 'E7_SCRIPT_SKIP_TOKEN'
SCRIPT_WRAPPER = f'''
import os, runpy, sys, unittest
path, token = sys.argv[1], os.environ.pop({SCRIPT_SKIP_TOKEN!r}, '')
sys.argv = [path]
sys.path[0] = os.path.dirname(os.path.abspath(path))  # as for python path
try:
    runpy.run_path(path, run_name='__main__')
except unittest.SkipTest as error:
    reason = ' '.join(str(error).split())  # one line, whatever line breaks the message holds
    print(f'E7SCRIPTSKIP {{token}} {{reason}}', flush=True)
    sys.exit({SCRIPT_SKIPPED})
'''


def job_timeout(environ=None):
    """Seconds one job may run before a hung GUI test fails it instead of stalling the run."""
    environ = os.environ if environ is None else environ
    try:
        value = float(environ.get('E7_TEST_JOB_TIMEOUT') or 0)
    except ValueError:
        value = 0
    if value > 0:
        return value
    return 300 if (environ.get('CI') or '').strip().lower() in ('1', 'true', 'yes') else 1800


JOB_TIMEOUT = job_timeout()
LIST_IDS = '''
import sys, unittest
def walk(suite):
    for test in suite:
        yield from walk(test) if isinstance(test, unittest.TestSuite) else [test.id()]
for test_id in walk(unittest.defaultTestLoader.loadTestsFromName(sys.argv[1])):
    print('E7TESTID', test_id)
'''


def all_modules():
    root = sorted(path.stem for path in ROOT.glob('test_*.py'))
    return root + sorted(f'tools.{path.stem}' for path in (ROOT / 'tools').glob('test_*.py'))


def module_path(name):
    return ROOT.joinpath(*name.split('.')).with_suffix('.py')


def is_script_style(name):
    """A test file with no TestCase: its checks run as a script (the layout matrix, the translation checker)."""
    try:
        text = module_path(name).read_text(encoding='utf-8-sig')
    except OSError:
        return False
    return 'TestCase' not in text


def load_timings():
    try:
        data = json.loads(TIMINGS.read_text(encoding='utf-8'))
    except (OSError, ValueError):
        data = {}
    return {**SEED_TIMINGS, **(data if isinstance(data, dict) else {})}


def save_timings(timings):
    try:
        TIMINGS.parent.mkdir(exist_ok=True)
        partial = TIMINGS.with_suffix(f'.{os.getpid()}.tmp')
        partial.write_text(json.dumps(timings, indent=1, sort_keys=True), encoding='utf-8')
        os.replace(partial, TIMINGS)
    except OSError:
        pass


def _run(python, args, name, merge=True, extra_env=None):
    env = dict(os.environ, PYTHONUNBUFFERED='1', **(extra_env or {}))
    # A per-job single-instance name, so parallel GUI tests never see each other's mutex.
    env['E7GUI_INSTANCE_NAME'] = f'E7GUITests-{name}-{os.getpid()}'
    try:
        return subprocess.run([python, *args], cwd=ROOT, env=env, stdout=subprocess.PIPE,
                              stderr=subprocess.STDOUT if merge else subprocess.DEVNULL,
                              text=True, encoding='utf-8', errors='replace', timeout=JOB_TIMEOUT)
    except subprocess.TimeoutExpired as error:
        output = error.stdout or ''
        if isinstance(output, bytes):
            output = output.decode('utf-8', 'replace')
        return subprocess.CompletedProcess(args, 124, output + f'\nTimed out after {JOB_TIMEOUT}s.')


def script_skip_reason(returncode, output, token):
    """The reason when the wrapper caught unittest.SkipTest for this job's token, else None."""
    if returncode != SCRIPT_SKIPPED or not token:
        return None
    lines = [line.strip() for line in (output or '').splitlines() if line.strip()]
    marker = f'E7SCRIPTSKIP {token}'
    if not lines or not (lines[-1] == marker or lines[-1].startswith(marker + ' ')):
        return None
    return lines[-1][len(marker):].strip() or 'skipped'


def run_job(python, name):
    """Run one module or one test id; a script-style module runs as a script."""
    started = time.monotonic()
    if is_script_style(name):
        token = secrets.token_hex(16)
        result = _run(python, ['-c', SCRIPT_WRAPPER, str(module_path(name))], name,
                      extra_env={SCRIPT_SKIP_TOKEN: token})
        reason = script_skip_reason(result.returncode, result.stdout, token)
        if reason is not None:
            result = subprocess.CompletedProcess(result.args, 0, f'SKIPPED ({reason})')
    else:
        result = _run(python, ['-m', 'unittest', name], name)
        if result.returncode == NO_TESTS:  # a module whose tests vanished is a failure, not a pass
            result = subprocess.CompletedProcess(result.args, 1, result.stdout + '\nNo tests were collected.')
    return name, result.returncode, time.monotonic() - started, result.stdout


def split_ids(python, module):
    """The test ids of a slow module, so they can run side by side; the whole module when unsure."""
    result = _run(python, ['-c', LIST_IDS, module], module, merge=False)
    ids = [line.split(' ', 1)[1].strip() for line in result.stdout.splitlines() if line.startswith('E7TESTID ')]
    addressable = all(test_id.startswith(module + '.') and '<locals>' not in test_id for test_id in ids)
    return ids if result.returncode == 0 and len(ids) > 1 and addressable else [module]


def normalise(names):
    modules = []
    for name in names:
        name = name.strip().replace('\\', '/')  # $(pick_tests) on Windows ends lines in \r
        if name.endswith('.py'):
            name = name[:-3]
        name = name.replace('/', '.')
        if name and name not in modules:
            modules.append(name)
    return modules


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument('modules', nargs='*', help='test modules or ids (default: the full suite)')
    parser.add_argument('-j', '--jobs', type=int, default=min(6, os.cpu_count() or 2))
    parser.add_argument('--python', default=sys.executable)
    parser.add_argument('--split-over', type=float, default=60.0,
                        help='run modules slower than this (seconds, last run) one test per process')
    args = parser.parse_args(argv)
    modules = normalise(args.modules) or all_modules()
    timings = load_timings()
    jobs = []
    for module in modules:
        split = timings.get(module, 0) > args.split_over and module.count('.') == 0 \
            and not is_script_style(module)
        jobs.extend(split_ids(args.python, module) if split else [module])
    jobs = list(dict.fromkeys(jobs))
    jobs.sort(key=lambda name: -timings.get(name, 60.0))  # unknown jobs go early
    started = time.monotonic()
    failed, skipped = [], []
    with ThreadPoolExecutor(max_workers=max(1, args.jobs)) as pool:
        futures = [pool.submit(run_job, args.python, job) for job in jobs]
        for future in as_completed(futures):
            name, code, seconds, output = future.result()
            timings[name] = round(seconds, 1)
            summary = ' '.join(SUMMARY.findall(output)) or f'exit {code}'
            label = 'FAIL' if code else 'SKIP' if output.startswith('SKIPPED') else 'PASS'
            # The whole name: split jobs differ only at the end, and it is what reruns one.
            print(f'{label}  {name:<70} {seconds:6.1f}s  {summary}', flush=True)
            if label == 'SKIP':
                skipped.append(name)
            if code != 0:
                failed.append((name, output))
    for module in modules:  # a split module's time is the sum of its parts, so it stays split
        parts = [timings[job] for job in jobs if job.startswith(module + '.')]
        if parts and module not in jobs:
            timings[module] = round(sum(parts), 1)
    save_timings(timings)
    for name, output in failed:
        print(f'\n===== {name} =====')
        print(output[-6000:])
    total = time.monotonic() - started
    print(f'\n{len(jobs) - len(failed) - len(skipped)}/{len(jobs)} jobs ({len(modules)} modules) passed'
          + (f', {len(skipped)} skipped' if skipped else '') + f' in {total:.0f}s with {args.jobs} jobs.'
          + (f' Failed: {", ".join(n for n, _ in failed)}' if failed else ''))
    return 1 if failed else 0


if __name__ == '__main__':
    sys.exit(main())
