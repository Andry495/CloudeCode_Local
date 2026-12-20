@echo off
set "ROOT=%~dp0.."
if not exist "%ROOT%\claude-home" mkdir "%ROOT%\claude-home"
set "MEMORY_FILE_PATH=%ROOT%\claude-home\memory.json"
"%ROOT%\runtime\node\node.exe" "%ROOT%\bin\run-mcp.js" "@modelcontextprotocol/server-memory" %*
