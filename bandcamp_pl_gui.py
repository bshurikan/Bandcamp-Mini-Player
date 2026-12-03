#!/usr/bin/env python3
"""
Bandcamp Mini Player - A standalone mini player for Bandcamp
Proof of concept using PySide6 with QWebEngineView
"""

# Application version (update this when releasing)
__version__ = "4.2.0"

# Release name / edition label (optional)
__edition__ = ""

import sys
import os
import json
import faulthandler

# Background enrichment helper (Phase 2): when re-invoked with --helper, run the Qt-free helper loop
# and exit. Prefer ``enrich_helper.exe`` / ``python enrich_helper.py`` in production (see enrich_helper.spec).
# Legacy ``bandcamp_pl_gui.py --helper`` remains for dev fallback. The GUI launches the helper via
# QProcess; see modules/player_window.py:_resolve_enrich_helper_launch.
if "--helper" in sys.argv:
    from modules.helper_main import run as _run_helper

    raise SystemExit(_run_helper(sys.argv[1:]))

# IV canvas subprocess (Phase 0): lightweight Qt window synced to main-process IV geometry.
# Must run before WebEngine dependency bootstrap.
if "--iv-canvas" in sys.argv:
    from modules.iv_canvas_main import run as _run_iv_canvas

    raise SystemExit(_run_iv_canvas(sys.argv[1:]))

# Off-process loading spinner: own Qt event loop so chrome stays smooth while the GUI hitches.
if "--overlay-spinner" in sys.argv:
    from modules.overlay_spinner_main import run as _run_overlay_spinner

    raise SystemExit(_run_overlay_spinner(sys.argv[1:]))


# Qt WebEngine (Chromium) reads argv at init — must run before any PySide6.QtWebEngine* import
# (dependencies.check_and_install_dependencies imports QWebEngineView).
def _read_settings_json_for_startup():
    try:
        if getattr(sys, "frozen", False):
            script_dir = os.path.dirname(os.path.abspath(sys.executable))
        elif "__file__" in globals() and __file__:
            script_dir = os.path.dirname(os.path.abspath(__file__))
        else:
            script_dir = os.getcwd()
        settings_path = os.path.join(script_dir, "settings.json")
        if not os.path.exists(settings_path):
            return {}
        with open(settings_path, "r", encoding="utf-8") as f:
            return json.load(f) or {}
    except Exception:
        return {}


def _merge_qtwebengine_chromium_flags(*flags: str) -> None:
    """Append Chromium flags to QTWEBENGINE_CHROMIUM_FLAGS (must run before WebEngine import)."""
    extra = [str(f).strip() for f in flags if str(f).strip()]
    if not extra:
        return
    existing = os.environ.get("QTWEBENGINE_CHROMIUM_FLAGS", "").strip()
    parts = existing.split() if existing else []
    for flag in extra:
        if flag not in parts:
            parts.append(flag)
    os.environ["QTWEBENGINE_CHROMIUM_FLAGS"] = " ".join(parts)


def _apply_startup_chromium_argv_flags():
    data = _read_settings_json_for_startup()
    graphics_safe_mode = bool(data.get("graphics_safe_mode", False))
    disable_gpu = bool(data.get("disable_gpu", False)) or graphics_safe_mode
    if disable_gpu and "--disable-gpu" not in sys.argv:
        sys.argv.append("--disable-gpu")
    if graphics_safe_mode:
        _merge_qtwebengine_chromium_flags("--disable-gpu", "--disable-gpu-compositing")
        os.environ["QT_OPENGL"] = "software"
    if bool(data.get("js_heap_cap_enabled", False)):
        try:
            mb = int(data.get("js_heap_cap_mb", 3072))
        except (TypeError, ValueError):
            mb = 3072
        mb = max(512, min(8192, mb))
        js_flag = f"--js-flags=--max-old-space-size={mb}"
        if not any(str(a).startswith("--js-flags=") for a in sys.argv):
            sys.argv.append(js_flag)


_apply_startup_chromium_argv_flags()


def _configure_windows_dpi_awareness_early():
    """Request Per-Monitor DPI Awareness V2 before any Qt/GUI init.

    Mixed-DPI setups (e.g. primary 100% + secondary 125%) otherwise bitmap-scale the
    whole window and squash small icons / soften text. Must run before QApplication
    and ideally before importing QtWebEngine.
    """
    if sys.platform != "win32":
        return "n/a"
    try:
        import ctypes

        user32 = ctypes.windll.user32
        # DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2 == (HANDLE)-4
        if hasattr(user32, "SetProcessDpiAwarenessContext"):
            if user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4)):
                return "per_monitor_v2"
        # Fallback: PROCESS_PER_MONITOR_DPI_AWARE == 2 (V1)
        try:
            hr = int(ctypes.windll.shcore.SetProcessDpiAwareness(2))
            if hr == 0:
                return "per_monitor_v1"
            return f"set_awareness_hr=0x{hr & 0xFFFFFFFF:08x}"
        except Exception as e:
            return f"fallback_error:{e}"
    except Exception as e:
        return f"error:{e}"


# Capture result for startup diagnostics (set before PySide6 / WebEngine imports).
_WINDOWS_DPI_AWARENESS_EARLY = _configure_windows_dpi_awareness_early()

import subprocess
import random
import math
import logging
import logging.handlers
import queue
import atexit
import time
import threading
import webbrowser
from pathlib import Path
import urllib.request
import urllib.error
from urllib.parse import urlparse
import hashlib
import html
import re


# Check and install dependencies BEFORE importing PySide6
launcher_mode = os.environ.get('BANDCAMP_PLAYER_LAUNCHER') == '1'
if not launcher_mode:
    from modules.dependencies import check_and_install_dependencies
    check_and_install_dependencies()

# PySide6: runJavaScript callbacks must be @Slot-decorated or JS results arrive as None.
from modules.qt_compat import install_webengine_runjavascript_callback_patch
install_webengine_runjavascript_callback_patch()

# Windows-specific imports for media key support (safe import)
_HAS_CTYPES = False
if sys.platform == 'win32':
    try:
        import ctypes
        from ctypes import wintypes
        _HAS_CTYPES = True
    except ImportError:
        _HAS_CTYPES = False


def _set_windows_explicit_app_user_model_id(app_id: str) -> bool:
    """Best-effort Windows AppUserModelID assignment for taskbar/system integrations."""
    if sys.platform != "win32" or not _HAS_CTYPES:
        return False
    try:
        set_app_id = ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID
        set_app_id.argtypes = [ctypes.c_wchar_p]
        set_app_id.restype = ctypes.c_long
        hr = int(set_app_id(str(app_id)))
        return hr == 0
    except Exception:
        return False

# PySide6 imports (only what main uses: app, message boxes, timer; modules import their own)
from PySide6.QtWidgets import QApplication, QMessageBox
from PySide6.QtCore import QTimer, qInstallMessageHandler, QtMsgType
from modules.qt_compat import QT_VERSION_STR, PYSIDE_VERSION_STR
# Theme system (semantic palette) - from modules.themes
try:
    from modules.themes import (
        get_current_palette,
        get_available_custom_themes,
        get_color_scheme_dir,
        DARK_THEME,
        menu_stylesheet as theme_menu_stylesheet,
    )
except ImportError:
    get_current_palette = None
    get_available_custom_themes = None
    get_color_scheme_dir = None
    DARK_THEME = {}
    theme_menu_stylesheet = None

from modules.app_constants import (
    APP_DISPLAY_NAME,
    APP_ID_LEGACY,
    APP_ORGANIZATION_NAME,
)
from modules.utils import env_debug_enabled, env_light_debug_enabled
from modules.keyboard_focus import KeyboardFocusApplication

# ============================================================================
# LOGGING SETUP
# ============================================================================

# Set up logging - wrap in try-except for Windows 10 compatibility
try:
    log_level = logging.DEBUG if env_debug_enabled() else logging.INFO
    
    # Create logs directory if it doesn't exist
    script_dir = Path(__file__).parent if __file__ else Path.cwd()
    logs_dir = script_dir / "Logs"
    logs_dir.mkdir(exist_ok=True)
    
    # Set up file handler for error logging
    log_file = logs_dir / "error_log.txt"
    file_handler = logging.FileHandler(log_file, encoding='utf-8')
    file_handler.setLevel(logging.ERROR)  # Only log errors and above to file
    file_formatter = logging.Formatter(
        '%(asctime)s - %(name)s - %(levelname)s - %(message)s\n%(pathname)s:%(lineno)d\n',
        datefmt='%Y-%m-%d %H:%M:%S'
    )
    file_handler.setFormatter(file_formatter)
    
    # Set up console handler (only if not in launcher mode or if console is available)
    # Use a queue + background thread so the main thread never blocks on terminal I/O (avoids freeze when
    # selecting text in the terminal while the app is logging heavily, e.g. during page load).
    launcher_mode = os.environ.get('BANDCAMP_PLAYER_LAUNCHER') == '1'
    log_queue_listener = None
    if not launcher_mode and sys.stdout and sys.stderr:
        console_handler = logging.StreamHandler()
        console_handler.setLevel(log_level)
        console_formatter = logging.Formatter('%(asctime)s - %(name)s - %(levelname)s - %(message)s', datefmt='%H:%M:%S')
        console_handler.setFormatter(console_formatter)
        console_handler.stream = sys.stdout  # Explicitly set to stdout
        log_queue = queue.Queue(maxsize=4096)
        queue_handler = logging.handlers.QueueHandler(log_queue)
        log_queue_listener = logging.handlers.QueueListener(log_queue, console_handler, respect_handler_level=True)
        log_queue_listener.start()
        atexit.register(lambda: log_queue_listener.stop() if log_queue_listener else None)
        root_logger = logging.getLogger()
        root_logger.setLevel(log_level)
        root_logger.addHandler(queue_handler)
    else:
        # In launcher mode or if stdout/stderr are None, skip console handler
        root_logger = logging.getLogger()
        root_logger.setLevel(log_level)
    
    # File handler always added
    root_logger.addHandler(file_handler)

    # Third-party libraries often default to NOTSET and inherit the root level; at DEBUG they flood the console
    # (e.g. urllib3 per-request lines) and add CPU for formatting even with QueueHandler.
    # Keep them quieter for normal runs and Light Debug mode.
    if (not env_debug_enabled()) or env_light_debug_enabled():
        for _noisy in (
            "urllib3",
            "urllib3.connectionpool",
            "urllib3.util",
            "urllib3.util.retry",
            "charset_normalizer",
            "PIL",
            "PIL.PngImagePlugin",
        ):
            logging.getLogger(_noisy).setLevel(logging.WARNING)

    # Light Debug mode: keep useful startup/navigation debug (main window) while suppressing
    # high-frequency per-item/per-request spam that causes console churn and stutter.
    if env_light_debug_enabled():
        for _busy in (
            "modules.player_widgets",
            "modules.playlist",
            "modules.interceptor",
            "modules.widgets",
            "modules.nano_player",
        ):
            logging.getLogger(_busy).setLevel(logging.INFO)
    
    logger = logging.getLogger(__name__)
except Exception as e:
    # If logging setup fails, create a basic logger
    logger = logging.getLogger(__name__)
    logger.setLevel(logging.INFO)
    if not logger.handlers:
        # Only add console handler if stdout/stderr are available
        if sys.stdout and sys.stderr:
            handler = logging.StreamHandler()
            handler.setFormatter(logging.Formatter('%(levelname)s - %(message)s'))
            logger.addHandler(handler)
    # Only print to stderr if it's available (not None after FreeConsole)
    if sys.stderr:
        try:
            print(f"Warning: Could not set up file logging: {e}", file=sys.stderr)
        except (AttributeError, OSError):
            pass  # stderr is None or not writable


def _decode_qt_message(message):
    """Normalize Qt/chromium message to str (bytes-safe)."""
    if message is None:
        return ""
    if isinstance(message, (bytes, bytearray)):
        try:
            return bytes(message).decode("utf-8", errors="replace")
        except Exception:
            return str(message)
    return str(message)


def _qt_merge_context_for_filter(message, context):
    """Build the same text we care about as the log line: message + (file:line) when URL is only in context."""
    msg_str = _decode_qt_message(message)
    try:
        if context is not None:
            cfile = getattr(context, "file", None)
            cline = getattr(context, "line", 0)
            if cfile and str(cfile) not in msg_str:
                msg_str = f"{msg_str} ({cfile}:{cline})" if cline else f"{msg_str} ({cfile})"
    except Exception:
        pass
    return msg_str


def _qt_msg_is_fraud_promise_noise(msg: str) -> bool:
    """Bandcamp fraud bundle often rejects a Promise with an Event; Chromium logs it as Qt Critical. Harmless."""
    m = (str(msg or "")).lower()
    if "uncaught" not in m or "promise" not in m:
        return False
    if "fraud_js" in m or "fraud_1" in m or "/fraud_" in m or "/fraud/" in m:
        return True
    if "bcbits.com" in m and "fraud" in m:
        return True
    return False


def _qt_msg_is_quiet_critical_noise(msg: str) -> bool:
    """Harmless Chromium/Bandcamp console noise logged as Qt Critical."""
    m = str(msg or "")
    ml = m.lower()
    if "mutationobserver" in ml and "not of type 'node'" in ml:
        return True
    if "aborterror" in ml and "play()" in ml and "pause" in ml:
        return True
    if "blocked by cors policy" in ml or "access-control-allow-origin" in ml:
        return True
    if "notsupportederror" in ml and "no supported source" in ml:
        return True
    if "html5player" in ml and "error.code=4" in ml:
        return True
    if "[object arguments]" in ml and "bcbits.com" in ml:
        return True
    if "content security policy" in ml or "refused to apply inline style" in ml:
        return True
    if "failed to fetch" in ml and ("bcbits.com" in ml or "bandcamp.com" in ml):
        return True
    if "failed to send responses" in ml and "bandcamp.com" in ml:
        return True
    if "error occurred while processing the server response" in ml and "bandcamp.com" in ml:
        return True
    if "error occurred while sending responses" in ml and "bandcamp.com" in ml:
        return True
    # Bandcamp inline/page scripts sometimes throw SyntaxError attributed to the document URL (:1).
    # Playback and fan state are unaffected; not actionable from the player.
    if "uncaught syntaxerror" in ml and "bandcamp.com" in ml:
        return True
    return False


def _qt_msg_is_quiet_warning_noise(msg: str) -> bool:
    """Harmless Qt/Chromium noise: fixed-size buttons vs Windows WM, Bandcamp player deferral."""
    m = str(msg or "")
    ml = m.lower()
    if "QWindowsWindow::setGeometry" in m and "Unable to set geometry" in m:
        return True
    if "HTML5Player" in m and "Play event was deferred" in m and "bcbits.com" in m:
        return True
    if "HTML5Player" in m and "expired stream url" in ml:
        return True
    if "QObject::disconnect" in m and "QNativeSocketEngine" in m:
        return True
    if "QWidget::setTabOrder" in m and "must be in the same window" in m:
        return True
    if "QImageIOHandler" in m and "allocation limit" in m:
        return True
    if "corrupt jpeg data" in ml:
        return True
    if "QDxgiVSyncService not destroyed" in m:
        return True
    if "QEventDispatcherWin32::wakeUp" in m and "Invalid window handle" in m:
        return True
    if "QWinEventNotifier" in m and "another thread" in m:
        return True
    if "QSystemTrayIcon::setVisible" in m and "No Icon set" in m:
        return True
    return False


def _qt_msg_is_fully_suppressed(msg: str) -> bool:
    """Curated, harmless Qt messages dropped entirely (not even at DEBUG) to keep the console clean.

    The Windows WM 'Unable to set geometry' note fires when a tiny fixed-size button is momentarily a
    top-level window during widget construction/reparenting at startup. It is cosmetic and not
    actionable (Windows just clamps the window to its minimum frame size). It was already kept out of
    the error log; this also hides it from the debug console so the Light Debug Runner stays readable.
    """
    m = str(msg or "")
    return "QWindowsWindow::setGeometry" in m and "Unable to set geometry" in m


def _qt_msg_skip_error_log(msg_type, msg_for_filter: str) -> bool:
    if msg_type == QtMsgType.QtCriticalMsg:
        if _qt_msg_is_fraud_promise_noise(msg_for_filter):
            return True
        if _qt_msg_is_quiet_critical_noise(msg_for_filter):
            return True
    if msg_type == QtMsgType.QtWarningMsg and _qt_msg_is_quiet_warning_noise(msg_for_filter):
        return True
    return False


def _log_webengine_startup_argv_summary():
    """Log Chromium-relevant argv applied before QtWebEngine import (GPU, optional V8 heap cap)."""
    settings_data = _read_settings_json_for_startup()
    gpu = "disabled" if "--disable-gpu" in sys.argv else "default"
    safe_mode = bool(settings_data.get("graphics_safe_mode", False))
    qt_opengl = os.environ.get("QT_OPENGL", "").strip() or "default"
    chromium_env = os.environ.get("QTWEBENGINE_CHROMIUM_FLAGS", "").strip() or "default"
    heap = "off"
    for a in sys.argv:
        s = str(a)
        if s.startswith("--js-flags="):
            m = re.search(r"--max-old-space-size=(\d+)", s)
            heap = f"{m.group(1)} MB" if m else "custom --js-flags"
            break
    logger.info(
        "WebEngine Chromium argv: GPU=%s; safe_mode=%s; QT_OPENGL=%s; chromium_flags=%s; V8 heap cap=%s",
        gpu,
        safe_mode,
        qt_opengl,
        chromium_env,
        heap,
    )


_log_webengine_startup_argv_summary()


def _get_windows_dpi_awareness_summary():
    """Return best-effort Windows DPI awareness details for diagnostics."""
    early = globals().get("_WINDOWS_DPI_AWARENESS_EARLY", "?")
    if sys.platform != "win32" or not _HAS_CTYPES:
        return f"n/a early={early}"
    process_awareness = "unknown"
    thread_awareness = "unknown"
    awareness_v2 = "unknown"
    try:
        process_dpi_aware = ctypes.windll.user32.IsProcessDPIAware()
        awareness_v2 = "yes" if process_dpi_aware else "no"
    except Exception:
        pass
    try:
        shcore = ctypes.windll.shcore
        user32 = ctypes.windll.user32
        proc = user32.GetCurrentProcess()
        dpi_awareness = ctypes.c_int(-1)
        hr = shcore.GetProcessDpiAwareness(proc, ctypes.byref(dpi_awareness))
        if hr == 0:
            process_map = {
                0: "DPI_UNAWARE",
                1: "SYSTEM_DPI_AWARE",
                2: "PER_MONITOR_DPI_AWARE",
            }
            process_awareness = process_map.get(int(dpi_awareness.value), f"unknown({dpi_awareness.value})")
        else:
            process_awareness = f"error(0x{int(hr):08x})"
    except Exception:
        pass
    try:
        user32 = ctypes.windll.user32
        ctx = user32.GetThreadDpiAwarenessContext()
        if ctx:
            # Prefer explicit V2 equality when available (same awareness enum as V1 otherwise).
            is_v2 = False
            try:
                if hasattr(user32, "AreDpiAwarenessContextsEqual"):
                    is_v2 = bool(
                        user32.AreDpiAwarenessContextsEqual(ctx, ctypes.c_void_p(-4))
                    )
            except Exception:
                is_v2 = False
            if is_v2:
                thread_awareness = "DPI_AWARENESS_PER_MONITOR_AWARE_V2"
            else:
                val = user32.GetAwarenessFromDpiAwarenessContext(ctx)
                thread_map = {
                    -1: "DPI_AWARENESS_INVALID",
                    0: "DPI_AWARENESS_UNAWARE",
                    1: "DPI_AWARENESS_SYSTEM_AWARE",
                    2: "DPI_AWARENESS_PER_MONITOR_AWARE",
                }
                thread_awareness = thread_map.get(int(val), f"unknown({val})")
    except Exception:
        pass
    return (
        f"early={early}; legacy_is_process_dpi_aware={awareness_v2}; "
        f"process={process_awareness}; thread={thread_awareness}"
    )


def _log_startup_runtime_diagnostics(app):
    """Log startup diagnostics for cross-machine rendering comparisons."""
    try:
        settings_data = _read_settings_json_for_startup()
        logger.info(
            "Startup diagnostics: platform=%s python=%s frozen=%s qt=%s pyside=%s",
            sys.platform,
            sys.version.split()[0],
            bool(getattr(sys, "frozen", False)),
            QT_VERSION_STR,
            PYSIDE_VERSION_STR,
        )
        logger.info(
            "Startup diagnostics: win_dpi_awareness=%s",
            _get_windows_dpi_awareness_summary(),
        )
        logger.info(
            "Startup diagnostics: env QT_SCALE_FACTOR=%s QT_AUTO_SCREEN_SCALE_FACTOR=%s "
            "QT_ENABLE_HIGHDPI_SCALING=%s QT_FONT_DPI=%s QT_OPENGL=%s",
            os.environ.get("QT_SCALE_FACTOR", ""),
            os.environ.get("QT_AUTO_SCREEN_SCALE_FACTOR", ""),
            os.environ.get("QT_ENABLE_HIGHDPI_SCALING", ""),
            os.environ.get("QT_FONT_DPI", ""),
            os.environ.get("QT_OPENGL", ""),
        )
        logger.info(
            "Startup diagnostics: settings disable_gpu=%s graphics_safe_mode=%s "
            "js_heap_cap_enabled=%s js_heap_cap_mb=%s",
            bool(settings_data.get("disable_gpu", False)),
            bool(settings_data.get("graphics_safe_mode", False)),
            bool(settings_data.get("js_heap_cap_enabled", False)),
            settings_data.get("js_heap_cap_mb", 3072),
        )
        logger.info(
            "Startup diagnostics: argv_has_disable_gpu=%s argv_js_flags=%s",
            "--disable-gpu" in sys.argv,
            next((str(a) for a in sys.argv if str(a).startswith("--js-flags=")), ""),
        )
        try:
            primary = app.primaryScreen() if app else None
            if primary:
                g = primary.geometry()
                ag = primary.availableGeometry()
                logger.info(
                    "Startup diagnostics: primary_screen name=%s dpr=%.3f logical_dpi=(%.2f,%.2f) "
                    "physical_dpi=(%.2f,%.2f) geometry=%dx%d+%d+%d available=%dx%d+%d+%d",
                    primary.name(),
                    float(primary.devicePixelRatio()),
                    float(primary.logicalDotsPerInchX()),
                    float(primary.logicalDotsPerInchY()),
                    float(primary.physicalDotsPerInchX()),
                    float(primary.physicalDotsPerInchY()),
                    g.width(),
                    g.height(),
                    g.x(),
                    g.y(),
                    ag.width(),
                    ag.height(),
                    ag.x(),
                    ag.y(),
                )
            screens = app.screens() if app else []
            for idx, screen in enumerate(screens):
                sg = screen.geometry()
                logger.info(
                    "Startup diagnostics: screen[%d] name=%s dpr=%.3f logical_dpi=(%.2f,%.2f) "
                    "geometry=%dx%d+%d+%d",
                    idx,
                    screen.name(),
                    float(screen.devicePixelRatio()),
                    float(screen.logicalDotsPerInchX()),
                    float(screen.logicalDotsPerInchY()),
                    sg.width(),
                    sg.height(),
                    sg.x(),
                    sg.y(),
                )
        except Exception:
            logger.exception("Startup diagnostics: failed to inspect screens")
    except Exception:
        logger.exception("Startup diagnostics: failed")

# From modules (theme/opengl, audio, constants, icons, css, utils)
from modules.theme_opengl import _get_palette_from_widget, TransparentOpenGLWidget, _HAS_OPENGL, _QOpenGLWidget
from modules.app_constants import *
from modules.icons import get_icon, set_icon_safe, safe_getattr, HAS_QT_AWESOME, FA_PREFIX, _detect_fontawesome_prefix, REQUIRED_PYTHON_VERSION
from modules.utils import _normalize_album_display_text, _hex_luminance, _contrasting_border, _parse_album_colors_from_html, sanitize_filename
from modules.playlist import PlaylistManager, PlaylistItemDelegate, NanoMenuDelegate, DraggablePlaylistWidget, PlaylistSidebar
from modules.widgets import (
    AnimatedLoadingOverlay, CoverArtLoadingWidget, AnimatedPlayButton, TracklistDelegate,
    LinkableTextEdit, TrackInfoPopup, VolumeSlider,
    ClickableCoverArtLabel, ZoomableImageViewer, TrackChangeNotification,
)
from modules.dialogs import KeyboardShortcutsDialog, NotificationSettingsDialog
from modules.media_keys import MediaKeyEventFilter, MediaKeyListenerThread
from modules.player_widgets import BasePlayerWidget, RegularPlayerWidget, MiniPlayerWidget, MicroPlayerWidget
from modules.interceptor import BandcampResourceInterceptor
from modules.player_window import PlayerWindow

# HELPER FUNCTIONS
# ============================================================================

def check_python_version():
    """Check if Python version matches the packaged/dev expectation.

    Frozen (.exe) builds ship their own interpreter — skip.
    Source runs prefer exact REQUIRED_PYTHON_VERSION (3.11.6). Set
    BANDCAMP_PLAYER_ALLOW_ANY_PYTHON=1 (App_Launch.bat does this) to continue
    on another 3.x with a warning so local edits can be tested without
    installing that exact patch version.
    """
    if getattr(sys, "frozen", False):
        return
    version = sys.version_info[:3]
    if version == REQUIRED_PYTHON_VERSION:
        return
    required = ".".join(map(str, REQUIRED_PYTHON_VERSION))
    current = ".".join(map(str, version))
    allow_any = (os.environ.get("BANDCAMP_PLAYER_ALLOW_ANY_PYTHON") or "").strip().lower() in (
        "1",
        "true",
        "yes",
        "on",
    )
    if allow_any:
        print(f"\n{'='*60}")
        print("WARNING: Python version differs from the packaged build.")
        print(f"{'='*60}")
        print(f"Recommended: {required}")
        print(f"Current:     {current}")
        print("Continuing because BANDCAMP_PLAYER_ALLOW_ANY_PYTHON is set.")
        print(f"{'='*60}\n")
        return
    print(f"\n{'='*60}")
    print("ERROR: Python version mismatch!")
    print(f"{'='*60}")
    print(f"Required: {required}")
    print(f"Current:  {current}")
    print(f"\nInstall Python {required}, or run App_Launch.bat to use your")
    print("installed Python for source/dev testing (sets ALLOW_ANY_PYTHON).")
    print(f"{'='*60}\n")
    input("Press Enter to exit...")
    sys.exit(1)

# ============================================================================
# MAIN FUNCTION
# ============================================================================

def main():
    """Main entry point - simplified like downloader for Windows 10 compatibility."""
    # Native crash trace (segfaults etc.) — Python excepthook does not see these.
    try:
        _script_dir = Path(__file__).resolve().parent if __file__ else Path.cwd()
        _logs_dir = _script_dir / "Logs"
        _logs_dir.mkdir(exist_ok=True)
        _fault_log = open(_logs_dir / "faulthandler.log", "a", encoding="utf-8")
        faulthandler.enable(file=_fault_log, all_threads=True)
    except Exception:
        try:
            faulthandler.enable(all_threads=True)
        except Exception:
            pass

    # Set up global exception handler for runtime crashes
    def global_exception_handler(exc_type, exc_value, exc_traceback):
        """Handle unhandled exceptions that occur during runtime."""
        if issubclass(exc_type, KeyboardInterrupt):
            # Allow keyboard interrupt to work normally
            sys.__excepthook__(exc_type, exc_value, exc_traceback)
            return
        
        import traceback
        error_msg = ''.join(traceback.format_exception(exc_type, exc_value, exc_traceback))
        
        # Structured crash state for startup recovery
        try:
            from modules import crash_recovery as _crash_recovery
            _crash_recovery.record_crash(
                _crash_recovery.resolve_app_root(),
                phase="runtime",
                exc_type=exc_type,
                exc_value=exc_value,
                traceback_text=error_msg,
                app_version=__version__,
            )
        except Exception:
            pass
        
        # Log to file
        try:
            script_dir = Path(__file__).parent if __file__ else Path.cwd()
            logs_dir = script_dir / "Logs"
            logs_dir.mkdir(exist_ok=True)
            crash_log_file = logs_dir / "crash_log.txt"
            import time
            with open(crash_log_file, 'a', encoding='utf-8') as f:
                f.write("=" * 80 + "\n")
                f.write(f"RUNTIME CRASH - {time.strftime('%Y-%m-%d %H:%M:%S')}\n")
                f.write("=" * 80 + "\n")
                f.write(error_msg)
                f.write("=" * 80 + "\n\n")
            
            # Also log via logger if available
            logger.error(f"Unhandled exception: {exc_type.__name__}: {exc_value}", exc_info=(exc_type, exc_value, exc_traceback))
        except Exception as log_error:
            print(f"Warning: Could not write to crash log: {log_error}", file=sys.stderr)
        
        # Print to console
        print("=" * 60, file=sys.stderr)
        print(f"RUNTIME CRASH - {APP_DISPLAY_NAME}", file=sys.stderr)
        print("=" * 60, file=sys.stderr)
        print(error_msg, file=sys.stderr)
        print("=" * 60, file=sys.stderr)
        try:
            print(f"\nError has been saved to: {crash_log_file}", file=sys.stderr)
        except:
            print("\nError has been saved to: Logs/crash_log.txt", file=sys.stderr)
        print("=" * 60, file=sys.stderr)
        
        # Try to show error dialog if Qt is available
        try:
            from PySide6.QtWidgets import QApplication, QMessageBox
            app = QApplication.instance()
            if app:
                msg_box = QMessageBox()
                msg_box.setIcon(QMessageBox.Icon.Critical)
                msg_box.setWindowTitle("Runtime Crash")
                msg_box.setText(f"{APP_DISPLAY_NAME} crashed:\n\n{exc_type.__name__}: {exc_value}")
                msg_box.setDetailedText(error_msg)
                msg_box.exec()
        except Exception:
            pass  # Qt not available or error showing dialog
        
        # Keep console open on Windows so user can read error
        if sys.platform == "win32":
            try:
                input("\nPress Enter to exit...")
            except:
                import time
                time.sleep(5)  # Wait so user can read error
        
        # Call default exception handler
        sys.__excepthook__(exc_type, exc_value, exc_traceback)
    
    # Install global exception handler
    sys.excepthook = global_exception_handler
    
    # Ensure we're running from the script's directory (fixes Windows 10 issue)
    try:
        if hasattr(sys, 'frozen'):
            script_dir = Path(sys.executable).resolve().parent
        elif __file__:
            script_dir = Path(__file__).resolve().parent
        else:
            script_dir = Path(os.getcwd())
        
        if os.getcwd() != str(script_dir):
            try:
                os.chdir(str(script_dir))
            except OSError:
                pass  # Continue even if directory change fails
    except Exception:
        pass  # Continue even if directory setup fails
    
    # Check Python version
    try:
        check_python_version()
    except (SystemExit, Exception):
        if sys.platform == "win32":
            input("Press Enter to exit...")
        sys.exit(1)
    
    # Dependencies are already checked and installed at the top of the file
    # (before PySide6 imports), so no need to check again here
    
    # Create QApplication - do this FIRST like downloader does with Tk
    try:
        # Fractional scale factors (125%) stay exact — avoids rounded 100%/200% blur on mixed DPI.
        try:
            from PySide6.QtCore import Qt as _QtDpi
            from PySide6.QtGui import QGuiApplication as _QGuiDpi

            _QGuiDpi.setHighDpiScaleFactorRoundingPolicy(
                _QtDpi.HighDpiScaleFactorRoundingPolicy.PassThrough
            )
        except Exception:
            pass
        # QtWebEngine is imported lazily (sign-in window only); it renders blank unless GL context
        # sharing is enabled before the application object exists.
        try:
            from PySide6.QtCore import QCoreApplication as _QCoreGl, Qt as _QtGl

            _QCoreGl.setAttribute(_QtGl.ApplicationAttribute.AA_ShareOpenGLContexts, True)
        except Exception:
            pass
        app = KeyboardFocusApplication(sys.argv)
        app.setApplicationName(APP_DISPLAY_NAME)
        try:
            app.setApplicationDisplayName(APP_DISPLAY_NAME)
        except Exception:
            pass
        try:
            # Keep desktop-file / AUMID stable until the next packaged exe rename.
            app.setDesktopFileName("BeniBandcampPlayer")
        except Exception:
            pass
        app.setOrganizationName(APP_ORGANIZATION_NAME)
        _set_windows_explicit_app_user_model_id(APP_ID_LEGACY)
        try:
            from modules.app_migrate import migrate_user_data_dirs

            migrate_user_data_dirs()
        except Exception:
            pass
        _log_startup_runtime_diagnostics(app)
        # Ensure app exits when main window is closed (avoids lingering process with exhausted handles after timer errors)
        app.setQuitOnLastWindowClosed(True)
        # Log Qt warnings (e.g. registerTimer / Window Manager handles) to file for .exe debugging
        _timer_exhaust_state = {
            "last_recover_ts": 0.0,
            "cooldown_s": 15.0,  # avoid repeated recovery calls during noisy bursts
            "in_recovery": False,
        }
        _window_ref = {"window": None}
        def _qt_message_handler(msg_type, context, message):
            # URL is often only in context.file; merge so fraud_js and bcbits matchers see the full line.
            msg_for_filter = _qt_merge_context_for_filter(message, context)
            # Curated cosmetic noise: drop outright so it never reaches the (debug) console or error log.
            if _qt_msg_is_fully_suppressed(msg_for_filter):
                return
            if _qt_msg_skip_error_log(msg_type, msg_for_filter):
                try:
                    logger.debug("[Qt] %s", msg_for_filter)
                except Exception:
                    pass
            else:
                try:
                    script_dir = Path(__file__).parent if __file__ else Path.cwd()
                    logs_dir = script_dir / "Logs"
                    logs_dir.mkdir(exist_ok=True)
                    log_file = logs_dir / "error_log.txt"
                    level = "Unknown"
                    if msg_type == QtMsgType.QtCriticalMsg:
                        level = "Critical"
                    elif msg_type == QtMsgType.QtFatalMsg:
                        level = "Fatal"
                    elif msg_type == QtMsgType.QtWarningMsg:
                        level = "Warning"
                    elif msg_type == QtMsgType.QtInfoMsg:
                        level = "Info"
                    elif msg_type == QtMsgType.QtDebugMsg:
                        level = "Debug"
                    line = f"[Qt {level}] {message}"
                    cfile = getattr(context, "file", None)
                    cline = getattr(context, "line", 0)
                    if cfile:
                        line += f" ({cfile}:{cline})"
                    with open(log_file, "a", encoding="utf-8") as f:
                        f.write(line.rstrip() + "\n")
                except Exception:
                    pass

            # Recovery: if Qt reports timer/handle exhaustion, arrest the loading overlay loop.
            # This is intentionally direct (no QTimer scheduling) to avoid adding more timer handles.
            try:
                msg = str(message or "")
                is_timer_exhaust = (
                    "registerTimer: Failed to create a timer" in msg or
                    "handles for Window Manager objects" in msg or
                    "timer/handle exhaustion" in msg
                )
                if not is_timer_exhaust:
                    return
                if _window_ref["window"] is None:
                    return
                now = time.time()
                if _timer_exhaust_state["in_recovery"]:
                    return
                if (now - float(_timer_exhaust_state["last_recover_ts"])) < float(_timer_exhaust_state["cooldown_s"]):
                    return
                if hasattr(_window_ref["window"], "_recover_from_timer_exhaustion"):
                    _timer_exhaust_state["in_recovery"] = True
                    try:
                        _window_ref["window"]._recover_from_timer_exhaustion()
                        _timer_exhaust_state["last_recover_ts"] = now
                    finally:
                        _timer_exhaust_state["in_recovery"] = False
            except Exception:
                pass
        try:
            qInstallMessageHandler(_qt_message_handler)
        except Exception:
            pass
    except Exception as e:
        print(f"Failed to initialize Qt: {e}")
        if sys.platform == "win32":
            input("Press Enter to exit...")
        sys.exit(1)
    
    # Create window - console handling will be done INSIDE PlayerWindow.__init__
    # This matches the downloader pattern where console is handled after GUI creation
    try:
        window = PlayerWindow()
        _window_ref["window"] = window
        
        if launcher_mode:
            window.setWindowTitle(APP_DISPLAY_NAME)
        
        # Install media key event filter for WM_APPCOMMAND and custom AutoHotkey messages
        if sys.platform == 'win32' and _HAS_CTYPES:
            media_key_filter = MediaKeyEventFilter()
            media_key_filter.setCallbacks(
                next_callback=window._trigger_next_track,
                prev_callback=window._trigger_previous_track
            )
            app.installNativeEventFilter(media_key_filter)
            window.media_key_filter = media_key_filter  # Keep reference to prevent garbage collection
            window.media_next_callback = window._trigger_next_track  # Store for IPC
            window.media_prev_callback = window._trigger_previous_track  # Store for IPC
        
        # Defer non-critical initialization until after window is ready
        QTimer.singleShot(0, window.deferred_init)

        try:
            from modules import crash_recovery as _crash_recovery
            QTimer.singleShot(
                3000,
                lambda: _crash_recovery.mark_clean_shutdown(_crash_recovery.resolve_app_root()),
            )
        except Exception:
            pass
        
        sys.exit(app.exec())
    except Exception as e:
        # Show error dialog if possible
        try:
            import traceback
            tb_text = traceback.format_exc()
            from modules import crash_recovery as _crash_recovery
            _crash_recovery.record_crash(
                _crash_recovery.resolve_app_root(),
                phase="startup",
                exc_type=type(e),
                exc_value=e,
                traceback_text=tb_text,
                app_version=__version__,
            )
        except Exception:
            pass
        try:
            msg_box = QMessageBox()
            msg_box.setIcon(QMessageBox.Icon.Critical)
            msg_box.setWindowTitle("Error")
            msg_box.setText(f"Failed to start {APP_DISPLAY_NAME}:\n\n{str(e)}")
            import traceback
            msg_box.setDetailedText(traceback.format_exc())
            msg_box.exec()
        except:
            print(f"Failed to start {APP_DISPLAY_NAME}:\n\n{str(e)}")
            import traceback
            traceback.print_exc()
            if sys.platform == "win32":
                input("Press Enter to exit...")
        if not launcher_mode:
            sys.exit(1)
        else:
            raise


# ============================================================================
# NANO PLAYER WINDOW CLASS
# ============================================================================

if __name__ == "__main__":
    # CRITICAL: Allocate console FIRST on Windows (before any other operations)
    # This is essential for Windows 10 when double-clicking .py files
    # Double-clicking may use pythonw.exe (no console), causing silent failures
    # BUT: Skip console allocation in launcher mode (console is intentionally freed)
    _console_allocated = False
    launcher_mode = os.environ.get('BANDCAMP_PLAYER_LAUNCHER') == '1'
    
    if sys.platform == "win32" and not launcher_mode:
        try:
            import ctypes
            kernel32 = ctypes.windll.kernel32
            user32 = ctypes.windll.user32
            
            # Check if we have a console window
            hwnd = kernel32.GetConsoleWindow()
            
            # If no console exists, try to allocate one
            # This happens when double-clicking .py files on Windows 10
            # or when using pythonw.exe
            if not hwnd:
                # FreeConsole first if attached to parent console
                try:
                    kernel32.FreeConsole()
                except:
                    pass
                
                # Allocate a new console
                if kernel32.AllocConsole():
                    _console_allocated = True
                    # Redirect stdout/stderr to the new console
                    import msvcrt
                    import io
                    try:
                        # Reopen stdout/stderr
                        sys.stdout = io.TextIOWrapper(io.BufferedWriter(io.FileIO(1, 'wb')), encoding='utf-8', line_buffering=True)
                        sys.stderr = io.TextIOWrapper(io.BufferedWriter(io.FileIO(2, 'wb')), encoding='utf-8', line_buffering=True)
                    except:
                        # Fallback: use CONOUT$
                        try:
                            sys.stdout = open('CONOUT$', 'w', encoding='utf-8')
                            sys.stderr = open('CONOUT$', 'w', encoding='utf-8')
                        except:
                            pass  # If even this fails, continue anyway
                    
                    # Show the console window
                    hwnd = kernel32.GetConsoleWindow()
                    if hwnd:
                        user32.ShowWindow(hwnd, 1)  # SW_SHOWNORMAL
                        # Print a message so user knows console is available
                        print(f"{APP_DISPLAY_NAME} - Console allocated for error messages", file=sys.stderr)
        except Exception:
            pass  # Continue even if console allocation fails
    
    # CRITICAL: Change to script directory (after console is available for errors)
    # This is essential for Windows 10 when double-clicking .py files
    # The working directory might not be the script's directory
    try:
        if hasattr(sys, 'frozen'):
            # Running as compiled executable
            script_dir = Path(sys.executable).resolve().parent
        elif __file__:
            # Running as script - use __file__ to get script directory
            script_dir = Path(__file__).resolve().parent
        else:
            # Fallback to current directory
            script_dir = Path(os.getcwd())
        
        # Change to script directory if we're not already there
        current_dir = Path(os.getcwd()).resolve()
        if current_dir != script_dir:
            os.chdir(str(script_dir))
            # Use print instead of logger since logger might not be initialized yet
            try:
                logger.debug(f"Changed working directory from {current_dir} to {script_dir}")
            except:
                pass  # Logger not initialized yet - that's okay
    except Exception as e:
        # Log but continue - some operations might still work
        try:
            logger.warning(f"Could not change to script directory: {e}")
        except:
            # Logger not initialized - print to stderr as fallback
            try:
                print(f"Warning: Could not change to script directory: {e}", file=sys.stderr)
            except:
                pass  # Even stderr might not be available
    
    # CRITICAL for Windows 10: Ensure we have a way to show errors
    # If running with pythonw.exe (no console), we need Qt available to show error dialogs
    _error_dialog_available = False
    try:
        from PySide6.QtWidgets import QApplication, QMessageBox
        _error_dialog_available = True
    except:
        pass  # Qt not available yet - will try again later
    
    # Wrap everything in try-except to catch import errors and early crashes
    # This is critical for Windows 10 where errors might be silent
    try:
        # Try to run main()
        main()
    except KeyboardInterrupt:
        sys.exit(0)
    except SystemExit:
        raise  # Re-raise SystemExit
    except ImportError as e:
        # Import errors are critical - show immediately
        import traceback
        error_msg = f"Import error: {str(e)}\n\nThis usually means a required module is missing.\n\n{traceback.format_exc()}"
        
        # Try to show error dialog
        try:
            if not _error_dialog_available:
                from PySide6.QtWidgets import QApplication, QMessageBox
                app = QApplication.instance()
                if app is None:
                    app = QApplication(sys.argv)
                _error_dialog_available = True
            
            if _error_dialog_available:
                msg_box = QMessageBox()
                msg_box.setIcon(QMessageBox.Icon.Critical)
                msg_box.setWindowTitle("Import Error")
                msg_box.setText(f"Failed to import required module:\n\n{str(e)}\n\nPlease install dependencies:\npip install -r requirements.txt")
                msg_box.setDetailedText(traceback.format_exc())
                msg_box.exec()
        except:
            # Fallback to console/file
            pass
        
        # Also try to save to file and print
        try:
            script_dir = Path(__file__).parent if __file__ else Path.cwd()
            logs_dir = script_dir / "Logs"
            logs_dir.mkdir(exist_ok=True)
            error_log_file = logs_dir / "crash_log.txt"
            import time
            with open(error_log_file, 'a', encoding='utf-8') as f:
                f.write("=" * 80 + "\n")
                f.write(f"IMPORT ERROR - {time.strftime('%Y-%m-%d %H:%M:%S')}\n")
                f.write("=" * 80 + "\n")
                f.write(error_msg + "\n")
                f.write("=" * 80 + "\n\n")
            try:
                from modules import crash_recovery as _crash_recovery
                _crash_recovery.record_crash(
                    _crash_recovery.resolve_app_root(),
                    phase="import",
                    exc_type=ImportError,
                    exc_value=e,
                    traceback_text=error_msg,
                    app_version=__version__,
                )
            except Exception:
                pass
        except:
            pass
        
        # Print to console if available
        try:
            print("=" * 60, file=sys.stderr)
            print(f"IMPORT ERROR - {APP_DISPLAY_NAME} Failed to Start", file=sys.stderr)
            print("=" * 60, file=sys.stderr)
            print(error_msg, file=sys.stderr)
            print("=" * 60, file=sys.stderr)
        except:
            pass
        
        # Keep console open on Windows so user can read error
        if sys.platform == "win32":
            try:
                input("\nPress Enter to exit...")
            except:
                import time
                time.sleep(5)  # Wait so user can read error
        
        sys.exit(1)
    except Exception as e:
        # Catch ALL other errors including import errors
        import traceback
        error_msg = f"Fatal error: {str(e)}\n\n{traceback.format_exc()}"
        
        # Save error to log file
        try:
            script_dir = Path(__file__).parent if __file__ else Path.cwd()
            logs_dir = script_dir / "Logs"
            logs_dir.mkdir(exist_ok=True)
            error_log_file = logs_dir / "crash_log.txt"
            import time
            with open(error_log_file, 'a', encoding='utf-8') as f:
                f.write("=" * 80 + "\n")
                f.write(f"STARTUP CRASH - {time.strftime('%Y-%m-%d %H:%M:%S')}\n")
                f.write("=" * 80 + "\n")
                f.write(error_msg + "\n")
                f.write("=" * 80 + "\n\n")
        except Exception as log_error:
            print(f"Warning: Could not write to crash log: {log_error}", file=sys.stderr)
        
        try:
            from modules import crash_recovery as _crash_recovery
            _crash_recovery.record_crash(
                _crash_recovery.resolve_app_root(),
                phase="startup",
                exc_type=type(e),
                exc_value=e,
                traceback_text=error_msg,
                app_version=__version__,
            )
        except Exception:
            pass
        
        # Always print to console first (Windows 10 visibility)
        print("=" * 60, file=sys.stderr)
        print(f"FATAL ERROR - {APP_DISPLAY_NAME} Failed to Start", file=sys.stderr)
        print("=" * 60, file=sys.stderr)
        print(error_msg, file=sys.stderr)
        print("=" * 60, file=sys.stderr)
        try:
            print(f"\nError has been saved to: {error_log_file}", file=sys.stderr)
        except:
            print("\nError has been saved to: Logs/crash_log.txt", file=sys.stderr)
        print("=" * 60, file=sys.stderr)
        
        # Try to show error dialog if Qt is available
        try:
            from PySide6.QtWidgets import QApplication, QMessageBox
            app = QApplication.instance()
            if app is None:
                app = QApplication(sys.argv)
            
            msg_box = QMessageBox()
            msg_box.setIcon(QMessageBox.Icon.Critical)
            msg_box.setWindowTitle("Fatal Error")
            msg_box.setText(f"Failed to start {APP_DISPLAY_NAME}:\n\n{str(e)}")
            msg_box.setDetailedText(traceback.format_exc())
            msg_box.exec()
        except Exception:
            # Qt not available - console message already printed above
            pass
        
        # Keep console open on Windows so user can read error
        if sys.platform == "win32":
            try:
                input("\nPress Enter to exit...")
            except:
                import time
                time.sleep(5)  # Wait so user can read error
        
        sys.exit(1)
