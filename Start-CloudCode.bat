@echo off
cd /d "%~dp0"
if /I "%~1"=="cline" (
  powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%~dp0Start-CloudCode.ps1" %*
) else if /I "%~1"=="claude" (
  powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%~dp0Start-CloudCode.ps1" %*
) else (
  powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%~dp0Start-CloudCode.ps1" claude %*
)
if errorlevel 1 (
  echo.
  echo CloudCode завершился с ошибкой. Окно можно закрыть.
  pause
)
