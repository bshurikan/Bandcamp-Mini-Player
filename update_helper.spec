# -*- mode: python ; coding: utf-8 -*-
"""One-file PyInstaller build for update_helper.exe (in-app delta updates)."""

block_cipher = None

a = Analysis(
    ['update_helper.py'],
    pathex=[],
    binaries=[],
    datas=[],
    hiddenimports=['modules.update_handoff'],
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
    name='update_helper',
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    runtime_tmpdir=None,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    icon='Logo/update.ico',
    version='update_helper_version_info.txt',
)
