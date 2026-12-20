@echo off
setlocal EnableExtensions
title Certificate Verifier - copy data to PostgreSQL
cd /d "%~dp0"
echo.
echo  Copies all data from the built-in database - data\certverify.db - into PostgreSQL.
echo  The original file is backed up first and is NOT changed.
echo  Stop the app first - close its black window or run stop.bat.
echo.
if not exist ".venv\Scripts\python.exe" (
  echo  [PROBLEM] Run setup_windows.bat first.
  pause
  exit /b 1
)
"%~dp0.venv\Scripts\python.exe" run.py stop
"%~dp0.venv\Scripts\python.exe" run.py migrate-db
if errorlevel 1 (
  echo.
  echo  The copy did not finish. Nothing was changed; the app still uses the old database
  echo  until DATABASE_URL is set in .env. See the message above.
  pause
  exit /b 1
)
echo.
pause
