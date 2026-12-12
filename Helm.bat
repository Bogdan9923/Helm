@echo off
rem Helm, the ai-rules app. Double-click to start; close this window to stop.
title Helm
cd /d "%~dp0app"
set "PY="
py -3 -c "import sys; sys.exit(0 if sys.version_info >= (3, 8) else 1)" >nul 2>nul && set "PY=py -3"
if not defined PY python -c "import sys; sys.exit(0 if sys.version_info >= (3, 8) else 1)" >nul 2>nul && set "PY=python"
if not defined PY (
  echo Helm needs Python 3.8 or newer.
  echo Get it from https://www.python.org/downloads/ and tick "Add python.exe to PATH" while installing.
  pause
  exit /b 1
)
echo Starting Helm. Your browser opens by itself.
echo Keep this window open while you use Helm; closing it stops Helm.
echo.
%PY% scripts\orchestrate.py app
if errorlevel 1 pause
