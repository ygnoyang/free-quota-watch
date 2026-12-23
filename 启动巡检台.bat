@echo off
chcp 65001 >nul
cd /d "%~dp0"
title 免费 AI 额度巡检台
rem ==== 优先无窗口启动：pyw -3，其次 pythonw ====
pyw -3 -c "import sys; assert sys.version_info[0]>=3" >nul 2>nul
if not errorlevel 1 goto FOUND_PYW
pythonw -c "import sys; assert sys.version_info[0]>=3" >nul 2>nul
if not errorlevel 1 goto FOUND_PYTHONW
rem ==== 没有无窗口解释器，回退到普通解释器（保留黑窗口） ====
echo 未检测到无窗口 Python（pyw / pythonw），改用普通方式启动。
echo 注意：这种方式会保留一个黑色命令行窗口，请保持窗口开启，关掉窗口即停止巡检台。
echo 也可以在每个页面点“退出巡检台”按钮停止服务。
echo.
py -3 -c "import sys; assert sys.version_info[0]>=3" >nul 2>nul
if not errorlevel 1 goto FALLBACK_PY
python -c "import sys; assert sys.version_info[0]>=3" >nul 2>nul
if not errorlevel 1 goto FALLBACK_PYTHON
echo 没找到 Python 3，巡检台暂时启动不了。
echo.
echo 请按下面三步操作：
echo   1. 到 https://www.python.org/downloads/ 下载并安装 Python 3
echo   2. 安装时务必勾选 Add Python to PATH
echo   3. 装好后重新双击本文件即可
echo.
pause
exit /b 1
:FOUND_PYW
echo 正在启动巡检台（无窗口），稍后浏览器会自动打开；要停止请在页面点“退出巡检台”按钮。
start "" pyw -3 "%~dp0quota_watch.py" serve
goto DONE_NOWIN
:FOUND_PYTHONW
echo 正在启动巡检台（无窗口），稍后浏览器会自动打开；要停止请在页面点“退出巡检台”按钮。
start "" pythonw "%~dp0quota_watch.py" serve
goto DONE_NOWIN
:FALLBACK_PY
echo 正在启动巡检台（保留黑窗口），稍后浏览器会自动打开...
py -3 "%~dp0quota_watch.py" serve
goto DONE_FALLBACK
:FALLBACK_PYTHON
echo 正在启动巡检台（保留黑窗口），稍后浏览器会自动打开...
python "%~dp0quota_watch.py" serve
goto DONE_FALLBACK
:DONE_NOWIN
echo.
echo 巡检台已在后台启动，本窗口即将自动关闭。要停止请在页面点“退出巡检台”按钮。
exit /b 0
:DONE_FALLBACK
echo.
echo 巡检台已停止。
pause