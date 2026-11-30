"""Run test modules in parallel processes and print one summary.

Developer tool. Each test module runs as its own `python -m unittest MODULE`
process, several at a time, longest first (timings from the previous run are
kept in .local-state/test-timings.json). On Windows, run it under
tools/run_tests_hidden_desktop.py; child processes inherit the hidden desktop.

    python tools/run_tests_parallel.py                 # every test_*.py
    python tools/run_tests_parallel.py -j 6 test_e7_i18n test_e7_polish
    python tools/run_tests_parallel.py $(python tools/pick_tests.py main)

Exit status is 0 only when every module passed.
"""
import argparse
import json
import os
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
import re
import subprocess
import sys
import time

ROOT = Path(__file__).resolve().parent.parent
TIMINGS = ROOT / '.local-state' / 'test-timings.json'
SUMMARY = re.compile(r'^(Ran \d+ tests? in [\d.]+s|OK.*|FAILED.*)$', re.M)


def all_modules():
    return sorted(path.stem for path in ROOT.glob('test_*.py'))


def load_timings():
    try:
        return json.loads(TIMINGS.read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return {}


def save_timings(timings):
    try:
        TIMINGS.parent.mkdir(exist_ok=True)
        TIMINGS.write_text(json.dumps(timings, indent=1, sort_keys=True), encoding='utf-8')
    except OSError:
        pass


NO_TESTS = 5  # unittest's exit status when a module defines no TestCase
LIST_IDS = '''
import sys, unittest
def walk(suite):
    for test in suite:
        yield from walk(test) if isinstance(test, unittest.TestSuite) else [test.id()]
for test_id in walk(unittest.defaultTestLoader.loadTestsFromName(sys.argv[1])):
    print(test_id)
'''


def _run(python, args, name):
    env = dict(os.environ, PYTHONUNBUFFERED='1')
    # A per-job single-instance name, so parallel GUI tests never see each other's mutex.
    env['E7GUI_INSTANCE_NAME'] = f'E7GUITests-{name}-{os.getpid()}'
    return subprocess.run([python, *args], cwd=ROOT, env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                          text=True, encoding='utf-8', errors='replace')


def run_job(python, name):
    """Run one module or one test id. Script-style modules (checks under __main__) run as scripts."""
    started = time.monotonic()
    result = _run(python, ['-m', 'unittest', name], name)
    if result.returncode == NO_TESTS and '.' not in name:
        result = _run(python, [str(ROOT / f'{name}.py')], name)
    return name, result.returncode, time.monotonic() - started, result.stdout


def split_ids(python, module):
    """The test ids of a slow module, so they can run side by side."""
    result = _run(python, ['-c', LIST_IDS, module], module)
    ids = [line.strip() for line in result.stdout.splitlines() if line.strip().startswith(module + '.')]
    return ids if result.returncode == 0 and len(ids) > 1 else [module]


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument('modules', nargs='*', help='test modules (default: every test_*.py)')
    parser.add_argument('-j', '--jobs', type=int, default=min(6, os.cpu_count() or 2))
    parser.add_argument('--python', default=sys.executable)
    parser.add_argument('--split-over', type=float, default=60.0,
                        help='run modules slower than this (seconds, last run) one test at a time in parallel')
    args = parser.parse_args(argv)
    names = [name.strip() for name in args.modules if name.strip()]  # $(pick_tests) on Windows ends lines in \r
    modules = [name if name.startswith('tools.') else Path(name).stem for name in names] or all_modules()
    if not modules:
        print('No test modules to run.')
        return 0
    timings = load_timings()
    jobs = []
    for module in modules:
        jobs.extend(split_ids(args.python, module) if timings.get(module, 0) > args.split_over else [module])
    jobs.sort(key=lambda name: -timings.get(name, 60.0))  # unknown jobs go early
    started = time.monotonic()
    failed = []
    with ThreadPoolExecutor(max_workers=max(1, args.jobs)) as pool:
        futures = [pool.submit(run_job, args.python, job) for job in jobs]
        for future in as_completed(futures):
            module, code, seconds, output = future.result()
            timings[module] = round(seconds, 1)
            summary = ' '.join(SUMMARY.findall(output)) or f'exit {code}'
            print(f'{"PASS" if code == 0 else "FAIL"}  {module[:70]:<70} {seconds:6.1f}s  {summary}', flush=True)
            if code != 0:
                failed.append((module, output))
    for module in modules:  # a split module's time is the sum of its parts, so it stays split
        parts = [timings[job] for job in jobs if job.startswith(module + '.')]
        if parts:
            timings[module] = round(sum(parts), 1)
    save_timings(timings)
    for module, output in failed:
        print(f'\n===== {module} =====')
        print(output[-6000:])
    total = time.monotonic() - started
    print(f'\n{len(jobs) - len(failed)}/{len(jobs)} jobs ({len(modules)} modules) passed in {total:.0f}s '
          f'with {args.jobs} jobs.' + (f' Failed: {", ".join(m for m, _ in failed)}' if failed else ''))
    return 1 if failed else 0


if __name__ == '__main__':
    sys.exit(main())
