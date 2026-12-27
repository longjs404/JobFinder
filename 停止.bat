@echo off
curl -s -X POST -H "X-PF: 1" http://127.0.0.1:8766/api/shutdown >nul 2>nul
echo JobFinder stopped.
timeout /t 2 >nul
