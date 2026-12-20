@echo off
set "ROOT=%~dp0.."
"%ROOT%\runtime\python\python.exe" -m graphify %*
