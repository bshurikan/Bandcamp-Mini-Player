@echo off
REM Beni's Bandcamp Player - Direct Runner with full DEBUG logging (keeps console open on error)

echo Beni's Bandcamp Player - Debug Runner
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

REM --- IV canvas startup (optional env overrides settings.json) ---
REM Safe bundle (cumulative): BANDCAMP_IV_STARTUP_STEP 0-2 only
REM   0=baseline  1=spawn fix  2=+deferred subprocess init (recommended default)
REM Experimental (individual; steps 3-5 known to break IV — use settings.json booleans):
REM   image_viewer_canvas_startup_deferred_hole / _jpeg_cover / _connect_patience / _opacity_failsafe_8s
REM Chrome drag perf (separate): image_viewer_canvas_chrome_drag_coalesce or BANDCAMP_IV_CHROME_DRAG_COALESCE=1
REM Chrome drag Win32 sync (Windows): image_viewer_canvas_chrome_drag_win32 or BANDCAMP_IV_CHROME_DRAG_WIN32=1
REM Legacy: BANDCAMP_IV_STARTUP_STEP 3-6 still enables optional steps 3..N cumulatively for bisect
set BANDCAMP_IV_STARTUP_STEP=
set BANDCAMP_IV_CHROME_DRAG_COALESCE=
set BANDCAMP_IV_CHROME_DRAG_WIN32=

REM Verbose DEBUG on console: all logger.debug lines + urllib3 etc. Heavier when console is attached.
set DEBUG=1
set LIGHT_DEBUG=0

REM Run the script and capture errors
echo Console logging: DEBUG ^(verbose may feel slower with this window open^)
if defined BANDCAMP_IV_STARTUP_STEP (
  if not "%BANDCAMP_IV_STARTUP_STEP%"=="" (
    echo IV canvas startup step: %BANDCAMP_IV_STARTUP_STEP% ^(env overrides settings.json^)
  ) else (
    echo IV canvas startup step: from settings.json image_viewer_canvas_startup_step
  )
) else (
  echo IV canvas startup step: from settings.json image_viewer_canvas_startup_step
)
if defined BANDCAMP_IV_CHROME_DRAG_COALESCE (
  if not "%BANDCAMP_IV_CHROME_DRAG_COALESCE%"=="" (
    echo IV canvas chrome drag coalesce: %BANDCAMP_IV_CHROME_DRAG_COALESCE% ^(env^)
  )
) else (
  echo IV canvas chrome drag coalesce: from settings.json image_viewer_canvas_chrome_drag_coalesce
)
if defined BANDCAMP_IV_CHROME_DRAG_WIN32 (
  if not "%BANDCAMP_IV_CHROME_DRAG_WIN32%"=="" (
    echo IV canvas chrome drag win32: %BANDCAMP_IV_CHROME_DRAG_WIN32% ^(env^)
  )
) else (
  echo IV canvas chrome drag win32: from settings.json image_viewer_canvas_chrome_drag_win32
)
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

