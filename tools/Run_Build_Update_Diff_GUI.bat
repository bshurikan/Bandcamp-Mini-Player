@echo off
REM Build Update Diff GUI launcher (Windows)
REM Compare a previous build folder vs a new build folder and package the changed/added files
REM as an update .zip (extract-over-install). Stdlib only (tkinter); no extra deps needed.
REM - Uses pythonw.exe when available so no extra console window is left open.

cd /d "%~dp0"
setlocal enabledelayedexpansion

set "PY=python"
where py >nul 2>nul
if %errorlevel%==0 (
  set "PY=py -3"
)

REM pythonw.exe has no console; same folder as python.exe
for /f "delims=" %%I in ('%PY% -c "import sys; print(sys.executable)"') do set "PYEXE=%%I"
set "PYWEXE=%PYEXE:python.exe=pythonw.exe%"
if not exist "%PYWEXE%" set "PYWEXE=%PYEXE:Python.exe=pythonw.exe%"

if exist "%PYWEXE%" (
  echo Starting Build Update Diff GUI ^(no console^)...
  "%PYWEXE%" "%~dp0build_update_diff_gui.py"
  exit /b %errorlevel%
)

echo Starting Build Update Diff GUI...
start /wait "" %PY% "%~dp0build_update_diff_gui.py"
exit /b %errorlevel%
