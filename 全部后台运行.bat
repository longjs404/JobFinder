@echo off
setlocal
cd /d "%~dp0"
if not exist ".venv\Scripts\pythonw.exe" (
  echo Run JobFinder once to prepare the local runtime.
  pause
  exit /b 1
)
start "" /b ".venv\Scripts\pythonw.exe" "suite_background.py"
