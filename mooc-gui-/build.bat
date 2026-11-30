@echo off
chcp 65001 >nul
title 打包 MOOC 助手
rem ---- 找到 Python ----
set "PY="
if exist "%USERPROFILE%\.dsh\dsh-runtimes\dsh-primary-runtime\dependencies\python\python.exe" set "PY=%USERPROFILE%\.dsh\dsh-runtimes\dsh-primary-runtime\dependencies\python\python.exe"
if "%PY%"=="" set "PY=python"

echo [1/2] 安装打包依赖（pyinstaller / PySide6 / playwright，清华镜像）...
"%PY%" -m pip install -U pyinstaller PySide6 playwright -i https://pypi.tuna.tsinghua.edu.cn/simple

echo [2/2] 开始打包（约几分钟）...
"%PY%" -m PyInstaller --noconsole --onefile --clean --name "MOOC助手" ^
  --icon icon.ico ^
  --collect-all playwright ^
  --add-data "mooc_web.py;." ^
  --add-data "config.json;." ^
  --add-data "icon.ico;." ^
  app.py

echo.
echo 完成！可执行文件在 dist\MOOC助手.exe
echo 双击即可运行，不会弹出任何黑色窗口。
echo 首次运行会把 mooc_web.py / icon.ico / config.json 解压到 exe 同目录（不要删除）。
pause
