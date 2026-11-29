# v0.2.10 (beta) — Reliability fixes

> ⚠️ **Beta, only tested on my own PCs.** Steam (Windows 11 and Linux), the STOVE client and Google Play Games Developer Emulator work for me. Other PCs, emulators and settings may hit edge cases I haven't seen. Start with a small Skystone budget, and if something breaks, report it on [GitHub Issues](https://github.com/NitrogenSulfide/Epic-Seven-E7-Secret-Shop-Refresh/issues) or Reddit with Copy report.

Reliability fixes from a full purchase-engine review. Nothing changes what gets bought: every Buy and Refresh is still confirmed only after the dialog's item and price are read and checked.

**Steam in Mouse mode.** Now gets the same window layout handling as STOVE (the Steam game process wasn't recognized).

**Background mode.** Minimizing pauses instead of stopping with "The game window was resized". Detailed input logging works, and a changed pause reason is shown again.

**ADB mode.** Checks the shop list scrolled before reading page two, dragging again if the emulator dropped the swipe.

**Confirmation dialogs.** Animating dialogs (seen on STOVE) are waited out on retry instead of stopping. Any pointer pause during that recheck stops instead of guessing.

**Text recognition.** If the Windows helper stops answering, it restarts up to three times instead of falling back to the slower one-shot reads for the rest of the run.

**Smaller fixes.** Refresh dialogs read as "03 Skystones" are accepted, the stop message after a page-one purchase no longer says nothing was spent, the stop key gets longer to start, and failed-check screenshots from a retry that then succeeded aren't kept.

**Upgrading.** From 0.2.9, use **Update · v…** in the window header (or **Check now** in About & Credits to check right away); settings and history carry over, the old folder stays. From 0.2.8 or older, extract `E7ShopRefresh-0.2.10.zip` into a fresh folder once.

`E7ShopRefresh-0.2.10.zip.minisig` is the zip's signature, used by the updater; you don't need to download it.
