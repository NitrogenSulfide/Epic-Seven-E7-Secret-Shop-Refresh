# Rebuild the player GUI

The player EXE is compiled from `e7_shop_refresh_gui.py` and the adjacent modules
with PyInstaller. Python, Tk and Pillow are bundled; artwork remains beside the
EXE. It is different from the preserved legacy C# Python launcher.

From an extracted player folder on Windows, use Python 3.13 with Tk to create a
new private build environment. The pins are supplied with the engine source:

```powershell
py -3.13 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r runtime\engine-build-requirements.txt
.\.venv\Scripts\python.exe -m PyInstaller --clean --onefile --windowed --uac-admin --name "E7 Secret Shop Refresh" --icon (Resolve-Path e7_gui_assets\shopkeeper-v2.ico).Path --distpath rebuilt-gui --workpath rebuild-work --specpath rebuild-work .\e7_shop_refresh_gui.py
```

Use new output directories. Stage the rebuilt EXE in a separate copy of the
complete player folder, preserving artwork and its runtime. The EXE requires
administrator rights, so check it offline from an administrator PowerShell:

```powershell
& ".\rebuilt-gui\E7 Secret Shop Refresh.exe" --verify --engine-dir .\runtime --verification-report .\gui-verification.json
```

The check creates no GUI window or ADB connection. It verifies bundled image/Tcl
support and required artwork/runtime paths, plus the presence of built-in recognition.
Personal references can be absent on a fresh install; presence checks do not
establish live recognition accuracy. A rebuilt EXE has a different hash and
needs its own review. Engine build instructions are in [ENGINE.md](ENGINE.md).

The full source checkout has `build_release_assets.ps1`, `build_release.ps1`,
`build_engine_release.ps1` and fixture tests. These require a clean committed
checkout, PowerShell 7 (`pwsh`; Windows PowerShell 5.1 fails) and an explicit
private BuildPython environment. They build matching
GUI/engine components, then assemble the player ZIP and optional source archive
with checksums and private build manifests. No installed runtime or private
screenshots/settings are packaged.

## Signing releases for one-click updates

The app installs an update only when the release also carries
`E7ShopRefresh-<version>.zip.minisig`, a minisign-format Ed25519 signature that
checks against the public key built into `e7_update_install.PUBLIC_KEY`. The
signature's trusted comment names the version, so an older signed zip cannot be
passed off as a newer one.

The maintainer tool is `tools/e7_release_sign.py` (Windows):

- `keygen` makes the release key once and prints the public key. The secret key
  is kept DPAPI-protected for the current Windows account in
  `%USERPROFILE%\.e7-release-signing\release.key`, never in the repository.
- `export-backup --out FILE` writes a password-protected copy; keep it and the
  password apart and off the build PC. `import-backup FILE` restores it on a new
  PC or account. Without the key, players have to update by hand once to a
  release with a new built-in key.
- `sign ZIP --version V` / `verify ZIP --version V`.

`build_release_assets.ps1 -Sign` signs the player zip after packaging and lists
the `.minisig` in `SHA256SUMS.txt`; upload it to the release together with the
zip. A forked build should run `keygen` and put its own public key in
`e7_update_install.PUBLIC_KEY`.

Players update straight from their version to the latest release, skipping the
ones in between, so every release must keep accepting what any older one-click
version (0.2.9 on) hands it:

- the asset names `E7ShopRefresh-<v>.zip` and `.minisig`, the trusted comment,
  and the same release key (a new key strands older copies on a manual update);
- `update-handover.json` and `E7_UPDATE_TOKEN`: the new copy reads what the
  old one wrote; only add fields;
- the settings and history files in the per-user data folder.

Versions before 0.2.9 have no one-click update; those players download 0.2.9 or
later once by hand, and the import prompt brings their settings over.
Before changing any of this, rehearse with `tools/e7_update_rehearsal.ps1`.
