# PySide6 migration

Beni's Bandcamp Player was migrated from **PyQt6 (GPL / commercial license)** to **PySide6 (LGPL)** so the app can ship as **free proprietary freeware** without a Riverbank commercial license (~$670 USD/developer/year).

This document summarizes what changed, why, and what to do before release.

---

## Why we migrated

| Concern | PyQt6 | PySide6 |
|--------|-------|---------|
| License cost for closed-source app | GPL **or** paid commercial license | **LGPL** (no fee for typical app distribution) |
| Qt / WebEngine features | Full Qt 6 | Same Qt 6 libraries underneath |
| Goal: free download + Ko-fi + own EULA | Needs commercial PyQt **or** GPL source release | Fits proprietary freeware + LGPL notices |

PySide6 does **not** stop someone from repackaging your app—that still needs copyright, an EULA, and “official build only” messaging. It **does** solve the Qt binding license problem cleanly and for free.

---

## What was done

### 1. New compatibility helper

**`modules/qt_compat.py`**

- `is_qobject_deleted(obj)` — replaces PyQt’s `sip.isdeleted()` using `shiboken6.isValid()`.
- Used wherever widgets can be destroyed during DnD, list rebuilds, or dialog teardown (`player_window.py`, `widgets.py`, `keyboard_focus.py`).

### 2. Source migration (24 files)

Mechanical renames across active source (not `dist/` or backup `modules - …` folders):

| PyQt6 | PySide6 |
|-------|---------|
| `from PyQt6.…` | `from PySide6.…` |
| `pyqtSignal` | `Signal` |
| `pyqtProperty` | `Property` |
| `pyqtSlot` | `Slot` |
| `from PyQt6 import sip` / `sip.isdeleted(x)` | `from modules.qt_compat import is_qobject_deleted` |
| `PYQT_VERSION_STR` | `PYSIDE_VERSION_STR` via `modules.qt_compat` |
| `QT_VERSION_STR` (PyQt6.QtCore) | `QT_VERSION_STR` via `modules.qt_compat` (`qVersion()`) |

**Main modules touched:** `player_window.py`, `player_widgets.py`, `widgets.py`, `playlist.py`, `nano_player.py`, `dialogs.py`, `dialog_theme.py`, and other `modules/*.py`, plus `bandcamp_pl_gui.py`.

**Build / tooling:** `launcher.spec`, `tools/bundle_qt_snapshot.py`, `strip_webengine_locales.py`.

**One-shot script (already run):** `tools/migrate_to_pyside6.py` — kept for reference; `ROOT` is set to the project root if you need to re-run on new files.

### 3. Dependencies

**`requirements.txt`**

```text
PySide6==6.10.1
```

WebEngine is included via the PySide6 meta-package (Essentials + Addons). Separate `PyQt6-*` / `PySide6-WebEngine` pip lines are no longer used.

**`modules/dependencies.py`** — checks `PySide6` and `PySide6.QtWebEngineWidgets` before startup.

### 4. PyInstaller

**`launcher.spec`**

- Hidden imports: `PySide6`, `PySide6.QtWidgets`, `PySide6.QtCore`, `PySide6.QtGui`, `PySide6.QtWebEngineWidgets`, `PySide6.QtWebEngineCore`, `PySide6.QtNetwork`, `shiboken6`, `qtawesome`.
- Excludes updated from `PyQt6.*` to `PySide6.*` for unused Qt modules.

### 5. Docs / copy

- **`README.md`** — stack description updated to PySide6.
- Runtime diagnostics log `pyside=` instead of `pyqt=`.
- About dialog text references PySide6.

### 6. Verification (dev environment)

- `pip install PySide6==6.10.1` — OK
- Imports: `QApplication`, `QWebEngineView`, `modules.qt_compat` — OK
- `py_compile` on main entry + large modules — OK

**Note:** PySide6 does not export `QT_VERSION_STR` from `QtCore` (PyQt6 does). Use `modules.qt_compat.QT_VERSION_STR` (wraps `qVersion()`) for diagnostics.

---

## What was *not* migrated

These still contain **old PyQt6** copies until you rebuild and redeploy:

- `dist/Beni's Bandcamp Player/`
- `dist/Update Packages/`
- Backup folders such as `modules - IV …`, `modules - fixed …`, etc.

Always treat **`modules/` + fresh PyInstaller output** as authoritative after this change.

---

## Next steps

### A. Development machine setup

1. Install dependencies:
   ```bat
   pip install -r requirements.txt
   ```
2. Optional: remove old PyQt6 to avoid confusion:
   ```bat
   pip uninstall PyQt6 PyQt6-Qt6 PyQt6-WebEngine PyQt6-WebEngine-Qt6 PyQt6-sip
   ```
3. Run from source:
   ```bat
   python bandcamp_pl_gui.py
   ```

### B. Regression testing (recommended checklist)

Exercise these after the first source run and again after a frozen build:

- [ ] Bandcamp playback, login, navigation (WebEngine)
- [ ] Regular / mini / micro / nano player modes
- [ ] Playlist open, close, detach, reattach
- [ ] Album list toggle + circular quick button (bottom-right)
- [ ] Image viewer: fullscreen (button, double-click, middle-click), autohide, viz/particles
- [ ] Global hotkeys + in-app shortcuts
- [ ] Settings, themes, About dialog
- [ ] Auto-update / installer upgrade path (if testing release)

### C. Release build

Same pipeline as before; only the Qt binding in `_internal` changes:

1. `Build_Pyinstaller_EXE.bat`
2. `copy_app_to_dist.py` (if used in your workflow)
3. `Build_Inno_Installer.bat` or `Build_Inno_Installer.ps1`

If the frozen EXE fails with `ModuleNotFoundError` for a PySide6 submodule, add it to `launcher.spec` → `hiddenimports`.

### D. Legal / release packaging

Draft files are in the repo root (have a lawyer review before wide release):

1. **`EULA.txt`** — end-user license (proprietary freeware, official builds only).
2. **`THIRD_PARTY_NOTICES.txt`** — PySide6/Qt LGPL, Python, NumPy, SciPy, etc.
3. **Inno Setup** — `LicenseFile=..\EULA.txt` in `installer/BeniBandcampPlayer.iss`.
4. **`copy_app_to_dist.py`** — copies both files into portable/install tree.
5. **About dialog** — points to `EULA.txt` and `THIRD_PARTY_NOTICES.txt` in the app folder.

See **`docs/LEGAL_AND_DISTRIBUTION.md`** for GitHub README wording and code-signing notes.

### E. Optional cleanup

- Update `CHANGELOG.md` with a “PySide6 migration” entry for v4.0.
- Rename or archive `~update_pyqt_webengine.bat` if it still references PyQt6.
- Remove `tools/migrate_to_pyside6.py` after you no longer need it (or keep for history).

---

## Troubleshooting

| Symptom | Likely fix |
|--------|------------|
| `No module named 'PySide6'` | `pip install -r requirements.txt` |
| WebEngine import fails | `pip install --force-reinstall PySide6==6.10.1` (ensure Addons wheel is present) |
| App works in source, fails in EXE | Add missing module to `launcher.spec` hiddenimports; rebuild |
| Odd signal/slot errors | Rare; check `@Slot` on cross-thread slots if logs point to a specific handler |

---

## Reference links

- [Qt for Python (PySide6)](https://doc.qt.io/qtforpython/)
- [PySide6 on PyPI](https://pypi.org/project/PySide6/)
- [Qt licensing overview](https://www.qt.io/licensing/)
- Official repo: [github.com/bshurikan/Beni-BandcampPlayer](https://github.com/bshurikan/Beni-BandcampPlayer)

---

*Last updated: migration completed in source; dist bundles pending rebuild.*
