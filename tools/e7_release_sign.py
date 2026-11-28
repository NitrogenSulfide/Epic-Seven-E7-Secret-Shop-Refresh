"""Release signing for one-click updates (maintainer tool; Windows).

  keygen                 make the release key (once). Prints the public key for e7_update_install.PUBLIC_KEY.
  export-backup --out F  write a password-protected copy of the key (keep it off this PC).
  import-backup F        restore the key from such a copy (new PC or Windows account).
  sign ZIP --version V   write ZIP.minisig; refuses unless the result checks against the app's built-in key.
  verify ZIP --version V check ZIP.minisig against the app's built-in key.

The secret key lives outside the repository, in %USERPROFILE%\\.e7-release-signing\\release.key,
encrypted with Windows DPAPI for the current Windows account: a copy of that file is useless on
another account or PC. Losing both the key and its backup means players update by hand once.
"""
import argparse
import base64
import ctypes
from ctypes import wintypes
import getpass
import hashlib
import hmac
import json
import os
from pathlib import Path
import secrets
import sys

REPOSITORY = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPOSITORY))

import e7_signature  # noqa: E402
import e7_update_install  # noqa: E402

DEFAULT_KEY = Path(os.environ.get('USERPROFILE') or Path.home()) / '.e7-release-signing' / 'release.key'
_SCRYPT = dict(n=2 ** 16, r=8, p=1, maxmem=256 * 1024 * 1024)


class _Blob(ctypes.Structure):
    _fields_ = [('cbData', wintypes.DWORD), ('pbData', ctypes.POINTER(ctypes.c_char))]


def _dpapi(data, protect):
    if os.name != 'nt':
        raise SystemExit('The release key is protected with Windows DPAPI; run this on Windows.')
    crypt32 = ctypes.WinDLL('crypt32', use_last_error=True)
    kernel32 = ctypes.WinDLL('kernel32', use_last_error=True)
    buffer = ctypes.create_string_buffer(data, len(data))
    source = _Blob(len(data), ctypes.cast(buffer, ctypes.POINTER(ctypes.c_char)))
    result = _Blob()
    function = crypt32.CryptProtectData if protect else crypt32.CryptUnprotectData
    function.argtypes = [ctypes.POINTER(_Blob), wintypes.LPCWSTR if protect else ctypes.c_void_p,
                         ctypes.POINTER(_Blob), ctypes.c_void_p, ctypes.c_void_p, wintypes.DWORD,
                         ctypes.POINTER(_Blob)]
    function.restype = wintypes.BOOL
    # 0x1 = CRYPTPROTECT_UI_FORBIDDEN
    if not function(ctypes.byref(source), 'E7 release key' if protect else None, None, None, None, 0x1,
                    ctypes.byref(result)):
        raise OSError(ctypes.get_last_error(), 'Windows DPAPI refused the key')
    try:
        return ctypes.string_at(result.pbData, result.cbData)
    finally:
        kernel32.LocalFree(result.pbData)


def _save_key(path, key_id, seed):
    path.parent.mkdir(parents=True, exist_ok=True)
    record = dict(format='e7-release-key-1', key_id=key_id.hex(),
                  public=e7_signature.encode_public_key(key_id, e7_signature.public_key(seed)),
                  dpapi_seed=base64.b64encode(_dpapi(seed, True)).decode('ascii'))
    with open(path, 'x', encoding='utf-8') as stream:  # never overwrite a key
        json.dump(record, stream, indent=2)


def load_key(path=DEFAULT_KEY):
    record = json.loads(Path(path).read_text(encoding='utf-8'))
    if record.get('format') != 'e7-release-key-1':
        raise SystemExit(f'{path} is not a release key file.')
    seed = _dpapi(base64.b64decode(record['dpapi_seed']), False)
    key_id = bytes.fromhex(record['key_id'])
    if len(seed) != 32 or len(key_id) != e7_signature.KEY_ID_SIZE:
        raise SystemExit(f'{path} is damaged.')
    return key_id, seed


def _public_line(key_id, seed):
    return e7_signature.encode_public_key(key_id, e7_signature.public_key(seed)).splitlines()[1]


def keygen(args):
    path = Path(args.key)
    if path.exists():
        raise SystemExit(f'{path} already exists; a new key would strand every installed copy.')
    key_id, seed = secrets.token_bytes(e7_signature.KEY_ID_SIZE), secrets.token_bytes(32)
    _save_key(path, key_id, seed)
    print(f'Key saved (DPAPI, this Windows account only): {path}')
    print(f'Key id: {key_id.hex().upper()}')
    print('Public key for e7_update_install.PUBLIC_KEY:')
    print(_public_line(key_id, seed))
    print('Next: run export-backup and keep the backup somewhere other than this PC.')


def _backup_keys(password, salt, params=None):
    settings = dict(_SCRYPT, **(params or {}))
    settings['maxmem'] = max(_SCRYPT['maxmem'], 128 * settings['n'] * settings['r'] * settings['p'] + (1 << 24))
    material = hashlib.scrypt(password.encode('utf-8'), salt=salt, dklen=64, **settings)
    return material[:32], material[32:]


def export_backup(args):
    key_id, seed = load_key(args.key)
    password = getpass.getpass('Backup password: ')
    if len(password) < 12:
        raise SystemExit('Use at least 12 characters.')
    if getpass.getpass('Repeat it: ') != password:
        raise SystemExit('The passwords differ.')
    salt = secrets.token_bytes(16)
    stream, mac_key = _backup_keys(password, salt)
    sealed = bytes(a ^ b for a, b in zip(seed, stream))
    tag = hmac.new(mac_key, key_id + sealed, hashlib.sha256).digest()
    record = dict(format='e7-release-key-backup-1', key_id=key_id.hex(), salt=salt.hex(), sealed=sealed.hex(),
                  tag=tag.hex(), scrypt=dict(n=_SCRYPT['n'], r=_SCRYPT['r'], p=_SCRYPT['p']),
                  public=_public_line(key_id, seed))
    with open(args.out, 'x', encoding='utf-8') as out:
        json.dump(record, out, indent=2)
    print(f'Backup written: {args.out}. Keep it and its password apart, and off this PC.')


def import_backup(args):
    record = json.loads(Path(args.backup).read_text(encoding='utf-8'))
    if record.get('format') != 'e7-release-key-backup-1':
        raise SystemExit('Not a release key backup.')
    stored = record.get('scrypt') or {}
    params = dict(n=stored.get('n'), r=stored.get('r'), p=stored.get('p'))
    if not all(isinstance(v, int) and v > 0 for v in params.values()) or params['n'] > 2 ** 20 or \
            params['r'] > 32 or params['p'] > 16:
        raise SystemExit('Damaged backup: bad scrypt settings.')
    key_id, sealed = bytes.fromhex(record['key_id']), bytes.fromhex(record['sealed'])
    if len(key_id) != e7_signature.KEY_ID_SIZE or len(sealed) != 32:
        raise SystemExit('Damaged backup.')
    password = getpass.getpass('Backup password: ')
    stream, mac_key = _backup_keys(password, bytes.fromhex(record['salt']), params)
    if not hmac.compare_digest(hmac.new(mac_key, key_id + sealed, hashlib.sha256).digest(),
                               bytes.fromhex(record['tag'])):
        raise SystemExit('Wrong password or damaged backup.')
    seed = bytes(a ^ b for a, b in zip(sealed, stream))
    if record.get('public') and _public_line(key_id, seed) != record['public']:
        raise SystemExit('Damaged backup: the key does not match its public key.')
    _save_key(Path(args.key), key_id, seed)
    print(f'Key restored: {args.key}')


def _check(package, version, signature_text):
    e7_update_install.verify_package(package, signature_text, version)


def sign(args):
    package = Path(args.zip)
    if package.name != e7_update_install.package_name(args.version):
        raise SystemExit(f'Expected {e7_update_install.package_name(args.version)}, got {package.name}.')
    key_id, seed = load_key(args.key)
    if not e7_update_install.PUBLIC_KEY or _public_line(key_id, seed) != e7_update_install.PUBLIC_KEY.strip().splitlines()[-1]:
        raise SystemExit('This key is not the one built into the app (e7_update_install.PUBLIC_KEY).')
    text = e7_signature.make_signature(seed, key_id, e7_signature.file_digest(package),
                                       e7_update_install.trusted_comment(args.version),
                                       f'signature for {package.name}')
    _check(package, args.version, text)
    target = package.with_name(package.name + '.minisig')
    if target.exists():
        raise SystemExit(f'{target} already exists; build into a new folder.')
    with open(target, 'x', encoding='utf-8', newline='\n') as out:
        out.write(text)
    print(f'Signed: {target}')


def verify(args):
    package = Path(args.zip)
    text = package.with_name(package.name + '.minisig').read_text(encoding='utf-8')
    _check(package, args.version, text)
    print(f'OK: {package.name} is signed for version {args.version}.')


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--key', default=str(DEFAULT_KEY), help='release key file (default: %(default)s)')
    commands = parser.add_subparsers(dest='command', required=True)
    commands.add_parser('keygen').set_defaults(run=keygen)
    backup = commands.add_parser('export-backup')
    backup.add_argument('--out', required=True)
    backup.set_defaults(run=export_backup)
    restore = commands.add_parser('import-backup')
    restore.add_argument('backup')
    restore.set_defaults(run=import_backup)
    for name, run in (('sign', sign), ('verify', verify)):
        command = commands.add_parser(name)
        command.add_argument('zip')
        command.add_argument('--version', required=True)
        command.set_defaults(run=run)
    args = parser.parse_args(argv)
    try:
        args.run(args)
    except e7_update_install.UpdateError as error:
        raise SystemExit(f'Signature check failed: {error}')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
