@echo off
rem Development mode: backend with auto-reload on :8000 + Vite dev server on :5173
setlocal
cd /d "%~dp0.."
start "ImageForge backend" cmd /k "cd backend && ..\venv\Scripts\python.exe -m uvicorn app.main:app --host 127.0.0.1 --port 8000 --reload"
start "ImageForge frontend" cmd /k "cd frontend && npm run dev -- --open"
endlocal
