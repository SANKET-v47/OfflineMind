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

set "GUI_MODE_FLAG=%~1"
if /i "%GUI_MODE_FLAG%"=="--legacy" (
    "%PYTHON_EXE%" -c "import requests, dotenv, pydantic, tkinter" >nul 2>&1
) else (
    "%PYTHON_EXE%" -c "import requests, dotenv, pydantic, webview" >nul 2>&1
)
if %errorlevel% neq 0 (
    echo.
    echo [ERROR] One or more required dependencies are missing for Desktop GUI.
    echo Required modules: requests, python-dotenv, pydantic, pywebview ^(or tkinter with --legacy^)
    echo Please install dependencies manually with:
    echo   "%PYTHON_EXE%" -m pip install -r requirements.txt
    echo.
    pause
    exit /b 1
)

call :ensure_ollama
if %errorlevel% neq 0 (
    pause
    exit /b 1
)

echo [*] Starting OfflineMind Desktop GUI %GUI_MODE_FLAG% ...
echo.
"%PYTHON_EXE%" "%~dp0run_gui.py" %*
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

:ensure_ollama
echo [*] Checking Ollama server at http://127.0.0.1:11434/api/tags ...
"%PYTHON_EXE%" -c "import sys, requests; r = requests.get('http://127.0.0.1:11434/api/tags', timeout=1.5); sys.exit(0 if r.status_code == 200 else 1)" >nul 2>&1
if %errorlevel% equ 0 (
    echo [+] Ollama server is already running.
    goto :ollama_ready
)

:: Check if ollama.exe process already exists (avoid spawning duplicate instances while warming up)
set "OLLAMA_RUNNING="
for /f "tokens=1" %%I in ('tasklist /FI "IMAGENAME eq ollama.exe" /NH 2^>nul') do (
    if /i "%%~I"=="ollama.exe" set "OLLAMA_RUNNING=1"
)

if not defined OLLAMA_RUNNING (
    call :find_ollama
    if not defined OLLAMA_EXE (
        echo.
        echo [ERROR] Ollama is not installed or 'ollama.exe' could not be found.
        echo Checked PATH and standard installation directories.
        echo Please install Ollama from https://ollama.com and retry.
        exit /b 1
    )
    echo [*] Starting Ollama server in background ^("!OLLAMA_EXE!"^)...
    "%PYTHON_EXE%" -c "import subprocess, sys; flags = getattr(subprocess, 'CREATE_NO_WINDOW', 0); subprocess.Popen([sys.argv[1], 'serve'], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, creationflags=flags, close_fds=True)" "!OLLAMA_EXE!"
    if errorlevel 1 (
        echo [ERROR] Failed to start Ollama background process.
        exit /b 1
    )
) else (
    echo [*] Ollama process detected; waiting for API readiness...
)

echo [*] Waiting for Ollama API to respond...
for /l %%I in (1,1,30) do (
    "%PYTHON_EXE%" -c "import sys, requests; r = requests.get('http://127.0.0.1:11434/api/tags', timeout=1.5); sys.exit(0 if r.status_code == 200 else 1)" >nul 2>&1
    if !errorlevel! equ 0 goto :ollama_ready
    "%PYTHON_EXE%" -c "import time; time.sleep(0.5)" >nul 2>&1
)

echo.
echo [ERROR] Ollama did not respond at http://127.0.0.1:11434/api/tags within 15 seconds.
echo Please verify your Ollama installation and retry.
exit /b 1

:ollama_ready
echo [+] Ollama server is ready.
"%PYTHON_EXE%" -c "import os, requests; from dotenv import load_dotenv; load_dotenv(); target=os.getenv('MODEL_NAME', os.getenv('OLLAMA_MODEL', 'llama3.2:3b')); r=requests.get('http://127.0.0.1:11434/api/tags', timeout=2.0); models=[m.get('name','') for m in r.json().get('models', []) if m.get('name')]; print('[+] Local models detected:', ', '.join(models) if models else 'None'); (print('[WARNING] No local Ollama models installed. Run: ollama pull ' + target) if not models else (print('[WARNING] Configured model ' + target + ' not found; app will use: ' + models[0]) if not any(target.split(':')[0] in m for m in models) else print('[+] Configured model ready:', target)))"
goto :eof

:find_ollama
set "OLLAMA_EXE="
for /f "delims=" %%O in ('where ollama 2^>nul') do (
    if not defined OLLAMA_EXE call :try_ollama "%%~O"
)
if defined OLLAMA_EXE goto :eof
if defined LOCALAPPDATA call :try_ollama "%LOCALAPPDATA%\Programs\Ollama\ollama.exe"
if defined OLLAMA_EXE goto :eof
if defined ProgramFiles call :try_ollama "%ProgramFiles%\Ollama\ollama.exe"
if defined OLLAMA_EXE goto :eof
if defined ProgramW6432 call :try_ollama "%ProgramW6432%\Ollama\ollama.exe"
goto :eof

:try_ollama
if "%~1"=="" goto :eof
if exist "%~1" set "OLLAMA_EXE=%~1"
goto :eof
