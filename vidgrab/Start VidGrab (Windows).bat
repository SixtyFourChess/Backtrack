@echo off
title VidGrab
cd /d "%~dp0"
if not exist ".venv\Scripts\python.exe" (
  echo First run: setting things up, this takes a minute...
  py -3 -m venv .venv 2>nul || python -m venv .venv
  if not exist ".venv\Scripts\python.exe" (
    echo.
    echo Python isn't installed. Get it from https://www.python.org/downloads/
    echo and tick "Add python.exe to PATH" during install. Then run this again.
    pause
    exit /b 1
  )
)
echo Checking for updates...
".venv\Scripts\python.exe" -m pip install -q --disable-pip-version-check --upgrade yt-dlp imageio-ffmpeg
".venv\Scripts\python.exe" vidgrab.py %*
pause
