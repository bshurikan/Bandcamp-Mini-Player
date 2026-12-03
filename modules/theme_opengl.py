"""Theme (semantic palette from modules.themes) and OpenGL overlay widget. Requires PySide6."""

import logging
import math

from PySide6.QtCore import QTimer
from PySide6.QtGui import QPainter, QColor, QSurfaceFormat

logger = logging.getLogger(__name__)

# Theme system (semantic palette, Dark/Light/Custom from .css)
try:
    from modules.themes import (
        get_color_scheme_dir,
        DARK_THEME,
        menu_stylesheet as theme_menu_stylesheet,
    )
except ImportError:
    get_color_scheme_dir = None
    DARK_THEME = {}
    theme_menu_stylesheet = None


def _get_palette_from_widget(widget):
    """Walk parent chain to find a widget with get_palette(); return palette dict or DARK_THEME fallback."""
    if widget is None:
        return dict(DARK_THEME) if DARK_THEME else {}
    w = widget
    while w:
        if hasattr(w, "get_palette"):
            try:
                p = w.get_palette()
                if p and isinstance(p, dict):
                    return p
            except Exception:
                pass
        try:
            w = w.parent()
        except Exception:
            break
    # AlbumArtistSupportPopup keeps _main_window; TrackInfoPopup may set _palette_host — both escape Qt parent
    # chains when the popup is a Tool window (window()==self) or reparented under the image viewer dialog.
    for _host_attr in ("_palette_host", "_main_window"):
        _host = getattr(widget, _host_attr, None)
        if _host is not None and hasattr(_host, "get_palette"):
            try:
                _p = _host.get_palette()
                if _p and isinstance(_p, dict):
                    return _p
            except Exception:
                pass
    # Image viewer is a top-level QDialog(None) so the shell can show a taskbar button; children then have no
    # PlayerWindow in the Qt parent chain. Use the logical owner stored on the dialog.
    try:
        win = widget.window()
    except Exception:
        win = None
    if win is not None:
        pw = getattr(win, "_image_viewer_parent_window", None)
        if pw is not None and hasattr(pw, "get_palette"):
            try:
                p = pw.get_palette()
                if p and isinstance(p, dict):
                    return p
            except Exception:
                pass
    return dict(DARK_THEME) if DARK_THEME else {}


def _get_palette_for_delegate(widget):
    """Get theme palette for list/tracklist delegate painting. When widget is in detached playlist,
    use main window palette (parent_window.get_palette()) so items follow light/album theme."""
    if widget is None:
        return dict(DARK_THEME) if DARK_THEME else {}
    for _host_attr in ("_palette_host", "_main_window"):
        _host = getattr(widget, _host_attr, None)
        if _host is not None and hasattr(_host, "get_palette"):
            try:
                _p = _host.get_palette()
                if _p and isinstance(_p, dict):
                    return _p
            except Exception:
                pass
    w = widget
    while w:
        if hasattr(w, "parent_window") and getattr(w, "parent_window", None) and hasattr(w.parent_window, "get_palette"):
            try:
                p = w.parent_window.get_palette()
                if p and isinstance(p, dict):
                    return p
            except Exception:
                pass
        try:
            w = w.parent()
        except Exception:
            break
    return _get_palette_from_widget(widget) if widget else (dict(DARK_THEME) if DARK_THEME else {})


def _resolve_popup_parent_and_palette(widget, owner=None):
    """Resolve a stable popup parent and palette source for themed popups.
    Prefers an owning main window (owner._get_parent_window_for_playlist, owner.parent_window,
    or any ancestor with get_palette), then falls back to the widget window."""
    palette_owner = None

    def _pick_owner(obj):
        if not obj:
            return None
        # Playlist sidebars provide this helper to find the real main window in detached modes.
        if hasattr(obj, "_get_parent_window_for_playlist"):
            try:
                resolved = obj._get_parent_window_for_playlist()
                if resolved and hasattr(resolved, "get_palette"):
                    return resolved
            except Exception:
                pass
        if hasattr(obj, "parent_window") and getattr(obj, "parent_window", None) and hasattr(obj.parent_window, "get_palette"):
            return obj.parent_window
        if hasattr(obj, "get_palette"):
            return obj
        return None

    palette_owner = _pick_owner(owner) or _pick_owner(widget)
    if not palette_owner:
        w = widget
        while w:
            if hasattr(w, "parent_window") and getattr(w, "parent_window", None) and hasattr(w.parent_window, "get_palette"):
                palette_owner = w.parent_window
                break
            if hasattr(w, "get_palette"):
                palette_owner = w
                break
            try:
                w = w.parent()
            except Exception:
                break

    popup_parent = palette_owner
    if not popup_parent and widget and hasattr(widget, "window"):
        try:
            popup_parent = widget.window()
        except Exception:
            popup_parent = None

    palette = _get_palette_from_widget(palette_owner if palette_owner else widget) if (palette_owner or widget) else (dict(DARK_THEME) if DARK_THEME else {})
    return popup_parent, palette


def player_settings_host_for_list_widget(widget):
    """Resolve PlayerWindow (or equivalent with .settings) from a playlist/tracklist list widget.

    Handles nano (parent_window), detached playlist (PlaylistSidebar._get_parent_window_for_playlist), and attached UI.
    """
    if widget is None:
        return None
    p = widget
    for _ in range(64):
        if p is None:
            break
        if hasattr(p, "_get_parent_window_for_playlist"):
            try:
                pw = p._get_parent_window_for_playlist()
                if pw and isinstance(getattr(pw, "settings", None), dict):
                    return pw
            except Exception:
                pass
        parent_pw = getattr(p, "parent_window", None)
        if parent_pw is not None and isinstance(getattr(parent_pw, "settings", None), dict):
            return parent_pw
        if isinstance(getattr(p, "settings", None), dict) and (
            getattr(p, "playlist_sidebar", None) is not None or getattr(p, "regular_player_widget", None) is not None
        ):
            return p
        try:
            p = p.parent()
        except Exception:
            break
    try:
        win = widget.window()
        pw = getattr(win, "_image_viewer_parent_window", None) if win is not None else None
        if pw is not None and isinstance(getattr(pw, "settings", None), dict):
            return pw
    except Exception:
        pass
    return None


def idle_now_playing_outline_pen_qcolor(accent_hex, list_widget):
    """QColor for the idle 'now playing' row outline; optionally pulses opacity in lockstep with the progress bar."""
    base = accent_hex or "#4a90e2"
    host = player_settings_host_for_list_widget(list_widget)
    if not host:
        return QColor(base)
    try:
        settings = getattr(host, "settings", None) or {}
        if not bool(settings.get("now_playing_outline_animated")):
            return QColor(base)
    except Exception:
        return QColor(base)
    playing_fn = getattr(host, "_outline_breath_music_is_playing", None)
    if not (callable(playing_fn) and playing_fn()):
        return QColor(base)
    phase_fn = getattr(host, "_outline_breath_phase_for_delegate", None)
    if callable(phase_fn):
        try:
            phase = float(phase_fn())
        except Exception:
            phase = float(getattr(host, "_now_playing_outline_phase", 0.0))
    else:
        phase = float(getattr(host, "_now_playing_outline_phase", 0.0))
    # Same pulse math as BasePlayerWidget._build_progress_bar_stylesheet (pulse_gradient mid stops).
    pulse = 0.5 + 0.5 * math.sin(phase)
    pulse_boost = 0.18 * pulse
    alpha_f = max(0.0, min(1.0, 0.68 + pulse_boost))
    c = QColor(base)
    if not c.isValid():
        c = QColor("#4a90e2")
    c.setAlphaF(alpha_f)
    return c


# Optional OpenGL support
_HAS_OPENGL = False
_QOpenGLWidget = None
try:
    from PySide6.QtOpenGLWidgets import QOpenGLWidget
    _QOpenGLWidget = QOpenGLWidget
    _HAS_OPENGL = True
except ImportError:
    try:
        from PySide6.QtWidgets import QOpenGLWidget
        _QOpenGLWidget = QOpenGLWidget
        _HAS_OPENGL = True
    except ImportError:
        _QOpenGLWidget = None

TransparentOpenGLWidget = None
if _HAS_OPENGL and _QOpenGLWidget is not None:
    try:
        class TransparentOpenGLWidget(_QOpenGLWidget):
            """QOpenGLWidget with proper transparency and alpha blending for overlay rendering."""

            def __init__(self, parent=None):
                super().__init__(parent)
                self._paint_func = None

            def setPaintFunction(self, paint_func):
                self._paint_func = paint_func

            def initializeGL(self):
                pass

            def resizeGL(self, w, h):
                self.update()

            def showEvent(self, event):
                super().showEvent(event)
                def force_repaint():
                    if self.isVisible():
                        self.repaint()
                QTimer.singleShot(50, force_repaint)

            def resizeEvent(self, event):
                super().resizeEvent(event)
                if self.isVisible():
                    self.repaint()

            def paintGL(self):
                if self._paint_func is None:
                    return
                painter = QPainter(self)
                if not painter.isActive():
                    painter.end()
                    return
                try:
                    painter.setCompositionMode(QPainter.CompositionMode.CompositionMode_Source)
                    painter.fillRect(self.rect(), QColor(0, 0, 0, 0))
                    painter.setCompositionMode(QPainter.CompositionMode.CompositionMode_SourceOver)
                except Exception:
                    pass
                painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
                try:
                    self._paint_func(painter)
                except Exception:
                    pass
                painter.end()

            def paintEvent(self, event):
                super().paintEvent(event)
                event.accept()

    except Exception as e:
        logger.warning("Failed to create TransparentOpenGLWidget: %s", e)
        TransparentOpenGLWidget = None
