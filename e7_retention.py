"""Tidy old diagnostics beside the engine: session logs and mouse-failure pictures.

Only items this app itself names are touched: `<ns>-<32 hex>.log` files in the
session-log folders, and `mouse-failures/<32 hex>/` folders that hold nothing but
.png/.json files. Links, junctions, unexpected names and anything else are left
alone. The newest KEEP_NEWEST items of each folder are always kept, whatever
their age; older ones go once they pass KEEP_DAYS. Age is the only rule, so
nothing recent is ever removed, however many items there are.
"""
from __future__ import annotations

import os
from pathlib import Path
import re
import stat
import time

LOG_FOLDERS = ('mouse-session-logs', 'background-session-logs', 'input-session-logs')
FAILURE_FOLDER = 'mouse-failures'
KEEP_DAYS = 30
KEEP_NEWEST = 20
_LOG_NAME = re.compile(r'[0-9]+-[0-9a-f]{32}[.]log')  # matched with fullmatch
_FAILURE_NAME = re.compile(r'[0-9a-f]{32}')
_FAILURE_FILE = re.compile(r'[A-Za-z0-9_.-]+[.](png|json)')
_REPARSE = getattr(stat, 'FILE_ATTRIBUTE_REPARSE_POINT', 0x400)


def _is_link(info):
    return stat.S_ISLNK(info.st_mode) or bool(getattr(info, 'st_file_attributes', 0) & _REPARSE)


def _plain_folder(path):
    """(device, inode) of a real folder, or None for a link, junction, file or nothing."""
    try:
        info = os.lstat(path)
    except OSError:
        return None
    return (info.st_dev, info.st_ino) if stat.S_ISDIR(info.st_mode) and not _is_link(info) else None


def _log_items(folder):
    items = []
    with os.scandir(folder) as entries:
        for entry in entries:
            if not _LOG_NAME.fullmatch(entry.name):
                continue
            try:
                info = entry.stat(follow_symlinks=False)
            except OSError:
                continue  # one unreadable entry never stops the rest
            if stat.S_ISREG(info.st_mode) and not _is_link(info):
                items.append((info.st_mtime, Path(entry.path), ()))
    return items


def _failure_item(entry):
    """(newest mtime, folder, files) for a plain failure folder of pictures/json, else None."""
    info = entry.stat(follow_symlinks=False)
    if not stat.S_ISDIR(info.st_mode) or _is_link(info):
        return None
    files, newest = [], info.st_mtime
    with os.scandir(entry.path) as inner:
        for child in inner:
            child_info = child.stat(follow_symlinks=False)
            if (not _FAILURE_FILE.fullmatch(child.name) or not stat.S_ISREG(child_info.st_mode)
                    or _is_link(child_info)):
                return None
            files.append(Path(child.path))
            newest = max(newest, child_info.st_mtime)
    return newest, Path(entry.path), tuple(files)


def _failure_items(folder):
    items = []
    with os.scandir(folder) as entries:
        for entry in entries:
            if not _FAILURE_NAME.fullmatch(entry.name):
                continue
            try:
                item = _failure_item(entry)
            except OSError:
                continue  # one unreadable folder never stops the rest
            if item is not None:
                items.append(item)
    return items


def _same_plain(path, identity):
    """Re-check just before deleting: still the plain item that was collected, not a link swapped in."""
    try:
        info = os.lstat(path)
    except OSError:
        return False
    return not _is_link(info) and (info.st_dev, info.st_ino) == identity


def _remove(path, files, parent):
    if not _same_plain(parent[0], parent[1]):
        raise OSError(f'{parent[0]} changed during cleanup; skipped')
    if not files and path.suffix == '.log':
        path.unlink()
        return
    identity = os.lstat(path)
    if _is_link(identity):
        raise OSError(f'{path.name} became a link; skipped')
    for file in files:
        if not _same_plain(path, (identity.st_dev, identity.st_ino)):
            raise OSError(f'{path.name} changed during cleanup; skipped')
        file.unlink()
    path.rmdir()


def tidy_diagnostics(app_dir, *, protect=(), now=None, keep_days=KEEP_DAYS, keep_newest=KEEP_NEWEST):
    """Delete old diagnostics under app_dir. Returns (items removed, list of error texts)."""
    now = time.time() if now is None else now
    cutoff = now - keep_days * 86400
    protected = set()
    for path in protect:
        if path:
            try:
                protected.add(os.path.normcase(os.path.abspath(path)))
            except (OSError, TypeError, ValueError):
                pass
    removed, errors = 0, []
    folders = [(name, _log_items) for name in LOG_FOLDERS] + [(FAILURE_FOLDER, _failure_items)]
    for name, collect in folders:
        folder = Path(app_dir) / name
        identity = _plain_folder(folder)
        if identity is None:
            continue
        try:
            items = sorted(collect(folder), key=lambda item: item[0], reverse=True)
        except OSError as error:
            errors.append(f'{name}: {error}')
            continue
        for index, (modified, path, files) in enumerate(items):
            if index < keep_newest or modified >= cutoff:
                continue
            if os.path.normcase(os.path.abspath(path)) in protected:
                continue
            try:
                _remove(path, files, (folder, identity))
                removed += 1
            except OSError as error:
                errors.append(f'{name}/{path.name}: {error}')
    return removed, errors
