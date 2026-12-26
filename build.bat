@echo off
setlocal
cd /d "%~dp0"
title 实时屏幕翻译 - 打包 exe

if not exist ".venv\Scripts\python.exe" (
    echo 尚未安装依赖，请先双击 install.bat
    pause
    exit /b 1
)

".venv\Scripts\python.exe" -m PyInstaller --version >nul 2>nul
if errorlevel 1 (
    echo 正在安装 PyInstaller...
    ".venv\Scripts\python.exe" -m pip install pyinstaller
    if errorlevel 1 (echo [错误] PyInstaller 安装失败 & pause & exit /b 1)
)

echo 正在打包，约 1 分钟...
".venv\Scripts\python.exe" -m PyInstaller --noconfirm --clean --onefile --windowed --name ScreenTranslator --collect-all rapidocr_onnxruntime --collect-all onnxruntime app.py
if errorlevel 1 (
    echo [错误] 打包失败，请查看上方报错
    pause
    exit /b 1
)

echo.
echo 打包完成：dist\ScreenTranslator.exe
echo 使用提示：把 config.json 放在 exe 同目录即可沿用当前配置（区域、热键、AI key）。
pause
