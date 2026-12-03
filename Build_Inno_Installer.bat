@echo off
setlocal EnableExtensions
rem Avoid parenthesized blocks — they break when the project path contains ( ) or ' characters.

pushd "%~dp0"
if errorlevel 1 goto :fail_cd

set "DIST=dist\Beni's Bandcamp Player"
set "EXE=%DIST%\Beni's Bandcamp Player.exe"
set "ISS=installer\BeniBandcampPlayer.iss"
set "OUT=dist\installer"

echo ========================================
echo Inno Setup - Beni Bandcamp Player
echo ========================================
echo.
echo Working directory:
cd
echo.

if not exist "%EXE%" goto :nodist
if not exist "%ISS%" goto :noiss

set "ISCC="
if exist "%ProgramFiles(x86)%\Inno Setup 6\ISCC.exe" set "ISCC=%ProgramFiles(x86)%\Inno Setup 6\ISCC.exe"
if not defined ISCC if exist "%ProgramFiles%\Inno Setup 6\ISCC.exe" set "ISCC=%ProgramFiles%\Inno Setup 6\ISCC.exe"
if not defined ISCC for /f "delims=" %%I in ('where ISCC.exe 2^>nul') do set "ISCC=%%I"
if not defined ISCC goto :noiscc

echo Using ISCC: %ISCC%
echo Compiling:  %ISS%
echo Output:     %OUT%
echo.

if not exist "%OUT%" mkdir "%OUT%"

"%ISCC%" /O"%OUT%" "%ISS%"
if errorlevel 1 goto :compile_fail

echo.
echo ========================================
echo Installer build completed successfully!
echo ========================================
echo.
echo Output folder: %OUT%\
dir /b "%OUT%\BenisBandcampPlayer-Setup-4.0.exe" 2>nul
echo.
goto :done

:nodist
echo ERROR: PyInstaller dist not found.
echo Expected: %CD%\%EXE%
echo.
echo Run Build_Pyinstaller_EXE.bat first.
goto :done

:noiss
echo ERROR: Missing script: %ISS%
goto :done

:noiscc
echo ERROR: ISCC.exe not found.
echo Install Inno Setup 6.x or add ISCC.exe to PATH.
echo Typical location:
echo   %ProgramFiles(x86)%\Inno Setup 6\ISCC.exe
goto :done

:compile_fail
echo.
echo ERROR: Inno Setup compile failed. See messages above.
goto :done

:fail_cd
echo ERROR: Could not enter script folder:
echo   %~dp0
goto :done

:done
popd 2>nul
echo.
pause
endlocal
exit /b 0
