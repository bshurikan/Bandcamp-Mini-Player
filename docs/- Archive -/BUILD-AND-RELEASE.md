# Bandcamp Player – Build and Release Checklist

Use this when building the `.exe` and preparing a release.

---

## Version alignment

- **launcher.py** – `__version__ = "3.0.0"`
- **bandcamp_pl_gui.py** – `__version__ = "3.0.0"`
- **launcher_manifest.json** – `"version": "3.0.0"` and `release_url` pointing to the tag for this version (e.g. `Launcher_v3.0.0`)

Update all three when cutting a new release.

---

## Before building

1. **Run from the app directory** that contains `launcher.py`, `launcher.spec`, and the app files (e.g. `Bandcamp Player/`).
2. **Required files/folders** (needed for the build and for `copy_app_to_dist.py`):
   - `launcher.py`, `bandcamp_pl_gui.py`
   - `modules/` (entire package)
   - `Logo/` (at least `bandcamp-button-circle-line-aqua-128.png`)
   - `Color Scheme/` (Dark and Light theme .css files)
   - `icon.ico` – app icon (must exist for exe icon and for copy; add or copy from elsewhere if missing)
   - `bandcamp_player_hotkeys.ahk`, `icon-hotkeys.ico`
3. **Environment:** PyInstaller and dependencies from `requirements.txt` installed (e.g. `pip install -r requirements.txt` and `pip install pyinstaller`).

---

## Build command

From the directory containing `launcher.spec`:

```bash
pyinstaller launcher.spec
python copy_app_to_dist.py
```

- **pyinstaller** produces `dist/BandcampPlayer/` with `BandcampPlayer.exe` and `_internal/` (Python runtime and third-party deps only; no app files).
- **copy_app_to_dist.py** copies app files into the dist root so the layout is:

| Location | Contents |
|----------|----------|
| **Root (exe dir)** | `BandcampPlayer.exe`, `bandcamp_pl_gui.py`, `modules/`, `Logo/`, `Color Scheme/`, `icon.ico`, `icon-hotkeys.ico`, `bandcamp_player_hotkeys.ahk` |
| **`_internal/`** | Python interpreter, stdlib, third-party packages (PyQt6, etc.) – **no** app script or assets |

This keeps app files and user data (Playlists, settings, Logs) in the exe root and separates them from Python dependencies.

---

## After building

1. **Copy app files** (if you haven’t already): `python copy_app_to_dist.py`. The exe will not run correctly without the app files in the dist root.
2. **Test:** Run `dist/BandcampPlayer/BandcampPlayer.exe` and confirm the app and updates work.
3. **launcher_manifest.json (for launcher updates):**
   - Set `version`, `release_date`, and `release_url` to the GitHub release page for this launcher version (e.g. `.../releases/tag/Launcher_v3.0.0`). Users are directed to `release_url` when a new launcher is available.
4. **GitHub:** Create the release tag (e.g. `Launcher_v3.0.0`), upload the built `BandcampPlayer` folder or a zip of it (or the .exe if you repackage), and link the release in `release_url`.
5. **Manifest on GitHub:** The launcher expects `launcher_manifest.json` at the **repository root** on `main` (URL: `https://raw.githubusercontent.com/kameryn1811/Bandcamp-Player/main/launcher_manifest.json`). If your repo keeps it under a subfolder (e.g. `Bandcamp Player/`), either copy it to the repo root for the release or update the URL in `launcher.py` (`get_latest_launcher_version()`).

---

## requirements.txt

Used for installing dependencies when developing or when the main script runs in a non-bundled environment. The spec’s `hiddenimports` control what gets bundled in `_internal`; app files are not in the spec and are copied to the dist root by `copy_app_to_dist.py`. The versions in `requirements.txt` should match what you want to ship (PyQt6, PyQt6-WebEngine, qtawesome, requests, numpy, PyAudioWPatch, pycaw).

---

## Quick reference

| Item              | Location / note |
|-------------------|------------------|
| Launcher version  | `launcher.py` → `__version__` |
| GUI version       | `bandcamp_pl_gui.py` → `__version__` |
| Manifest          | `launcher_manifest.json` (version, release_url, release_date) |
| Spec / build      | `launcher.spec` → `pyinstaller launcher.spec` then `python copy_app_to_dist.py` |
| Dependencies      | `requirements.txt` |
