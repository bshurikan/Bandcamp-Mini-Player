#!/usr/bin/env python3
"""
Copy app files into dist/Beni's Bandcamp Player/ after PyInstaller build, then strip
unused Qt WebEngine locales to reduce size.

Run from the directory that contains launcher.spec (e.g. Beni's Bandcamp Player/):
    pyinstaller launcher.spec
    python copy_app_to_dist.py

This puts app files in the exe root and removes unused locale .pak files (keeps
en-US.pak only). Layout is:
  dist/Beni's Bandcamp Player/
    Beni's Bandcamp Player.exe
    _internal/          <- Python runtime and third-party deps only
    bandcamp_pl_gui.py  <- app files in root
    modules/
    Logo/               <- includes icon.ico, hotkeys tray icons, update.ico
    Themes/
    bandcamp_player_hotkeys.ahk
    bandcamp_player_hotkeys.exe
    Launch_Safe_Mode.bat
    EULA.txt
update_helper.exe into the app folder. Build_Pyinstaller_EXE.bat uses --distpath so the
helper is written directly into dist/Beni's Bandcamp Player/.
"""

from pathlib import Path
import shutil
import sys

# Script is in app root (same dir as launcher.spec)
APP_ROOT = Path(__file__).resolve().parent
DIST_DIR = APP_ROOT / "dist" / "Beni's Bandcamp Player"

# App files/folders to copy into dist root (relative to APP_ROOT)
APP_ITEMS = [
    "bandcamp_pl_gui.py",
    "modules",
    "Logo",
    "Themes",
    "bandcamp_player_hotkeys.ahk",
    "bandcamp_player_hotkeys.exe",
    "Launch_Safe_Mode.bat",
    "EULA.txt",
    "THIRD_PARTY_NOTICES.txt",
]

# Skipped when copying directories into dist (dev artifacts — not needed at runtime).
_COPY_IGNORE_NAMES = frozenset({
    "__pycache__",
    ".pytest_cache",
    ".mypy_cache",
    ".ruff_cache",
})


def _copytree_ignore(_directory: str, names: list[str]) -> set[str]:
    ignored: set[str] = set()
    for name in names:
        if name in _COPY_IGNORE_NAMES:
            ignored.add(name)
            continue
        if name.endswith((".pyc", ".pyo")):
            ignored.add(name)
    return ignored


def _prune_pycache_roots(root: Path) -> int:
    """Remove any __pycache__ trees under dist (e.g. leftover from a prior build)."""
    removed = 0
    for cache_dir in root.rglob("__pycache__"):
        if cache_dir.is_dir():
            shutil.rmtree(cache_dir, ignore_errors=True)
            removed += 1
    return removed


# Runtime junk that appears if someone launches the dist exe in-place (smoke tests).
# Never ship these — they overwrite real user installs via Setup / Update ZIP.
_RUNTIME_DIR_NAMES = frozenset({
    "Playlists",
    "~Playlists",
    "Backups",
    "~Backups",
    "Logs",
    "cover_art",
    "thumbnails",
    "artist_thumbs",
    "artist_bio",
    "webengine_storage",
    "__pycache__",
})
_RUNTIME_EXACT_FILES = frozenset({
    "settings.json",
    "~settings.json",
    "launcher_settings.json",
    "update_status.json",
    "update_download_flag.json",
    "results.sqlite",
    "results.sqlite-wal",
    "results.sqlite-shm",
    "bandcamp_session.json",
    "album_theme_cache.json",
    "tralbum_ids_cache.json",
    "bandcamp_vanity_redirect_cache.json",
    ".library_index_cache.json",
    "instance.lock",
})
_RUNTIME_NAME_PREFIXES = (
    "settings.json.",
    "bandcamp_session",
    ".facet_index_",
)
_RUNTIME_NAME_SUFFIXES = (
    ".lock",
)


def scrub_runtime_user_data(root: Path | None = None) -> int:
    """Delete runtime settings/session/cache from a dist tree. Safe to call anytime."""
    target = root or DIST_DIR
    if not target.is_dir():
        return 0
    removed = 0
    for child in list(target.iterdir()):
        name = child.name
        if child.is_dir() and name in _RUNTIME_DIR_NAMES:
            shutil.rmtree(child, ignore_errors=True)
            removed += 1
            print(f"Scrubbed runtime dir: {name}/")
            continue
        if not child.is_file():
            continue
        drop = (
            name in _RUNTIME_EXACT_FILES
            or any(name.startswith(p) for p in _RUNTIME_NAME_PREFIXES)
            or any(name.endswith(s) for s in _RUNTIME_NAME_SUFFIXES)
        )
        if drop:
            try:
                child.unlink()
                removed += 1
                print(f"Scrubbed runtime file: {name}")
            except OSError as exc:
                print(f"Warning: could not scrub {name}: {exc}", file=sys.stderr)
    return removed


# Critical modules that must exist in dist or frozen launch fails early.
_REQUIRED_DIST_FILES = (
    "bandcamp_pl_gui.py",
    "modules/__init__.py",
    "modules/qt_compat.py",
    "modules/app_constants.py",
    "modules/player_window.py",
    "modules/following_digest.py",
    "modules/overlay_spinner_main.py",
    "modules/helper_main.py",
    "Launch_Safe_Mode.bat",
    "EULA.txt",
)


def _verify_dist_sanity() -> None:
    missing = [rel for rel in _REQUIRED_DIST_FILES if not (DIST_DIR / rel).is_file()]
    if missing:
        print("Error: dist sanity check failed — missing:", file=sys.stderr)
        for rel in missing:
            print(f"  - {rel}", file=sys.stderr)
        sys.exit(1)
    print(f"Dist sanity OK ({len(_REQUIRED_DIST_FILES)} required files present).")


def main():
    if not (APP_ROOT / "launcher.spec").exists():
        print("Error: Run this script from the directory that contains launcher.spec", file=sys.stderr)
        sys.exit(1)
    if not DIST_DIR.is_dir():
        print(f"Error: {DIST_DIR} not found. Run 'pyinstaller launcher.spec' first.", file=sys.stderr)
        sys.exit(1)

    for name in APP_ITEMS:
        src = APP_ROOT / name
        dst = DIST_DIR / name
        if not src.exists():
            print(f"Warning: {src} not found, skipping.", file=sys.stderr)
            continue
        if src.is_file():
            shutil.copy2(src, dst)
            print(f"Copied {name}")
        else:
            if dst.exists():
                shutil.rmtree(dst)
            shutil.copytree(src, dst, ignore=_copytree_ignore)
            print(f"Copied {name}/")

    pruned = _prune_pycache_roots(DIST_DIR)
    if pruned:
        print(f"Pruned {pruned} __pycache__ folder(s) from dist.")

    scrubbed = scrub_runtime_user_data(DIST_DIR)
    if scrubbed:
        print(f"Scrubbed {scrubbed} runtime user-data item(s) from dist.")

    # AHK helper uses TraySetIcon(Logo/hotkeys.ico). If missing, reuse Logo/icon-hotkeys.ico.
    logo_dst = DIST_DIR / "Logo"
    hotkeys_ico = logo_dst / "hotkeys.ico"
    icon_hotkeys = logo_dst / "icon-hotkeys.ico"
    if not hotkeys_ico.is_file() and icon_hotkeys.is_file():
        shutil.copy2(icon_hotkeys, hotkeys_ico)
        print("Copied hotkeys.ico (from icon-hotkeys.ico for global hotkeys tray icon)")

    # Strip unused Qt WebEngine locales (keep only en-US.pak) to reduce size
    try:
        from strip_webengine_locales import strip_webengine_locales
        removed, freed = strip_webengine_locales(DIST_DIR)
        if removed:
            print(f"Stripped {removed} WebEngine locale(s), freed {freed / (1024*1024):.1f} MB.")
    except Exception as e:
        print(f"Warning: Could not strip WebEngine locales: {e}", file=sys.stderr)

    # Helper is built with --distpath into DIST_DIR by Build_Pyinstaller_EXE.bat; if you build
    # manually without --distpath, PyInstaller drops update_helper.exe in dist/ and we copy it.
    helper_dst = DIST_DIR / "update_helper.exe"
    helper_src_root = APP_ROOT / "dist" / "update_helper.exe"
    if helper_dst.is_file():
        print("update_helper.exe present in app dist folder.")
    elif helper_src_root.is_file():
        shutil.copy2(helper_src_root, helper_dst)
        print("Copied update_helper.exe from dist/ into app folder.")
    else:
        print(
            "Warning: update_helper.exe not found. Build with Build_Pyinstaller_EXE.bat or:\n"
            "  pyinstaller update_helper.spec --noconfirm --distpath \"dist/Beni's Bandcamp Player\"",
            file=sys.stderr,
        )

    enrich_dst = DIST_DIR / "enrich_helper.exe"
    enrich_src_root = APP_ROOT / "dist" / "enrich_helper.exe"
    if enrich_dst.is_file():
        print("enrich_helper.exe present in app dist folder.")
    elif enrich_src_root.is_file():
        shutil.copy2(enrich_src_root, enrich_dst)
        print("Copied enrich_helper.exe from dist/ into app folder.")
    else:
        print(
            "Warning: enrich_helper.exe not found. Build with Build_Pyinstaller_EXE.bat or:\n"
            "  pyinstaller enrich_helper.spec --noconfirm --distpath \"dist/Beni's Bandcamp Player\"",
            file=sys.stderr,
        )

    _verify_dist_sanity()
    print("Done. App files are in dist/Beni's Bandcamp Player/ (exe root).")
    return 0


if __name__ == "__main__":
    sys.exit(main())
