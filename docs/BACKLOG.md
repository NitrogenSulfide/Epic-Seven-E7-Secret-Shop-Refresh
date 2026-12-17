# Backlog

Surveyed 2026-11-29 at v0.2.11 (`afe66d3`). Backlog only: nothing here is scheduled.

## Status (keep this up to date)

Last updated 2026-12-17, prepared for **v0.3.1** (`main`, pending fresh RC build). When an item ships, move it here
with the version; leave its row below for the original reasoning.

| Item | State | Where |
|---|---|---|
| L1 measure render cost | Done | Measured in 0.3 work: a resize step took 0.85–1.8 s with 5–6 renders; now one render of about 0.2 s after the size settles. Tk's own baseline is about 0.2 s per step |
| L2 skip idle-rescan restyle | Done, 0.3.0 | `_home_ui_state` check skips the restyle when nothing changed |
| L3 render once after resize settles | Done, 0.3.0 | `Scenery` trailing debounce: 90 ms settle, 400 ms max wait (`e7_appearance.py`) |
| L4 corner sprites | Partly, 0.3.0 | Antialiased corner quadrants are cached; slices are still keyed by window size |
| L5 fixed-size backdrop | Partly, 0.3.0 | Backdrop pinned at screen size, grows in quarter-screen steps, never shrinks; slices are still re-cropped per size |
| F1 Needs-attention alert | Done, 0.3.0 | `attention.wav` + taskbar flash without focus (`e7_window_state.py`) |
| F2 remember window size/position | Done, 0.3.1 (pending RC) | 0.3.0: main window (`fit_geometry`). 0.3.1: the compact bar keeps its own spot (`compact_position`, clamped to connected monitors, saved only after a real move); the main window now also returns to its own spot after a session (it used to reopen where the bar was) |
| F4 crash handler | Done, 0.3.0 | `e7_crash.py` (max 3 logs per open dialog) |
| F5 single instance | Done, 0.3.0 | `e7_single_instance.py`; update handover steps aside if a hand-opened copy holds the lock |
| F6 plain background | Done, 0.3.1 (pending RC); drag test: no difference | Advanced > Plain background, off by default (`Scenery.set_enabled`). User test 2026-11-30 (build 4fb73bf): moving the window lags the same with it on, so the fake transparency is not the cost and L6 will not fix move lag; the lag is Tk/window moving itself |
| F7 follow Windows theme | Done, 0.3.1 (pending RC) | Header System / Light / Dark morphing icon switch, System by default (`[GUI] theme`; old `dark_mode`/`follow_system_theme` migrated and still written; Windows polled every 5 s) |
| F14 diagnostics retention | Done, 0.3.1 (pending RC) | Startup only: session logs and `mouse-failures/` older than 30 days go, the newest 20 of each kind always stay (`e7_retention.py`); Diagnostics checkbox to turn it off |
| Import settings button hidden | Fixed, 0.3.1 (pending RC) | The budget estimate box covered it (Advanced grid row clash) |
| F8 History polish | Done, 0.3.1 (pending RC) | Local-time Started column, sortable headings (▲/▼), 500 rows shown (was 25), Delete selected rows (archived first, CSV kept in UTC) |
| F12 pause timeout | Done, 0.3.1 (pending RC) | Advanced > Pause timeout, 5–99 s (default 10; only 2 digits can be typed); passed as `--pause-limit` only to engines that report `pause limit v1` |
| F9 Test recognition | Done, 0.3.1 (pending RC) | Diagnostics > Test recognition: a Background `--dry-run` session (navigates and recognizes, never Buys or Refreshes, not recorded in History); "Dry run complete" shows as Finished. Disabled in Mouse/ADB with a tooltip |
| Linux STOVE Background | Done, 0.3.1 (pending RC); dry run passed 2026-12-07 (GE-Proton10-34 outside Steam, X11, 3840x2016) | `e7_background.py` finds EpicSeven.exe under Wine/Lutris/Bottles/non-Steam Proton (Steam path first, refuses dual clients); X window by `epicseven.exe`, `steam_app_*`, or `steam_proton` class; Flatpak sandboxes refused with a clear message. Requested by a Reddit user (X11) |
| F3 keep PC awake | On hold (user, 2026-11-29) | |
| L6, L7, F10–F42 (except those above) | Open | See the user's picks below |

### Next release: the user's picks (2026-11-29)

Approved to build, in this order of size:
- **F2 rest:** remember the compact bar's own position (clamped to connected monitors).
- **F6:** solid background / reduced visuals setting, **off by default**. It also serves as
  the drag-lag experiment: if moving the window is smooth with it on, the fake transparency
  is the cost and L6 is the real fix; if not, the lag is Tk itself.
- **F7:** follow the Windows light/dark theme.
- **F8:** History table polish.
- **F12:** configurable pause timeout.
- **F14:** log and failure-picture retention.

**F9** (Test recognition button): approved 2026-11-29, Background only (S).
On hold: F3, F15 and everything else not listed above.

**First pass tested 2026-11-30** (Desktop build 4fb73bf): F2, F7, F8, F12, F9 (button state and a
real Background dry run) passed; F14 not testable yet; F6 made no difference to move lag.
Second pass (Neon builds, Claude reviews, Codex sanity-checks), from that test:
- **F7 → one theme control:** replace the "Follow the Windows light/dark setting" checkbox with the
  top-right theme button as a 3-way System / Light / Dark control, System by default.
- **Import settings dialog is confusing:** since 0.2.8 all copies share one settings folder
  (`%LOCALAPPDATA%\E7 Secret Shop Refresh`, `e7_user_data.py`), so a newer copy's folder has nothing to import (it showed "No settings or history were
  found in …(smooth 7ee6e07)" stacked over the first dialog). Make it clear when there is nothing
  to import, or show the button only when it can help.
- **F12 pause timeout input:** the box accepts any number of digits; limit what can be typed.

Second pass done 2026-11-30 (merged f530578; Neon build, Claude + Codex review): 3-way theme
switch; import dialog explains the shared folder up front and shows problems inline (no stacked
messageboxes; 0.2.8+ copies detected); pause box digits only, max 99. User passed it.
Theme control then became one morphing icon button (System = half-filled circle, Light = sun,
Dark = moon; ~200 ms morph), merged 9393d2a. User test pending.

Known, pre-existing (also on acd7668): test_e7_shop_refresh_layout reports "history viewport too
short" at 1920x1080 @ 200%. It is a script-style check that `unittest discover` never ran;
tools/run_tests_parallel.py runs it as a script now.

User feedback on lag after 0.3.0: the smearing and artifacts are gone, but moving the window,
slow or fast, still lags noticeably. A pure move already skips `Scenery.render`, so L4/L5
(resize cost) will not fix it; see F6 above.

Sources:
- An independent repo survey by Neon, with file:line evidence for every item:
  [neon-feature-survey.md](neon-feature-survey.md).
- A separate pass by Claude.
- A comparison with 12 other Epic Seven shop-refresh tools on GitHub (READMEs read, nothing run).
  Among them: Solunium upstream, asunakiyo/ShopRefresh, Allan-Tecchio Mouse-Free,
  jasoncheung22, day2232, senkkou E7AutoBuy, Blightningstar and Haolinc.
- Repo issues, CHANGELOG notes and open follow-ups.

Effort: **S** = under a day, **M** = 1–3 days, **L** = about a week, **XL** = more than a week.
The "Seen in" column names competitors that already have the feature. A dash means none
does, which may make it a differentiator. **verify** means demand or OS behaviour needs a
check before the work starts.

## 1. Improvement: window drag/resize lag

**Symptom:** dragging or resizing the window drags or smears the background for half a
second or more.

### Resize: cause found in code (timing not yet measured)

The window fakes transparency. Each "see-through" panel and label is a ttk widget showing
its own slice of the background picture (`Scenery`, `e7_appearance.py:169`). On every size
change (`<Configure>` on the root, `e7_appearance.py:233`, throttled to 35 ms at `:272`),
the main thread does all of this:

1. Re-fits the whole HD background to the new window size and uploads a new full-window
   image (`e7_appearance.py:285-290`).
2. For every see-through widget (`:302-337`): crops a slice, composites it and, for the
   sidebar and dashboard cards and the five metric tiles, draws 3× supersampled rounded
   masks and downsizes them with LANCZOS (`_rounded`, `:248-258`). At 200% scaling the
   dashboard card is roughly 2000×1400 px, so each mask is 6000×4200.
3. Creates a temporary PhotoImage, copies the pixels and re-applies the ttk style to
   request a repaint (`:330-336`; the image elements have zero layout minimums, so this
   is a repaint, not a relayout).
4. Every widget's cache key includes the window size (`:310`), so all slices are rebuilt
   even when a widget did not move. That is correct today: the backdrop is re-fitted on
   every size change, so the pixels behind an unmoved widget change too.
5. The dashboard relayout (`e7_shop_refresh_gui.py:1359-1423`) and the settings-canvas
   redraw hack (`:706`, also called inside `render`) run alongside. Their child
   `<Configure>` events schedule further renders.

Likely effect, pending L1's measurements: `schedule()` merges requests into one pending
job (`:270-272`). A slow render therefore delays the next frame rather than queueing
many. Between frames, the slices still show the old size's background while the window
has already changed size. That mismatch is the most likely source of the "background
moving along with the window".
CHANGELOG already notes: "High-resolution resizing/theme repaint can still lag."

### Drag (move only): not proven yet

- A pure move is already skipped: same size means no render (`e7_appearance.py:268`).
- Mixed DPI is ruled out because both monitors run at 200%, although the process is only
  system-DPI-aware (`e7_shop_refresh_gui.py:3770`).
- Remaining suspects:
  - The 10-second idle rescan (`_rescan_idle_devices`, `e7_shop_refresh_gui.py:2381`)
    restyles ttk and re-runs the layout even when nothing changed. That can hitch the
    window mid-drag. It would show as an intermittent stutter rather than one on every drag.
  - Aero Snap and edge docking turn a drag into a resize, which runs the full path above.
  - Tk's native painting: Tk 8.6 on Windows moves windows with `MoveWindow(..., TRUE)`
    (`tkWinWm.c`), which repaints outside `Scenery.render`. A full-window image label
    sits behind many child windows. Suspected by Codex, not reproduced.
- **First step:** add an opt-in trace (`E7GUI_TRACE_PAINT=1`) that logs `Scenery.render`
  calls, their duration, `<Configure>` counts with the widget that sent each, and
  event-loop gaps (an `after` heartbeat), so native paint stalls show up too. Then compare three cases on the LG: a
  plain move, a snap, and the app with Scenery off.

### Fix plan (easiest first)

| # | Change | Effort | Expected effect |
|--:|---|:-:|---|
| L1 | Instrument render time and calls (above) and measure in the frozen build, which has Pillow | S | Turns suspects into numbers; gate for the rest |
| L2 | Skip the idle-rescan restyle and relayout when the game window did not change | S | Removes the periodic hitch |
| L3 | During a live resize, only stretch the backdrop. Rebuild the slices once the size has settled (Windows `WM_ENTERSIZEMOVE`/`WM_EXITSIZEMOVE` hook, or about 150 ms idle) and show solid panel colours meanwhile | M | Resize feels native; no mismatched slices |
| L4 | Cache rounded-card art as 9-slice corner sprites per radius and theme. Only after L5 (fixed backdrop), key each slice by its own rectangle instead of the window size | M | Removes the biggest per-render cost (size to be measured in L1) |
| L5 | Render the backdrop once at monitor work-area size and crop it, anchored, instead of rescaling | M | No image scaling on resize at all |
| L6 | Long term: redesign without fake transparency (solid cards over one backdrop). The quick opt-out toggle is F6 | L | Resize becomes plain Tk geometry, like a standard app |
| L7 | Per-Monitor-v2 DPI with `WM_DPICHANGED` rescaling | L | Only matters for mixed-DPI setups (not this user's) |

Review tier when built: routine (ordinary GUI code); the real gate is an on-screen check
on the LG monitor.

## 2. Missing features, easiest to hardest

| # | Feature | What | Effort | Seen in | Notes / risk |
|--:|---|---|:-:|---|---|
| F1 | Alert on "Needs attention" | Sound plus a taskbar flash when a run stops on an error; today it is silent (`e7_shop_refresh_gui.py:3237-3257`) | S | – | Flash without stealing focus |
| F2 | Remember window size and position | Restore size, position and maximised state, plus the compact bar position (the main window always opens centred, `:757-766`; the compact bar reuses the main window's position, `e7_tracker.py:100-118`) | S | – | Clamp to connected monitors |
| F3 | Keep PC awake during runs | `SetThreadExecutionState` while a session runs (README only asks users to do this). Stops idle sleep and display-off; does not stop a locking screen saver | S | – | verify whether Background capture needs the display on; screen lock stays a known limit |
| F4 | Crash handler | `sys.excepthook`, thread and Tk callback hooks, then an anonymised crash log and copy dialog (the windowed EXE has no stderr) | S | asunakiyo | Reuse `e7_report.anonymize` |
| F5 | Single-instance guard | Named mutex; focus the existing window. Two copies can race on the INI, history and the game | S | – | Allow the language, UAC and update restarts |
| F6 | Solid background / reduced visuals | Setting to turn the Scenery artwork off; also a lag workaround | S | asunakiyo (reduce motion) | Restore styles live |
| F7 | Follow Windows theme | Light/dark from `AppsUseLightTheme` (today always light first) | S | – | Elevated HKCU caveat |
| F8 | History table polish | Local time, sortable columns, show more than 25 rows, delete one row | S | – | Keep UTC in the CSV |
| F9 | "Test recognition" (dry run) button | Expose the engine's existing no-spend `--dry-run` (internals `e7_background_refresh.py:17-27`, CLI flag `:92`) | S | upstream (friendship test) | Background only for S; Mouse and ADB make it M |
| F10 | Keyboard shortcuts | F5 Scan, Ctrl+C on History and Activity rows; clamp tooltips on screen | S | – | Avoid the stop-key capture |
| F11 | Use remaining budget | After an early stop, one click pre-fills the unspent Skystones | S | – | Never auto-start |
| F12 | Configurable pause timeout | Replace the hard-coded 10 s auto-stop on pointer or cover pauses | S | asunakiyo (pause/resume) | Cap 5–120 s |
| F13 | Settings backup/restore + "Open data folder" | Portable archive of settings and history; CSV export alongside .xlsx | S | asunakiyo | Validate imports |
| F14 | Log and failure-picture retention | Prune old session logs and `mouse-failures/` by age or count | S | – | Never touch the newest or active run |
| F15 | Taskbar progress | `ITaskbarList3` progress and pause/error colours while minimised | S | – | Small ctypes COM wrapper |
| F16 | F-keys and key combos for Stop | `e7_stop_key.py` already supports them; GUI and protocol reject them (`e7_shop_refresh_gui.py:180-201`) | M | – | Keep F12 excluded; X11 test |
| F17 | Unlimited budget mode | Explicit "run until stopped or gold limit" toggle (upstream had a blank budget). Engine divides by budget (`E7ADBShopRefresh.py:375`) and so do progress and ETA (`e7_shop_refresh_gui.py:3091`) | M | upstream, Blightningstar | Guard against accidental drain |
| F18 | Lifetime stats and luck vs official rates | Totals, Skystones per Covenant/Mystic vs expected, streaks, records, simple charts (rates exist only for the estimate, `:132`) | M | asunakiyo, Blightningstar (%) | Exclude Debug runs |
| F19 | Session summary card | Copy or save the end-of-run summary as an image | M | asunakiyo, senkkou, Blightningstar | – |
| F20 | Pause/Resume button + hotkey | User pause without ending the session | M | asunakiyo (auto) | Pause only at safe boundaries |
| F21 | Target-buy and time stop conditions | Stop after N Covenant/Mystic buys or M minutes | M | Blightningstar, senkkou (count) | Engine protocol fields |
| F22 | Volume slider, Friendship callout, custom sounds | `winsound` has no volume; scale the PCM | M | asunakiyo (chime) | Asset credits |
| F23 | Tray icon + Windows toast notifications | Minimise to tray with live stats; toast on finish or error | M | – | Elevated-session caveats |
| F24 | Clear stops on out-of-gold, out-of-Skystone and connection-lost dialogs | Recognise them explicitly instead of a generic timeout (`e7_mouse_confirmation.py:268`) | M | Blightningstar (resources) | Needs real frames in the corpus |
| F25 | ADB discovery beyond BlueStacks | MuMu, LDPlayer, Nox by name and port | M | senkkou, Haolinc, day2232 (MuMu) | Live-test each emulator |
| F26 | Finish localising engine messages | Stop and error reasons and validation text still in English | M | jasoncheung22 (zh/en) | Keep reports in English |
| F27 | Compact bar in Mouse mode on a second monitor | Allowed when the bar cannot overlap the game | M | asunakiyo (overlay) | Overlap pauses Mouse mode |
| F28 | Discord / webhook on finish | Opt-in HTTPS post of the run summary | M | – (no tool has it) | Opt-in, no paths or logs |
| F29 | Background mode: pick one of several game windows + named profiles | Discovery rejects a second game (`e7_background.py:404-405`) and launch passes no target (`e7_shop_refresh_gui.py:2799-2805`). Needs discovery, capture selection, target propagation and the HWND passed to the Wine helper; presets per account or client. Mouse mode already lets you pick a window | M | – | Re-verify HWND and PID |
| F30 | More UI languages | Beyond en and pt_BR (zh, ko, ja, es…) via the existing i18n | M | jasoncheung22, day2232 | Needs translators |
| F31 | First-run tour | Short guided overlay of setup, budget and Start | M | asunakiyo | – |
| F32 | Scheduled start | Start at a set time or after the daily reset | M | – (no tool has it) | PC awake (F3); unattended-spend risk |
| F33 | ADB mode on Linux | Linux `adb` for emulators, Waydroid or a phone | M | Haolinc (phone) | verify demand |
| F34 | Read gold and Skystones from the screen | OCR the balances; stop at a floor instead of a typed cap | L | asunakiyo, Blightningstar | Recognition corpus needed |
| F35 | Auto-recover after server reset or disconnect | Re-navigate to the shop after the reset or reconnect screen, within limits | L | jasoncheung22 (to-do), Reddit tool (detect only) | Builds on F24; spend safety |
| F36 | Per-Monitor-v2 DPI | Same as L7 | L | asunakiyo (any scale) | Rebuild fonts, icons, styles |
| F37 | Lv.85 red-gear detection (pause and alert) | Alert, don't auto-buy | L | – | False positives |
| F38 | Ultrawide (>2:1) game windows | 21:9 and 32:9 clients | L | – | Needs real screenshots |
| F39 | Accessibility pass | Text-size setting, high contrast, screen-reader check | L | asunakiyo (reduce motion) | verify Narrator with Tk |
| F40 | Wayland on Linux | Portal ScreenCast + GlobalShortcuts | XL | – | Desktop-dependent |
| F41 | Non-English game client | Templates and OCR per game language | XL | – | Large recognition surface |
| F42 | Code signing / less SmartScreen and UAC friction | Authenticode; UIAccess exploration | XL | purpxd (installer) | Cert cost; UIPI limits |

### Considered and dropped (already present)

Autosave, dark mode with dark title bars, the signed one-click updater, the gold cap, item
toggles, the global stop key, the compact always-on-top bar, ETA and budget estimate,
history with Excel export, Copy report, randomised click offsets, the pointer-pause guard,
pt_BR, and the job-object process cleanup. Citations are in
[neon-feature-survey.md](neon-feature-survey.md#considered-and-rejected-already-present).

### Quick-win bundle

F1, F2, F3, F4, F5 and L1–L2 are all S and touch separate code. Together they would make one
"polish" release that makes the app feel like a standard, well-behaved app.
