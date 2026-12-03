#!/usr/bin/env python3
"""
Remove unused Qt WebEngine locale .pak files from a PyInstaller dist folder.

Keeps only en-US.pak (required for Chromium UI). Removes all other locale .pak
files in qtwebengine_locales to reduce distributable size (typically 30-80 MB).

Run after PyInstaller build; copy_app_to_dist.py calls this automatically.
"""

from pathlib import Path
import sys

# Locale to keep (Chromium fallback; required for WebEngine)
KEEP_LOCALES = frozenset({"en-US.pak"})

# Relative path from _internal where PyInstaller puts Qt (PySide6/Qt6/translations/qtwebengine_locales)
LOCALES_SUBDIR = Path("PySide6") / "Qt6" / "translations" / "qtwebengine_locales"


def strip_webengine_locales(dist_dir: Path) -> tuple[int, int]:
    """
    Remove all .pak files in qtwebengine_locales except KEEP_LOCALES.
    Returns (files_removed, bytes_freed).
    """
    internal = dist_dir / "_internal"
    if not internal.is_dir():
        return 0, 0
    # Prefer known path, else find any qtwebengine_locales under _internal
    locales_dir = internal / LOCALES_SUBDIR
    if not locales_dir.is_dir():
        for d in internal.rglob("qtwebengine_locales"):
            if d.is_dir():
                locales_dir = d
                break
        else:
            return 0, 0
    removed = 0
    freed = 0
    for f in list(locales_dir.glob("*.pak")):
        if f.name not in KEEP_LOCALES:
            try:
                freed += f.stat().st_size
                f.unlink()
                removed += 1
            except OSError as e:
                print(f"Warning: could not remove {f}: {e}", file=sys.stderr)
    return removed, freed


def main() -> int:
    script_dir = Path(__file__).resolve().parent
    dist_dir = script_dir / "dist" / "Beni's Bandcamp Player"
    if len(sys.argv) > 1:
        dist_dir = Path(sys.argv[1]).resolve()
    if not dist_dir.is_dir():
        print(f"Error: {dist_dir} not found.", file=sys.stderr)
        return 1
    removed, freed = strip_webengine_locales(dist_dir)
    if removed:
        print(f"Stripped {removed} WebEngine locale(s), freed {freed / (1024*1024):.1f} MB.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
