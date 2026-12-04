@echo off
setlocal enabledelayedexpansion
title OfflineMind - Desktop GUI

cd /d "%~dp0"
if %errorlevel% neq 0 (
    echo [ERROR] Failed to change directory to "%~dp0".
    pause
    exit /b 1
)

echo =====================================================================
echo                 OfflineMind - Desktop GUI Launcher
echo =====================================================================

if not exist "%~dp0run_gui.py" (
    echo [ERROR] Required entry point "run_gui.py" was not found in "%CD%".
    pause
    exit /b 1
)

call :find_python
if not defined PYTHON_EXE (
    echo.
    echo [ERROR] No suitable Python 3.10+ interpreter was found.
    echo Checked:
    echo   - C:\Users\SANKET\AppData\Local\Python\bin\python.exe
    echo   - Virtual environments ^(.venv, venv, ENV^)
    echo   - System PATH ^(python / py -3^)
    echo Please install Python 3.10+ and retry.
    pause
    exit /b 1
)

echo [*] Using Python: "%PYTHON_EXE%"

"%PYTHON_EXE%" -c "import requests, dotenv, pydantic, tkinter" >nul 2>&1
if %errorlevel% neq 0 (
    echo.
    echo [ERROR] One or more required dependencies are missing for Desktop GUI.
    echo Required modules: requests, python-dotenv, pydantic, tkinter
    echo Please install dependencies manually with:
    echo   "%PYTHON_EXE%" -m pip install -r requirements.txt
    echo.
    pause
    exit /b 1
)

echo [*] Starting OfflineMind Desktop GUI...
echo.
"%PYTHON_EXE%" "%~dp0run_gui.py"
set "APP_EC=%errorlevel%"
if %APP_EC% neq 0 (
    echo.
    echo [ERROR] OfflineMind Desktop GUI exited with error code %APP_EC%.
    pause
    exit /b %APP_EC%
)
exit /b 0

:find_python
set "PYTHON_EXE="
call :try_python "C:\Users\SANKET\AppData\Local\Python\bin\python.exe"
if defined PYTHON_EXE goto :eof
if defined LOCALAPPDATA call :try_python "%LOCALAPPDATA%\Python\bin\python.exe"
if defined PYTHON_EXE goto :eof
call :try_python "%~dp0.venv\Scripts\python.exe"
if defined PYTHON_EXE goto :eof
call :try_python "%~dp0venv\Scripts\python.exe"
if defined PYTHON_EXE goto :eof
call :try_python "%~dp0ENV\Scripts\python.exe"
if defined PYTHON_EXE goto :eof

for /f "delims=" %%P in ('where python 2^>nul') do (
    if not defined PYTHON_EXE call :try_python "%%~P"
)
if defined PYTHON_EXE goto :eof

where py >nul 2>&1
if %errorlevel% equ 0 (
    for /f "delims=" %%P in ('py -3 -c "import sys; print(sys.executable)" 2^>nul') do (
        if not defined PYTHON_EXE call :try_python "%%~P"
    )
)
goto :eof

:try_python
if "%~1"=="" goto :eof
if not exist "%~1" goto :eof
echo "%~1" | findstr /i "WindowsApps" >nul 2>&1
if %errorlevel% equ 0 goto :eof
"%~1" -c "import sys; sys.exit(0 if sys.version_info >= (3, 10) else 1)" >nul 2>&1
if %errorlevel% equ 0 set "PYTHON_EXE=%~1"
goto :eof
