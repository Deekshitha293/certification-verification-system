@echo off
setlocal
cd /d "%~dp0"
if not exist ".venv\Scripts\python.exe" (
  echo Certificate Verifier is not set up.
  pause
  exit /b 0
)
".venv\Scripts\python.exe" run.py stop
timeout /t 3 >nul
