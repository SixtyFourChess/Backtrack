#!/bin/bash
cd "$(dirname "$0")"
if [ ! -x .venv/bin/python ]; then
  if ! command -v python3 >/dev/null 2>&1; then
    echo "Python isn't installed. Get it from https://www.python.org/downloads/ then run this again."
    read -p "Press Enter to close"; exit 1
  fi
  echo "First run: setting things up, this takes a minute..."
  python3 -m venv .venv || { read -p "Couldn't create environment. Press Enter"; exit 1; }
fi
echo "Checking for updates..."
.venv/bin/python -m pip install -q --disable-pip-version-check --upgrade yt-dlp imageio-ffmpeg
.venv/bin/python vidgrab.py "$@"
