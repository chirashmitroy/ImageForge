@echo off
setlocal EnableExtensions
cd /d "%~dp0"
title ImageForge Studio
echo.
echo ==============================================
echo   ImageForge Studio - starting
echo   Folder: %CD%
echo ==============================================
echo.
set "LOG=%~dp0launcher.log"
echo Launcher started %DATE% %TIME% > "%LOG%"

if not exist "backend\run.py" goto :badfolder

rem ---- find a working Python (py launcher first, then python) ----
set "PYEXE="
py -3 -c "import sys;print(sys.version)" >nul 2>&1
if not errorlevel 1 set "PYEXE=py -3"
if defined PYEXE goto :havepy
python -c "import sys;print(sys.version)" >nul 2>&1
if not errorlevel 1 set "PYEXE=python"
if defined PYEXE goto :havepy
goto :nopython

:havepy
echo Using Python: %PYEXE%
%PYEXE% --version
echo Python: %PYEXE% >> "%LOG%"

if exist "venv\Scripts\python.exe" goto :venvok
echo Creating virtual environment (one time)...
%PYEXE% -m venv venv >> "%LOG%" 2>&1
if errorlevel 1 goto :fail
:venvok

if exist "venv\.imageforge_ready_v3" goto :run
echo.
echo Installing packages (one time, several minutes; also after an update). Please wait...
"venv\Scripts\python.exe" -m pip install --upgrade pip >> "%LOG%" 2>&1
"venv\Scripts\python.exe" -m pip install -r backend\requirements.txt
if errorlevel 1 goto :fail

nvidia-smi >nul 2>&1
if errorlevel 1 goto :ortcpu
echo.
echo NVIDIA GPU found - installing the GPU engine (it brings its own CUDA libraries; nothing else to install)
"venv\Scripts\python.exe" -m pip uninstall -y onnxruntime onnxruntime-gpu >> "%LOG%" 2>&1
"venv\Scripts\python.exe" -m pip install "onnxruntime-gpu[cuda,cudnn]>=1.21,<1.25"
if errorlevel 1 goto :fail
goto :ortdone
:ortcpu
"venv\Scripts\python.exe" -m pip show onnxruntime-gpu >nul 2>&1
if not errorlevel 1 goto :ortdone
"venv\Scripts\python.exe" -m pip show onnxruntime >nul 2>&1
if not errorlevel 1 goto :ortdone
echo No NVIDIA GPU found - installing onnxruntime (CPU)
"venv\Scripts\python.exe" -m pip install onnxruntime
if errorlevel 1 goto :fail
:ortdone
echo ready> "venv\.imageforge_ready_v3"

:run
if not exist models mkdir models
echo.
"venv\Scripts\python.exe" scripts\doctor.py
if errorlevel 1 goto :doctorfail
echo Starting server. Your browser will open http://127.0.0.1:8000
echo Keep this window open. Close it to stop the app.
echo.
"venv\Scripts\python.exe" backend\run.py
echo.
echo Server stopped (see messages above).
pause
exit /b 0

:doctorfail
echo.
echo [ERROR] The health check above found a problem that must be fixed first.
pause
exit /b 1

:badfolder
echo [ERROR] Cannot find backend\run.py next to this file.
echo You probably ran it from inside the zip. Right-click the zip,
echo choose "Extract All...", then open the extracted folder and run it again.
pause
exit /b 1

:nopython
echo [ERROR] Python was not found (or "python" just opens the Microsoft Store).
echo.
echo Fix: install Python 3.12 from https://www.python.org/downloads/
echo and TICK "Add python.exe to PATH" in the installer. Then run this again.
echo (If Python is already installed, Windows Settings ^> Apps ^> Advanced app settings
echo  ^> App execution aliases ^> turn OFF the python.exe / python3.exe aliases.)
pause
exit /b 1

:fail
echo.
echo [ERROR] Something failed. Messages are above and in launcher.log.
echo If it is a download error, check your internet connection and run this again.
pause
exit /b 1
