@echo off
REM Beni's Bandcamp Player - Debug Runner with full DEBUG logging AND the background enrichment
REM HELPER process enabled. Sets BANDCAMP_HELPER_PROCESS=1 so a Qt-free child process does the
REM metadata/search/artist-bio/thumbnail fetch+parse off the GUI thread. DEBUG=1 is inherited by the
REM child, so Logs\helper.log gets verbose helper logging too.

echo Beni's Bandcamp Player - Debug Runner (Helper enabled)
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

REM Verbose DEBUG on console: all logger.debug lines + urllib3 etc. Heavier when console is attached.
set DEBUG=1
set LIGHT_DEBUG=0

REM Enable the background enrichment helper process (off by default in the app).
set BANDCAMP_HELPER_PROCESS=1

REM Startup-scoped GUI-stall profiling: arms a low-threshold watchdog only during the launch/loading
REM window and auto-disarms once the first load settles. Set to a number of ms (e.g. 400) to profile
REM launch stalls, or 0 to turn it off (default). Logs "[StallWatchdog] GUI thread blocked ..." with
REM the blocking main-thread stack. Re-enable with 400 if you need to diagnose startup hitching again.
set BANDCAMP_STARTUP_WATCHDOG_MS=0

REM Full-session GUI-stall watchdog (whole run, not just startup): arms a daemon thread that dumps the
REM blocking main-thread Python stack whenever the GUI thread freezes for longer than this many ms.
REM Set to a few hundred ms (e.g. 400) to catch IV / reorder hitches; set to 0 to turn it off.
REM Logs "[StallWatchdog] GUI thread blocked for ~Xs. Main-thread stack:" with the exact call.
set BANDCAMP_STALL_WATCHDOG_MS=0

REM IV dual-window geometry tracing (host IPC + subprocess apply + runaway watchdog). Log-only; no behavior change.
set BANDCAMP_IV_GEOMETRY_DEBUG=1

REM Run the script and capture errors
echo Console logging: DEBUG ^(verbose may feel slower with this window open^)
echo Background helper: ENABLED ^(BANDCAMP_HELPER_PROCESS=1^) - see Logs\helper.log
echo Startup stall profiling: OFF ^(set BANDCAMP_STARTUP_WATCHDOG_MS=400 to re-enable^)
echo Full-session stall watchdog: OFF ^(set BANDCAMP_STALL_WATCHDOG_MS=400 to re-enable^)
echo IV geometry debug: ON (BANDCAMP_IV_GEOMETRY_DEBUG=1 — chrome/canvas sync + runaway watchdog in log)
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
