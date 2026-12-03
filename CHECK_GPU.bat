@echo off
setlocal
cd /d "%~dp0"
if not exist venv\Scripts\python.exe (
  echo Run START_HERE.bat first so the environment is created.
  pause
  exit /b 1
)
venv\Scripts\python.exe scripts\check_gpu.py
pause
