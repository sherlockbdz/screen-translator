@echo off
setlocal
cd /d "%~dp0"

if not exist ".venv\Scripts\python.exe" (
    echo ÉĞÎ´°²×°ÒÀÀµ£¬ÇëÏÈË«»÷ install.bat
    pause
    exit /b 1
)

".venv\Scripts\python.exe" app.py --selftest
pause
