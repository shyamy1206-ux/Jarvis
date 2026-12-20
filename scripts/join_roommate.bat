@echo off
REM Double-click helper for a roommate to join a JARVIS project on the same Wi-Fi.
echo Setting up lightweight JARVIS teammate client...
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0setup_roommate.ps1"
if errorlevel 1 (
    echo Setup failed. Please check the messages above.
    pause
)
