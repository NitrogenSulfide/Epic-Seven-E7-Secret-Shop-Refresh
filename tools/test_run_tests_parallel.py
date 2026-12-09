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
    def run_script(self, text, name='test_script'):
        with tempfile.TemporaryDirectory() as folder:
            script = Path(folder) / f'{name}.py'
            script.write_text(text, encoding='utf-8')
            (Path(folder) / 'sibling_helper.py').write_text('VALUE = 42\n', encoding='utf-8')
            with patch.object(runner, 'module_path', return_value=script):
                return runner.run_job(sys.executable, name)

    def test_a_real_skiptest_is_a_skip(self):
        name, code, _seconds, output = self.run_script(
            "import unittest\nraise unittest.SkipTest('Windows only')\n", 'test_windows_only')
        self.assertEqual((name, code, output), ('test_windows_only', 0, 'SKIPPED (Windows only)'))
        _name, code, _seconds, output = self.run_script(
            "import unittest\ndef main():\n    raise unittest.SkipTest('')\nif __name__ == '__main__':\n    main()\n")
        self.assertEqual((code, output), (0, 'SKIPPED (skipped)'))

    def test_a_skiptest_with_line_breaks_in_its_message_is_still_a_skip(self):
        _name, code, _seconds, output = self.run_script(
            "import unittest\nraise unittest.SkipTest('line1\\nline2\\r\\nline3\\u2028line4\\n')\n")
        self.assertEqual((code, output), (0, 'SKIPPED (line1 line2 line3 line4)'))

    def test_an_assertion_that_mentions_skiptest_still_fails(self):
        _name, code, _seconds, output = self.run_script(
            "error = AssertionError('layout failed')\n"
            "error.add_note('SkipTest: diagnostic examples mention this')\nraise error\n")
        self.assertEqual(code, 1)
        self.assertIn('layout failed', output)
        _name, code, _seconds, _output = self.run_script(
            "import sys\nprint('unittest.case.SkipTest: looks skipped')\nsys.exit(1)\n")
        self.assertEqual(code, 1)

    def test_a_script_cannot_fake_the_skip_status(self):
        _name, code, _seconds, output = self.run_script(
            "import os, sys\nprint('E7SCRIPTSKIP', os.environ.get('E7_SCRIPT_SKIP_TOKEN', 'guess'), 'fake')\n"
            f"sys.exit({runner.SCRIPT_SKIPPED})\n")
        self.assertEqual(code, runner.SCRIPT_SKIPPED)
        self.assertFalse(output.startswith('SKIPPED'))
        self.assertIsNone(runner.script_skip_reason(runner.SCRIPT_SKIPPED, 'E7SCRIPTSKIP abc reason', ''))
        self.assertIsNone(runner.script_skip_reason(1, 'E7SCRIPTSKIP abc reason', 'abc'))
        self.assertIsNone(runner.script_skip_reason(runner.SCRIPT_SKIPPED, 'E7SCRIPTSKIP abcd reason', 'abc'))
        self.assertEqual(runner.script_skip_reason(runner.SCRIPT_SKIPPED, 'out\nE7SCRIPTSKIP abc why', 'abc'), 'why')

    def test_scripts_run_as_main_with_their_folder_on_the_path(self):
        _name, code, _seconds, output = self.run_script(
            "import sys, sibling_helper\nassert __name__ == '__main__'\nassert sys.argv[1:] == []\n"
            "print('value', sibling_helper.VALUE)\n")
        self.assertEqual(code, 0, output)
        self.assertIn('value 42', output)

    def test_a_failing_script_still_fails(self):
        _name, code, _seconds, output = self.run_script("raise SystemExit('layout problems')\n", 'test_broken')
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
