@echo off
setlocal enabledelayedexpansion
title OfflineMind Launcher

cd /d "%~dp0"
if %errorlevel% neq 0 (
    echo [ERROR] Failed to switch to project directory "%~dp0".
    pause
    exit /b 1
)

set "EMPTY_COUNT=0"

:menu
cls
echo =====================================================================
echo               OfflineMind - Local Personal AI Assistant
echo =====================================================================
echo   Project Root: %CD%
echo   Ollama URL  : http://127.0.0.1:11434 (auto-started on launch if needed)
echo.
echo   1. Start Desktop GUI
echo   2. Start CLI
echo   3. Exit
echo =====================================================================
echo.
set "USER_CHOICE="
set /p "USER_CHOICE=Select an option [1-3]: "
if defined USER_CHOICE set "USER_CHOICE=%USER_CHOICE: =%"

if "%USER_CHOICE%"=="" (
    set /a "EMPTY_COUNT+=1"
    if !EMPTY_COUNT! geq 3 exit /b 0
    echo [ERROR] Please enter 1, 2, or 3.
    goto :menu
)
set "EMPTY_COUNT=0"

if "%USER_CHOICE%"=="1" goto :launch_gui
if "%USER_CHOICE%"=="2" goto :launch_cli
if "%USER_CHOICE%"=="3" goto :done

echo.
echo [ERROR] Invalid selection "%USER_CHOICE%". Please enter 1, 2, or 3.
pause
goto :menu

:launch_gui
if not exist "%~dp0OfflineMind_GUI_Launcher.bat" (
    echo [ERROR] Missing launcher script: "%~dp0OfflineMind_GUI_Launcher.bat"
    pause
    exit /b 1
)
call "%~dp0OfflineMind_GUI_Launcher.bat"
set "EXIT_CODE=%errorlevel%"
if %EXIT_CODE% neq 0 exit /b %EXIT_CODE%
goto :done

:launch_cli
if not exist "%~dp0OfflineMind_CLI_Launcher.bat" (
    echo [ERROR] Missing launcher script: "%~dp0OfflineMind_CLI_Launcher.bat"
    pause
    exit /b 1
)
call "%~dp0OfflineMind_CLI_Launcher.bat"
set "EXIT_CODE=%errorlevel%"
if %EXIT_CODE% neq 0 exit /b %EXIT_CODE%
goto :done

:done
exit /b 0
