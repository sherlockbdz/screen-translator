@echo off
setlocal EnableExtensions
cd /d "%~dp0"
title 实时屏幕翻译 - 安装依赖

set "PY="
for %%P in ("py -3" "python" "python3") do (
    if not defined PY (
        %%~P -c "import tkinter, sys; sys.exit(0 if sys.version_info >= (3, 9) else 1)" >nul 2>nul
        if not errorlevel 1 set "PY=%%~P"
    )
)

if not defined PY (
    echo [错误] 没找到带 tkinter 的 Python 3.9+。
    echo        请到 https://www.python.org/downloads/ 安装官方 Python，默认自带 tkinter。
    pause
    exit /b 1
)

echo 使用解释器: %PY%

if exist ".venv\Scripts\python.exe" (
    ".venv\Scripts\python.exe" -c "import tkinter" >nul 2>nul
    if errorlevel 1 (
        echo 现有虚拟环境缺少 tkinter，正在重建...
        %PY% -m venv --clear .venv
        if errorlevel 1 (echo [错误] 重建虚拟环境失败 & pause & exit /b 1)
    )
) else (
    %PY% -m venv .venv
    if errorlevel 1 (echo [错误] 创建虚拟环境失败 & pause & exit /b 1)
)

echo 正在安装依赖，首次约 1 到 3 分钟...
".venv\Scripts\python.exe" -m pip install --upgrade pip >nul
".venv\Scripts\python.exe" -m pip install -r requirements.txt
if errorlevel 1 (
    echo [错误] 依赖安装失败，请检查网络后重新运行 install.bat
    pause
    exit /b 1
)

echo.
echo 安装完成！双击 start.bat 即可启动。
echo 也可先运行 selftest.bat 自测 OCR 与翻译是否正常。
pause
