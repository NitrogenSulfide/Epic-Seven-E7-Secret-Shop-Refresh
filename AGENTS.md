# Purpose

Windows **E7 Secret Shop Refresh GUI** project (preserving Solunium's upstream source history + NitrogenSulfide / Blue Natto GUI and release work). Planned work and status live in `docs/BACKLOG.md` — check its Status table before proposing features and update it when items ship.

# Working Boundaries (Hard Rules)

- **Upstream & licensing:** preserve the GPL-3.0 licence, notices, authorship, Git history, and `docs/UPSTREAM-README.md`. **Never push to Solunium's upstream repository.**
- **Tier-1 git flow:** `origin/main` is the sole source of truth; local `main` mirrors on Orlando and Mint are read-only (`git pull --ff-only` only). Run `general/tools/git-preflight/preflight.py` before building, installing, or releasing; push Orlando branches and merge to `origin/main` before Mint runs final live installs. Orlando owns Windows GUI/soak/`.ps1` builds and Mint handles Linux Steam (`work/linux-steam` / `linux/*`).
- **Runtime data & live game safety:** installed engine binaries, emulator state, settings, and history are external — never commit personal INIs, device IDs, history, or logs. Never launch the real engine, ADB, calibration, or spend game currency without an explicit request (use fake engines/temp dirs in tests). Only manage processes owned by this GUI session; never kill unrelated game/emulator/ADB/launcher processes.
- **Asset provenance:** retain the owner-supplied icon (2026-10-03) and sound credits with origin/provenance records — never replace the icon automatically or claim third-party redistribution rights (GPL covers code, not third-party art/audio).
- **Local paths:** use ignored `.local-state/` (receipts), `scratch/` (experiments), and `dist/` (builds). Treat old `General/scripts` copies as recovery material only. Do not install software, retarget shortcuts, change the installed engine, push, or publish during ordinary source prep.
- **Desktop & visual QA:** coordinate foreground GUI checks; inspect screenshots for visual changes (otherwise mark visual validation incomplete).

# Review & Release Gates

- Follow global risk-tiered cross-family review (`Neon ↔ Codex`; non-builder reviews, 1 round per feature, skip docs/trivial/visual-only tweaks).
- **Release-candidate review:** record comparison-base commit, candidate commit, and exact package SHA-256s; list blockers with file/line/repro and incomplete checks separately. Reviewer never edits, deploys, merges, or publishes. Automated checks, review, live-game verification, and publication approval (naming the exact package and destination) are separate gates.

# Development Loop (2026-11-30)

- **Quick round:** run changed-file tests via `python tools/run_tests_parallel.py $(python tools/pick_tests.py main)` under `tools/run_tests_hidden_desktop.py` (~1–2 min) + screenshots for visual changes. GUI-only tweaks are tested from source; engine/elevation/packaging changes need a real build.
- **Pre-merge:** `python tools/premerge.py` (diff check, `compileall`, picked tests; `--full` runs all modules, matching `.github/workflows/tests.yml`).
- **Release candidate:** `python tools/run_tests_parallel.py -j 8` (~5 min), signed build, and required cross-family review.

# Local Artifact Retention

Keep current + 5 previous distinct full packages and compact receipts/SHA-256s for older ones (`docs/LOCAL-RETENTION.md` + `General/scripts/e7_release_retention.py`). Review exact deletion scope before pruning; never delete Git checkouts, recovery snapshots, shared fixtures, installed runtime data, or held versions.
