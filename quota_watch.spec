# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller 打包配置：免安装便携版（单个 exe，双击即跑、删文件夹即卸载）。

只把 quota_watch.py 打成 exe；console=False，双击无黑窗口、默认进 serve 打开
浏览器页面，退出在页面点按钮。config.example.json / README.md / LICENSE 由
GitHub Actions 在打包后与 exe 放进同一个 zip；state.json 被 gitignore、仓库检出
里没有，不能从仓库复制，由工作流在打包时生成空文件。程序按当前目录读写
config.local.json 与 state.json，所以 exe 和源码版的数据文件就在同一文件夹。

启动 bat 不参与打包：它属于源码版，必须保持 CRLF + GBK（实测 LF 版 Windows
报错），打包流程只复制不改写它。这里仅准备配置，不实际打包、不发布。
"""
block_cipher = None

a = Analysis(
    ['quota_watch.py'],
    pathex=[],
    binaries=[],
    datas=[],
    hiddenimports=[],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[],
    win_no_prefer_redirects=False,
    win_private_assemblies=False,
    cipher=block_cipher,
    noarchive=False,
)
pyz = PYZ(a.pure, a.zipped_data, cipher=block_cipher)

exe = EXE(
    pyz,
    a.scripts,
    a.binaries,
    a.zipfiles,
    a.datas,
    [],
    name='免费AI额度巡检台',
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=True,
    upx_exclude=[],
    runtime_tmpdir=None,
    console=False,  # 无黑窗口：双击 exe 只弹出浏览器页面（与 README 一致）；退出在页面点按钮
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
)
