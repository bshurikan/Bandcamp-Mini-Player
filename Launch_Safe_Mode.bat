@echo off
REM Bandcamp Mini Player - Safe mode launcher (full software graphics)
REM For PCs with EGL/GPU errors, high CPU, or a blank Bandcamp page.
REM Place this file in the same folder as the packaged player .exe and run it.

echo Bandcamp Mini Player - Safe Mode Launcher
echo ================================
echo.
echo Starting with full software graphics (safe mode).
echo Use this if the normal app is slow, uses high CPU, or the page will not load.
echo.
echo Safe mode will be saved for future launches. The player will show a short explanation.
echo.

cd /d "%~dp0"

REM Must be set before the player / Qt WebEngine starts (inherited by the child process).
set QTWEBENGINE_CHROMIUM_FLAGS=--disable-gpu --disable-gpu-compositing
set QT_OPENGL=software
set BANDCAMP_PLAYER_SAFE_MODE_LAUNCH=1

REM Persist graphics_safe_mode + disable_gpu in settings.json (same as Advanced options).
set "BBP_APP_DIR=%~dp0"
set "_SAFE_PS1=%TEMP%\bbp_enable_safe_mode_%RANDOM%.ps1"
(
echo $p = Join-Path $env:BBP_APP_DIR 'settings.json'
echo $utf8 = New-Object System.Text.UTF8Encoding $false
echo if ^(Test-Path -LiteralPath $p^) ^{
echo   $t = [System.IO.File]::ReadAllText($p^)
echo   foreach ^($key in @^('disable_gpu', 'graphics_safe_mode'^)^) ^{
echo     if ^($t -match $key^) ^{
echo       $pat = '"' + $key + '"\s*:\s*(true^|false^)'
echo       $rep = '"' + $key + '": true'
echo       $t = $t -replace $pat, $rep
echo     ^} else ^{
echo       $i = $t.LastIndexOf('}'^)
echo       if ^($i -ge 0^) ^{
echo         $line = '  "' + $key + '": true,'
echo         $t = $t.Substring(0, $i^).TrimEnd^(^) + [Environment]::NewLine + $line + [Environment]::NewLine + '}'
echo       ^}
echo     ^}
echo   ^}
echo   [System.IO.File]::WriteAllText($p, $t, $utf8^)
echo ^} else ^{
echo   $body = "{`n  `"disable_gpu`": true,`n  `"graphics_safe_mode`": true`n}"
echo   [System.IO.File]::WriteAllText($p, $body, $utf8^)
echo ^}
)>"%_SAFE_PS1%"
powershell -NoProfile -ExecutionPolicy Bypass -File "%_SAFE_PS1%" >nul 2>&1
del "%_SAFE_PS1%" 2>nul

set DEBUG=0
set LIGHT_DEBUG=0

REM Packaged exe basename is still legacy until the next installer release.
set "BBP_EXE=%~dp0Beni's Bandcamp Player.exe"

if exist "%BBP_EXE%" (
    echo Launching Bandcamp Mini Player...
    echo.
    start "" "%BBP_EXE%"
    echo Started in safe mode. You can close this window.
    timeout /t 3 /nobreak >nul
    exit /b 0
)

REM Dev / source folder: no .exe here — run via Python with the same safe-mode env vars.
python --version >nul 2>&1
if not errorlevel 1 (
    echo No .exe found in this folder — starting dev copy via Python ...
    echo.
    python bandcamp_pl_gui.py
    if errorlevel 1 (
        echo.
        echo Player failed to start. Check the error message above.
        echo.
        pause
        exit /b 1
    )
    exit /b 0
)

echo ERROR: Could not find the player .exe in this folder.
echo.
echo Place Launch_Safe_Mode.bat in the app folder
echo ^(the same folder as the .exe and _internal folder^).
echo.
echo For the normal installed app you do not need Python.
echo For a dev/source copy, install Python and use App_Launch.bat instead.
echo.
pause
exit /b 1
