import ctypes
import tkinter as tk
import unittest

import e7_titlebar


class FakeDwm:
    def __init__(self, results):
        self.results, self.calls = list(results), []

    def DwmSetWindowAttribute(self, hwnd, attribute, value, size):
        self.calls.append((hwnd, attribute, ctypes.cast(value, ctypes.POINTER(ctypes.c_int)).contents.value, size))
        return self.results.pop(0)


class FakeUser32:
    def __init__(self):
        self.redraws = []

    def SetWindowPos(self, hwnd, *args):
        self.redraws.append(hwnd)


class FakeWindow:
    def __init__(self, frame):
        self.frame = frame

    def wm_frame(self):
        return self.frame


class TitleBarTests(unittest.TestCase):
    def test_dark_and_light_set_the_attribute_on_the_outer_frame_and_redraw(self):
        for dark, expected in ((True, 1), (False, 0)):
            dwm, user32 = FakeDwm([0]), FakeUser32()
            self.assertTrue(e7_titlebar.use_dark_title_bar(FakeWindow('0x1a2b'), dark, api=(dwm, user32)))
            self.assertEqual(dwm.calls, [(0x1a2b, 20, expected, 4)])
            self.assertEqual(user32.redraws, [0x1a2b])

    def test_older_windows_10_falls_back_to_the_old_attribute(self):
        dwm, user32 = FakeDwm([0x80070057, 0]), FakeUser32()
        self.assertTrue(e7_titlebar.use_dark_title_bar(FakeWindow('0x10'), True, api=(dwm, user32)))
        self.assertEqual([call[1] for call in dwm.calls], [20, 19])

    def test_unsupported_windows_or_odd_frames_change_nothing(self):
        dwm, user32 = FakeDwm([1, 1]), FakeUser32()
        self.assertFalse(e7_titlebar.use_dark_title_bar(FakeWindow('0x10'), True, api=(dwm, user32)))
        self.assertEqual(user32.redraws, [])
        for frame in ('', 'nope', '0x0'):
            self.assertFalse(e7_titlebar.use_dark_title_bar(FakeWindow(frame), True, api=(FakeDwm([0]), FakeUser32())))

    def test_all_toplevels_finds_nested_dialogs(self):
        try:
            root = tk.Tk()
        except tk.TclError:
            self.skipTest('no display')
        self.addCleanup(root.destroy)
        root.withdraw()
        frame = tk.Frame(root)
        dialog = tk.Toplevel(frame)
        inner = tk.Toplevel(dialog)
        found = e7_titlebar.all_toplevels(root)
        self.assertEqual(found[0], root)
        self.assertEqual(set(found[1:]), {dialog, inner})


if __name__ == '__main__':
    unittest.main()
