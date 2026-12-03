@echo off
REM Bandcamp Mini Player - Direct Runner with the background enrichment HELPER process enabled.
REM Same as App_Launch.bat but sets BANDCAMP_HELPER_PROCESS=1 so a Qt-free child process does the
REM metadata/search/artist-bio/thumbnail fetch+parse off the GUI thread. You should see a second
REM python.exe (command line ends with "bandcamp_pl_gui.py --helper") and Logs\helper.log appear.

echo Bandcamp Mini Player - Direct Runner (Helper enabled)
echo ================================
echo.

REM Check if Python is installed
python --version >nul 2>&1
if errorlevel 1 (
    echo ERROR: Python is not installed or not in PATH!
    echo.
    echo Please install Python 3.11.6 from https://www.python.org/
    echo Make sure to check "Add Python to PATH" during installation.
    echo.
    pause
    exit /b 1
)

REM Show Python version
for /f "tokens=2" %%i in ('python --version 2^>^&1') do set PYTHON_VERSION=%%i
echo Python version: %PYTHON_VERSION%
echo.

REM Change to script directory
cd /d "%~dp0"

REM Console: INFO and above only (no logger.debug from app or Qt noise path). Less console I/O than full debug.
REM Full DEBUG: use "App_Launch_Helper_Debug (Full Debug Logging).bat" or set DEBUG=1 (see modules/utils env_debug_enabled).
REM DEBUG=0 avoids inheriting DEBUG=1 from an open parent shell.
set DEBUG=0
set LIGHT_DEBUG=0

REM Enable the background enrichment helper process (off by default in the app).
set BANDCAMP_HELPER_PROCESS=1

REM Run the script and capture errors
echo Console logging: INFO ^(use the Helper Debug launcher for DEBUG^)
echo Background helper: ENABLED ^(BANDCAMP_HELPER_PROCESS=1^)
echo Starting Bandcamp Mini Player...
echo.
python bandcamp_pl_gui.py

REM Check exit code
if errorlevel 1 (
    echo.
    echo ========================
    echo Player failed to start.
    echo Check the error message above.
    echo ========================
    echo.
    pause
    exit /b 1
)

exit /b 0
