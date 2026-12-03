@echo off
REM One-click total QtWebEngine monitor (Windows)
REM - Re-invokes minimized; console closes when monitor stops (Ctrl+C or duration end)

if /i "%~1"=="_MINRUN" goto :main

start /min "" "%~f0" _MINRUN
exit /b 0

:main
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
    echo Failed to install psutil.
    pause
    exit /b 1
  )
)

set "OUT=%~dp0..\Logs\monitor_qtwebengine_total.csv"
echo Logging to: %OUT%
%PY% "%~dp0process_monitor.py" --sum-names QtWebEngineProcess --interval-sec 60 --out "%OUT%"
exit /b %errorlevel%
