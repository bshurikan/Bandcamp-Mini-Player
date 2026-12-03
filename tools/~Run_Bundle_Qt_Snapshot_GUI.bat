@echo off
REM Opens a folder picker: choose the saved PyInstaller app folder (must contain _internal).

cd /d "%~dp0"

python --version >nul 2>&1
if errorlevel 1 (
    echo ERROR: Python is not installed or not in PATH.
    echo Press any key to close...
    pause >nul
    exit /b 1
)

python tools\bundle_qt_snapshot.py --gui %*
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
