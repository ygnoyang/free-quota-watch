@echo off
chcp 65001 >nul
rem ============================================================
rem  免费 AI 额度巡检台 · NAS 常开模式 · Windows 开机自启脚本
rem ------------------------------------------------------------
rem  怎么用（只需设置一次）：
rem   1. 按 Win+R，输入 shell:startup 后回车，打开「启动」文件夹。
rem   2. 右键本文件创建快捷方式，把快捷方式放进启动文件夹（bat 本体留在项目文件夹，别复制走）。
rem   3. 以后每次开机登录 Windows，巡检台都会以最小化窗口自动常开，不弹窗打扰你。
rem  数据：脚本同目录下的 data 文件夹，配置/状态/管理员口令哈希都存这里，千万别删。
rem  首次启动：一次性初始化码会写进 data\nas.log；浏览器打开 http://本机局域网IP:8766/ ，
rem           填初始化码并设置管理员口令（至少 6 位）。以后再用同样口令登录。
rem  安全：只限家里局域网用，千万别在路由器做端口映射把 8766 暴露到公网。
rem  停止：在任务栏找到「巡检台NAS」窗口关掉即可；或在任务管理器结束 python 进程。
rem ============================================================
cd /d "%~dp0"
if not exist "%~dp0data" mkdir "%~dp0data"
py -3 -c "import sys; assert sys.version_info[0]>=3" >nul 2>nul
if not errorlevel 1 goto FOUND_PY
python -c "import sys; assert sys.version_info[0]>=3" >nul 2>nul
if not errorlevel 1 goto FOUND_PY_PLAIN
echo 没找到 Python 3，无法以 NAS 模式启动。
echo 请到 https://www.python.org/downloads/ 安装 Python 3 并勾选 Add Python to PATH。
pause
exit /b 1
:FOUND_PY
start "巡检台NAS" /min cmd /c "py -3 "%~dp0quota_watch.py" serve --nas --data-dir "%~dp0data" >> "%~dp0data\nas.log" 2>&1"
goto DONE
:FOUND_PY_PLAIN
start "巡检台NAS" /min cmd /c "python "%~dp0quota_watch.py" serve --nas --data-dir "%~dp0data" >> "%~dp0data\nas.log" 2>&1"
:DONE
