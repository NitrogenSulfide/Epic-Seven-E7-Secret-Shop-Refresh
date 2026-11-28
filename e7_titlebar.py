"""Dark Windows title bars to match the app's dark theme (Windows 10 2004+ and 11; no-op elsewhere)."""
import ctypes
import sys

_DARK_MODE_ATTRIBUTES = (20, 19)  # DWMWA_USE_IMMERSIVE_DARK_MODE; 19 on Windows 10 before 20H1
_SWP_REDRAW_FRAME = 0x0001 | 0x0002 | 0x0004 | 0x0010 | 0x0020  # NOSIZE|NOMOVE|NOZORDER|NOACTIVATE|FRAMECHANGED


def _windows_api():
    return ctypes.windll.dwmapi, ctypes.windll.user32


def use_dark_title_bar(window, dark, *, api=None):
    """Ask Windows to draw this Tk window's title bar dark (or light). Returns True when Windows accepted."""
    if api is None:
        if sys.platform != 'win32':
            return False
        try:
            api = _windows_api()
        except (AttributeError, OSError):
            return False
    dwmapi, user32 = api
    try:
        hwnd = int(window.wm_frame(), 16)  # the real top-level window around Tk's own
    except (ValueError, TypeError, AttributeError, RuntimeError):
        return False
    if not hwnd:
        return False
    value = ctypes.c_int(1 if dark else 0)
    for attribute in _DARK_MODE_ATTRIBUTES:
        try:
            if dwmapi.DwmSetWindowAttribute(hwnd, attribute, ctypes.byref(value), ctypes.sizeof(value)) == 0:
                user32.SetWindowPos(hwnd, 0, 0, 0, 0, 0, _SWP_REDRAW_FRAME)  # repaint the frame now
                return True
        except OSError:
            return False
    return False


def all_toplevels(root):
    """The root and every Toplevel under it."""
    found, pending = [root], [root]
    while pending:
        for child in pending.pop().winfo_children():
            pending.append(child)
            if child.winfo_toplevel() is child:
                found.append(child)
    return found
