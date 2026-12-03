@echo off
cd /d "%~dp0"
echo Reinstalling the packages ImageForge needs (your images, videos and settings are kept)...
if exist "venv\.imageforge_ready_v3" del "venv\.imageforge_ready_v3"
call START_HERE.bat
