"""Tests for tools/run_tests_parallel.py: script-style skips, the job timeout and seed timings."""
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
import run_tests_parallel as runner  # noqa: E402


class ScriptSkipTests(unittest.TestCase):
    def test_a_module_level_skiptest_traceback_is_a_skip(self):
        output = ('Traceback (most recent call last):\n  File "test_e7_shop_refresh_icons.py", line 11, in <module>\n'
                  "    raise unittest.SkipTest('Windows icon API test')\nunittest.case.SkipTest: Windows icon API test\n")
        self.assertEqual(runner.script_skip_reason(1, output), 'Windows icon API test')
        self.assertEqual(runner.script_skip_reason(1, 'SkipTest: \n'), 'skipped')

    def test_passes_and_other_failures_are_not_skips(self):
        self.assertIsNone(runner.script_skip_reason(0, 'unittest.case.SkipTest: ok but passed'))
        self.assertIsNone(runner.script_skip_reason(1, 'AssertionError: layout broke\n'))
        self.assertIsNone(runner.script_skip_reason(1, 'unittest.case.SkipTest: early\nValueError: later\n'))
        self.assertIsNone(runner.script_skip_reason(124, ''))

    def test_run_job_reports_a_skipped_script_as_passing(self):
        with tempfile.TemporaryDirectory() as folder:
            script = Path(folder) / 'test_windows_only.py'
            script.write_text("import unittest\nraise unittest.SkipTest('Windows only')\n", encoding='utf-8')
            with patch.object(runner, 'module_path', return_value=script):
                name, code, _seconds, output = runner.run_job(sys.executable, 'test_windows_only')
        self.assertEqual((name, code), ('test_windows_only', 0))
        self.assertEqual(output, 'SKIPPED (Windows only)')

    def test_a_failing_script_still_fails(self):
        with tempfile.TemporaryDirectory() as folder:
            script = Path(folder) / 'test_broken.py'
            script.write_text("raise SystemExit('layout problems')\n", encoding='utf-8')
            with patch.object(runner, 'module_path', return_value=script):
                _name, code, _seconds, output = runner.run_job(sys.executable, 'test_broken')
        self.assertEqual(code, 1)
        self.assertIn('layout problems', output)


class JobTimeoutTests(unittest.TestCase):
    def test_default_ci_and_explicit_values(self):
        self.assertEqual(runner.job_timeout({}), 1800)
        self.assertEqual(runner.job_timeout({'CI': 'true'}), 300)
        self.assertEqual(runner.job_timeout({'CI': 'true', 'E7_TEST_JOB_TIMEOUT': '600'}), 600)
        self.assertEqual(runner.job_timeout({'E7_TEST_JOB_TIMEOUT': '45.5'}), 45.5)
        for bad in ('', 'soon', '0', '-5'):
            self.assertEqual(runner.job_timeout({'E7_TEST_JOB_TIMEOUT': bad}), 1800)

    def test_a_hung_job_fails_after_the_timeout(self):
        with patch.object(runner, 'JOB_TIMEOUT', 1):
            result = runner._run(sys.executable, ['-c', 'import time; print("started", flush=True); time.sleep(30)'],
                                 'hung')
        self.assertEqual(result.returncode, 124)
        self.assertIn('Timed out after 1s', result.stdout)
        self.assertIsInstance(result, subprocess.CompletedProcess)


class TimingsTests(unittest.TestCase):
    def test_a_fresh_checkout_still_knows_the_slow_modules(self):
        with tempfile.TemporaryDirectory() as folder:
            with patch.object(runner, 'TIMINGS', Path(folder) / 'missing.json'):
                self.assertGreater(runner.load_timings()['test_e7_shared_flow'], 60)

    def test_saved_timings_override_the_seed(self):
        with tempfile.TemporaryDirectory() as folder:
            saved = Path(folder) / 'timings.json'
            saved.write_text('{"test_e7_shared_flow": 12.5, "test_e7_i18n": 3}', encoding='utf-8')
            with patch.object(runner, 'TIMINGS', saved):
                timings = runner.load_timings()
        self.assertEqual((timings['test_e7_shared_flow'], timings['test_e7_i18n']), (12.5, 3))


if __name__ == '__main__':
    unittest.main()
