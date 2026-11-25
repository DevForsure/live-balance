@echo off
REM Stops the whole Live Balance app. While it is stopped, switch presses are NOT recorded.
REM Elevates itself because the boot-time task runs as SYSTEM.
cd /d "%~dp0"
net session >nul 2>&1 || (
    powershell -NoProfile -Command "Start-Process -FilePath \"%~f0\" -Verb RunAs"
    exit /b
)
.venv\Scripts\python.exe app\run.py --stop
pause
