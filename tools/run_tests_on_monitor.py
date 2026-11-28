"""Run unittest with every Tk window placed on another monitor.

Developer tool, Windows only. GUI tests open real Tk windows; by default they
appear on the primary monitor and get in the way of whoever is working there.
This runner shifts all Tk window positions onto the chosen monitor. Positions
read back (geometry(), winfo_rootx/rooty/x/y) are shifted back, so tests see
the same coordinates as on the primary monitor.

    python tools/run_tests_on_monitor.py --monitor GSM5BC1 discover -p "test_*.py"

--monitor matches the monitor hardware ID (e.g. GSM5BC1), its display name
(\\\\.\\DISPLAY1) or, case-insensitively, part of its device string. With
--list it prints the monitors and exits. Everything after the options goes to
unittest. E7_TEST_MONITOR sets a default for --monitor.
"""
import argparse
import ctypes
import os
import re
import sys
import tkinter
import unittest
from ctypes import wintypes

_GEOMETRY = re.compile(r'^(\d+x\d+)?([+-])(-?\d+)([+-])(-?\d+)$')


class _DisplayDevice(ctypes.Structure):
    _fields_ = [('cb', wintypes.DWORD), ('DeviceName', wintypes.WCHAR * 32),
                ('DeviceString', wintypes.WCHAR * 128), ('StateFlags', wintypes.DWORD),
                ('DeviceID', wintypes.WCHAR * 128), ('DeviceKey', wintypes.WCHAR * 128)]


class _MonitorInfo(ctypes.Structure):
    _fields_ = [('cbSize', wintypes.DWORD), ('rcMonitor', wintypes.RECT),
                ('rcWork', wintypes.RECT), ('dwFlags', wintypes.DWORD),
                ('szDevice', wintypes.WCHAR * 32)]


def monitors():
    """(display name, monitor id, device string, monitor rect) per monitor.

    The rect is in this process's own coordinate space (DPI awareness), which
    is the space Tk uses too.
    """
    user32 = ctypes.windll.user32
    found = []
    callback_type = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HMONITOR, wintypes.HDC,
                                       ctypes.POINTER(wintypes.RECT), wintypes.LPARAM)

    def collect(handle, _dc, _rect, _data):
        info = _MonitorInfo()
        info.cbSize = ctypes.sizeof(info)
        if user32.GetMonitorInfoW(handle, ctypes.byref(info)):
            device = _DisplayDevice()
            device.cb = ctypes.sizeof(device)
            ident, label = '', ''
            if user32.EnumDisplayDevicesW(info.szDevice, 0, ctypes.byref(device), 0):
                ident, label = device.DeviceID, device.DeviceString
            r = info.rcMonitor
            found.append((info.szDevice, ident, label, (r.left, r.top, r.right, r.bottom)))
        return True

    user32.EnumDisplayMonitors(None, None, callback_type(collect), 0)
    return found


def find_monitor(query):
    query_l = query.lower()
    for name, ident, label, rect in monitors():
        parts = ident.split('\\')
        if (query_l == name.lower() or (len(parts) > 1 and parts[1].lower() == query_l)
                or query_l in label.lower()):
            return rect
    raise SystemExit(f'No monitor matches {query!r}; run with --list.')


def install(rect):
    """Shift every Tk window onto the monitor whose top-left is rect[:2]."""
    dx, dy = rect[0], rect[1]
    wm_geometry = tkinter.Wm.wm_geometry

    def shift(spec, sign):
        match = _GEOMETRY.match(spec or '')
        if not match or match.group(2) != '+' or match.group(4) != '+':
            return spec
        size, x, y = match.group(1) or '', int(match.group(3)), int(match.group(5))
        return f'{size}+{x + sign * dx}+{y + sign * dy}'

    def geometry(self, newGeometry=None):
        if newGeometry is None:
            return shift(wm_geometry(self), -1)
        return wm_geometry(self, shift(newGeometry, 1))

    tkinter.Wm.wm_geometry = tkinter.Wm.geometry = geometry

    for attr, offset in (('winfo_rootx', dx), ('winfo_rooty', dy), ('winfo_x', dx), ('winfo_y', dy),
                         ('winfo_vrootx', dx), ('winfo_vrooty', dy)):
        original = getattr(tkinter.Misc, attr)

        def read(self, _original=original, _offset=offset):
            return _original(self) - _offset
        setattr(tkinter.Misc, attr, read)

    for cls in (tkinter.Tk, tkinter.Toplevel):
        original_init = cls.__init__

        def init(self, *args, _original=original_init, **kwargs):
            _original(self, *args, **kwargs)
            try:
                wm_geometry(self, f'+{dx + 40}+{dy + 40}')
            except tkinter.TclError:
                pass
        cls.__init__ = init


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument('--monitor', default=os.environ.get('E7_TEST_MONITOR'))
    parser.add_argument('--list', action='store_true')
    args, rest = parser.parse_known_args(argv)
    if os.name != 'nt':
        raise SystemExit('Windows only.')
    if args.list:
        for name, ident, label, rect in monitors():
            print(name, ident.split('\\')[1] if '\\' in ident else ident, label, rect)
        return
    if not args.monitor:
        raise SystemExit('Pass --monitor or set E7_TEST_MONITOR.')
    install(find_monitor(args.monitor))
    sys.path.insert(0, os.getcwd())
    unittest.main(module=None, argv=['unittest'] + rest)


if __name__ == '__main__':
    main()
