@echo off
setlocal
cd /d "%~dp0..\JobFinder" || goto missing
if not exist ".venv\Scripts\pythonw.exe" goto missing
if not exist "run.py" goto missing
start "" /b ".venv\Scripts\pythonw.exe" run.py --linkhub
exit /b 0
:missing
echo Keep the LinkHub and JobFinder folders side by side. Extract the whole portable bundle.
pause
exit /b 1
