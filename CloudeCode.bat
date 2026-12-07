@echo off
cd /d "%~dp0"
call "%~dp0scripts\env.bat"
if not exist "%~dp0runtime\python\python.exe" (
  echo Portable Python is missing. Run: python scripts\bootstrap.py
  exit /b 2
)
"%~dp0runtime\python\python.exe" -m cloudecode %*
exit /b %ERRORLEVEL%
