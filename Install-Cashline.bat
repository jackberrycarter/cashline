@echo off
title Cashline - Easy Windows Installer
echo Launching Cashline installer...
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0install-windows.ps1"
if errorlevel 1 (
    echo.
    echo Something went wrong. Read the message above and press any key to close.
    pause >nul
)
