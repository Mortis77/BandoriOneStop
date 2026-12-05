# -*- mode: python ; coding: utf-8 -*-
"""BandoriOneStop 主程序打包。

底层换成 MaaFramework 后，需要把 maa 包自带的 native DLL（MaaFramework.dll、
MaaAdbControlUnit.dll、OpenCV、ONNX 推理运行时等）一起收进来，否则运行时报
「Failed to load library」。
"""
from pathlib import Path

from PyInstaller.utils.hooks import collect_all

# maa 的 Python 包 + bin/ 下的 DLL
maa_datas, maa_binaries, maa_hidden = collect_all("maa")

# AdbController 默认参数会引用同级目录的 MaaAgentBinary（agent 模式用，缺了会报警告）
import maa  # noqa: E402

_site = Path(maa.__file__).resolve().parent.parent
_agent = _site / "MaaAgentBinary"
extra_datas = []
if _agent.exists():
    extra_datas.append((str(_agent), "MaaAgentBinary"))

a = Analysis(
    ['gui.py'],
    pathex=[],
    binaries=maa_binaries,
    datas=[
        ('templates', 'templates'),
        ('assets/icon.ico', 'assets'),
        ('assets/icon_256.png', 'assets'),
        ('assets/avatar.png', 'assets'),
    ] + maa_datas + extra_datas,
    hiddenimports=[
        'engine.device', 'engine.presets', 'engine.runner', 'engine.vision',
        'engine.maa_engine', 'engine.maa_pipeline', 'engine.maa_custom',
    ] + maa_hidden,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[],
    noarchive=False,
    optimize=0,
)
pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    a.binaries,
    a.datas,
    [],
    name='BandoriOneStop',
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    upx_exclude=[],
    runtime_tmpdir=None,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    icon=['assets/icon.ico'],
)
