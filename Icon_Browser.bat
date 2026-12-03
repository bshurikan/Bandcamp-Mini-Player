@echo off
REM ============================================================================
REM QtAwesome Icon Browser Launcher
REM ============================================================================
REM Launches the icon browser via run_icon_browser.py so the console minimizes
REM on launch and closes when the browser is closed (same approach as main app).
REM ============================================================================

cd /d "%~dp0"

REM Check if Python is available
python --version >nul 2>&1
if errorlevel 1 (
    echo ERROR: Python is not installed or not in PATH
    echo Please install Python 3.11 or later
    if not defined ICON_BROWSER_HIDDEN pause
    exit /b 1
)

REM Ensure qtawesome is available (check only; launcher will run the browser)
python -c "import qtawesome" 2>nul
if errorlevel 1 (
    echo QtAwesome not found. Attempting to install...
    python -m pip install qtawesome --quiet
    if errorlevel 1 (
        echo ERROR: Failed to install qtawesome. Please run: pip install qtawesome
        if not defined ICON_BROWSER_HIDDEN pause
        exit /b 1
    )
)

REM Launcher minimizes console and runs browser; terminal closes when browser closes
python run_icon_browser.py
if errorlevel 1 (
    echo ERROR: Icon browser failed to start.
    if not defined ICON_BROWSER_HIDDEN pause
    exit /b 1
)

