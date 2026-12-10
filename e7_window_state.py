"""Main-window geometry persistence, monitor visibility checks, and taskbar flashing."""
from __future__ import annotations

import ctypes
from ctypes import wintypes
import os
import re
import tkinter as tk

MONITOR_DEFAULTTONULL = 0
FLASHW_TRAY = 0x00000002
FLASHW_TIMERNOFG = 0x0000000C
GA_ROOT = 2

MIN_VISIBLE_WIDTH = 200
MIN_VISIBLE_HEIGHT = 120
TOP_MARGIN_SLOP = 16
MIN_TITLEBAR_VISIBLE = 60

_GEOMETRY_RE = re.compile(r'^(\d+)x(\d+)\+(-?\d+)\+(-?\d+)$')
_POSITION_RE = re.compile(r'^\+(-?\d+)\+(-?\d+)$')
_HMONITOR = getattr(wintypes, 'HMONITOR', wintypes.HANDLE)


class MONITORINFO(ctypes.Structure):
    _fields_ = [
        ('cbSize', wintypes.DWORD),
        ('rcMonitor', wintypes.RECT),
        ('rcWork', wintypes.RECT),
        ('dwFlags', wintypes.DWORD),
    ]


class FLASHWINFO(ctypes.Structure):
    _fields_ = [
        ('cbSize', wintypes.UINT),
        ('hwnd', wintypes.HWND),
        ('dwFlags', wintypes.DWORD),
        ('uCount', wintypes.UINT),
        ('dwTimeout', wintypes.DWORD),
    ]


def parse_geometry(text):
    """Parse a Tk 'WxH+X+Y' string (signed X/Y allowed) into (w, h, x, y), or None."""
    if not isinstance(text, str):
        return None
    match = _GEOMETRY_RE.fullmatch(text.strip())
    if not match:
        return None
    width, height, x, y = (int(part) for part in match.groups())
    if width <= 0 or height <= 0 or width > 32768 or height > 32768:
        return None
    if abs(x) > 65536 or abs(y) > 65536:
        return None
    return width, height, x, y


def format_geometry(width, height, x, y):
    return f'{int(width)}x{int(height)}+{int(x)}+{int(y)}'


def _user32_monitor_api():
    user32 = ctypes.WinDLL('user32', use_last_error=True)
    user32.MonitorFromRect.argtypes = [ctypes.POINTER(wintypes.RECT), wintypes.DWORD]
    user32.MonitorFromRect.restype = _HMONITOR
    user32.GetMonitorInfoW.argtypes = [_HMONITOR, ctypes.POINTER(MONITORINFO)]
    user32.GetMonitorInfoW.restype = wintypes.BOOL
    return user32


def monitor_work_area_for_rect(rect, *, api=None, os_name=None):
    """Return the (left, top, right, bottom) work area of the monitor overlapping rect, or None."""
    os_name = os.name if os_name is None else os_name
    if os_name != 'nt':
        return None
    left, top, right, bottom = rect
    try:
        user32 = _user32_monitor_api() if api is None else api
        win_rect = wintypes.RECT(left, top, right, bottom)
        monitor = user32.MonitorFromRect(ctypes.byref(win_rect), MONITOR_DEFAULTTONULL)
        if not monitor:
            return None
        info = MONITORINFO()
        info.cbSize = ctypes.sizeof(MONITORINFO)
        if not user32.GetMonitorInfoW(monitor, ctypes.byref(info)):
            return None
        work = info.rcWork
        return int(work.left), int(work.top), int(work.right), int(work.bottom)
    except (AttributeError, OSError, ValueError, TypeError):
        return None


def _overlap_area(rect, area):
    width = min(rect[2], area[2]) - max(rect[0], area[0])
    height = min(rect[3], area[3]) - max(rect[1], area[1])
    return width * height if width > 0 and height > 0 else 0


def pick_work_area(work_areas, *, rect=None, point=None):
    """The (left, top, right, bottom) area showing most of rect, else the one under point, else the first.

    With rect given and on no area, the point decides; None only for an empty list.
    """
    areas = [tuple(area) for area in work_areas or ()]
    if not areas:
        return None
    if rect is not None:
        best = max(areas, key=lambda area: _overlap_area(rect, area))
        if _overlap_area(rect, best):
            return best
    if point is not None:
        x, y = point
        for area in areas:
            if area[0] <= x < area[2] and area[1] <= y < area[3]:
                return area
    return areas[0]


def _net_work_area(display, root):
    """The window manager's _NET_WORKAREA for the current desktop (panels left out), or None."""
    from Xlib import X
    prop = root.get_full_property(display.intern_atom('_NET_WORKAREA'), X.AnyPropertyType)
    values = list(getattr(prop, 'value', None) or ())
    if len(values) < 4:
        return None
    desktop = root.get_full_property(display.intern_atom('_NET_CURRENT_DESKTOP'), X.AnyPropertyType)
    index = int(desktop.value[0]) if desktop is not None and len(desktop.value) else 0
    if len(values) < 4 * (index + 1):
        index = 0
    x, y, width, height = (int(value) for value in values[4 * index:4 * index + 4])
    return x, y, x + width, y + height


def x11_monitor_work_areas(display=None):
    """[(left, top, right, bottom)] for each X11 monitor, from RandR; [] when unknown.

    Linux has no per-monitor work area like Windows' rcWork: _NET_WORKAREA is one
    rectangle over all monitors, so it trims a single monitor only. Mirrored
    outputs count once. Never raises; [] means "use the whole screen".
    """
    try:
        from Xlib import display as xdisplay
    except ImportError:
        return []
    owned = display is None
    try:
        display = display or xdisplay.Display()
    except Exception:  # no X server (Wayland without XWayland, a headless session)
        return []
    try:
        root = display.screen().root
        areas = []
        if display.has_extension('RANDR'):
            if hasattr(root, 'xrandr_get_monitors'):  # RandR 1.5
                try:
                    areas = [(m.x, m.y, m.x + m.width_in_pixels, m.y + m.height_in_pixels)
                             for m in root.xrandr_get_monitors(is_active=True).monitors]
                except Exception:
                    areas = []
            if not areas:
                resources = root.xrandr_get_screen_resources()
                for crtc in resources.crtcs:
                    info = display.xrandr_get_crtc_info(crtc, resources.config_timestamp)
                    if info.mode and info.width and info.height:
                        areas.append((info.x, info.y, info.x + info.width, info.y + info.height))
        areas = [area for area in dict.fromkeys(areas) if area[2] > area[0] and area[3] > area[1]]
        if len(areas) == 1:
            try:
                work = _net_work_area(display, root)
            except Exception:
                work = None
            if work is not None:
                trimmed = (max(work[0], areas[0][0]), max(work[1], areas[0][1]),
                           min(work[2], areas[0][2]), min(work[3], areas[0][3]))
                if trimmed[2] - trimmed[0] >= MIN_VISIBLE_WIDTH and trimmed[3] - trimmed[1] >= MIN_VISIBLE_HEIGHT:
                    areas = [trimmed]
        return areas
    except Exception:
        return []
    finally:
        if owned:
            try:
                display.close()
            except Exception:
                pass


def rect_overlaps_work_area(rect, work_area):
    """True when rect overlaps work_area sensibly and keeps its title bar reachable."""
    left, top, right, bottom = rect
    width, height = right - left, bottom - top
    wl, wt, wr, wb = work_area
    if width <= 0 or height <= 0 or wr <= wl or wb <= wt:
        return False
    overlap_x = min(right, wr) - max(left, wl)
    overlap_y = min(bottom, wb) - max(top, wt)
    if overlap_x < min(width, MIN_VISIBLE_WIDTH):
        return False
    if overlap_y < min(height, MIN_VISIBLE_HEIGHT):
        return False
    if top < wt - TOP_MARGIN_SLOP or top > wb - min(height, MIN_TITLEBAR_VISIBLE):
        return False
    return True


def pick_restore_work_area(work_areas, geometry, *, min_size=(1, 1)):
    """The work area a saved geometry can be restored on, or None.

    Like pick_work_area, the area showing most of the window wins, but only
    among areas where its title bar stays reachable: on a staggered seam the
    larger overlap can be the monitor that starts below the title bar. Use
    pick_work_area to choose where to fit a new window. min_size is a
    (width, height), or a function of a candidate area giving that area's own.
    """
    parsed = parse_geometry(geometry)
    if parsed is None:
        return None
    width, height, x, y = parsed
    rect = (x, y, x + width, y + height)
    areas = sorted((tuple(area) for area in work_areas or ()), key=lambda area: -_overlap_area(rect, area))
    for area in areas:
        area_min = min_size(area) if callable(min_size) else min_size
        if is_geometry_visible(geometry, min_size=area_min, fallback_work_area=area, os_name='posix'):
            return area
    return None


def is_geometry_visible(geometry, *, min_size=(1, 1), fallback_work_area=None, api=None, os_name=None):
    """True when saved geometry meets min_size and overlaps a connected monitor's work area."""
    parsed = parse_geometry(geometry)
    if parsed is None:
        return False
    width, height, x, y = parsed
    min_w, min_h = min_size
    if width < min_w or height < min_h:
        return False
    rect = (x, y, x + width, y + height)
    os_name = os.name if os_name is None else os_name
    if os_name == 'nt':
        work_area = monitor_work_area_for_rect(rect, api=api, os_name='nt')
    else:
        work_area = fallback_work_area
    if work_area is None:
        return False
    return rect_overlaps_work_area(rect, work_area)


def fit_geometry(geometry, *, fallback_work_area=None, api=None, os_name=None):
    """Shrink and shift geometry so it fits its monitor's work area (saved on a bigger screen)."""
    parsed = parse_geometry(geometry)
    if parsed is None:
        return geometry
    width, height, x, y = parsed
    os_name = os.name if os_name is None else os_name
    work_area = None
    if os_name == 'nt':
        work_area = monitor_work_area_for_rect((x, y, x + width, y + height), api=api, os_name='nt')
    if work_area is None:
        work_area = fallback_work_area
    if work_area is None:
        return geometry
    wl, wt, wr, wb = work_area
    width, height = min(width, wr - wl), min(height, wb - wt)
    x = min(max(x, wl), wr - width)
    y = min(max(y, wt), wb - height)
    return f'{width}x{height}+{x}+{y}'


def parse_position(text):
    """Parse a Tk '+X+Y' position (signed X/Y allowed) into (x, y), or None."""
    if not isinstance(text, str):
        return None
    match = _POSITION_RE.fullmatch(text.strip())
    if not match:
        return None
    x, y = (int(part) for part in match.groups())
    if abs(x) > 65536 or abs(y) > 65536:
        return None
    return x, y


def place_on_monitor(position, size, *, fallback_work_area=None, api=None, os_name=None):
    """'+X+Y' for a window of size (w, h) at position, moved fully onto its monitor.

    None when the position is malformed or no connected monitor shows enough of it.
    """
    parsed = parse_position(position)
    if parsed is None:
        return None
    width, height = max(1, int(size[0])), max(1, int(size[1]))
    geometry = format_geometry(width, height, *parsed)
    if not is_geometry_visible(geometry, fallback_work_area=fallback_work_area, api=api, os_name=os_name):
        return None
    fitted = parse_geometry(fit_geometry(geometry, fallback_work_area=fallback_work_area, api=api, os_name=os_name))
    if fitted is None:
        return None
    return f'+{fitted[2]}+{fitted[3]}'


def is_window_maximized(window):
    """True when window is maximized on Windows ('zoomed') or X11 (-zoomed)."""
    try:
        if window.state() == 'zoomed':
            return True
    except (AttributeError, tk.TclError):
        pass
    if os.name == 'nt':
        return False  # Windows reports maximized only as state 'zoomed'; skip the X11 query
    try:
        return bool(window.attributes('-zoomed'))
    except (AttributeError, tk.TclError):
        return False


def set_window_maximized(window, maximized):
    """Apply maximized state on Windows or X11, ignoring unsupported backends."""
    if maximized:
        try:
            window.state('zoomed')
            return True
        except tk.TclError:
            pass
        try:
            window.attributes('-zoomed', True)
            return True
        except tk.TclError:
            return False
    try:
        if window.state() == 'zoomed':
            window.state('normal')
            return True
    except tk.TclError:
        pass
    try:
        if window.attributes('-zoomed'):
            window.attributes('-zoomed', False)
            return True
    except tk.TclError:
        pass
    return False


def _window_hwnd(window, user32=None):
    """Top-level Win32 HWND for a Tk window, or 0."""
    try:
        hwnd = int(window.wm_frame(), 16)
        if hwnd:
            return hwnd
    except (AttributeError, TypeError, ValueError, RuntimeError, tk.TclError):
        pass
    if user32 is not None:
        try:
            wid = window.winfo_id()
            if wid:
                return int(user32.GetAncestor(wid, GA_ROOT) or 0)
        except (AttributeError, TypeError, ValueError, OSError, tk.TclError):
            pass
    return 0


def flash_taskbar(window, *, api=None, os_name=None):
    """Flash the Windows taskbar button without stealing focus. No-op off Windows."""
    os_name = os.name if os_name is None else os_name
    if os_name != 'nt':
        return False
    try:
        if window.state() == 'withdrawn':
            return False
    except (AttributeError, tk.TclError):
        pass
    try:
        if api is None:
            user32 = ctypes.WinDLL('user32', use_last_error=True)
            user32.FlashWindowEx.argtypes = [ctypes.POINTER(FLASHWINFO)]
            user32.FlashWindowEx.restype = wintypes.BOOL
            user32.GetAncestor.argtypes = [wintypes.HWND, wintypes.UINT]
            user32.GetAncestor.restype = wintypes.HWND
        else:
            user32 = api
        hwnd = _window_hwnd(window, user32)
        if not hwnd:
            return False
        info = FLASHWINFO()
        info.cbSize = ctypes.sizeof(FLASHWINFO)
        info.hwnd = hwnd
        info.dwFlags = FLASHW_TRAY | FLASHW_TIMERNOFG
        info.uCount = 0
        info.dwTimeout = 0
        user32.FlashWindowEx(ctypes.byref(info))
        return True
    except (AttributeError, OSError, ValueError, TypeError):
        return False
