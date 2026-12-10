"""Tests for tools/premerge.py: which modules run and how they are kept off the user's desktop."""
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
import premerge  # noqa: E402


class ModuleTests(unittest.TestCase):
    def test_picked_modules_always_include_the_translation_checker(self):
        with patch.object(premerge.pick_tests, 'changed_files', return_value=['e7_core.py']), \
                patch.object(premerge.pick_tests, 'pick', return_value=['test_e7_a']) as pick:
            self.assertEqual(premerge.test_modules('main'), ['test_e7_a', 'tools.test_check_translation_pr'])
        pick.assert_called_once_with(['e7_core.py'], all_if_unsure=True)

    def test_full_and_skip(self):
        modules = ['test_e7_a', 'test_e7_import_dialog', 'tools.test_check_translation_pr']
        with patch.object(premerge.run_tests_parallel, 'all_modules', return_value=modules):
            self.assertEqual(premerge.test_modules('main', full=True, skip=['test_e7_import_dialog.py']),
                             ['test_e7_a', 'tools.test_check_translation_pr'])
            self.assertEqual(premerge.test_modules('main', full=True, skip=['tools/test_check_translation_pr.py',
                                                                            'test_e7_a', 'test_e7_import_dialog']),
                             [])


class CommandTests(unittest.TestCase):
    def test_linux_runs_under_xvfb_with_single_threaded_libraries(self):
        command, env = premerge.test_command(['test_e7_a'], jobs=2, python='py', os_name='posix', environ={})
        self.assertEqual(command[:4], ['xvfb-run', '-a', '-s', '-screen 0 1920x1080x24'])
        self.assertEqual(command[4:], ['py', str(premerge.TOOLS / 'run_tests_parallel.py'), '-j', '2', 'test_e7_a'])
        self.assertEqual(env['OPENBLAS_NUM_THREADS'], '1')
        self.assertEqual(env['PYTHONDONTWRITEBYTECODE'], '1')

    def test_windows_uses_the_hidden_desktop_except_on_ci(self):
        command, _ = premerge.test_command(['test_e7_a'], python='py', os_name='nt', environ={})
        self.assertEqual(command[:2], ['py', str(premerge.TOOLS / 'run_tests_hidden_desktop.py')])
        command, env = premerge.test_command(['test_e7_a'], python='py', os_name='nt', environ={'CI': 'true'})
        self.assertEqual(command, ['py', str(premerge.TOOLS / 'run_tests_parallel.py'), 'test_e7_a'])
        self.assertNotIn('OPENBLAS_NUM_THREADS', env)


if __name__ == '__main__':
    unittest.main()
