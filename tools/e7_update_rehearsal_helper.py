"""Python half of tools/e7_update_rehearsal.ps1 (maintainer tool). Not part of the app.

  patch WORKTREE --repo OWNER/NAME --key FILE
      Point a throwaway build checkout at a test repository and a new throwaway
      signing key (written to FILE). The release key is never used or touched.
  package OLD_ZIP --version V --key FILE --out DIR
      Repack a built player zip as version V and sign it with the throwaway key.
"""
import argparse
import hashlib
import json
from pathlib import Path
import re
import secrets
import sys
import zipfile

REPOSITORY = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPOSITORY))

import e7_signature  # noqa: E402
import e7_update_install  # noqa: E402


def _swap_line(path, pattern, replacement):
    text = path.read_text(encoding='utf-8')
    new, count = re.subn(pattern, replacement, text, flags=re.MULTILINE)
    if count != 1:
        raise SystemExit(f'{path.name}: expected one line matching {pattern!r}, found {count}')
    return path, new


def patch(args):
    if not re.fullmatch(r'[A-Za-z0-9-]+/[A-Za-z0-9._-]+', args.repo):
        raise SystemExit(f'Not an OWNER/NAME repository: {args.repo}')
    if args.repo.lower() == 'nitrogensulfide/epic-seven-e7-secret-shop-refresh':
        raise SystemExit('Rehearsals use a separate test repository, never the real one.')
    tree = Path(args.worktree)
    key_file = Path(args.key)
    seed, key_id = secrets.token_bytes(32), secrets.token_bytes(e7_signature.KEY_ID_SIZE)
    public = e7_signature.encode_public_key(key_id, e7_signature.public_key(seed)).splitlines()[1]
    edits = [_swap_line(tree / 'e7_links.py', r"^REPOSITORY = '[^']*'$", f"REPOSITORY = 'https://github.com/{args.repo}'"),
             _swap_line(tree / 'e7_update_check.py', r"^API_URL = '[^']*'$",
                        f"API_URL = 'https://api.github.com/repos/{args.repo}/releases/latest'"),
             _swap_line(tree / 'e7_update_install.py', r"^PUBLIC_KEY = '[^']*'.*$",
                        f"PUBLIC_KEY = '{public}'  # rehearsal test key {key_id.hex().upper()}")]
    with open(key_file, 'x', encoding='utf-8') as stream:  # only once every edit is known to apply
        json.dump(dict(format='e7-rehearsal-test-key-1', seed=seed.hex(), key_id=key_id.hex(), public=public), stream)
    for path, text in edits:
        path.write_text(text, encoding='utf-8', newline='\n')
    print(f'Patched {tree} for {args.repo}; throwaway key {key_id.hex().upper()} in {key_file}')


def _load_key(path):
    record = json.loads(Path(path).read_text(encoding='utf-8'))
    if record.get('format') != 'e7-rehearsal-test-key-1':
        raise SystemExit(f'{path} is not a rehearsal test key.')
    return bytes.fromhex(record['seed']), bytes.fromhex(record['key_id']), record['public']


def package(args):
    seed, key_id, public = _load_key(args.key)
    version = args.version
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    target = out / e7_update_install.package_name(version)
    found = None
    with zipfile.ZipFile(args.old_zip) as source, zipfile.ZipFile(target, 'x', zipfile.ZIP_DEFLATED) as result:
        for member in source.infolist():
            data = source.read(member)
            if member.filename == 'VERSION':
                found = data.decode('utf-8-sig').strip()
                data = (version + '\n').encode('utf-8')
            result.writestr(member, data)
    if found is None:
        raise SystemExit(f'{args.old_zip} has no top-level VERSION.')
    data = target.read_bytes()
    text = e7_signature.make_signature(seed, key_id, hashlib.blake2b(data, digest_size=64).digest(),
                                       e7_update_install.trusted_comment(version),
                                       f'rehearsal signature for {target.name} (throwaway key)')
    e7_update_install.verify_package(data, text, version, public_key=public)
    signature = target.with_name(target.name + '.minisig')
    with open(signature, 'x', encoding='utf-8', newline='\n') as stream:
        stream.write(text)
    print(f'{found} -> {version}: {target}')
    print(f'Signed with the throwaway key: {signature}')


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    commands = parser.add_subparsers(dest='command', required=True)
    command = commands.add_parser('patch')
    command.add_argument('worktree')
    command.add_argument('--repo', required=True)
    command.add_argument('--key', required=True)
    command.set_defaults(run=patch)
    command = commands.add_parser('package')
    command.add_argument('old_zip')
    command.add_argument('--version', required=True)
    command.add_argument('--key', required=True)
    command.add_argument('--out', required=True)
    command.set_defaults(run=package)
    args = parser.parse_args(argv)
    args.run(args)
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
