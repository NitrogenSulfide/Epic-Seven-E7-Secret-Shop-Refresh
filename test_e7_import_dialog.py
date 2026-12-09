"""GUI tests for ImportDialog: upfront shared-folder notice, inline feedback, no stacked messageboxes."""
from __future__ import annotations

from pathlib import Path
import tempfile
import tkinter as tk
from tkinter import messagebox
import unittest
from unittest.mock import patch

import e7_i18n
import e7_import_dialog as import_dialog
import e7_user_data as data


def _make_older_copy(folder):
    runtime = Path(folder) / 'runtime'
    runtime.mkdir(parents=True)
    (runtime / 'ShopRefreshGUI.ini').write_text('[GUI]\ncontrol_mode = Mouse\n', encoding='utf-8')
    (runtime / 'ADBconfig.ini').write_text('[Settings]\nbudget = 150\n', encoding='utf-8')
    return runtime


def _make_modern_copy(folder, version='0.2.11'):
    folder = Path(folder)
    (folder / 'runtime').mkdir(parents=True)
    (folder / 'e7_user_data.py').write_text('# 0.2.8+ shared settings\n', encoding='utf-8')
    (folder / 'VERSION').write_text(f'{version}\n', encoding='utf-8')
    return folder


class ImportDialogTests(unittest.TestCase):
    def setUp(self):
        try:
            self.root = tk.Tk()
        except tk.TclError:
            self.skipTest('no display')
        self.addCleanup(self.root.destroy)
        self.root.withdraw()
        self.temp = tempfile.TemporaryDirectory(prefix='e7 import dialog ')
        self.addCleanup(self.temp.cleanup)
        self.base = Path(self.temp.name)
        self.data_dir = self.base / 'LocalAppData' / 'E7 Secret Shop Refresh'
        self.data_dir.mkdir(parents=True)
        self.addCleanup(e7_i18n.set_locale, 'en')

    def _open_dialog(self, installs, *, startup=False):
        with patch.object(import_dialog.ImportDialog, 'deiconify'), \
                patch.object(import_dialog.ImportDialog, 'grab_set'), \
                patch.object(import_dialog.ImportDialog, 'focus_set'):
            dialog = import_dialog.ImportDialog(
                self.root, installs, startup=startup, scale=lambda v: v, data_dir=self.data_dir,
            )
        self.addCleanup(lambda: dialog.winfo_exists() and dialog.destroy())
        return dialog

    def test_empty_dialog_names_shared_folder_and_keeps_choose_folder(self):
        dialog = self._open_dialog([], startup=False)
        self.assertIn('0.2.8', dialog.shared_note_label.cget('text'))
        self.assertIn(str(self.data_dir), dialog.shared_note_label.cget('text'))
        self.assertIn('before 0.2.8', dialog.question_label.cget('text'))
        self.assertIsNone(dialog.import_button)
        self.assertTrue(dialog.choose_button.winfo_exists())
        self.assertEqual(dialog.feedback.get(), '')
        self.assertEqual(dialog.feedback_label.winfo_manager(), '')

    def test_choosing_modern_copy_or_unrelated_folder_shows_inline_message_without_messagebox(self):
        modern = _make_modern_copy(self.base / 'E7 Secret Shop Refresh (smooth 7ee6e07)')
        unrelated = self.base / 'RandomFolder'
        unrelated.mkdir()
        dialog = self._open_dialog([], startup=False)

        with patch.object(messagebox, 'showwarning') as warn, \
                patch.object(messagebox, 'showinfo') as info, \
                patch.object(messagebox, 'showerror') as err:
            # 1) Modern 0.2.8+ release folder -> inline shared-settings message, dialog stays open.
            with patch.object(import_dialog.filedialog, 'askdirectory', return_value=str(modern)):
                dialog.choose_button.invoke()
            self.assertTrue(dialog.winfo_exists())
            self.assertIsNone(dialog.choice)
            self.assertEqual(dialog.feedback.get(), e7_i18n.t('import_settings.already_shared'))
            self.assertEqual(dialog.feedback_label.winfo_manager(), 'grid')

            # 2) Modern 0.2.8+ runtime subfolder -> same inline shared-settings message.
            with patch.object(import_dialog.filedialog, 'askdirectory', return_value=str(modern / 'runtime')):
                dialog.choose_button.invoke()
            self.assertEqual(dialog.feedback.get(), e7_i18n.t('import_settings.already_shared'))

            # 3) Shared data_dir itself -> inline shared-settings message.
            (self.data_dir / 'ShopRefreshGUI.ini').write_text('[GUI]\n', encoding='utf-8')
            with patch.object(import_dialog.filedialog, 'askdirectory', return_value=str(self.data_dir)):
                dialog.choose_button.invoke()
            self.assertEqual(dialog.feedback.get(), e7_i18n.t('import_settings.already_shared'))

            # 4) Unrelated folder -> short inline not-an-older-copy message.
            with patch.object(import_dialog.filedialog, 'askdirectory', return_value=str(unrelated)):
                dialog.choose_button.invoke()
            self.assertTrue(dialog.winfo_exists())
            self.assertIsNone(dialog.choice)
            self.assertEqual(dialog.feedback.get(), e7_i18n.t('import_settings.not_an_older_copy'))
            self.assertEqual(dialog.feedback_label.winfo_manager(), 'grid')

            warn.assert_not_called()
            info.assert_not_called()
            err.assert_not_called()

    def test_choosing_older_copy_accepts_and_closes_without_messagebox(self):
        older = self.base / 'E7 0.2.7'
        _make_older_copy(older)
        dialog = self._open_dialog([], startup=False)
        with patch.object(messagebox, 'showwarning') as warn, \
                patch.object(messagebox, 'showinfo') as info, \
                patch.object(messagebox, 'showerror') as err, \
                patch.object(import_dialog.filedialog, 'askdirectory', return_value=str(older)):
            dialog.choose_button.invoke()
        self.assertFalse(dialog.winfo_exists())
        self.assertIsNotNone(dialog.choice)
        self.assertEqual(dialog.choice[0], 'import')
        self.assertEqual(dialog.choice[1].folder, older)
        warn.assert_not_called()
        info.assert_not_called()
        err.assert_not_called()

    def test_startup_mode_keeps_start_fresh_and_import_choices(self):
        # Empty startup dialog: Start fresh records ('fresh', None).
        fresh_dialog = self._open_dialog([], startup=True)
        self.assertEqual(fresh_dialog.close_button.cget('text'), e7_i18n.t('import_settings.start_fresh'))
        fresh_dialog.close_button.invoke()
        self.assertEqual(fresh_dialog.choice, ('fresh', None))
        self.assertFalse(fresh_dialog.winfo_exists())

        # Startup dialog with a discovered older install: Import returns ('import', install).
        older = self.base / 'E7 0.2.7'
        _make_older_copy(older)
        install = data.describe_install(older)
        import_dlg = self._open_dialog([install], startup=True)
        self.assertIsNotNone(import_dlg.import_button)
        import_dlg.import_button.invoke()
        self.assertEqual(import_dlg.choice, ('import', install))
        self.assertFalse(import_dlg.winfo_exists())

    def test_new_import_locale_keys_exist_in_en_and_pt_br(self):
        for key, kwargs in (
            ('import_settings.shared_note', {'folder': 'C:/AppData/E7'}),
            ('import_settings.already_shared', {}),
            ('import_settings.not_an_older_copy', {}),
            ('import_settings.none_found', {}),
            ('import_settings.choose_folder_hint', {}),
        ):
            en = e7_i18n.t(key, 'en', **kwargs)
            pt = e7_i18n.t(key, 'pt_BR', **kwargs)
            self.assertNotEqual(en, key)
            self.assertNotEqual(pt, key)
            self.assertNotEqual(en, pt)

    def test_grab_when_viewable_bounds_wait_when_x11_never_maps(self):
        class FakeUnmappedWindow:
            def __init__(self):
                self.grabbed = False
                self.updates = 0
                self.tk = self

            def call(self, *args):
                return 'x11'

            def state(self):
                return 'normal'

            def winfo_viewable(self):
                return False

            def winfo_exists(self):
                return True

            def update(self):
                self.updates += 1

            def grab_set(self):
                self.grabbed = True

        fake = FakeUnmappedWindow()
        result = import_dialog._grab_when_viewable(fake, timeout=0.05, step=0.01)
        self.assertFalse(result)
        self.assertFalse(fake.grabbed)
        self.assertGreater(fake.updates, 0)

    def test_grab_when_viewable_handles_window_destroyed_during_update(self):
        class ClosingWindow:
            def __init__(self):
                self.alive = True
                self.grabbed = False
                self.tk = self

            def call(self, *args):
                return 'x11'

            def state(self):
                return 'normal'

            def winfo_viewable(self):
                return False

            def winfo_exists(self):
                return self.alive

            def update(self):
                self.alive = False

            def grab_set(self):
                self.grabbed = True

        closing = ClosingWindow()
        self.assertFalse(import_dialog._grab_when_viewable(closing, timeout=0.2, step=0.01))
        self.assertFalse(closing.grabbed)


if __name__ == '__main__':
    unittest.main()
