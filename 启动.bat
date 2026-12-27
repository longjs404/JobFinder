@echo off
chcp 65001 >nul
setlocal
cd /d "%~dp0"
title JobFinder
if exist ".venv\Scripts\python.exe" goto run

set "PY="
where py >nul 2>nul && py -3 -c "import sys; sys.exit(0 if sys.version_info>=(3,10) else 1)" >nul 2>nul && set "PY=py -3"
if not defined PY where python >nul 2>nul && python -c "import sys; sys.exit(0 if sys.version_info>=(3,10) else 1)" >nul 2>nul && set "PY=python"
if not defined PY if exist "%USERPROFILE%\.workbuddy-ai\binaries\python\versions\3.13.12\python.exe" set PY="%USERPROFILE%\.workbuddy-ai\binaries\python\versions\3.13.12\python.exe"
if not defined PY (
  echo.
  echo [!] Python 3.10+ not found. Install it from https://www.python.org/downloads/
  echo     and tick "Add Python to PATH", then run this file again.
  pause
  exit /b 1
)
echo First run: creating a private Python environment and installing packages (1-3 min)...
%PY% -m venv .venv
if errorlevel 1 ( echo [!] Could not create .venv & pause & exit /b 1 )
".venv\Scripts\python.exe" -m pip install -q --upgrade pip -i https://pypi.tuna.tsinghua.edu.cn/simple
".venv\Scripts\python.exe" -m pip install -r requirements.txt -i https://pypi.tuna.tsinghua.edu.cn/simple
if errorlevel 1 ".venv\Scripts\python.exe" -m pip install -r requirements.txt
if errorlevel 1 ( echo [!] Package install failed. Check your network/proxy and retry. & pause & exit /b 1 )

:run
echo Starting JobFinder ... (close this window to quit)
".venv\Scripts\python.exe" run.py %*
if errorlevel 1 pause
