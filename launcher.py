"""
Bandcamp Mini Player - Launcher
Self-contained launcher that bundles Python and auto-updates the main script.
"""

# Launcher version (update this when releasing a new launcher.exe)
__version__ = "4.2.1"

import sys
import os
import threading
import time
import runpy
import subprocess
from pathlib import Path
import json
import shutil

# Keep these in sync with modules/app_constants.py — do NOT import modules here.
# The frozen exe may ship a partial bundled ``modules`` package (worker entrypoints).
# Importing it at launcher startup caches that incomplete package in sys.modules and
# then ``bandcamp_pl_gui`` fails with ``No module named 'modules.qt_compat'`` (etc.).
APP_DISPLAY_NAME = "Bandcamp Mini Player"
APP_EXE_NAME = "Beni's Bandcamp Player.exe"
GITHUB_OWNER = "bshurikan"
GITHUB_REPO = "Bandcamp-Mini-Player"

# GitHub repository information
REPO_OWNER = GITHUB_OWNER
REPO_NAME = GITHUB_REPO
SCRIPT_NAME = "bandcamp_pl_gui.py"
# Packaged exe basename stays legacy until the next installer release.
LAUNCHER_EXE_NAME = APP_EXE_NAME


def _prefer_on_disk_modules() -> None:
    """Prefer exe-root ``modules/`` over any partial PyInstaller-bundled copy.

    App files are copied beside the exe by ``copy_app_to_dist.py``. Worker modes and
    the main GUI must import that full tree — not the subset collected into PYZ.
    """
    launcher_dir_str = str(LAUNCHER_DIR)
    # Keep app root at sys.path[0] (ahead of _MEIPASS / _internal).
    sys.path[:] = [p for p in sys.path if p != launcher_dir_str]
    sys.path.insert(0, launcher_dir_str)
    for name in list(sys.modules):
        if name == "modules" or name.startswith("modules."):
            del sys.modules[name]

# Get launcher directory (where launcher.exe is located)
if hasattr(sys, 'frozen'):
    # Running as PyInstaller bundle. App files (script, modules, Logo, etc.) live in exe root, not in bundle.
    LAUNCHER_DIR = Path(sys.executable).parent
    BUNDLED_SCRIPT = None  # App files are not bundled; they are copied to dist root by copy_app_to_dist.py
else:
    # Running as script
    LAUNCHER_DIR = Path(__file__).resolve().parent
    BUNDLED_SCRIPT = None

SCRIPT_PATH = LAUNCHER_DIR / SCRIPT_NAME
SETTINGS_FILE = LAUNCHER_DIR / "launcher_settings.json"
UPDATE_STATUS_FILE = LAUNCHER_DIR / "update_status.json"
UPDATE_DOWNLOAD_FLAG = LAUNCHER_DIR / "update_download_flag.json"  # Flag file to trigger download from GUI
LAUNCHER_EXE_PATH = Path(sys.executable) if hasattr(sys, 'frozen') else None


def _windows_version_supported():
    """Return True if Windows version is supported (Windows 10 or later). Qt 6 / PySide6 officially requires Windows 10+."""
    if sys.platform != 'win32':
        return True
    try:
        v = sys.getwindowsversion()
        # Windows 10 = major 10; Windows 7 = 6.1, 8 = 6.2, 8.1 = 6.3
        return v.major >= 10
    except Exception:
        return True  # If we can't detect, allow launch and let Qt fail with its own error


def show_error_dialog(title, message, details=None):
    """Show an error dialog, trying multiple methods to ensure it's visible.
    
    Args:
        title: Dialog title
        message: Main error message
        details: Optional detailed error information (traceback, etc.)
    """
    # Try tkinter first (most reliable)
    try:
        import tkinter.messagebox as messagebox
        import tkinter as tk
        
        # Create root window if it doesn't exist (hidden)
        try:
            root = tk._default_root
            if root is None:
                root = tk.Tk()
                root.withdraw()  # Hide the root window
        except:
            root = tk.Tk()
            root.withdraw()
        
        # Combine message and details if provided
        full_message = message
        if details:
            full_message = f"{message}\n\nDetails:\n{details}"
        
        messagebox.showerror(title, full_message)
        return
    except Exception:
        pass  # Fall through to next method
    
    # Try Windows MessageBox as fallback
    try:
        import ctypes
        from ctypes import wintypes
        
        # Combine message and details if provided
        full_message = message
        if details:
            full_message = f"{message}\n\nDetails:\n{details}"
        
        # Truncate if too long (Windows MessageBox has limits)
        if len(full_message) > 1000:
            full_message = full_message[:1000] + "\n\n... (truncated)"
        
        ctypes.windll.user32.MessageBoxW(
            0,
            full_message,
            title,
            0x10 | 0x0  # MB_ICONERROR | MB_OK
        )
        return
    except Exception:
        pass  # Fall through to last resort
    
    # Last resort: try to write to a log file
    try:
        log_file = LAUNCHER_DIR / "crash_log.txt"
        with open(log_file, 'a', encoding='utf-8') as f:
            from datetime import datetime
            f.write(f"\n{'='*60}\n")
            f.write(f"Crash at {datetime.now()}\n")
            f.write(f"Title: {title}\n")
            f.write(f"Message: {message}\n")
            if details:
                f.write(f"Details:\n{details}\n")
            f.write(f"{'='*60}\n")
    except Exception:
        pass  # If even logging fails, we're out of options


def setup_global_exception_handler():
    """Set up global exception handler to catch unhandled exceptions."""
    def exception_handler(exc_type, exc_value, exc_traceback):
        """Handle unhandled exceptions by showing error dialog."""
        if exc_type is KeyboardInterrupt:
            # Don't show dialog for user-initiated interrupts
            sys.exit(0)
        
        try:
            import traceback
            error_msg = f"An unexpected error occurred:\n\n{exc_type.__name__}: {exc_value}"
            traceback_str = ''.join(traceback.format_exception(exc_type, exc_value, exc_traceback))
            
            show_error_dialog(
                f"{APP_DISPLAY_NAME} - Error",
                error_msg,
                traceback_str
            )
        except Exception:
            # If showing error dialog fails, at least try to log it
            try:
                log_file = LAUNCHER_DIR / "crash_log.txt"
                with open(log_file, 'a', encoding='utf-8') as f:
                    from datetime import datetime
                    import traceback
                    f.write(f"\n{'='*60}\n")
                    f.write(f"Fatal crash at {datetime.now()}\n")
                    f.write(f"Exception type: {exc_type.__name__}\n")
                    f.write(f"Exception value: {exc_value}\n")
                    f.write(f"Traceback:\n{''.join(traceback.format_exception(exc_type, exc_value, exc_traceback))}\n")
                    f.write(f"{'='*60}\n")
            except Exception:
                pass
        
        # Exit with error code
        sys.exit(1)
    
    # Set the global exception handler
    sys.excepthook = exception_handler


def get_launcher_version():
    """Get version of the current launcher executable.
    
    Returns:
        Version string if found, None otherwise
    """
    # If running as script (not frozen), return version from this file
    if not hasattr(sys, 'frozen'):
        return __version__
    
    # If running as exe, try to get version from embedded data or file
    try:
        # Try to read version from launcher.py if it exists in the directory
        launcher_py = LAUNCHER_DIR / "launcher.py"
        if launcher_py.exists():
            with open(launcher_py, 'r', encoding='utf-8') as f:
                content = f.read()
                for line in content.split('\n'):
                    if '__version__' in line and '=' in line:
                        version = line.split('=')[1].strip().strip('"').strip("'")
                        return version
    except Exception:
        pass
    
    # Fallback: return embedded version (this is the version compiled into the exe)
    return __version__


def get_local_version():
    """Get version from the script file in the exe directory (app root)."""
    if not SCRIPT_PATH.exists():
        return None
    try:
        with open(SCRIPT_PATH, 'r', encoding='utf-8') as f:
            content = f.read()
            for line in content.split('\n'):
                if '__version__' in line and '=' in line:
                    version = line.split('=')[1].strip().strip('"').strip("'")
                    return version
    except Exception:
        pass
    return None


def get_latest_version():
    """Get latest version by reading directly from main branch file (not from releases)."""
    try:
        import requests
        import re
        # Get version directly from main branch file (not from releases)
        # This way we don't depend on releases being created/updated
        download_url = f"https://raw.githubusercontent.com/{REPO_OWNER}/{REPO_NAME}/main/{SCRIPT_NAME}"
        response = requests.get(download_url, timeout=10)
        response.raise_for_status()
        file_content = response.text
        
        # Extract version from the file
        version_match = re.search(r'__version__\s*=\s*["\']([^"\']+)["\']', file_content)
        if not version_match:
            print("Warning: Could not find version number in main branch file.")
            return None, None, None
        
        latest_version = version_match.group(1)
        
        # Return version, download URL, and None for release_data (not needed anymore)
        return latest_version, download_url, None
    except ImportError:
        print("Warning: 'requests' library not found. Update checking disabled.")
        return None, None, None
    except Exception as e:
        print(f"Error checking for updates: {e}")
        return None, None, None


def compare_versions(version1, version2):
    """Compare two version strings.
    
    Returns:
        -1 if version1 < version2
         0 if version1 == version2
         1 if version1 > version2
    """
    def version_tuple(v):
        parts = []
        for part in v.split('.'):
            try:
                parts.append(int(part))
            except ValueError:
                parts.append(0)
        return tuple(parts)
    
    v1_tuple = version_tuple(version1)
    v2_tuple = version_tuple(version2)
    
    max_len = max(len(v1_tuple), len(v2_tuple))
    v1_tuple = v1_tuple + (0,) * (max_len - len(v1_tuple))
    v2_tuple = v2_tuple + (0,) * (max_len - len(v2_tuple))
    
    if v1_tuple < v2_tuple:
        return -1
    elif v1_tuple > v2_tuple:
        return 1
    else:
        return 0


def write_update_status(message, version=None):
    """Write update status to file for GUI to read.
    
    Appends to existing messages if file exists, otherwise creates new.
    """
    try:
        messages = []
        if UPDATE_STATUS_FILE.exists():
            try:
                with open(UPDATE_STATUS_FILE, 'r', encoding='utf-8') as f:
                    data = json.load(f)
                    messages = data.get("messages", [])
            except Exception:
                messages = []
        
        messages.append({
            "message": message,
            "version": version,
            "timestamp": time.time()
        })
        
        status = {
            "messages": messages,
            "latest_version": version
        }
        with open(UPDATE_STATUS_FILE, 'w', encoding='utf-8') as f:
            json.dump(status, f)
    except Exception:
        pass  # Don't fail if we can't write status


def clear_update_status():
    """Clear update status file."""
    try:
        if UPDATE_STATUS_FILE.exists():
            UPDATE_STATUS_FILE.unlink()
    except Exception:
        pass


def download_script(download_url, expected_version=None):
    """Download the latest script from GitHub.
    
    Args:
        download_url: URL to download the script from
        expected_version: Expected version string to verify (optional)
    
    Returns:
        Script content as string, or None if error
    """
    try:
        import requests
        import re
        # Only log if we're actually updating (expected_version provided)
        if expected_version:
            write_update_status(f"Downloading v{expected_version} from GitHub...", expected_version)
        response = requests.get(download_url, timeout=30)
        response.raise_for_status()
        script_content = response.text
        
        # Verify the downloaded file's version if expected_version is provided
        if expected_version:
            version_match = re.search(r'__version__\s*=\s*["\']([^"\']+)["\']', script_content)
            if version_match:
                downloaded_version = version_match.group(1)
                if downloaded_version != expected_version:
                    write_update_status(f"DEBUG: Downloaded file version: {downloaded_version}, Expected: {expected_version}", downloaded_version)
                if compare_versions(downloaded_version, expected_version) < 0:
                    write_update_status(f"Warning: Downloaded file version ({downloaded_version}) is older than expected ({expected_version})", downloaded_version)
        
        return script_content
    except Exception as e:
        write_update_status(f"Error downloading script: {e}")
        print(f"Error downloading script: {e}")
        return None


def check_and_update_script(silent=False):
    """Check for updates and download if needed.
    
    Args:
        silent: If True, don't print messages (for background check)
    
    Returns:
        True if update was downloaded, False otherwise
    """
    local_version = get_local_version()
    latest_version, download_url, _ = get_latest_version()
    
    if not latest_version:
        if not silent:
            print("Could not check for updates.")
        return False
    
    # If no local script, download it
    if not local_version:
        if not silent:
            print(f"Downloading script (v{latest_version})...")
        script_content = download_script(download_url, expected_version=latest_version)
        if script_content:
            SCRIPT_PATH.write_text(script_content, encoding='utf-8')
            write_update_status(f"Successfully updated to v{latest_version}!", latest_version)
            if not silent:
                print(f"Downloaded v{latest_version}")
            return True
        clear_update_status()
        return False
    
    # Compare versions
    if compare_versions(latest_version, local_version) > 0:
        if not silent:
            print(f"Update available: v{local_version} -> v{latest_version}")
        script_content = download_script(download_url, expected_version=latest_version)
        if script_content:
            # Create backup
            backup_path = SCRIPT_PATH.with_suffix('.py.backup')
            if SCRIPT_PATH.exists():
                import shutil
                shutil.copy2(SCRIPT_PATH, backup_path)
            
            # Write new version
            SCRIPT_PATH.write_text(script_content, encoding='utf-8')
            write_update_status(f"Successfully updated to v{latest_version}!", latest_version)
            if not silent:
                print(f"Updated to v{latest_version}")
            return True
        clear_update_status()
    elif not silent:
        print(f"Already up to date (v{local_version})")
        clear_update_status()
    
    return False


def run_script_directly():
    """Run the script directly in the current Python process.
    
    Script and app files (modules/, Logo/, etc.) live in the exe directory (app root).
    Python runtime and third-party deps live in _internal.
    """
    if not SCRIPT_PATH.exists():
        show_error_dialog("Error", f"{SCRIPT_NAME} not found in the application folder.\n\nPlease reinstall or run copy_app_to_dist.py after building.")
        return False

    # Qt 6 / PySide6 officially requires Windows 10+. On Windows 7/8 you may see "DLL load failed" / "procedure not found".
    if sys.platform == 'win32' and not _windows_version_supported():
        show_error_dialog(
            "Unsupported Windows Version",
            f"{APP_DISPLAY_NAME} requires Windows 10 or later for official support.\n\n"
            "You are running an older version of Windows. PySide6 (Qt 6) "
            "does not officially support Windows 7 or 8, which can cause the error:\n"
            "\"DLL load failed while importing QtWidgets: The specified procedure could not be found.\"\n\n"
            "Some users run on Windows 7 with extra system compatibility patches; that is not guaranteed.\n"
            "Please upgrade to Windows 10 or 11 for the best experience."
        )
        return False

    try:
        if hasattr(sys, 'frozen') and sys.platform == 'win32':
            try:
                import ctypes
                kernel32 = ctypes.windll.kernel32
                hwnd = kernel32.GetConsoleWindow()
                if hwnd:
                    kernel32.FreeConsole()
            except Exception:
                pass

        os.environ['BANDCAMP_PLAYER_LAUNCHER'] = '1'
        # Match App_Launch.bat: ensure inherited DEBUG/LIGHT_DEBUG from a parent shell cannot
        # enable verbose code paths in the .exe (console is already hidden; this avoids extra CPU).
        os.environ['DEBUG'] = '0'
        os.environ['LIGHT_DEBUG'] = '0'
        launcher_version = get_launcher_version()
        if launcher_version:
            os.environ['BANDCAMP_PLAYER_LAUNCHER_VERSION'] = launcher_version
        os.environ['BANDCAMP_PLAYER_APP_ROOT'] = str(LAUNCHER_DIR)

        # App-root modules must win over any partial PYZ copy collected for workers.
        _prefer_on_disk_modules()
        if hasattr(sys, 'frozen') and hasattr(sys, '_MEIPASS'):
            internal = str(Path(sys._MEIPASS))
            if internal in sys.path:
                sys.path.remove(internal)
            # After app root — runtime/deps only; never ahead of on-disk modules/.
            sys.path.insert(1, internal)

        original_cwd = os.getcwd()
        os.chdir(LAUNCHER_DIR)
        try:
            runpy.run_path(str(SCRIPT_PATH), run_name='__main__')
            return True
        finally:
            os.chdir(original_cwd)
            
    except Exception as e:
        # If direct execution fails, show error using our error dialog function
        import traceback
        error_msg = f"Error launching script:\n{str(e)}"
        traceback_str = traceback.format_exc()
        show_error_dialog("Launch Error", error_msg, traceback_str)
        return False


# Installing dialog removed - was causing blank window issues
# Extraction now happens silently before GUI is created


def main():
    """Main launcher entry point."""
    # Worker modes must never run the full GUI / single-instance path. The frozen exe is
    # re-invoked as the packaged exe --iv-canvas / --helper; dispatch before runpy.
    if "--iv-canvas" in sys.argv:
        _prefer_on_disk_modules()
        from modules.iv_canvas_main import run as _run_iv_canvas

        raise SystemExit(_run_iv_canvas(sys.argv[1:]))
    if "--overlay-spinner" in sys.argv:
        _prefer_on_disk_modules()
        from modules.overlay_spinner_main import run as _run_overlay_spinner

        raise SystemExit(_run_overlay_spinner(sys.argv[1:]))
    if "--helper" in sys.argv:
        _prefer_on_disk_modules()
        from modules.helper_main import run as _run_helper

        raise SystemExit(_run_helper(sys.argv[1:]))

    # Set up global exception handler FIRST (before hiding console)
    # This ensures errors are shown even when console is hidden
    setup_global_exception_handler()
    
    # Hide console window immediately if running as frozen exe
    # This must happen early, but after exception handler setup
    if hasattr(sys, 'frozen') and sys.platform == 'win32':
        try:
            import ctypes
            kernel32 = ctypes.windll.kernel32
            hwnd = kernel32.GetConsoleWindow()
            if hwnd:
                # Free the console completely (removes it entirely)
                kernel32.FreeConsole()
        except Exception:
            pass  # Silently fail if console hiding doesn't work
    
    # App files (script, modules, Logo, etc.) live in exe root; copied there by copy_app_to_dist.py after build.

    # Launch the script from exe directory (app root).
    # Update checks (manifest vs GUI __version__, Update Helper, release page) run inside
    # PlayerWindow._check_for_updates_background when auto-check is enabled — not here, so we
    # do not show a second tkinter "launcher" dialog before the Qt UI is ready.

    def check_download_flag():
        """Check if GUI requested download and process it."""
        if UPDATE_DOWNLOAD_FLAG.exists():
            try:
                with open(UPDATE_DOWNLOAD_FLAG, 'r', encoding='utf-8') as f:
                    flag_data = json.load(f)
                    if flag_data.get('download', False):
                        # User approved download - proceed with update
                        check_and_update_script(silent=True)
                    # Clean up flag file
                    UPDATE_DOWNLOAD_FLAG.unlink()
            except Exception:
                # If flag file is invalid, just delete it
                try:
                    UPDATE_DOWNLOAD_FLAG.unlink()
                except:
                    pass
    
    # Check for download flag periodically (every 2 seconds)
    def monitor_download_flag():
        while True:
            # No need to poll aggressively; user-triggered updates are infrequent.
            time.sleep(5)
            check_download_flag()
    
    # Start flag monitor in background
    flag_monitor_thread = threading.Thread(target=monitor_download_flag, daemon=True)
    flag_monitor_thread.start()
    
    # Launch the script (from exe dir or _internal; no extraction)
    launch_script()


def launch_script():
    """Launch the main script directly in the current Python process (self-contained)."""
    if not SCRIPT_PATH.exists():
        show_error_dialog(
            "Error",
            f"{SCRIPT_NAME} not found!\n\nPlease ensure the script is downloaded."
        )
        return
    
    # Run the script directly in the current embedded Python process
    success = run_script_directly()
    
    # If script completes, exit launcher
    if success:
        sys.exit(0)
    else:
        sys.exit(1)


if __name__ == "__main__":
    try:
        main()
    except Exception as e:
        # Catch any errors during main() execution
        # This is a fallback in case the global exception handler wasn't set up yet
        try:
            setup_global_exception_handler()
            show_error_dialog(
                "Fatal Error",
                f"Failed to start {APP_DISPLAY_NAME}:\n\n{str(e)}",
                str(e)
            )
        except Exception:
            # Last resort: try to write to log file
            try:
                log_file = Path(__file__).parent / "crash_log.txt" if not hasattr(sys, 'frozen') else LAUNCHER_DIR / "crash_log.txt"
                with open(log_file, 'a', encoding='utf-8') as f:
                    from datetime import datetime
                    import traceback
                    f.write(f"\n{'='*60}\n")
                    f.write(f"Fatal startup crash at {datetime.now()}\n")
                    f.write(f"Error: {str(e)}\n")
                    f.write(f"Traceback:\n{traceback.format_exc()}\n")
                    f.write(f"{'='*60}\n")
            except Exception:
                pass
        sys.exit(1)
