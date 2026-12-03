@echo off
setlocal
cd /d "%~dp0"
title ImageForge - Deep scan setup
if not exist "venv\Scripts\python.exe" (
  echo Run START_HERE.bat first.
  pause
  exit /b 1
)
echo Installing the optional browser engine used by "Deep scan" and JavaScript pages...
"venv\Scripts\python.exe" -m pip install playwright
if errorlevel 1 goto :fail
"venv\Scripts\python.exe" -m playwright install chromium
if errorlevel 1 goto :fail
echo.
echo Done. Restart ImageForge, then tick "Deep scan" on the Videos page.
pause
exit /b 0
:fail
echo.
echo [ERROR] Setup failed. Messages are above.
pause
exit /b 1
