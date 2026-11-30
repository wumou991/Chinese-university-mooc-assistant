@echo off
chcp 65001 >nul
title MOOC 助手
rem ---- 找到 Python（优先 DSH 内置运行时，其次系统 python）----
set "PY="
if exist "%USERPROFILE%\.dsh\dsh-runtimes\dsh-primary-runtime\dependencies\python\python.exe" set "PY=%USERPROFILE%\.dsh\dsh-runtimes\dsh-primary-runtime\dependencies\python\python.exe"
if "%PY%"=="" set "PY=python"
set "PYW="
if exist "%USERPROFILE%\.dsh\dsh-runtimes\dsh-primary-runtime\dependencies\python\pythonw.exe" set "PYW=%USERPROFILE%\.dsh\dsh-runtimes\dsh-primary-runtime\dependencies\python\pythonw.exe"
if "%PYW%"=="" set "PYW=pythonw"

rem ---- 首次运行自动安装 PySide6（清华镜像）----
"%PY%" -c "import PySide6" >nul 2>nul
if errorlevel 1 (
    echo 首次运行：正在安装 PySide6 图形库（约 1 分钟）...
    "%PY%" -m pip install PySide6 -i https://pypi.tuna.tsinghua.edu.cn/simple
)

rem ---- 用 pythonw 启动：无黑色控制台窗口 ----
start "" "%PYW%" "%~dp0app.py"
