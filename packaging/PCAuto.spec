# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller spec for PCAuto.exe (the desktop app + relay server)."""

from PyInstaller.utils.hooks import collect_submodules

hidden = (
    collect_submodules("pydantic")
    + collect_submodules("anyio")
    + collect_submodules("uvicorn")
    + collect_submodules("fastapi")
    + collect_submodules("starlette")
    + collect_submodules("websockets")
    + collect_submodules("segno")
    + ["pydantic.dataclasses", "PIL._tkinter_finder", "mss", "multipart",
       "python_multipart", "anyio._backends._asyncio"]
)

import os

ROOT = os.path.dirname(os.path.abspath(SPECPATH))

a = Analysis(
    [os.path.join(ROOT, "pcauto/desktop/main.py")],
    pathex=[ROOT],
    binaries=[],
    datas=[],
    hiddenimports=hidden,
    hookspath=[],
    runtime_hooks=[],
    excludes=["pytest", "setuptools", "pip", "tkinter.test", "test"],
    noarchive=False,
)
pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    a.binaries,
    a.datas,
    [],
    name="PCAuto",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=True,
    disable_windowed_traceback=False,
    icon=None,
)
