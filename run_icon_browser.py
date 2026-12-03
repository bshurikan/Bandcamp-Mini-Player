#!/usr/bin/env python3
"""
Launcher for QtAwesome icon browser. Minimizes the console on launch (like the main app)
and exits when the browser is closed, so the terminal closes too.
Run from Icon_Browser.bat; no .vbs needed.
"""
import os
import sys
import subprocess
from pathlib import Path


def _minimize_console():
    """Minimize the console window on Windows (same approach as bandcamp_pl_gui / player_window)."""
    try:
        if sys.platform == "win32":
            import ctypes
            kernel32 = ctypes.windll.kernel32
            user32 = ctypes.windll.user32
            hwnd = kernel32.GetConsoleWindow()
            if hwnd:
                user32.ShowWindow(hwnd, 6)  # SW_MINIMIZE = 6
    except Exception:
        pass


def main():
    # Run from the same directory as this script (so Python/env is consistent)
    script_dir = Path(__file__).resolve().parent
    os.chdir(script_dir)

    _minimize_console()

    result = subprocess.run(
        [sys.executable, "-m", "qtawesome.icon_browser"],
        cwd=script_dir,
    )
    sys.exit(result.returncode)


if __name__ == "__main__":
    main()
