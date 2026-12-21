# E7 Secret Shop Refresh (Beta)

[![Latest Release](https://img.shields.io/github/v/release/NitrogenSulfide/Epic-Seven-E7-Secret-Shop-Refresh?label=release)](https://github.com/NitrogenSulfide/Epic-Seven-E7-Secret-Shop-Refresh/releases/latest)
![Platform](https://img.shields.io/badge/platform-Windows%2011%20%7C%20Linux%20(Proton%2FWine)-blue)
[![License: GPL-3.0](https://img.shields.io/badge/license-GPL--3.0-green)](LICENSE)
[![Support on Ko-fi](https://img.shields.io/badge/Ko--fi-Support%20Blue%20Natto-FF5E5B?logo=ko-fi&logoColor=white)](https://ko-fi.com/bluenatto)

Opens Epic Seven's Secret Shop, buys the currencies you choose (**Covenant Bookmarks**, **Mystic Medals**, and optional **Friendship Points**), and refreshes until your **Skystone** or **Gold** budget is reached. Runs in the **background** on **Steam** and **STOVE** (Windows 11 and Linux X11) so you can keep using your PC, with **Mouse** mode across Steam, STOVE, and emulators, and **ADB** mode for emulators. Windows comes as a standalone app; Linux runs from source.

[Download](#ez-mode--download-extract-start) · [Screenshots](#what-it-looks-like) · [Tested Clients](#tested-game-clients) · [Features](#features) · [Linux](#linux--steam-on-proton-stove-on-wine) · [Mouse & ADB](#mouse-and-adb) · [Updating](#updating)

Hi, I'm Blue Natto. This is a small, unofficial hobby project for fellow Epic Seven players, based on Solunium's GPL-3.0 engine. Feedback and bug reports are welcome!

> [!NOTE]
> **Beta — only tested on my own PCs.** Steam (Windows 11 and Linux X11), the STOVE client (Windows 11 and Linux X11), and Google Play Games Developer Emulator work for me, but other PCs, emulators, and display settings may hit edge cases I haven't seen. Start with a small Skystone budget, and if something breaks, click **Copy report** in the app (and optionally attach screenshots from **Open pictures**) when reporting on [GitHub Issues](https://github.com/NitrogenSulfide/Epic-Seven-E7-Secret-Shop-Refresh/issues) or Reddit.

## EZ Mode · download, extract, start

**[Download the Windows app — v0.3.1](https://github.com/NitrogenSulfide/Epic-Seven-E7-Secret-Shop-Refresh/releases/download/v0.3.1/E7ShopRefresh-0.3.1.zip)** · **[What's new in v0.3.1](https://github.com/NitrogenSulfide/Epic-Seven-E7-Secret-Shop-Refresh/releases/tag/v0.3.1)** · **[Detailed setup / troubleshooting](release/SETUP.md)**

> [!WARNING]
> **Ban risk:** This is unofficial automation. [Smilegate's terms](https://common.game.onstove.com/terms/index?gameType=MOBILE&langCode=en&termsType=1) prohibit unauthorized scripts and macros. Account penalties, including bans, are possible; use at your own risk.

1. Extract the **whole ZIP**, then open **E7 Secret Shop Refresh.exe**. Python is included.
   Windows 11 may show **Windows protected your PC**: click **More info**, then **Run anyway** (the app is not code-signed). Then choose **Yes** at the administrator prompt; it appears every time the app opens.

   <img src="docs/media/windows-smartscreen-1-more-info.png" alt="Windows protected your PC: click More info" width="360"> <img src="docs/media/windows-smartscreen-2-run-anyway.png" alt="Then click Run anyway" width="360">

2. Open Epic Seven (**English**) on the home screen or in the Secret Shop, with no popups open.
3. On **Steam or STOVE**, leave **Background** selected (or choose **Mouse** for direct pointer control). On an emulator or Google Play Games, use [Mouse or ADB](#mouse-and-adb) instead.
4. Pick which items to buy, set your **Skystone budget** (and optional **Gold budget**), check the **Stop key**, and press **Start Refresh**.

**To stop:** press the Stop key (default: backtick `` ` ``, below Esc) from any window, or click **Stop Session**.

### Tips for a smooth run

- **Two monitors work best:** game on one, everything else on the other.
- **One monitor:** leave the game open behind your other windows. Covering it is fine in Background mode, but **never minimize it** — a minimized game stops drawing and the run stops.
- **Keep your pointer off the game window** in Background mode (still or moving): the game cancels background clicks while the pointer rests on it, so the app pauses until you move it off, and stops after 10 seconds. Park it on the compact tracker bar, the taskbar, or another screen. With one fullscreen monitor, the compact bar is the place.
- Start from the home screen or the Secret Shop, with no Refresh or Buy dialog open.
- Don't resize the game, toggle fullscreen, or open a second Epic Seven window during a run.
- Keep the PC awake: don't let it sleep or lock during a run.
- Try a small budget first.

## What it looks like

The **v0.3.0** main window in dark theme (simulated Steam Background run). With a 150-Skystone and 1,000,000-Gold budget, it stops at the Gold limit (832,000 gold spent, 147 Skystones used) after 3 Covenant and 1 Mystic buys. Settings sit on the left and save automatically; the live session, activity log, and run history are on the right. A light theme is one click away.

<img src="docs/media/v0.3.0-main-window-dark.png" alt="v0.3.0 main window in dark theme showing a simulated Background run that stopped at the Gold limit: 147 of 150 Skystones and 832,000 gold spent, 3 Covenant and 1 Mystic buys" width="800">

While running (Background and ADB modes), the app can shrink to a small always-on-top compact tracker bar showing purchases, Skystones spent, estimated time left, status hints, and a Stop button:

<img src="docs/media/v0.3.0-compact-tracker.png" alt="v0.3.0 compact tracker bar during a simulated run showing 2 Covenant buys, 1 Mystic buy, 69 of 150 Skystones spent, and 3m 45s left" width="600">

The globe button in the header switches the app UI to **Brazilian Portuguese (PT-BR)** (Epic Seven itself still needs to be in English):

<img src="docs/media/v0.3.0-main-window-pt-br.png" alt="v0.3.0 main window in Brazilian Portuguese" width="800">

## Tested game clients

| Game client | Background | Mouse | ADB |
| --- | --- | --- | --- |
| Epic Seven on **Steam** (Windows 11) | Tested | Tested | Unavailable |
| Epic Seven on **Steam** (Linux, Proton) | Tested | Tested (X11) | Unavailable |
| Official **STOVE** client | Tested | Tested | Unavailable |
| **STOVE** on Linux (Proton/Wine) | Tested (GE-Proton) | Tested (X11) | Unavailable |
| Google Play Games on PC **Developer Emulator** | Unavailable | Tested | Tested |

Other clients and emulators have not been tested. **Epic Seven must be in English**, in landscape, at least 640 × 360. On Windows, non-English OS installations are supported as long as English or another Latin-script Windows OCR language pack is installed.

## Features

- **Background automation (Steam & STOVE):** sends clicks straight to the game window and reads frames directly on Windows 11 and Linux (X11), leaving your mouse free while other windows cover the game.
- **Mouse & ADB modes:** direct **Mouse** control works across Steam, STOVE (Windows 11 & Linux X11), and emulators; **ADB** drives emulators without taking over your pointer.
- **Skystone & Gold budgets:** set a **Skystone budget** and an optional **Gold budget** (stops before a purchase or refresh would exceed your cap), with live expected-buys/gold estimates and a remaining-time countdown.
- **Choose what to buy:** toggle **Covenant Bookmarks**, **Mystic Medals**, and optional **Friendship Points** (off by default) individually.
- **Strict verification before every click:** checks shop markers, item rows/stock (skipping already-bought items), and confirmation dialogs before clicking, recovers safely from ignored clicks or slow server dialogs, and stops on anything unexpected rather than guessing. See [regression coverage](docs/AUTOMATION-REGRESSIONS.md).
- **Human-paced controls & alerts:** randomized tap offsets, adjustable timing variation, configurable global **Stop key**, optional **Compact tracker**, independent **Start/Stop SFX** and voice callouts (**Say "Covenant!"** / **Say "Mystic!"**), plus a **needs-attention alert** (short sound and taskbar flash without stealing focus) if a session stops unexpectedly.
- **Everyday QoL:** auto-saving settings stored in your user data folder, remembered window size and position, single-instance guard (prevents opening a duplicate copy over an active session), light/dark themes (with dark Windows title bars), session history with **Export Excel**, **English & Brazilian Portuguese (PT-BR)** UI, one-click signed updates, in-app Quickstart, and one-click **Copy report** / **Open pictures** (plus a crash-report dialog) for bug reports.

## Background mode · Steam and STOVE

Clicks go straight to the game window and frames are read from the window itself, so your pointer never moves and other windows can cover the game. Both Steam and STOVE run Epic Seven as administrator on Windows, so the app opens as administrator too (Windows asks each time you launch it).

## Linux · Steam on Proton, STOVE on Wine

Both **Background** and **Mouse** modes work on Linux under **X11**. Wayland sessions are **experimental** for Steam/Proton when the game runs under **XWayland** (common on Hyprland/GNOME/KDE Wayland sessions): the GUI can run, but the global Stop key may only be detected while an X/XWayland window has focus. Use the **Stop** button in the app as the reliable fallback.

- **Steam (Proton):** Background mode is tested on X11 (Linux Mint 22, Cinnamon, Proton Experimental). On Wayland, Steam/Proton games usually run as XWayland windows and may work with the same Background/X11 path (requires `DISPLAY`/XWayland and the `e7_wine_input.exe` helper built with MinGW).
- **STOVE (Proton/Wine):** Background and Mouse modes are tested with GE-Proton run outside Steam on X11 (Lutris, Bottles, and Steam non-Steam-game setups should work too). Flatpak installs of Bottles or Lutris aren't supported for Background mode because the sandbox hides the game's Wine session. If you try another setup, please report how it went.

```bash
git clone https://github.com/NitrogenSulfide/Epic-Seven-E7-Secret-Shop-Refresh.git
cd Epic-Seven-E7-Secret-Shop-Refresh
./e7-shop-refresh-linux.sh setup    # prints a sudo apt/dnf/pacman command if packages are missing
./e7-shop-refresh-linux.sh          # start the app
./e7-shop-refresh-linux.sh menu     # optional: add it to your app menu (menu-remove undoes it)
```

On Debian, Ubuntu, or Mint the packages are:
`sudo apt install python3-venv python3-tk tesseract-ocr gcc-mingw-w64-x86-64`.
Python packages go into `.venv` inside the folder; nothing is installed system-wide.

## Mouse and ADB

**Mouse** moves your real pointer, so leave the PC alone during a run and keep the game uncovered. It works on **Steam**, **STOVE** (Windows 11 and Linux X11), and emulators: pick **Control mode → Mouse**, then choose the game window.

**ADB** runs through an emulator and leaves your pointer free:

1. Enable and authorize ADB debugging in your emulator.
2. Pick **Control mode → ADB** and select the device (Google's Developer Emulator is **localhost:6520**). Use **Scan** if it isn't listed; BlueStacks 5 players show up by name when ADB is enabled.
3. Press **Start Refresh**.

See the [setup guide](release/SETUP.md) if the device isn't detected. BlueStacks hasn't been live-tested yet.

## Updating

**From v0.2.9 onward (Windows):** the app checks GitHub for a newer release a few seconds after start (0.2.9 and 0.2.10: at most once a day; from 0.2.11: at most every few hours, also while it stays open). When one is available, an **Update · v…** button appears in the window header. Click it and choose **Update now**:

- Downloads the release from GitHub and verifies its signature (unsigned or invalid downloads are never installed).
- Unpacks into a new `E7 Secret Shop Refresh <version>` folder beside your current one, updates your Desktop/Start-menu shortcuts, and restarts into it.
- Your settings and history carry over automatically — they live in `%LOCALAPPDATA%\E7 Secret Shop Refresh` on Windows (`~/.local/share/e7-shop-refresh` on Linux; set `E7_DATA_DIR` to override).
- Your previous folder stays untouched so you can roll back by opening its `E7 Secret Shop Refresh.exe`; delete it whenever you're done with it.
- Updates never start during a running session. Turn the checks off in **About & Credits** (**Check for new versions**; 0.2.10 and older say "on startup"), or set `E7_NO_UPDATE_CHECK=1`.

**From a source checkout (including Linux):** the update dialog gives you `git pull --ff-only` to copy and run in the repo folder.

<details>
<summary>Upgrading from v0.2.8 or older</summary>

- **From v0.2.8:** download v0.3.1 manually once and extract it into a fresh folder. Your settings and history are already in your user data folder and carry over automatically; future releases use the **Update · v…** button.
- **From v0.2.7 or older:** download and extract v0.3.1 into a fresh folder. On first start, the app looks next to the new folder, on the Desktop, and in Downloads, and offers to import your old settings and history (or lets you pick the old folder or start fresh). The old folder is only read, never modified, and a backup is saved under `legacy-backup`. You can also import later via **Settings › Advanced › Import settings from an older version…**, or manually copy `ADBconfig.ini`, `ShopRefreshGUI.ini`, and `ShopRefreshHistory` from the old `runtime` folder into the new one before first launch.

</details>

## Source, credits & support

**E7Source-0.3.1.zip** on the release page has the full source and rebuild steps. See [build instructions](release/BUILDING.md) and [engine notes](ENGINE.md).

<p>
  <a href="https://github.com/NitrogenSulfide" title="NitrogenSulfide (Blue Natto) — GUI &amp; enhancements"><img src="https://avatars.githubusercontent.com/u/213350725?s=96&amp;v=4" width="48" height="48" alt="NitrogenSulfide"></a>
  <a href="https://github.com/Solunium" title="Solunium — Original engine"><img src="https://avatars.githubusercontent.com/u/142377983?s=96&amp;v=4" width="48" height="48" alt="Solunium"></a>
  <a href="https://github.com/Fish7w7" title="Gabriel (@Fish7w7) — Gold spending limit, PT-BR localization, updater idea"><img src="https://avatars.githubusercontent.com/u/58750235?s=96&amp;v=4" width="48" height="48" alt="Fish7w7"></a>
</p>

- **Original engine:** [Solunium](https://github.com/Solunium) — GNU GPL-3.0.
- **GUI & enhancements:** [NitrogenSulfide](https://github.com/NitrogenSulfide) (Blue Natto).
- **Contributors:** Gold spending limit, Brazilian Portuguese (PT-BR) localization, and the updater idea by Gabriel ([@Fish7w7](https://github.com/Fish7w7)).
- **Licences:** Software is GPL-3.0; see [LICENSE](LICENSE), [CREDITS.txt](CREDITS.txt), and [upstream notices](UPSTREAM.md). Third-party artwork and audio keep their own rights. This is an independent community tool, not endorsed by Smilegate.

If this tool saves you from endless Secret Shop clicking and you'd like to say thanks, you can **[buy me a coffee on Ko-fi](https://ko-fi.com/bluenatto)** — completely optional!
