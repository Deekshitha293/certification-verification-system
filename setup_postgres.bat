@echo off
setlocal EnableExtensions
title Certificate Verifier - PostgreSQL setup
cd /d "%~dp0"
echo.
echo  ============================================================
echo   Certificate Verifier - use PostgreSQL as the database
echo  ============================================================
echo.
echo  Before this step:
echo   1. Run setup_windows.bat once.
echo   2. Install PostgreSQL 16 - free - from
echo      https://www.postgresql.org/download/windows/
echo      Keep the default options and port 5432. WRITE DOWN the password
echo      you choose for the "postgres" user. It runs as a Windows service.
echo.
echo  This step creates a database "certverify" and a limited account for the app,
echo  and saves the connection in the file .env - never uploaded to GitHub.
echo.
if not exist ".venv\Scripts\python.exe" (
  echo  [PROBLEM] Run setup_windows.bat first.
  pause
  exit /b 1
)
set "VPY=%~dp0.venv\Scripts\python.exe"
"%VPY%" -m pip install --disable-pip-version-check --quiet -r requirements.txt
"%VPY%" run.py setup-postgres
if errorlevel 1 (
  echo.
  echo  Setup did not finish, see the message above.
  pause
  exit /b 1
)
echo.
"%VPY%" run.py check
echo.
if exist "data\certverify.db" (
  echo  An existing built-in database was found: data\certverify.db
  choice /C YN /M "  Copy its data into PostgreSQL now - recommended"
  if not errorlevel 2 call "%~dp0migrate_to_postgres.bat"
)
echo.
echo  Done. Start the app as usual with start.bat.
pause
