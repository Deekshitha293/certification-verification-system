@echo off
setlocal
title Certificate Verifier - keep this window open
cd /d "%~dp0"
if not exist ".venv\Scripts\python.exe" (
  echo.
  echo  Certificate Verifier is not set up yet.
  echo  Double-click setup_windows.bat first.
  echo.
  pause
  exit /b 1
)
".venv\Scripts\python.exe" run.py %*
if errorlevel 1 (
  echo.
  echo  Certificate Verifier stopped because of the problem shown above.
  pause
)
