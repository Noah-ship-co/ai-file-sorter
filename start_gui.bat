@echo off
setlocal
cd /d "%~dp0"

echo Starting local AI file sorter GUI...
echo Project dir: %cd%

where python >nul 2>nul
if not errorlevel 1 (
    set "PYTHON_CMD=python"
    goto run_gui
)

where py >nul 2>nul
if not errorlevel 1 (
    set "PYTHON_CMD=py -3"
    goto run_gui
)

echo Python was not found. Please install Python 3.11+ or run scripts\install_local.ps1 first.
pause
exit /b 1

:run_gui
if "%~1"=="--check" (
    echo Python command: %PYTHON_CMD%
    %PYTHON_CMD% --version
    exit /b %errorlevel%
)

%PYTHON_CMD% doc_manager\desktop_gui.py
if errorlevel 1 goto error
exit /b 0

:error
echo.
echo Desktop GUI failed to start. Please read the error message above.
echo If dependencies are not installed, run scripts\install_local.ps1 first.
pause
exit /b 1
