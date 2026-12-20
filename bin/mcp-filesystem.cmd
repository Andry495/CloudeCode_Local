@echo off
set "ROOT=%~dp0.."
"%ROOT%\runtime\node\node.exe" "%ROOT%\bin\run-mcp.js" "@modelcontextprotocol/server-filesystem" "%ROOT%\workspace" "%ROOT%" %*
