@echo off
chcp 65001 >nul
title RAISE - Research Assessment Intelligence ^& Semantic Extraction
setlocal EnableExtensions DisableDelayedExpansion
cd /d "%~dp0"

:: ==============================================================================
:: RAISE Unified Windows Launcher
:: Usage: START_RAISE.bat [options]
::   --browser | --no-browser   Launch with or without Web UI (:5173)
::   --tui                      Launch 5-tab Textual Developer Workbench
::   --cdp                      Attach Chrome DevTools Protocol (:9222)
::   --fast | --docker | --cloud  Select substrate mode (default: fast)
::   --dev                      Launch dev_main.py forensic studio
::   --check | --dry-run        Non-destructive preflight check
::   --doctor | --status        Probe running services / display dashboard
::   --prompt "<query>"         Run one-shot query against running backend
::   /model <provider> [model]  Override active LLM provider/model for session
::   --help | -h | /?           Show full CLI reference
:: ==============================================================================

set "BAT_FILE=%~f0"
set "BAT_DIR=%~dp0"
set "RAISE_RUN_ARGS=%*"
set "PYTHONIOENCODING=utf-8"
set "PYTHONUTF8=1"
set "PYTHONUNBUFFERED=1"
set "PYTHONWARNINGS=default"
set "TRANSFORMERS_VERBOSITY=warning"
set "HF_HUB_DISABLE_PROGRESS_BARS=1"
set "TQDM_DISABLE=1"
set "FORCE_COLOR=1"
set "NO_COLOR="
set "TERM="
set "TOKENIZERS_PARALLELISM=false"

:: Primary helper location inside modular connector/ directory
set "PS_HELPER=%~dp0connector\helper.ps1"
if not exist "%PS_HELPER%" set "PS_HELPER=%~dp0connector\runner.ps1"
if not exist "%PS_HELPER%" set "PS_HELPER=%~dp0start_helper.ps1"
if not exist "%PS_HELPER%" set "PS_HELPER=%~dp0START_RAISE.ps1"

if not exist "%PS_HELPER%" (
    echo.
    echo  ======================================================================
    echo   [ERROR] RAISE launcher helper script not found!
    echo  ======================================================================
    echo   Expected location: %~dp0connector\helper.ps1
    echo   Please check your clone integrity and ensure the connector/ directory exists.
    echo.
    if not "%RAISE_NONINTERACTIVE%"=="1" pause
    exit /b 1
)

:: Locate PowerShell executable cleanly even on restricted PATH environments
set "PS_EXE=powershell.exe"
where powershell.exe >nul 2>nul
if errorlevel 1 (
    if exist "%SystemRoot%\System32\WindowsPowerShell\v1.0\powershell.exe" (
        set "PS_EXE=%SystemRoot%\System32\WindowsPowerShell\v1.0\powershell.exe"
    ) else (
        echo.
        echo  [ERROR] Windows PowerShell ^(powershell.exe^) was not found on this system.
        if not "%RAISE_NONINTERACTIVE%"=="1" pause
        exit /b 1
    )
)

:: Execute the PowerShell bootstrapper with execution policy bypass
"%PS_EXE%" -NoProfile -ExecutionPolicy Bypass -File "%PS_HELPER%" %*
set "EXIT_CODE=%ERRORLEVEL%"

if not "%EXIT_CODE%"=="0" (
    echo.
    echo  ======================================================================
    echo   [!] RAISE launcher exited with error code %EXIT_CODE%.
    echo  ======================================================================
    if not "%RAISE_NONINTERACTIVE%"=="1" (
        echo   Press any key to close this terminal...
        pause >nul
    )
)
endlocal
exit /b %EXIT_CODE%
