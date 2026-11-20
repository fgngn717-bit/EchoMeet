@echo off
setlocal EnableExtensions
chcp 65001 >nul
set "PYTHONUTF8=1"
cd /d "%~dp0"

if not exist ".venv\Scripts\python.exe" (
    echo [提示] 未检测到虚拟环境，先执行安装...
    call "%~dp0install.bat"
    if errorlevel 1 exit /b 1
)

".venv\Scripts\python.exe" -m echomeet.app.main %*
if errorlevel 1 (
    echo.
    echo [错误] 启动失败。请运行 doctor.bat 查看环境诊断。
    exit /b 1
)
exit /b 0