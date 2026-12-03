"""Dependency check and auto-install. Called before PySide6 is imported."""

import sys
import subprocess
from pathlib import Path


def check_and_install_dependencies():
    """Check if dependencies are installed, install if missing."""
    missing_core = []
    missing_optional = []

    try:
        import PySide6
    except ImportError:
        missing_core.append("PySide6")

    try:
        from PySide6.QtWebEngineWidgets import QWebEngineView  # noqa: F401
    except ImportError:
        missing_core.append("PySide6 (QtWebEngine - reinstall: pip install PySide6)")

    # Optional: numpy (fullscreen blurred letterbox and other image processing)
    try:
        import numpy  # noqa: F401
    except ImportError:
        missing_optional.append("numpy")
    # Optional: scipy (fullscreen blurred letterbox in image viewer)
    try:
        from scipy.ndimage import gaussian_filter  # noqa: F401
    except ImportError:
        missing_optional.append("scipy")
    # Optional: curl_cffi (Bandcamp background fetches; without it they hit the Client Challenge)
    try:
        import curl_cffi  # noqa: F401
    except ImportError:
        missing_optional.append("curl_cffi")
    missing = missing_core + missing_optional
    if missing:
        print(f"\nMissing dependencies: {', '.join(missing)}")
        print("Attempting to install automatically...\n")

        # Script dir = app folder (parent of modules/)
        script_dir = Path(__file__).resolve().parent.parent
        requirements_file = script_dir / "requirements.txt"
        try:
            from modules.app_constants import APP_DISPLAY_NAME as _app_name
        except Exception:
            _app_name = "Bandcamp Mini Player"
        if requirements_file.exists():
            try:
                result = subprocess.run(
                    [sys.executable, "-m", "pip", "install", "--upgrade", "-r", str(requirements_file),
                     "--disable-pip-version-check"],
                    check=False
                )
                if result.returncode == 0:
                    print("Dependencies installed successfully!\n")
                    import importlib
                    importlib.invalidate_caches()
                    if missing_core:
                        try:
                            import PySide6
                            from PySide6.QtWebEngineWidgets import QWebEngineView  # noqa: F401
                            print("Core dependencies verified successfully!\n")
                        except ImportError as e:
                            print(f"Warning: Dependencies were installed but import still fails: {e}")
                            print("You may need to restart the script for changes to take effect.\n")
                            if missing_core:
                                print(f"Please restart {_app_name} and try again.")
                                input("Press Enter to exit...")
                                sys.exit(1)
                    if missing_optional and not missing_core:
                        print("Optional dependencies were installed/updated.")
                        print(f"Please restart {_app_name} for them to take effect.\n")
                else:
                    print("Failed to install dependencies automatically.")
                    print("Please run: pip install -r requirements.txt")
                    if missing_core:
                        input("Press Enter to exit...")
                        sys.exit(1)
            except Exception as e:
                print(f"Error installing dependencies: {e}")
                print("Please run: pip install -r requirements.txt")
                if missing_core:
                    input("Press Enter to exit...")
                    sys.exit(1)
        else:
            print("requirements.txt not found!")
            print("Please install dependencies manually.")
            if missing_core:
                input("Press Enter to exit...")
                sys.exit(1)
