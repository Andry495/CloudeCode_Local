@echo off
cd /d "%~dp0"
call "%~dp0scripts\env.bat"
if not exist "%~dp0runtime\python\python.exe" (
  echo Portable Python is missing.
  exit /b 2
)
"%~dp0runtime\python\python.exe" -m cloudecode stop
exit /b %ERRORLEVEL%
