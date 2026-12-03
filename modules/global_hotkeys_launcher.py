"""
Start/stop the Bandcamp Mini Player global hotkeys helper (Windows only).

Looks for bandcamp_player_hotkeys.exe or bandcamp_player_hotkeys.ahk next to settings.json
(same directory as the main app / portable install).

Override AutoHotkey path: environment variable BANDCAMP_AUTOHOTKEY_EXE (full path to AutoHotkey v2 executable).
"""

from __future__ import annotations

import logging
import os
import shutil
import subprocess
import sys
from pathlib import Path

logger = logging.getLogger(__name__)

AHK_SCRIPT_NAME = "bandcamp_player_hotkeys.ahk"
EXE_NAME = "bandcamp_player_hotkeys.exe"


def _find_autohotkey_v2_exe() -> Path | None:
    env = (os.environ.get("BANDCAMP_AUTOHOTKEY_EXE") or "").strip().strip('"')
    if env:
        p = Path(env)
        if p.is_file():
            return p
    for name in ("AutoHotkey64.exe", "AutoHotkey32.exe", "AutoHotkey.exe"):
        found = shutil.which(name)
        if found:
            return Path(found)
    for base in (
        os.environ.get("ProgramFiles", r"C:\Program Files"),
        os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)"),
    ):
        if not base:
            continue
        for sub in (
            r"AutoHotkey\v2\AutoHotkey64.exe",
            r"AutoHotkey\v2\AutoHotkey.exe",
            r"AutoHotkey\AutoHotkey64.exe",
            r"AutoHotkey\AutoHotkey.exe",
        ):
            p = Path(base) / sub
            if p.is_file():
                return p
    return None


def _popen_kwargs_windows() -> dict:
    if sys.platform != "win32":
        return {}
    # Hide console window for CLI-based AutoHotkey
    si = subprocess.STARTUPINFO()
    si.dwFlags |= subprocess.STARTF_USESHOWWINDOW
    si.wShowWindow = getattr(subprocess, "SW_HIDE", 0)
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    return {"startupinfo": si, "creationflags": flags}


def terminate_helper_process(
    proc: subprocess.Popen | None, *, wait_timeout: float = 4.0
) -> None:
    """Stop a tracked hotkeys helper.

    ``wait_timeout`` defaults to 4s for settings toggles; pass ~0.25s on app shutdown so
    close doesn't stall when the helper is slow to exit.
    """
    if proc is None:
        return
    try:
        if proc.poll() is not None:
            return
        proc.terminate()
        try:
            proc.wait(timeout=max(0.05, float(wait_timeout)))
        except (subprocess.TimeoutExpired, Exception):
            try:
                proc.kill()
            except Exception:
                pass
            try:
                proc.wait(timeout=0.2)
            except Exception:
                pass
    except Exception as e:
        logger.debug("terminate_helper_process: %s", e)


def terminate_all_bandcamp_hotkey_helpers(app_root: Path, tracked_popen: subprocess.Popen | None) -> None:
    """
    Stop any global-hotkeys helper for this install: our Popen handle, then stray .exe / .ahk processes.

    Used when switching between .ahk and .exe or disabling, so the old implementation does not stay running.
    """
    terminate_helper_process(tracked_popen)
    if sys.platform != "win32":
        return
    root = Path(app_root).resolve()
    exe_path = (root / EXE_NAME).resolve()
    ahk_path = (root / AHK_SCRIPT_NAME).resolve()
    ahk_path_lower = str(ahk_path).lower()

    try:
        import psutil
    except ImportError:
        psutil = None

    if psutil is not None:
        for p in psutil.process_iter(["pid", "name", "exe", "cmdline"]):
            try:
                exe = p.info.get("exe") or ""
                name = (p.info.get("name") or "").lower()
                cmdline = p.info.get("cmdline") or []
                cmd_join = " ".join(cmdline).lower()
                hit = False
                if exe:
                    try:
                        if Path(exe).resolve() == exe_path:
                            hit = True
                    except (OSError, ValueError):
                        if name == EXE_NAME.lower():
                            hit = True
                if not hit and "autohotkey" in name and ahk_path_lower in cmd_join:
                    hit = True
                if hit:
                    p.kill()
            except Exception:
                pass
        return

    # No psutil: kill our helper .exe by image name, then try PowerShell for AutoHotkey + this script path.
    try:
        subprocess.run(
            ["taskkill", "/F", "/IM", EXE_NAME, "/T"],
            capture_output=True,
            timeout=15,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    except Exception as e:
        logger.debug("taskkill %s: %s", EXE_NAME, e)
    try:
        root_lit = str(root).replace("'", "''")
        ps = (
            "Get-CimInstance Win32_Process -ErrorAction SilentlyContinue | "
            "Where-Object { $_.CommandLine -and ($_.CommandLine -like '*"
            + AHK_SCRIPT_NAME
            + "*') -and ($_.CommandLine -like '*"
            + root_lit
            + "*') } | "
            "ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }"
        )
        subprocess.run(
            ["powershell", "-NoProfile", "-NonInteractive", "-Command", ps],
            capture_output=True,
            timeout=20,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    except Exception as e:
        logger.debug("PowerShell AHK cleanup: %s", e)


def launch_global_hotkeys_helper(app_root: Path, use_exe: bool) -> tuple[subprocess.Popen | None, str]:
    """
    Start the helper. Returns (Popen or None, error message for logging/UI).
    """
    if sys.platform != "win32":
        return None, "Not Windows"
    root = Path(app_root)
    exe_path = root / EXE_NAME
    ahk_path = root / AHK_SCRIPT_NAME
    if use_exe:
        if not exe_path.is_file():
            return None, f"Missing {EXE_NAME} in {root}"
        cmd = [str(exe_path)]
    else:
        if not ahk_path.is_file():
            return None, f"Missing {AHK_SCRIPT_NAME} in {root}"
        runner = _find_autohotkey_v2_exe()
        if not runner:
            return (
                None,
                "AutoHotkey v2 not found. Install from autohotkey.com or set BANDCAMP_AUTOHOTKEY_EXE to AutoHotkey.exe.",
            )
        cmd = [str(runner), str(ahk_path)]
    kw = _popen_kwargs_windows()
    try:
        p = subprocess.Popen(
            cmd,
            cwd=str(root),
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            close_fds=True,
            **kw,
        )
        return p, ""
    except OSError as e:
        return None, str(e)
