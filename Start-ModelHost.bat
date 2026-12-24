@echo off
cd /d "%~dp0"
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%~dp0Start-ModelHost.ps1"
if errorlevel 1 (
  echo.
  echo Модель не запустилась. Окно можно закрыть.
  pause
)
