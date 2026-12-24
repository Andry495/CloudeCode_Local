@echo off
setlocal
cd /d "%~dp0.."
powershell -NoProfile -ExecutionPolicy Bypass -File "workspace\Sync-AgentWindow.ps1" %*
