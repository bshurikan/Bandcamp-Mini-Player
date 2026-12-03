@echo off
REM Beni's Bandcamp Player - Test REAL crash recovery (full pipeline)
REM
REM Step 1: This bat crashes the app on purpose (ZeroDivisionError in IV bubbles).
REM         excepthook writes Logs/crash_state.json + Logs/crash_log.txt
REM Step 2: Relaunch with App_Launch.bat (NO flags) — recovery dialog should appear.

echo Beni's Bandcamp Player - Test Real Crash Recovery
echo ==================================================
echo.
echo This will crash the app after opening Image Viewer (~2s).
echo Then relaunch with App_Launch.bat to see the recovery dialog.
echo.

python --version >nul 2>&1
if errorlevel 1 (
    echo ERROR: Python is not installed or not in PATH!
    pause
    exit /b 1
)

cd /d "%~dp0"

set DEBUG=0
set LIGHT_DEBUG=0

echo Starting with --test-crash-recovery ...
echo.
python bandcamp_pl_gui.py --test-crash-recovery

echo.
echo ========================
echo App exited (expected crash).
echo Now run App_Launch.bat to test recovery on the next startup.
echo ========================
echo.
pause
exit /b 0
