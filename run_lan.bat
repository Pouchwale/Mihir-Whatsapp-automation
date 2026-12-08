@echo off
REM ---------------------------------------------------------------------------
REM  Start the bot so OTHER computers / phones on the SAME office network can open it,
REM  at this PC's IP address (e.g. http://10.192.193.14:8000/admin/).
REM
REM  * Only your local network can reach it - not the internet, not WhatsApp/WATI.
REM    (Real customers need the Render deployment, which has a public https address.)
REM  * The first time, Windows Firewall must allow it. This file asks you, then Windows
REM    shows its own "Do you want to allow..." box. The rule lets in ONLY computers on
REM    your local network, ONLY on ports 8000-8010. Remove it any time with:
REM      netsh advfirewall firewall delete rule name="PouchWale Order Bot (LAN)"
REM  * Everyone still has to sign in. Create the owner account straight away.
REM ---------------------------------------------------------------------------
setlocal
cd /d "%~dp0"

netsh advfirewall firewall show rule name="PouchWale Order Bot (LAN)" >nul 2>&1
if errorlevel 1 (
    echo.
    echo  Windows Firewall does not yet let other computers reach the bot.
    echo  Allow computers on YOUR LOCAL NETWORK ONLY, on ports 8000-8010?
    choice /c YN /m " Add the firewall rule (Windows will ask for administrator approval)"
    if errorlevel 2 (
        echo  Not added - the bot will start, but other computers will not reach it.
    ) else (
        powershell -NoProfile -Command "Start-Process netsh -Verb RunAs -Wait -ArgumentList 'advfirewall firewall add rule name=\"PouchWale Order Bot (LAN)\" dir=in action=allow protocol=TCP localport=8000-8010 remoteip=localsubnet profile=any'"
        netsh advfirewall firewall show rule name="PouchWale Order Bot (LAN)" >nul 2>&1 && echo  Firewall rule added. || echo  The rule was not added ^(approval declined?^).
    )
)

call run.bat --lan %*
