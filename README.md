# E7 Secret Shop Refresh (Beta)

Opens Epic Seven's Secret Shop, buys Covenant Bookmarks and Mystic Medals, and
refreshes until your Skystone budget runs out. Works with **Steam** (Windows 11 and
Linux) and **STOVE** in the background, so you can keep using your PC. Windows app;
Linux runs from source.

Hi, I'm Blue Natto. This is a small, unofficial hobby project for fellow Epic Seven
players, based on Solunium's GPL-3.0 engine. Feedback and bug reports are welcome!

> ⚠️ **Beta, only tested on my own PCs.** Steam (Windows 11 and Linux), the STOVE client and
> Google Play Games Developer Emulator work for me. Other PCs, emulators and settings
> may hit edge cases I haven't seen. Start with a small Skystone budget, and if
> something breaks, report it on [GitHub Issues](https://github.com/NitrogenSulfide/Epic-Seven-E7-Secret-Shop-Refresh/issues)
> or Reddit with the log line the app shows.

## EZ Mode · download, extract, start

**[Download the Windows app — v0.2.9](https://github.com/NitrogenSulfide/Epic-Seven-E7-Secret-Shop-Refresh/releases/download/v0.2.9/E7ShopRefresh-0.2.9.zip)**

> **Ban risk:** This is unofficial automation. [Smilegate's terms](https://common.game.onstove.com/terms/index?gameType=MOBILE&langCode=en&termsType=1) prohibit unauthorized scripts and macros. Account penalties, including bans, are possible; use at your own risk.

1. Extract the **whole ZIP**, then open **E7 Secret Shop Refresh.exe**. Python is included.
   Windows 11 may show **Windows protected your PC**: click **More info**, then
   **Run anyway** (the app is not code-signed). Then choose **Yes** at the
   administrator prompt; it appears every time the app opens.

   <img src="docs/media/windows-smartscreen-1-more-info.png" alt="Windows protected your PC: click More info" width="360"> <img src="docs/media/windows-smartscreen-2-run-anyway.png" alt="Then click Run anyway" width="360">
2. Open Epic Seven (English) on the home screen or in the Secret Shop, with no popups open.
3. On **Steam or STOVE**, leave **Background** selected. On an emulator or Google
   Play Games, use [Mouse or ADB](#emulators--mouse-and-adb) instead.
4. Set your **Skystone budget** and check the **Stop key**, then press **Start Refresh**.

**To stop:** press the Stop key (default: backtick `` ` ``, below Esc) from any
window, or click **Stop Session**.

**[Detailed setup / troubleshooting](release/SETUP.md)** ·
**[What's new in v0.2.9](https://github.com/NitrogenSulfide/Epic-Seven-E7-Secret-Shop-Refresh/releases/tag/v0.2.9)**

**Tips for a smooth run**

- **Two monitors work best:** game on one, everything else on the other.
- **One monitor:** leave the game open behind your other windows. Covering it is
  fine, but **never minimize it**; a minimized game stops drawing and the run stops.
- Keep your pointer off the game window, still or moving: the game cancels the
  app's clicks while the pointer rests on it, so the app pauses until you move it
  off, and stops after 10 seconds. Park it on the compact tracker bar, the
  taskbar or another screen. With one fullscreen monitor, the compact bar is the
  place.
- Start from the home screen or the Secret Shop, with no Refresh or Buy dialog open.
- Don't resize the game, toggle fullscreen, or open a second Epic Seven window
  during a run.
- Keep the PC awake: don't let it sleep or lock during a run.
- Try a small budget first.

## What it looks like

A real Background run on STOVE in v0.2.9 (dark theme). With a 150-skystone and
1,000,000-gold budget, it stopped at the Gold limit (832,000 gold spent)
with 147 skystones used, after 3 Covenant and 1 Mystic buys. Settings sit on the left and save themselves; the current session,
activity log and run history are on the right. A light theme is one click away.

<img src="docs/media/v0.2.9-gold-limit-run.png" alt="v0.2.9 main window after a real Background run that stopped at the Gold limit: 147 of 150 skystones and 832,000 gold spent, 3 Covenant and 1 Mystic buys" width="800">

The globe button in the header switches the app to Brazilian Portuguese (PT-BR):

<img src="docs/media/v0.2.8-main-window-pt-br.png" alt="v0.2.8 main window in Brazilian Portuguese" width="800">

While it runs, the app can shrink to a small always-on-top bar with purchases,
Skystones spent, time left and a Stop button:

<img src="docs/media/v0.2.1-linux-compact-tracker.png" alt="Compact tracker bar during a run" width="600">

## Tested game clients

| Game client | Background | Mouse | ADB |
| --- | --- | --- | --- |
| Epic Seven on **Steam** (Windows 11) | Tested | Not tested | Unavailable |
| Epic Seven on **Steam** (Linux, Proton) | Tested | Unavailable | Unavailable |
| Official **STOVE** client | Tested | Tested | Unavailable |
| Google Play Games on PC **Developer Emulator** | Unavailable | Tested | Tested |

Other clients and emulators have not been tested. The game must be in English,
in landscape, at least 640 × 360.

## Background mode · Steam and STOVE

Clicks go straight to the game window and frames are read from the window itself,
so your pointer never moves and other windows can cover the game. The game runs as
administrator, so the app does too: Windows asks each time it opens.

## Linux · Steam on Proton

Same Background mode, driven from inside the game's Wine session. Tested on Linux
Mint 22 (Cinnamon, X11) with Proton Experimental. Wayland isn't supported yet: log
in to an X11 session.

```bash
git clone https://github.com/NitrogenSulfide/Epic-Seven-E7-Secret-Shop-Refresh.git
cd Epic-Seven-E7-Secret-Shop-Refresh
./e7-shop-refresh-linux.sh setup    # prints a sudo apt/dnf/pacman command if packages are missing
./e7-shop-refresh-linux.sh          # start the app
./e7-shop-refresh-linux.sh menu     # optional: add it to your app menu (menu-remove undoes it)
```

On Debian, Ubuntu or Mint the packages are
`sudo apt install python3-venv python3-tk tesseract-ocr gcc-mingw-w64-x86-64`.
Python packages go into `.venv` inside the folder; nothing is installed system-wide.

## Emulators · Mouse and ADB

**Mouse** moves your real pointer, so leave the PC alone during a run and keep the
game uncovered. Pick **Control mode → Mouse**, then choose the game window.

**ADB** runs through the emulator and leaves your pointer free:

1. Enable and authorize ADB debugging in your emulator.
2. Pick **Control mode → ADB** and select the device (Google's Developer Emulator
   is **localhost:6520**). Use **Scan** if it isn't listed; BlueStacks 5 players
   show up by name when ADB is enabled.
3. Press **Start Refresh**.

See the [setup guide](release/SETUP.md) if the device isn't detected. BlueStacks
hasn't been live-tested yet.

## Features

- Skystone budget, live purchase counters and a configurable Stop key.
- Optional **Also buy Friendship Points** (off by default).
- Session history with Excel export; day/night themes; in-app Quickstart.
- Randomized tap positions and adjustable timing variation.
- Checks shop buttons and confirmation text before every click, and stops on
  anything unexpected rather than guessing. See
  [regression coverage](docs/AUTOMATION-REGRESSIONS.md).

**Updating:** from 0.2.9 on, use the **Update · v…** button described below. From 0.2.8
or older, extract the new release into a fresh folder and run it. From
0.2.8, settings and session history live in your user folder
(`%LOCALAPPDATA%\E7 Secret Shop Refresh` on Windows,
`~/.local/share/e7-shop-refresh` on Linux), so they carry over by themselves.
Upgrading from 0.2.7 or older, the first start looks for your previous
version next to the new folder, on the Desktop and in Downloads, and asks
whether to import its settings and history (or lets you choose its folder, or
start fresh). The import copies them with a backup under `legacy-backup` and
notes it in the Activity log; the old folder is only read, never changed. You
can import later from **Settings › Advanced › Import settings from an older
version**. If that doesn't work for you, copy `ADBconfig.ini`,
`ShopRefreshGUI.ini` and `ShopRefreshHistory` from the old `runtime` into the
new one before the first start; they are then moved over automatically. Set
`E7_DATA_DIR` to use a different folder.

At startup, at most once a day, the app asks GitHub for the latest release
number. When a newer version exists, an **Update · v…** button appears in the window
header. Click it and choose **Update now**: the app downloads the new release
from GitHub, checks its signature, unpacks it into a new
`E7 Secret Shop Refresh <version>` folder next to the current one, moves your
shortcuts to it and restarts into it. Your settings carry over (they live in
your user folder), and the old folder is left as it was, so you can go back by
opening the old `E7 Secret Shop Refresh.exe`; delete the old folder when you no
longer need it. Updates never start while a session is running, and a download
whose signature does not check out is thrown away. Releases without a signature
only offer the release page. In a source checkout (including Linux) the dialog
shows `git pull --ff-only` to copy instead. Turn the check off with **Check for
new versions on startup** in About & Credits, or set `E7_NO_UPDATE_CHECK=1`.

## Source and credits

**E7Source-0.2.9.zip** on the release page has the source and rebuild steps. See
[build instructions](release/BUILDING.md) and [engine notes](ENGINE.md).

Software is GPL-3.0; see [LICENSE](LICENSE), [CREDITS.txt](CREDITS.txt) and
[upstream notices](UPSTREAM.md). Third-party artwork and audio keep their own
rights. This is an independent community tool, not endorsed by Smilegate.

Optional support: [Buy me a coffee](https://ko-fi.com/bluenatto).
