@echo off
cd /d "%~dp0"
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%~dp0Start-LiteLLMHost.ps1"
if errorlevel 1 (
  echo.
  echo LiteLLM не запустился. Окно можно закрыть.
  pause
)
