@echo off
setlocal EnableExtensions
title Certificate Verifier - Setup
cd /d "%~dp0"
echo.
echo  ============================================================
echo   Certificate Verifier - one-time setup
echo   Free, runs only on this computer. No administrator rights needed.
echo  ============================================================
echo.

rem ---- 1. Find Python 3.12 or newer (the "py" launcher first, then "python")
set "PY="
for %%V in (3.13 3.12 3.14) do (
  if not defined PY (
    py -%%V -c "import sys" >nul 2>nul && set "PY=py -%%V"
  )
)
if not defined PY (
  python -c "import sys; sys.exit(0 if sys.version_info >= (3, 12) else 1)" >nul 2>nul && set "PY=python"
)
if not defined PY (
  echo  [PROBLEM] Python 3.12 or newer was not found on this computer.
  echo.
  echo   1. Open https://www.python.org/downloads/windows/
  echo   2. Download the latest "Windows installer, 64-bit".
  echo   3. Run it. On the first screen TICK "Add python.exe to PATH",
  echo      then click "Install Now". No administrator rights are needed.
  echo   4. Close this window and double-click setup_windows.bat again.
  echo.
  pause
  exit /b 1
)
echo  [OK] Found Python:
%PY% --version

rem ---- 2. Private Python environment for this app (folder .venv)
if not exist ".venv\Scripts\python.exe" (
  echo.
  echo  Creating the app's Python environment in .venv ...
  %PY% -m venv .venv
  if errorlevel 1 (
    echo  [PROBLEM] Could not create the Python environment.
    pause
    exit /b 1
  )
)
set "VPY=%~dp0.venv\Scripts\python.exe"

echo.
echo  Installing the required packages (first time: a few minutes) ...
"%VPY%" -m pip install --disable-pip-version-check --quiet --upgrade pip
"%VPY%" -m pip install --disable-pip-version-check --quiet -r requirements.txt
if errorlevel 1 (
  echo  [PROBLEM] Installing packages failed. Check the internet connection and run setup again.
  pause
  exit /b 1
)
echo  [OK] Packages installed.

rem ---- 3. Check Tesseract, prepare the data folder and database
echo.
"%VPY%" run.py check
if errorlevel 1 (
  echo.
  echo  Setup found a problem, see the messages above.
  pause
  exit /b 1
)

rem ---- 4. Optional desktop shortcut (no admin rights needed)
set "CV_HOME=%~dp0"
echo.
choice /C YN /M "  Create a desktop shortcut 'Start Certificate Verifier'"
if errorlevel 2 goto :skipshortcut
powershell -NoProfile -Command "$d=[Environment]::GetFolderPath('Desktop'); $s=(New-Object -ComObject WScript.Shell).CreateShortcut((Join-Path $d 'Start Certificate Verifier.lnk')); $s.TargetPath=(Join-Path $env:CV_HOME 'start.bat'); $s.WorkingDirectory=$env:CV_HOME; $s.Description='Start Certificate Verifier'; $s.Save()"
if errorlevel 1 (echo  Could not create the shortcut; use start.bat in this folder instead.) else (echo  [OK] Shortcut created on the desktop.)
:skipshortcut

echo.
echo  ============================================================
echo   Setup finished.
echo   To start: double-click "Start Certificate Verifier" on the desktop
echo             (or start.bat in this folder). The browser opens by itself.
echo   To stop:  close the black window, or double-click stop.bat.
echo.
echo   Department server: for PostgreSQL instead of the built-in
echo   database, run setup_postgres.bat once - see README.
echo  ============================================================
echo.
choice /C YN /M "  Start Certificate Verifier now"
if errorlevel 2 exit /b 0
call "%~dp0start.bat"
