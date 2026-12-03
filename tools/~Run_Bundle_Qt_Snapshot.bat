@echo off
REM Print Qt/Python versions: this interpreter vs an old PyInstaller dist (see tools\bundle_qt_snapshot.py).
REM Examples:
REM   Run_Bundle_Qt_Snapshot.bat
REM   Run_Bundle_Qt_Snapshot.bat --bundle "D:\Backups\Beni's Bandcamp Player_old"
REM   Run_Bundle_Qt_Snapshot.bat --bundle "D:\Backups\Beni's Bandcamp Player_old" --all

cd /d "%~dp0"

echo.
echo Bundle Qt snapshot — compares THIS Python/PyQt to an old PyInstaller app folder.
echo.
echo Options:
echo   Run_Bundle_Qt_Snapshot.bat --bundle "D:\path\to\saved\Beni's Bandcamp Player"
echo   Run_Bundle_Qt_Snapshot_GUI.bat   ^(folder picker^)
echo   Copy tools\Bundle_Qt_Snapshot_portable.bat + tools\bundle_qt_snapshot.py into the saved
echo   app folder ^(launcher .exe next to _internal^) and double-click the portable BAT.
echo.

python --version >nul 2>&1
if errorlevel 1 (
    echo ERROR: Python is not installed or not in PATH.
    echo Press any key to close...
    pause >nul
    exit /b 1
)

python tools\bundle_qt_snapshot.py %*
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
