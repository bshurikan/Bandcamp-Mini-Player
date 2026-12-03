@echo off
REM Beni's Bandcamp Player - Light Debug + background enrichment HELPER.
REM Same as App_Launch_Debug (Light).bat but enables BANDCAMP_HELPER_PROCESS=1 so you get
REM DEBUG-Light console logs from both the main app and the helper child process.

echo Beni's Bandcamp Player - Helper Light Debug Runner
echo ==================================================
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

REM Light debug: DEBUG enabled + LIGHT_DEBUG suppression filters in bandcamp_pl_gui.py.
set DEBUG=1
set LIGHT_DEBUG=1

REM Enable the background enrichment helper process.
set BANDCAMP_HELPER_PROCESS=1

echo Console logging: DEBUG-Light + Helper enabled
echo Background helper: ENABLED (BANDCAMP_HELPER_PROCESS=1)
echo Tip: look for [Helper enrich] Run settled lines when a search run finishes.
echo.
echo Starting Beni's Bandcamp Player...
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
