@echo off
set "ROOT=%~dp0.."
set "PLAYWRIGHT_BROWSERS_PATH=%ROOT%\runtime\playwright-browsers"
"%ROOT%\runtime\node\node.exe" "%ROOT%\bin\run-mcp.js" "@playwright/mcp" %*
