@echo off
setlocal
set "APP_DIR=%~dp0"
set "VENV_DIR=%LOCALAPPDATA%\IMTPlus\erp_auto_venv"
set "PY_EXE=%VENV_DIR%\Scripts\python.exe"
set "PYW_EXE=%VENV_DIR%\Scripts\pythonw.exe"

if not exist "%PY_EXE%" (
    echo [Setup] Creating Python virtual environment...
    python -m venv "%VENV_DIR%"
    if errorlevel 1 goto :fail
    "%VENV_DIR%\Scripts\pip.exe" install -r "%APP_DIR%requirements.txt"
    if errorlevel 1 goto :fail
)

if "%~1"=="--check" (
    "%PY_EXE%" "%APP_DIR%run.py" --check
    exit /b %ERRORLEVEL%
)

start "" "%PYW_EXE%" "%APP_DIR%run.py" %*
exit /b 0

:fail
echo.
echo [Error] Failed to start the application. Press any key to close.
pause >nul
exit /b 1
