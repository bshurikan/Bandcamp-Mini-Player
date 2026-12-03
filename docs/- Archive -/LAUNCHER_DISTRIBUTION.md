# Launcher distribution (onedir build)

The launcher is now built in **onedir** mode for faster startup (no per-run extraction).

## What to ship to users

- Zip the entire folder: `dist/BandcampPlayer/`
- Users run: `BandcampPlayer.exe` (inside that folder)

## Important

- Keep **all files next to** `BandcampPlayer.exe` (do not move the exe out of the folder).
- On first run, the launcher will ensure the bundled `bandcamp_pl_gui.py` exists and then run it.
- `.py` updates are downloaded via the launcher flow when approved by the GUI; `.exe` updates open the browser to download manually.

