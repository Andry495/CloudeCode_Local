@echo off
cd /d "%~dp0"
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%~dp0Start-CloudCode-Web.ps1" %*
if errorlevel 1 (
  echo.
  echo Конвертер завершился с ошибкой. Окно можно закрыть.
  pause
)
