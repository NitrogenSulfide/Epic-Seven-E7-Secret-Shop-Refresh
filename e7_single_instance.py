"""Single-instance guard (Windows named mutex + focus existing window; Linux fcntl lockfile)."""
from __future__ import annotations

import ctypes
from ctypes import wintypes
import errno
import os
from pathlib import Path
import time

from e7_i18n import t

MUTEX_NAME = 'Local\\E7SecretShopRefreshGUI'
LOCK_FILENAME = '.instance.lock'
WAIT_ENV_VAR = 'E7_WAIT_INSTANCE'
DEFAULT_WAIT_SECONDS = 10.0
# Tests set this to a private name so main() never meets (or focuses) a real copy.
NAME_ENV_VAR = 'E7GUI_INSTANCE_NAME'
POLL_INTERVAL_SECONDS = 0.1

ERROR_ALREADY_EXISTS = 183
ERROR_ACCESS_DENIED = 5
SW_SHOW = 5
SW_RESTORE = 9
DEFAULT_WINDOW_TITLE = 'E7 Secret Shop Refresh (Beta)'


def _windows_kernel32():
    kernel32 = ctypes.WinDLL('kernel32', use_last_error=True)
    kernel32.CreateMutexW.argtypes = [ctypes.c_void_p, wintypes.BOOL, wintypes.LPCWSTR]
    kernel32.CreateMutexW.restype = wintypes.HANDLE
    kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
    kernel32.CloseHandle.restype = wintypes.BOOL
    return kernel32


def _windows_user32():
    user32 = ctypes.WinDLL('user32', use_last_error=True)
    user32.FindWindowW.argtypes = [wintypes.LPCWSTR, wintypes.LPCWSTR]
    user32.FindWindowW.restype = wintypes.HWND
    user32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
    user32.GetWindowThreadProcessId.restype = wintypes.DWORD
    user32.IsIconic.argtypes = [wintypes.HWND]
    user32.IsIconic.restype = wintypes.BOOL
    user32.ShowWindow.argtypes = [wintypes.HWND, ctypes.c_int]
    user32.ShowWindow.restype = wintypes.BOOL
    user32.BringWindowToTop.argtypes = [wintypes.HWND]
    user32.BringWindowToTop.restype = wintypes.BOOL
    user32.SetForegroundWindow.argtypes = [wintypes.HWND]
    user32.SetForegroundWindow.restype = wintypes.BOOL
    return user32


def _candidate_titles(titles=()):
    seen = []
    for title in (*titles, t('app.window_title'), DEFAULT_WINDOW_TITLE):
        if title and title not in seen:
            seen.append(title)
    return seen


class SingleInstance:
    """Prevent two GUI copies from running at once and bring an existing window forward."""

    def __init__(self, *, mutex_name=None, lock_dir=None, os_name=None,
                 kernel32=None, user32=None, last_error=None, sleep=None, clock=None):
        self.mutex_name = mutex_name or os.environ.get(NAME_ENV_VAR) or MUTEX_NAME
        self.lock_dir = Path(lock_dir) if lock_dir is not None else None
        self.os_name = os.name if os_name is None else os_name
        self._kernel32 = kernel32
        self._user32 = user32
        self._last_error = last_error
        self._sleep = time.sleep if sleep is None else sleep
        self._clock = time.monotonic if clock is None else clock
        self._handle = None
        self._fd = None

    @property
    def acquired(self):
        return bool(self._handle) or self._fd is not None

    def acquire(self, *, wait_seconds=0.0):
        """Acquire the single-instance lock, optionally waiting up to wait_seconds.

        Returns True when acquired (or if locking is unavailable and fails open),
        False when another instance holds the lock throughout the wait window.
        """
        if self.acquired:
            return True
        deadline = self._clock() + max(0.0, float(wait_seconds))
        while True:
            result = self._try_acquire_windows() if self.os_name == 'nt' else self._try_acquire_posix()
            if result:
                return True
            remaining = deadline - self._clock()
            if remaining <= 0:
                return False
            self._sleep(min(POLL_INTERVAL_SECONDS, remaining))

    def _try_acquire_windows(self):
        try:
            kernel32 = _windows_kernel32() if self._kernel32 is None else self._kernel32
            get_last_error = ctypes.get_last_error if self._last_error is None else self._last_error
            handle = kernel32.CreateMutexW(None, False, self.mutex_name)
            error = get_last_error()
            if handle:
                if error == ERROR_ALREADY_EXISTS:
                    try:
                        kernel32.CloseHandle(handle)
                    except OSError:
                        pass
                    return False
                self._kernel32 = kernel32
                self._handle = handle
                return True
            if error == ERROR_ACCESS_DENIED:
                return False  # owned by an elevated copy in the same user session
            return True  # unexpected Win32 error: fail open rather than blocking launch
        except (AttributeError, OSError, ValueError, TypeError):
            return True

    def _try_acquire_posix(self):
        if self.lock_dir is None:
            return True
        try:
            import fcntl
        except ImportError:
            return True
        fd = None
        try:
            self.lock_dir.mkdir(parents=True, exist_ok=True)
            lock_path = self.lock_dir / LOCK_FILENAME
            fd = os.open(str(lock_path), os.O_CREAT | os.O_RDWR, 0o600)
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            try:
                os.ftruncate(fd, 0)
                os.write(fd, f'{os.getpid()}\n'.encode('ascii'))
            except OSError:
                pass
            self._fd = fd
            return True
        except BlockingIOError:
            if fd is not None:
                try:
                    os.close(fd)
                except OSError:
                    pass
            return False
        except OSError as exc:
            if fd is not None:
                try:
                    os.close(fd)
                except OSError:
                    pass
            if exc.errno in (errno.EACCES, errno.EAGAIN):
                return False
            return True

    def release(self):
        """Release the mutex or lockfile so another copy (e.g. a restart) can acquire it."""
        if self._handle:
            handle, self._handle = self._handle, None
            try:
                kernel32 = _windows_kernel32() if self._kernel32 is None else self._kernel32
                kernel32.CloseHandle(handle)
            except (AttributeError, OSError):
                pass
        if self._fd is not None:
            fd, self._fd = self._fd, None
            try:
                import fcntl
                fcntl.flock(fd, fcntl.LOCK_UN)
            except (ImportError, OSError):
                pass
            try:
                os.close(fd)
            except OSError:
                pass

    def focus_existing_window(self, titles=(), *, own_pid=None):
        """On Windows, restore and bring the existing GUI window to the front. Returns True if found."""
        if self.os_name != 'nt':
            return False
        own_pid = os.getpid() if own_pid is None else own_pid
        try:
            user32 = _windows_user32() if self._user32 is None else self._user32
            hwnd = 0
            for class_name in ('TkTopLevel', None):
                for title in _candidate_titles(titles):
                    candidate = user32.FindWindowW(class_name, title)
                    if not candidate:
                        continue
                    pid = wintypes.DWORD()
                    user32.GetWindowThreadProcessId(candidate, ctypes.byref(pid))
                    if pid.value != own_pid:
                        hwnd = candidate
                        break
                if hwnd:
                    break
            if not hwnd:
                return False
            if user32.IsIconic(hwnd):
                user32.ShowWindow(hwnd, SW_RESTORE)
            else:
                user32.ShowWindow(hwnd, SW_SHOW)
            user32.BringWindowToTop(hwnd)
            user32.SetForegroundWindow(hwnd)
            return True
        except (AttributeError, OSError, ValueError, TypeError):
            return False
