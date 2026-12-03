@echo off
REM ---------------------------------------------------------------------------
REM  PouchWale Order Status Bot - LOCAL launcher. Double-click to start.
REM
REM  First run sets everything up by itself (takes a few minutes, needs internet):
REM    * finds Python 3.12 (3.11 / 3.13 also work) and builds backend\.venv
REM    * installs the libraries, and again whenever requirements.txt changes
REM    * creates backend\.env from .env.example if there is none
REM  Every run: picks a free port, starts the server on THIS computer only, and opens
REM  the dashboard in your browser as soon as it answers.
REM
REM  Close this window (or press Ctrl+C) to stop the server.
REM  Not for the live server: Render / the scripts in backend\scripts do that.
REM ---------------------------------------------------------------------------
setlocal
cd /d "%~dp0"
title PouchWale Order Bot (local)

set "VENV_PY=backend\.venv\Scripts\python.exe"

REM A working environment already? (a copy made on another PC points at a Python that is not here)
if exist "%VENV_PY%" (
    "%VENV_PY%" -c "import sys" >nul 2>&1 && goto :run
    echo The Python environment in backend\.venv was made on another computer - rebuilding it.
)

echo Looking for Python 3.12 ...
set "SYS_PY="
for %%V in (3.12 3.13 3.11) do (
    if not defined SYS_PY (
        py -%%V -c "import sys" >nul 2>&1 && set "SYS_PY=py -%%V"
    )
)
if not defined SYS_PY (
    python -c "import sys; raise SystemExit(0 if (3,11) <= sys.version_info[:2] <= (3,13) else 1)" >nul 2>&1 && set "SYS_PY=python"
)
if not defined SYS_PY call :install_python
if not defined SYS_PY (
    echo.
    echo  Python 3.12 was not found.
    echo  Install it from https://www.python.org/downloads/release/python-31210/
    echo  ^(tick "Add python.exe to PATH"^), then double-click this file again.
    echo.
    pause
    exit /b 1
)

echo Creating the Python environment with %SYS_PY% ...
%SYS_PY% -m venv --clear backend\.venv
if errorlevel 1 (
    echo Could not create backend\.venv - see the message above.
    pause
    exit /b 1
)

:run
"%VENV_PY%" start.py %*
echo.
echo The server has stopped.
pause
exit /b

REM ---- a new PC without Python: offer Windows' own installer (winget), asking first ----
:install_python
where winget >nul 2>&1 || exit /b
echo.
echo  Python 3.12 is not installed on this PC. It is needed once, to run the bot.
choice /c YN /m " Install Python 3.12 now with Windows' installer (winget)"
if errorlevel 2 exit /b
winget install -e --id Python.Python.3.12 --scope user
for %%P in ("%LOCALAPPDATA%\Programs\Python\Python312\python.exe" "%ProgramFiles%\Python312\python.exe") do (
    if not defined SYS_PY if exist %%P set "SYS_PY=%%~P"
)
if defined SYS_PY set "SYS_PY="%SYS_PY%""
exit /b
