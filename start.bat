@echo off
cd /d "%~dp0"
if not exist .venv\Scripts\python.exe (
  echo DocFill is not installed yet. Run install.bat first.
  pause
  exit /b 1
)
title DocFill - close this window to stop DocFill
.venv\Scripts\python.exe -m docfill %*
if errorlevel 1 pause
