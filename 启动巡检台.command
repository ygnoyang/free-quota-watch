#!/bin/bash
# Mac / Linux 双击启动脚本（首次使用需执行一次：chmod +x 启动巡检台.command）
cd "$(dirname "$0")" || exit 1
echo "正在启动免费 AI 额度巡检台，稍后浏览器会自动打开..."

PYTHON=""
if command -v python3 >/dev/null 2>&1; then
    PYTHON=python3
elif command -v python >/dev/null 2>&1; then
    PYTHON=python
fi

if [ -z "$PYTHON" ]; then
    echo "没找到 Python 3，巡检台暂时启动不了。"
    echo "请到 https://www.python.org/downloads/ 下载并安装 Python 3，装好后重新双击本文件。"
    read -r -p "按回车键关闭..." unused
    exit 1
fi

"$PYTHON" quota_watch.py serve
echo
echo "服务已停止。按回车键关闭窗口。"
read -r -p "" unused
