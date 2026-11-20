@echo off
setlocal EnableExtensions
chcp 65001 >nul
set "PYTHONUTF8=1"
cd /d "%~dp0"

echo [EchoMeet] 安装依赖（需要本机已有 Python 3.12）...

set "VENV=%~dp0.venv"

if exist "%VENV%\Scripts\python.exe" goto check_venv

rem 优先使用用户指定的解释器，其次 py -3.12 启动器，最后 PATH 中的 python
if defined ECHOMEET_PYTHON (
    echo [提示] 使用 ECHOMEET_PYTHON 指定的解释器创建虚拟环境...
    "%ECHOMEET_PYTHON%" -m venv "%VENV%"
    if exist "%VENV%\Scripts\python.exe" goto check_venv
    echo [错误] 使用 "%ECHOMEET_PYTHON%" 创建虚拟环境失败。
    goto fail
)

py -3.12 -m venv "%VENV%" >nul 2>&1
if exist "%VENV%\Scripts\python.exe" goto check_venv

python -m venv "%VENV%" >nul 2>&1
if exist "%VENV%\Scripts\python.exe" goto check_venv

echo [错误] 未找到可用的 Python 3.12。
echo        请安装 Python 3.12，或设置环境变量后重试：
echo        set ECHOMEET_PYTHON=D:\path\to\python312\python.exe
goto fail

:check_venv
"%VENV%\Scripts\python.exe" -c "import sys; sys.exit(0 if sys.version_info[:2]==(3,12) else 1)"
if errorlevel 1 (
    echo [错误] .venv 中的 Python 不是 3.12。
    echo        请手动删除 .venv 目录后，用 Python 3.12 重新运行本脚本。
    goto fail
)

echo [EchoMeet] 升级 pip 并安装项目依赖（开发模式）...
set "PIP_INDEX_ARGS="
if defined ECHOMEET_PIP_INDEX set "PIP_INDEX_ARGS=-i %ECHOMEET_PIP_INDEX%"

"%VENV%\Scripts\python.exe" -m pip install %PIP_INDEX_ARGS% --upgrade pip
if errorlevel 1 goto fail_pip

"%VENV%\Scripts\python.exe" -m pip install %PIP_INDEX_ARGS% -e ".[dev]"
if errorlevel 1 goto fail_pip

echo.
echo [完成] 安装成功。可运行 start.bat 启动双窗口，doctor.bat 检查环境。
exit /b 0

:fail_pip
echo.
echo [错误] 依赖安装失败。请检查网络；可设置国内镜像后重试，例如：
echo        set ECHOMEET_PIP_INDEX=https://mirrors.ustc.edu.cn/pypi/simple
:fail
exit /b 1