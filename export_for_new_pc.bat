@echo off
REM ---------------------------------------------------------------------------
REM  Pack this PC's settings, data and keys into ONE zip, to run the bot on another PC.
REM
REM  What goes in: backend\.env, backend\order_bot.db (a safe copy, even while the bot
REM  runs) and backend\.secret_key (it unlocks the passwords saved in the dashboard).
REM  None of these are on GitHub, on purpose.
REM
REM  On the other PC: get the code (GitHub), put the zip in the project folder,
REM  double-click run.bat - it asks once and imports it.
REM
REM  The zip holds passwords and keys: USB stick or a private drive only, never email.
REM ---------------------------------------------------------------------------
setlocal
cd /d "%~dp0"
title Pack for another PC

set "PY=backend\.venv\Scripts\python.exe"
"%PY%" -c "import sys" >nul 2>&1 || set "PY=py -3"
%PY% -c "import sys" >nul 2>&1 || set "PY=python"

%PY% start.py --export
echo.
pause
