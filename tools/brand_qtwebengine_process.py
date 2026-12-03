#!/usr/bin/env python3
"""
Post-build branding helper for QtWebEngineProcess.exe (Windows).

Why:
    Windows Volume Mixer often shows the process that owns the audio session.
    For QWebEngine playback this is typically QtWebEngineProcess.exe, not the
    main app executable.

What this script does:
    - Finds QtWebEngineProcess.exe under a PyInstaller dist folder
    - Applies icon + version strings using rcedit (if available)
    - Falls back cleanly with guidance when rcedit is unavailable

Usage:
    python tools/brand_qtwebengine_process.py
    python tools/brand_qtwebengine_process.py --dist "dist/Beni's Bandcamp Player"
"""

from __future__ import annotations

import argparse
import os
import shutil
import subprocess
import sys
import urllib.request
from pathlib import Path


APP_ID = "bshurikan.BeniBandcampPlayer"
PRODUCT_NAME = "Beni's Bandcamp Player"
FILE_DESCRIPTION = "Beni's Bandcamp Player"
COMPANY_NAME = "bshurikan"
ORIGINAL_FILENAME = "QtWebEngineProcess.exe"
RCEDIT_DOWNLOAD_URL = "https://github.com/electron/rcedit/releases/download/v2.0.0/rcedit-x64.exe"


def _find_qtwebengine_process(dist_dir: Path) -> Path | None:
    candidates = list(dist_dir.glob("**/QtWebEngineProcess.exe"))
    if not candidates:
        return None
    # Prefer the common PyInstaller runtime location first when present.
    preferred = [p for p in candidates if "_internal" in {x.lower() for x in p.parts}]
    return (preferred[0] if preferred else candidates[0]).resolve()


def _find_rcedit() -> str | None:
    env_path = os.environ.get("RCEDIT_EXE", "").strip()
    if env_path and Path(env_path).is_file():
        return env_path

    for name in ("rcedit-x64.exe", "rcedit.exe", "rcedit"):
        p = shutil.which(name)
        if p:
            return p

    # Optional conventional local tool drop.
    local = Path(__file__).resolve().parents[1] / "tools" / "bin" / "rcedit-x64.exe"
    if local.is_file():
        return str(local)
    return None


def _auto_download_rcedit_if_missing(root: Path) -> str | None:
    """Download rcedit into tools/bin when not already available."""
    existing = _find_rcedit()
    if existing:
        return existing
    target_dir = root / "tools" / "bin"
    target_dir.mkdir(parents=True, exist_ok=True)
    target_file = target_dir / "rcedit-x64.exe"
    try:
        print(f"[brand] rcedit not found; downloading from {RCEDIT_DOWNLOAD_URL}")
        urllib.request.urlretrieve(RCEDIT_DOWNLOAD_URL, str(target_file))
        if target_file.is_file() and target_file.stat().st_size > 0:
            print(f"[brand] Downloaded rcedit to: {target_file}")
            return str(target_file)
    except Exception as exc:
        print(f"[brand] Auto-download failed: {exc}", file=sys.stderr)
    return _find_rcedit()


def _run(cmd: list[str]) -> subprocess.CompletedProcess:
    return subprocess.run(cmd, check=False, capture_output=True, text=True)


def _set_with_rcedit(rcedit_exe: str, target_exe: Path, icon_path: Path, version: str) -> bool:
    steps = [
        [rcedit_exe, str(target_exe), "--set-icon", str(icon_path)],
        [rcedit_exe, str(target_exe), "--set-version-string", "FileDescription", FILE_DESCRIPTION],
        [rcedit_exe, str(target_exe), "--set-version-string", "ProductName", PRODUCT_NAME],
        [rcedit_exe, str(target_exe), "--set-version-string", "CompanyName", COMPANY_NAME],
        [rcedit_exe, str(target_exe), "--set-version-string", "OriginalFilename", ORIGINAL_FILENAME],
        [rcedit_exe, str(target_exe), "--set-version-string", "InternalName", APP_ID],
        [rcedit_exe, str(target_exe), "--set-file-version", version],
        [rcedit_exe, str(target_exe), "--set-product-version", version],
    ]
    ok = True
    for cmd in steps:
        proc = _run(cmd)
        if proc.returncode != 0:
            ok = False
            print(f"[brand] command failed ({proc.returncode}): {' '.join(cmd)}", file=sys.stderr)
            if proc.stderr.strip():
                print(proc.stderr.strip(), file=sys.stderr)
    return ok


def main() -> int:
    parser = argparse.ArgumentParser(description="Brand QtWebEngineProcess.exe for Windows Volume Mixer.")
    parser.add_argument(
        "--dist",
        default="dist/Beni's Bandcamp Player",
        help="Path to dist root (default: dist/Beni's Bandcamp Player)",
    )
    parser.add_argument(
        "--icon",
        default="Logo/icon.ico",
        help="Icon path to apply (default: Logo/icon.ico)",
    )
    parser.add_argument(
        "--version",
        default="4.0.0.0",
        help="File/product version for resource metadata (default: 4.0.0.0)",
    )
    parser.add_argument(
        "--auto-download-rcedit",
        action="store_true",
        help="Auto-download rcedit into tools/bin when missing.",
    )
    args = parser.parse_args()

    root = Path(__file__).resolve().parents[1]
    dist_dir = (root / args.dist).resolve() if not Path(args.dist).is_absolute() else Path(args.dist)
    icon_path = (root / args.icon).resolve() if not Path(args.icon).is_absolute() else Path(args.icon)

    if sys.platform != "win32":
        print("[brand] Skipped: Windows-only step.")
        return 0

    if not dist_dir.is_dir():
        print(f"[brand] Skipped: dist folder not found: {dist_dir}", file=sys.stderr)
        return 0

    if not icon_path.is_file():
        print(f"[brand] Skipped: icon file not found: {icon_path}", file=sys.stderr)
        return 0

    target_exe = _find_qtwebengine_process(dist_dir)
    if not target_exe:
        print("[brand] Skipped: QtWebEngineProcess.exe not found under dist.", file=sys.stderr)
        return 0

    rcedit_exe = _find_rcedit()
    if not rcedit_exe and args.auto_download_rcedit:
        rcedit_exe = _auto_download_rcedit_if_missing(root)
    if not rcedit_exe:
        print("[brand] Skipped: rcedit not found. Set RCEDIT_EXE or add rcedit-x64.exe to PATH.", file=sys.stderr)
        print("[brand] Tip: place rcedit-x64.exe at tools/bin/rcedit-x64.exe", file=sys.stderr)
        return 0

    print(f"[brand] Branding: {target_exe}")
    if _set_with_rcedit(rcedit_exe, target_exe, icon_path, args.version):
        print("[brand] Success: QtWebEngineProcess.exe resources updated.")
    else:
        print("[brand] Completed with errors (some resource writes failed).", file=sys.stderr)
    # Keep this non-fatal for build pipelines; branding is a best-effort enhancement.
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

