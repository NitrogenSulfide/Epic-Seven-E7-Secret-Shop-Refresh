"""Run a command on a separate, invisible Windows desktop.

Developer tool, Windows only. GUI tests open real Tk windows; even on another
monitor a new window can take keyboard focus. A process started on its own
desktop (CreateDesktop) draws its windows there, so nothing appears on the
user's screens and nothing can take focus from them. Output is streamed back.

    python tools/run_tests_hidden_desktop.py python -m unittest test_e7_titlebar

Exit status is the child's.
"""
import ctypes
import os
import subprocess
import sys
import tempfile
import threading
import time
from ctypes import wintypes

DESKTOP = 'E7HiddenTests'
GENERIC_ALL = 0x10000000
STARTF_USESTDHANDLES = 0x100
CREATE_NO_WINDOW = 0x08000000
INFINITE = 0xFFFFFFFF


class STARTUPINFO(ctypes.Structure):
    _fields_ = [('cb', wintypes.DWORD), ('lpReserved', wintypes.LPWSTR), ('lpDesktop', wintypes.LPWSTR),
                ('lpTitle', wintypes.LPWSTR), ('dwX', wintypes.DWORD), ('dwY', wintypes.DWORD),
                ('dwXSize', wintypes.DWORD), ('dwYSize', wintypes.DWORD), ('dwXCountChars', wintypes.DWORD),
                ('dwYCountChars', wintypes.DWORD), ('dwFillAttribute', wintypes.DWORD), ('dwFlags', wintypes.DWORD),
                ('wShowWindow', wintypes.WORD), ('cbReserved2', wintypes.WORD), ('lpReserved2', ctypes.c_void_p),
                ('hStdInput', wintypes.HANDLE), ('hStdOutput', wintypes.HANDLE), ('hStdError', wintypes.HANDLE)]


class PROCESS_INFORMATION(ctypes.Structure):
    _fields_ = [('hProcess', wintypes.HANDLE), ('hThread', wintypes.HANDLE),
                ('dwProcessId', wintypes.DWORD), ('dwThreadId', wintypes.DWORD)]


class SECURITY_ATTRIBUTES(ctypes.Structure):
    _fields_ = [('nLength', wintypes.DWORD), ('lpSecurityDescriptor', ctypes.c_void_p), ('bInheritHandle', wintypes.BOOL)]


def run(argv):
    user32, kernel32 = ctypes.windll.user32, ctypes.windll.kernel32
    user32.CreateDesktopW.restype = wintypes.HANDLE
    kernel32.CreateFileW.restype = wintypes.HANDLE
    desktop = user32.CreateDesktopW(DESKTOP, None, None, 0, GENERIC_ALL, None)
    if not desktop:
        raise SystemExit(f'CreateDesktop failed: {ctypes.GetLastError()}')
    log = tempfile.NamedTemporaryFile(prefix='e7-hidden-', suffix='.log', delete=False)
    log.close()
    security = SECURITY_ATTRIBUTES(ctypes.sizeof(SECURITY_ATTRIBUTES), None, True)
    handle = kernel32.CreateFileW(log.name, 0x40000000, 0x1 | 0x2, ctypes.byref(security), 2, 0x80, None)
    nul = kernel32.CreateFileW('NUL', 0x80000000, 0x1 | 0x2, ctypes.byref(security), 3, 0x80, None)
    info = STARTUPINFO()
    info.cb = ctypes.sizeof(info)
    info.lpDesktop = DESKTOP
    info.dwFlags = STARTF_USESTDHANDLES
    info.hStdInput, info.hStdOutput, info.hStdError = nul, handle, handle
    process = PROCESS_INFORMATION()
    command = subprocess.list2cmdline(argv)
    env = dict(os.environ, PYTHONUNBUFFERED='1')
    block = ''.join(f'{k}={v}\0' for k, v in env.items()) + '\0'
    ok = kernel32.CreateProcessW(None, ctypes.create_unicode_buffer(command), None, None, True,
                                 CREATE_NO_WINDOW | 0x400, ctypes.create_unicode_buffer(block),
                                 os.getcwd(), ctypes.byref(info), ctypes.byref(process))
    kernel32.CloseHandle(handle)
    kernel32.CloseHandle(nul)
    if not ok:
        raise SystemExit(f'CreateProcess failed: {ctypes.GetLastError()}')
    done = threading.Event()

    def stream():
        with open(log.name, 'rb') as source:
            while True:
                chunk = source.read()
                if chunk:
                    sys.stdout.buffer.write(chunk)
                    sys.stdout.flush()
                elif done.is_set():
                    return
                else:
                    time.sleep(.1)
    reader = threading.Thread(target=stream, daemon=True)
    reader.start()
    kernel32.WaitForSingleObject(process.hProcess, INFINITE)
    code = wintypes.DWORD()
    kernel32.GetExitCodeProcess(process.hProcess, ctypes.byref(code))
    done.set()
    reader.join(5)
    kernel32.CloseHandle(process.hThread)
    kernel32.CloseHandle(process.hProcess)
    user32.CloseDesktop(desktop)
    try:
        os.unlink(log.name)
    except OSError:
        pass
    return code.value


if __name__ == '__main__':
    if os.name != 'nt' or len(sys.argv) < 2:
        raise SystemExit(__doc__)
    sys.exit(run(sys.argv[1:]))
