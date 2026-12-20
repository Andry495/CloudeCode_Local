@echo off
set "ROOT=%~dp0.."
"%ROOT%\runtime\python\python.exe" "%ROOT%\workspace\agent-memory\ledger.py" %*
