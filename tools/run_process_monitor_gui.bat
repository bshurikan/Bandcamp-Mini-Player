@echo off
REM Bandcamp Player process monitor GUI launcher (Windows)
REM - Uses pythonw.exe when available so no extra console window is left open.
REM - Falls back to python.exe with start /wait so the console exits when the GUI exits.

cd /d "%~dp0"
setlocal enabledelayedexpansion

set "PY=python"
where py >nul 2>nul
if %errorlevel%==0 (
  set "PY=py -3"
)

echo Checking psutil...
%PY% -c "import psutil" >nul 2>nul
if not %errorlevel%==0 (
  echo Installing psutil...
  %PY% -m pip install --upgrade psutil
  if not %errorlevel%==0 (
    echo Failed to install psutil. Try running:
    echo   %PY% -m pip install psutil
    pause
    exit /b 1
  )
)

REM pythonw.exe has no console; same folder as python.exe
for /f "delims=" %%I in ('%PY% -c "import sys; print(sys.executable)"') do set "PYEXE=%%I"
set "PYWEXE=%PYEXE:python.exe=pythonw.exe%"
if not exist "%PYWEXE%" set "PYWEXE=%PYEXE:Python.exe=pythonw.exe%"

if exist "%PYWEXE%" (
  echo Starting monitor GUI ^(no console^)...
  "%PYWEXE%" "%~dp0process_monitor_gui.py"
  exit /b %errorlevel%
)

echo Starting monitor GUI...
start /wait "" %PY% "%~dp0process_monitor_gui.py"
exit /b %errorlevel%
