# v0.2.9 (beta) — One-click updates

> ⚠️ **Beta, only tested on my own PCs.** Steam (Windows 11 and Linux), the STOVE client and Google Play Games Developer Emulator work for me. Other PCs, emulators and settings may hit edge cases I haven't seen. Start with a small Skystone budget, and if something breaks, report it on [GitHub Issues](https://github.com/NitrogenSulfide/Epic-Seven-E7-Secret-Shop-Refresh/issues) or Reddit with Copy report.

**One-click updates.** At most once a day, a few seconds after start, the app asks GitHub for the latest release number. When a newer version is out, an **Update · v…** button appears in the window header. Choose **Update now**: the app downloads the release, checks its signature, unpacks it into a new `E7 Secret Shop Refresh <version>` folder next to the current one, moves your Desktop and Start-menu shortcuts to it and restarts into it. Settings and history carry over. The old folder stays as it was, so you can go back by opening its `E7 Secret Shop Refresh.exe`. Updates never start during a session, and a download whose signature doesn't check out is thrown away. You can also read the release notes, skip a version or choose Later. Turn the check off in About & Credits, or set `E7_NO_UPDATE_CHECK=1`.

Thanks to Gabriel ([@Fish7w7](https://github.com/Fish7w7)) for suggesting the in-app updater in [#4](https://github.com/NitrogenSulfide/Epic-Seven-E7-Secret-Shop-Refresh/issues/4).

**Dark title bars.** In the dark theme, the window and dialog title bars are dark too.

**Upgrading.** 0.2.9 is the first version with the update button, so this one time extract `E7ShopRefresh-0.2.9.zip` into a fresh folder and run it; your settings from 0.2.8 carry over by themselves (from 0.2.7 or older, accept the import prompt). From here on, updates are one click, straight to the latest version.

`E7ShopRefresh-0.2.9.zip.minisig` is the zip's signature, used by the updater; you don't need to download it.
