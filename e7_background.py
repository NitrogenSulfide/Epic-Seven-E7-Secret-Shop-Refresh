"""Background control of Epic Seven on Steam and STOVE (Linux under Proton/Wine, and Windows).

Input is posted as window messages by e7_wine_input.exe, so the real pointer
and keyboard focus are never used. On Linux the helper runs inside the game's
Wine session and capture reads the game's own X window. On Windows the helper
runs directly and capture uses PrintWindow; both need administrator rights
because the game runs elevated. Other windows may cover the game. The
transport mirrors WindowsMouse (screenshot/click/move/drag in 1920 x 1080
game space).
"""
from dataclasses import dataclass, field
import json
import math
import os
from pathlib import Path
import queue
import select
import subprocess
import sys
import threading
import time

from e7_native_mouse import MouseStopped, MouseRecheckRequired, validate_pause_limit
from e7_windows_capture import game_view

STEAM_APP_ID = 5019180
GAME_TITLE = 'Epic Seven'
HELPER_NAME = 'e7_wine_input.exe'
# Game executables Background accepts, by client. Both draw the same GLFW
# 'Epic Seven' window (checked with STOVE on Windows 2026-11-13).
WINDOWS_GAME_EXES = {'epicseven_steam.exe': 'Steam', 'epicseven.exe': 'STOVE'}
_KEPT_WINE_ENV = ('WINEFSYNC', 'WINEESYNC', 'WINE_LARGE_ADDRESS_AWARE')
_SYSTEM_WINE_ROOTS = (Path('/usr'), Path('/usr/local'), Path('/bin'))
PAUSE_LIMIT = 10


def _is_system_wine(wine):
    candidates = [wine]
    try:
        candidates.append(wine.resolve())
    except (OSError, RuntimeError):  # RuntimeError: symlink loop (Python < 3.13)
        pass
    return any(path == root or root in path.parents for path in candidates for root in _SYSTEM_WINE_ROOTS)


@dataclass(frozen=True)
class ProtonSession:
    """The running game's Wine session, read from its wineserver or game process."""
    wine: Path
    prefix: Path
    env: dict = field(default_factory=dict)
    client: str = 'Steam'

    def environment(self):
        files = self.wine.parent.parent
        result = dict(os.environ)
        result.update(self.env)
        result['WINEPREFIX'] = str(self.prefix)
        result['WINEDEBUG'] = '-all'
        libs = [] if _is_system_wine(self.wine) else [
            str(files/name) for name in ('lib', 'lib64') if (files/name).is_dir()
        ]
        if os.environ.get('LD_LIBRARY_PATH'):
            libs.append(os.environ['LD_LIBRARY_PATH'])
        if libs:
            result['LD_LIBRARY_PATH'] = ':'.join(libs)
        else:
            result.pop('LD_LIBRARY_PATH', None)
        return result


def _read_environ(pid, proc):
    raw = (proc/str(pid)/'environ').read_bytes()
    pairs = (item.split(b'=', 1) for item in raw.split(b'\0') if b'=' in item)
    return {key.decode(errors='replace'): value.decode(errors='replace') for key, value in pairs}


def _keep_wine_env(env):
    return {key: env[key] for key in _KEPT_WINE_ENV if key in env}


def _cmdline_exe_name(entry):
    raw = (entry/'cmdline').read_bytes()
    first = raw.split(b'\0', 1)[0].decode(errors='replace').strip().strip('"')
    return first.replace('\\', '/').rsplit('/', 1)[-1].lower() if first else ''


def _env_prefix(env):
    prefix = env.get('WINEPREFIX', '')
    if prefix:
        return Path(prefix.rstrip('/') or '/')
    home = env.get('HOME', '')
    return (Path(home.rstrip('/') or '/')/'.wine') if home else None


def _resolve_prefix(path):
    try:
        return path.resolve()
    except (OSError, RuntimeError):  # RuntimeError: symlink loop (Python < 3.13)
        return Path(os.path.normpath(str(path)))


def _wine_beside(executable):
    """Find wine next to wineserver/game exe. Handles Steam/Proton setups where
    /proc exe paths are visible only inside the process root (e.g. /run/host/...)."""
    candidates = [executable]
    try:
        resolved = executable.resolve()
        if resolved != executable:
            candidates.append(resolved)
    except (OSError, RuntimeError):  # RuntimeError: symlink loop (Python < 3.13)
        pass
    s = str(executable)
    if s.startswith('/run/host'):
        alt = Path(s[len('/run/host'):])
        if alt not in candidates:
            candidates.append(alt)
    seen = set()
    for base in candidates:
        for name in ('wine', 'wine64'):
            candidate = base.with_name(name)
            key = str(candidate)
            if key in seen:
                continue
            seen.add(key)
            if candidate.is_file():
                return candidate
    return None


def _find_game_session(proc, *, exclude_steam_prefix=None):
    wineservers = []
    candidates = []
    for entry in proc.iterdir():
        if not entry.name.isdigit():
            continue
        try:
            exe = Path(os.readlink(entry/'exe'))
        except OSError:
            exe = None
        # Debian/Ubuntu Wine names it wineserver64 / wineserver32.
        if exe is not None and exe.name.startswith('wineserver'):
            try:
                wineservers.append((exe, _read_environ(entry.name, proc)))
            except OSError:
                pass
            continue
        try:
            name = _cmdline_exe_name(entry)
        except OSError:
            continue
        client = WINDOWS_GAME_EXES.get(name)
        if client is None:
            continue
        try:
            env = _read_environ(entry.name, proc)
        except OSError:
            continue
        # Prefer STOVE (EpicSeven.exe) over a non-compatdata Steam fallback.
        sandboxed = 'FLATPAK_ID' in env or (entry/'root'/'.flatpak-info').exists()
        candidates.append((0 if client == 'STOVE' else 1, int(entry.name), client, exe, env, sandboxed))
    if not candidates:
        return None
    candidates.sort(key=lambda item: (item[0], item[1]))
    found = {}
    problem = None
    for _, _, client, game_exe, env, sandboxed in candidates:
        prefix = _env_prefix(env)
        if (exclude_steam_prefix is not None and client == 'Steam'
                and prefix is not None and _resolve_prefix(prefix) == exclude_steam_prefix):
            continue
        if exclude_steam_prefix is not None and sandboxed:
            raise ValueError(f'More than one Epic Seven client is running (Steam and {client}). '
                             'Close the other copy, then try again.')
        try:
            session = _game_session(client, game_exe, env, sandboxed, wineservers)
        except ValueError as error:
            problem = problem or error
            continue
        found.setdefault((session.client, _resolve_prefix(session.prefix)), session)
    if len(found) > 1:
        raise ValueError('More than one Epic Seven client is running. Close the other copy, then try again.')
    if found:
        return next(iter(found.values()))
    if problem is not None:
        raise problem
    return None


def _game_session(client, game_exe, env, sandboxed, wineservers):
    if sandboxed:
        # A Flatpak sandbox (Bottles, Lutris) keeps its own /tmp, so a wine started
        # from outside cannot reach the game's wineserver.
        raise ValueError(f'The game is running ({client}) inside a Flatpak sandbox (Bottles or Lutris from Flathub), '
                         'which Background mode cannot reach. Use a non-Flatpak Lutris, Bottles or Wine install.')
    prefix = _env_prefix(env)
    if prefix is None:
        raise ValueError(f'The game is running ({client}), but its Wine prefix could not be determined.')
    target_prefix = _resolve_prefix(prefix)
    for ws_exe, ws_env in wineservers:
        ws_prefix = _env_prefix(ws_env)
        if ws_prefix is None or _resolve_prefix(ws_prefix) != target_prefix:
            continue
        wine = _wine_beside(ws_exe)
        if wine is not None:
            return ProtonSession(wine, prefix, {**_keep_wine_env(env), **_keep_wine_env(ws_env)}, client=client)
    wine = _wine_beside(game_exe) if game_exe is not None else None
    if wine is not None:
        return ProtonSession(wine, prefix, _keep_wine_env(env), client=client)
    raise ValueError(f'The game is running ({client}), but no wine program was found for prefix {prefix}.')


def find_proton_session(app_id=STEAM_APP_ID, *, proc=Path('/proc')):
    """Locate the game's Wine/Proton session (Steam first, then STOVE or other Wine prefixes)."""
    marker = f'compatdata/{app_id}'
    for entry in proc.iterdir():
        if not entry.name.isdigit():
            continue
        try:
            exe = Path(os.readlink(entry/'exe'))
            if exe.name != 'wineserver':
                continue
            env = _read_environ(entry.name, proc)
        except OSError:
            continue
        prefix = env.get('WINEPREFIX', '')
        if marker not in prefix and marker not in env.get('STEAM_COMPAT_DATA_PATH', ''):
            continue
        wine = _wine_beside(exe)
        if wine is None:
            raise ValueError(f'The game is running, but its Proton build has no wine program next to {exe}.')
        steam_session = ProtonSession(wine, Path(prefix.rstrip('/')), _keep_wine_env(env), client='Steam')
        try:
            other = _find_game_session(proc, exclude_steam_prefix=_resolve_prefix(steam_session.prefix))
        except ValueError as error:
            if 'More than one Epic Seven client' in str(error):
                raise
            other = None
        if other is not None:
            raise ValueError(f'More than one Epic Seven client is running (Steam and {other.client}). '
                             'Close the other copy, then try again.')
        return steam_session
    session = _find_game_session(proc)
    if session is not None:
        return session
    raise ValueError('Epic Seven (Steam or STOVE) is not running. Start the game, then try again.')


def helper_path():
    configured = os.environ.get('E7_WINE_INPUT')
    # A frozen engine EXE ships the helper beside itself, not inside its bundle.
    base = Path(sys.executable).parent if getattr(sys, 'frozen', False) else Path(__file__).resolve().parent
    path = Path(configured) if configured else base/HELPER_NAME
    if not path.is_file():
        fix = 'Use the complete player folder.' if os.name == 'nt' else 'Build it with build_wine_input.sh.'
        raise ValueError(f'The background input helper is missing: {path}. {fix}')
    return path


class WineInput:
    """Persistent e7_wine_input.exe: inside the game's Wine session on Linux
    (session given), or run directly on Windows (session None)."""

    # Windows cannot select() on pipes; there one reader thread feeds a queue.
    _use_select = os.name != 'nt'

    def __init__(self, session, *, helper=None, timeout=10, popen=subprocess.Popen):
        self.timeout = timeout
        self._replies = None
        command = [str(helper or helper_path())]
        options = dict(stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True, bufsize=1)
        if session is not None:
            command.insert(0, str(session.wine))
            options['env'] = session.environment()
        else:
            options['creationflags'] = 0x08000000  # CREATE_NO_WINDOW
        self.process = popen(command, **options)

    def _readline(self, timeout):
        if self._use_select:
            ready, _, _ = select.select([self.process.stdout], [], [], timeout)
            return self.process.stdout.readline() if ready else None
        if self._replies is None:
            self._replies = queue.Queue()
            def pump(stream=self.process.stdout, replies=self._replies):
                for line in stream:
                    replies.put(line)
                replies.put('')
            threading.Thread(target=pump, name='E7 input helper', daemon=True).start()
        try:
            return self._replies.get(timeout=timeout)
        except queue.Empty:
            return None

    def request(self, command, *, timeout=None):
        if self.process.poll() is not None:
            raise MouseStopped('The background input helper exited. No input sent.')
        self.process.stdin.write(command+'\n')
        self.process.stdin.flush()
        reply = self._readline(timeout or self.timeout)
        if reply is None:
            # A late answer would desynchronize later requests; stop the helper.
            self.process.kill()
            raise MouseStopped(f'The background input helper did not answer "{command.split()[0]}".')
        reply = reply.strip()
        if not reply:
            raise MouseStopped('The background input helper exited. No input sent.')
        if reply.startswith('err '):
            raise MouseStopped(f'Background input refused: {reply[4:]}.')
        return reply

    def find(self):
        # First start of wine in the session can take several seconds.
        reply = self.request('find', timeout=max(self.timeout, 30))
        kind, handle, width, height = reply.split()
        if kind != 'window':
            raise MouseStopped('Unexpected answer from the background input helper.')
        return int(handle), int(width), int(height)

    def close(self):
        if self.process.poll() is None:
            try:
                self.request('release', timeout=2)
                self.process.stdin.write('quit\n'); self.process.stdin.flush()
                self.process.wait(timeout=3)
            except (MouseStopped, OSError, ValueError, subprocess.TimeoutExpired):
                self.process.kill()


def _x_errors():
    """The exceptions that mean the X server refused a request or went away.

    Only these become a stopped session; anything else (a bug such as an
    AttributeError) still surfaces as itself.
    """
    from Xlib import error as xerror
    return xerror.XError, xerror.ConnectionClosedError


def _close_quietly(resource):
    """Close a resource during cleanup without hiding the error that led here."""
    close = getattr(resource, 'close', None)
    if close is not None:
        try:
            close()
        except Exception:
            pass


class XGameWindow:
    """The game's X11 window: capture, state and real-pointer checks."""

    client = 'Steam'
    _owns_display = False

    def __init__(self, app_id=STEAM_APP_ID, *, client='Steam', display=None):
        from Xlib import display as xdisplay
        owned = display is None
        self.display = display or xdisplay.Display()
        self._owns_display = owned
        try:
            self.root = self.display.screen().root
            self.app_class = f'steam_app_{app_id}'
            self.client = client
            self.window = self._find()
            self.frame = self._top_level(self.window)
        except BaseException:
            # The GUI rescans every 10 s while the game is closed; a connection
            # left open on every miss would pile up until X refuses new clients.
            # A failing close must not replace the reason the scan failed.
            self.close()
            raise

    def close(self):
        """Close the X connection this window opened (a borrowed one stays open). Safe to repeat."""
        if self._owns_display:
            self._owns_display = False
            _close_quietly(self.display)

    def _matches_class(self, cls):
        if self.client == 'STOVE':
            return any(isinstance(entry, str) and (
                # Wine names it after the exe; Proton uses steam_app_<id> from Steam
                # and steam_proton when run directly (seen with GE-Proton, 2026-12-07).
                entry.lower() == 'epicseven.exe' or entry.startswith('steam_app_') or entry == 'steam_proton'
            ) for entry in cls)
        return self.app_class in cls

    def _find(self):
        stack, found = [self.root], []
        while stack:
            window = stack.pop()
            try:
                cls = window.get_wm_class() or ()
                if self._matches_class(cls) and window.get_wm_name() == GAME_TITLE:
                    found.append(window)
                    continue
                stack.extend(window.query_tree().children)
            except Exception:
                continue
        if not found:
            raise ValueError('The Epic Seven game window was not found on this X display.')
        if len(found) > 1:
            # Capture and input must reach the same game; refuse to guess.
            raise ValueError('More than one Epic Seven game window is open. Close the extra one, then try again.')
        return found[0]

    def _top_level(self, window):
        while True:
            parent = window.query_tree().parent
            if parent is None or parent.id == self.root.id:
                return window
            window = parent

    def size(self):
        try:
            geometry = self.window.get_geometry()
        except _x_errors() as error:  # BadDrawable/BadWindow: the game closed between checks
            raise MouseStopped('The game window closed. Background session stopped.') from error
        return geometry.width, geometry.height

    def problem(self):
        """Return why input must wait, or None.

        A window that no longer exists (or an X server that went away) does
        not come back, so that stops at once instead of waiting out the pause.
        """
        from Xlib import X
        try:
            attributes = self.window.get_attributes()
            pointer = self.root.query_pointer() if attributes.map_state == X.IsViewable else None
        except _x_errors() as error:
            raise MouseStopped('The game window closed. Background session stopped.') from error
        if attributes.map_state != X.IsViewable:
            # On Wayland compositors (e.g. Hyprland) an XWayland window can become
            # unmapped when it is on another workspace or fully obscured by layout,
            # even though it is not minimized. Capture/input needs the window mapped.
            return ('The game window is not visible to XWayland (minimized, or on another workspace). '
                    'Keep Epic Seven visible on its workspace (other windows may cover it only when the compositor keeps it mapped).')
        if pointer.child and pointer.child.id == self.frame.id:
            return 'Move your mouse off the game window; background input pauses while the pointer is over it.'
        return None

    def capture(self):
        from PIL import Image
        from Xlib import X
        width, height = self.size()
        try:
            raw = self.window.get_image(0, 0, width, height, X.ZPixmap, 0xffffffff)
        except _x_errors() as error:  # closed (BadDrawable) or resized (BadMatch) since size()
            raise MouseStopped('The game window closed during capture. Background session stopped.') from error
        return Image.frombytes('RGB', (width, height), raw.data, 'raw', 'BGRX')


class BackgroundGame:
    """WindowsMouse-compatible transport that never uses the real pointer."""

    native_stove = True

    def __init__(self, active, *, window=None, wine=None, session=None, pause_limit=PAUSE_LIMIT):
        self.pause_limit = PAUSE_LIMIT if pause_limit is None else validate_pause_limit(pause_limit)
        self.active = active
        if os.name == 'nt':
            self.window = window or WinGameWindow()
            if wine is None:
                require_background_permissions(self.window.pid)
            self.wine = wine or WineInput(None)
        else:
            if session is None and (window is None or wine is None):
                session = find_proton_session()
            self.window = window or XGameWindow(client=session.client)
            # This game opened the window's X connection, so close() must close it too.
            self._owned_window = self.window if window is None else None
            try:
                self.wine = wine or WineInput(session)
            except BaseException:
                self._close_owned_window()
                raise
        try:
            handle, width, height = self.wine.find()
            expected = getattr(self.window, 'hwnd', None)
            if expected is not None and handle != expected:
                raise ValueError('The input helper found a different Epic Seven window than the one captured. '
                                 'Close other copies of the game, then try again.')
            x_size = self.window.size()
            if (width, height) != x_size:
                raise ValueError(f'Wine reports a {width} x {height} game client but X reports '
                                 f'{x_size[0]} x {x_size[1]}. Display scaling is not supported yet.')
        except BaseException:
            try:
                self.close()
            except Exception:
                pass  # the setup error is the one to report
            raise
        self.client = (width, height)
        # One plain line for reports: problems often depend on the window setup.
        describe = getattr(self.window, 'describe', None)
        extra = describe() if describe else ''
        print(f'Game window: {width} x {height}'+(f', {extra}' if extra else ''), flush=True)
        self.view = None
        self._view_bounds = None
        self.session_active = False
        self.pause_revision = 0

    def guard(self, *, action=False, point=None, held=False):
        limit = getattr(self, 'pause_limit', PAUSE_LIMIT)
        deadline = announced = None
        while True:
            active = self.active()
            self.session_active = self.session_active or active
            if (action or self.session_active) and not active:
                raise MouseStopped('Background session stopped.')
            # State first: a minimized or closed window reports a 0 x 0 client
            # area, which is a pause (or a close), not a resize.
            problem = self.window.problem()
            if problem is None and self.window.size() != self.client:
                raise MouseStopped('The game window was resized. Background session stopped.')
            if problem is None:
                if deadline is not None:
                    print('E7GUI_MOUSE_RESUMED', flush=True)
                    if action:
                        raise MouseRecheckRequired('The game paused before input. Rechecking the current screen before another action.')
                return
            if held:
                raise MouseStopped(problem+' Background session stopped during a held action.')
            if deadline is None:
                self.pause_revision += 1
                print('E7GUI_MOUSE_PAUSED '+json.dumps({'reason': problem}), flush=True)
                deadline = time.monotonic()+limit
                announced = problem
            elif problem != announced:
                # The same pause, a new reason (e.g. restored, but the pointer
                # rests on the game): tell the GUI so its hint matches.
                print('E7GUI_MOUSE_PAUSED '+json.dumps({'reason': problem}), flush=True)
                announced = problem
            if time.monotonic() >= deadline:
                raise MouseStopped(problem+f' No input sent while paused; it did not clear within {limit} seconds.')
            time.sleep(.1)

    def _capture_once(self):
        for _ in range(3):
            self.guard()
            revision = self.pause_revision
            image = self.window.capture().convert('RGB')
            self.guard()
            if revision == self.pause_revision:
                return image
        raise MouseStopped('The game repeatedly paused during capture. No input sent.')

    def screenshot(self):
        image = self._capture_once()
        if image.size == self.client and max(hi-lo for lo, hi in image.getextrema()) < 12:
            # A fade or loading frame can be momentarily blank; look once more.
            time.sleep(.5)
            image = self._capture_once()
        if image.size != self.client or max(hi-lo for lo, hi in image.getextrema()) < 12:
            raise MouseStopped('The game capture is blank or has the wrong size. Background session stopped.')
        if self._view_bounds is None:
            image, self._view_bounds = game_view(image)
        else:
            image = image.crop(self._view_bounds)
        if self.view is not None and self.view != self._view_bounds:
            raise MouseStopped('The game viewport changed. Background session stopped.')
        self.view = self._view_bounds
        return image

    def _point(self, x, y):
        if self.view is None or not (0 <= x < 1920 and 0 <= y < 1080):
            raise MouseStopped('Invalid background target. No input sent.')
        left, top, right, bottom = self.view
        return round(left+x*(right-left)/1920), round(top+y*(bottom-top)/1080)

    def _trace(self, kind, point):
        print('E7GUI_MOUSE_INPUT '+json.dumps(dict(action=kind, target=list(point), pointer=None)), flush=True)

    def click(self, x, y):
        point = self._point(x, y)
        self.guard(action=True, point=point)
        self._trace('click', point)
        self.wine.request(f'click {point[0]} {point[1]}')
        return point

    def move(self, x, y):
        point = self._point(x, y)
        self.guard(action=True, point=point)
        self.wine.request(f'move {point[0]} {point[1]}')

    def drag(self, x1, y1, x2, y2, *, duration=.32):
        start, end = self._point(x1, y1), self._point(x2, y2)
        if not math.isfinite(duration) or not .2 <= duration <= .5:
            raise MouseStopped('Invalid drag duration. No input sent.')
        self.guard(action=True, point=start)
        self._trace('drag', start)
        # The helper releases the button itself. Do not guard afterwards: a
        # recheck there would make the caller retry a drag that already ran.
        self.wine.request(f'drag {start[0]} {start[1]} {end[0]} {end[1]} {round(duration*1000)}')

    _owned_window = None

    def _close_owned_window(self):
        window, self._owned_window = self._owned_window, None
        _close_quietly(window)

    def close(self):
        try:
            self.wine.close()
        finally:
            self._close_owned_window()


# ---- Windows ---------------------------------------------------------------

def require_background_permissions(pid):
    """The game runs elevated; Windows blocks capture and input from a
    normal app. Raise MouseElevationRequired so the GUI can offer a restart."""
    from types import SimpleNamespace
    from e7_native_mouse import MouseElevationRequired, require_mouse_permissions
    try:
        require_mouse_permissions(SimpleNamespace(pid=pid))
    except MouseElevationRequired as error:
        raise MouseElevationRequired(str(error).replace('No Mouse input sent.', 'No background input sent.')) from error


class WinGameWindow:
    """The game's Win32 window (Steam or STOVE): PrintWindow capture, state and pointer checks."""

    def __init__(self, *, api=None):
        import ctypes
        from ctypes import wintypes as w
        from e7_native_mouse import physical_pixel_coordinates, process_name
        self.ctypes, self.w = ctypes, w
        user = self.user = api or ctypes.WinDLL('user32', use_last_error=True)
        self.gdi = ctypes.WinDLL('gdi32', use_last_error=True)
        physical_pixel_coordinates(api=user)
        self._prototypes()
        found = []
        @ctypes.WINFUNCTYPE(w.BOOL, w.HWND, w.LPARAM)
        def visit(handle, _):
            title, cls = ctypes.create_unicode_buffer(64), ctypes.create_unicode_buffer(64)
            user.GetWindowTextW(handle, title, 64); user.GetClassNameW(handle, cls, 64)
            if user.IsWindowVisible(handle) and title.value == GAME_TITLE and cls.value.startswith('GLFW'):
                found.append(handle)
            return True
        user.EnumWindows(visit, 0)
        games = []
        for handle in found:
            pid = w.DWORD(); user.GetWindowThreadProcessId(handle, ctypes.byref(pid))
            name = (process_name(pid.value) or '').replace('/', '\\').rsplit('\\', 1)[-1].lower()
            if name in WINDOWS_GAME_EXES:
                games.append((handle, pid.value, WINDOWS_GAME_EXES[name]))
        if not games:
            if found:
                raise ValueError('Background mode supports Epic Seven on Steam and STOVE. Use Mouse mode for this game client.')
            raise ValueError('Epic Seven (Steam or STOVE) is not running. Start the game, then try again.')
        if len(games) > 1:
            raise ValueError('More than one Epic Seven game window is open. Close the extra one, then try again.')
        self.hwnd, self.pid, self.game_client = games[0]

    def _prototypes(self):
        w, ctypes = self.w, self.ctypes
        for name, args, result in (
                ('EnumWindows', [ctypes.WINFUNCTYPE(w.BOOL, w.HWND, w.LPARAM), w.LPARAM], w.BOOL),
                ('GetWindowTextW', [w.HWND, w.LPWSTR, ctypes.c_int], ctypes.c_int),
                ('GetClassNameW', [w.HWND, w.LPWSTR, ctypes.c_int], ctypes.c_int),
                ('IsWindowVisible', [w.HWND], w.BOOL), ('IsWindow', [w.HWND], w.BOOL), ('IsIconic', [w.HWND], w.BOOL),
                ('GetWindowThreadProcessId', [w.HWND, ctypes.POINTER(w.DWORD)], w.DWORD),
                ('GetClientRect', [w.HWND, ctypes.POINTER(w.RECT)], w.BOOL),
                ('GetWindowRect', [w.HWND, ctypes.POINTER(w.RECT)], w.BOOL),
                ('ClientToScreen', [w.HWND, ctypes.POINTER(w.POINT)], w.BOOL),
                ('GetCursorPos', [ctypes.POINTER(w.POINT)], w.BOOL),
                ('WindowFromPoint', [w.POINT], w.HWND), ('GetAncestor', [w.HWND, w.UINT], w.HWND),
                ('GetWindowDC', [w.HWND], w.HDC), ('ReleaseDC', [w.HWND, w.HDC], ctypes.c_int),
                ('MonitorFromWindow', [w.HWND, w.DWORD], w.HMONITOR),
                ('GetMonitorInfoW', [w.HMONITOR, ctypes.c_void_p], w.BOOL),
                ('PrintWindow', [w.HWND, w.HDC, w.UINT], w.BOOL)):
            function = getattr(self.user, name); function.argtypes, function.restype = args, result
        gdi = self.gdi
        gdi.CreateCompatibleDC.argtypes = [w.HDC]; gdi.CreateCompatibleDC.restype = w.HDC
        gdi.CreateCompatibleBitmap.argtypes = [w.HDC, ctypes.c_int, ctypes.c_int]; gdi.CreateCompatibleBitmap.restype = w.HBITMAP
        gdi.SelectObject.argtypes = [w.HDC, w.HGDIOBJ]; gdi.SelectObject.restype = w.HGDIOBJ
        gdi.DeleteObject.argtypes = [w.HGDIOBJ]; gdi.DeleteDC.argtypes = [w.HDC]
        gdi.GetDIBits.argtypes = [w.HDC, w.HBITMAP, w.UINT, w.UINT, ctypes.c_void_p, ctypes.c_void_p, w.UINT]
        gdi.GetDIBits.restype = ctypes.c_int

    def size(self):
        rect = self.w.RECT()
        if not self.user.GetClientRect(self.hwnd, self.ctypes.byref(rect)):
            return (0, 0)
        return rect.right, rect.bottom

    def problem(self):
        """Return why input must wait, or None."""
        if not self.user.IsWindow(self.hwnd):
            return 'The game window closed.'
        if self.user.IsIconic(self.hwnd) or not self.user.IsWindowVisible(self.hwnd):
            return 'The game window is minimized or hidden.'
        # The game cancels a posted click while the real pointer rests anywhere
        # on it except the target, windowed and fullscreen alike (reproduced on
        # Windows 11 STOVE at 1920 x 1009 windowed and 1920 x 1080 fullscreen,
        # 2026-11-14). Any pointer over the game pauses, as on Linux; on one
        # screen the compact tracker bar is a safe place to leave it.
        cursor = self.w.POINT()
        if not self.user.GetCursorPos(self.ctypes.byref(cursor)):
            return None
        hit = self.user.WindowFromPoint(cursor)
        if not hit or self.user.GetAncestor(hit, 2) != self.hwnd:  # GA_ROOT
            return None
        return ('Move your mouse off the game window; the game cancels background clicks while the '
                'pointer rests on it. Park it on the compact tracker bar, the taskbar or another screen.')

    def describe(self):
        """'windowed' or 'fullscreen', plus display scaling, for reports."""
        try:
            parts = ['windowed' if self._windowed() else 'fullscreen']
            dpi = self.user.GetDpiForWindow(self.hwnd) if hasattr(self.user, 'GetDpiForWindow') else 0
            if dpi:
                parts.append(f'display scale {round(dpi*100/96)}%')
            return ', '.join(parts)
        except Exception:
            return ''

    def _windowed(self):
        """True unless the game's client area covers its whole monitor. The
        client area, not the outer frame: a maximized window's frame overhangs
        the screen, but its title bar keeps the client below the top edge.
        If Windows cannot say, keep the fullscreen rule so single-screen
        players can run."""
        ctypes, w = self.ctypes, self.w
        class MONITORINFO(ctypes.Structure):
            _fields_ = [('cbSize', w.DWORD), ('rcMonitor', w.RECT), ('rcWork', w.RECT), ('dwFlags', w.DWORD)]
        client, origin, info = w.RECT(), w.POINT(0, 0), MONITORINFO()
        info.cbSize = ctypes.sizeof(MONITORINFO)
        monitor = self.user.MonitorFromWindow(self.hwnd, 2)  # MONITOR_DEFAULTTONEAREST
        if (not monitor or not self.user.GetMonitorInfoW(monitor, ctypes.byref(info))
                or not self.user.GetClientRect(self.hwnd, ctypes.byref(client))
                or not self.user.ClientToScreen(self.hwnd, ctypes.byref(origin))):
            return False
        screen = info.rcMonitor
        return not (origin.x <= screen.left and origin.y <= screen.top
                    and origin.x+client.right >= screen.right and origin.y+client.bottom >= screen.bottom)

    def capture(self):
        from PIL import Image
        ctypes, w, user, gdi = self.ctypes, self.w, self.user, self.gdi
        outer, origin = w.RECT(), w.POINT(0, 0)
        width, height = self.size()
        if not user.GetWindowRect(self.hwnd, ctypes.byref(outer)) or not user.ClientToScreen(self.hwnd, ctypes.byref(origin)):
            raise MouseStopped('The game window closed. Background session stopped.')
        ow, oh = outer.right-outer.left, outer.bottom-outer.top
        if ow <= 0 or oh <= 0 or width <= 0 or height <= 0:
            raise MouseStopped('The game window is minimized or hidden. Background session stopped.')
        window_dc = user.GetWindowDC(self.hwnd)
        memory_dc = gdi.CreateCompatibleDC(window_dc)
        bitmap = gdi.CreateCompatibleBitmap(window_dc, ow, oh)
        previous = gdi.SelectObject(memory_dc, bitmap)
        selected = True
        try:
            printed = user.PrintWindow(self.hwnd, memory_dc, 2)  # PW_RENDERFULLCONTENT
            # GetDIBits requires the bitmap not to be selected into a DC.
            gdi.SelectObject(memory_dc, previous); selected = False
            header = (ctypes.c_uint32*10)(40, ow, (-oh) & 0xffffffff, 1 | (32 << 16), 0, 0, 0, 0, 0, 0)
            pixels = ctypes.create_string_buffer(ow*oh*4)
            rows = gdi.GetDIBits(memory_dc, bitmap, 0, oh, pixels, header, 0)
        finally:
            if selected:
                gdi.SelectObject(memory_dc, previous)
            gdi.DeleteObject(bitmap); gdi.DeleteDC(memory_dc); user.ReleaseDC(self.hwnd, window_dc)
        if not printed or rows != oh:
            raise MouseStopped('Windows could not capture the game window. Run this app as administrator. No input sent.')
        left, top = origin.x-outer.left, origin.y-outer.top
        image = Image.frombuffer('RGB', (ow, oh), pixels.raw, 'raw', 'BGRX', 0, 1)
        return image.crop((left, top, left+width, top+height))
