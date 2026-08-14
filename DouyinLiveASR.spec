# -*- mode: python ; coding: utf-8 -*-
"""DouyinLiveASR PyInstaller 打包配置（onedir 目录式，非单文件 exe）。

关键决策：
- onedir：单文件 exe 每次运行需先解压到临时目录，启动更慢，故用目录式；
- console=True：保留控制台黑框（不隐藏），模型下载/加载日志可直接看到；
- 模型不打包：funasr/modelscope 模型仍从用户本机缓存（~/.cache/modelscope）读取，
  首次运行联网自动下载；如需换机器分发，可在目标机提前下载一次模型即可；
- torch 由 PyInstaller 内置 hook 处理；torchaudio/funasr/modelscope 含动态库与
  数据文件、存在懒加载，逐一 collect_all 收全，保证开箱即跑。

打包命令（在项目根目录 douyin-live-asr/ 下执行）：
    pip install pyinstaller
    pyinstaller DouyinLiveASR.spec
产物：dist/DouyinLiveASR/DouyinLiveASR.exe（整个文件夹即是绿色版软件）
"""

from PyInstaller.utils.hooks import collect_all

datas = []
binaries = []
hiddenimports = []

# 这几个包带 .pyd/.so 动态库、数据文件与隐式子模块，静态分析抓不全，逐个收全。
# 注意：不要 collect_all('torch')，torch 用 PyInstaller 内置 hook 更稳妥。
for pkg in ("funasr", "modelscope", "torchaudio"):
    d, b, h = collect_all(pkg)
    datas += d
    binaries += b
    hiddenimports += h

a = Analysis(
    ["main.py"],
    pathex=[],
    binaries=binaries,
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[],
    noarchive=False,
)

pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="DouyinLiveASR",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,          # 不启用 UPX 压缩，避免个别二进制被压缩后运行异常
    console=True,       # 保留控制台黑框（按需，便于查看模型下载/加载日志）
)

coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=False,
    upx_exclude=[],
    name="DouyinLiveASR",
)
