@echo off
cd /d "%~dp0"
call "%~dp0scripts\env.bat"
if not exist "%~dp0runtime\python\python.exe" (
  echo Portable Python is missing. Run: python scripts\bootstrap.py
  pause
  exit /b 2
)
"%~dp0runtime\python\python.exe" -m cloudecode connect
if errorlevel 1 (
  pause
  exit /b 1
)
rem Claude always talks to the gateway 127.0.0.1:8765; the backend is chosen in connect.
call "%~dp0cache\run\claude-env.bat"
set "CLAUDE_BIN=%~dp0runtime\claude\node_modules\@anthropic-ai\claude-code\bin\claude.exe"
if not exist "%CLAUDE_BIN%" (
  echo Claude Code is missing in runtime\claude
  pause
  exit /b 2
)
if "%CLAUDE_BARE%"=="1" (
  "%CLAUDE_BIN%" --bare --tools "Bash,Read,Edit,Write,Grep,Glob,Agent" --strict-mcp-config --mcp-config "%CLAUDE_MCP%" --system-prompt-snapshot off --system-prompt-file "%CLAUDE_PROMPT%" %*
) else (
  "%CLAUDE_BIN%" --tools "Bash,Read,Edit,Write,Grep,Glob" --disable-slash-commands --system-prompt-snapshot off --system-prompt-file "%CLAUDE_PROMPT%" %*
)
exit /b %ERRORLEVEL%
