@echo off
chcp 65001 >nul
setlocal
cd /d "%~dp0"
set "OLD=%~dp0..\PostdocFinder"
if not exist "%OLD%\data\postdoc.db" (
  echo No previous PostdocFinder data found. Start JobFinder normally.
  pause
  exit /b 1
)
set "PF_DATA_DIR=%OLD%\data"
if exist "%OLD%\.venv\Scripts\python.exe" (
  "%OLD%\.venv\Scripts\python.exe" run.py
  if errorlevel 1 pause
) else (
  call "%~dp0启动.bat"
)
