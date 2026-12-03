@echo off
REM Beni's Bandcamp Player - Light Debug Runner
REM Keeps useful DEBUG logs while suppressing high-frequency noisy categories for smoother runtime.

echo Beni's Bandcamp Player - Light Debug Runner
echo ====================================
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

echo Console logging: DEBUG-Light ^(key debug + reduced spam for smoother startup/load^)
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
