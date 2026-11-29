import os
from pathlib import Path
import tempfile
import unittest
from unittest import mock

from PIL import Image

import e7_background as bg
from e7_native_mouse import MouseStopped, MouseRecheckRequired


class FakeWindow:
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


class FakeWine:
    def __init__(self, size=(3840, 2016)):
        self.size, self.sent, self.closed = size, [], False

    def find(self):
        return 1234, *self.size

    def request(self, command, **_):
        self.sent.append(command)
        return 'ok'

    def close(self):
        self.closed = True


def make(active=lambda: True, **kw):
    window, wine = kw.pop('window', FakeWindow()), kw.pop('wine', FakeWine())
    return bg.BackgroundGame(active, window=window, wine=wine), window, wine


class BackgroundGameTest(unittest.TestCase):
    def test_click_maps_game_space_to_client_pixels(self):
        game, _, wine = make()
        game.screenshot()
        self.assertEqual(game.click(960, 540), (1920, 1008))
        self.assertEqual(wine.sent, ['click 1920 1008'])

    def test_drag_sends_one_helper_command_with_duration(self):
        game, _, wine = make()
        game.screenshot()
        game.drag(1000, 800, 1000, 300, duration=.32)
        self.assertEqual(wine.sent, ['drag 2000 1493 2000 560 320'])

    def test_input_before_first_capture_is_refused(self):
        game, _, wine = make()
        with self.assertRaises(MouseStopped):
            game.click(10, 10)
        self.assertEqual(wine.sent, [])

    def test_out_of_range_and_bad_duration_are_refused(self):
        game, _, wine = make()
        game.screenshot()
        with self.assertRaises(MouseStopped):
            game.click(1920, 10)
        with self.assertRaises(MouseStopped):
            game.drag(0, 0, 10, 10, duration=2)
        self.assertEqual(wine.sent, [])

    def test_pause_then_resume_rechecks_instead_of_clicking(self):
        game, window, wine = make()
        game.screenshot()
        window.problems = ['Move your mouse off the game window']
        with mock.patch('builtins.print'), mock.patch.object(bg.time, 'sleep'):
            with self.assertRaises(MouseRecheckRequired):
                game.click(100, 100)
        self.assertEqual(wine.sent, [])
        self.assertEqual(game.pause_revision, 1)

    def test_pause_that_never_clears_stops(self):
        game, window, wine = make()
        game.screenshot()
        window.problem = lambda: 'The game window is minimized or hidden.'
        clock = iter(range(0, 100, 5))
        with mock.patch('builtins.print'), mock.patch.object(bg.time, 'sleep'), \
                mock.patch.object(bg.time, 'monotonic', lambda: next(clock)):
            with self.assertRaisesRegex(MouseStopped, 'minimized'):
                game.click(100, 100)
        self.assertEqual(wine.sent, [])

    def test_inactive_session_sends_nothing(self):
        game, _, wine = make(active=lambda: False)
        game.screenshot()  # capture before the session starts is allowed, as in Mouse mode
        with self.assertRaises(MouseStopped):
            game.click(5, 5)
        self.assertEqual(wine.sent, [])

    def test_resize_stops(self):
        game, window, wine = make()
        game.screenshot()
        window._size = (1920, 1080)
        with self.assertRaisesRegex(MouseStopped, 'resized'):
            game.click(5, 5)
        self.assertEqual(wine.sent, [])

    def test_minimized_window_pauses_instead_of_resize_stop(self):
        # Windows reports a 0 x 0 client area while minimized; that is a pause.
        game, window, wine = make()
        game.screenshot()
        window._size = (0, 0)
        states = iter(['The game window is minimized or hidden.']*3)
        def problem():
            reason = next(states, None)
            if reason is None:
                window._size = (3840, 2016)
            return reason
        window.problem = problem
        with mock.patch('builtins.print') as printed, mock.patch.object(bg.time, 'sleep'):
            with self.assertRaises(MouseRecheckRequired):
                game.click(100, 100)
        lines = [call.args[0] for call in printed.call_args_list]
        self.assertTrue(any(line.startswith('E7GUI_MOUSE_PAUSED') and 'minimized' in line for line in lines))
        self.assertFalse(any('resized' in line for line in lines))
        self.assertEqual(wine.sent, [])

    def test_pause_reason_change_is_announced_again(self):
        game, window, wine = make()
        game.screenshot()
        window.problems = ['The game window is minimized or hidden.']*2 + \
            ['Move your mouse off the game window; background input pauses while the pointer is over it.']*2
        with mock.patch('builtins.print') as printed, mock.patch.object(bg.time, 'sleep'):
            with self.assertRaises(MouseRecheckRequired):
                game.click(100, 100)
        paused = [call.args[0] for call in printed.call_args_list if call.args[0].startswith('E7GUI_MOUSE_PAUSED')]
        self.assertEqual(len(paused), 2)
        self.assertIn('minimized', paused[0])
        self.assertIn('Move your mouse', paused[1])
        self.assertEqual(game.pause_revision, 1)  # one pause, two reasons
        self.assertEqual(wine.sent, [])

    def test_wine_and_x_size_mismatch_is_refused(self):
        wine = FakeWine((1920, 1008))
        with self.assertRaisesRegex(ValueError, 'scaling'):
            make(wine=wine)
        self.assertTrue(wine.closed)

    def test_blank_capture_stops(self):
        window = FakeWindow()
        window.image = Image.new('RGB', window.size(), (0, 0, 0))
        game, _, _ = make(window=window)
        with self.assertRaisesRegex(MouseStopped, 'blank'):
            game.screenshot()

    def test_one_blank_capture_is_taken_again_before_stopping(self):
        window = FakeWindow()
        good = window.image
        frames = [Image.new('RGB', window.size(), (0, 0, 0)), good]
        window.capture = lambda: frames.pop(0) if len(frames) > 1 else frames[0]
        game, _, _ = make(window=window)
        with mock.patch('e7_background.time.sleep') as slept:
            self.assertIsNotNone(game.screenshot())
        slept.assert_any_call(.5)

    def test_letterboxed_client_is_cropped_to_16_by_9(self):
        window = FakeWindow((2000, 1080))
        window.image = Image.new('RGB', (2000, 1080), (0, 0, 0))
        window.image.paste((120, 120, 120), (40, 0, 1960, 1080))
        game, _, wine = make(window=window, wine=FakeWine((2000, 1080)))
        self.assertEqual(game.screenshot().size, (1920, 1080))
        game.click(0, 0)
        self.assertEqual(wine.sent, ['click 40 0'])


@unittest.skipIf(os.name == 'nt', 'Linux/Proton only')
class ProtonSessionTest(unittest.TestCase):
    def make_proc(self, root, pid, exe, env):
        (root/str(pid)).mkdir()
        os.symlink(exe, root/str(pid)/'exe')
        (root/str(pid)/'environ').write_bytes(b'\0'.join(f'{k}={v}'.encode() for k, v in env.items()))

    def test_finds_the_games_wineserver_and_proton_wine(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            files = tmp/'Proton - Experimental'/'files'
            (files/'bin').mkdir(parents=True); (files/'lib').mkdir()
            (files/'bin'/'wine').touch(); (files/'bin'/'wineserver').touch()
            proc = tmp/'proc'; proc.mkdir()
            self.make_proc(proc, 10, '/usr/bin/bash', {})
            self.make_proc(proc, 11, files/'bin'/'wineserver', {'WINEPREFIX': '/x/compatdata/999/pfx/'})
            self.make_proc(proc, 12, files/'bin'/'wineserver',
                           {'WINEPREFIX': '/x/compatdata/5019180/pfx/', 'WINEFSYNC': '1', 'SECRET': 'no'})
            session = bg.find_proton_session(proc=proc)
            self.assertEqual(session.wine, files/'bin'/'wine')
            self.assertEqual(session.prefix, Path('/x/compatdata/5019180/pfx'))
            self.assertEqual(session.env, {'WINEFSYNC': '1'})
            env = session.environment()
            self.assertEqual(env['WINEPREFIX'], '/x/compatdata/5019180/pfx')
            self.assertTrue(env['LD_LIBRARY_PATH'].startswith(str(files/'lib')))

    def test_reports_game_not_running(self):
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaisesRegex(ValueError, 'not running'):
                bg.find_proton_session(proc=Path(tmp))


class XGameWindowFindTest(unittest.TestCase):
    def tree(self, *names):
        def node(cls=(), name=None, children=()):
            w = mock.Mock(); w.get_wm_class.return_value = cls; w.get_wm_name.return_value = name
            w.query_tree.return_value.children = list(children); return w
        games = [node(('steam_app_5019180',), n) for n in names]
        finder = object.__new__(bg.XGameWindow)
        finder.app_class, finder.root = 'steam_app_5019180', node(children=[node(children=[g]) for g in games])
        return finder, games

    def test_single_game_window_is_found(self):
        finder, games = self.tree('Epic Seven', 'Steam')
        self.assertIs(finder._find(), games[0])

    def test_two_game_windows_are_refused(self):
        finder, _ = self.tree('Epic Seven', 'Epic Seven')
        with self.assertRaisesRegex(ValueError, 'More than one'):
            finder._find()


@unittest.skipIf(os.name == 'nt', 'Linux/Proton only')
class WineInputTest(unittest.TestCase):
    def test_error_replies_become_mouse_stopped(self):
        class Proc:
            def __init__(self, *a, **k):
                import io
                self.stdin, self.stdout = io.StringIO(), None
            def poll(self):
                return None
        wine = bg.WineInput(bg.ProtonSession(Path('/w/bin/wine'), Path('/p')), helper='h.exe', popen=Proc)
        r, w = os.pipe()
        wine.process.stdout = os.fdopen(r)
        os.write(w, b'err game window is minimized\n'); os.close(w)
        with self.assertRaisesRegex(MouseStopped, 'minimized'):
            wine.request('click 1 1')
        wine.process.stdout.close()
        self.assertEqual(wine.process.stdin.getvalue(), 'click 1 1\n')


class WindowsHelperPipeTest(unittest.TestCase):
    """The Windows path: helper run directly, replies read by a thread."""
    SCRIPT = (
        'import sys, time\n'
        'for line in sys.stdin:\n'
        '    word = line.split()[0]\n'
        '    if word == "slow": time.sleep(5)\n'
        '    print("ok" if word != "find" else "window 1 3840 2019", flush=True)\n')

    def start(self):
        import sys
        def popen(command, **options):
            if os.name != 'nt':
                options.pop('creationflags', None)
            return bg.subprocess.Popen([sys.executable, '-c', self.SCRIPT], **options)
        wine = bg.WineInput(None, helper='e7_wine_input.exe', timeout=2, popen=popen)
        wine._use_select = False
        self.addCleanup(wine.close)
        return wine

    def test_replies_arrive_through_the_reader_thread(self):
        wine = self.start()
        self.assertEqual(wine.request('find'), 'window 1 3840 2019')
        self.assertEqual(wine.request('click 5 5'), 'ok')

    def test_late_reply_stops_and_kills_the_helper(self):
        wine = self.start()
        with self.assertRaisesRegex(MouseStopped, 'did not answer "slow"'):
            wine.request('slow', timeout=0.3)
        wine.process.wait(5)
        with self.assertRaisesRegex(MouseStopped, 'exited'):
            wine.request('click 1 1')


class WindowsPointerTest(unittest.TestCase):
    """Any pointer over the game pauses, windowed or fullscreen: the game cancels
    a background click while the real pointer rests on it."""
    GAME, OTHER = 0x100, 0x200

    def window(self):
        import ctypes
        from ctypes import wintypes
        test = self
        class User:
            cursor, over = (10, 10), True
            def IsWindow(self, h): return True
            def IsIconic(self, h): return False
            def IsWindowVisible(self, h): return True
            def GetCursorPos(self, ref):
                ref._obj.x, ref._obj.y = self.cursor; return True
            def WindowFromPoint(self, point): return test.GAME if self.over else test.OTHER
            def GetAncestor(self, h, flag): return h
            # window_rect is the client area in screen coordinates.
            monitor, window_rect = (0, 0, 1920, 1080), (0, 0, 1920, 1080)
            def MonitorFromWindow(self, h, flag): return 1
            def GetMonitorInfoW(self, monitor, ref):
                info = ref._obj
                info.rcMonitor.left, info.rcMonitor.top, info.rcMonitor.right, info.rcMonitor.bottom = self.monitor
                return True
            def GetClientRect(self, h, ref):
                left, top, right, bottom = self.window_rect
                ref._obj.left, ref._obj.top, ref._obj.right, ref._obj.bottom = 0, 0, right-left, bottom-top; return True
            def ClientToScreen(self, h, ref):
                ref._obj.x, ref._obj.y = self.window_rect[:2]; return True
        window = object.__new__(bg.WinGameWindow)
        window.ctypes, window.w, window.user, window.hwnd = ctypes, wintypes, User(), self.GAME
        window.user.over = True
        return window

    def test_still_pointer_over_a_fullscreen_game_pauses(self):
        # Orlando 2026-11-14, STOVE 1920 x 1080 fullscreen: a still cursor on
        # the game made three shop-icon clicks do nothing.
        window = self.window()
        for _ in range(2):
            self.assertTrue(window.problem().startswith('Move your mouse off the game window'))
        window.user.over = False
        self.assertIsNone(window.problem())

    def test_moving_pointer_over_another_window_does_not_pause(self):
        window = self.window()
        window.user.over = False
        window.problem()
        window.user.cursor = (40, 40)
        self.assertIsNone(window.problem())

    def test_still_pointer_over_a_windowed_game_pauses(self):
        # Maximized: the client sits below the title bar (taskbar shown or auto-hidden).
        for rect in ((0, 23, 1920, 1032), (0, 23, 1920, 1080), (200, 100, 1160, 640)):
            with self.subTest(rect=rect):
                window = self.window()
                window.user.window_rect = rect
                self.assertTrue(window.problem().startswith('Move your mouse off the game window'))
                window.user.over = False
                self.assertIsNone(window.problem())

    def test_pointer_on_another_monitor_or_window_does_not_pause(self):
        window = self.window()
        window.user.monitor = window.user.window_rect = (1920, 0, 5760, 2160)
        window.user.over = False
        self.assertIsNone(window.problem())

    def test_pause_shows_the_park_it_hint(self):
        import e7_shop_refresh_gui as gui
        window = self.window()
        window.user.window_rect = (200, 100, 1160, 640)
        reason = window.problem()
        self.assertEqual(gui.pointer_pause_text(reason, 7), 'Mouse over the game · paused · stops in 7 s')
        self.assertIn('compact bar', gui.pause_hint(reason))
        self.assertIn('compact tracker bar', reason)


class BackgroundPermissionTest(unittest.TestCase):
    def test_elevation_message_names_background_input(self):
        from e7_native_mouse import MouseElevationRequired
        error = MouseElevationRequired('Run as administrator. No Mouse input sent.')
        with mock.patch('e7_native_mouse.require_mouse_permissions', side_effect=error) as check:
            with self.assertRaisesRegex(MouseElevationRequired, 'No background input sent.'):
                bg.require_background_permissions(4321)
        self.assertEqual(check.call_args.args[0].pid, 4321)


class BackgroundEngineTest(unittest.TestCase):
    def test_engine_uses_background_transport_without_adb(self):
        import E7ADBShopRefresh as adb_engine
        from e7_background_refresh import E7BackgroundShopRefresh
        transport = mock.Mock()
        frame = Image.new('RGB', (1920, 1080), (60, 60, 60)); frame.paste((200, 160, 80), (100, 100, 900, 600))
        transport.screenshot.return_value = frame
        with mock.patch.object(adb_engine.subprocess, 'run') as adb:
            app = E7BackgroundShopRefresh(transport=transport, budget=12, tap_sleep=.3,
                                          stop_refresh_key='`', random_offset=False)
        adb.assert_not_called()
        self.assertIs(app.mouse, transport)
        self.assertEqual((app.screenwidth, app.screenheight), (1920, 1080))
        self.assertEqual(app._session_metadata['Control mode'], 'Background')
        app.tap(10, 20)
        transport.click.assert_called_once_with(10, 20)
        app.close_transport()
        transport.close.assert_called_once()


class DryRunTest(unittest.TestCase):
    def make(self):
        from e7_background_refresh import E7BackgroundShopRefresh
        transport = mock.Mock()
        frame = Image.new('RGB', (1920, 1080), (60, 60, 60)); frame.paste((200, 160, 80), (100, 100, 900, 600))
        transport.screenshot.return_value = frame
        app = E7BackgroundShopRefresh(transport=transport, dry_run=True, budget=12, tap_sleep=.3,
                                      stop_refresh_key='`', random_offset=False)
        return app, transport

    def test_navigation_clicks_pass_and_spending_clicks_are_never_sent(self):
        from e7_background_refresh import DryRunSkip
        app, transport = self.make()
        app._tap_observed(79, 498, action='open shop')
        app._tap_observed(960, 540, action='reveal home controls')
        self.assertEqual(transport.click.call_count, 2)
        for action in ('buy', 'refresh', 'buy confirm', 'refresh confirm', 'calibration buy', 'navigation'):
            with mock.patch('builtins.print'), self.assertRaises(DryRunSkip):
                app._tap_observed(1700, 460, action=action)
        with self.assertRaisesRegex(MouseStopped, 'blocked'):
            app.tap(1700, 460)
        self.assertEqual(transport.click.call_count, 2)

    def test_buy_is_skipped_and_refresh_ends_the_run(self):
        from e7_background_refresh import DryRunSkip
        from e7_mouse_refresh import E7MouseShopRefresh
        app, transport = self.make()
        with mock.patch.object(E7MouseShopRefresh, 'clickBuy', side_effect=DryRunSkip('buy')), mock.patch('builtins.print'):
            self.assertFalse(app.clickBuy((1700, 460)))
        with mock.patch.object(E7MouseShopRefresh, 'clickRefresh', side_effect=DryRunSkip('refresh')):
            with self.assertRaisesRegex(MouseStopped, 'nothing was spent'):
                app.clickRefresh()
        transport.click.assert_not_called()

    def test_dry_run_writes_no_session_history(self):
        app, _ = self.make()
        with mock.patch.object(app.storage, 'writeToCSV') as write:
            app.record_session('failed', 'Dry run complete')
        write.assert_not_called()
        self.assertEqual(app._session_metadata['Control mode'], 'Background (dry run)')


if __name__ == '__main__':
    unittest.main()
