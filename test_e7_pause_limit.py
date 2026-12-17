"""Hermetic tests for configurable pause timeout (F12): engine, CLI, --verify, and GUI."""
import ast
import contextlib
import io
import json
import os
from pathlib import Path
import shutil
import sys
import tempfile
import time
from types import SimpleNamespace
import unittest
from unittest import mock
from unittest.mock import Mock, patch

from PIL import Image, ImageDraw

if os.name != 'nt' and 'winsound' not in sys.modules:
    import e7_sound
    sys.modules['winsound'] = e7_sound

import E7ADBShopRefresh as engine
import e7_background as bg
from e7_background_refresh import E7BackgroundShopRefresh, run_background_session
import e7_i18n
from e7_mouse_refresh import E7MouseShopRefresh, run_mouse_session
import e7_native_mouse as nm
from e7_native_mouse import (
    MAX_PAUSE_LIMIT,
    MIN_PAUSE_LIMIT,
    PAUSE_LIMIT,
    MouseRecheckRequired,
    MouseStopped,
    WindowsMouse,
    validate_pause_limit,
)
import e7_shop_refresh_gui as gui
from e7_windows_capture import GameWindow

PACKAGED_ASSETS = gui.ASSET_DIR
GAME_BG = gui.BackgroundTarget('Epic Seven (Steam)', 'Epic Seven (Steam)', 0xa600005, 777, (0, 0, 3840, 2016))
GAME_MOUSE = GameWindow(123, 456, 'Epic Seven', (0, 0, 1920, 1080))


def os_named(name):
    """Patch the GUI's os.name so a test takes one platform's branch on any host."""
    fake = mock.MagicMock(wraps=os)
    fake.name = name
    fake.environ = {k: v for k, v in os.environ.items() if k != 'E7_WINE_INPUT'}
    return patch.object(gui, 'os', fake)


class _FakeWindow:
    def __init__(self, size=(3840, 2016)):
        self._size = size
        self.problems = []
        self.image = Image.new('RGB', size, (40, 40, 40))
        self.image.paste((200, 180, 90), (100, 100, 600, 400))

    def size(self):
        return self._size

    def problem(self):
        return self.problems.pop(0) if self.problems else None

    def capture(self):
        return self.image


class _FakeWine:
    def __init__(self, size=(3840, 2016)):
        self.size, self.sent, self.closed = size, [], False

    def find(self):
        return 1234, *self.size

    def request(self, command, **_):
        self.sent.append(command)
        return 'ok'

    def close(self):
        self.closed = True


class PauseLimitCliAndVerifyTests(unittest.TestCase):
    def test_validate_pause_limit_accepts_bounds_and_rejects_invalid(self):
        for raw, expected in ((5, 5), ('5', 5), (10, 10), ('30', 30), (' 45 ', 45), ('007', 7), (99, 99), ('99', 99)):
            with self.subTest(raw=raw):
                self.assertEqual(validate_pause_limit(raw), expected)
        for bad in (4, '4', 100, '100', 120, '120', 0, '0', -5, '-5', 'x', '', '   ', '10.5', 10.5, True, False, None, '9' * 5000):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                validate_pause_limit(bad)

    def test_validate_pause_limit_key_accepts_digits_up_to_99_and_rejects_other_input(self):
        for ok in ('', '0', '5', '7', '42', '99'):
            with self.subTest(ok=ok):
                self.assertTrue(gui.validate_pause_limit_key(ok))
        for bad in ('a', '123', '100', '4.5', '-1', ' 5', '5 ', '4a', '+5'):
            with self.subTest(bad=bad):
                self.assertFalse(gui.validate_pause_limit_key(bad))

    def test_background_cli_accepts_5_and_99_defaults_to_10_and_rejects_bad(self):
        base = ['--background-session', '--budget', '3', '--delay', '.3', '--stop-key', 'esc', '--random-offset', 'no']
        for extra, expected in (([], 10), (['--pause-limit', '5'], 5), (['--pause-limit', '99'], 99)):
            with self.subTest(extra=extra), \
                    patch('e7_background_refresh.E7BackgroundShopRefresh') as session, \
                    patch('e7_background_refresh.threading.Thread'), \
                    contextlib.redirect_stdout(io.StringIO()):
                session.return_value.input_trace.enabled = False
                self.assertEqual(run_background_session(base + extra), 0)
            self.assertEqual(session.call_args.kwargs['pause_limit'], expected)
        for bad in ('4', '100', '120', 'x', '-1', '10.5'):
            with self.subTest(bad=bad), \
                    patch('e7_background_refresh.E7BackgroundShopRefresh') as session, \
                    contextlib.redirect_stderr(io.StringIO()):
                with self.assertRaises(SystemExit) as exited:
                    run_background_session(base + ['--pause-limit', bad])
            self.assertEqual(exited.exception.code, 2)
            session.assert_not_called()

    def test_mouse_cli_accepts_5_and_99_defaults_to_10_and_rejects_bad(self):
        window = json.dumps(dict(handle=123, pid=456, title='fake', rectangle=[0, 0, 1920, 1080]))
        base = ['--mouse-session', window, '--budget', '3', '--delay', '.3', '--stop-key', 'esc', '--random-offset', 'no']
        for extra, expected in (([], 10), (['--pause-limit', '5'], 5), (['--pause-limit', '99'], 99)):
            with self.subTest(extra=extra), \
                    patch('e7_mouse_refresh.E7MouseShopRefresh') as session, \
                    patch('e7_mouse_refresh.threading.Thread'), \
                    contextlib.redirect_stdout(io.StringIO()):
                session.return_value.input_trace.enabled = False
                self.assertEqual(run_mouse_session(base + extra), 0)
            self.assertEqual(session.call_args.kwargs['pause_limit'], expected)
        for bad in ('4', '100', '120', 'x', '-1', '10.5'):
            with self.subTest(bad=bad), \
                    patch('e7_mouse_refresh.E7MouseShopRefresh') as session, \
                    contextlib.redirect_stderr(io.StringIO()):
                with self.assertRaises(SystemExit) as exited:
                    run_mouse_session(base + ['--pause-limit', bad])
            self.assertEqual(exited.exception.code, 2)
            session.assert_not_called()

    def test_session_classes_forward_pause_limit_to_transports(self):
        def fake_base_init(instance, **settings):
            instance._session_metadata = {}

        with patch('e7_background_refresh.BackgroundGame') as bg_cls, \
                patch.object(engine.E7ADBShopRefresh, '__init__', fake_base_init):
            E7BackgroundShopRefresh(pause_limit=45, budget=12)
        self.assertEqual(bg_cls.call_args.kwargs['pause_limit'], 45)
        with patch('e7_mouse_refresh.WindowsMouse') as mouse_cls, \
                patch.object(engine.E7ADBShopRefresh, '__init__', fake_base_init):
            E7MouseShopRefresh(GAME_MOUSE, pause_limit=60, budget=12)
        self.assertEqual(mouse_cls.call_args.kwargs['pause_limit'], 60)

    def test_verify_line_advertises_pause_limit_v1(self):
        source = Path(engine.__file__).read_text(encoding='utf-8')
        main_block = ast.parse(source).body[-1]
        namespace = dict(vars(engine))
        with patch.object(sys, 'argv', ['E7ADBShopRefresh.py', '--verify']), \
                contextlib.redirect_stdout(io.StringIO()) as output:
            with self.assertRaises(SystemExit) as exited:
                exec(compile(ast.Module(body=main_block.body, type_ignores=[]), str(engine.__file__), 'exec'), namespace)
        self.assertEqual(exited.exception.code, 0)
        line = output.getvalue()
        self.assertIn('E7 engine:', line)
        self.assertIn('pause limit v1', line)
        self.assertIn('gold limit v1', line)


class PauseLimitTransportTests(unittest.TestCase):
    def make_background(self, **kwargs):
        window, wine = _FakeWindow(), _FakeWine()
        with contextlib.redirect_stdout(io.StringIO()):
            game = bg.BackgroundGame(lambda: True, window=window, wine=wine, **kwargs)
        return game, window, wine

    def make_mouse(self, **kwargs):
        target = GameWindow(123, 456, 'Epic Seven', (-3840, 20, 0, 2039))
        backend = Mock()
        backend.inspect.return_value = target
        backend.unobstructed.return_value = True
        backend.point_visible.return_value = True
        backend.visibility_problem = ''
        backend.visibility_details = None
        image = Image.new('RGB', (3840, 2019), '#202020')
        ImageDraw.Draw(image).rectangle((50, 50, 300, 300), fill='white')
        sender = Mock()
        mouse = WindowsMouse(target, lambda: True, backend=backend,
                             lookup=lambda _: 'EpicSeven.exe', sender=sender,
                             grabber=Mock(return_value=image), **kwargs)
        return mouse, backend, sender

    def test_default_constants_remain_10(self):
        self.assertEqual(bg.PAUSE_LIMIT, 10)
        self.assertEqual(nm.PAUSE_LIMIT, 10)
        self.assertEqual(gui.POINTER_PAUSE_LIMIT, 10)
        self.assertEqual((MIN_PAUSE_LIMIT, MAX_PAUSE_LIMIT, PAUSE_LIMIT), (5, 99, 10))

    def test_background_pause_uses_configured_limit_and_message_names_value(self):
        for limit, ticks in ((5, [0, 2, 4.9, 5]), (30, [0, 10, 20, 29.9, 30])):
            with self.subTest(limit=limit):
                game, window, wine = self.make_background(pause_limit=limit)
                self.assertEqual(game.pause_limit, limit)
                game.screenshot()
                window.problem = lambda: 'The game window is minimized or hidden.'
                clock = iter(ticks)
                with patch('builtins.print'), patch.object(bg.time, 'sleep'), \
                        patch.object(bg.time, 'monotonic', lambda: next(clock)):
                    with self.assertRaises(MouseStopped) as caught:
                        game.click(100, 100)
                self.assertIn(f'within {limit} seconds', str(caught.exception))
                self.assertEqual(wine.sent, [])
                # All earlier ticks were consumed before stopping at the limit.
                self.assertEqual(list(clock), [])

    def test_background_pause_resumes_past_10s_when_limit_is_higher(self):
        game, window, wine = self.make_background(pause_limit=30)
        game.screenshot()
        window.problems = ['Move your mouse off the game window'] * 2
        clock = iter([0, 12, 18])
        with patch('builtins.print'), patch.object(bg.time, 'sleep'), \
                patch.object(bg.time, 'monotonic', lambda: next(clock)):
            with self.assertRaises(MouseRecheckRequired):
                game.click(100, 100)
        self.assertEqual(wine.sent, [])

    def test_background_rejects_invalid_pause_limit(self):
        for bad in (4, 100, 120, 'x'):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                self.make_background(pause_limit=bad)

    def test_mouse_pause_uses_configured_limit_and_message_names_value(self):
        for limit, ticks in ((5, [0, 2, 4.9, 5]), (30, [0, 10, 20, 29.9, 30])):
            with self.subTest(limit=limit):
                mouse, backend, sender = self.make_mouse(pause_limit=limit)
                self.assertEqual(mouse.pause_limit, limit)
                mouse.screenshot()
                backend.unobstructed.return_value = False
                clock = iter(ticks)
                with patch('builtins.print'), patch.object(nm.time, 'sleep'), \
                        patch.object(nm.time, 'monotonic', lambda: next(clock)):
                    with self.assertRaises(MouseStopped) as caught:
                        mouse.click(960, 540)
                self.assertIn(f'focus did not return within {limit} seconds', str(caught.exception))
                sender.assert_not_called()
                self.assertEqual(list(clock), [])

    def test_mouse_pause_resumes_past_10s_when_limit_is_higher(self):
        mouse, backend, sender = self.make_mouse(pause_limit=30)
        mouse.screenshot()
        backend.unobstructed.side_effect = [False, False, True]
        clock = iter([0, 12, 18])
        with patch('builtins.print'), patch.object(nm.time, 'sleep'), \
                patch.object(nm.time, 'monotonic', lambda: next(clock)):
            with self.assertRaises(MouseRecheckRequired):
                mouse.click(960, 540)
        sender.assert_not_called()

    def test_mouse_rejects_invalid_pause_limit(self):
        for bad in (4, 100, 120, 'x'):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                self.make_mouse(pause_limit=bad)


class PauseLimitGuiTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        root = self.root = Path(self.temp.name)
        self.fake = root / 'E7ADBShopRefresh.py'
        self.fake.write_text('print("fake")\n', encoding='utf-8')
        (root / 'e7_wine_input.exe').write_bytes(b'MZ')
        (root / 'adb-assets/builtin-navigation').mkdir(parents=True)
        assets = root / 'assets'
        assets.mkdir()
        for name in ('start.wav', 'end.wav', 'friendship-points-heart.png'):
            shutil.copyfile(PACKAGED_ASSETS / name, assets / name)
        self.patches = [
            patch.object(gui, 'APP_DIR', root),
            patch.object(gui, 'DATA_DIR', None),
            patch.object(gui, 'CONFIG_FILE', root / 'ADBconfig.ini'),
            patch.object(gui, 'GUI_CONFIG_FILE', root / 'ShopRefreshGUI.ini'),
            patch.object(gui, 'ASSET_DIR', assets),
            patch.object(gui, 'HISTORY_FILE', root / 'history.csv'),
            patch.object(gui, 'ENGINE_EXE', self.fake),
            patch.object(gui, 'CONTROL_MODES', ('Background', 'Mouse', 'ADB')),
            patch.object(gui, 'DEFAULT_CONTROL_MODE', 'Background'),
            patch.object(gui, 'list_background_games', return_value=[GAME_BG]),
            patch.object(gui.RefreshGui, '_maybe_show_credits', lambda _: None),
            patch.object(gui.RefreshGui, 'refresh_devices', lambda _: None),
            patch.object(gui.system_theme, 'windows_prefers_dark', return_value=None),
            patch('winsound.PlaySound'),
            patch.object(gui, 'release_native_button'),
        ]
        for p in self.patches:
            p.start()
        self.app = gui.RefreshGui()
        self.app.withdraw()
        self.app._apply_mouse_windows([GAME_BG], '')

    def tearDown(self):
        e7_i18n.set_locale('en')
        self.app.destroy()
        for p in reversed(self.patches):
            p.stop()
        self.temp.cleanup()

    def _activity_messages(self):
        return [self.app.activity.item(item, 'values')[1] for item in self.app.activity.get_children()]

    def test_clamp_pause_limit_helper(self):
        cases = (
            ('5', 5), ('10', 10), ('30', 30), ('99', 99), (' 45 ', 45), ('007', 7),
            ('4', 5), ('0', 5), ('-5', 5), ('100', 99), ('120', 99), ('999999', 99), ('9' * 5000, 99),
            ('abc', 10), ('', 10), ('10.5', 10), ('50%', 10), ('--5', 10), (None, 10), (True, 10),
        )
        for raw, expected in cases:
            with self.subTest(raw=raw):
                self.assertEqual(gui.clamp_pause_limit(raw), expected)

    def test_spinbox_key_validation_allows_up_to_two_digits_and_rejects_paste(self):
        spin = self.app.pause_limit_spin
        self.assertEqual((float(spin.cget('from')), float(spin.cget('to'))), (5.0, 99.0))
        self.assertEqual(str(spin.cget('validate')), 'key')
        # Blank while editing is allowed.
        spin.delete(0, 'end')
        self.assertEqual(self.app.pause_limit.get(), '')
        # Valid 1- and 2-digit entries are accepted.
        spin.insert('end', '7')
        self.assertEqual(self.app.pause_limit.get(), '7')
        spin.delete(0, 'end')
        spin.insert('end', '42')
        self.assertEqual(self.app.pause_limit.get(), '42')
        # A 3rd digit is rejected.
        spin.insert('end', '3')
        self.assertEqual(self.app.pause_limit.get(), '42')
        # Non-digit or multi-char invalid paste is rejected.
        for bad in ('a', '123', '100', '4.5', '-1'):
            with self.subTest(bad=bad):
                spin.delete(0, 'end')
                spin.insert('end', bad)
                self.assertEqual(self.app.pause_limit.get(), '')

    def test_load_save_clamp_and_focus_out_revert(self):
        self.assertEqual(self.app.pause_limit.get(), '10')
        self.assertIn(self.app.pause_limit_spin, self.app.settings_widgets)
        self.assertIn('Mouse', self.app.pause_limit_hint.text())
        self.assertIn('Background', self.app.pause_limit_hint.text())
        self.assertIn('99', self.app.pause_limit_hint.text())
        self.assertNotIn('120', self.app.pause_limit_hint.text())

        # Save on change and reload.
        self.app.pause_limit.set('30')
        self.assertIn('pause_limit = 30', gui.GUI_CONFIG_FILE.read_text(encoding='utf-8'))
        self.app.pause_limit.set('10')
        self.assertIn('pause_limit = 10', gui.GUI_CONFIG_FILE.read_text(encoding='utf-8'))
        self.app.pause_limit.set('45')
        self.assertIn('pause_limit = 45', gui.GUI_CONFIG_FILE.read_text(encoding='utf-8'))

        # Invalid text does not overwrite the saved value and reverts on commit/focus-out.
        for bad in ('', 'abc', '4', '100'):
            with self.subTest(bad=bad):
                self.app.pause_limit.set(bad)
                self.assertIn('pause_limit = 45', gui.GUI_CONFIG_FILE.read_text(encoding='utf-8'))
                self.app._commit_pause_limit()
                self.assertEqual(self.app.pause_limit.get(), '45')

        # Loading from INI clamps to 5–99 (including legacy 120) and maps garbage to 10.
        for raw, expected in (('30', '30'), ('2', '5'), ('-10', '5'), ('120', '99'), ('999', '99'), ('garbage', '10'), ('50%', '10')):
            with self.subTest(raw=raw):
                gui.GUI_CONFIG_FILE.write_text(f'[GUI]\npause_limit = {raw}\n', encoding='utf-8')
                self.app._load_config()
                self.assertEqual(self.app.pause_limit.get(), expected)

        # Disabled while a session runs.
        self.app._set_controls(True)
        self.assertTrue(self.app.pause_limit_spin.instate(['disabled']))
        self.app._set_controls(False)
        self.assertFalse(self.app.pause_limit_spin.instate(['disabled']))

    def _launch_background(self, verify_stdout, *, pause_limit='30', platform='nt'):
        self.app.control_mode.set('Background')
        self.app._apply_mouse_windows([GAME_BG], '')
        self.app.pause_limit.set(pause_limit)
        verify = SimpleNamespace(returncode=0, stdout=verify_stdout)
        with os_named(platform), patch.object(gui, 'NO_WINDOW', 0), \
                patch.object(gui.subprocess, 'run', return_value=verify) as run_mock, \
                patch('e7_background.require_background_permissions'), \
                patch.object(gui, 'launch_engine', side_effect=OSError('test: not launched')) as launch:
            self.app._start_background_refresh()
        return launch.call_args.args[0], run_mock

    def _launch_mouse(self, verify_stdout, *, pause_limit='30'):
        self.app.control_mode.set('Mouse')
        self.app._apply_mouse_windows([GAME_MOUSE], '')
        self.app.pause_limit.set(pause_limit)
        verify = SimpleNamespace(returncode=0, stdout=verify_stdout)
        with patch.object(gui, 'verify_setup_engine'), \
                patch.object(gui, 'activate_native_target', return_value=GAME_MOUSE), \
                patch.object(gui.subprocess, 'run', return_value=verify) as run_mock, \
                patch.object(gui, 'launch_engine', side_effect=OSError('test: not launched')) as launch:
            self.app._start_mouse_refresh()
        return launch.call_args.args[0], run_mock

    def test_background_passes_pause_limit_only_when_verified_and_logs_only_when_non_default(self):
        # Engine advertises pause limit v1 -> passes --pause-limit 30, no fixed-limit note, one --verify call.
        args, run_mock = self._launch_background('E7 engine: background session v1; pause limit v1', pause_limit='30')
        self.assertEqual(args[args.index('--pause-limit') + 1], '30')
        self.assertEqual(self.app._session_pause_limit, 30)
        self.assertEqual(run_mock.call_count, 1)
        note = e7_i18n.t('settings.pause_limit_engine_fixed', 'en')
        self.assertNotIn(note, self.app.raw_output)
        self.assertNotIn(note, self._activity_messages())

        # Engine lacks pause limit v1 and value != 10 -> omits flag, starts anyway, logs one note.
        args, run_mock = self._launch_background('E7 engine: background session v1', pause_limit='30')
        self.assertNotIn('--pause-limit', args)
        self.assertEqual(self.app._session_pause_limit, 10)
        self.assertEqual(run_mock.call_count, 1)
        self.assertIn(note, self.app.raw_output)
        self.assertEqual(self._activity_messages().count(note), 1)

        # Engine lacks pause limit v1 and value == 10 -> omits flag, no note.
        args, run_mock = self._launch_background('E7 engine: background session v1', pause_limit='10')
        self.assertNotIn('--pause-limit', args)
        self.assertEqual(self.app._session_pause_limit, 10)
        self.assertNotIn(note, self.app.raw_output)
        self.assertNotIn(note, self._activity_messages())

        # POSIX Background runs one --verify check and handles pause limit the same way.
        args, run_mock = self._launch_background('E7 engine: background session v1; pause limit v1',
                                                 pause_limit='45', platform='posix')
        self.assertEqual(args[args.index('--pause-limit') + 1], '45')
        self.assertEqual(self.app._session_pause_limit, 45)
        self.assertEqual(run_mock.call_count, 1)

    def test_mouse_passes_pause_limit_only_when_verified_and_reuses_verify(self):
        base = 'E7 engine: window mouse v9; tap timing v2; global stop key v2'
        note = e7_i18n.t('settings.pause_limit_engine_fixed', 'en')

        args, run_mock = self._launch_mouse(base + '; pause limit v1', pause_limit='30')
        self.assertEqual(args[args.index('--pause-limit') + 1], '30')
        self.assertEqual(self.app._session_pause_limit, 30)
        self.assertEqual(run_mock.call_count, 1)
        self.assertNotIn(note, self.app.raw_output)

        args, run_mock = self._launch_mouse(base, pause_limit='30')
        self.assertNotIn('--pause-limit', args)
        self.assertEqual(self.app._session_pause_limit, 10)
        self.assertEqual(run_mock.call_count, 1)
        self.assertIn(note, self.app.raw_output)
        self.assertEqual(self._activity_messages().count(note), 1)

        args, run_mock = self._launch_mouse(base, pause_limit='10')
        self.assertNotIn('--pause-limit', args)
        self.assertEqual(self.app._session_pause_limit, 10)
        self.assertNotIn(note, self.app.raw_output)

    def test_pointer_alert_deadline_uses_effective_session_limit(self):
        reason = 'Move your mouse off the game window; background input pauses while the pointer is over it.'
        # Custom 30 s limit supported by engine -> countdown starts from 30 s.
        self._launch_background('E7 engine: background session v1; pause limit v1', pause_limit='30')
        self.app._background_run = True
        self.app._handle_line('E7GUI_MOUSE_PAUSED ' + json.dumps({'reason': reason}),
                              observed_at=time.monotonic() - 5.2)
        self.assertEqual(self.app.pointer_alert.get(), 'Mouse over the game · paused · stops in 25 s')
        self.app._handle_line('E7GUI_MOUSE_RESUMED')

        # Old engine lacking pause limit v1 -> effective limit stays 10 s despite user setting 30.
        self._launch_background('E7 engine: background session v1', pause_limit='30')
        self.app._background_run = True
        self.app._handle_line('E7GUI_MOUSE_PAUSED ' + json.dumps({'reason': reason}),
                              observed_at=time.monotonic() - 5.2)
        self.assertEqual(self.app.pointer_alert.get(), 'Mouse over the game · paused · stops in 5 s')
        self.app._handle_line('E7GUI_MOUSE_RESUMED')

    def test_pause_reason_change_preserves_original_deadline(self):
        hover = 'Move your mouse off the game window; background input pauses while the pointer is over it.'
        minimized = 'The game window is minimized or hidden.'
        self._launch_background('E7 engine: background session v1; pause limit v1', pause_limit='10')
        self.app._background_run = True
        now = time.monotonic()
        # Minimized 7 s ago, then pointer hovers over the restored window -> only ~3 s left, not a fresh 10 s.
        self.app._handle_line('E7GUI_MOUSE_PAUSED ' + json.dumps({'reason': minimized}), observed_at=now - 7.0)
        self.app._handle_line('E7GUI_MOUSE_PAUSED ' + json.dumps({'reason': hover}), observed_at=now)
        self.assertEqual(self.app.pointer_alert.get(), 'Mouse over the game · paused · stops in 3 s')
        # After resuming, a subsequent pause gets a fresh full countdown.
        self.app._handle_line('E7GUI_MOUSE_RESUMED')
        self.app._handle_line('E7GUI_MOUSE_PAUSED ' + json.dumps({'reason': hover}), observed_at=time.monotonic())
        self.assertEqual(self.app.pointer_alert.get(), 'Mouse over the game · paused · stops in 10 s')
        self.app._handle_line('E7GUI_MOUSE_RESUMED')

    def test_new_locale_keys_exist_in_en_and_pt_br(self):
        keys = ('settings.pause_limit', 'settings.pause_limit_hint', 'settings.pause_limit_engine_fixed')
        for key in keys:
            en = e7_i18n.t(key, 'en')
            pt = e7_i18n.t(key, 'pt_BR')
            self.assertNotEqual(en, key)
            self.assertNotEqual(pt, key)
            self.assertNotEqual(en, pt)
        for locale in ('en', 'pt_BR'):
            hint = e7_i18n.t('settings.pause_limit_hint', locale)
            self.assertIn('99', hint)
            self.assertNotIn('120', hint)


if __name__ == '__main__':
    unittest.main()
