@echo off
REM Beni's Bandcamp Player - Simulate crash recovery dialog on startup
REM Writes a FAKE crash_state.json and shows the recovery UI immediately (no real crash).
REM For the full excepthook pipeline, use App_Launch_Test_Real_Crash.bat instead.

echo Beni's Bandcamp Player - Simulate Crash Recovery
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

set DEBUG=0
set LIGHT_DEBUG=0

echo Starting with --simulate-crash-recovery
echo You should see the recovery dialog before the main window.
echo.
python bandcamp_pl_gui.py --simulate-crash-recovery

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
