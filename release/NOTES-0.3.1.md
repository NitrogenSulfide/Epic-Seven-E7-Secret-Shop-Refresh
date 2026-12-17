# v0.3.1 (beta) — Theme switch, history polish, recognition test

> ⚠️ **Beta, only tested on my own PCs.** Steam (Windows 11 and Linux), the STOVE client and Google Play Games Developer Emulator work for me. Other PCs, emulators and settings may hit edge cases I haven't seen. Start with a small Skystone budget, and if something breaks, report it on [GitHub Issues](https://github.com/NitrogenSulfide/Epic-Seven-E7-Secret-Shop-Refresh/issues) or Reddit with Copy report.

**Follow Windows theme.** The top-right header button now cycles **System / Light / Dark** (System by default, following Windows' light or dark theme automatically).

**History table polish.** Recent sessions now display in your **local time** (the CSV remains UTC), columns sort when you click a heading, up to **500** rows are shown instead of 25, and **Delete selected** removes rows after archiving a backup of the CSV.

**Test recognition (Background mode).** **Diagnostics › Test recognition** runs a no-spend dry run that opens the Secret Shop and checks that every item, Buy button and the Refresh button are recognized—never buying, refreshing, spending or adding to History.

**Configurable pause timeout.** **Settings › Advanced › Pause timeout (s)** lets you adjust how long a paused Mouse or Background session waits before stopping (5–99 seconds, default 10).

**Compact bar remembers its spot.** The compact tracker bar saves its own monitor-clamped position, and the main window returns to its own position after a session instead of reopening where the bar was.

**Plain background & diagnostics cleanup.** **Settings › Advanced › Plain background** offers a solid-panel option with the see-through artwork turned off (off by default). At startup, **Diagnostics › Delete diagnostics older than 30 days** trims old session logs and failure pictures while always keeping the newest 20 of each (History is never touched).

**Linux STOVE Background mode.** Background mode on Linux (X11) now detects Epic Seven running via STOVE under Wine, Lutris, Bottles, or non-Steam Proton (verified with GE-Proton on X11). Flatpak sandboxes and multiple simultaneous game clients are rejected with clear guidance.

**Fixes & reliability.** Unhid **Import settings from an older version…** in Advanced (it was covered by the budget estimate box), clarified the import dialog so it explains the 0.2.8+ shared settings folder inline without stacked popups, added clear "extract the entire ZIP first" startup guidance (with bundled locale fallbacks) when companion files are missing beside the EXE, pinned the settings folder across UAC administrator restarts, hardened INI reads/saves against BOMs and transient locks, reduced false stops during slow shop-return confirmations, sped up Linux Tesseract OCR, matched Linux X11 Tk scaling to Xft font DPI on 2× desktops, and improved Linux per-monitor window restore and short-window History/Diagnostics layout.

**Upgrading.** From 0.2.9 or newer, use **Update · v…** in the window header (or **Check now** in About & Credits); settings and history carry over, the old folder stays. From 0.2.8 or older, extract `E7ShopRefresh-0.3.1.zip` into a fresh folder once.

`E7ShopRefresh-0.3.1.zip.minisig` is the zip's signature, used by the updater; you don't need to download it.
