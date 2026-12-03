@echo off
setlocal
cd /d "%~dp0"
title ImageForge - video self-test
if not exist "venv\Scripts\python.exe" (
  echo Run START_HERE.bat first.
  pause
  exit /b 1
)
"venv\Scripts\python.exe" scripts\video_selftest.py
echo.
echo A copy of this report was saved to video_selftest.log
pause
