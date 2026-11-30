"""One-click update for the Windows app: download, verify, unpack next to this version.

Nothing here runs without the player pressing "Update now". The steps:

1. Download the release's ``E7ShopRefresh-<version>.zip.minisig`` and the zip
   itself from GitHub (links built from the version number, HTTPS only, GitHub
   hosts only, size-capped).
2. Check the signature with the public key built into this app. The signed
   trusted comment must name exactly this file and version, so an older signed
   zip cannot be passed off as a newer one.
3. Unpack into a hidden staging folder beside the current folder, check every
   member name and the unpacked VERSION, then rename it to
   ``E7 Secret Shop Refresh <version>``. The current folder is never changed, so
   going back means opening the old folder.

The GUI then repoints shortcuts, starts the new copy and waits for it to say it
started (see ``write_handover`` / ``acknowledge_handover``); if it does not,
the old window comes back.
"""
import configparser
import hashlib
import http.client
import io
from dataclasses import dataclass
import json
import os
from pathlib import Path, PurePosixPath
import secrets
import shutil
import tempfile
import subprocess
import time
import urllib.parse
import urllib.request
import zipfile

from e7_links import REPOSITORY
from e7_signature import SignatureError, file_digest, verify_signature

# The release signing key (tools/e7_release_sign.py). Its secret half never enters the repository.
PUBLIC_KEY = 'RWQKdOAdZn2IPmzeUeP6zoWnbBK7W93RdKLBg94AJ0BSsO85IOiAI/Uy'  # key id 0A74E01D667D883E

APP_FOLDER = 'E7 Secret Shop Refresh'
EXE_NAME = 'E7 Secret Shop Refresh.exe'
HANDOVER_FILE = 'update-handover.json'
TOKEN_VARIABLE = 'E7_UPDATE_TOKEN'
MAX_PACKAGE = 400 * 1024 * 1024
MAX_SIGNATURE = 4096
MAX_UNPACKED = 1024 * 1024 * 1024
MAX_MEMBERS = 5000
READ_TIMEOUT = 30
HANDOVER_TIMEOUT = 90  # seconds the old copy waits for the new one to start
_DOWNLOAD_HOSTS = ('github.com',)
_DOWNLOAD_SUFFIXES = ('.githubusercontent.com',)  # where GitHub redirects release downloads


class UpdateError(Exception):
    """A step failed; ``reason`` is a locale key suffix (update.error_<reason>)."""

    def __init__(self, reason, detail=''):
        super().__init__(f'{reason}: {detail}' if detail else reason)
        self.reason = reason
        self.detail = str(detail)


class Cancelled(UpdateError):
    def __init__(self):
        super().__init__('cancelled')


@dataclass(frozen=True)
class Installed:
    folder: Path
    version: str


def one_click_supported(frozen, os_name=os.name):
    """The packaged Windows app installs updates; source checkouts update with git."""
    return bool(frozen) and os_name == 'nt'


def package_name(version):
    return f'E7ShopRefresh-{version}.zip'


def signature_name(version):
    return package_name(version) + '.minisig'


def asset_url(version, name):
    return f'{REPOSITORY}/releases/download/v{version}/{urllib.parse.quote(name)}'


def trusted_comment(version):
    """What the release tool signs alongside the zip; checked exactly."""
    return f'e7-secret-shop-refresh {package_name(version)} version {version}'


def _allowed_download(url):
    parts = urllib.parse.urlsplit(url)
    host = (parts.hostname or '').lower()
    return parts.scheme == 'https' and (host in _DOWNLOAD_HOSTS or host.endswith(_DOWNLOAD_SUFFIXES))


class _GitHubOnlyRedirects(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        if not _allowed_download(newurl):
            return None  # reported as an HTTP error
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def urllib_open(url, headers, timeout):
    """Open a GitHub download; returns a response with .status, .headers and .read(n)."""
    if not _allowed_download(url):
        raise UpdateError('download', f'refused link {url}')
    opener = urllib.request.build_opener(_GitHubOnlyRedirects())
    return opener.open(urllib.request.Request(url, headers=headers, method='GET'), timeout=timeout)


def download(url, target, *, user_agent, max_bytes, progress=None, cancelled=None, opener=urllib_open):
    """Stream url into target (via target.part); raises UpdateError or Cancelled."""
    target = Path(target)
    partial = target.with_name(target.name + '.part')
    try:
        with opener(url, {'User-Agent': user_agent, 'Accept': 'application/octet-stream'}, READ_TIMEOUT) as answer:
            if getattr(answer, 'status', 200) != 200:
                raise UpdateError('download', f'HTTP {answer.status}')
            declared = (answer.headers.get('Content-Length') or '').strip()
            total = int(declared) if declared.isascii() and declared.isdigit() and len(declared) <= 12 else None
            if total is not None and total > max_bytes:
                raise UpdateError('download', f'{total} bytes is more than {max_bytes}')
            done = 0
            with partial.open('wb') as stream:
                while True:
                    if cancelled is not None and cancelled():
                        raise Cancelled()
                    block = answer.read(1 << 16)
                    if not block:
                        break
                    done += len(block)
                    if done > max_bytes:
                        raise UpdateError('download', f'more than {max_bytes} bytes')
                    stream.write(block)
                    if progress is not None:
                        progress(done, total)
            if total is not None and done != total:
                raise UpdateError('download', f'got {done} of {total} bytes')
        partial.replace(target)
    except UpdateError:
        partial.unlink(missing_ok=True)
        raise
    except (OSError, ValueError, http.client.HTTPException) as error:  # URLError/HTTPError are OSErrors
        partial.unlink(missing_ok=True)
        raise UpdateError('download', error) from error
    except BaseException:
        partial.unlink(missing_ok=True)
        raise


def verify_package(package, signature_text, version, public_key=None):
    """Raise UpdateError('signature') unless package is the signed release zip of exactly version.

    package is a path or the zip's bytes; prepare() passes bytes so the bytes checked
    are the bytes unpacked, whatever happens to the file on disk meanwhile.
    """
    public_key = PUBLIC_KEY if public_key is None else public_key
    if not public_key:
        raise UpdateError('signature', 'this build has no release key')
    try:
        if isinstance(package, (bytes, bytearray, memoryview)):
            digest = hashlib.blake2b(package, digest_size=64).digest()
        else:
            digest = file_digest(package)
        comment = verify_signature(public_key, digest, signature_text)
    except SignatureError as error:
        raise UpdateError('signature', error) from error
    except OSError as error:
        raise UpdateError('download', error) from error
    if comment != trusted_comment(version):
        raise UpdateError('signature', f'signed for {comment!r}')


def _is_link(path):
    """A symlink or an NTFS junction (is_symlink() misses junctions)."""
    path = Path(path)
    isjunction = getattr(os.path, 'isjunction', None)
    return path.is_symlink() or bool(isjunction and isjunction(path))


def _system_tool(*parts):
    """An absolute System32 path, so an elevated copy never runs a planted tool from its own folder."""
    return str(Path(os.environ.get('SystemRoot') or r'C:\Windows', 'System32', *parts))


def _member_path(name):
    """A safe relative path for a zip member, or None for a directory entry; raises UpdateError."""
    # No backslashes (Windows separators), drive letters or alternate streams (':'), absolute paths or '..'.
    path = PurePosixPath(name)
    if ('\\' in name or '\x00' in name or ':' in name or path.is_absolute()
            or '..' in path.parts or not path.parts):
        raise UpdateError('unpack', f'unsafe name {name!r}')
    if name.endswith('/'):
        return None
    return path


def unpack(package, parent, version):
    """Unpack the verified zip (a path or its bytes) into a new staging folder under parent; return it."""
    if isinstance(package, (bytes, bytearray, memoryview)):
        package = io.BytesIO(package)
    parent = Path(parent)
    staging = parent / f'.{APP_FOLDER} {version} update-{os.getpid()}-{secrets.token_hex(4)}'
    try:
        with zipfile.ZipFile(package) as archive:
            members = archive.infolist()
            if len(members) > MAX_MEMBERS:
                raise UpdateError('unpack', f'{len(members)} files')
            if sum(member.file_size for member in members) > MAX_UNPACKED:
                raise UpdateError('unpack', 'too large when unpacked')
            seen = set()
            planned = []
            for member in members:
                path = _member_path(member.filename)
                if path is None:
                    continue
                key = str(path).casefold()
                if key in seen:
                    raise UpdateError('unpack', f'duplicate {member.filename!r}')
                seen.add(key)
                planned.append((member, path))
            staging.mkdir()
            written = 0
            for member, path in planned:
                destination = staging.joinpath(*path.parts)
                destination.parent.mkdir(parents=True, exist_ok=True)
                with archive.open(member) as source, destination.open('xb') as target:
                    while block := source.read(1 << 20):
                        written += len(block)
                        if written > MAX_UNPACKED:  # the sizes in the zip's index are not trusted
                            raise UpdateError('unpack', 'too large when unpacked')
                        target.write(block)
        found = (staging / 'VERSION').read_text(encoding='utf-8-sig').strip() if (staging / 'VERSION').is_file() else ''
        if found != version:
            raise UpdateError('unpack', f'the package says version {found or "?"}')
        for required in (EXE_NAME, 'e7_shop_refresh_gui.py', 'engine-location.ini'):
            if not (staging / required).is_file():
                raise UpdateError('unpack', f'{required} is missing')
        return staging
    except UpdateError:
        remove_staging(staging)
        raise
    except (OSError, zipfile.BadZipFile, ValueError, EOFError) as error:
        remove_staging(staging)
        raise UpdateError('unpack', error) from error
    except BaseException:
        remove_staging(staging)
        raise


def remove_staging(staging):
    """Delete a staging folder this module created (name checked); never follows links."""
    staging = Path(staging)
    if not staging.name.startswith(f'.{APP_FOLDER} ') or ' update-' not in staging.name:
        return
    if _is_link(staging) or not staging.is_dir():
        return
    shutil.rmtree(staging, ignore_errors=True)


def discard(installed):
    """Remove a folder prepare() just made, when the update is called off before it starts.

    Only a folder named for that version and holding its VERSION file; never follows links.
    """
    folder = Path(installed.folder)
    base = f'{APP_FOLDER} {installed.version}'
    if not (folder.name == base or (folder.name.startswith(base + ' (') and folder.name.endswith(')'))):
        return False
    try:
        if _is_link(folder) or (folder / 'VERSION').read_text(encoding='utf-8-sig').strip() != installed.version:
            return False
    except OSError:
        return False
    shutil.rmtree(folder, ignore_errors=True)
    return not folder.exists()


def install_folder(parent, version):
    """The folder the new version goes to: 'E7 Secret Shop Refresh 0.2.9', or ' (2)', ' (3)'..."""
    parent = Path(parent)
    base = f'{APP_FOLDER} {version}'
    for number in range(1, 100):
        candidate = parent / (base if number == 1 else f'{base} ({number})')
        if not candidate.exists() and not _is_link(candidate):
            return candidate
    raise UpdateError('unpack', f'too many folders named {base}')


def carry_over(old_folder, new_folder):
    """Keep a custom engine folder: copy engine-location.ini when it names another folder than the new one's."""
    def read(path):
        config = configparser.ConfigParser(interpolation=None)
        try:
            with open(path, encoding='utf-8-sig') as stream:
                config.read_file(stream)
            return config, config.get('engine', 'directory').strip()
        except (OSError, UnicodeError, configparser.Error):
            return None, None

    def same(a, b):
        return a is not None and b is not None and os.path.normcase(os.path.normpath(a)) == os.path.normcase(
            os.path.normpath(b))

    old, new = Path(old_folder) / 'engine-location.ini', Path(new_folder) / 'engine-location.ini'
    config, chosen = read(old)
    if not chosen or same(chosen, read(new)[1]):
        return False  # the packaged default (the new copy's own runtime), or unreadable
    if '%' in chosen or '$' in chosen or chosen.startswith('~') or Path(chosen).is_absolute():
        shutil.copyfile(old, new)  # already independent of the install folder
        return True
    # Relative paths resolve against the install folder; keep pointing at the old one.
    config['engine']['directory'] = str((Path(old_folder) / chosen).resolve())
    with open(new, 'w', encoding='utf-8') as stream:
        config.write(stream)
    return True


def prepare(version, current_folder, work_folder, *, user_agent, progress=None, cancelled=None,
            opener=urllib_open, public_key=None):
    """Download, verify and unpack version beside current_folder. Returns Installed.

    work_folder holds the download (normally the user data folder's 'updates').
    progress(stage, done, total) is called from this thread; stage is 'download',
    'verify' or 'unpack'.
    """
    report = progress or (lambda *_: None)
    current_folder = Path(current_folder)
    work = Path(work_folder)
    try:
        work.mkdir(parents=True, exist_ok=True)
        if _is_link(work):
            raise UpdateError('download', f'{work} is a link; not downloading there')
        work = Path(tempfile.mkdtemp(prefix='update-', dir=work))
    except OSError as error:
        raise UpdateError('download', error) from error
    package = work / package_name(version)
    signature = work / signature_name(version)
    try:
        report('download', 0, None)
        download(asset_url(version, signature_name(version)), signature, user_agent=user_agent,
                 max_bytes=MAX_SIGNATURE, cancelled=cancelled, opener=opener)
        try:
            signature_text = signature.read_text(encoding='utf-8')
        except (OSError, UnicodeError) as error:
            raise UpdateError('signature', error) from error
        download(asset_url(version, package_name(version)), package, user_agent=user_agent,
                 max_bytes=MAX_PACKAGE, cancelled=cancelled, opener=opener,
                 progress=lambda done, total: report('download', done, total))
        if cancelled is not None and cancelled():
            raise Cancelled()
        report('verify', 0, None)
        try:
            data = package.read_bytes()  # at most MAX_PACKAGE; checked and unpacked from memory
        except OSError as error:
            raise UpdateError('download', error) from error
        verify_package(data, signature_text, version, public_key)
        if cancelled is not None and cancelled():
            raise Cancelled()
        report('unpack', 0, None)
        staging = unpack(data, current_folder.parent, version)
        del data
        try:
            if cancelled is not None and cancelled():
                raise Cancelled()
            final = install_folder(current_folder.parent, version)
            _rename_with_retry(staging, final)
        except OSError as error:
            remove_staging(staging)
            raise UpdateError('unpack', error) from error
        except UpdateError:
            remove_staging(staging)
            raise
        try:
            carry_over(current_folder, final)
        except OSError:
            pass  # the packaged default still works for a standard install
        return Installed(final, version)
    finally:
        for leftover in (package, signature):
            try:
                leftover.unlink(missing_ok=True)
            except OSError:
                pass
        try:
            work.rmdir()
        except OSError:
            pass


def _rename_with_retry(source, target, attempts=20, pause=0.25):
    """Antivirus often holds a just-unpacked exe for a moment, which blocks renaming its folder."""
    for attempt in range(attempts):
        try:
            source.rename(target)
            return
        except PermissionError:
            if attempt == attempts - 1:
                raise
            time.sleep(pause)


_RETARGET_SCRIPT = r'''
$ErrorActionPreference = 'Stop'
$old = [IO.Path]::GetFullPath($env:E7_OLD_EXE)
$new = [IO.Path]::GetFullPath($env:E7_NEW_EXE)
$oldDir = [IO.Path]::GetDirectoryName($old)
$newDir = [IO.Path]::GetDirectoryName($new)
$shell = New-Object -ComObject WScript.Shell
$flat = @([Environment]::GetFolderPath('Desktop'), [Environment]::GetFolderPath('CommonDesktopDirectory'))
$deep = @([Environment]::GetFolderPath('Programs'), [Environment]::GetFolderPath('CommonPrograms'))
$links = @()
foreach ($folder in $flat | Where-Object { $_ } | Select-Object -Unique) {
    $links += Get-ChildItem -LiteralPath $folder -Filter *.lnk -File -ErrorAction SilentlyContinue
}
foreach ($folder in $deep | Where-Object { $_ } | Select-Object -Unique) {
    $links += Get-ChildItem -LiteralPath $folder -Filter *.lnk -File -Recurse -ErrorAction SilentlyContinue
}
$links | ForEach-Object {
        try {
            $link = $shell.CreateShortcut($_.FullName)
            if ($link.TargetPath -and [IO.Path]::GetFullPath($link.TargetPath) -ieq $old) {
                $link.TargetPath = $new
                if (-not $link.WorkingDirectory -or [IO.Path]::GetFullPath($link.WorkingDirectory) -ieq $oldDir) {
                    $link.WorkingDirectory = $newDir
                }
                $icon = $link.IconLocation
                $comma = $icon.LastIndexOf(',')
                if ($comma -gt 0 -and [IO.Path]::GetFullPath($icon.Substring(0, $comma)) -ieq $old) {
                    $link.IconLocation = $new + $icon.Substring($comma)
                }
                $link.Save()
                Write-Output $_.FullName
            }
        } catch { }
}
'''


def retarget_shortcuts(old_exe, new_exe, *, run=subprocess.run):
    """Point Desktop and Start-menu shortcuts of old_exe at new_exe. Returns the changed .lnk paths."""
    environment = dict(os.environ, E7_OLD_EXE=str(old_exe), E7_NEW_EXE=str(new_exe))
    try:
        finished = run([_system_tool('WindowsPowerShell', 'v1.0', 'powershell.exe'), '-NoProfile', '-NonInteractive', '-ExecutionPolicy', 'Bypass',
                        '-Command', _RETARGET_SCRIPT], env=environment, capture_output=True, text=True,
                       timeout=60, creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
    except (OSError, subprocess.SubprocessError):
        return []
    return [line.strip() for line in (finished.stdout or '').splitlines() if line.strip().lower().endswith('.lnk')]


def write_handover(data_folder, *, from_version, from_folder, installed):
    """Record the switch for the new copy; returns the token passed to it in TOKEN_VARIABLE."""
    token = secrets.token_hex(16)
    record = dict(token=token, from_version=from_version, from_folder=str(from_folder),
                  to_folder=str(installed.folder), version=installed.version, created=time.time(), started=False)
    _write_json(Path(data_folder) / HANDOVER_FILE, record)
    return token


def read_handover(data_folder):
    try:
        record = json.loads((Path(data_folder) / HANDOVER_FILE).read_text(encoding='utf-8'))
    except (OSError, ValueError, RecursionError):
        return None
    return record if isinstance(record, dict) and isinstance(record.get('token'), str) else None


def acknowledge_handover(data_folder, token, project_folder):
    """In the new copy: confirm the start the old copy is waiting for. Returns the record or None."""
    if not token or data_folder is None:
        return None
    record = read_handover(data_folder)
    if record is None or not secrets.compare_digest(record['token'], token):
        return None
    try:
        if Path(record.get('to_folder', '')).resolve() != Path(project_folder).resolve():
            return None
    except (OSError, ValueError):
        return None
    record['started'] = True
    try:
        _write_json(Path(data_folder) / HANDOVER_FILE, record)
    except OSError:
        return None
    return record


def revoke_handover(data_folder, token):
    """In the old copy, giving up: remove the handover unless the new copy already took it.

    Returns True when revoked (the new copy can no longer acknowledge), False when it had started.
    """
    record = read_handover(data_folder)
    if record is None or not secrets.compare_digest(record['token'], token):
        return True
    if record.get('started') is True:
        return False
    try:
        (Path(data_folder) / HANDOVER_FILE).unlink()
    except FileNotFoundError:
        pass
    except OSError:
        return True  # the caller stops the new copy either way
    return True


def handover_started(data_folder, token):
    record = read_handover(data_folder)
    return bool(record and secrets.compare_digest(record['token'], token) and record.get('started') is True)


def is_pending_handover(data_folder, token, project_folder):
    """True when token names an unacknowledged update handover targeting project_folder."""
    if not token or data_folder is None:
        return False
    record = read_handover(data_folder)
    if record is None or record.get('started') is True or not secrets.compare_digest(record['token'], token):
        return False
    try:
        return Path(record.get('to_folder', '')).resolve() == Path(project_folder).resolve()
    except (OSError, ValueError):
        return False


def _write_json(path, record, attempts=20, pause=0.05):
    temp = path.with_name(f'{path.name}.{os.getpid()}.tmp')
    try:
        temp.write_text(json.dumps(record, indent=2), encoding='utf-8')
        for attempt in range(attempts):
            try:
                temp.replace(path)
                break
            except PermissionError:  # the other copy (or a scanner) has it open for a moment
                if attempt == attempts - 1:
                    raise
                time.sleep(pause)
    except OSError:
        temp.unlink(missing_ok=True)
        raise


def stop_process(process, *, run=subprocess.run):
    """Stop a copy this app started, with its children: a one-file exe runs as two processes."""
    pid = getattr(process, 'pid', None)
    if os.name == 'nt' and isinstance(pid, int):
        try:
            run([_system_tool('taskkill.exe'), '/T', '/F', '/PID', str(pid)], capture_output=True, timeout=30,
                creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
        except (OSError, subprocess.SubprocessError):
            pass
    try:
        process.terminate()
    except OSError:
        pass


def launch(installed, token, *, popen=subprocess.Popen, data_folder=None):
    """Start the new copy's exe with the handover token; returns the process."""
    environment = dict(os.environ, PYINSTALLER_RESET_ENVIRONMENT='1')
    environment[TOKEN_VARIABLE] = token
    if data_folder is not None:  # the caller passes it when the default would differ
        environment['E7_DATA_DIR'] = str(Path(data_folder).absolute())
    exe = Path(installed.folder) / EXE_NAME
    try:
        return popen([str(exe)], cwd=str(installed.folder), env=environment, close_fds=True)
    except OSError as error:
        raise UpdateError('start', error) from error
