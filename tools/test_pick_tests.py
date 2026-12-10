"""Tests for tools/pick_tests.py on a small throwaway project (no dependence on this repo's files)."""
import contextlib
import io
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
import pick_tests  # noqa: E402

FILES = {
    'e7_core.py': 'import json\n',
    'e7_widgets.py': 'import e7_core\n',
    'e7_gui.py': 'from e7_widgets import thing\nimport e7_i18n\n',
    'e7_i18n.py': '',
    'e7_script_only.py': '',  # started as a subprocess; no test imports it
    'test_e7_core.py': 'import e7_core\n',
    'test_e7_gui.py': 'import e7_gui\n',
    'test_e7_i18n.py': 'import json\n',  # always picked with locale changes
    'test_e7_engine_text.py': "PATH = 'locales/en.json'\n",
    'test_e7_unrelated.py': 'import os\n',
    'tools/check_translation_pr.py': '',
    'tools/test_check_translation_pr.py': 'import subprocess\n',
    'tools/pick_tests.py': '',
    'locales/en.json': '{}\n',
    'docs/BACKLOG.md': '',
}
ALL = ['test_e7_core', 'test_e7_engine_text', 'test_e7_gui', 'test_e7_i18n', 'test_e7_unrelated',
       'tools.test_check_translation_pr']


class PickTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        for name, text in FILES.items():
            path = self.root / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text, encoding='utf-8')
        root = patch.object(pick_tests, 'ROOT', self.root)
        root.start()
        self.addCleanup(root.stop)

    def pick(self, *changed, **options):
        with contextlib.redirect_stderr(io.StringIO()) as errors:
            picked = pick_tests.pick(list(changed), **options)
        self.errors = errors.getvalue()
        return picked

    def test_a_module_picks_every_test_that_reaches_it_through_imports(self):
        self.assertEqual(self.pick('e7_core.py'), ['test_e7_core', 'test_e7_gui'])  # e7_gui -> e7_widgets -> e7_core
        self.assertEqual(self.pick('e7_widgets.py'), ['test_e7_gui'])

    def test_a_changed_test_picks_itself(self):
        self.assertEqual(self.pick('test_e7_unrelated.py'), ['test_e7_unrelated'])
        self.assertEqual(self.pick('tools/test_check_translation_pr.py'), ['tools.test_check_translation_pr'])

    def test_a_tool_picks_its_own_test(self):
        self.assertEqual(self.pick('tools/check_translation_pr.py'), ['tools.test_check_translation_pr'])
        self.assertEqual(self.pick('tools/pick_tests.py'), [])  # no tools/test_pick_tests.py in this project

    def test_locales_pick_i18n_users_and_files_that_read_locales(self):
        self.assertEqual(self.pick('locales/pt_BR.json'), ['test_e7_engine_text', 'test_e7_gui', 'test_e7_i18n'])

    def test_docs_and_ci_files_pick_nothing_and_are_not_unsure(self):
        for name in ('docs/BACKLOG.md', 'README.md', '.github/workflows/tests.yml', 'scratch/notes.txt'):
            with self.subTest(name=name):
                self.assertEqual(self.pick(name, all_if_unsure=True), [])

    def test_unsure_changes_pick_everything_only_when_asked(self):
        self.assertEqual(self.pick('e7_script_only.py'), [])
        self.assertIn('no test imports e7_script_only.py', self.errors)
        self.assertEqual(self.pick('e7_script_only.py', all_if_unsure=True), ALL)
        self.assertEqual(self.pick('build_release.ps1', all_if_unsure=True), ALL)
        self.assertEqual(self.pick('build_release.ps1'), [])

    def test_several_changes_are_merged_and_sorted(self):
        self.assertEqual(self.pick('test_e7_unrelated.py', 'e7_core.py'),
                         ['test_e7_core', 'test_e7_gui', 'test_e7_unrelated'])


class ChangedFilesTests(unittest.TestCase):
    def git(self, *args):
        subprocess.run(['git', '-c', 'user.name=Test', '-c', 'user.email=test@example.invalid',
                        '-c', 'commit.gpgsign=false', *args],
                       cwd=self.root, check=True, capture_output=True)

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.git('init', '-q', '-b', 'main')
        for name in ('e7_core.py', 'test_e7_core.py', 'e7_old.py'):
            (self.root / name).write_text('import os\n', encoding='utf-8')
        self.git('add', '.')
        self.git('commit', '-q', '-m', 'base')
        self.git('checkout', '-q', '-b', 'feature')
        (self.root / 'e7_core.py').write_text('import sys\n', encoding='utf-8')
        self.git('mv', 'e7_old.py', 'e7_new.py')
        self.git('commit', '-q', '-am', 'branch work')
        (self.root / 'test_e7_core.py').write_text('import sys\n', encoding='utf-8')  # uncommitted
        (self.root / 'scratch.txt').write_text('untracked\n', encoding='utf-8')
        root = patch.object(pick_tests, 'ROOT', self.root)
        root.start()
        self.addCleanup(root.stop)

    def test_branch_changes_renames_uncommitted_and_untracked_files(self):
        self.assertEqual(pick_tests.changed_files('main'),
                         ['e7_core.py', 'e7_new.py', 'e7_old.py', 'scratch.txt', 'test_e7_core.py'])

    def test_head_lists_only_uncommitted_and_untracked_work(self):
        self.assertEqual(pick_tests.changed_files('HEAD'), ['scratch.txt', 'test_e7_core.py'])

    def test_windows_separators_from_git_are_normalised(self):
        outputs = iter(['abc123\n', 'tools\\check_translation_pr.py\n', 'new\\file.py\n'])
        def fake_run(args, **kwargs):
            return subprocess.CompletedProcess(args, 0, next(outputs), '')
        with patch.object(pick_tests.subprocess, 'run', fake_run):
            self.assertEqual(pick_tests.changed_files('main'), ['new/file.py', 'tools/check_translation_pr.py'])

    def test_main_prints_one_module_per_line(self):
        with contextlib.redirect_stdout(io.StringIO()) as out, contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(pick_tests.main(['main']), 0)
        self.assertEqual(out.getvalue().splitlines(), ['test_e7_core'])


if __name__ == '__main__':
    unittest.main()
