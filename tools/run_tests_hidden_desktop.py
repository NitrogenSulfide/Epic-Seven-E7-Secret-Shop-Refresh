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


INVALID_HANDLE_VALUE = wintypes.HANDLE(-1).value


def _api():
    user32 = ctypes.WinDLL('user32', use_last_error=True)
    kernel32 = ctypes.WinDLL('kernel32', use_last_error=True)
    user32.CreateDesktopW.restype = wintypes.HANDLE
    user32.CreateDesktopW.argtypes = [wintypes.LPCWSTR, wintypes.LPCWSTR, ctypes.c_void_p, wintypes.DWORD,
                                      wintypes.DWORD, ctypes.c_void_p]
    user32.CloseDesktop.argtypes = [wintypes.HANDLE]
    kernel32.CreateFileW.restype = wintypes.HANDLE
    kernel32.CreateFileW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, ctypes.c_void_p,
                                     wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE]
    kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
    kernel32.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
    kernel32.WaitForSingleObject.restype = wintypes.DWORD
    kernel32.GetExitCodeProcess.argtypes = [wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD)]
    kernel32.TerminateProcess.argtypes = [wintypes.HANDLE, wintypes.UINT]
    kernel32.CreateProcessW.argtypes = [wintypes.LPCWSTR, wintypes.LPWSTR, ctypes.c_void_p, ctypes.c_void_p,
                                        wintypes.BOOL, wintypes.DWORD, ctypes.c_void_p, wintypes.LPCWSTR,
                                        ctypes.c_void_p, ctypes.c_void_p]
    return user32, kernel32


def run(argv):
    user32, kernel32 = _api()
    # One desktop per runner, so two parallel runs cannot take focus from each other.
    desktop_name = f'{DESKTOP}-{os.getpid()}'
    desktop = user32.CreateDesktopW(desktop_name, None, None, 0, GENERIC_ALL, None)
    if not desktop:
        raise SystemExit(f'CreateDesktop failed: {ctypes.get_last_error()}')
    log = tempfile.NamedTemporaryFile(prefix='e7-hidden-', suffix='.log', delete=False)
    log.close()
    handles, process = [], PROCESS_INFORMATION()
    try:
        security = SECURITY_ATTRIBUTES(ctypes.sizeof(SECURITY_ATTRIBUTES), None, True)
        for name, access, disposition in ((log.name, 0x40000000, 2), ('NUL', 0x80000000, 3)):
            handle = kernel32.CreateFileW(name, access, 0x1 | 0x2, ctypes.byref(security), disposition, 0x80, None)
            if not handle or handle == INVALID_HANDLE_VALUE:
                raise SystemExit(f'CreateFile {name} failed: {ctypes.get_last_error()}')
            handles.append(handle)
        output, nul = handles
        info = STARTUPINFO()
        info.cb = ctypes.sizeof(info)
        info.lpDesktop = desktop_name
        info.dwFlags = STARTF_USESTDHANDLES
        info.hStdInput, info.hStdOutput, info.hStdError = nul, output, output
        command = subprocess.list2cmdline(argv)
        env = dict(os.environ, PYTHONUNBUFFERED='1')
        # CreateProcess expects the block sorted by name, case-insensitively.
        block = ''.join(f'{k}={env[k]}\0' for k in sorted(env, key=str.upper)) + '\0'
        ok = kernel32.CreateProcessW(None, ctypes.create_unicode_buffer(command), None, None, True,
                                     CREATE_NO_WINDOW | 0x400, ctypes.create_unicode_buffer(block),
                                     os.getcwd(), ctypes.byref(info), ctypes.byref(process))
        error = ctypes.get_last_error()
        for handle in handles:
            kernel32.CloseHandle(handle)
        handles = []
        if not ok:
            raise SystemExit(f'CreateProcess failed: {error}')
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
        try:
            while kernel32.WaitForSingleObject(process.hProcess, 500) != 0:  # short waits keep Ctrl+C working
                pass
        except KeyboardInterrupt:
            kernel32.TerminateProcess(process.hProcess, 1)
            raise
        finally:
            done.set()
            reader.join(5)
        code = wintypes.DWORD()
        kernel32.GetExitCodeProcess(process.hProcess, ctypes.byref(code))
        return code.value
    finally:
        for handle in handles:
            kernel32.CloseHandle(handle)
        if process.hThread:
            kernel32.CloseHandle(process.hThread)
        if process.hProcess:
            kernel32.CloseHandle(process.hProcess)
        user32.CloseDesktop(desktop)
        try:
            os.unlink(log.name)
        except OSError:
            pass

if __name__ == '__main__':
    if os.name != 'nt' or len(sys.argv) < 2:
        raise SystemExit(__doc__)
    sys.exit(run(sys.argv[1:]))
