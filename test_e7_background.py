import os
from pathlib import Path
import tempfile
import time
from types import SimpleNamespace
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

    def test_linux_background_game_passes_session_client_to_xwindow(self):
        fake_os = mock.MagicMock(wraps=os); fake_os.name = 'posix'
        session = bg.ProtonSession(Path('/w/bin/wine'), Path('/p'), client='STOVE')
        with mock.patch.object(bg, 'os', fake_os), \
                mock.patch.object(bg, 'find_proton_session', return_value=session) as find_session, \
                mock.patch.object(bg, 'XGameWindow', return_value=FakeWindow()) as xwindow, \
                mock.patch.object(bg, 'WineInput', return_value=FakeWine()) as wine_input, \
                mock.patch('builtins.print'):
            bg.BackgroundGame(lambda: True)
        find_session.assert_called_once_with()
        xwindow.assert_called_once_with(client='STOVE')
        wine_input.assert_called_once_with(session)


@unittest.skipIf(os.name == 'nt', 'Linux/Proton only')
class ProtonSessionTest(unittest.TestCase):
    def make_proc(self, root, pid, exe, env, cmdline=None):
        (root/str(pid)).mkdir()
        if exe is not None:
            os.symlink(exe, root/str(pid)/'exe')
        (root/str(pid)/'environ').write_bytes(b'\0'.join(f'{k}={v}'.encode() for k, v in env.items()))
        if cmdline is not None:
            raw = (b'\0'.join(part.encode() for part in cmdline) if isinstance(cmdline, (list, tuple))
                   else cmdline.encode()) + b'\0'
            (root/str(pid)/'cmdline').write_bytes(raw)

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

    def test_finds_stove_sessions_across_wine_runners(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            cases = (
                ('lutris', root/'lutris'/'runners'/'wine'/'wine-ge-8'/'bin',
                 root/'Games'/'epic-seven', True, {'WINEFSYNC': '1'},
                 r'C:\Program Files (x86)\Smilegate\Games\EpicSeven\EpicSeven.exe'),
                ('bottles', root/'bottles'/'runners'/'soda-9'/'bin',
                 root/'bottles'/'bottles'/'EpicSeven', True, {},
                 ['/drive_c/Games/EpicSeven/EpicSeven.exe', '--launch']),
                ('plain_home_wine', root/'sysbin',
                 root/'home'/'player'/'.wine', False, {},
                 r'C:\ProgramData\Smilegate\Games\EpicSeven\epicseven.exe'),
                ('proton_non_steam', root/'Proton - Experimental'/'files'/'bin',
                 root/'steamapps'/'compatdata'/'123456789'/'pfx', True, {'WINEESYNC': '1'},
                 r'Z:\home\player\Games\EpicSeven\EpicSeven.exe'),
            )
            for name, bin_dir, prefix, set_prefix, extra_env, cmdline in cases:
                with self.subTest(runner=name):
                    bin_dir.mkdir(parents=True, exist_ok=True)
                    (bin_dir.parent/'lib').mkdir(exist_ok=True)
                    for tool in ('wine', 'wineserver', 'wine64-preloader'):
                        (bin_dir/tool).touch()
                    prefix.mkdir(parents=True, exist_ok=True)
                    proc = root/f'proc-{name}'; proc.mkdir()
                    ws_env = dict(extra_env)
                    game_env = {'HOME': str(prefix.parent)}
                    if set_prefix:
                        ws_env['WINEPREFIX'] = str(prefix) + '/'
                        game_env['WINEPREFIX'] = str(prefix)
                    else:
                        ws_env['HOME'] = str(prefix.parent)
                    self.make_proc(proc, 10, '/usr/bin/bash', {})
                    self.make_proc(proc, 20, bin_dir/'wineserver', ws_env)
                    self.make_proc(proc, 21, bin_dir/'wine64-preloader', game_env, cmdline=cmdline)
                    session = bg.find_proton_session(proc=proc)
                    self.assertEqual(session.wine, bin_dir/'wine')
                    self.assertEqual(session.prefix, prefix)
                    self.assertEqual(session.client, 'STOVE')
                    self.assertEqual(session.env, extra_env)

    def test_falls_back_to_wine_beside_game_process_when_no_matching_wineserver(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            other_bin = root/'other'/'bin'; other_bin.mkdir(parents=True)
            (other_bin/'wineserver').touch(); (other_bin/'wine').touch()
            game_bin = root/'runner'/'bin'; game_bin.mkdir(parents=True)
            (game_bin/'wine').touch(); (game_bin/'wine64-preloader').touch()
            prefix = root/'pfx'; prefix.mkdir()
            proc = root/'proc'; proc.mkdir()
            self.make_proc(proc, 10, other_bin/'wineserver', {'WINEPREFIX': str(root/'other-pfx')})
            self.make_proc(proc, 11, game_bin/'wine64-preloader',
                           {'WINEPREFIX': str(prefix), 'WINEFSYNC': '1', 'SECRET': 'no'},
                           cmdline=r'C:\Games\EpicSeven\EpicSeven.exe')
            session = bg.find_proton_session(proc=proc)
            self.assertEqual(session.wine, game_bin/'wine')
            self.assertEqual(session.prefix, prefix)
            self.assertEqual(session.client, 'STOVE')
            self.assertEqual(session.env, {'WINEFSYNC': '1'})

    def test_wine64_fallback_and_missing_wine_error(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            bin64 = root/'runner64'/'bin'; bin64.mkdir(parents=True)
            (bin64/'wineserver').touch(); (bin64/'wine64').touch(); (bin64/'wine64-preloader').touch()
            prefix = root/'pfx'; prefix.mkdir()
            link = root/'pfx-link'; os.symlink(prefix, link)
            proc = root/'proc-64'; proc.mkdir()
            self.make_proc(proc, 10, bin64/'wineserver', {'WINEPREFIX': str(link)})
            self.make_proc(proc, 11, bin64/'wine64-preloader', {'WINEPREFIX': str(prefix)},
                           cmdline=r'C:\Games\EpicSeven\EpicSeven.exe')
            session = bg.find_proton_session(proc=proc)
            self.assertEqual(session.wine, bin64/'wine64')
            self.assertEqual(session.client, 'STOVE')

            empty_bin = root/'broken'/'bin'; empty_bin.mkdir(parents=True)
            (empty_bin/'wine64-preloader').touch()
            proc_missing = root/'proc-missing'; proc_missing.mkdir()
            self.make_proc(proc_missing, 12, empty_bin/'wine64-preloader', {'WINEPREFIX': str(prefix)},
                           cmdline=r'C:\Games\EpicSeven\EpicSeven.exe')
            with self.assertRaisesRegex(ValueError, 'no wine program'):
                bg.find_proton_session(proc=proc_missing)

    def test_debian_wineserver64_is_matched(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            lib = root/'usr-lib-wine'; lib.mkdir()
            (lib/'wineserver64').touch(); (lib/'wine64').touch(); (lib/'wine64-preloader').touch()
            prefix = root/'pfx'; prefix.mkdir()
            proc = root/'proc'; proc.mkdir()
            self.make_proc(proc, 10, lib/'wineserver64', {'WINEPREFIX': str(prefix), 'WINEESYNC': '1'})
            self.make_proc(proc, 11, root/'elsewhere'/'wine64-preloader', {'WINEPREFIX': str(prefix)},
                           cmdline=r'C:\Games\EpicSeven\EpicSeven.exe')
            session = bg.find_proton_session(proc=proc)
            self.assertEqual(session.wine, lib/'wine64')
            self.assertEqual(session.env, {'WINEESYNC': '1'})

    def test_flatpak_sandbox_gets_a_clear_error(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            bin_dir = root/'soda'/'bin'; bin_dir.mkdir(parents=True)
            (bin_dir/'wine').touch(); (bin_dir/'wine64-preloader').touch()
            proc = root/'proc'; proc.mkdir()
            self.make_proc(proc, 11, bin_dir/'wine64-preloader',
                           {'WINEPREFIX': str(root/'pfx'), 'FLATPAK_ID': 'com.usebottles.bottles'},
                           cmdline=r'C:\Games\EpicSeven\EpicSeven.exe')
            with self.assertRaisesRegex(ValueError, 'Flatpak'):
                bg.find_proton_session(proc=proc)
            (proc/'11'/'environ').write_bytes(f'WINEPREFIX={root/"pfx"}'.encode())
            (proc/'11'/'root').mkdir(); (proc/'11'/'root'/'.flatpak-info').touch()
            with self.assertRaisesRegex(ValueError, 'Flatpak'):
                bg.find_proton_session(proc=proc)

    def test_a_broken_first_match_does_not_hide_a_working_one(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            broken = root/'broken'/'bin'; broken.mkdir(parents=True); (broken/'wine64-preloader').touch()
            good = root/'good'/'bin'; good.mkdir(parents=True)
            (good/'wine').touch(); (good/'wine64-preloader').touch()
            proc = root/'proc'; proc.mkdir()
            exe = r'C:\Games\EpicSeven\EpicSeven.exe'
            self.make_proc(proc, 5, broken/'wine64-preloader', {'WINEPREFIX': str(root/'old')}, cmdline=exe)
            self.make_proc(proc, 9, good/'wine64-preloader', {'WINEPREFIX': str(root/'pfx')}, cmdline=exe)
            session = bg.find_proton_session(proc=proc)
            self.assertEqual(session.wine, good/'wine')
            self.assertEqual(session.prefix, root/'pfx')

    def test_stove_launcher_only_and_nothing_running_raise_not_running_error(self):
        expected = 'Epic Seven (Steam or STOVE) is not running. Start the game, then try again.'
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            bin_dir = root/'wine'/'bin'; bin_dir.mkdir(parents=True)
            (bin_dir/'wineserver').touch(); (bin_dir/'wine').touch(); (bin_dir/'wine64-preloader').touch()
            proc = root/'proc'; proc.mkdir()
            with self.assertRaises(ValueError) as empty_err:
                bg.find_proton_session(proc=proc)
            self.assertEqual(str(empty_err.exception), expected)
            self.make_proc(proc, 10, bin_dir/'wineserver', {'WINEPREFIX': str(root/'pfx')})
            self.make_proc(proc, 11, bin_dir/'wine64-preloader', {'WINEPREFIX': str(root/'pfx')},
                           cmdline=r'C:\Program Files (x86)\STOVE\STOVE.exe')
            self.make_proc(proc, 12, '/usr/bin/python3', {}, cmdline=['/usr/bin/python3', 'EpicSeven.exe'])
            with self.assertRaises(ValueError) as launcher_err:
                bg.find_proton_session(proc=proc)
            self.assertEqual(str(launcher_err.exception), expected)

    def test_steam_exe_outside_compatdata_is_treated_as_steam(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            bin_dir = root/'custom-proton'/'bin'; bin_dir.mkdir(parents=True)
            (bin_dir/'wineserver').touch(); (bin_dir/'wine').touch(); (bin_dir/'wine64-preloader').touch()
            prefix = root/'custom-steam-pfx'; prefix.mkdir()
            proc = root/'proc'; proc.mkdir()
            self.make_proc(proc, 10, bin_dir/'wineserver', {'WINEPREFIX': str(prefix)})
            self.make_proc(proc, 11, bin_dir/'wine64-preloader', {'WINEPREFIX': str(prefix)},
                           cmdline=r'C:\Steam\steamapps\common\Epic Seven\EpicSeven_Steam.exe')
            session = bg.find_proton_session(proc=proc)
            self.assertEqual(session.wine, bin_dir/'wine')
            self.assertEqual(session.prefix, prefix)
            self.assertEqual(session.client, 'Steam')

    def test_environment_does_not_add_system_lib_dirs(self):
        clean_env = {k: v for k, v in os.environ.items() if k != 'LD_LIBRARY_PATH'}
        with mock.patch.dict(os.environ, clean_env, clear=True):
            for wine in (Path('/usr/bin/wine'), Path('/usr/local/bin/wine'), Path('/bin/wine'), Path('/usr/lib/wine/wine64')):
                with self.subTest(wine=str(wine)):
                    env = bg.ProtonSession(wine, Path('/home/player/.wine'), client='STOVE').environment()
                    self.assertNotIn('/usr/lib', env.get('LD_LIBRARY_PATH', ''))
                    self.assertEqual(env.get('LD_LIBRARY_PATH', ''), '')
        with mock.patch.dict(os.environ, {**clean_env, 'LD_LIBRARY_PATH': '/custom/lib'}, clear=True):
            env = bg.ProtonSession(Path('/usr/bin/wine'), Path('/home/player/.wine'), client='STOVE').environment()
            self.assertEqual(env['LD_LIBRARY_PATH'], '/custom/lib')

    def test_multiple_running_clients_are_refused(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            steam_bin = root/'proton'/'files'/'bin'; steam_bin.mkdir(parents=True)
            (steam_bin/'wineserver').touch(); (steam_bin/'wine').touch(); (steam_bin/'wine64-preloader').touch()
            stove_bin = root/'wine'/'bin'; stove_bin.mkdir(parents=True)
            (stove_bin/'wineserver').touch(); (stove_bin/'wine').touch(); (stove_bin/'wine64-preloader').touch()
            steam_pfx = root/'compatdata'/'5019180'/'pfx'; steam_pfx.mkdir(parents=True)
            stove_pfx = root/'stove-pfx'; stove_pfx.mkdir()
            stove_pfx2 = root/'stove-pfx2'; stove_pfx2.mkdir()

            # Steam wineserver + EpicSeven_Steam.exe in the same prefix stays valid.
            proc_same = root/'proc-same'; proc_same.mkdir()
            self.make_proc(proc_same, 10, steam_bin/'wineserver', {'WINEPREFIX': str(steam_pfx)})
            self.make_proc(proc_same, 11, steam_bin/'wine64-preloader', {'WINEPREFIX': str(steam_pfx)},
                           cmdline=r'C:\Steam\EpicSeven_Steam.exe')
            self.assertEqual(bg.find_proton_session(proc=proc_same).client, 'Steam')

            # Steam + STOVE running together is refused instead of silently picking Steam.
            self.make_proc(proc_same, 20, stove_bin/'wineserver', {'WINEPREFIX': str(stove_pfx)})
            self.make_proc(proc_same, 21, stove_bin/'wine64-preloader', {'WINEPREFIX': str(stove_pfx)},
                           cmdline=r'C:\Games\EpicSeven\EpicSeven.exe')
            with self.assertRaisesRegex(ValueError, 'More than one Epic Seven client'):
                bg.find_proton_session(proc=proc_same)

            # Two distinct STOVE prefixes running together is also refused.
            proc_two = root/'proc-two'; proc_two.mkdir()
            self.make_proc(proc_two, 20, stove_bin/'wineserver', {'WINEPREFIX': str(stove_pfx)})
            self.make_proc(proc_two, 21, stove_bin/'wine64-preloader', {'WINEPREFIX': str(stove_pfx)},
                           cmdline=r'C:\Games\EpicSeven\EpicSeven.exe')
            self.make_proc(proc_two, 30, stove_bin/'wineserver', {'WINEPREFIX': str(stove_pfx2)})
            self.make_proc(proc_two, 31, stove_bin/'wine64-preloader', {'WINEPREFIX': str(stove_pfx2)},
                           cmdline=r'C:\Games\EpicSeven\EpicSeven.exe')
            with self.assertRaisesRegex(ValueError, 'More than one Epic Seven client'):
                bg.find_proton_session(proc=proc_two)


class CrossPlatformSessionConflictTest(unittest.TestCase):
    def test_dual_client_conflict_logic_runs_on_all_hosts(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            steam_bin = root/'proton'/'files'/'bin'; steam_bin.mkdir(parents=True)
            (steam_bin/'wineserver').touch(); (steam_bin/'wine').touch(); (steam_bin/'wine64-preloader').touch()
            stove_bin = root/'wine'/'bin'; stove_bin.mkdir(parents=True)
            (stove_bin/'wineserver').touch(); (stove_bin/'wine').touch(); (stove_bin/'wine64-preloader').touch()
            steam_pfx = root/'compatdata'/'5019180'/'pfx'; steam_pfx.mkdir(parents=True)
            stove_pfx = root/'stove-pfx'; stove_pfx.mkdir()
            steam_pfx_posix = steam_pfx.as_posix()
            stove_pfx_posix = stove_pfx.as_posix()

            def build_proc(name):
                proc = root/name; proc.mkdir()
                links = {}
                def add(pid, exe, env, cmdline=None):
                    entry = proc/str(pid); entry.mkdir()
                    links[str(entry/'exe')] = str(exe)
                    (entry/'environ').write_bytes(b'\0'.join(f'{k}={v}'.encode() for k, v in env.items()))
                    if cmdline is not None:
                        (entry/'cmdline').write_bytes(cmdline.encode() + b'\0')
                return proc, links, add

            # Steam fast path (compatdata/5019180 wineserver alone, plus EpicSeven_Steam.exe in same prefix).
            proc, links, add = build_proc('proc-fast')
            add(10, steam_bin/'wineserver', {'WINEPREFIX': steam_pfx_posix})
            with mock.patch.object(bg.os, 'readlink', side_effect=lambda p: links[str(p)]):
                self.assertEqual(bg.find_proton_session(proc=proc).client, 'Steam')
                add(11, steam_bin/'wine64-preloader', {'WINEPREFIX': steam_pfx_posix}, r'C:\Steam\EpicSeven_Steam.exe')
                self.assertEqual(bg.find_proton_session(proc=proc).client, 'Steam')
                # Separate-prefix STOVE alongside Steam is refused.
                add(20, stove_bin/'wineserver', {'WINEPREFIX': stove_pfx_posix})
                add(21, stove_bin/'wine64-preloader', {'WINEPREFIX': stove_pfx_posix}, r'C:\STOVE\EpicSeven.exe')
                with self.assertRaisesRegex(ValueError, 'More than one Epic Seven client'):
                    bg.find_proton_session(proc=proc)

            # Same-prefix STOVE alongside Steam is also refused.
            proc_same, links_same, add_same = build_proc('proc-same-pfx')
            add_same(10, steam_bin/'wineserver', {'WINEPREFIX': steam_pfx_posix})
            add_same(12, steam_bin/'wine64-preloader', {'WINEPREFIX': steam_pfx_posix}, r'C:\STOVE\EpicSeven.exe')
            with mock.patch.object(bg.os, 'readlink', side_effect=lambda p: links_same[str(p)]):
                with self.assertRaisesRegex(ValueError, 'More than one Epic Seven client'):
                    bg.find_proton_session(proc=proc_same)

            # Flatpak STOVE alongside Steam is also refused.
            proc_fp, links_fp, add_fp = build_proc('proc-flatpak')
            add_fp(10, steam_bin/'wineserver', {'WINEPREFIX': steam_pfx_posix})
            add_fp(22, stove_bin/'wine64-preloader',
                   {'WINEPREFIX': stove_pfx_posix, 'FLATPAK_ID': 'com.usebottles.bottles'},
                   r'C:\STOVE\EpicSeven.exe')
            with mock.patch.object(bg.os, 'readlink', side_effect=lambda p: links_fp[str(p)]):
                with self.assertRaisesRegex(ValueError, 'More than one Epic Seven client'):
                    bg.find_proton_session(proc=proc_fp)


class XGameWindowFindTest(unittest.TestCase):
    def tree(self, *names):
        def node(cls=(), name=None, children=()):
            w = mock.Mock(); w.get_wm_class.return_value = cls; w.get_wm_name.return_value = name
            w.query_tree.return_value.children = list(children); return w
        games = [node(('steam_app_5019180',), n) for n in names]
        finder = object.__new__(bg.XGameWindow)
        finder.app_class, finder.root = 'steam_app_5019180', node(children=[node(children=[g]) for g in games])
        return finder, games

    def custom_tree(self, client, *windows):
        def node(cls=(), name=None, children=()):
            w = mock.Mock(); w.get_wm_class.return_value = cls; w.get_wm_name.return_value = name
            w.query_tree.return_value.children = list(children); return w
        nodes = [node(cls, name) for cls, name in windows]
        finder = object.__new__(bg.XGameWindow)
        finder.app_class, finder.client = 'steam_app_5019180', client
        finder.root = node(children=[node(children=[n]) for n in nodes])
        return finder, nodes

    def test_single_game_window_is_found(self):
        finder, games = self.tree('Epic Seven', 'Steam')
        self.assertIs(finder._find(), games[0])

    def test_two_game_windows_are_refused(self):
        finder, _ = self.tree('Epic Seven', 'Epic Seven')
        with self.assertRaisesRegex(ValueError, 'More than one'):
            finder._find()

    def test_stove_matches_epicseven_exe_and_non_steam_proton_classes(self):
        for cls in (('epicseven.exe', 'epicseven.exe'), ('EpicSeven.exe', 'Wine'), ('steam_app_999', 'steam_app_999'), ('steam_proton', 'steam_proton')):
            with self.subTest(cls=cls):
                finder, nodes = self.custom_tree('STOVE', (cls, 'Epic Seven'), (('stove.exe', 'stove.exe'), 'STOVE'))
                self.assertIs(finder._find(), nodes[0])

    def test_stove_ignores_unrelated_class_with_same_title(self):
        finder, nodes = self.custom_tree('STOVE', (('firefox', 'Navigator'), 'Epic Seven'),
                                         (('epicseven.exe', 'epicseven.exe'), 'Epic Seven'))
        self.assertIs(finder._find(), nodes[1])
        finder_only_other, _ = self.custom_tree('STOVE', (('firefox', 'Navigator'), 'Epic Seven'))
        with self.assertRaisesRegex(ValueError, 'not found'):
            finder_only_other._find()

    def test_stove_refuses_two_matching_windows(self):
        finder, _ = self.custom_tree('STOVE', (('epicseven.exe', 'epicseven.exe'), 'Epic Seven'),
                                     (('steam_app_999', 'steam_app_999'), 'Epic Seven'))
        with self.assertRaisesRegex(ValueError, 'More than one'):
            finder._find()

    def test_steam_does_not_match_stove_or_other_steam_app_classes(self):
        finder, _ = self.custom_tree('Steam', (('epicseven.exe', 'epicseven.exe'), 'Epic Seven'),
                                     (('steam_app_999', 'steam_app_999'), 'Epic Seven'))
        with self.assertRaisesRegex(ValueError, 'not found'):
            finder._find()


try:
    import Xlib.display  # noqa: F401  (python-xlib: Linux requirements only)
    from Xlib import error as xerror
except ImportError:
    xerror = None


@unittest.skipIf(xerror is None, 'python-xlib is not installed')
class XGameWindowLifetimeTest(unittest.TestCase):
    """The GUI rescans every 10 s; a miss must not leak an X connection, a closed game must not crash."""

    def display(self, *game_windows):
        def node(cls=(), name=None, children=()):
            w = mock.Mock(); w.get_wm_class.return_value = cls; w.get_wm_name.return_value = name
            w.query_tree.return_value.children = list(children); return w
        games = [node(('steam_app_5019180',), 'Epic Seven') for _ in game_windows]
        root = node(children=games)
        root.id = 1
        for game in games:
            game.query_tree.return_value.parent = root
        display = mock.Mock()
        display.screen.return_value.root = root
        return display, games

    def test_a_scan_that_finds_no_game_closes_its_display(self):
        display, _ = self.display()
        with mock.patch('Xlib.display.Display', return_value=display):
            with self.assertRaisesRegex(ValueError, 'not found'):
                bg.XGameWindow()
        display.close.assert_called_once_with()

    def test_two_games_or_an_x_error_while_searching_also_close_it(self):
        display, _ = self.display(True, True)
        with mock.patch('Xlib.display.Display', return_value=display):
            with self.assertRaisesRegex(ValueError, 'More than one'):
                bg.XGameWindow()
        display.close.assert_called_once_with()
        display, games = self.display(True)
        games[0].query_tree.side_effect = xerror.BadWindow(display, b'\x00' * 32)
        with mock.patch('Xlib.display.Display', return_value=display):
            with self.assertRaises(xerror.BadWindow):
                bg.XGameWindow()  # the frame lookup failed after the game closed
        display.close.assert_called_once_with()

    def test_a_found_game_keeps_its_display_and_a_borrowed_display_is_never_closed(self):
        display, games = self.display(True)
        with mock.patch('Xlib.display.Display', return_value=display):
            window = bg.XGameWindow()
        self.assertIs(window.window, games[0])
        display.close.assert_not_called()
        borrowed, _ = self.display()
        with self.assertRaises(ValueError):
            bg.XGameWindow(display=borrowed)
        borrowed.close.assert_not_called()

    def test_a_game_closed_between_checks_stops_cleanly(self):
        display, games = self.display(True)
        with mock.patch('Xlib.display.Display', return_value=display):
            window = bg.XGameWindow()
        games[0].get_geometry.return_value = mock.Mock(width=1920, height=1080)
        self.assertEqual(window.size(), (1920, 1080))
        games[0].get_geometry.side_effect = xerror.BadDrawable(display, b'\x00' * 32)
        with self.assertRaisesRegex(MouseStopped, 'closed'):
            window.size()
        games[0].get_geometry.side_effect = None
        games[0].get_image.side_effect = xerror.BadMatch(display, b'\x00' * 32)
        with self.assertRaisesRegex(MouseStopped, 'closed during capture'):
            window.capture()

    def test_guard_turns_a_vanished_window_into_mouse_stopped(self):
        window = FakeWindow()
        game, _, _ = make(window=window)
        window.size = mock.Mock(side_effect=MouseStopped('The game window closed. Background session stopped.'))
        with self.assertRaisesRegex(MouseStopped, 'closed'):
            game.guard()


    def test_a_bug_is_not_mistaken_for_a_closed_window(self):
        display, games = self.display(True)
        with mock.patch('Xlib.display.Display', return_value=display):
            window = bg.XGameWindow()
        games[0].get_geometry.side_effect = AttributeError('bug in our code')
        with self.assertRaisesRegex(AttributeError, 'bug in our code'):
            window.size()
        games[0].get_attributes.side_effect = AttributeError('bug in our code')
        with self.assertRaisesRegex(AttributeError, 'bug in our code'):
            window.problem()
        games[0].get_geometry.side_effect = None
        games[0].get_geometry.return_value = mock.Mock(width=4, height=4)
        games[0].get_image.side_effect = AttributeError('bug in our code')
        with self.assertRaisesRegex(AttributeError, 'bug in our code'):
            window.capture()

    def test_a_destroyed_window_stops_the_guard_at_once_instead_of_pausing(self):
        display, games = self.display(True)
        with mock.patch('Xlib.display.Display', return_value=display):
            window = bg.XGameWindow()
        games[0].get_geometry.return_value = mock.Mock(width=1920, height=1080)
        games[0].get_attributes.side_effect = xerror.BadWindow(display, b'\x00' * 32)
        with self.assertRaisesRegex(MouseStopped, 'closed'):
            window.problem()
        game = bg.BackgroundGame(lambda: True, window=window, wine=FakeWine((1920, 1080)), pause_limit=60)
        started = time.monotonic()
        with mock.patch('builtins.print'), self.assertRaisesRegex(MouseStopped, 'closed'):
            game.guard()
        self.assertLess(time.monotonic() - started, 5)  # not the 60 s pause limit
        games[0].get_attributes.side_effect = xerror.ConnectionClosedError('Display')
        with self.assertRaisesRegex(MouseStopped, 'closed'):
            window.problem()  # the X server went away: also permanent

    def test_close_closes_only_an_owned_display_once_and_a_failing_close_keeps_the_setup_error(self):
        display, _ = self.display(True)
        with mock.patch('Xlib.display.Display', return_value=display):
            window = bg.XGameWindow()
        window.close(); window.close()
        display.close.assert_called_once_with()
        borrowed, _ = self.display(True)
        bg.XGameWindow(display=borrowed).close()
        borrowed.close.assert_not_called()
        broken, _ = self.display()
        broken.close.side_effect = xerror.ConnectionClosedError('Display')
        with mock.patch('Xlib.display.Display', return_value=broken):
            with self.assertRaisesRegex(ValueError, 'not found'):
                bg.XGameWindow()
        broken.close.assert_called_once_with()


@unittest.skipIf(os.name == 'nt', 'the X11 window is the Linux path')
class BackgroundGameOwnedWindowTest(unittest.TestCase):
    """The engine opens the game's X connection through BackgroundGame; it must close it."""

    class OwnedWindow(FakeWindow):
        def __init__(self, size=(3840, 2016), close_error=None):
            super().__init__(size)
            self.closed, self.close_error = 0, close_error

        def close(self):
            self.closed += 1
            if self.close_error:
                raise self.close_error

    def start(self, window, wine, **kwargs):
        with mock.patch.object(bg, 'XGameWindow', return_value=window), mock.patch('builtins.print'):
            return bg.BackgroundGame(lambda: True, wine=wine, session=SimpleNamespace(client='Steam'), **kwargs)

    def test_normal_close_closes_the_helper_and_the_window(self):
        window, wine = self.OwnedWindow(), FakeWine()
        game = self.start(window, wine)
        game.close(); game.close()
        self.assertTrue(wine.closed)
        self.assertEqual(window.closed, 1)

    def test_a_borrowed_window_is_left_open(self):
        window = self.OwnedWindow()
        with mock.patch('builtins.print'):
            bg.BackgroundGame(lambda: True, window=window, wine=FakeWine()).close()
        self.assertEqual(window.closed, 0)

    def test_setup_failures_close_the_window_and_keep_their_own_error(self):
        class BrokenWine(FakeWine):
            def find(self):
                raise MouseStopped('helper did not start')
        cases = ((FakeWine((1280, 720)), ValueError, 'Display scaling'),
                 (BrokenWine(), MouseStopped, 'helper did not start'))
        for wine, error, text in cases:
            for close_error in (None, OSError('close failed too')):
                with self.subTest(error=error, close_error=close_error):
                    window = self.OwnedWindow(close_error=close_error)
                    with self.assertRaisesRegex(error, text):
                        self.start(window, wine)
                    self.assertEqual(window.closed, 1)
                    self.assertTrue(wine.closed)
        window = self.OwnedWindow()
        with mock.patch.object(bg, 'WineInput', side_effect=OSError('no wine')), \
                self.assertRaisesRegex(OSError, 'no wine'):
            self.start(window, None)
        self.assertEqual(window.closed, 1)

class LinuxBackgroundGuiLabelTest(unittest.TestCase):
    def test_background_mode_label_and_linux_target_names_support_stove(self):
        import e7_shop_refresh_gui as gui
        for platform_name in ('posix', 'nt'):
            fake_os = mock.MagicMock(wraps=os); fake_os.name = platform_name
            with mock.patch.object(gui, 'os', fake_os):
                self.assertEqual(gui.mode_label('Background'), 'Background · Steam / STOVE (recommended)')
        fake_os = mock.MagicMock(wraps=os); fake_os.name = 'posix'
        for client in ('Steam', 'STOVE'):
            window = mock.Mock(); window.size.return_value = (1920, 1080); window.window.id = 42
            session = bg.ProtonSession(Path('/w/bin/wine'), Path('/p'), client=client)
            with mock.patch.object(gui, 'os', fake_os), \
                    mock.patch('e7_background.find_proton_session', return_value=session), \
                    mock.patch('e7_background.XGameWindow', return_value=window) as xwindow:
                games = gui.list_background_games()
            name = f'Epic Seven ({client})'
            self.assertEqual(games, [gui.BackgroundTarget(name, name, 42, 0, (0, 0, 1920, 1080))])
            xwindow.assert_called_once_with(client=client)
            window.display.close.assert_called_once()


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
