# v0.3.0 (beta) — Smoother window, small comforts

> ⚠️ **Beta, only tested on my own PCs.** Steam (Windows 11 and Linux), the STOVE client and Google Play Games Developer Emulator work for me. Other PCs, emulators and settings may hit edge cases I haven't seen. Start with a small Skystone budget, and if something breaks, report it on [GitHub Issues](https://github.com/NitrogenSulfide/Epic-Seven-E7-Secret-Shop-Refresh/issues) or Reddit with Copy report.

**Smoother dragging and resizing.** The background art is drawn once after the window size settles instead of several times per step, and no longer slides behind the cards while you drag an edge. Moving the window between monitors stays smooth.

**Needs-attention alert.** When a session stops because it needs you (an error, or the game closed mid-run), the app plays its own short alert and flashes its taskbar button, without taking focus. Normal stops keep the old sound; with Sounds off it only flashes.

**Remembers the window.** Size, position and maximized state carry over between starts. A spot that is no longer on any screen falls back to the centred default, and a window saved on a bigger screen shrinks to fit.

**One copy at a time.** Opening the app again brings the running window to the front instead of starting a second copy that could drive the same game. Language restarts, administrator restarts and updates still work. (0.2.11 and older don't have this check, so they can still open next to it.)

**Crash report.** If something unexpected goes wrong, a window shows a report you can copy, with personal paths removed; it is also saved next to the session logs.

**Fixed.** Closing the window while a button's tooltip was about to appear could raise a hidden error during shutdown.

**Upgrading.** From 0.2.9 or newer, use **Update · v…** in the window header (or **Check now** in About & Credits); settings and history carry over, the old folder stays. From 0.2.8 or older, extract `E7ShopRefresh-0.3.0.zip` into a fresh folder once.

`E7ShopRefresh-0.3.0.zip.minisig` is the zip's signature, used by the updater; you don't need to download it.
