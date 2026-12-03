@echo off
REM PORTABLE: copy this file AND bundle_qt_snapshot.py into your saved PyInstaller app
REM folder (same folder as the launcher .exe and _internal). Double-click to run.
REM Uses the current folder as the bundle automatically (no path typing).

cd /d "%~dp0"

if not exist "_internal\" (
    echo ERROR: _internal not found here.
    echo Copy this BAT next to the launcher .exe and _internal, then try again.
    echo Press any key to close...
    pause >nul
    exit /b 1
)

if not exist "%~dp0bundle_qt_snapshot.py" (
    echo ERROR: bundle_qt_snapshot.py not found in this folder.
    echo Copy tools\bundle_qt_snapshot.py from the repo into this same folder.
    echo Press any key to close...
    pause >nul
    exit /b 1
)

python --version >nul 2>&1
if errorlevel 1 (
    echo ERROR: Python is not installed or not in PATH.
    echo Press any key to close...
    pause >nul
    exit /b 1
)

python "%~dp0bundle_qt_snapshot.py" %*
set EXITCODE=%errorlevel%

if errorlevel 1 (
    echo.
    echo Press any key to close...
    pause >nul
    exit /b %EXITCODE%
)

echo.
echo Press any key to close...
pause >nul
exit /b %EXITCODE%
