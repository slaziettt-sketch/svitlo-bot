@echo off
setlocal EnableExtensions
cd /d "%~dp0"
title SvitloBot
set "LOG=%~dp0start-log.txt"
echo === SvitloBot %DATE% %TIME% ===> "%LOG%"
echo Folder: %CD%>> "%LOG%"

echo.
echo  === SvitloBot ===
echo  Log file: start-log.txt
echo.

set "PYEXE="

where py >nul 2>nul
if not errorlevel 1 (
  for /f "delims=" %%I in ('where py') do (
    if not defined PYEXE set "PYEXE=%%I"
  )
  set "PYLAUNCH=py -3"
)

if not defined PYEXE (
  where python >nul 2>nul
  if not errorlevel 1 (
    for /f "delims=" %%I in ('where python') do (
      if not defined PYEXE set "PYEXE=%%I"
    )
    set "PYLAUNCH=python"
  )
)

if not defined PYEXE if exist "%LocalAppData%\Programs\Python\Python313\python.exe" (
  set "PYEXE=%LocalAppData%\Programs\Python\Python313\python.exe"
  set "PYLAUNCH=%LocalAppData%\Programs\Python\Python313\python.exe"
)
if not defined PYEXE if exist "%LocalAppData%\Programs\Python\Python312\python.exe" (
  set "PYEXE=%LocalAppData%\Programs\Python\Python312\python.exe"
  set "PYLAUNCH=%LocalAppData%\Programs\Python\Python312\python.exe"
)
if not defined PYEXE if exist "%LocalAppData%\Programs\Python\Python311\python.exe" (
  set "PYEXE=%LocalAppData%\Programs\Python\Python311\python.exe"
  set "PYLAUNCH=%LocalAppData%\Programs\Python\Python311\python.exe"
)

if not defined PYEXE (
  echo  [ERROR] Python not found.
  echo  Install Python 3.11+ from https://www.python.org/downloads/
  echo  Enable checkbox: Add python.exe to PATH
  echo Python not found>> "%LOG%"
  start "" "https://www.python.org/downloads/"
  goto FAIL
)

echo  Using: %PYLAUNCH%
echo Using: %PYLAUNCH%>> "%LOG%"
%PYLAUNCH% --version >> "%LOG%" 2>&1
%PYLAUNCH% --version
if errorlevel 1 (
  echo  [ERROR] Python found but failed to start.
  echo python --version failed>> "%LOG%"
  goto FAIL
)

%PYLAUNCH% -c "import sys; raise SystemExit(0 if sys.version_info >= (3, 11) else 1)" >> "%LOG%" 2>&1
if errorlevel 1 (
  echo  [ERROR] Need Python 3.11 or newer.
  echo Python too old>> "%LOG%"
  goto FAIL
)

if not exist ".venv\Scripts\python.exe" (
  echo  [1/3] Creating virtual environment...
  %PYLAUNCH% -m venv .venv >> "%LOG%" 2>&1
  if errorlevel 1 (
    echo  [ERROR] Failed to create .venv
    echo venv failed>> "%LOG%"
    goto FAIL
  )
) else (
  echo  [1/3] Virtual environment OK.
)

if not exist ".venv\Scripts\python.exe" (
  echo  [ERROR] .venv\Scripts\python.exe missing
  echo venv python missing>> "%LOG%"
  goto FAIL
)

echo  [2/3] Installing dependencies (1-2 min)...
".venv\Scripts\python.exe" -m pip install --upgrade pip >> "%LOG%" 2>&1
".venv\Scripts\python.exe" -m pip install -r requirements.txt >> "%LOG%" 2>&1
if errorlevel 1 (
  echo  [ERROR] pip install failed. See start-log.txt
  echo pip install failed>> "%LOG%"
  goto FAIL
)

if not exist ".env" (
  if exist ".env.example" copy /Y ".env.example" ".env" >nul
  if not exist ".env" echo TELEGRAM_BOT_TOKEN=> ".env"
)

".venv\Scripts\python.exe" -c "from svitlo_bot.config import Config; raise SystemExit(0 if Config.from_env().token else 1)" >> "%LOG%" 2>&1
if errorlevel 1 (
  echo.
  echo  [!] Put your bot token into .env
  echo      Telegram -^> @BotFather -^> /newbot
  echo      Then set: TELEGRAM_BOT_TOKEN=your_token_here
  echo      Save with Ctrl+S and close Notepad.
  echo.
  echo token missing>> "%LOG%"
  notepad ".env"
  ".venv\Scripts\python.exe" -c "from svitlo_bot.config import Config; raise SystemExit(0 if Config.from_env().token else 1)" >> "%LOG%" 2>&1
  if errorlevel 1 (
    echo  [ERROR] Token still empty.
    start "" notepad ".env"
    goto FAIL
  )
)

echo  [3/3] Starting bot...
echo.
echo  ------------------------------------------
echo   Bot is running. Do NOT close this window.
echo   In Telegram send: /start
echo   Stop: Ctrl+C
echo  ------------------------------------------
echo.
echo starting bot>> "%LOG%"
".venv\Scripts\python.exe" -m svitlo_bot
set EC=%ERRORLEVEL%
echo bot exited code %EC%>> "%LOG%"
echo.
echo  Bot stopped (code %EC%).
if not "%EC%"=="0" goto FAIL
pause
exit /b 0

:FAIL
echo.
echo  ---------- ERROR ----------
echo  Log file: %LOG%
echo  Opening start-log.txt now.
echo FAILED>> "%LOG%"
start "" notepad "%LOG%"
echo.
pause
exit /b 1
