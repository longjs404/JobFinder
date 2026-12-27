@echo off
chcp 65001 >nul
cd /d "%~dp0"
if not exist ".venv\Scripts\python.exe" ( echo Run start.bat first. & pause & exit /b 1 )
".venv\Scripts\python.exe" -m pip install -r requirements.txt --upgrade -i https://pypi.tuna.tsinghua.edu.cn/simple
echo Done.
pause
