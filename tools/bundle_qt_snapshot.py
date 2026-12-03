#!/usr/bin/env python3
"""
Compare Qt / Python stacks: "golden" PyInstaller onedir vs this interpreter.

On a machine where the PyInstaller launcher looks fine but App_Launch.bat (or `python
bandcamp_pl_gui.py`) misbehaves, the usual cause is different PySide6/Qt DLLs, not
different .py files. This script prints versions from:

  * This process: sys.executable + importlib.metadata for key packages
  * Optional --bundle PATH: a PyInstaller onedir root (e.g. dist/Beni's Bandcamp Player) or its _internal

Usage (from repo root):

  python tools/bundle_qt_snapshot.py
  python tools/bundle_qt_snapshot.py --bundle "D:\\path\\to\\old\\Beni's Bandcamp Player"
  python tools/bundle_qt_snapshot.py --gui

If you ``cd`` into a built app folder (the one that contains ``_internal`` next to the launcher .exe) and
run this script with no ``--bundle``/``--gui``, it uses the current directory as the bundle.

No network access required. Safe to run on any copy of an old compile.
"""

from __future__ import annotations

import argparse
import re
import struct
import sys
from pathlib import Path


def _parse_metadata(text: str) -> dict[str, str]:
    out: dict[str, str] = {}
    for line in text.splitlines():
        if line.startswith(("Name: ", "Version: ")):
            k, _, v = line.partition(": ")
            out[k.strip()] = v.strip()
    return out


def _scan_dist_infos(internal: Path) -> list[tuple[str, str]]:
    rows: list[tuple[str, str]] = []
    if not internal.is_dir():
        return rows
    for meta in sorted(internal.glob("*.dist-info/METADATA")):
        try:
            data = _parse_metadata(meta.read_text(encoding="utf-8", errors="replace"))
        except OSError:
            continue
        name = data.get("Name", meta.parent.name.split("-", 1)[0])
        ver = data.get("Version", "?")
        rows.append((name, ver))
    rows.sort(key=lambda r: r[0].lower())
    return rows


def _resolve_internal(bundle: Path) -> Path:
    """Accept onedir root (folder with _internal next to launcher .exe) or …/_internal."""
    b = bundle.resolve()
    if b.name == "_internal" and b.is_dir():
        return b
    internal = b / "_internal"
    return internal


def _print_section(title: str) -> None:
    print()
    print("=" * len(title))
    print(title)
    print("=" * len(title))


def _current_interpreter_versions() -> None:
    _print_section("This interpreter (e.g. App_Launch.bat / `python bandcamp_pl_gui.py`)")
    print(f"sys.executable: {sys.executable}")
    print(f"sys.version:    {sys.version.splitlines()[0]}")
    try:
        from importlib.metadata import PackageNotFoundError, version
    except ImportError:
        print("importlib.metadata missing (unexpected on supported Pythons)")
        return

    names = (
        "PySide6",
        "PySide6-Qt6",
        "PySide6-WebEngine",
        "PySide6-WebEngine-Qt6",
        "PySide6-Qt6-WebEngine",
        "numpy",
        "scipy",
        "qtawesome",
    )
    for name in names:
        try:
            print(f"  {name:28} {version(name)}")
        except PackageNotFoundError:
            print(f"  {name:28} (not installed)")


def _dist_info_dir_count(internal: Path) -> int:
    if not internal.is_dir():
        return 0
    return sum(1 for _ in internal.glob("*.dist-info") if _.is_dir())


def _windows_file_version(path: Path) -> str | None:
    """Best-effort FileVersion/ProductVersion from a PE file (Windows)."""
    if sys.platform != "win32" or not path.is_file():
        return None
    try:
        import ctypes
        from ctypes import wintypes

        d = ctypes.windll.version
        fn = str(path)
        sz = d.GetFileVersionInfoSizeW(fn, None)
        if sz == 0:
            return None
        buf = ctypes.create_string_buffer(sz)
        if not d.GetFileVersionInfoW(fn, 0, sz, buf):
            return None
        ulen = wintypes.UINT(0)
        block = ctypes.c_void_p()
        if not d.VerQueryValueW(buf, r"\VarFileInfo\Translation", ctypes.byref(block), ctypes.byref(ulen)):
            return None
        if ulen.value < 4:
            return None
        raw = ctypes.string_at(block, ulen.value)
        lang, cp = struct.unpack("<HH", raw[:4])
        hexstr = f"{lang:04X}{cp:04X}"

        def query(key: str) -> str:
            sub = rf"\StringFileInfo\{hexstr}\{key}"
            p = ctypes.c_void_p()
            ln = wintypes.UINT(0)
            if not d.VerQueryValueW(buf, sub, ctypes.byref(p), ctypes.byref(ln)) or ln.value < 2:
                return ""
            return ctypes.wstring_at(p)

        fv, pv = query("FileVersion"), query("ProductVersion")
        if fv and pv and fv.strip() != pv.strip():
            return f"{fv.strip()}  (product {pv.strip()})"
        return (fv or pv or "").strip() or None
    except Exception:
        return None


def _bundle_qt_dll_versions(internal: Path) -> None:
    """When dist-info is missing or filtered, PE version strings still identify the Qt build."""
    if sys.platform != "win32":
        return
    candidates = [
        internal / "PySide6" / "Qt6" / "bin" / "Qt6Core.dll",
        internal / "PySide6" / "Qt6" / "bin" / "Qt6Gui.dll",
        internal / "PySide6" / "Qt6" / "bin" / "Qt6Widgets.dll",
        internal / "PySide6" / "Qt6" / "plugins" / "platforms" / "qwindows.dll",
    ]
    printed = False
    for dll in candidates:
        if not dll.is_file():
            continue
        ver = _windows_file_version(dll)
        rel = dll.relative_to(internal)
        label = str(rel).replace("\\", "/")
        if ver:
            print(f"  {label:40} {ver}")
            printed = True
        else:
            print(f"  {label:40} (present, version read failed)")
            printed = True
    if not printed and (internal / "PySide6").is_dir():
        print("  (PySide6/ tree exists but expected Qt6 bin DLLs not found at usual paths)")


def _try_qt_runtime_strings() -> None:
    """Only works when PySide6 is importable in *this* interpreter."""
    try:
        from PySide6.QtCore import qVersion
        from PySide6 import __version__ as PYSIDE_VERSION_STR

        QT_VERSION_STR = qVersion()
    except Exception as e:  # noqa: BLE001 — diagnostic script
        print(f"  (PySide6 not importable here: {e})")
        return
    print(f"  {'QT_VERSION_STR':28} {QT_VERSION_STR}")
    print(f"  {'PYSIDE_VERSION_STR':28} {PYSIDE_VERSION_STR}")


def _bundle_report(bundle: Path) -> None:
    internal = _resolve_internal(bundle)
    _print_section(f"Bundled layout: {internal}")
    if not internal.is_dir():
        print(f"ERROR: not a directory: {internal}")
        print("Pass the folder that contains _internal (PyInstaller onedir root), or _internal itself.")
        return

    n_dirs = _dist_info_dir_count(internal)
    print(f"  {('dist-info package dirs'):40} {n_dirs}")

    rows = _scan_dist_infos(internal)
    if not rows and n_dirs > 0:
        print("  (METADATA missing or unreadable under *.dist-info — try --all or check folder permissions.)")

    interesting = re.compile(
        r"^(PySide6|numpy|scipy|qtawesome|PySide6-Qt6|PySide6-WebEngine)",
        re.IGNORECASE,
    )
    shown = 0
    if rows:
        for name, ver in rows:
            if interesting.match(name):
                print(f"  {name:40} {ver}")
                shown += 1
        other = sum(1 for n, _ in rows if not interesting.match(n))
        if other and shown:
            print(f"  … plus {other} other dist-info packages (use --all to dump every dist-info)")
        elif other and not shown:
            print(
                f"  (No PySide6/numpy/scipy/qtawesome names in parsed METADATA; {other} other dist-info rows.)"
                f"  Run with --all to list names, or see DLL versions below."
            )
    elif not rows and n_dirs == 0:
        print("No *.dist-info/ under _internal (unusual for a full PyInstaller onedir).")

    # PE versions work even when wheel METADATA was stripped or uses unexpected Name: lines
    _bundle_qt_dll_versions(internal)

    # Embedded CPython in PyInstaller has no separate python.exe; DLL hints only on Windows
    if sys.platform == "win32":
        for dll in ("python3.dll", "python311.dll", "python312.dll", "python313.dll"):
            p = internal / dll
            if p.is_file():
                pv = _windows_file_version(p)
                extra = f"  ({pv})" if pv else ""
                print(f"  {'(embedded)':40} {p.name} present{extra}")
                break


def _bundle_from_cwd_if_dist_layout() -> Path | None:
    """If cwd looks like a PyInstaller onedir root, use it as --bundle."""
    cwd = Path.cwd().resolve()
    if (cwd / "_internal").is_dir():
        return cwd
    return None


def _pick_bundle_folder_gui(initial: Path | None) -> Path | None:
    """Tk folder dialog; returns None if cancelled or invalid."""
    try:
        import tkinter as tk
        from tkinter import filedialog, messagebox
    except Exception as e:  # noqa: BLE001
        print(f"ERROR: tkinter not available ({e}). Install Python with tcl/tk or use --bundle PATH.")
        return None

    root = tk.Tk()
    root.withdraw()
    try:
        root.attributes("-topmost", True)
    except Exception:
        pass
    initialdir = str(initial.resolve()) if initial and initial.is_dir() else None
    picked = filedialog.askdirectory(
        title="Select app folder (must contain _internal next to the launcher .exe)",
        mustexist=True,
        initialdir=initialdir,
    )
    root.destroy()
    if not picked:
        return None
    path = Path(picked)
    if not _resolve_internal(path).is_dir():
        try:
            messagebox.showerror(
                "Bundle Qt snapshot",
                "That folder does not contain an _internal directory.\n"
                "Choose the folder that has the launcher .exe and _internal inside it.",
            )
        except Exception:
            pass
        return None
    return path


def _bundle_report_all(bundle: Path) -> None:
    internal = _resolve_internal(bundle)
    _print_section(f"All dist-info in bundle: {internal}")
    if not internal.is_dir():
        return
    print(f"  {('dist-info package dirs'):40} {_dist_info_dir_count(internal)}")
    rows = _scan_dist_infos(internal)
    if not rows:
        print("  (no rows parsed from METADATA)")
    for name, ver in rows:
        print(f"  {name:40} {ver}")
    _bundle_qt_dll_versions(internal)


def main() -> int:
    p = argparse.ArgumentParser(description="Compare PyInstaller bundle vs current Qt/Python env.")
    p.add_argument(
        "--bundle",
        type=Path,
        help="Path to PyInstaller onedir root (folder with _internal) or to _internal directly",
    )
    p.add_argument(
        "--gui",
        action="store_true",
        help="Open a folder picker to choose the built app folder (contains _internal)",
    )
    p.add_argument("--all", action="store_true", help="With --bundle, list every dist-info package")
    args = p.parse_args()

    bundle: Path | None = None
    bundle_source = ""

    if args.gui:
        bundle = _pick_bundle_folder_gui(args.bundle)
        if bundle is None:
            print("No folder selected (or selection invalid).")
            return 1
        bundle_source = f"folder picker → {bundle}"
    elif args.bundle is not None:
        bundle = args.bundle
        bundle_source = f"--bundle {bundle}"
    else:
        bundle = _bundle_from_cwd_if_dist_layout()
        if bundle is not None:
            bundle_source = f"current directory (auto) → {bundle}"

    _current_interpreter_versions()
    print()
    _try_qt_runtime_strings()

    if bundle is not None:
        if bundle_source:
            print()
            print(f"(Using bundled snapshot source: {bundle_source})")
        if args.all:
            _bundle_report_all(bundle)
        else:
            _bundle_report(bundle)
    elif args.all:
        print("\n(No --bundle / not run from a folder with _internal: skipping bundled layout section.)")

    _print_section("What to do with this")
    print(
        "1. Save the old \"good\" PyInstaller app folder somewhere permanent (zip is fine).\n"
        "2. On the problem PC, run this script twice: (a) no bundle, (b) --bundle, --gui, or cd into that folder and run again.\n"
        "3. Align dev to the bundle: same PySide6 / PySide6-Qt6 / WebEngine wheel versions in a venv, or always test with the .exe.\n"
        "4. If versions match but UI still differs, compare Windows scale/DPI, GPU driver, and Qt env vars "
        "(QT_OPENGL, QT_SCALE_FACTOR) - bandcamp_pl_gui logs some of these at startup when logging is enabled."
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
