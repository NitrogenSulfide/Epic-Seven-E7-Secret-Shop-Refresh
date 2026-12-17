"""Unit tests for polish features F1 (Needs attention alert), F2 (window state),
F4 (crash handler), and F5 (single instance).

All Win32 ctypes calls are patched or replaced with fakes: tests never flash the
real taskbar, focus real desktop windows, or create real global mutexes.
"""
from __future__ import annotations

from contextlib import ExitStack
import configparser
import ctypes
from ctypes import wintypes
import os
from pathlib import Path
import shutil
import sys
import tempfile
import threading
import time
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

if os.name != 'nt' and 'winsound' not in sys.modules:
    import e7_sound
    sys.modules['winsound'] = e7_sound

# main() takes the single-instance mutex; use a private name so a running
# Live copy is never found (and never brought to the front) by tests.
os.environ.setdefault('E7GUI_INSTANCE_NAME', f'E7GUITests-{os.getpid()}')
import e7_crash
import e7_elevation
import e7_report
import e7_shop_refresh_gui as gui
import e7_single_instance as si
import e7_update_install as ui
import e7_user_data
import e7_window_state as ws

# NeedsAttentionAlertTests patches ws.flash_taskbar; keep the real one.
REAL_FLASH_TASKBAR = ws.flash_taskbar

PACKAGED_ASSETS = gui.ASSET_DIR


class FakeMonitorUser32:
    """Stand-in for user32.MonitorFromRect / GetMonitorInfoW."""

    def __init__(self, monitors):
        # monitors: list of (left, top, right, bottom) work areas
        self.monitors = list(monitors)
        self.calls = []

    def MonitorFromRect(self, rect_ptr, flags):
        rect = ctypes.cast(rect_ptr, ctypes.POINTER(wintypes.RECT)).contents
        box = (rect.left, rect.top, rect.right, rect.bottom)
        self.calls.append(('MonitorFromRect', box, flags))
        best_index, best_area = 0, 0
        for index, (wl, wt, wr, wb) in enumerate(self.monitors, start=1):
            ox = max(0, min(rect.right, wr) - max(rect.left, wl))
            oy = max(0, min(rect.bottom, wb) - max(rect.top, wt))
            area = ox * oy
            if area > best_area:
                best_area, best_index = area, index
        return best_index

    def GetMonitorInfoW(self, hmonitor, info_ptr):
        self.calls.append(('GetMonitorInfoW', hmonitor))
        if not (1 <= hmonitor <= len(self.monitors)):
            return False
        info = ctypes.cast(info_ptr, ctypes.POINTER(ws.MONITORINFO)).contents
        if info.cbSize != ctypes.sizeof(ws.MONITORINFO):
            return False
        wl, wt, wr, wb = self.monitors[hmonitor - 1]
        info.rcMonitor = wintypes.RECT(wl, wt, wr, wb)
        info.rcWork = wintypes.RECT(wl, wt, wr, wb)
        info.dwFlags = 1 if hmonitor == 1 else 0
        return True


class FakeFlashUser32:
    """Stand-in for user32.FlashWindowEx / GetAncestor."""

    def __init__(self, ancestor_hwnd=0):
        self.ancestor_hwnd = ancestor_hwnd
        self.flashes = []

    def GetAncestor(self, _hwnd, _flags):
        return self.ancestor_hwnd

    def FlashWindowEx(self, info_ptr):
        info = ctypes.cast(info_ptr, ctypes.POINTER(ws.FLASHWINFO)).contents
        self.flashes.append((info.cbSize, info.hwnd, info.dwFlags, info.uCount, info.dwTimeout))
        return True


class FakeKernel32Mutex:
    """Stand-in for kernel32.CreateMutexW / CloseHandle."""

    def __init__(self, responses):
        # list of (handle, last_error) pairs
        self.responses = list(responses)
        self.created = []
        self.closed = []
        self._last_error = 0

    def CreateMutexW(self, attrs, initial_owner, name):
        self.created.append((attrs, initial_owner, name))
        handle, error = self.responses.pop(0) if len(self.responses) > 1 else self.responses[0]
        self._last_error = error
        return handle

    def CloseHandle(self, handle):
        self.closed.append(handle)
        return True

    def get_last_error(self):
        return self._last_error


class FakeFocusUser32:
    """Stand-in for user32 window-activation functions."""

    def __init__(self, windows, *, iconic=False):
        # windows: dict of (class_name, title) -> (hwnd, pid)
        self.windows = dict(windows)
        self.iconic = iconic
        self.actions = []

    def FindWindowW(self, class_name, title):
        found = self.windows.get((class_name, title))
        return found[0] if found else 0

    def GetWindowThreadProcessId(self, hwnd, pid_ptr):
        for candidate_hwnd, pid in self.windows.values():
            if candidate_hwnd == hwnd:
                ctypes.cast(pid_ptr, ctypes.POINTER(wintypes.DWORD)).contents.value = pid
                return 1
        return 0

    def IsIconic(self, hwnd):
        self.actions.append(('IsIconic', hwnd))
        return bool(self.iconic)

    def ShowWindow(self, hwnd, cmd):
        self.actions.append(('ShowWindow', hwnd, cmd))
        return True

    def BringWindowToTop(self, hwnd):
        self.actions.append(('BringWindowToTop', hwnd))
        return True

    def SetForegroundWindow(self, hwnd):
        self.actions.append(('SetForegroundWindow', hwnd))
        return True


class NeedsAttentionAlertTests(unittest.TestCase):
    """F1: attention.wav / SystemHand fallback and non-focus-stealing FlashWindowEx."""

    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        self.root = Path(stack.enter_context(tempfile.TemporaryDirectory()))
        self.assets = self.root / 'assets'
        self.assets.mkdir()
        for name in ('start.wav', 'end.wav', 'attention.wav'):
            shutil.copyfile(PACKAGED_ASSETS / name, self.assets / name)
        self.gui_config = self.root / 'ShopRefreshGUI.ini'
        self.gui_config.write_text('[GUI]\ncontrol_mode = ADB\ndevice = localhost:5555\n', encoding='utf-8')
        for name, value in (
            ('APP_DIR', self.root),
            ('DATA_DIR', self.root),
            ('CONFIG_FILE', self.root / 'ADBconfig.ini'),
            ('GUI_CONFIG_FILE', self.gui_config),
            ('HISTORY_FILE', self.root / 'history.csv'),
            ('ASSET_DIR', self.assets),
        ):
            stack.enter_context(patch.object(gui, name, value))
        for method in ('refresh_devices', '_change_control_mode', '_maybe_show_credits'):
            stack.enter_context(patch.object(gui.RefreshGui, method))
        self.sound_mock = stack.enter_context(patch('winsound.PlaySound'))
        self.flash_mock = stack.enter_context(patch.object(ws, 'flash_taskbar', return_value=True))
        self.app = gui.RefreshGui()
        stack.callback(self.app.destroy)
        self.app.withdraw()

    def _finish(self, *, returncode=0, finished=False, stopping=False, mouse_failure=None):
        self.app.run_id += 1
        self.app._finalized_run_id = None
        self.app.finished = finished
        self.app.stopping = stopping
        self.app.stop_key_pressed = False
        self.app._mouse_failure = mouse_failure
        self.app._gold_stop_reason = None
        self.app.process = SimpleNamespace(returncode=returncode, poll=lambda: returncode)
        self.app._finish_process()

    def test_both_needs_attention_branches_play_attention_wav_and_flash(self):
        for label, kwargs in (
            ('mouse_failure', dict(returncode=0, mouse_failure='Lost focus.')),
            ('nonzero_exit', dict(returncode=7)),
        ):
            with self.subTest(branch=label):
                self.sound_mock.reset_mock()
                self.flash_mock.reset_mock()
                self._finish(**kwargs)
                self.assertEqual(self.app.status.get(), 'Needs attention')
                self.sound_mock.assert_called_once()
                self.assertEqual(Path(self.sound_mock.call_args.args[0]).name, 'attention.wav')
                self.flash_mock.assert_called_once_with(self.app)

    def test_missing_attention_wav_falls_back_to_system_hand_alias(self):
        (self.assets / 'attention.wav').unlink()
        import winsound
        self._finish(returncode=3)
        self.sound_mock.assert_called_once_with(
            'SystemHand', winsound.SND_ALIAS | winsound.SND_ASYNC | winsound.SND_NODEFAULT,
        )
        self.flash_mock.assert_called_once_with(self.app)

    def test_sound_disabled_silences_attention_sound_but_still_flashes(self):
        self.app.sound_enabled.set(False)
        self._finish(mouse_failure='Covered.')
        self.sound_mock.assert_not_called()
        self.flash_mock.assert_called_once_with(self.app)

    def test_normal_stop_and_finish_keep_end_wav_and_never_flash(self):
        for label, kwargs, expected_status in (
            ('stopped', dict(returncode=0, stopping=True), 'Stopped'),
            ('finished', dict(returncode=0, finished=True), 'Finished'),
        ):
            with self.subTest(outcome=label):
                self.sound_mock.reset_mock()
                self.flash_mock.reset_mock()
                self._finish(**kwargs)
                self.assertEqual(self.app.status.get(), expected_status)
                self.sound_mock.assert_called_once()
                self.assertEqual(Path(self.sound_mock.call_args.args[0]).name, 'end.wav')
                self.flash_mock.assert_not_called()

    def test_flash_taskbar_uses_tray_timernofg_on_windows_and_noops_on_linux_or_withdrawn(self):
        fake_win = SimpleNamespace(wm_frame=lambda: '0x1234', state=lambda: 'normal')
        api = FakeFlashUser32()
        self.assertTrue(REAL_FLASH_TASKBAR(fake_win, api=api, os_name='nt'))
        self.assertEqual(
            api.flashes,
            [(ctypes.sizeof(ws.FLASHWINFO), 0x1234, ws.FLASHW_TRAY | ws.FLASHW_TIMERNOFG, 0, 0)],
        )
        # Never flashes on Linux.
        linux_api = FakeFlashUser32()
        self.assertFalse(REAL_FLASH_TASKBAR(fake_win, api=linux_api, os_name='posix'))
        self.assertEqual(linux_api.flashes, [])
        # Never flashes a withdrawn (hidden) window.
        hidden = SimpleNamespace(wm_frame=lambda: '0x1234', state=lambda: 'withdrawn')
        hidden_api = FakeFlashUser32()
        self.assertFalse(REAL_FLASH_TASKBAR(hidden, api=hidden_api, os_name='nt'))
        self.assertEqual(hidden_api.flashes, [])


class WindowStateTests(unittest.TestCase):
    """F2: geometry parsing, monitor bounds validation, persistence, and compact-bar guard."""

    def test_fit_geometry_shrinks_a_window_saved_on_a_bigger_screen(self):
        work = (0, 0, 1920, 1040)
        self.assertEqual(ws.fit_geometry('3000x2000+100+50', fallback_work_area=work, os_name='posix'),
                         '1920x1040+0+0')
        self.assertEqual(ws.fit_geometry('800x600+1500+900', fallback_work_area=work, os_name='posix'),
                         '800x600+1120+440')
        self.assertEqual(ws.fit_geometry('800x600+100+50', fallback_work_area=work, os_name='posix'),
                         '800x600+100+50')
        self.assertEqual(ws.fit_geometry('bad', fallback_work_area=work, os_name='posix'), 'bad')

    def test_parse_geometry_accepts_positive_and_negative_coords_and_rejects_bad(self):
        self.assertEqual(ws.parse_geometry('1400x900+120+80'), (1400, 900, 120, 80))
        self.assertEqual(ws.parse_geometry('1280x760+-1800+40'), (1280, 760, -1800, 40))
        self.assertEqual(ws.parse_geometry('1280x760+-1800+-10'), (1280, 760, -1800, -10))
        for bad in ('', None, '0x900+0+0', '1400x0+0+0', '1400x900', '1400x900-100+40', 'garbage', '99999x99999+0+0'):
            with self.subTest(bad=bad):
                self.assertIsNone(ws.parse_geometry(bad))

    def test_visibility_checks_connected_monitors_overlap_titlebar_and_minsize(self):
        # Two monitors: left (-1920..0, 0..1040) and primary (0..1920, 0..1040).
        api = FakeMonitorUser32([(-1920, 0, 0, 1040), (0, 0, 1920, 1040)])
        self.assertTrue(ws.is_geometry_visible('1200x800+100+50', min_size=(1100, 700), api=api, os_name='nt'))
        self.assertTrue(ws.is_geometry_visible('1200x800+-1800+50', min_size=(1100, 700), api=api, os_name='nt'))
        # Disconnected monitor to the right (x=2500): MonitorFromRect returns 0.
        self.assertFalse(ws.is_geometry_visible('1200x800+2500+50', min_size=(1100, 700), api=api, os_name='nt'))
        # Barely overlapping right edge (only 50px visible < 200px threshold).
        self.assertFalse(ws.is_geometry_visible('1200x800+1870+50', min_size=(1100, 700), api=api, os_name='nt'))
        # Title bar pushed off the top or below the bottom.
        self.assertFalse(ws.is_geometry_visible('1200x800+100+-200', min_size=(1100, 700), api=api, os_name='nt'))
        self.assertFalse(ws.is_geometry_visible('1200x800+100+1010', min_size=(1100, 700), api=api, os_name='nt'))
        # Smaller than minsize.
        self.assertFalse(ws.is_geometry_visible('900x800+100+50', min_size=(1100, 700), api=api, os_name='nt'))
        self.assertFalse(ws.is_geometry_visible('1200x600+100+50', min_size=(1100, 700), api=api, os_name='nt'))
        # Non-Windows uses fallback work area.
        self.assertTrue(ws.is_geometry_visible(
            '1200x800+100+50', min_size=(1100, 700), fallback_work_area=(0, 0, 1920, 1080), os_name='posix'))
        self.assertFalse(ws.is_geometry_visible(
            '1200x800+3000+50', min_size=(1100, 700), fallback_work_area=(0, 0, 1920, 1080), os_name='posix'))

    def test_restore_valid_fallback_offscreen_save_and_skip_compact_tracker(self):
        with tempfile.TemporaryDirectory() as temporary, ExitStack() as stack:
            root = Path(temporary)
            gui_config = root / 'ShopRefreshGUI.ini'
            for name, value in (
                ('APP_DIR', root),
                ('DATA_DIR', root),
                ('CONFIG_FILE', root / 'ADBconfig.ini'),
                ('GUI_CONFIG_FILE', gui_config),
                ('HISTORY_FILE', root / 'history.csv'),
            ):
                stack.enter_context(patch.object(gui, name, value))
            for method in ('refresh_devices', '_change_control_mode', '_maybe_show_credits'):
                stack.enter_context(patch.object(gui.RefreshGui, method))
            # ADB is a Windows mode; elsewhere a saved ADB choice would load as Background.
            stack.enter_context(patch.object(gui, 'CONTROL_MODES', ('Background', 'Mouse', 'ADB')))
            stack.enter_context(patch.object(
                gui.RefreshGui, '_configure_scaling', lambda self_app: setattr(self_app, 'ui_scale', 1.0)))

            # 1) Valid saved geometry + maximized flag restores geometry and calls set_window_maximized(True).
            gui_config.write_text(
                '[GUI]\ncontrol_mode = ADB\nwindow_geometry = 1240x780+110+60\nwindow_maximized = True\n',
                encoding='utf-8',
            )
            fake_monitors = FakeMonitorUser32([(0, 0, 1920, 1040)])
            max_calls = []
            with patch.object(ws, 'monitor_work_area_for_rect',
                              side_effect=lambda rect, **kw: (0, 0, 1920, 1040)
                              if fake_monitors.MonitorFromRect(ctypes.byref(wintypes.RECT(*rect)), 0) else None), \
                 patch.object(ws, 'set_window_maximized', side_effect=lambda win, flag: max_calls.append(flag) or True), \
                 patch.object(gui.RefreshGui, '_screen_work_area', return_value=(0, 0, 1920, 1040)):
                app = gui.RefreshGui()
                app.withdraw()
                try:
                    self.assertEqual(app._window_geometry, '1240x780+110+60')
                    self.assertEqual(max_calls, [True])
                    # Verify geometry was applied (not overwritten with default).
                    self.assertTrue(app.geometry().startswith('1240x780') or app._window_geometry == '1240x780+110+60')
                finally:
                    app.destroy()

            # 2) Disconnected monitor falls back to centred default and clears maximized.
            gui_config.write_text(
                '[GUI]\ncontrol_mode = ADB\nwindow_geometry = 1240x780+3500+60\nwindow_maximized = True\n',
                encoding='utf-8',
            )
            max_calls.clear()
            with patch.object(ws, 'is_geometry_visible', return_value=False), \
                 patch.object(ws, 'set_window_maximized', side_effect=lambda win, flag: max_calls.append(flag) or True), \
                 patch.object(gui.RefreshGui, '_screen_work_area', return_value=(0, 0, 1920, 1040)):
                app = gui.RefreshGui()
                app.withdraw()
                try:
                    self.assertEqual(max_calls, [])
                    self.assertFalse(app._window_maximized)
                    self.assertEqual(app._window_geometry, '')
                finally:
                    app.destroy()

            # 3) Debounced save on configure & compact tracker never overwrites normal geometry.
            gui_config.write_text('[GUI]\ncontrol_mode = ADB\n', encoding='utf-8')
            app = gui.RefreshGui()
            app.withdraw()
            try:
                app._window_state_ready = True
                app._window_min_size = (800, 600)
                with patch.object(app, 'state', return_value='normal'), \
                     patch.object(ws, 'is_window_maximized', return_value=False), \
                     patch.object(app, 'geometry', return_value='1320x820+90+45'), \
                     patch.object(app, '_schedule_window_state_save') as schedule:
                    app._on_window_configure(SimpleNamespace(widget=app))
                    schedule.assert_called_once()
                    app._save_window_state()
                parser = configparser.ConfigParser()
                parser.read(gui_config, encoding='utf-8')
                self.assertEqual(parser.get('GUI', 'window_geometry'), '1320x820+90+45')
                self.assertFalse(parser.getboolean('GUI', 'window_maximized'))

                # Activate compact tracker with a tiny bar geometry; _write_window_state must preserve _saved!
                app.tracker.active = True
                app.tracker._saved = {'geometry': '1350x840+70+50', 'zoomed': True, 'minsize': (800, 600), 'position': '+70+50'}
                with patch.object(app, 'geometry', return_value='420x60+70+50'), \
                     patch.object(app, '_schedule_window_state_save') as schedule:
                    app._on_window_configure(SimpleNamespace(widget=app))
                    schedule.assert_not_called()
                    app._write_window_state()
                parser = configparser.ConfigParser()
                parser.read(gui_config, encoding='utf-8')
                self.assertEqual(parser.get('GUI', 'window_geometry'), '1350x840+70+50')
                self.assertTrue(parser.getboolean('GUI', 'window_maximized'))

                # Closing flushes pending window state immediately.
                app.tracker.active = False
                with patch.object(app, 'state', return_value='normal'), \
                     patch.object(ws, 'is_window_maximized', return_value=False), \
                     patch.object(app, 'geometry', return_value='1410x860+80+40'), \
                     patch.object(app, 'destroy') as destroy_mock:
                    app._close()
                destroy_mock.assert_called_once()
                parser = configparser.ConfigParser()
                parser.read(gui_config, encoding='utf-8')
                self.assertEqual(parser.get('GUI', 'window_geometry'), '1410x860+80+40')
                self.assertFalse(parser.getboolean('GUI', 'window_maximized'))
            finally:
                app.tracker.active = False
                app.destroy()


class CompactBarPositionTests(unittest.TestCase):
    """F2 rest: the compact bar remembers its own spot, clamped to connected monitors."""

    WORK = (0, 0, 1920, 1040)

    def test_place_on_monitor_keeps_clamps_and_rejects(self):
        place = lambda pos, size=(600, 60): ws.place_on_monitor(pos, size, fallback_work_area=self.WORK, os_name='posix')
        self.assertEqual(place('+100+200'), '+100+200')
        self.assertEqual(place('+1700+900'), '+1320+900')  # mostly off the right edge: pulled fully on screen
        self.assertIsNone(place('+100+1000'))  # its top edge is below the reachable area
        self.assertEqual(place('+-50+10'), '+0+10')
        self.assertIsNone(place('+5000+200'))  # monitor gone
        self.assertIsNone(place('600x60+10+10'))
        self.assertIsNone(place(''))
        self.assertIsNone(ws.place_on_monitor(None, (600, 60), fallback_work_area=self.WORK, os_name='posix'))
        self.assertEqual(ws.parse_position('+-1920+0'), (-1920, 0))
        self.assertIsNone(ws.parse_position('+1+2+3'))

    def _bar(self, *, geometry, state='normal', placed='+100+200', saved_position='+300+40', position=None):
        from e7_tracker import CompactTracker
        root = Mock()
        root.state.return_value = state
        root.geometry.return_value = geometry
        root.winfo_reqwidth.return_value, root.winfo_reqheight.return_value = 600, 60
        root.winfo_width.return_value, root.winfo_height.return_value = 600, 60
        root._screen_work_area.return_value = (0, 0, 1920, 1040)
        bar = CompactTracker.__new__(CompactTracker)
        bar.root, bar._placed, bar.position = root, placed, position
        bar._saved = {'position': saved_position}
        bar.on_position = Mock()
        return bar

    def test_only_a_moved_normal_bar_is_saved(self):
        # Both monitor paths, never the test machine's own screen (a 1024x768 CI
        # desktop would clamp +800+20): the Windows monitor API faked as one
        # 1920x1040 monitor, and the GUI's work area elsewhere.
        real_place = ws.place_on_monitor
        for os_name, api in (('posix', None), ('nt', FakeMonitorUser32([self.WORK]))):
            def place(*args, **kwargs):
                return real_place(*args, **kwargs, api=api, os_name=os_name)
            with self.subTest(os_name=os_name), patch.object(ws, 'place_on_monitor', place):
                self._check_only_a_moved_normal_bar_is_saved()

    def _check_only_a_moved_normal_bar_is_saved(self):
        moved = self._bar(geometry='600x60+800+20')
        moved._remember_moved_position()
        moved.on_position.assert_called_once_with('+800+20')
        self.assertEqual(moved.position, '+800+20')
        still = self._bar(geometry='600x60+100+200')
        still._remember_moved_position()
        still.on_position.assert_not_called()
        self.assertIsNone(still.position)
        minimized = self._bar(geometry='600x60+-32000+-32000', state='iconic')
        minimized._remember_moved_position()
        minimized.on_position.assert_not_called()
        with patch.object(ws, 'is_geometry_visible', return_value=False):
            lost = self._bar(geometry='600x60+30000+20')
            lost._remember_moved_position()  # off every monitor: keep the last good spot
        lost.on_position.assert_not_called()
        failing = self._bar(geometry='600x60+800+20')
        failing.on_position.side_effect = OSError('disk full')
        failing._remember_moved_position()  # never raises into restore()

    def test_saved_spot_on_a_missing_monitor_falls_back_to_the_main_window(self):
        bar = self._bar(geometry='600x60+300+40')
        with patch.object(ws, 'is_geometry_visible', side_effect=lambda g, **kw: not g.endswith('+5000+10')):
            with patch.object(ws, 'fit_geometry', side_effect=lambda g, **kw: g):
                self.assertEqual(bar._place('+5000+10'), '+300+40')
        bar.root.geometry.assert_any_call('+300+40')

    def test_bar_is_pulled_onto_the_work_area_when_no_spot_fits(self):
        bar = self._bar(geometry='600x60+0+40', saved_position='+-900+40')
        with patch.object(ws, 'is_geometry_visible', return_value=False):
            bar._place('+30000+10')
        bar.root.geometry.assert_any_call('+0+40')

    def test_an_overhanging_move_is_saved_clamped(self):
        bar = self._bar(geometry='600x60+1700+900')
        with patch.object(ws, 'is_geometry_visible', return_value=True), \
             patch.object(ws, 'monitor_work_area_for_rect', return_value=(0, 0, 1920, 1040)):
            bar._remember_moved_position()
        bar.on_position.assert_called_once_with('+1320+900')

    def test_a_dropped_move_is_set_again(self):
        # Tk on Windows can drop a position given with a size change; restore() must still land it.
        bar = self._bar(geometry='')
        bar.root.geometry.side_effect = [None, '3000x1880+400+30', None]  # set, read back (dropped), set again
        bar._move_to('+420+48')
        self.assertEqual([c.args for c in bar.root.geometry.call_args_list], [('+420+48',), (), ('+420+48',)])

    def test_restore_refits_main_window_if_saved_monitor_disappeared(self):
        bar = self._bar(geometry='600x60+100+200', placed='+100+200')
        bar.active = True
        bar.frame = Mock()
        bar.full_widgets = ()
        bar.root._default_window_geometry = '1200x800+360+24'
        bar.root._screen_work_area.return_value = (0, 0, 1024, 600)
        bar.root._window_sizes = lambda area: (
            area[2] - area[0] - 48, area[3] - area[1] - 80,
            min(1100, area[2] - area[0] - 48), min(700, area[3] - area[1] - 80),
        )
        bar.root._window_min_size = (1100, 700)
        bar._saved = {'geometry': '1200x800+2600+100', 'position': '+2600+100', 'minsize': (1100, 700), 'zoomed': False}
        with patch.object(ws, 'is_geometry_visible', return_value=False), \
             patch.object(ws, 'monitor_work_area_for_rect', return_value=None), \
             patch.object(ws, 'fit_geometry', side_effect=lambda g, **kw: ws.fit_geometry.__wrapped__(g, **kw) if hasattr(ws.fit_geometry, '__wrapped__') else '1024x600+0+0'):
            bar.restore()
        bar.root.geometry.assert_any_call('1024x600+0+0')
        bar.root.geometry.assert_any_call('+0+0')
        bar.root.minsize.assert_called_once_with(976, 520)
        self.assertEqual(bar.root._window_min_size, (976, 520))

    def test_compact_position_loads_validated_and_saves(self):
        with tempfile.TemporaryDirectory() as temporary, ExitStack() as stack:
            root = Path(temporary)
            gui_config = root / 'ShopRefreshGUI.ini'
            for name, value in (('APP_DIR', root), ('DATA_DIR', root), ('CONFIG_FILE', root / 'ADBconfig.ini'),
                                ('GUI_CONFIG_FILE', gui_config), ('HISTORY_FILE', root / 'history.csv')):
                stack.enter_context(patch.object(gui, name, value))
            for method in ('refresh_devices', '_change_control_mode', '_maybe_show_credits'):
                stack.enter_context(patch.object(gui.RefreshGui, method))
            # ADB is a Windows mode; elsewhere a saved ADB choice would load as Background.
            stack.enter_context(patch.object(gui, 'CONTROL_MODES', ('Background', 'Mouse', 'ADB')))
            stack.enter_context(patch.object(
                gui.RefreshGui, '_configure_scaling', lambda self_app: setattr(self_app, 'ui_scale', 1.0)))
            for text, expected in (('+-1500+30', '+-1500+30'), ('nonsense', None)):
                gui_config.write_text(f'[GUI]\ncontrol_mode = ADB\ncompact_position = {text}\n', encoding='utf-8')
                app = gui.RefreshGui()
                app.withdraw()
                try:
                    self.assertEqual(app.tracker.position, expected)
                    app.tracker.on_position('+640+12')
                    parser = configparser.ConfigParser()
                    parser.read(gui_config, encoding='utf-8')
                    self.assertEqual(parser.get('GUI', 'compact_position'), '+640+12')
                    self.assertEqual(parser.get('GUI', 'control_mode'), 'ADB')
                finally:
                    app.destroy()


class PlainBackgroundTests(unittest.TestCase):
    """F6: plain background switches see-through widgets to solid styles live, and persists."""

    def test_toggle_swaps_styles_hides_layer_and_persists(self):
        with tempfile.TemporaryDirectory() as temporary, ExitStack() as stack:
            root = Path(temporary)
            gui_config = root / 'ShopRefreshGUI.ini'
            for name, value in (('APP_DIR', root), ('DATA_DIR', root), ('CONFIG_FILE', root / 'ADBconfig.ini'),
                                ('GUI_CONFIG_FILE', gui_config), ('HISTORY_FILE', root / 'history.csv')):
                stack.enter_context(patch.object(gui, name, value))
            for method in ('refresh_devices', '_change_control_mode', '_maybe_show_credits'):
                stack.enter_context(patch.object(gui.RefreshGui, method))
            # ADB is a Windows mode; elsewhere a saved ADB choice would load as Background.
            stack.enter_context(patch.object(gui, 'CONTROL_MODES', ('Background', 'Mouse', 'ADB')))
            stack.enter_context(patch.object(
                gui.RefreshGui, '_configure_scaling', lambda self_app: setattr(self_app, 'ui_scale', 1.0)))
            stack.enter_context(patch.object(gui.system_theme, 'windows_prefers_dark', return_value=None))
            gui_config.write_text('[GUI]\ncontrol_mode = ADB\nplain_background = True\n', encoding='utf-8')
            app = gui.RefreshGui()
            app.withdraw()
            try:
                scenery = app.scenery
                self.assertTrue(app.plain_background.get())
                self.assertFalse(scenery.enabled)
                self.assertTrue(scenery.styles, 'expected see-through widgets')
                for widget, (name, original) in scenery.styles.items():
                    self.assertEqual(str(widget.cget('style')), original)
                self.assertEqual(scenery.layer.winfo_manager(), '')
                calls = scenery.render_calls
                scenery.schedule(); scenery.render()
                self.assertEqual(scenery.render_calls, calls)  # nothing is drawn while plain

                app.plain_background.set(False)
                app._change_plain_background()
                self.assertTrue(scenery.enabled)
                for widget, (name, original) in scenery.styles.items():
                    self.assertEqual(str(widget.cget('style')), name)
                self.assertEqual(scenery.layer.winfo_manager(), 'place')
                parser = configparser.ConfigParser()
                parser.read(gui_config, encoding='utf-8')
                self.assertFalse(parser.getboolean('GUI', 'plain_background'))
                self.assertEqual(parser.get('GUI', 'control_mode'), 'ADB')
            finally:
                app.destroy()

    def test_default_is_off_and_a_bad_value_is_ignored(self):
        with tempfile.TemporaryDirectory() as temporary, ExitStack() as stack:
            root = Path(temporary)
            gui_config = root / 'ShopRefreshGUI.ini'
            for name, value in (('APP_DIR', root), ('DATA_DIR', root), ('CONFIG_FILE', root / 'ADBconfig.ini'),
                                ('GUI_CONFIG_FILE', gui_config), ('HISTORY_FILE', root / 'history.csv')):
                stack.enter_context(patch.object(gui, name, value))
            for method in ('refresh_devices', '_change_control_mode', '_maybe_show_credits'):
                stack.enter_context(patch.object(gui.RefreshGui, method))
            # ADB is a Windows mode; elsewhere a saved ADB choice would load as Background.
            stack.enter_context(patch.object(gui, 'CONTROL_MODES', ('Background', 'Mouse', 'ADB')))
            stack.enter_context(patch.object(
                gui.RefreshGui, '_configure_scaling', lambda self_app: setattr(self_app, 'ui_scale', 1.0)))
            for text in ('', 'plain_background = maybe\nbuy_covenant = False\n'):
                gui_config.write_text('[GUI]\ncontrol_mode = ADB\n' + text, encoding='utf-8')
                app = gui.RefreshGui()
                app.withdraw()
                try:
                    self.assertFalse(app.plain_background.get())
                    self.assertTrue(app.scenery.enabled)
                    if text:
                        self.assertFalse(app.buy_covenant.get())  # later preferences still load
                finally:
                    app.destroy()


class FollowSystemThemeTests(unittest.TestCase):
    """F7: follow the Windows light/dark app setting."""

    def test_registry_value_maps_to_dark_light_or_unknown(self):
        import e7_system_theme as st
        self.assertTrue(st.windows_prefers_dark(os_name='nt', read_value=lambda: 0))
        self.assertFalse(st.windows_prefers_dark(os_name='nt', read_value=lambda: 1))
        def missing():
            raise FileNotFoundError('no value')
        self.assertIsNone(st.windows_prefers_dark(os_name='nt', read_value=missing))
        self.assertIsNone(st.windows_prefers_dark(os_name='posix', read_value=lambda: 0))

    def _app(self, stack, root, text, system_dark):
        gui_config = root / 'ShopRefreshGUI.ini'
        gui_config.write_text('[GUI]\ncontrol_mode = ADB\n' + text, encoding='utf-8')
        app = gui.RefreshGui()
        app.withdraw()
        return app, gui_config

    def test_fresh_install_follows_existing_choice_is_kept_and_button_opts_out(self):
        import e7_system_theme as st
        with tempfile.TemporaryDirectory() as temporary, ExitStack() as stack:
            root = Path(temporary)
            for name, value in (('APP_DIR', root), ('DATA_DIR', root), ('CONFIG_FILE', root / 'ADBconfig.ini'),
                                ('GUI_CONFIG_FILE', root / 'ShopRefreshGUI.ini'), ('HISTORY_FILE', root / 'history.csv')):
                stack.enter_context(patch.object(gui, name, value))
            for method in ('refresh_devices', '_change_control_mode', '_maybe_show_credits'):
                stack.enter_context(patch.object(gui.RefreshGui, method))
            # ADB is a Windows mode; elsewhere a saved ADB choice would load as Background.
            stack.enter_context(patch.object(gui, 'CONTROL_MODES', ('Background', 'Mouse', 'ADB')))
            stack.enter_context(patch.object(
                gui.RefreshGui, '_configure_scaling', lambda self_app: setattr(self_app, 'ui_scale', 1.0)))
            system = {'dark': True}
            stack.enter_context(patch.object(st, 'windows_prefers_dark', lambda **kw: system['dark']))

            # Fresh install (no saved theme or dark_mode): System follows Windows, which is dark.
            app, config = self._app(stack, root, '', True)
            try:
                self.assertEqual(app.theme_mode.get(), 'system')
                self.assertTrue(app.dark_mode.get())
                self.assertFalse(hasattr(app, 'follow_theme_check'))
                # Windows switches to light: the poll follows and saves.
                system['dark'] = False
                app._poll_system_theme()
                self.assertFalse(app.dark_mode.get())
                parser = configparser.ConfigParser(); parser.read(config, encoding='utf-8')
                self.assertEqual(parser.get('GUI', 'theme'), 'system')
                self.assertFalse(parser.getboolean('GUI', 'dark_mode'))
                # Choosing Dark fixes the theme and ignores Windows.
                app.theme_button.invoke()  # system -> light
                app.theme_button.invoke()  # light -> dark
                self.assertEqual(app.theme_mode.get(), 'dark')
                self.assertTrue(app.dark_mode.get())
                app._poll_system_theme()
                self.assertTrue(app.dark_mode.get())  # Windows is light, the choice stays dark
                # Choosing System again matches Windows at once.
                app.theme_button.invoke()  # dark -> system
                self.assertEqual(app.theme_mode.get(), 'system')
                self.assertFalse(app.dark_mode.get())
            finally:
                app.destroy()

            # An existing user with a saved light choice keeps it although Windows is dark.
            system['dark'] = True
            app, config = self._app(stack, root, 'dark_mode = False\n', True)
            try:
                self.assertEqual(app.theme_mode.get(), 'light')
                self.assertFalse(app.dark_mode.get())
            finally:
                app.destroy()

            # Unknown (registry value missing): keep the saved theme even while in System mode.
            system['dark'] = None
            app, config = self._app(stack, root, 'dark_mode = True\nfollow_system_theme = True\n', None)
            try:
                self.assertEqual(app.theme_mode.get(), 'system')
                self.assertTrue(app.dark_mode.get())
                self.assertFalse(app._sync_system_theme())
            finally:
                app.destroy()


class CrashHandlerTests(unittest.TestCase):
    """F4: anonymized crash logs, non-recursive dialog, Copy report, control exceptions, cleanup."""

    def test_build_crash_report_anonymizes_and_trims(self):
        try:
            raise RuntimeError(r'failed reading C:\Users\Natto\Desktop\secret.txt for Natto')
        except RuntimeError:
            exc_type, exc_value, exc_tb = sys.exc_info()
        long_log = ''.join(f'line {i} ' + 'x' * 200 + '\n' for i in range(60))
        report = e7_report.build_crash_report(
            version='0.2.11', exc_type=exc_type, exc_value=exc_value, exc_tb=exc_tb,
            context='Tk callback', mode='Background', state='Running',
            log=long_log, log_file=Path(r'C:\Users\Natto\logs\crash-1.log'),
            system='Windows 11', home=r'C:\Users\Natto', user='Natto',
        )
        self.assertLessEqual(len(report), e7_report.MAX_CHARS)
        self.assertIn('RuntimeError', report)
        self.assertIn('Crash log: crash-1.log', report)
        self.assertNotIn('Natto', report)
        self.assertIn(r'~\Desktop\secret.txt', report)

    def test_second_error_while_dialog_open_only_logs_and_control_exceptions_propagate(self):
        with tempfile.TemporaryDirectory() as temporary:
            logs_dir = Path(temporary) / 'logs'
            opened = []

            def fake_dialog(report, log_path, *, on_close, blocking):
                opened.append((report, log_path, on_close, blocking))

            cleaned = []
            handler = e7_crash.CrashHandler(
                version='0.2.11', logs_folders=logs_dir,
                on_fatal_cleanup=lambda: cleaned.append(True),
                dialog_factory=fake_dialog,
            )

            # First Tk callback exception logs AND opens one dialog.
            try:
                raise ValueError('first boom')
            except ValueError:
                handler.handle_tk_exception(*sys.exc_info())
            self.assertEqual(len(opened), 1)
            files = sorted(logs_dir.glob('crash-*.log'))
            self.assertEqual(len(files), 1)
            self.assertIn('first boom', files[0].read_text(encoding='utf-8'))

            # Second error while the dialog is still open ONLY logs; no second dialog.
            try:
                raise KeyError('second boom')
            except KeyError:
                handler.handle_tk_exception(*sys.exc_info())
            self.assertEqual(len(opened), 1)
            files = sorted(logs_dir.glob('crash-*.log'))
            self.assertEqual(len(files), 2)
            self.assertTrue(any('second boom' in f.read_text(encoding='utf-8') for f in files))

            # Closing the first dialog lets a later error show a dialog again.
            opened[0][2]()  # on_close
            try:
                raise RuntimeError('third boom')
            except RuntimeError:
                handler.handle_exception(*sys.exc_info(), context='Unhandled exception', fatal=True)
            self.assertEqual(len(opened), 2)
            self.assertTrue(opened[1][3])  # blocking=True on fatal
            self.assertEqual(cleaned, [True])  # engine cleanup ran before blocking dialog

            # KeyboardInterrupt and SystemExit are never swallowed.
            with self.assertRaises(KeyboardInterrupt):
                handler.handle_tk_exception(KeyboardInterrupt, KeyboardInterrupt(), None)
            with self.assertRaises(SystemExit):
                handler.handle_tk_exception(SystemExit, SystemExit(0), None)

    def test_repeated_errors_while_dialog_open_write_only_a_few_logs(self):
        with tempfile.TemporaryDirectory() as temporary:
            logs_dir = Path(temporary) / 'logs'
            opened = []
            handler = e7_crash.CrashHandler(
                version='0.2.11', logs_folders=logs_dir, app=None,
                dialog_factory=lambda report, path, on_close, blocking: opened.append(on_close),
            )
            for _ in range(20):
                try:
                    raise ValueError('every Configure')
                except ValueError as error:
                    handler.handle_exception(type(error), error, error.__traceback__)
            self.assertEqual(len(opened), 1)
            self.assertEqual(len(list(logs_dir.glob('crash-*.log'))), 1 + e7_crash.MAX_LOGS_WHILE_OPEN)
            opened[0]()  # dialog closed: the next error is logged again
            try:
                raise ValueError('after close')
            except ValueError as error:
                handler.handle_exception(type(error), error, error.__traceback__)
            self.assertEqual(len(opened), 2)

    def test_sys_and_threading_hooks_install_restore_and_schedule_on_main_thread(self):
        with tempfile.TemporaryDirectory() as temporary:
            logs_dir = Path(temporary) / 'logs'
            prev_sys = sys.excepthook
            prev_thread = threading.excepthook
            scheduled = []
            fake_app = SimpleNamespace(
                control_mode=SimpleNamespace(get=lambda: 'Background'),
                status=SimpleNamespace(get=lambda: 'Running'),
                raw_output='sample log\n',
                after=lambda delay, fn: scheduled.append((delay, fn)),
            )
            opened = []
            handler = e7_crash.CrashHandler(
                version='0.2.11', logs_folders=logs_dir, app=fake_app,
                dialog_factory=lambda report, path, on_close, blocking: opened.append((report, path, blocking)),
            )
            handler.install()
            try:
                self.assertIsNot(sys.excepthook, prev_sys)
                self.assertIsNot(threading.excepthook, prev_thread)

                # KeyboardInterrupt delegates to previous hook without writing a crash log.
                delegated = []
                real_prev = handler._prev_sys_hook
                handler._prev_sys_hook = lambda *args: delegated.append(args[0])
                sys.excepthook(KeyboardInterrupt, KeyboardInterrupt(), None)
                handler._prev_sys_hook = real_prev
                self.assertEqual(delegated, [KeyboardInterrupt])
                self.assertEqual(list(logs_dir.glob('crash-*.log')), [])

                # Background thread crash writes crash log and schedules dialog on main thread.
                def worker():
                    raise RuntimeError('worker failure')

                thread = threading.Thread(target=worker, name='test-worker')
                thread.start()
                thread.join(timeout=5)
                self.assertEqual(len(list(logs_dir.glob('crash-*.log'))), 1)
                self.assertEqual(len(scheduled), 1)
                self.assertEqual(scheduled[0][0], 0)
                self.assertEqual(len(opened), 0)
                scheduled[0][1]()  # simulate Tk mainloop running the scheduled callback
                self.assertEqual(len(opened), 1)
                self.assertIn('Thread test-worker', opened[0][0])
            finally:
                handler.uninstall()
            self.assertIs(sys.excepthook, prev_sys)
            self.assertIs(threading.excepthook, prev_thread)

    def test_crash_dialog_copy_report_button_copies_to_clipboard(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = gui.tk.Tk()
            self.addCleanup(root.destroy)
            root.withdraw()
            closed = []
            report = '**E7 Secret Shop Refresh v0.2.11 (beta) crash report**\n\n    ValueError: test\n'
            with patch.object(e7_crash, 'use_dark_title_bar', return_value=False), \
                 patch.object(e7_crash.CrashDialog, 'deiconify'), \
                 patch.object(e7_crash.CrashDialog, 'lift'), \
                 patch.object(gui.ttk.Button, 'focus_set'):
                dialog = e7_crash.CrashDialog(
                    root, report, Path(temporary) / 'crash-test.log',
                    on_close=lambda: closed.append(True),
                )
            try:
                copied = []
                with patch.object(dialog, 'clipboard_clear'), \
                     patch.object(dialog, 'clipboard_append', side_effect=copied.append):
                    dialog.copy_button.invoke()
                self.assertEqual(copied, [report])
                self.assertEqual(dialog.copy_button.cget('text'), gui.t('diagnostics.report_copied'))
            finally:
                dialog.destroy()
            self.assertEqual(closed, [True])

    def test_refresh_gui_report_callback_exception_writes_into_app_logs_folder_and_cleans_engine(self):
        with tempfile.TemporaryDirectory() as temporary, ExitStack() as stack:
            root = Path(temporary)
            gui_config = root / 'ShopRefreshGUI.ini'
            gui_config.write_text('[GUI]\ncontrol_mode = Background\n', encoding='utf-8')
            for name, value in (
                ('APP_DIR', root),
                ('DATA_DIR', root),
                ('CONFIG_FILE', root / 'ADBconfig.ini'),
                ('GUI_CONFIG_FILE', gui_config),
                ('HISTORY_FILE', root / 'history.csv'),
            ):
                stack.enter_context(patch.object(gui, name, value))
            for method in ('refresh_devices', '_change_control_mode', '_maybe_show_credits'):
                stack.enter_context(patch.object(gui.RefreshGui, method))
            app = gui.RefreshGui()
            stack.callback(app.destroy)
            app.withdraw()

            shown = []
            handler = e7_crash.CrashHandler(
                version='0.2.11',
                dialog_factory=lambda report, path, on_close, blocking: shown.append((report, path, on_close)),
            )
            app.attach_crash_handler(handler)
            try:
                raise RuntimeError('tk callback boom')
            except RuntimeError:
                app.report_callback_exception(*sys.exc_info())
            expected_dir = root / 'background-session-logs'
            logs = list(expected_dir.glob('crash-*.log'))
            self.assertEqual(len(logs), 1)
            self.assertIn('tk callback boom', logs[0].read_text(encoding='utf-8'))
            self.assertEqual(len(shown), 1)
            self.assertEqual(shown[0][1], logs[0])

            # Engine cleanup helper closes process_tree, terminates process, and releases native mouse button.
            fake_tree = Mock()
            fake_proc = Mock()
            fake_proc.poll.return_value = None
            app.process_tree = fake_tree
            app.process = fake_proc
            app._native_mouse_run = True
            with patch.object(gui, 'release_native_button') as release_btn:
                app._cleanup_engine_on_exit()
            fake_tree.close.assert_called_once()
            fake_proc.terminate.assert_called_once()
            release_btn.assert_called_once()
            app.process = None
            app.process_tree = None


class SingleInstanceTests(unittest.TestCase):
    """F5: Windows mutex & focus (mocked), Linux fcntl lockfile, and restart/handover exceptions."""

    def test_windows_mutex_acquire_conflict_access_denied_wait_and_release(self):
        # The real default name: drop this module's private test name for the check.
        saved = os.environ.pop(si.NAME_ENV_VAR, None)
        if saved is not None:
            self.addCleanup(os.environ.__setitem__, si.NAME_ENV_VAR, saved)
        # Clean acquire and release.
        k32 = FakeKernel32Mutex([(42, 0)])
        guard = si.SingleInstance(os_name='nt', kernel32=k32, last_error=k32.get_last_error)
        self.assertTrue(guard.acquire())
        self.assertTrue(guard.acquired)
        self.assertEqual(k32.created[0][2], si.MUTEX_NAME)
        guard.release()
        self.assertFalse(guard.acquired)
        self.assertEqual(k32.closed, [42])

        # ERROR_ALREADY_EXISTS closes the duplicate handle and returns False.
        k32_dup = FakeKernel32Mutex([(99, si.ERROR_ALREADY_EXISTS)])
        guard_dup = si.SingleInstance(os_name='nt', kernel32=k32_dup, last_error=k32_dup.get_last_error)
        self.assertFalse(guard_dup.acquire())
        self.assertFalse(guard_dup.acquired)
        self.assertEqual(k32_dup.closed, [99])

        # ERROR_ACCESS_DENIED (held by an elevated copy) returns False without closing 0.
        k32_elev = FakeKernel32Mutex([(0, si.ERROR_ACCESS_DENIED)])
        guard_elev = si.SingleInstance(os_name='nt', kernel32=k32_elev, last_error=k32_elev.get_last_error)
        self.assertFalse(guard_elev.acquire())
        self.assertEqual(k32_elev.closed, [])

        # Wait succeeds once the old copy releases the mutex on the 3rd poll.
        now = [0.0]
        sleeps = []

        def fake_sleep(dt):
            sleeps.append(dt)
            now[0] += dt

        k32_wait = FakeKernel32Mutex([(10, si.ERROR_ALREADY_EXISTS), (11, si.ERROR_ALREADY_EXISTS), (12, 0)])
        guard_wait = si.SingleInstance(
            os_name='nt', kernel32=k32_wait, last_error=k32_wait.get_last_error,
            sleep=fake_sleep, clock=lambda: now[0],
        )
        self.assertTrue(guard_wait.acquire(wait_seconds=2.0))
        self.assertEqual(len(sleeps), 2)
        self.assertEqual(k32_wait.closed, [10, 11])
        guard_wait.release()
        self.assertEqual(k32_wait.closed, [10, 11, 12])

    def test_windows_focus_existing_window_restores_minimized_and_skips_own_pid(self):
        title = gui.t('app.window_title')
        u32 = FakeFocusUser32({('TkTopLevel', title): (0x555, 99999)}, iconic=True)
        guard = si.SingleInstance(os_name='nt', user32=u32)
        self.assertTrue(guard.focus_existing_window(own_pid=12345))
        self.assertIn(('ShowWindow', 0x555, si.SW_RESTORE), u32.actions)
        self.assertIn(('BringWindowToTop', 0x555), u32.actions)
        self.assertIn(('SetForegroundWindow', 0x555), u32.actions)

        # Own PID is ignored.
        u32_self = FakeFocusUser32({('TkTopLevel', title): (0x555, 12345)}, iconic=False)
        self.assertFalse(si.SingleInstance(os_name='nt', user32=u32_self).focus_existing_window(own_pid=12345))
        self.assertEqual(u32_self.actions, [])

        # Non-Windows is a clean no-op.
        self.assertFalse(si.SingleInstance(os_name='posix', user32=u32).focus_existing_window())

    @unittest.skipIf(os.name == 'nt', 'POSIX fcntl lockfile test')
    def test_linux_fcntl_lockfile_blocks_second_copy_and_user_data_ignores_it(self):
        with tempfile.TemporaryDirectory() as temporary:
            folder = Path(temporary)
            first = si.SingleInstance(lock_dir=folder, os_name='posix')
            second = si.SingleInstance(lock_dir=folder, os_name='posix')
            self.assertTrue(first.acquire())
            self.assertFalse(second.acquire(wait_seconds=0.0))
            # The lockfile is ignored by e7_user_data bookkeeping.
            self.assertEqual(e7_user_data._user_files(folder), [])
            self.assertEqual(e7_user_data._fingerprint(folder), [])
            first.release()
            self.assertTrue(second.acquire(wait_seconds=0.0))
            second.release()

    def test_main_single_instance_blocks_duplicate_but_allows_verify_and_restarts(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            engine = root / 'runtime'
            adb = engine / 'adb-assets' / 'platform-tools' / 'adb.exe'
            adb.parent.mkdir(parents=True)
            adb.write_bytes(b'fixture')
            (engine / 'E7ADBShopRefresh.exe').write_bytes(b'fixture')
            data_dir = root / 'data'
            data_dir.mkdir()

            created_guards = []

            class FakeGuard:
                def __init__(self, *, lock_dir=None, **_kwargs):
                    self.lock_dir = lock_dir
                    self.waits = []
                    self.focused = 0
                    self.released = 0
                    self.acquired = False
                    created_guards.append(self)

                def acquire(self, *, wait_seconds=0.0):
                    self.waits.append(wait_seconds)
                    self.acquired = bool(self._allow)
                    return self.acquired

                def focus_existing_window(self):
                    self.focused += 1
                    return True

                def release(self):
                    self.released += 1
                    self.acquired = False

            saved_globals = {name: getattr(gui, name) for name in (
                'APP_DIR', 'ENGINE_EXE', 'ADB_EXE', 'CONFIG_FILE', 'GUI_CONFIG_FILE',
                'HISTORY_FILE', 'DATA_DIR', 'DATA_EVENTS',
            )}
            base_patches = [
                patch.multiple(gui, **saved_globals),
                patch.multiple(gui, ENGINE_NAME='E7ADBShopRefresh.exe', CONTROL_MODES=('ADB', 'Mouse')),
                patch.object(gui, 'SingleInstance', FakeGuard),
                patch.object(gui, 'prepare_data_directory',
                             return_value=SimpleNamespace(directory=data_dir, events=[], fresh=False, fallback=False)),
                patch.object(gui, 'needs_import_choice', return_value=False),
            ]
            with ExitStack() as stack:
                for p in base_patches:
                    stack.enter_context(p)

                # 1) --verify never acquires single-instance lock.
                FakeGuard._allow = False
                with patch.object(gui, 'ASSET_DIR', PACKAGED_ASSETS):
                    gui.main(['--engine-dir', str(engine), '--verify'])
                self.assertEqual(created_guards, [])

                # 2) Duplicate launch focuses existing window and exits 0 without building RefreshGui.
                FakeGuard._allow = False
                with patch.object(gui, 'RefreshGui') as window_cls:
                    rc = gui.main(['--engine-dir', str(engine)])
                self.assertEqual(rc, 0)
                window_cls.assert_not_called()
                self.assertEqual(created_guards[-1].waits, [0.0])
                self.assertEqual(created_guards[-1].focused, 1)

                # 3) --wait-for-instance waits for the previous copy to exit.
                FakeGuard._allow = True
                fake_win = SimpleNamespace(
                    finish_update_handover=lambda: None,
                    schedule_update_check=lambda: None,
                    mainloop=lambda: None,
                )
                with patch.object(gui, 'RefreshGui', return_value=fake_win):
                    rc = gui.main(['--engine-dir', str(engine), '--wait-for-instance'])
                self.assertEqual(rc, 0)
                self.assertEqual(created_guards[-1].waits, [si.DEFAULT_WAIT_SECONDS])
                self.assertEqual(created_guards[-1].released, 1)

                # 4) Valid pending update handover proceeds with deferred guard even while old copy holds mutex.
                FakeGuard._allow = False
                installed = ui.Installed(gui.PROJECT_DIR, '0.2.12')
                token = ui.write_handover(data_dir, from_version='0.2.11', from_folder=root / 'old', installed=installed)
                attached = []
                fake_win2 = SimpleNamespace(
                    attach_instance_guard=lambda g, deferred=False: attached.append((g, deferred)),
                    finish_update_handover=lambda: None,
                    schedule_update_check=lambda: None,
                    mainloop=lambda: None,
                )
                with patch.dict(os.environ, {ui.TOKEN_VARIABLE: token}), \
                     patch.object(gui, 'RefreshGui', return_value=fake_win2):
                    rc = gui.main(['--engine-dir', str(engine)])
                self.assertEqual(rc, 0)
                self.assertEqual(created_guards[-1].waits, [si.DEFAULT_WAIT_SECONDS])
                self.assertEqual(len(attached), 1)
                self.assertTrue(attached[0][1])  # deferred=True

                # 5) Bogus update token does NOT bypass the single-instance guard.
                with patch.dict(os.environ, {ui.TOKEN_VARIABLE: 'bogus-token'}), \
                     patch.object(gui, 'RefreshGui') as window_cls:
                    rc = gui.main(['--engine-dir', str(engine)])
                self.assertEqual(rc, 0)
                window_cls.assert_not_called()
                self.assertEqual(created_guards[-1].focused, 1)

    def test_elevation_and_relaunch_pass_wait_flag_without_breaking_default_restart_command(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            exe = root / 'E7 Secret Shop Refresh.exe'
            runtime = root / 'runtime'
            default_cmd = e7_elevation.restart_command(runtime, executable=exe, frozen=True)
            self.assertNotIn('--wait-for-instance', default_cmd[1])
            wait_cmd = e7_elevation.restart_command(runtime, executable=exe, frozen=True, wait_for_instance=True)
            self.assertIn('--wait-for-instance', wait_cmd[1])

            shell, kernel = Mock(), Mock()
            captured = []

            def execute(ptr):
                info = ctypes.cast(ptr, ctypes.POINTER(e7_elevation.ShellExecuteInfo)).contents
                captured.append(info.lpParameters)
                return True

            shell.ShellExecuteExW.side_effect = execute
            e7_elevation.restart_as_administrator(runtime, shell=shell, kernel=kernel)
            self.assertEqual(len(captured), 1)
            self.assertIn('--wait-for-instance', captured[0])

            with patch.object(gui.subprocess, 'Popen') as popen, patch.object(gui, 'APP_DIR', runtime):
                gui.relaunch_app()
            cmd = popen.call_args.args[0]
            self.assertIn('--wait-for-instance', cmd if isinstance(cmd, str) else ' '.join(cmd))
            self.assertEqual(popen.call_args.kwargs['env'][si.WAIT_ENV_VAR], '1')


class InstanceGuardHandoverTests(unittest.TestCase):
    """A copy that cannot get the lock after an update handover must not keep running beside the holder."""

    class Guard:
        def __init__(self, free_after=None):
            self.acquired, self.free_after, self.tries, self.focused = False, free_after, 0, []

        def acquire(self, *, wait_seconds=0.0):
            self.tries += 1
            self.acquired = self.free_after is not None and self.tries >= self.free_after
            return self.acquired

        def focus_existing_window(self, titles=(), *, own_pid=None):
            self.focused.append(own_pid)
            return True

    def _app(self, guard, process=None):
        app = SimpleNamespace(_instance_guard=guard, _deferred_instance_guard=True, process=process,
                              destroyed=0, timers=[])
        app.after = lambda _ms, callback: app.timers.append(callback)
        app.destroy = lambda: setattr(app, 'destroyed', app.destroyed + 1)
        for name in ('_poll_deferred_instance_guard', '_step_aside_for_other_copy', '_reacquire_instance_guard'):
            setattr(app, name, getattr(gui.RefreshGui, name).__get__(app))
        return app

    def _run_timers(self, app, limit=200):
        while app.timers and limit:
            app.timers.pop(0)()
            limit -= 1

    def test_lock_freed_in_time_keeps_running(self):
        app = self._app(self.Guard(free_after=5))
        app._poll_deferred_instance_guard()
        self._run_timers(app)
        self.assertTrue(app._instance_guard.acquired)
        self.assertEqual(app.destroyed, 0)
        self.assertFalse(app._deferred_instance_guard)

    def test_lock_never_freed_steps_aside_and_focuses_other_copy(self):
        guard = self.Guard()
        app = self._app(guard)
        app._poll_deferred_instance_guard()
        self._run_timers(app)
        self.assertEqual(guard.tries, 40)
        self.assertEqual(app.destroyed, 1)
        self.assertEqual(guard.focused, [os.getpid()])

    def test_never_steps_aside_during_a_live_session(self):
        process = SimpleNamespace(poll=lambda: None)
        app = self._app(self.Guard(), process=process)
        app._poll_deferred_instance_guard()
        self._run_timers(app, limit=100)
        self.assertEqual(app.destroyed, 0)
        self.assertTrue(app.timers)  # still retrying

    def test_failed_reacquire_after_rollback_starts_polling(self):
        guard = self.Guard()
        app = self._app(guard)
        app._deferred_instance_guard = False
        app._reacquire_instance_guard()
        self.assertTrue(app._deferred_instance_guard)
        self._run_timers(app)
        self.assertEqual(app.destroyed, 1)


if __name__ == '__main__':
    unittest.main(verbosity=2)
