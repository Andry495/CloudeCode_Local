@echo off
cd /d "%~dp0.."
call "%~dp0env.bat"
if not exist "%~dp0..\runtime\python\python.exe" (
  echo Portable Python is missing.
  exit /b 2
)
"%~dp0..\runtime\python\python.exe" -m cloudecode serve --foreground %*
exit /b %ERRORLEVEL%
