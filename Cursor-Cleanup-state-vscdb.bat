@echo off
setlocal EnableExtensions
title Cursor state.vscdb cleanup
color 0A

set "GS=%APPDATA%\Cursor\User\globalStorage"
set "LIVE=%GS%\state.vscdb"
set "CLEANED=%GS%\state.vscdb.cleaned"
set "PRE=%GS%\state.vscdb.pre-cleanup"
set "WAL=%GS%\state.vscdb-wal"
set "SHM=%GS%\state.vscdb-shm"

echo.
echo ============================================
echo   Cursor state.vscdb cleanup
echo ============================================
echo.
echo This will:
echo   1. Move the huge state.vscdb aside
echo   2. Install the cleaned ~1.4 MB database
echo   3. Optionally delete the old ~124 GB file
echo.
echo IMPORTANT: Quit Cursor completely first
echo ^(File -^> Exit, or right-click tray icon -^> Quit^)
echo.

tasklist /FI "IMAGENAME eq Cursor.exe" 2>NUL | find /I "Cursor.exe" >NUL
if not errorlevel 1 (
  echo ERROR: Cursor is still running.
  echo Quit Cursor fully, then run this .bat again.
  echo.
  pause
  exit /b 1
)

if not exist "%CLEANED%" (
  echo ERROR: Cleaned DB not found:
  echo   %CLEANED%
  echo.
  echo Re-open Cursor and ask the assistant to rebuild state.vscdb.cleaned.
  echo.
  pause
  exit /b 1
)

if not exist "%LIVE%" (
  echo ERROR: Live DB not found:
  echo   %LIVE%
  echo.
  pause
  exit /b 1
)

echo Cursor is not running. Proceeding with swap...
echo.

if exist "%PRE%" (
  echo Removing previous pre-cleanup file...
  del /F /Q "%PRE%"
  if errorlevel 1 (
    echo ERROR: Could not delete existing pre-cleanup file.
    pause
    exit /b 1
  )
)

echo Moving live DB aside as state.vscdb.pre-cleanup ...
echo ^(large file - may take a minute^)
move /Y "%LIVE%" "%PRE%" >NUL
if errorlevel 1 (
  echo ERROR: Could not move live DB. Is something still locking it?
  pause
  exit /b 1
)

if exist "%WAL%" del /F /Q "%WAL%" >NUL 2>&1
if exist "%SHM%" del /F /Q "%SHM%" >NUL 2>&1

echo Installing cleaned DB...
move /Y "%CLEANED%" "%LIVE%" >NUL
if errorlevel 1 (
  echo ERROR: Cleaned DB move failed. Restoring original...
  move /Y "%PRE%" "%LIVE%" >NUL
  pause
  exit /b 1
)

echo.
echo ============================================
echo   Swap complete
echo ============================================
for %%A in ("%LIVE%") do echo New live DB: %%~zA bytes
for %%A in ("%PRE%") do echo Old DB kept:  %%~zA bytes
echo   Path: %PRE%
echo.
echo Next:
echo   1. Open Cursor and confirm it looks fine
echo   2. Come back here and choose whether to delete the old file
echo.
choice /C YN /M "Delete the old ~124 GB state.vscdb.pre-cleanup now"
if errorlevel 2 goto keep
if errorlevel 1 goto delete

:delete
echo.
echo Deleting old database...
del /F /Q "%PRE%"
if errorlevel 1 (
  echo ERROR: Delete failed. You can remove it manually later:
  echo   %PRE%
  pause
  exit /b 1
)
echo Deleted. Disk space should free up shortly.
echo.
pause
exit /b 0

:keep
echo.
echo Kept for now. After you verify Cursor, delete with:
echo   del "%PRE%"
echo.
pause
exit /b 0
