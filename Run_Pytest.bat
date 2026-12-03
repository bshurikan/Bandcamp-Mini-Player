@echo off
REM Bandcamp Mini Player - Playback contract tests (optional dev tool; NOT required to run the app)
REM Runs pure-Python pytest for shuffle/repeat navigation and album-shuffle session logic.

echo Bandcamp Mini Player - Contract Tests
echo =====================================
echo.
echo These tests do not start the player or WebEngine. They are optional.
echo.

python --version >nul 2>&1
if errorlevel 1 (
    echo ERROR: Python is not installed or not in PATH!
    echo Install Python 3.11+ and ensure "Add Python to PATH" was checked.
    echo.
    pause
    exit /b 1
)

for /f "tokens=2" %%i in ('python --version 2^>^&1') do set PYTHON_VERSION=%%i
echo Python version: %PYTHON_VERSION%
echo.

cd /d "%~dp0"

echo Installing test dependencies ^(pytest^) from requirements-dev.txt ...
python -m pip install -q -r requirements-dev.txt
if errorlevel 1 (
    echo.
    echo ERROR: Could not install requirements-dev.txt
    pause
    exit /b 1
)

echo.
echo Running: python -m pytest tests/ -v
echo.
python -m pytest tests/ -v
set TEST_RC=%ERRORLEVEL%

echo.
if %TEST_RC% neq 0 (
    echo Tests FAILED ^(exit code %TEST_RC%^).
) else (
    echo All tests passed.
)
echo.
pause
exit /b %TEST_RC%
