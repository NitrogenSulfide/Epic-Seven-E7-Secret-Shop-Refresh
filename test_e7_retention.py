import os
from pathlib import Path
import tempfile
import unittest
import uuid

import e7_retention as retention

DAY = 86400
NOW = 2_000_000_000.0


def _log(folder, age_days, *, name=None):
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / (name or f'{int((NOW - age_days * DAY) * 1e9)}-{uuid.uuid4().hex}.log')
    path.write_text('log', encoding='utf-8')
    stamp = NOW - age_days * DAY
    os.utime(path, (stamp, stamp))
    return path


def _failure(root, age_days, files=('before.png', 'failure.json')):
    folder = root / 'mouse-failures' / uuid.uuid4().hex
    folder.mkdir(parents=True)
    stamp = NOW - age_days * DAY
    for name in files:
        (folder / name).write_bytes(b'x')
        os.utime(folder / name, (stamp, stamp))
    os.utime(folder, (stamp, stamp))
    return folder


class TidyDiagnosticsTests(unittest.TestCase):
    def setUp(self):
        self._temporary = tempfile.TemporaryDirectory()
        self.root = Path(self._temporary.name)

    def tearDown(self):
        self._temporary.cleanup()

    def tidy(self, **kw):
        return retention.tidy_diagnostics(self.root, now=NOW, **kw)

    def test_old_logs_go_but_newest_and_recent_stay(self):
        folder = self.root / 'mouse-session-logs'
        old = [_log(folder, 40 + i) for i in range(5)]
        recent = [_log(folder, i) for i in range(3)]
        removed, errors = self.tidy(keep_newest=2)
        self.assertEqual((removed, errors), (5, []))
        self.assertTrue(all(p.exists() for p in recent))
        self.assertFalse(any(p.exists() for p in old))

    def test_newest_are_kept_whatever_their_age(self):
        folder = self.root / 'background-session-logs'
        logs = [_log(folder, 100 + i) for i in range(25)]
        removed, _errors = self.tidy()
        self.assertEqual(removed, 5)
        self.assertTrue(all(p.exists() for p in logs[:20]))  # the 20 newest, though all are 100+ days old
        self.assertFalse(any(p.exists() for p in logs[20:]))

    def test_recent_items_stay_however_many(self):
        folder = self.root / 'input-session-logs'
        logs = [_log(folder, i / 1000) for i in range(250)]
        self.assertEqual(self.tidy(), (0, []))
        self.assertTrue(all(p.exists() for p in logs))

    def test_folder_swapped_after_collection_is_skipped(self):
        folder = self.root / 'mouse-session-logs'
        old = _log(folder, 90)
        real = retention._log_items
        def swap(path):
            items = real(path)
            # Simulate the folder changing identity between collection and deletion.
            original = retention._same_plain
            retention._same_plain = lambda *_args: False
            self.addCleanup(setattr, retention, '_same_plain', original)
            return items
        retention._log_items = swap
        self.addCleanup(setattr, retention, '_log_items', real)
        removed, errors = self.tidy(keep_newest=0)
        self.assertEqual(removed, 0)
        self.assertTrue(old.exists())
        self.assertTrue(any('changed during cleanup' in error for error in errors))

    def test_unknown_names_links_and_other_folders_are_left_alone(self):
        folder = self.root / 'mouse-session-logs'
        stranger = _log(folder, 90, name='notes.log')
        renamed = _log(folder, 90, name='123-abc.log')
        other = _log(self.root / 'crash-logs', 90)
        history = _log(self.root / 'ShopRefreshHistory', 90)
        removed, _errors = self.tidy(keep_newest=0)
        self.assertEqual(removed, 0)
        for path in (stranger, renamed, other, history):
            self.assertTrue(path.exists(), path)

    def test_failure_folders_with_only_pictures_and_json_are_removed(self):
        old = _failure(self.root, 60)
        odd = _failure(self.root, 60, files=('before.png', 'keep.txt'))
        nested = _failure(self.root, 60)
        (nested / 'inner').mkdir()
        recent = _failure(self.root, 1)
        removed, errors = self.tidy(keep_newest=0)
        self.assertEqual((removed, errors), (1, []))
        self.assertFalse(old.exists())
        for path in (odd, nested, recent):
            self.assertTrue(path.exists(), path)

    def test_one_unreadable_failure_folder_does_not_stop_the_rest(self):
        bad, good = _failure(self.root, 60), _failure(self.root, 60)
        real = retention._failure_item
        def flaky(entry):
            if entry.name == bad.name:
                raise PermissionError('in use')
            return real(entry)
        retention._failure_item = flaky
        self.addCleanup(setattr, retention, '_failure_item', real)
        self.assertEqual(self.tidy(keep_newest=0), (1, []))
        self.assertTrue(bad.exists())
        self.assertFalse(good.exists())

    def test_failure_age_uses_newest_file(self):
        folder = _failure(self.root, 60)
        stamp = NOW - DAY
        os.utime(folder / 'failure.json', (stamp, stamp))
        self.assertEqual(self.tidy(keep_newest=0)[0], 0)
        self.assertTrue(folder.exists())

    def test_protected_active_log_is_kept(self):
        folder = self.root / 'mouse-session-logs'
        active = _log(folder, 90)
        self.assertEqual(self.tidy(keep_newest=0, protect=(active, None))[0], 0)
        self.assertTrue(active.exists())

    @unittest.skipUnless(hasattr(os, 'symlink'), 'needs symlinks')
    def test_linked_folder_is_not_followed(self):
        outside = Path(tempfile.mkdtemp())
        try:
            target = _log(outside, 90)
            try:
                os.symlink(outside, self.root / 'mouse-session-logs', target_is_directory=True)
            except OSError:
                self.skipTest('symlinks not permitted')
            self.assertEqual(self.tidy(keep_newest=0)[0], 0)
            self.assertTrue(target.exists())
        finally:
            for child in outside.iterdir():
                child.unlink()
            outside.rmdir()

    @unittest.skipUnless(os.name == 'nt', 'Windows junctions')
    def test_junction_folder_and_junction_failure_are_not_followed(self):
        import _winapi
        outside = Path(tempfile.mkdtemp())
        pictures = Path(tempfile.mkdtemp())
        try:
            target = _log(outside, 90)
            _winapi.CreateJunction(str(outside), str(self.root / 'mouse-session-logs'))
            # A failure-shaped target (only old .png/.json), so only the link check protects it.
            stamp = NOW - 90 * DAY
            for name in ('before.png', 'failure.json'):
                (pictures / name).write_bytes(b'x')
                os.utime(pictures / name, (stamp, stamp))
            os.utime(pictures, (stamp, stamp))
            (self.root / 'mouse-failures').mkdir()
            linked = self.root / 'mouse-failures' / uuid.uuid4().hex
            _winapi.CreateJunction(str(pictures), str(linked))
            self.assertEqual(self.tidy(keep_newest=0)[0], 0)
            self.assertTrue(target.exists())
            self.assertTrue((pictures / 'before.png').exists() and (pictures / 'failure.json').exists())
        finally:
            for child in pictures.iterdir():
                child.unlink()
            pictures.rmdir()
            for child in (self.root / 'mouse-failures').iterdir() if (self.root / 'mouse-failures').exists() else ():
                os.rmdir(child)  # removes the junction itself, not its target
            if (self.root / 'mouse-session-logs').exists():
                os.rmdir(self.root / 'mouse-session-logs')
            for child in outside.iterdir():
                child.unlink()
            outside.rmdir()

    def test_missing_folders_are_fine(self):
        self.assertEqual(self.tidy(), (0, []))


class TidyDiagnosticsGuiTests(unittest.TestCase):
    def test_setting_loads_saves_and_gates_startup_tidy(self):
        import configparser
        from contextlib import ExitStack
        from unittest.mock import patch
        import e7_shop_refresh_gui as gui
        with tempfile.TemporaryDirectory() as temporary, ExitStack() as stack:
            root = Path(temporary)
            for name, value in (('APP_DIR', root), ('DATA_DIR', root), ('CONFIG_FILE', root / 'ADBconfig.ini'),
                                ('GUI_CONFIG_FILE', root / 'ShopRefreshGUI.ini'), ('HISTORY_FILE', root / 'history.csv')):
                stack.enter_context(patch.object(gui, name, value))
            for method in ('refresh_devices', '_change_control_mode', '_maybe_show_credits'):
                stack.enter_context(patch.object(gui.RefreshGui, method))
            stack.enter_context(patch.object(
                gui.RefreshGui, '_configure_scaling', lambda self_app: setattr(self_app, 'ui_scale', 1.0)))
            stack.enter_context(patch.object(gui.system_theme, 'windows_prefers_dark', return_value=None))
            tidy = stack.enter_context(patch.object(gui.retention, 'tidy_diagnostics', return_value=(2, ['x: busy'])))
            config = root / 'ShopRefreshGUI.ini'
            config.write_text('[GUI]\ncontrol_mode = ADB\n', encoding='utf-8')
            app = gui.RefreshGui()
            app.withdraw()
            try:
                self.assertTrue(app.tidy_diagnostics.get())  # on by default
                with patch.object(app, '_append_log') as log:
                    app._tidy_old_diagnostics()
                tidy.assert_called_once()
                self.assertEqual(tidy.call_args.args[0], root)
                self.assertEqual(log.call_count, 2)
                # Never while a session runs.
                tidy.reset_mock()
                app.process = type('P', (), {'poll': lambda self: None})()
                app._tidy_old_diagnostics()
                tidy.assert_not_called()
                app.process = None
                # Turned off: saved and honoured.
                app.tidy_diagnostics.set(False)
                app._save_tidy_preference()
                parser = configparser.ConfigParser()
                parser.read(config, encoding='utf-8')
                self.assertFalse(parser.getboolean('GUI', 'tidy_diagnostics'))
                app._tidy_old_diagnostics()
                tidy.assert_not_called()
            finally:
                app.destroy()
            config.write_text('[GUI]\ncontrol_mode = ADB\ntidy_diagnostics = maybe\n', encoding='utf-8')
            app = gui.RefreshGui()
            app.withdraw()
            try:
                self.assertTrue(app.tidy_diagnostics.get())
            finally:
                app.destroy()


if __name__ == '__main__':
    unittest.main()
