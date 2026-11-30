"""Read the Windows app light/dark setting (Settings > Personalization > Colors)."""
from __future__ import annotations

import os

PERSONALIZE_KEY = r'Software\Microsoft\Windows\CurrentVersion\Themes\Personalize'
POLL_MS = 5000


def windows_prefers_dark(*, os_name=None, read_value=None):
    """True for dark apps, False for light, None when unknown (not Windows, value missing).

    An elevated copy started by the same user reads that user's own HKCU, so the
    answer matches their desktop. A different admin account sees its own setting.
    """
    os_name = os.name if os_name is None else os_name
    if os_name != 'nt':
        return None
    try:
        if read_value is None:
            import winreg
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, PERSONALIZE_KEY) as key:
                value, _kind = winreg.QueryValueEx(key, 'AppsUseLightTheme')
        else:
            value = read_value()
        return not bool(int(value))
    except (OSError, ValueError, TypeError):
        return None
