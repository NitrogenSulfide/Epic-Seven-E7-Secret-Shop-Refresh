"""F9: the Background-only "Test recognition" button (a no-spend --dry-run session)."""
import ast
from contextlib import ExitStack
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import e7_shop_refresh_gui as gui
from e7_engine_text import engine_text
from e7_i18n import english_template

HERE = Path(__file__).resolve().parent


def _dry_run_complete_message():
    """The exact MouseStopped text clickRefresh raises in a dry run."""
    tree = ast.parse((HERE / 'e7_background_refresh.py').read_text(encoding='utf-8'))
    for node in ast.walk(tree):
        if isinstance(node, ast.FunctionDef) and node.name == 'clickRefresh':
            for call in ast.walk(node):
                if isinstance(call, ast.Call) and getattr(call.func, 'id', None) == 'MouseStopped':
                    return ast.literal_eval(call.args[0])
    raise AssertionError('clickRefresh MouseStopped message not found')


class EngineMessageTests(unittest.TestCase):
    def test_gui_constant_and_translation_match_the_engine_text(self):
        message = _dry_run_complete_message()
        self.assertTrue(message.startswith(gui.DRY_RUN_PASSED))
        self.assertEqual(english_template('engine.dry_run_complete'), message)
        self.assertNotEqual(engine_text(message, 'pt_BR'), message)


class Target:
    title = 'Epic Seven'
    handle = 1
    pid = 2
    rectangle = (0, 0, 1920, 1080)
    render_handle = 1


class FinishedProcess:
    returncode = 0

    def poll(self):
        return 0


class TestRecognitionGuiTests(unittest.TestCase):
    def setUp(self):
        self._stack = ExitStack()
        stack = self._stack
        root = Path(stack.enter_context(tempfile.TemporaryDirectory()))
        for name, value in (('APP_DIR', root), ('DATA_DIR', root), ('CONFIG_FILE', root / 'ADBconfig.ini'),
                            ('GUI_CONFIG_FILE', root / 'ShopRefreshGUI.ini'), ('HISTORY_FILE', root / 'history.csv')):
            stack.enter_context(patch.object(gui, name, value))
        for method in ('refresh_devices', '_maybe_show_credits', '_tidy_old_diagnostics'):
            stack.enter_context(patch.object(gui.RefreshGui, method))
        stack.enter_context(patch.object(
            gui.RefreshGui, '_configure_scaling', lambda self_app: setattr(self_app, 'ui_scale', 1.0)))
        stack.enter_context(patch.object(gui.system_theme, 'windows_prefers_dark', return_value=None))
        # The Windows mode list on every platform: elsewhere ADB would load as Background.
        stack.enter_context(patch.object(gui, 'CONTROL_MODES', ('Background', 'Mouse', 'ADB')))
        (root / 'ShopRefreshGUI.ini').write_text('[GUI]\ncontrol_mode = ADB\n', encoding='utf-8')
        self.app = gui.RefreshGui()
        self.app.withdraw()
        self.addCleanup(self._close)

    def _close(self):
        try:
            self.app.destroy()
        finally:
            self._stack.close()

    def _mode(self, mode):
        self.app.control_mode.set(mode)
        self.app._change_control_mode()

    def test_button_is_background_only_and_off_while_running(self):
        button = self.app.test_recognition_button
        self.assertTrue(button.instate(['disabled']))  # ADB startup, before any mode change
        self._mode('ADB')
        self.assertTrue(button.instate(['disabled']))
        self._mode('Mouse')
        self.assertTrue(button.instate(['disabled']))
        self._mode('Background')
        self.assertFalse(button.instate(['disabled']))
        self.app._set_controls(True)
        self.assertTrue(button.instate(['disabled']))
        self.app._set_controls(False)
        self.assertFalse(button.instate(['disabled']))

    def test_click_starts_a_background_dry_run_only_in_background(self):
        with patch.object(self.app, '_start_background_refresh') as start:
            self._mode('ADB')
            self.app._test_recognition()
            start.assert_not_called()
            self._mode('Background')
            self.app._test_recognition()
            start.assert_called_once_with(dry_run=True)

    def _launch_arguments(self, dry_run):
        self._mode('Background')
        settings = self.app._settings()
        with patch.object(gui, 'launch_engine', side_effect=OSError('test')) as launch, \
                patch.object(self.app, 'save_settings', side_effect=lambda value: value):
            self.app._begin_refresh(settings, mouse_target=Target(), verify_output='background session v1',
                                    dry_run=dry_run)
        return launch.call_args.args[0]

    def test_dry_run_flag_is_passed_only_for_a_test(self):
        self.assertIn('--dry-run', self._launch_arguments(True))
        self.assertTrue(self.app._dry_run_session)
        self.assertNotIn('--dry-run', self._launch_arguments(False))
        self.assertFalse(self.app._dry_run_session)

    def _finish_with(self, reason, *, dry_run):
        app = self.app
        app._dry_run_session = dry_run
        app._dry_run_passed = None
        app._mouse_failure = None
        app._session_started = True
        process = FinishedProcess()
        app.process = process
        app._finalized_run_id = None
        app.process_tree = None
        with patch.object(app, '_play_session_sound') as sound, patch.object(app, '_flash_taskbar'):
            app._handle_line('E7GUI_MOUSE_STOPPED ' + json.dumps({'reason': reason}))
            app._finish_process(process, app.run_id)
        return sound.call_args.args[0]

    def test_dry_run_complete_is_a_pass(self):
        sound = self._finish_with(_dry_run_complete_message(), dry_run=True)
        self.assertEqual(self.app.status.get(), 'Finished')
        self.assertEqual(sound, 'finished')
        self.assertIsNone(self.app._mouse_failure)

    def test_blocked_click_in_a_dry_run_still_needs_attention(self):
        self._finish_with('Dry run: an unexpected click was blocked. Nothing was spent.', dry_run=True)
        self.assertEqual(self.app.status.get(), 'Needs attention')

    def test_same_text_outside_a_dry_run_needs_attention(self):
        self._finish_with(_dry_run_complete_message(), dry_run=False)
        self.assertEqual(self.app.status.get(), 'Needs attention')

    def test_dry_run_does_not_shrink_to_compact_tracker(self):
        self._mode('Background')
        self.app.compact_tracker.set(True)
        self.app.run_settings = self.app._settings()
        self.app._native_mouse_run = False
        self.app._dry_run_session = True
        self.app._session_started = False
        with patch.object(self.app.tracker, 'enter') as enter, patch.object(self.app, '_play_session_sound'):
            self.app._engine_started()
        enter.assert_not_called()
        self.app._dry_run_session = False
        self.app._session_started = False
        with patch.object(self.app.tracker, 'enter') as enter, patch.object(self.app, '_play_session_sound'):
            self.app._engine_started()
        enter.assert_called_once()


if __name__ == '__main__':
    unittest.main()
