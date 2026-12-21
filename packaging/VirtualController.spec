# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller spec for VirtualController.exe (input-injection service)."""

import os

ROOT = os.path.dirname(os.path.abspath(SPECPATH))

a = Analysis(
    [os.path.join(ROOT, "pcauto/desktop/vcontroller.py")],
    pathex=[ROOT],
    binaries=[],
    datas=[],
    hiddenimports=["mss", "PIL._tkinter_finder"],
    hookspath=[],
    runtime_hooks=[],
    excludes=["fastapi", "uvicorn", "starlette", "pytest", "setuptools", "pip", "tkinter"],
    noarchive=False,
)
pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    a.binaries,
    a.datas,
    [],
    name="VirtualController",
    debug=False,
    strip=False,
    upx=False,
    console=True,
    icon=None,
)
