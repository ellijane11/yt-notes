@echo off
setlocal
cd /d "%~dp0"
title Video notes (shared)
set "VENV=%USERPROFILE%\.yt-notes\venv"

if not exist "%VENV%\Scripts\python.exe" (
  echo First start: setting up. This takes a minute or two.
  python -m venv "%VENV%" || (echo Python 3.10 or newer is needed: https://www.python.org/downloads/ & pause & exit /b 1)
  "%VENV%\Scripts\python" -m pip install -q --disable-pip-version-check -r requirements.txt || (pause & exit /b 1)
)

where ffmpeg >nul 2>nul || (echo ffmpeg is missing. Install it with:  winget install Gyan.FFmpeg   then start again. & pause & exit /b 1)
where node >nul 2>nul || where deno >nul 2>nul || echo Note: YouTube downloads need Node.js. If they fail, install it from nodejs.org.

"%VENV%\Scripts\python" app.py --share
pause
