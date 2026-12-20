@echo off
cd /d "%~dp0"
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%~dp0Start-CloudCode.ps1" cline %*
if errorlevel 1 (
  echo.
  echo Cline завершился с ошибкой. Окно можно закрыть.
  pause
)
