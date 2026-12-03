# -*- mode: python ; coding: utf-8 -*-
"""One-file PyInstaller build for enrich_helper.exe (headless enrichment worker)."""

block_cipher = None

from PyInstaller.utils.hooks import collect_dynamic_libs

try:
    # curl_cffi ships libcurl-impersonate as a native lib next to its C extension
    curl_cffi_binaries = collect_dynamic_libs('curl_cffi')
except Exception:
    curl_cffi_binaries = []

a = Analysis(
    ['enrich_helper.py'],
    pathex=[],
    binaries=curl_cffi_binaries,
    datas=[],
    hiddenimports=[
        'modules.helper_main',
        'modules.enrich_core',
        'modules.results_store',
        'modules.bandcamp_shared_budget',
        'modules.bandcamp_tralbum_prefetch',
        'modules.bandcamp_http',
        'curl_cffi',
        'curl_cffi.requests',
        'modules.bandcamp_tracklist_extract',
        'modules.utils',
        'sqlite3',
        '_sqlite3',
        'ast',
        'setproctitle',
        'PIL',
        'PIL.Image',
    ],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[
        'PySide6',
        'PyQt6',
        'tkinter',
        'scipy',
        'numpy',
    ],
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
    name='enrich_helper',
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
    icon='Logo/icon.ico',
    version='enrich_helper_version_info.txt',
)
