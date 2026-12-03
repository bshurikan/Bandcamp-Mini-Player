# -*- mode: python ; coding: utf-8 -*-
"""
PyInstaller spec file for Beni's Bandcamp Player Launcher.
Builds the exe + _internal (Python and third-party deps only).
App files (bandcamp_pl_gui.py, modules/, Logo/, Themes/, etc.) are NOT
bundled here; copy them into the dist root with copy_app_to_dist.py after building.
"""

block_cipher = None

from PyInstaller.utils.hooks import collect_dynamic_libs, collect_submodules

# Ensure scipy (and its C extensions/DLLs) are bundled for image viewer fullscreen Gaussian blur letterbox
scipy_binaries = []
try:
    scipy_binaries = collect_dynamic_libs('scipy')
except Exception:
    scipy_binaries = []
try:
    # curl_cffi ships libcurl-impersonate as a native lib next to its C extension
    scipy_binaries += collect_dynamic_libs('curl_cffi')
except Exception:
    pass
try:
    # Collect all scipy.ndimage submodules (includes C extension _nd_image and filters)
    scipy_ndimage_submodules = collect_submodules('scipy.ndimage')
except Exception:
    scipy_ndimage_submodules = []

a = Analysis(
    ['launcher.py'],
    pathex=[],
    binaries=scipy_binaries,
    # No app datas: app files live in exe root (copied by copy_app_to_dist.py after build).
    datas=[],
    hiddenimports=[
        'requests',  # Required for GitHub API calls
        # Bandcamp background fetches (modules/bandcamp_http.py) - imported by app code run via runpy
        'curl_cffi',
        'curl_cffi.requests',
        'json',
        'pathlib',
        'subprocess',
        'threading',
        'numpy',
        # Image viewer fullscreen: blurred letterbox (Gaussian blur via scipy)
        'scipy',
        'scipy.ndimage',
        'scipy.ndimage._ni_support',
        'scipy.ndimage.filters',  # where gaussian_filter is exposed
        'scipy.ndimage._nd_image',  # C extension implementing gaussian_filter
        'scipy._lib.messagestream',  # required by scipy at runtime
        'scipy._lib._ccallback_c',
        'scipy._lib._fpumode',
        # Standard library modules used by bandcamp_pl_gui.py
        'logging.handlers',
        'webbrowser',
        'tempfile',
        'hashlib',
        'html',
        'html.parser',  # modules/native/page_extras.py (artist bio / supporters without a browser)
        'dataclasses',
        'datetime',
        're',
        # results.sqlite store (Phase-1 reader + Phase-2 enrichment helper child). Imported lazily
        # inside functions, so PyInstaller's static scan misses it without these hidden imports; the
        # sqlite3 hook then bundles the _sqlite3 C extension + sqlite3.dll so the --helper child can run.
        'sqlite3',
        '_sqlite3',
        # ast.literal_eval is used (lazily) in the helper's tralbum parse path
        # (modules/bandcamp_tralbum_prefetch.py); the app is run via runpy so only hiddenimports are
        # scanned, hence the explicit entry.
        'ast',
        # Renames the enrichment helper child to "Bandcamp Mini Player Helper" in Task Manager. Declared in
        # requirements.txt but imported lazily in modules/helper_main.py, so it must be listed here to
        # actually get bundled.
        'setproctitle',
        'ctypes',
        'ctypes.wintypes',
        'urllib.request',
        'urllib.parse',
        'urllib.error',
        'tkinter',
        'tkinter.messagebox',
        # PySide6 modules required by bandcamp_pl_gui.py
        # Even though launcher.py doesn't import them, the script does
        # PyInstaller needs these to bundle PySide6 with the launcher
        'PySide6',
        'PySide6.QtWidgets',
        'PySide6.QtCore',
        'PySide6.QtGui',  # QKeyEvent, QPainter, etc. (nano_player, keyboard_focus, widgets)
        'PySide6.QtWebEngineWidgets',
        'PySide6.QtWebEngineCore',
        'PySide6.QtNetwork',
        'PySide6.QtOpenGL',
        'PySide6.QtOpenGLWidgets',
        # Native playback (modules/native/engine.py): QMediaPlayer + the FFmpeg multimedia plugin
        'PySide6.QtMultimedia',
        'shiboken6',
        'qtawesome',
    ] + list(scipy_ndimage_submodules),
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[
        # Exclude unnecessary modules to reduce size and scan time
        'matplotlib',
        'pandas',
        'PIL._tkinter_finder',  # Not needed for launcher
        'test',
        # Do not exclude 'unittest': numpy.testing (used by scipy) imports it at runtime
        # Do not exclude 'pydoc' / 'doctest' / 'pydoc_data': scipy._lib.docscrape imports them
        # 'pydoc',
        # 'doctest',
        # 'pydoc_data',
        'lib2to3',
        'distutils',
        # PySide6 modules not used by this app (conservative list)
        # Note: QtWebEngine is still bundled for the sign-in window (size is dominated by Chromium).
        'PySide6.QtMultimediaWidgets',
        'PySide6.QtSql',
        'PySide6.QtTest',
        'PySide6.QtDesigner',
        # PySide6 modules not used (no Bluetooth, positioning, sensors, serial, NFC, Quick/3D, charts)
        'PySide6.QtBluetooth',
        'PySide6.QtPositioning',
        'PySide6.QtSensors',
        'PySide6.QtSerialPort',
        'PySide6.QtNfc',
        'PySide6.QtQuick',
        'PySide6.QtQuickWidgets',
        'PySide6.Qt3DCore',
        'PySide6.Qt3DRender',
        'PySide6.Qt3DInput',
        'PySide6.Qt3DLogic',
        'PySide6.Qt3DExtras',
        'PySide6.QtCharts',
        'PySide6.QtDataVisualization',
        'PySide6.QtScxml',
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
    [],
    [],
    name="Beni's Bandcamp Player",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,  # Faster startup (avoid UPX decompression / AV overhead)
    runtime_tmpdir=None,  # Use default temp dir (faster than custom location for antivirus)
    console=False,  # Hide console window - launch silently
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    icon='Logo/icon.ico',  # Same as runtime window icon (under Logo/)
    version='launcher_version_info.txt',  # Build-time Windows metadata for Task Manager friendly name
    exclude_binaries=True,  # onedir: collect binaries separately (no onefile extraction)
)

coll = COLLECT(
    exe,
    a.binaries,
    a.zipfiles,
    a.datas,
    strip=False,
    upx=False,
    name="Beni's Bandcamp Player"
)

