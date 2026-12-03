@echo off
setlocal EnableExtensions EnableDelayedExpansion

REM ---------------------------------------------------------------------------
REM  PyQt6 / PyQt6-WebEngine updater (Windows)
REM  - Shows installed vs PyPI latest
REM  - Backs up current PyQt-related pins for rollback
REM  - Update always creates a backup first, then upgrades
REM  - Updates with: pip install -U PyQt6 PyQt6-WebEngine
REM  - Optional: install pinned Qt 6.10 stack (PyQt6/Qt6 6.10.1 + WebEngine 6.10.0; PyPI has no WebEngine 6.10.1)
REM
REM  Optional: run as  set PYTHON=py -3.11  before this script to pick an
REM  interpreter, or edit PYTHON_CMD below.
REM
REM  Tip: run from an already-open cmd.exe if double-click behavior is unclear:
REM    cd /d "path\to\Bandcamp Player"
REM    update_pyqt_webengine.bat
REM ---------------------------------------------------------------------------

cd /d "%~dp0"

if not defined PYTHON_CMD set "PYTHON_CMD=python"
if defined PYTHON set "PYTHON_CMD=%PYTHON%"

set "BACKUP_DIR=%~dp0backups\pyqt_pip"
if not exist "%BACKUP_DIR%" mkdir "%BACKUP_DIR%"

:MAIN_MENU
cls
echo ========================================
echo   PyQt6 / WebEngine pip updater
echo   Folder: %CD%
echo   Python: %PYTHON_CMD%
echo ========================================
echo.

echo [Installed]
"%PYTHON_CMD%" -m pip show PyQt6 2>nul | findstr /i /b "Name Version"
if errorlevel 1 echo   (PyQt6 not installed or pip failed^)
"%PYTHON_CMD%" -m pip show PyQt6-WebEngine 2>nul | findstr /i /b "Name Version"
if errorlevel 1 echo   (PyQt6-WebEngine not installed^)
"%PYTHON_CMD%" -m pip show PyQt6-WebEngine-Qt6 2>nul | findstr /i /b "Name Version"
if errorlevel 1 echo   (PyQt6-WebEngine-Qt6 not installed^)
echo.

echo [Latest on PyPI]
for /f "usebackq delims=" %%a in (`powershell -NoProfile -Command "try { (Invoke-RestMethod -Uri 'https://pypi.org/pypi/PyQt6/json' -UseBasicParsing).info.version } catch { 'unavailable' }"`) do set "PYQT6_LATEST=%%a"
for /f "usebackq delims=" %%a in (`powershell -NoProfile -Command "try { (Invoke-RestMethod -Uri 'https://pypi.org/pypi/PyQt6-WebEngine/json' -UseBasicParsing).info.version } catch { 'unavailable' }"`) do set "WE_LATEST=%%a"
for /f "usebackq delims=" %%a in (`powershell -NoProfile -Command "try { (Invoke-RestMethod -Uri 'https://pypi.org/pypi/PyQt6-WebEngine-Qt6/json' -UseBasicParsing).info.version } catch { 'unavailable' }"`) do set "WEQT6_LATEST=%%a"
echo   PyQt6                  : !PYQT6_LATEST!
echo   PyQt6-WebEngine        : !WE_LATEST!
echo   PyQt6-WebEngine-Qt6    : !WEQT6_LATEST!
echo   (Needs network for PyPI lines above.)
echo.

echo Options:
echo   1  Refresh ^(show versions again^)
echo   2  Backup only ^(same files as pre-update; optional^)
echo   3  Update to latest ^(auto backup first, then upgrade^)
echo   4  Restore from a backup file
echo   5  Install pinned Qt 6.10 stack ^(PyQt6+Qt6 6.10.1, WebEngine+Qt6 6.10.0 - PyPI has no WebEngine 6.10.1^)
echo   6  Exit
echo.
set "CHOICE="
set /p CHOICE="Enter choice (1-6): "

if "%CHOICE%"=="1" goto MAIN_MENU
if "%CHOICE%"=="2" goto DO_BACKUP
if "%CHOICE%"=="3" goto DO_UPDATE
if "%CHOICE%"=="4" goto DO_RESTORE
if "%CHOICE%"=="5" goto DO_PIN_6101
if "%CHOICE%"=="6" goto END

echo Invalid choice.
pause
goto MAIN_MENU

:DO_BACKUP
echo.
echo Writing backup...
call :RUN_BACKUP
if errorlevel 1 (
  echo pip freeze or backup write failed.
  pause
  goto MAIN_MENU
)
echo.
echo Backup requirements-style file:
echo   !LAST_BACKUP_OUT!
echo Human-readable snapshot:
echo   !LAST_BACKUP_INFO!
if defined BACKUP_EMPTY_WARNING echo !BACKUP_EMPTY_WARNING!
type "!LAST_BACKUP_OUT!"
echo.
pause
goto MAIN_MENU

:DO_UPDATE
echo.
echo Step 1 of 2: Creating rollback backup ^(automatic^)...
call :RUN_BACKUP
if errorlevel 1 (
  echo Backup failed - update cancelled. Fix the error above, then try again.
  pause
  goto MAIN_MENU
)
for %%F in ("!LAST_BACKUP_OUT!") do set "BACKUP_NAME=%%~nxF"
echo   !LAST_BACKUP_OUT!
echo   !LAST_BACKUP_INFO!
if defined BACKUP_EMPTY_WARNING echo   !BACKUP_EMPTY_WARNING!
echo.
echo Step 2 of 2: Update packages
echo   "%PYTHON_CMD%" -m pip install -U PyQt6 PyQt6-WebEngine
echo.
echo To undo later: option 4 - use file name: !BACKUP_NAME!
echo.
set /p CONF="Type YES to update: "
if /i not "!CONF!"=="YES" goto MAIN_MENU

"%PYTHON_CMD%" -m pip install -U PyQt6 PyQt6-WebEngine
if errorlevel 1 (
  echo.
  echo pip install failed ^(see messages above^).
  pause
  goto MAIN_MENU
)
echo.
echo Finished. Use option 1 to verify. To undo: option 4 - use !BACKUP_NAME!
pause
goto MAIN_MENU

:DO_PIN_6101
echo.
echo Pinned Qt 6.10 stack: PyQt6+Qt6 6.10.1, WebEngine wheels 6.10.0 ^(PyPI skips WebEngine 6.10.1^).
echo Step 1 of 2: Creating rollback backup ^(automatic^)...
call :RUN_BACKUP
if errorlevel 1 (
  echo Backup failed - install cancelled. Fix the error above, then try again.
  pause
  goto MAIN_MENU
)
for %%F in ("!LAST_BACKUP_OUT!") do set "BACKUP_NAME=%%~nxF"
echo   !LAST_BACKUP_OUT!
echo   !LAST_BACKUP_INFO!
if defined BACKUP_EMPTY_WARNING echo   !BACKUP_EMPTY_WARNING!
echo.
echo Step 2 of 2: pip install pinned packages
echo   "%PYTHON_CMD%" -m pip install "PyQt6==6.10.1" "PyQt6-Qt6==6.10.1" "PyQt6-WebEngine==6.10.0" "PyQt6-WebEngine-Qt6==6.10.0"
echo.
echo To undo later: option 4 - use file name: !BACKUP_NAME!
echo.
set /p CONF="Type YES to install pinned 6.10 stack: "
if /i not "!CONF!"=="YES" goto MAIN_MENU

"%PYTHON_CMD%" -m pip install "PyQt6==6.10.1" "PyQt6-Qt6==6.10.1" "PyQt6-WebEngine==6.10.0" "PyQt6-WebEngine-Qt6==6.10.0"
if errorlevel 1 (
  echo.
  echo pip install failed ^(see messages above^).
  pause
  goto MAIN_MENU
)
echo.
echo Finished. Use option 1 to verify. Rebuild the PyInstaller exe so _internal matches this env.
echo To undo: option 4 - use !BACKUP_NAME!
pause
goto MAIN_MENU

REM ---------------------------------------------------------------------------
REM  Writes pyqt_backup_*.txt + .info.txt; sets LAST_BACKUP_OUT, LAST_BACKUP_INFO
REM  Returns 0 on success, 1 if pip freeze failed
REM ---------------------------------------------------------------------------
:RUN_BACKUP
set "BACKUP_EMPTY_WARNING="
for /f "usebackq delims=" %%a in (`powershell -NoProfile -Command "Get-Date -Format yyyyMMdd_HHmmss"`) do set "STAMP=%%a"
set "LAST_BACKUP_OUT=%BACKUP_DIR%\pyqt_backup_!STAMP!.txt"
set "LAST_BACKUP_INFO=%BACKUP_DIR%\pyqt_backup_!STAMP!.info.txt"

"%PYTHON_CMD%" -m pip freeze > "%TEMP%\pip_freeze_all.txt"
if errorlevel 1 exit /b 1

REM Do not use ( ) block here: %CD% may contain "(Python)" which closes the group and corrupts the script.
> "!LAST_BACKUP_OUT!" echo # PyQt-related pip backup  !STAMP!
>> "!LAST_BACKUP_OUT!" echo # Project: !CD!
>> "!LAST_BACKUP_OUT!" echo # Restore:  "%PYTHON_CMD%" -m pip install -r "!LAST_BACKUP_OUT!"
>> "!LAST_BACKUP_OUT!" echo #
findstr /i /b "PyQt6" "%TEMP%\pip_freeze_all.txt" >> "!LAST_BACKUP_OUT!" 2>nul
if errorlevel 1 (
  set "BACKUP_EMPTY_WARNING=WARNING: No PyQt6 lines in pip freeze - rollback file may be empty."
)

(
  echo === pip show snapshot !STAMP! ===
  echo.
  "%PYTHON_CMD%" -m pip show PyQt6 2>nul
  echo.
  "%PYTHON_CMD%" -m pip show PyQt6-WebEngine 2>nul
  echo.
  "%PYTHON_CMD%" -m pip show PyQt6-WebEngine-Qt6 2>nul
  echo.
  "%PYTHON_CMD%" -m pip show PyQt6-sip 2>nul
) > "!LAST_BACKUP_INFO!"

del "%TEMP%\pip_freeze_all.txt" 2>nul
exit /b 0

:DO_RESTORE
echo.
echo Backups in:
echo   %BACKUP_DIR%
echo.
dir /b "%BACKUP_DIR%\pyqt_backup_*.txt" 2>nul
if errorlevel 1 (
  echo No pyqt_backup_*.txt files found.
  pause
  goto MAIN_MENU
)
echo.
set "RF="
set /p RF="Enter filename only (e.g. pyqt_backup_20260330_143022.txt): "
if "!RF!"=="" (
  echo Cancelled.
  pause
  goto MAIN_MENU
)
set "RFULL=%BACKUP_DIR%\!RF!"
if not exist "!RFULL!" (
  echo Not found: !RFULL!
  pause
  goto MAIN_MENU
)
echo.
echo Restoring from:
echo   !RFULL!
echo.
set /p CONF="Type YES to pip install -r this file: "
if /i not "!CONF!"=="YES" goto MAIN_MENU

"%PYTHON_CMD%" -m pip install -r "!RFULL!"
echo.
pause
goto MAIN_MENU

:END
endlocal
exit /b 0
