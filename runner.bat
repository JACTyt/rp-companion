@echo off
setlocal EnableExtensions
title AI RP Companion
cd /d "%~dp0"

rem ---------------------------------------------------------------------------
rem One-click local start (Windows, no Docker).
rem Override any of these in runner.local.bat (git-ignored), e.g.:
rem   set COMFYUI_DIR=D:\AI\ComfyUI
rem   set COMFYUI_ARGS=--lowvram
rem ---------------------------------------------------------------------------
set "COMFYUI_DIR=%~dp0..\ComfyUI"
set "COMFYUI_ARGS=--lowvram"
set "BACKEND_PORT=8000"
set "FRONTEND_PORT=5173"
if exist "%~dp0runner.local.bat" call "%~dp0runner.local.bat"

where uv >nul 2>&1 || (echo [x] uv not found: https://docs.astral.sh/uv/ & goto :fail)
where npm >nul 2>&1 || (echo [x] Node.js not found: https://nodejs.org/ & goto :fail)

rem --- First run: install dependencies ---------------------------------------
if not exist "backend\.venv\Scripts\python.exe" (
  echo [*] Creating backend environment...
  pushd backend
  uv venv || (popd & goto :fail)
  uv pip install -r requirements.txt || (popd & goto :fail)
  popd
)
if not exist "frontend\node_modules" (
  echo [*] Installing frontend packages...
  pushd frontend
  call npm install || (popd & goto :fail)
  popd
)

rem --- Ollama (LLM) ----------------------------------------------------------
curl -s -o nul http://127.0.0.1:11434/api/version
if errorlevel 1 (
  where ollama >nul 2>&1 && (
    echo [*] Starting Ollama...
    start "Ollama" /min ollama serve
  ) || echo [!] Ollama is not running and not installed: chat will not work.
) else echo [ok] Ollama is already running.

rem --- ComfyUI (images) ------------------------------------------------------
curl -s -o nul http://127.0.0.1:8188/system_stats
if errorlevel 1 (
  if exist "%COMFYUI_DIR%\main.py" (
    echo [*] Starting ComfyUI from %COMFYUI_DIR%...
    start "ComfyUI" /min cmd /k "cd /d "%COMFYUI_DIR%" && .venv\Scripts\python main.py --listen 127.0.0.1 --port 8188 --disable-auto-launch %COMFYUI_ARGS%"
  ) else echo [!] ComfyUI not found in %COMFYUI_DIR%: images will not work. Set COMFYUI_DIR in runner.local.bat.
) else echo [ok] ComfyUI is already running.

rem --- Backend and frontend --------------------------------------------------
echo [*] Starting backend on :%BACKEND_PORT%...
start "RP Companion - backend" cmd /k "cd /d "%~dp0backend" && .venv\Scripts\python -m uvicorn app.main:app --port %BACKEND_PORT%"
echo [*] Starting frontend on :%FRONTEND_PORT%...
start "RP Companion - frontend" cmd /k "cd /d "%~dp0frontend" && npm run dev -- --port %FRONTEND_PORT% --strictPort"

rem --- Open the browser once the UI answers -----------------------------------
echo [*] Waiting for the UI...
for /l %%i in (1,1,60) do (
  curl -s -o nul http://127.0.0.1:%FRONTEND_PORT%/ && goto :ready
  timeout /t 1 /nobreak >nul
)
echo [!] The UI did not answer in 60 s. Check the "frontend" window.
goto :fail

:ready
start "" http://127.0.0.1:%FRONTEND_PORT%/
echo [ok] Running. Close the service windows to stop.
timeout /t 5 >nul
exit /b 0

:fail
pause
exit /b 1
