@echo off
setlocal enabledelayedexpansion
cd /d "%~dp0"

echo ========================================
echo Building Beni's Bandcamp Player Launcher
echo ========================================
echo.

for /f "tokens=1-3 delims=/: " %%a in ("%time%") do set TIMESTAMP=%%a:%%b:%%c
echo [%TIMESTAMP%] [0/10] Checking required files...
set MISSING=
if not exist "bandcamp_pl_gui.py" set MISSING=!MISSING! bandcamp_pl_gui.py
if not exist "launcher.py" set MISSING=!MISSING! launcher.py
if not exist "launcher.spec" set MISSING=!MISSING! launcher.spec
if not exist "update_helper.py" set MISSING=!MISSING! update_helper.py
if not exist "update_helper.spec" set MISSING=!MISSING! update_helper.spec
if not exist "enrich_helper.py" set MISSING=!MISSING! enrich_helper.py
if not exist "enrich_helper.spec" set MISSING=!MISSING! enrich_helper.spec
if not exist "copy_app_to_dist.py" set MISSING=!MISSING! copy_app_to_dist.py
if not exist "Logo\icon.ico" set MISSING=!MISSING! Logo\icon.ico
if not exist "Logo\update.ico" set MISSING=!MISSING! Logo\update.ico
if not exist "bandcamp_player_hotkeys.ahk" set MISSING=!MISSING! bandcamp_player_hotkeys.ahk
if not exist "Logo\icon-hotkeys.ico" set MISSING=!MISSING! Logo\icon-hotkeys.ico
if not exist "Logo\bandcamp-button-circle-line-aqua-128.png" set MISSING=!MISSING! Logo\bandcamp-button-circle-line-aqua-128.png
if not exist "Launch_Safe_Mode.bat" set MISSING=!MISSING! Launch_Safe_Mode.bat
if not exist "modules" set MISSING=!MISSING! modules\
if not exist "Themes" set MISSING=!MISSING! Themes\
if defined MISSING (
    echo.
    echo ERROR: Required files missing:!MISSING!
    echo Run this script from the Beni's Bandcamp Player folder with all launcher files present.
    echo.
    pause
    exit /b 1
)
echo [%TIMESTAMP%] Required files OK.
echo.
for /f "tokens=1-3 delims=/: " %%a in ("%time%") do set TIMESTAMP=%%a:%%b:%%c
echo [%TIMESTAMP%] [1/10] Checking Python version...
python --version
for /f "tokens=2" %%i in ('python --version 2^>^&1') do set PYTHON_VERSION=%%i
echo.
for /f "tokens=1-3 delims=/: " %%a in ("%time%") do set TIMESTAMP=%%a:%%b:%%c
echo [%TIMESTAMP%] Checking if Python version is 3.11...
python -c "import sys; exit(0 if sys.version_info >= (3, 11) and sys.version_info < (3, 12) else 1)"
if errorlevel 1 (
    echo.
    echo WARNING: Python version check failed!
    echo.
    echo The launcher must be built with Python 3.11 for Windows 7 compatibility.
    echo Python 3.12+ does NOT support Windows 7.
    echo.
    echo Current Python version: 
    python --version
    echo.
    echo Please ensure you are using Python 3.11.x
    echo You can download it from: https://www.python.org/downloads/release/python-3110/
    echo.
    set /p CONTINUE="Continue anyway? (y/N): "
    if /i not "!CONTINUE!"=="y" (
        echo Build cancelled.
        pause
        exit /b 1
    )
)
for /f "tokens=1-3 delims=/: " %%a in ("%time%") do set TIMESTAMP=%%a:%%b:%%c
echo [%TIMESTAMP%] Python version OK for Windows 7 compatibility.
echo.

for /f "tokens=1-3 delims=/: " %%a in ("%time%") do set TIMESTAMP=%%a:%%b:%%c
echo [%TIMESTAMP%] [2/10] Installing/upgrading PyInstaller...
echo This may take a minute if PyInstaller needs to be downloaded...
python -m pip install --upgrade pyinstaller --quiet --progress-bar off
if errorlevel 1 (
    echo ERROR: Failed to install PyInstaller
    pause
    exit /b 1
)
for /f "tokens=1-3 delims=/: " %%a in ("%time%") do set TIMESTAMP=%%a:%%b:%%c
echo [%TIMESTAMP%] PyInstaller installation complete.
echo.

for /f "tokens=1-3 delims=/: " %%a in ("%time%") do set TIMESTAMP=%%a:%%b:%%c
echo [%TIMESTAMP%] [3/10] Installing/upgrading required dependencies...
echo Installing/upgrading requirements.txt (GUI + launcher deps)...
python -m pip install --upgrade -r "requirements.txt" --quiet --progress-bar off
if errorlevel 1 (
    echo ERROR: Failed to install dependencies
    pause
    exit /b 1
)
for /f "tokens=1-3 delims=/: " %%a in ("%time%") do set TIMESTAMP=%%a:%%b:%%c
echo [%TIMESTAMP%] Dependencies installation complete.
echo.

for /f "tokens=1-3 delims=/: " %%a in ("%time%") do set TIMESTAMP=%%a:%%b:%%c
echo [%TIMESTAMP%] [4/10] Verifying PyInstaller version...
pyinstaller --version
echo.

for /f "tokens=1-3 delims=/: " %%a in ("%time%") do set TIMESTAMP=%%a:%%b:%%c
echo [%TIMESTAMP%] [5/10] Cleaning previous build artifacts...
if exist "build" (
    echo Removing build directory...
    rmdir /s /q "build" 2>nul
)
if exist "dist\Beni's Bandcamp Player" (
    echo Removing previous dist folder...
    rmdir /s /q "dist\Beni's Bandcamp Player" 2>nul
)
if exist "dist\BandcampPlayer" (
    echo Removing legacy dist\BandcampPlayer folder...
    rmdir /s /q "dist\BandcampPlayer" 2>nul
)
for /f "tokens=1-3 delims=/: " %%a in ("%time%") do set TIMESTAMP=%%a:%%b:%%c
echo [%TIMESTAMP%] Cleanup complete.
echo.

for /f "tokens=1-3 delims=/: " %%a in ("%time%") do set TIMESTAMP=%%a:%%b:%%c
echo [%TIMESTAMP%] [6/10] Building launcher with PyInstaller (onedir)...
echo This will bundle Python %PYTHON_VERSION% into the executable.
echo.
echo NOTE: This step can take 5-15 minutes depending on your system.
echo PyInstaller is analyzing dependencies, bundling files, and compressing...
echo.
echo Progress indicators:
echo   - Analyzing dependencies... (may take 1-3 minutes)
echo   - Collecting files... (may take 2-5 minutes)
echo   - Compressing executable... (may take 2-7 minutes)
echo.
echo You will see detailed output below as PyInstaller works:
echo.

:: Start timer
set START_TIME=%time%

:: Run PyInstaller with verbose output and progress indicators
:: --log-level=INFO shows detailed progress
:: --noconfirm skips prompts (faster)
:: --clean removes old build files (already done, but ensures clean state)
pyinstaller launcher.spec --clean --log-level=INFO --noconfirm
if errorlevel 1 (
    echo.
    echo ERROR: Build failed
    echo Check the output above for details.
    pause
    exit /b 1
)

for /f "tokens=1-3 delims=/: " %%a in ("%time%") do set TIMESTAMP=%%a:%%b:%%c
echo [%TIMESTAMP%] Main PyInstaller build completed.

for /f "tokens=1-3 delims=/: " %%a in ("%time%") do set TIMESTAMP=%%a:%%b:%%c
echo [%TIMESTAMP%] [7/10] Building update_helper.exe into dist\Beni's Bandcamp Player\ only...
if exist "dist\Update Helper.exe" del /f /q "dist\Update Helper.exe" 2>nul
if exist "dist\update_helper.exe" del /f /q "dist\update_helper.exe" 2>nul
pyinstaller update_helper.spec --log-level=INFO --noconfirm --distpath "dist\Beni's Bandcamp Player"
if errorlevel 1 (
    echo.
    echo ERROR: Update helper build failed
    pause
    exit /b 1
)
for /f "tokens=1-3 delims=/: " %%a in ("%time%") do set TIMESTAMP=%%a:%%b:%%c
echo [%TIMESTAMP%] Update helper build completed.

for /f "tokens=1-3 delims=/: " %%a in ("%time%") do set TIMESTAMP=%%a:%%b:%%c
echo [%TIMESTAMP%] [8/10] Building enrich_helper.exe into dist\Beni's Bandcamp Player\ only...
if exist "dist\enrich_helper.exe" del /f /q "dist\enrich_helper.exe" 2>nul
pyinstaller enrich_helper.spec --log-level=INFO --noconfirm --distpath "dist\Beni's Bandcamp Player"
if errorlevel 1 (
    echo.
    echo ERROR: Enrich helper build failed
    pause
    exit /b 1
)
for /f "tokens=1-3 delims=/: " %%a in ("%time%") do set TIMESTAMP=%%a:%%b:%%c
echo [%TIMESTAMP%] Enrich helper build completed.

for /f "tokens=1-3 delims=/: " %%a in ("%time%") do set TIMESTAMP=%%a:%%b:%%c
echo [%TIMESTAMP%] [9/10] Copying app files to dist root (bandcamp_pl_gui.py, modules, Logo, Themes, icons, hotkeys, Launch_Safe_Mode.bat, helper exes when present)...
python copy_app_to_dist.py
if errorlevel 1 (
    echo.
    echo ERROR: copy_app_to_dist.py failed. App files must be in dist root for the exe to run.
    pause
    exit /b 1
)
for /f "tokens=1-3 delims=/: " %%a in ("%time%") do set TIMESTAMP=%%a:%%b:%%c
echo [%TIMESTAMP%] App files copied. dist\Beni's Bandcamp Player\ now has exe + _internal + app files in root (incl. Launch_Safe_Mode.bat, update_helper.exe + enrich_helper.exe when built).

for /f "tokens=1-3 delims=/: " %%a in ("%time%") do set TIMESTAMP=%%a:%%b:%%c
echo [%TIMESTAMP%] [10/10] Branding QtWebEngineProcess.exe for Windows Volume Mixer (best effort)...
python "tools\brand_qtwebengine_process.py" --dist "dist\Beni's Bandcamp Player" --icon "Logo\icon.ico" --version "4.2.1.0" --auto-download-rcedit
if errorlevel 1 (
    echo WARNING: QtWebEngineProcess branding step returned an error. Continuing build.
)
echo NOTE: Branding is applied when you see: [brand] Success: QtWebEngineProcess.exe resources updated.
echo NOTE: If you see [brand] Skipped, build still succeeded but mixer/task manager branding was not updated this run.

echo.
echo ========================================
echo Build completed successfully!
echo ========================================
echo.

if exist "dist\Beni's Bandcamp Player\Beni's Bandcamp Player.exe" (
    for %%A in ("dist\Beni's Bandcamp Player\Beni's Bandcamp Player.exe") do (
        set FILE_SIZE=%%~zA
        set /a FILE_SIZE_MB=!FILE_SIZE!/1048576
        for /f "tokens=1-3 delims=/: " %%a in ("%time%") do set TIMESTAMP=%%a:%%b:%%c
        echo [%TIMESTAMP%] Executable size: !FILE_SIZE_MB! MB
    )
) else (
    echo WARNING: Executable not found in dist folder!
)

echo.
echo IMPORTANT: The EXE was built with Python %PYTHON_VERSION%
echo This version %PYTHON_VERSION% is compatible with Windows 7.
echo.
echo The launcher is at: dist\Beni's Bandcamp Player\Beni's Bandcamp Player.exe
echo.
pause
exit /b 0

