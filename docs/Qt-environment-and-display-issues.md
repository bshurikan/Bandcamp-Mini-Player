# Qt / PyQt environment and display issues

This document records the **Python + PyQt6 stack** that gives the most reliable UI on all machines we tested, and how we **diagnosed and fixed** Windows-only problems (tooltips, frameless chrome, nano “sliver” / outlines) that did **not** reproduce on every PC.

## Recommended environment (best results)

For **development** (`App_Launch.bat`, `python bandcamp_pl_gui.py`) and for **building** `BandcampPlayer.exe` (PyInstaller onedir), use the same major Qt line:

| Package | Recommended version | Notes |
|--------|----------------------|--------|
| **Python** | **3.11.x** (e.g. 3.11.6) | Matches project and bundled runtime expectations. |
| **PyQt6** | **6.10.1** | Python bindings. |
| **PyQt6-Qt6** | **6.10.1** | Qt DLLs (`Qt6Core.dll`, etc.). File version on disk is **6.10.1.0**. |
| **PyQt6-WebEngine** | **6.10.0** | PyPI does **not** publish `6.10.1` for this package; **6.10.0** is the matching WebEngine line for the 6.10 Qt train. |
| **PyQt6-WebEngine-Qt6** | **6.10.0** | Chromium / WebEngine Qt binaries paired with the above. |

**Why not PyQt6 6.11?** On some desktops (e.g. certain OEM / GPU / multi-monitor setups), **Qt 6.11.0** wheels caused regressions: generic gray tooltips vs accent borders, frameless / nano chrome mis-themed, while **the same app code** looked correct with **Qt 6.10.1** DLLs. Laptops in the same household did not always show the bug, which made it look like “our QSS” rather than the **native Qt build**.

**Rule of thumb:** Keep **dev** and **`_internal`** (frozen exe) on the **same** PyQt / Qt / WebEngine versions so behavior matches between `App_Launch.bat` and double-clicking `BandcampPlayer.exe`.

## What we did to fix the display issues

1. **Compared real binaries, not only `pip show`**
   - `pip` can report **PyQt6 6.11.0** while an **older** portable build still shipped **Qt6Core.dll 6.10.1.0** inside `_internal`.
   - We added **`tools/bundle_qt_snapshot.py`** (and `Run_Bundle_Qt_Snapshot.bat` / GUI / portable helpers) to print:
     - Current interpreter versions, and
     - **`_internal`**: `dist-info` counts plus **Windows PE file versions** for `Qt6Core.dll`, `Qt6Gui.dll`, `Qt6Widgets.dll`, `qwindows.dll`, and `python3.dll`.

2. **Pinned the stack that matched the “good” build**
   - **`update_pyqt_webengine.bat`** menu option **5** installs:
     - `PyQt6==6.10.1`
     - `PyQt6-Qt6==6.10.1`
     - `PyQt6-WebEngine==6.10.0`
     - `PyQt6-WebEngine-Qt6==6.10.0`
   - Option **4** restores from `backups\pyqt_pip\pyqt_backup_*.txt` if you need to roll back.

3. **Fixed the updater batch file for paths containing `(…)`**
   - Project paths like `Bandcamp (Python)` broke a parenthesized `echo` block in `:RUN_BACKUP` (the `)` in the path closed the group and aborted the script). The backup header is now written with safe `>>` lines using `!CD!`.

4. **Rebuilt the exe after pinning**
   - PyInstaller copies **whatever is in the build environment** into `_internal`. After pinning, run your normal build (e.g. `Build_Pyinstaller_EXE.bat`) so the shipped app carries **6.10.x** Qt DLLs, not an older freeze’s **6.11** set.

## Related files

| File | Purpose |
|------|---------|
| `update_pyqt_webengine.bat` | Menu-driven pip backup / update / **pinned 6.10 stack** / restore. |
| `tools/bundle_qt_snapshot.py` | Compare system Python + PyQt vs any `BandcampPlayer\_internal` folder. |
| `Run_Bundle_Qt_Snapshot.bat` | Run snapshot from repo root (optional `--bundle`, `--all`). |
| `Run_Bundle_Qt_Snapshot_GUI.bat` | Folder picker for bundle path. |
| `tools\Bundle_Qt_Snapshot_portable.bat` | Copy with `bundle_qt_snapshot.py` next to a portable `BandcampPlayer` folder for quick checks. |
| `launcher.spec` / `copy_app_to_dist.py` | App `modules/` live beside the exe; **`_internal`** carries the frozen Qt stack from the **build machine’s** Python env. |

## If problems remain after aligning Qt

If **Qt DLL versions** already match between dev and `_internal` but one machine still mis-renders:

- Compare **Windows display scaling** (per-monitor DPI), **GPU driver**, and settings such as **`disable_gpu`** in the app.
- Optional env vars to experiment with on the problem PC: `QT_OPENGL`, `QT_SCALE_FACTOR` (see startup diagnostics in `bandcamp_pl_gui.py` when logging is enabled).

## Version history (short)

- **2026-04:** Documented Qt **6.10.x** pin vs **6.11** display regressions on some Windows hosts; added bundle snapshot + bat fixes and updater option **5** for the pinned stack.
