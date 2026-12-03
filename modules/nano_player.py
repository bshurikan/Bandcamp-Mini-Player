from modules.app_constants import APP_DISPLAY_NAME, GITHUB_URL
"""Nano player window (compact floating player). Requires PySide6. Parent window passed at runtime."""
import html
import logging
import math
import os
import re
import sys
import time
import webbrowser
from pathlib import Path

from PySide6.QtCore import (
    Qt,
    QTimer,
    QPoint,
    QPointF,
    QLineF,
    QSize,
    QRect,
    QRectF,
    QEvent,
    QObject,
    QUrl,
    QPropertyAnimation,
    QEasingCurve,
    QParallelAnimationGroup,
)
from PySide6.QtGui import (
    QColor,
    QPainter,
    QPen,
    QFont,
    QFontMetrics,
    QPixmap,
    QIcon,
    QDragEnterEvent,
    QDropEvent,
    QCursor,
    QAction,
    QKeySequence,
    QDesktopServices,
    QLinearGradient,
    QBrush,
    QPainterPath,
    QRegion,
    QKeyEvent,
)
from PySide6.QtWidgets import (
    QDialog,
    QWidget,
    QVBoxLayout,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QSizePolicy,
    QApplication,
    QSlider,
    QStyleOptionButton,
    QStyleOptionSlider,
    QStyle,
    QMenu,
    QListWidget,
    QListWidgetItem,
    QGraphicsOpacityEffect,
    QMessageBox,
    QToolTip,
    QWidgetAction,
    QAbstractItemView,
)
from PySide6.QtNetwork import QNetworkAccessManager, QNetworkRequest, QNetworkReply

from modules.qt_compat import qobject_signal_has_receivers
from modules.dialog_theme import apply_themed_message_box, themed_warning
from modules.bandcamp_tracklist_extract import RESTART_SINGLE_TRACK_JS, album_track_play_click_js
from modules.bandcamp_tralbum_prefetch import (
    BANDCAMP_COVER_ART_CAROUSEL_JS,
    format_nav_album_button_text,
    format_nav_track_button_text,
)
from modules.icons import (
    get_icon,
    get_always_on_top_pin_icon,
    get_chrome_image_viewer_icon,
    set_icon_safe,
    HAS_QT_AWESOME,
    paint_icon_centered,
)
from modules.utils import (
    soft_button_states_qss,
    rgba_css,
    _normalize_album_display_text,
    _sanitize_track_button_text,
    _hex_luminance,
    _lighten_hex,
    _darken_hex,
    normalize_bandcamp_page_url,
    palette_hued_accent_for_glow_hex,
    is_hex_achromatic_or_grey,
    chrome_style_is_shaded,
    progress_bar_groove_background,
    sync_album_header_from_playback_result,
    album_nav_info_icon_eligible,
)
from modules.widgets import (
    TrackInfoPopup,
    AlbumArtistSupportPopup,
    CoverArtLoadingWidget,
    AnimatedPlayButton,
    TracklistDelegate,
    LoadingArcOverlay,
    install_tracklist_keyboard_row_highlight_filter,
    track_name_from_tracklist_item_data,
)
from modules.title_marquee import (
    is_title_marquee_enabled,
    button_marquee_controller,
    nav_button_marquee_active,
    record_nav_button_focus_event,
    draw_marquee_text,
)
try:
    from modules.themes import menu_stylesheet as theme_menu_stylesheet, DARK_THEME
except ImportError:
    theme_menu_stylesheet = None
    DARK_THEME = {}
from modules.keyboard_focus import (
    ChromeButtonMouseFocusClearFilter,
    KeyboardFocusApplication,
    force_keyboard_focus_ring,
    global_keyboard_focus_ring_qss,
    is_button_keyboard_focus_ring_active,
)
from modules.toggle_keep_open_menu import ToggleKeepOpenMenu, mark_menu_action_keep_open_on_trigger
from modules.player_widgets import (
    _detected_track_number_from_playback_result,
    _playback_poll_album_nav_label_ready,
    _playback_poll_dom_metadata_allowed,
    _playback_poll_has_display_metadata,
    _playback_poll_nav_button_metadata_update_allowed,
    _playback_poll_nav_track_update_allowed,
    _playback_poll_should_defer_album_nav_fallback,
    _playback_poll_track_nav_label_ready,
    _should_suppress_track_ui_from_parent,
    RegularPlayerWidget,
    TRACK_MENU_FILTER_ENABLED,
    _get_fan_heart_icon,
    FanAccountButtonEventFilter,
    exec_fan_account_menu,
    SettingsMenuButtonEventFilter,
    _install_album_menu_list_keyboard_handlers,
    _focus_album_menu_list_widget,
    _focus_track_menu_list_widget,
    install_album_track_menu_filter_row,
    apply_album_track_menu_filter_palette,
    album_track_menu_list_height_for_dialog,
    album_track_menu_filter_header_height,
    _album_track_menu_filter_query,
    _album_track_menu_text_matches_filter,
    _album_track_menu_filter_search_stylesheet,
)
from modules.player_control_sync import (
    apply_repeat_button_state,
    apply_shuffle_button_state,
    set_play_pause_button_playing_state,
)
from modules.playlist import NanoMenuDelegate, DraggableTracklistWidget, DraggablePlaylistWidget
from modules.theme_opengl import _resolve_popup_parent_and_palette
from modules.widgets import install_album_menu_keyboard_row_highlight_filter

logger = logging.getLogger(__name__)


def _nano_chrome_restore_main_icon(color: str):
    """Same hollow-frame chain as the main window title-bar image viewer (ei.check-empty + fallbacks)."""
    return (
        get_icon("ei.check-empty", color=color)
        or get_icon("fa5r.square", color=color)
        or get_icon("vector-square", color=color)
        or get_icon("crop-free", color=color)
        or get_icon("expand", color=color)
    )


def _nano_chain_widget_tab_order(widgets):
    """Build a linear Tab chain with QWidget.setTabOrder; skips None and deleted widgets."""
    prev = None
    for w in widgets:
        if w is None:
            continue
        try:
            w.isVisible()
        except RuntimeError:
            continue
        if prev is not None:
            try:
                if prev.window() is w.window():
                    QWidget.setTabOrder(prev, w)
            except RuntimeError:
                pass
        prev = w


# Settings key `nano_autohide_transition` — keep in sync with Settings dialog combo order.
_NANO_AUTOHIDE_TRANSITION_IDS = frozenset({
    "instant", "fade", "slide",
    "slide_elastic", "slide_overshoot", "slide_fade",
})


def _normalize_nano_autohide_transition(t):
    if not isinstance(t, str):
        return "fade"
    s = t.strip().lower()
    if s == "peek":
        return "slide"
    return s if s in _NANO_AUTOHIDE_TRANSITION_IDS else "fade"


def _autohide_pos_easing_out_type(trans):
    if trans == "slide_elastic":
        return QEasingCurve.Type.OutElastic
    if trans == "slide_overshoot":
        return QEasingCurve.Type.OutBack
    return QEasingCurve.Type.OutCubic


def _autohide_pos_easing_in_type(trans):
    if trans == "slide_elastic":
        return QEasingCurve.Type.InElastic
    if trans == "slide_overshoot":
        return QEasingCurve.Type.InBack
    return QEasingCurve.Type.InCubic


# Nano QSlider: padding-top nudges groove + thumb down together vs time labels (subcontrols stay aligned).
_NANO_SLIDER_PAD_TOP_PX = 1

class _SubmenuFriendlyMenu(ToggleKeepOpenMenu):
    """QMenu that does not close when the pointer moves into an overlapping submenu.
    When a submenu overlaps the parent, the parent can receive a Leave event even though
    the cursor is still over the submenu; ignoring that leave keeps the submenu open."""
    def leaveEvent(self, event):
        pos = QCursor.pos()
        # Check if cursor is over this menu or any visible submenu (recursively)
        if self._global_rect_contains(pos, self):
            return
        super().leaveEvent(event)

    def _global_rect_contains(self, global_pos, menu):
        if not menu or not menu.isVisible():
            return False
        r = menu.rect()
        tl = menu.mapToGlobal(r.topLeft())
        br = menu.mapToGlobal(r.bottomRight())
        rect = QRect(tl, br)
        if rect.contains(global_pos):
            return True
        for action in menu.actions():
            sub = action.menu()
            if sub and self._global_rect_contains(global_pos, sub):
                return True
        return False


class _NanoFullOptionsMenu(_SubmenuFriendlyMenu):
    """Full options from nano settings cog: Enter/Space dismiss when no row highlighted (like main settings menu); keeps submenu-friendly leave behavior."""

    def showEvent(self, event):
        super().showEvent(event)

        def _clear_highlight():
            try:
                va = getattr(self, "_settings_version_action", None)
                acts = [
                    a
                    for a in self.actions()
                    if a.isEnabled() and not a.isSeparator() and a is not va
                ]
                if len(acts) <= 1:
                    return
                self.setActiveAction(None)
            except Exception:
                pass

        QTimer.singleShot(0, _clear_highlight)

    def keyPressEvent(self, event):
        k = event.key()
        if k in (Qt.Key.Key_Return, Qt.Key.Key_Enter, Qt.Key.Key_Space):
            aa = self.activeAction()
            va = getattr(self, "_settings_version_action", None)
            if va is not None and aa == va:
                self.close()
                event.accept()
                return
            if aa is None or not aa.isEnabled():
                self.close()
                event.accept()
                return
        super().keyPressEvent(event)


# Autohide indicator sliver: allowed thickness options (px) and default for new users
_AUTOHIDE_SLIVER_HEIGHTS = tuple(range(1, 11))
_AUTOHIDE_SLIVER_HEIGHT_DEFAULT = 5
# Glow animation: min/max and breathing timing
_GLOW_MIN = 0.5   # Minimum glow (~50% fade out) for a subtler breath
_GLOW_ANIM_TICKS = 120
# Breathing speed: interval ms per tick (120 ticks → slow 4s, normal 3s, fast 2s)
_GLOW_ANIM_INTERVAL_SLOW_MS = 34
_GLOW_ANIM_INTERVAL_NORMAL_MS = 25
_GLOW_ANIM_INTERVAL_FAST_MS = 17
# Pulse: cycle duration (sec) per speed; uses same timer as breathing (no new timers)
_PULSE_CYCLE_SLOW_SEC = 0.72
_PULSE_CYCLE_NORMAL_SEC = 0.52
_PULSE_CYCLE_FAST_SEC = 0.38
_PULSE_ATTACK_FRAC = 0.12  # portion of cycle used for quick attack
_PULSE_DECAY_K = 4.0       # decay steepness; higher = snappier drop
_IGNITION_DURATION_MS = 260  # full-width sliver dual-edge reveal
# Loading indicator: glimmer bouncing side-to-side (sliver only)
_LOADING_ANIM_INTERVAL_MS = 16       # Repaint interval; phase is time-based so animation stays smooth under load
_SLIVER_NO_AUTOPLAY_GLIMMER_TAIL_MS = 800  # Post-load glimmer tail when autoplay will not run (~autoplay start window)
_LOADING_GLIMMER_WIDTH_FRAC = 0.22   # Glimmer width as fraction of sliver width
_LOADING_GLIMMER_CYCLE_SEC = 2.2    # Full left→right→left cycle (seconds); phase derived from elapsed time
_LOADING_IDLE_TICKS_TIMEOUT = 94     # Ticks before stopping glimmer when is_loading False (~1.5s at 16ms)

class AutohideSliverWindow(QWidget):
    """Small strip shown at the screen edge when nano is autohidden. Matches nano outline; optional gradient pulse. Breathing runs only while music is playing."""
    def __init__(self, nano_ref):
        super().__init__(None)
        self._nano_ref = nano_ref
        self.setWindowFlags(
            Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.Tool
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, True)
        self._sliver_height = getattr(nano_ref, 'nano_autohide_indicator_height', _AUTOHIDE_SLIVER_HEIGHT_DEFAULT)
        self.setFixedHeight(max(1, min(10, self._sliver_height)))
        self._glow = 0.0
        self._dock_edge = None  # 'top' or 'bottom'
        self._playback_playing = True  # Assume playing until first callback; animation runs only when True
        self._glow_anim_timer = QTimer(self)
        self._glow_anim_timer.timeout.connect(self._on_glow_tick)
        self._glow_anim_tick = 0
        self._pulse_start_time = 0.0  # time.monotonic() when pulse started; phase derived from elapsed time
        # One-shot event flash (play/pause, next/prev track/album): lightweight, timer only while decaying
        self._event_glow = 0.0
        self._event_decay_timer = QTimer(self)
        self._event_decay_timer.setSingleShot(False)
        self._event_decay_timer.timeout.connect(self._on_event_decay)
        # Loading state: glimmer bouncing side-to-side when URL is loading (until playback starts)
        self._loading = False
        self._loading_start_time = 0.0  # time.monotonic() when loading anim started; phase is time-based for smoothness under load
        self._loading_idle_ticks = 0  # Ticks while is_loading False; stop glimmer after timeout if no play
        self._loading_anim_timer = QTimer(self)
        self._loading_anim_timer.setSingleShot(False)
        self._loading_anim_timer.timeout.connect(self._on_loading_tick)
        # Use default timer type (CoarseTimer); PreciseTimer can stress Windows WM handle limit
        self._slide_opacity_effect = None  # QGraphicsOpacityEffect for slide-in/out fades with nano autohide
        # Full-width mode: one-shot horizontal expand from nano edges (lightsaber-style); progress 1 = no clip
        self._ignition_timer = QTimer(self)
        self._ignition_timer.setInterval(16)
        self._ignition_timer.timeout.connect(self._on_ignition_tick)
        self._ignition_start_t = 0.0
        self._ignition_progress = 1.0
        self._ignition_extinguish = False
        self._ignition_extinguish_start_p = 1.0
        self.hide()

    def _ensure_slide_opacity_effect(self):
        if self._slide_opacity_effect is None:
            self._slide_opacity_effect = QGraphicsOpacityEffect(self)
            self._slide_opacity_effect.setOpacity(1.0)
            self.setGraphicsEffect(self._slide_opacity_effect)
        return self._slide_opacity_effect

    def set_slide_opacity(self, alpha):
        """Opacity for slide mask fades (0–1). Uses QGraphicsOpacityEffect."""
        eff = self._ensure_slide_opacity_effect()
        eff.setOpacity(max(0.0, min(1.0, float(alpha))))

    def set_slide_opacity_full(self):
        """Full opacity for normal sliver display (not in a slide fade)."""
        if self._slide_opacity_effect is not None:
            self._slide_opacity_effect.setOpacity(1.0)

    def set_dock_edge(self, edge):
        self._dock_edge = edge

    def set_height(self, px):
        """Set sliver thickness in pixels (1–10). Caller should re-run geometry/layout after."""
        self._sliver_height = max(1, min(10, int(px)))
        self.setFixedHeight(self._sliver_height)
        self.update()

    def sliver_height(self):
        return self._sliver_height

    def _is_screen_width_sliver(self):
        nr = self._nano_ref
        return bool(nr and getattr(nr, "nano_autohide_indicator_width_mode", "player") == "screen")

    def _nano_span_local_x(self):
        """Nano bar [left, right] in this sliver's local x; None if unavailable."""
        nr = self._nano_ref
        if not nr or self.width() <= 0:
            return None
        try:
            if getattr(nr, "_is_autohidden", False) and getattr(nr, "_autohide_saved_pos", None) is not None:
                nano_left_g = int(nr._autohide_saved_pos.x())
                nano_width = max(1, nr.frameGeometry().width())
            else:
                g = nr.frameGeometry()
                nano_left_g = g.left()
                nano_width = max(1, g.width())
            nano_right_g = nano_left_g + nano_width
            y = int(nr.frameGeometry().top())
            lp = self.mapFromGlobal(QPoint(nano_left_g, y))
            rp = self.mapFromGlobal(QPoint(nano_right_g, y))
            left = min(lp.x(), rp.x())
            right = max(lp.x(), rp.x())
            w = self.width()
            left = max(0, min(w, left))
            right = max(0, min(w, right))
            if right <= left:
                return None
            return (float(left), float(right))
        except Exception:
            return None

    def _ignition_clip_rect(self):
        """Clip rect for in-progress ignition; None = paint full width."""
        if self._ignition_progress >= 1.0 - 1e-6:
            return None
        if not self._is_screen_width_sliver():
            return None
        span = self._nano_span_local_x()
        if span is None:
            return None
        nano_left, nano_right = span
        w = self.width()
        h = max(1, self.height())
        p = float(self._ignition_progress)
        left_edge = nano_left * (1.0 - p)
        right_edge = nano_right + p * (w - nano_right)
        left_i = int(math.floor(left_edge))
        right_i = int(math.ceil(right_edge))
        left_i = max(0, min(w, left_i))
        right_i = max(0, min(w, right_i))
        if right_i <= left_i:
            right_i = min(w, left_i + 1)
        return QRect(left_i, 0, right_i - left_i, h)

    def _start_ignition_animation(self):
        self._ignition_extinguish = False
        self._ignition_start_t = time.monotonic()
        self._ignition_progress = 0.0
        if not self._ignition_timer.isActive():
            self._ignition_timer.start()
        self.update()

    def _start_extinguish_animation(self):
        """Reverse ignition: shrink clip to nano bar, then caller finishes via _finish_hide_sliver_impl."""
        p0 = min(1.0, max(0.0, float(self._ignition_progress)))
        if p0 <= 1e-6:
            self._finish_hide_sliver_impl()
            return
        self._ignition_extinguish = True
        self._ignition_extinguish_start_p = p0
        self._ignition_start_t = time.monotonic()
        self._ignition_progress = p0
        if not self._ignition_timer.isActive():
            self._ignition_timer.start()
        self.update()

    def _on_ignition_tick(self):
        if self._ignition_extinguish:
            if not self.isVisible():
                self._ignition_timer.stop()
                self._ignition_extinguish = False
                self._finish_hide_sliver_impl()
                return
            elapsed_ms = (time.monotonic() - self._ignition_start_t) * 1000.0
            t = min(1.0, elapsed_ms / float(_IGNITION_DURATION_MS))
            e = self._smoothstep(t)
            p0 = float(getattr(self, "_ignition_extinguish_start_p", 1.0))
            self._ignition_progress = p0 * (1.0 - e)
            if t >= 1.0:
                self._ignition_timer.stop()
                self._ignition_extinguish = False
                self._ignition_progress = 0.0
                self._finish_hide_sliver_impl()
            else:
                self.update()
            return
        if not self.isVisible():
            self._ignition_timer.stop()
            self._ignition_progress = 1.0
            return
        elapsed_ms = (time.monotonic() - self._ignition_start_t) * 1000.0
        t = min(1.0, elapsed_ms / float(_IGNITION_DURATION_MS))
        self._ignition_progress = self._smoothstep(t)
        if t >= 1.0:
            self._ignition_timer.stop()
            self._ignition_progress = 1.0
        self.update()

    def _finish_hide_sliver_impl(self):
        try:
            self._ignition_timer.stop()
        except Exception:
            pass
        self._ignition_extinguish = False
        self._ignition_progress = 1.0
        self.hide()
        self._glow_anim_timer.stop()
        self._event_decay_timer.stop()
        self._loading_anim_timer.stop()
        self._loading = False
        self._event_glow = 0.0
        self._glow = 0.0
        if self._slide_opacity_effect is not None:
            self._slide_opacity_effect.setOpacity(1.0)

    def _get_colors(self):
        """Opaque sliver base (edge/dark) + outline + overlay hue (center) for breathing.

        Breathing only modulates alpha on the overlay; base must carry the rim so the center
        color is not a static full-rect fill (which would freeze the middle while edges pulse).
        """
        p = {}
        if self._nano_ref and getattr(self._nano_ref, 'parent_window', None) and hasattr(self._nano_ref.parent_window, 'get_palette'):
            p = self._nano_ref.parent_window.get_palette() or {}
        bg_main = p.get('bg_main', '#2b2b2b')
        accent = p.get('accent') or '#4a90e2'
        text_primary = p.get('text_primary') or '#e0e0e0'
        glow_hex = palette_hued_accent_for_glow_hex(p)
        has_hue = (not is_hex_achromatic_or_grey(accent)) or (not is_hex_achromatic_or_grey(text_primary))
        if has_hue:
            base_fill = bg_main
            if _hex_luminance(bg_main) > 0.52:
                base_fill = _darken_hex(bg_main, 0.45)
            glow_color = glow_hex
        else:
            lum_bg = _hex_luminance(bg_main)
            lum_tx = _hex_luminance(text_primary)
            if lum_bg <= lum_tx:
                base_fill, glow_color = bg_main, text_primary
            else:
                base_fill, glow_color = text_primary, bg_main
        outline = (
            _darken_hex(base_fill, 0.12) if _hex_luminance(base_fill) > 0.5 else _lighten_hex(base_fill, 0.22)
        )
        return base_fill, outline, glow_color

    def paintEvent(self, event):
        super().paintEvent(event)
        base_fill, outline, glow_color = self._get_colors()
        r = self.rect()
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, False)
        clip_ign = self._ignition_clip_rect()
        if clip_ign is not None and not clip_ign.isEmpty():
            painter.setClipRect(clip_ign)
        painter.fillRect(r, QColor(base_fill))
        pen = QPen(QColor(outline))
        pen.setWidth(1)
        painter.setPen(pen)
        painter.setBrush(Qt.BrushStyle.NoBrush)
        if self._dock_edge == 'top':
            painter.drawLine(0, r.height() - 1, r.width(), r.height() - 1)
        elif self._dock_edge == 'bottom':
            painter.drawLine(0, 0, r.width(), 0)
        # Glow is always in [_GLOW_MIN, 1.0] so we always draw – no abrupt off.
        # Entire gradient fades (center and edges): center = _glow, sides = _glow * 0.5.
        if self._glow > 0.0:
            side = QColor(glow_color)
            side.setAlphaF(self._glow * 0.5)
            center = QColor(glow_color)
            center.setAlphaF(self._glow)
            grad = QLinearGradient(0, 0, r.width(), 0)
            grad.setColorAt(0, side)
            grad.setColorAt(0.5, center)
            grad.setColorAt(1, side)
            painter.fillRect(r, QBrush(grad))
        # One-shot event flash (play/pause, next/prev track/album) – blends on top, then decays
        if self._event_glow > 0.0:
            flash_alpha = self._event_glow * 0.7
            side = QColor(glow_color)
            side.setAlphaF(flash_alpha * 0.5)
            center = QColor(glow_color)
            center.setAlphaF(flash_alpha)
            grad = QLinearGradient(0, 0, r.width(), 0)
            grad.setColorAt(0, side)
            grad.setColorAt(0.5, center)
            grad.setColorAt(1, side)
            painter.fillRect(r, QBrush(grad))
        # Loading: glimmer bouncing side-to-side (distinct from breathing); phase from elapsed time so smooth under load
        if self._loading_glimmer_active() and r.width() > 0:
            gw = max(8, int(r.width() * _LOADING_GLIMMER_WIDTH_FRAC))
            phase = self._loading_phase_from_time()
            # Center x of glimmer: phase 0 -> left, phase 1 -> right, clamped so glimmer stays in bounds
            cx = 0.5 * gw + phase * (r.width() - gw)
            cx = max(0.5 * gw, min(r.width() - 0.5 * gw, cx))
            x1 = max(0, int(cx - 0.5 * gw))
            x2 = min(r.width(), int(cx + 0.5 * gw))
            if x2 > x1:
                glimmer_rect = QRect(x1, 0, x2 - x1, r.height())
                g = QLinearGradient(x1, 0, x2, 0)
                c = QColor(glow_color)
                c.setAlphaF(0.35)
                g.setColorAt(0, Qt.GlobalColor.transparent)
                g.setColorAt(0.25, c)
                c2 = QColor(glow_color)
                c2.setAlphaF(0.85)
                g.setColorAt(0.5, c2)
                g.setColorAt(0.75, c)
                g.setColorAt(1, Qt.GlobalColor.transparent)
                painter.fillRect(glimmer_rect, QBrush(g))
        painter.end()

    def _animation_mode(self):
        """Return 'off' | 'breathing' | 'static' | 'pulse'. Prefer nano ref (for live preview), else settings."""
        if not self._nano_ref:
            return "breathing"
        v = getattr(self._nano_ref, "nano_autohide_indicator_breathing", None)
        if v is None and getattr(self._nano_ref, "parent_window", None):
            v = self._nano_ref.parent_window.settings.get("nano_autohide_indicator_breathing", "breathing")
        if v is None:
            return "breathing"
        if v in (False, "off"):
            return "off"
        if v in ("static",):
            return "static"
        if v in ("pulse", "pulsing", "beat", "beat_flash"):
            return "pulse"
        if v in (True, "on", "breathing", "constant", "regular", "delayed"):
            return "breathing"
        return "breathing"

    def _glow_enabled(self):
        """True if we show the gradient at all (breathing or static)."""
        return self._animation_mode() != "off"

    def _glow_anim_interval_ms(self):
        """Breathing speed from cycle seconds (live-preview friendly).
        Also used as the repaint interval for Pulse."""
        if not self._nano_ref:
            return _GLOW_ANIM_INTERVAL_NORMAL_MS
        cycle = getattr(self._nano_ref, "nano_autohide_indicator_cycle_sec", None)
        if cycle is None and getattr(self._nano_ref, "parent_window", None):
            s = getattr(self._nano_ref.parent_window, "settings", {}) or {}
            cycle = s.get("nano_autohide_indicator_cycle_sec", None)
            if cycle is None:
                v = s.get("nano_autohide_indicator_breathing_speed", "normal")
                cycle = {"slow": 4.0, "normal": 3.0, "fast": 2.0}.get(v, 3.0)
        try:
            cycle_s = max(0.4, min(4.0, float(cycle)))
        except Exception:
            cycle_s = 3.0
        return max(8, min(80, int(round((cycle_s / float(_GLOW_ANIM_TICKS)) * 1000.0))))

    def _start_glow_animation(self):
        mode = self._animation_mode()
        if mode not in ("breathing", "pulse") or not self._playback_playing:
            return
        self._glow_anim_tick = 0
        if mode == "pulse":
            self._pulse_start_time = time.monotonic()
        self._glow = _GLOW_MIN
        self._glow_anim_timer.start(self._glow_anim_interval_ms())

    def _parent_window(self):
        if self._nano_ref is None:
            return None
        return getattr(self._nano_ref, "parent_window", None)

    def _autoplay_pending_on_parent(self) -> bool:
        win = self._parent_window()
        return bool(win and getattr(win, "_autoplay_pending_play_button_loading", False))

    def _loading_glimmer_active(self) -> bool:
        """True while page load and/or autoplay-pending should show the glimmer (not breathing)."""
        if not self._glow_enabled():
            return False
        if self._autoplay_pending_on_parent():
            return True
        if self._loading:
            return True
        win = self._parent_window()
        if (
            win
            and not getattr(win, "is_loading", False)
            and not self._playback_playing
            and hasattr(win, "_overlay_autoplay_will_play_after_load")
        ):
            try:
                if win._overlay_autoplay_will_play_after_load():
                    return True
            except Exception:
                pass
        return False

    def _ensure_loading_glimmer_timer(self) -> None:
        if not self._loading_glimmer_active() or not self.isVisible():
            return
        self._glow_anim_timer.stop()
        if not self._loading_anim_timer.isActive():
            self._loading_start_time = time.monotonic()
            self._loading_idle_ticks = 0
            self._loading_anim_timer.start(_LOADING_ANIM_INTERVAL_MS)

    def _finish_loading_glimmer_if_inactive(self) -> None:
        """Stop glimmer and resume breathing when load + autoplay wait are both done."""
        if self._loading_glimmer_active():
            return
        self._loading_anim_timer.stop()
        if not self._playback_playing:
            self._glow = _GLOW_MIN if self._glow_enabled() else 0.0
        elif self._animation_mode() in ("breathing", "pulse") and self.isVisible():
            self._start_glow_animation()
        self.update()

    def set_playback_playing(self, playing):
        """When playing: breathing = animate, static = full glow. When paused: dim glow (or off)."""
        self._playback_playing = bool(playing)
        if self._loading_glimmer_active():
            self.update()
            return
        mode = self._animation_mode()
        if not self._playback_playing:
            self._glow_anim_timer.stop()
            self._glow = _GLOW_MIN if mode != "off" else 0.0
            self.update()
        elif mode == "static":
            self._glow_anim_timer.stop()
            self._glow = 1.0
            self.update()
        elif mode in ("breathing", "pulse") and self.isVisible() and not self._glow_anim_timer.isActive():
            self._start_glow_animation()

    def _smoothstep(self, x):
        """Smoothstep 0→1 with zero derivative at 0 and 1. x in [0,1]."""
        x = max(0.0, min(1.0, x))
        return x * x * (3.0 - 2.0 * x)

    def _cycle_to_glow(self, t):
        """Map t in [0,1] to glow in [_GLOW_MIN, 1.0]: smoothstep in, smoothstep out (no cut at ends)."""
        if t <= 0.5:
            u = t * 2.0
            cycle = self._smoothstep(u)
        else:
            u = (t - 0.5) * 2.0
            cycle = 1.0 - self._smoothstep(u)
        return _GLOW_MIN + (1.0 - _GLOW_MIN) * cycle

    def _pulse_cycle_sec(self):
        """Pulse cycle duration (sec). Uses same cycle setting as breathing for one speed control."""
        if not self._nano_ref:
            return _PULSE_CYCLE_NORMAL_SEC
        cycle = getattr(self._nano_ref, "nano_autohide_indicator_cycle_sec", None)
        if cycle is None and getattr(self._nano_ref, "parent_window", None):
            s = getattr(self._nano_ref.parent_window, "settings", {}) or {}
            cycle = s.get("nano_autohide_indicator_cycle_sec", None)
            if cycle is None:
                v = s.get("nano_autohide_indicator_breathing_speed", "normal")
                cycle = {"slow": 4.0, "normal": 3.0, "fast": 2.0}.get(v, 3.0)
        try:
            return max(0.4, min(4.0, float(cycle)))
        except Exception:
            return _PULSE_CYCLE_NORMAL_SEC

    def _pulse_to_glow(self, phase):
        """Map phase in [0,1) to glow in [_GLOW_MIN, 1.0] with a fast attack and slower decay."""
        phase = max(0.0, min(0.999999, float(phase)))
        a = _PULSE_ATTACK_FRAC
        if phase < a:
            u = phase / max(1e-6, a)
            v = self._smoothstep(u)
        else:
            u = (phase - a) / max(1e-6, (1.0 - a))
            # Exponential-ish decay: v=1 at u=0, v≈e^-k near end
            v = math.exp(-_PULSE_DECAY_K * u)
        return _GLOW_MIN + (1.0 - _GLOW_MIN) * v

    def _on_glow_tick(self):
        if not self._playback_playing or not self.isVisible():
            if not self.isVisible():
                self._glow_anim_timer.stop()
            return
        if self._animation_mode() == "pulse":
            if self._pulse_start_time <= 0.0:
                self._pulse_start_time = time.monotonic()
            cycle = max(0.18, float(self._pulse_cycle_sec()))
            elapsed = time.monotonic() - self._pulse_start_time
            phase = (elapsed % cycle) / cycle
            self._glow = self._pulse_to_glow(phase)
            self.update()
            return
        self._glow_anim_tick += 1
        if self._glow_anim_tick > _GLOW_ANIM_TICKS:
            self._glow_anim_tick = 1
            self._glow = self._cycle_to_glow(self._glow_anim_tick / float(_GLOW_ANIM_TICKS))
            self.update()
            return
        t = self._glow_anim_tick / float(_GLOW_ANIM_TICKS)
        self._glow = self._cycle_to_glow(t)
        self.update()

    def _loading_phase_from_time(self):
        """Phase 0..1 from elapsed time (triangle wave) so glimmer stays smooth when app is under load."""
        if self._loading_start_time <= 0:
            return 0.0
        elapsed = time.monotonic() - self._loading_start_time
        t = (elapsed % _LOADING_GLIMMER_CYCLE_SEC) / _LOADING_GLIMMER_CYCLE_SEC  # 0..1 over one cycle
        return 1.0 - 2.0 * abs(t - 0.5)  # 0 -> 1 -> 0

    def _no_autoplay_glimmer_tail_ms(self) -> int:
        """How long post-load glimmer runs when autoplay will not start (parent may override)."""
        win = self._parent_window()
        if win is not None and hasattr(win, "_sliver_post_load_glimmer_tail_ms"):
            try:
                return max(200, min(3000, int(win._sliver_post_load_glimmer_tail_ms())))
            except Exception:
                pass
        return _SLIVER_NO_AUTOPLAY_GLIMMER_TAIL_MS

    def _no_autoplay_glimmer_tail_ticks(self) -> int:
        return max(1, int(math.ceil(self._no_autoplay_glimmer_tail_ms() / float(_LOADING_ANIM_INTERVAL_MS))))

    def _on_loading_tick(self):
        """Timer drives repaints; glimmer position is time-based so it stays smooth under load."""
        if not self.isVisible():
            self._loading_anim_timer.stop()
            return
        if not self._loading_glimmer_active():
            self._loading_anim_timer.stop()
            if self._loading:
                self._loading = False
            self._loading_idle_ticks = 0
            self._finish_loading_glimmer_if_inactive()
            return
        # After load finishes without autoplay, stop glimmer once the autoplay-start window would have elapsed.
        if self._loading:
            win = self._parent_window()
            parent_still_loading = bool(win and getattr(win, "is_loading", False))
            if not parent_still_loading and not self._autoplay_pending_on_parent():
                will_autoplay = False
                if win is not None and hasattr(win, "_overlay_autoplay_will_play_after_load"):
                    try:
                        will_autoplay = bool(win._overlay_autoplay_will_play_after_load())
                    except Exception:
                        pass
                if not will_autoplay:
                    self._loading_idle_ticks += 1
                    if self._loading_idle_ticks >= self._no_autoplay_glimmer_tail_ticks():
                        self._loading = False
                        self._loading_idle_ticks = 0
                        self._finish_loading_glimmer_if_inactive()
                        return
                else:
                    self._loading_idle_ticks = 0
            else:
                self._loading_idle_ticks = 0
        else:
            self._loading_idle_ticks = 0
        self.update()

    def set_loading(self, loading):
        """Show/hide loading glimmer (bouncing side-to-side) when URL is loading."""
        self._loading = bool(loading)
        if self._loading:
            self._loading_idle_ticks = 0
        if not self._loading:
            if not self._loading_glimmer_active():
                self._finish_loading_glimmer_if_inactive()
            else:
                self._ensure_loading_glimmer_timer()
                self.update()
            return
        if not self.isVisible() or not self._glow_enabled():
            return
        self._ensure_loading_glimmer_timer()
        self.update()

    def sync_autoplay_pending_glimmer(self) -> None:
        """Keep glimmer running through post-load autoplay (same window as play-button spinner)."""
        if self._loading_glimmer_active():
            self._ensure_loading_glimmer_timer()
            self.update()
        else:
            self._finish_loading_glimmer_if_inactive()

    def _on_event_decay(self):
        """Decay the one-shot event flash; stop timer when done (lightweight, no timers when idle)."""
        if not self.isVisible():
            self._event_decay_timer.stop()
            return
        self._event_glow *= 0.82
        if self._event_glow < 0.05:
            self._event_glow = 0.0
            self._event_decay_timer.stop()
        self.update()

    def trigger_event_flash(self, strength=1.0):
        """Trigger a short flash on the sliver (e.g. play/pause, next/prev track/album). Lightweight: one float, timer only while decaying."""
        if not self.isVisible():
            return
        self._event_glow = max(self._event_glow, min(1.0, strength))
        if not self._event_decay_timer.isActive():
            self._event_decay_timer.start(45)
        self.update()

    def show_sliver(self, force_ignition=False):
        """Show edge sliver. Full-width mode: lightsaber ignition when first shown or when force_ignition=True."""
        if getattr(self, "_ignition_extinguish", False):
            try:
                self._ignition_timer.stop()
            except Exception:
                pass
            self._ignition_extinguish = False
            self._ignition_progress = 1.0
        was_hidden = not self.isVisible()
        self.show()
        if self._is_screen_width_sliver():
            if force_ignition or was_hidden:
                self._start_ignition_animation()
        else:
            self._ignition_progress = 1.0
        # Full-width edge indicator: stack nano above the sliver (sliver has StaysOnTop; raise nano after show).
        nr = self._nano_ref
        if nr is not None and hasattr(nr, "_autohide_keep_full_width_sliver_visible"):
            try:
                if nr._autohide_keep_full_width_sliver_visible():
                    nr.raise_()
                else:
                    self.raise_()
            except Exception:
                self.raise_()
        else:
            self.raise_()
        mode = self._animation_mode()
        if self._loading_glimmer_active():
            self._ensure_loading_glimmer_timer()
            self.update()
        elif not self._playback_playing:
            self._glow = _GLOW_MIN if mode != "off" else 0.0
            self.update()
        elif mode == "static":
            self._glow = 1.0
            self.update()
        elif mode in ("breathing", "pulse") and not self._glow_anim_timer.isActive():
            self._start_glow_animation()

    def hide_sliver(self, immediate=False):
        """Hide the sliver. Full-screen-width mode plays reverse ignition unless immediate (e.g. app close)."""
        if immediate:
            self._finish_hide_sliver_impl()
            return
        if not self.isVisible():
            try:
                self._ignition_timer.stop()
            except Exception:
                pass
            self._ignition_extinguish = False
            self._ignition_progress = 1.0
            return
        if self._ignition_extinguish:
            return
        if self._is_screen_width_sliver():
            self._start_extinguish_animation()
            return
        self._finish_hide_sliver_impl()

    def set_animation_mode(self, mode):
        """Set effect from menu: 'off' | 'breathing' | 'static' | 'pulse'. Only active while music is playing."""
        if mode == "off":
            self._glow_anim_timer.stop()
            self._glow = 0.0
            self.update()
        elif self._playback_playing and self.isVisible():
            if mode == "static":
                self._glow_anim_timer.stop()
                self._glow = 1.0
                self.update()
            elif mode in ("breathing", "pulse"):
                # Restart so we pick up new speed from _glow_anim_interval_ms() (e.g. from preview)
                self._glow_anim_timer.stop()
                self._start_glow_animation()
        else:
            self._glow = _GLOW_MIN if mode != "off" else 0.0
            self.update()


class _NanoGradientPanel(QWidget):
    """Opaque fill matching NanoPlayerWindow paintEvent gradient (same line in window space).
    Optional outline_edges: draw vertical 1px frame lines in paint — QSS borders are often invisible here because
    we fill the full rect before the style paints (track_info_container uses right edge only)."""

    def __init__(self, nano_window, corner_radius=2.0, parent=None, outline_edges=None):
        super().__init__(parent)
        self._nano = nano_window
        self._corner_radius = float(corner_radius)
        self._outline_edges = frozenset(outline_edges) if outline_edges else frozenset()
        self.setAutoFillBackground(False)

    def paintEvent(self, event):
        nano = self._nano
        if not nano:
            super().paintEvent(event)
            return
        try:
            if int(getattr(nano, "_nano_corner_radius", 0) or 0) <= 0:
                super().paintEvent(event)
                return
        except Exception:
            super().paintEvent(event)
            return
        r = self.rect()
        if r.width() < 1 or r.height() < 1:
            super().paintEvent(event)
            return
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        path = QPainterPath()
        rr = min(self._corner_radius, float(r.width()) / 2.0, float(r.height()) / 2.0)
        path.addRoundedRect(QRectF(r), rr, rr)
        if nano._nano_chrome_shaded():
            grad = nano._nano_gradient_vertical_in_widget(self)
            painter.fillPath(path, QBrush(grad))
        else:
            bg = getattr(nano, "_nano_frame_bg", None) or "#2b2b2b"
            painter.fillPath(path, QColor(bg))
        edges = getattr(self, "_outline_edges", None) or frozenset()
        if edges:
            outline_hex = getattr(nano, "_nano_frame_outline", None)
            if not outline_hex:
                bg = getattr(nano, "_nano_frame_bg", None) or "#2b2b2b"
                outline_hex = _darken_hex(bg, 0.12) if _hex_luminance(bg) > 0.5 else _lighten_hex(bg, 0.22)
            try:
                oc = QColor(outline_hex)
            except Exception:
                oc = QColor(160, 160, 160)
            painter.setPen(QPen(oc, 1))
            painter.setBrush(Qt.BrushStyle.NoBrush)
            wf = float(r.width())
            hf = float(r.height())
            if "left" in edges:
                painter.drawLine(QLineF(0.5, 0.0, 0.5, hf))
            if "right" in edges:
                painter.drawLine(QLineF(wf - 0.5, 0.0, wf - 0.5, hf))
        painter.end()
        super().paintEvent(event)


class _NanoPlaybackProgressSlider(QSlider):
    """``sliderReleased`` only fires for mouse; keyboard moves must seek explicitly."""

    def __init__(self, nano_window):
        super().__init__(Qt.Orientation.Horizontal, nano_window)
        self._nano = nano_window

    def paintEvent(self, event):
        """Draw groove/handle/focus ring via the (static) stylesheet, then paint the played fill
        ourselves - same cheap-repaint approach as the regular player's slider, so the animated
        effect costs a rounded-rect fill per frame instead of a CSS reparse + repolish (setStyleSheet
        was previously re-applied ~30x/sec). The stylesheet leaves the sub-page transparent."""
        super().paintEvent(event)
        nano = self._nano
        spec = None
        if nano is not None and hasattr(nano, "_progress_fill_paint_spec"):
            try:
                spec = nano._progress_fill_paint_spec()
            except Exception:
                spec = None
        if not spec:
            return
        opt = QStyleOptionSlider()
        self.initStyleOption(opt)
        groove = self.style().subControlRect(
            QStyle.ComplexControl.CC_Slider, opt, QStyle.SubControl.SC_SliderGroove, self
        )
        handle = self.style().subControlRect(
            QStyle.ComplexControl.CC_Slider, opt, QStyle.SubControl.SC_SliderHandle, self
        )
        if groove.isEmpty():
            return
        fill_right = handle.center().x()
        fill_w = fill_right - groove.left()
        if fill_w <= 0:
            return
        fill_rect = QRect(groove.left(), groove.top(), fill_w, groove.height())
        accent_hex = spec.get("accent_hex") or "#4a90e2"
        mode = spec.get("mode") or "off"
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.setPen(Qt.PenStyle.NoPen)
        if mode in ("gradient", "pulse_gradient"):
            c = QColor(accent_hex)
            r, g, b = c.red(), c.green(), c.blue()
            pulse = 0.5 + 0.5 * math.sin(float(spec.get("phase", 0.0)))
            pulse_boost = 0.18 * pulse if (mode == "pulse_gradient" and spec.get("is_playing")) else 0.0
            trail = QColor(r, g, b)
            trail.setAlphaF(max(0.0, min(1.0, 0.34 + pulse_boost)))
            mid = QColor(r, g, b)
            mid.setAlphaF(max(0.0, min(1.0, 0.68 + pulse_boost)))
            grad = QLinearGradient(float(fill_rect.left()), 0.0, float(fill_rect.right()), 0.0)
            grad.setColorAt(0.0, trail)
            grad.setColorAt(0.58, mid)
            grad.setColorAt(0.72, QColor(accent_hex))
            grad.setColorAt(1.0, QColor(accent_hex))
            painter.setBrush(QBrush(grad))
        else:
            painter.setBrush(QColor(spec.get("fill_hex") or accent_hex))
        painter.drawRoundedRect(fill_rect, 2, 2)
        if self.underMouse() or self.isSliderDown():
            d = float(max(7, min(11, self.height() - 2)))
            cy = groove.center().y() + 0.5
            kx = max(d / 2.0 + 0.5, min(self.width() - d / 2.0 - 0.5, float(fill_right)))
            knob = QRectF(kx - d / 2.0, cy - d / 2.0, d, d)
            painter.setBrush(QColor(0, 0, 0, 60))
            painter.drawEllipse(knob.translated(0, 1))
            painter.setBrush(QColor(accent_hex).lighter(115))
            painter.drawEllipse(knob)
        painter.end()

    def enterEvent(self, event):
        super().enterEvent(event)
        self.update()

    def leaveEvent(self, event):
        super().leaveEvent(event)
        self.update()

    def keyPressEvent(self, event):
        prev = self.value()
        super().keyPressEvent(event)
        if self.value() == prev:
            return
        nano = self._nano
        if nano is not None and hasattr(nano, "_seek_nano_progress_bar_from_slider"):
            nano._seek_nano_progress_bar_from_slider()


class NanoPlayerWindow(QDialog):
    """Super compact nano player top-level window (shown when the user enters nano mode)."""
    
    def __init__(self, parent_window):
        super().__init__(None)  # No parent - separate top-level window
        self.parent_window = parent_window
        
        # Flag to track if one-time resize trick has been done
        self._one_time_resize_done = False
        
        # Window setup
        try:
            tw = (parent_window.windowTitle() or "").strip()
        except Exception:
            tw = ""
        self.setWindowTitle(tw if tw else APP_DISPLAY_NAME)
        self.setModal(False)
        self.setMinimumSize(580, 50)  # Keep window controls from losing right padding when narrowed
        self.setMaximumSize(16777215, 100)  # Maximum height ~100px (controls + progress bar)
        
        # Frameless nano window
        flags = Qt.WindowType.FramelessWindowHint | Qt.WindowType.Window
        # Always-on-top will be controlled by pin button (independent of main window)
        self.nano_always_on_top = parent_window.settings.get("nano_always_on_top", True)  # Default to enabled
        if self.nano_always_on_top:
            flags |= Qt.WindowType.WindowStaysOnTopHint
        self.setWindowFlags(flags)
        # Keep top-level background transparent so rounded mask corners render cleanly.
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setAutoFillBackground(False)
        self._nano_corner_radius = 6
        # Accept focus so we can move activation here instead of the first tab child (image viewer).
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setAttribute(Qt.WidgetAttribute.WA_AlwaysShowToolTips, True)

        # Set window icon if available
        if hasattr(parent_window, 'app_icon') and parent_window.app_icon:
            self.setWindowIcon(parent_window.app_icon)
        
        # Load saved position and size (default width 564px to fit controls + album/track buttons)
        NANO_DEFAULT_WIDTH = 564
        NANO_DEFAULT_HEIGHT = 50
        saved_pos = parent_window.settings.get("nano_player_position", None)
        saved_size = parent_window.settings.get("nano_player_size", f"{NANO_DEFAULT_WIDTH}x{NANO_DEFAULT_HEIGHT}")
        
        if saved_pos and isinstance(saved_pos, (list, tuple)) and len(saved_pos) == 2:
            # Validate position is on a valid screen (multi-monitor support)
            saved_pos_point = QPoint(saved_pos[0], saved_pos[1])
            screen = QApplication.screenAt(saved_pos_point)
            if screen:
                # Position is on a valid screen, use it
                self.move(saved_pos_point)
            else:
                # Position is off-screen (e.g. was at top with y=-1 from dock flush); find closest screen and clamp to it so we preserve "top of screen" instead of centering
                screens = QApplication.screens()
                target_screen = None
                min_distance = float('inf')
                
                for s in screens:
                    screen_geom = s.geometry()
                    # Calculate distance from saved position to screen center
                    screen_center = screen_geom.center()
                    distance = ((saved_pos_point.x() - screen_center.x()) ** 2 + 
                               (saved_pos_point.y() - screen_center.y()) ** 2) ** 0.5
                    if distance < min_distance:
                        min_distance = distance
                        target_screen = s
                
                if not target_screen:
                    target_screen = QApplication.primaryScreen()
                
                target_geometry = target_screen.availableGeometry()
                # Clamp saved position to screen so "top of screen" (e.g. y=-1) restores to top instead of center
                clamp_x = max(target_geometry.left(), min(saved_pos_point.x(), target_geometry.right() - NANO_DEFAULT_WIDTH))
                clamp_y = max(target_geometry.top(), min(saved_pos_point.y(), target_geometry.bottom() - NANO_DEFAULT_HEIGHT))
                self.move(clamp_x, clamp_y)
        else:
            # Center on screen if no saved position
            screen = QApplication.primaryScreen()
            if screen:
                screen_geometry = screen.availableGeometry()
                self.move(
                    (screen_geometry.width() - NANO_DEFAULT_WIDTH) // 2,
                    (screen_geometry.height() - NANO_DEFAULT_HEIGHT) // 2
                )
        
        # Parse saved size
        try:
            if 'x' in saved_size:
                size_parts = saved_size.split('x')
                if len(size_parts) == 2:
                    width = int(size_parts[0])
                    height = int(size_parts[1])
                    if width >= 580 and height >= 50:
                        self.resize(width, height)
                    else:
                        self.resize(NANO_DEFAULT_WIDTH, NANO_DEFAULT_HEIGHT)
                else:
                    self.resize(NANO_DEFAULT_WIDTH, NANO_DEFAULT_HEIGHT)
            else:
                self.resize(NANO_DEFAULT_WIDTH, NANO_DEFAULT_HEIGHT)
        except Exception:
            self.resize(NANO_DEFAULT_WIDTH, NANO_DEFAULT_HEIGHT)
        
        # Initialize resize-related attributes BEFORE setup_ui to ensure they exist
        # State for "Loading..." placeholder on album/track buttons while metadata is loading
        self._album_track_buttons_loading = False
        self._nano_album_preview_from_playlist = False
        self._nav_prefetch_album_label_active = False
        self._nav_prefetch_track_label_active = False
        # Track drag state
        self._drag_position = None
        
        # Track resize state ('left', 'right', or None)
        self._resize_edge = None
        self._resize_start_pos = None
        self._resize_start_geometry = None
        
        # Resize edge detection threshold (pixels from edge) - initialize early
        self._resize_threshold = 5
        
        # Window snapping and docking
        self._snap_threshold = 20  # Same as main window
        self._docked_edge = None  # 'top', 'bottom', or None
        self._docked_y_position = None  # Y position when docked
        self._dock_flush_offset = 1  # Nudge 1px so nano is flush with screen/taskbar (no visible gap from border)
        
        # Autohide when docked
        self.nano_autohide_when_docked = parent_window.settings.get("nano_autohide_when_docked", False)
        # Autohide sensitivity (pixels from edge); default 10px, clamped to [5, 200] when applied
        self.nano_autohide_sensitivity = parent_window.settings.get("nano_autohide_sensitivity", 10)
        # Minimum 5px (slider + Settings UI)
        self.nano_autohide_sensitivity = max(5, self.nano_autohide_sensitivity)
        self._autohide_timer = QTimer(self)
        self._autohide_timer.timeout.connect(self._check_autohide)
        self._autohide_timer.setInterval(100)  # Check every 100ms
        # Delay before hiding when mouse leaves (seconds); 0 = hide immediately
        self.nano_autohide_delay_seconds = parent_window.settings.get("nano_autohide_delay_seconds", 1.0)
        self.nano_autohide_delay_seconds = max(0.0, min(10.0, float(self.nano_autohide_delay_seconds)))
        self.nano_autohide_indicator = parent_window.settings.get("nano_autohide_indicator", True)
        # Indicator thickness (px): 1–10
        _h = parent_window.settings.get("nano_autohide_indicator_height", _AUTOHIDE_SLIVER_HEIGHT_DEFAULT)
        self.nano_autohide_indicator_height = max(1, min(10, int(_h))) if _h is not None else _AUTOHIDE_SLIVER_HEIGHT_DEFAULT
        _width_mode = str(parent_window.settings.get("nano_autohide_indicator_width_mode", "player") or "player").strip().lower()
        self.nano_autohide_indicator_width_mode = _width_mode if _width_mode in ("player", "screen") else "player"
        # Glow effect: "off" | "breathing" | "static" | "pulse" (only while music is playing). Backward compat: "on" -> "breathing"
        _breath = parent_window.settings.get("nano_autohide_indicator_breathing", "breathing")
        if _breath in (False, "off"):
            self.nano_autohide_indicator_breathing = "off"
        elif _breath in ("static",):
            self.nano_autohide_indicator_breathing = "static"
        elif _breath in ("pulse", "pulsing", "beat", "beat_flash"):
            self.nano_autohide_indicator_breathing = "pulse"
        elif _breath in (True, "on", "breathing", "constant", "regular", "delayed"):
            self.nano_autohide_indicator_breathing = "breathing"
        else:
            self.nano_autohide_indicator_breathing = "breathing"
        # Backward-compat enum speed (used only as fallback when cycle seconds key is missing).
        _speed = parent_window.settings.get("nano_autohide_indicator_breathing_speed", "fast")
        self.nano_autohide_indicator_breathing_speed = _speed if _speed in ("slow", "normal", "fast") else "fast"
        _cycle = parent_window.settings.get("nano_autohide_indicator_cycle_sec", None)
        if _cycle is None:
            _cycle = {"slow": 4.0, "normal": 3.0, "fast": 2.0}.get(self.nano_autohide_indicator_breathing_speed, 1.0)
        try:
            self.nano_autohide_indicator_cycle_sec = max(0.4, min(4.0, float(_cycle)))
        except Exception:
            self.nano_autohide_indicator_cycle_sec = 1.0
        self.nano_autohide_transition = _normalize_nano_autohide_transition(
            parent_window.settings.get("nano_autohide_transition", "fade")
        )
        self._autohide_hide_timer = QTimer(self)
        self._autohide_hide_timer.setSingleShot(True)
        self._autohide_hide_timer.timeout.connect(self._do_autohide_hide)
        self._autohide_hide_pending = False  # True while a delayed hide is scheduled (so we don't reschedule every 100ms)
        self._is_autohidden = False
        self._context_menu = None  # Track context menu to prevent autohide when open
        self._autohide_cooldown = False  # Prevent autohide from triggering immediately after window is shown
        self._autohide_reveal_grace_until = 0.0  # Don't hide until this time (monotonic) after revealing (lets user reach nano)
        self._AUTOHIDE_REVEAL_GRACE_SECS = 1.0  # Seconds to keep nano visible after reveal before allowing hide
        # After toggling autohide ON, block _schedule_autohide_hide so it doesn't race _initial_autohide (same ~500ms delay).
        self._autohide_enable_grace_until = 0.0
        # One reusable single-shot for delayed _initial_autohide (replaces per-toggle QTimer.singleShot allocations).
        self._autohide_enable_initial_timer = QTimer(self)
        self._autohide_enable_initial_timer.setSingleShot(True)
        self._autohide_enable_initial_timer.timeout.connect(self._on_autohide_enable_initial_timer)
        self._autohide_enable_initial_timer_source = ""
        # Full-width sliver: replay lightsaber ignition on next show_sliver (enter nano / redock); cleared in _update_autohide_hover_area.
        self._force_full_width_sliver_ignition = False
        # Coalesce deferred hover updates (replaces multiple QTimer.singleShot(0, _update_autohide_hover_area)).
        self._autohide_hover_defer_timer = QTimer(self)
        self._autohide_hover_defer_timer.setSingleShot(True)
        self._autohide_hover_defer_timer.timeout.connect(self._update_autohide_hover_area)
        # showEvent: 2s autohide cooldown (replaces per-show singleShot).
        self._autohide_cooldown_timer = QTimer(self)
        self._autohide_cooldown_timer.setSingleShot(True)
        self._autohide_cooldown_timer.timeout.connect(self._clear_autohide_cooldown)
        # showEvent: delayed dock-to-edge probe (replaces singleShot(100, ...)).
        self._dock_check_timer = QTimer(self)
        self._dock_check_timer.setSingleShot(True)
        self._dock_check_timer.timeout.connect(self._check_nano_dock_on_startup)
        # Track OS minimize so autohide hover/sliver can hide/restore with the nano taskbar icon.
        self._nano_last_window_minimized = False
        # resizeEvent: debounce layout batch (replaces singleShot(25, ...) per resize).
        self._nano_resize_batch_timer = QTimer(self)
        self._nano_resize_batch_timer.setSingleShot(True)
        self._nano_resize_batch_timer.timeout.connect(self._run_nano_resize_batch)
        # showEvent phased layout (replaces five QTimer.singleShot calls per show).
        self._nano_show_timer_0 = QTimer(self)
        self._nano_show_timer_0.setSingleShot(True)
        self._nano_show_timer_0.timeout.connect(self._nano_show_phase_0_begin)
        self._nano_show_timer_50 = QTimer(self)
        self._nano_show_timer_50.setSingleShot(True)
        self._nano_show_timer_50.timeout.connect(self._nano_show_phase_50)
        self._nano_show_timer_100 = QTimer(self)
        self._nano_show_timer_100.setSingleShot(True)
        self._nano_show_timer_100.timeout.connect(self._nano_show_phase_100_one_time_resize)
        self._nano_show_timer_200 = QTimer(self)
        self._nano_show_timer_200.setSingleShot(True)
        self._nano_show_timer_200.timeout.connect(self._nano_show_phase_200)
        self._nano_show_timer_500 = QTimer(self)
        self._nano_show_timer_500.setSingleShot(True)
        self._nano_show_timer_500.timeout.connect(self._nano_show_phase_500)
        # JS metadata callback: one deferred pass for album/track/button layout (was 3× singleShot(0)).
        self._nano_metadata_defer_timer = QTimer(self)
        self._nano_metadata_defer_timer.setSingleShot(True)
        self._nano_metadata_defer_timer.timeout.connect(self._apply_deferred_nano_metadata_layout)
        self._nano_menu_open = False  # Album or track menu open (for click-to-close)
        self._nano_album_menu_restore_focus_after_close = False
        self._nano_track_menu_restore_focus_after_close = False
        self._nano_playlist_was_visible_before_autohide = False  # When docked, restore playlist when nano reveals
        self._autohide_playlist_saved_rect = None  # QRect (global) of playlist when we hid it (for extended hover area)
        self._autohide_pos_anim = None  # QPropertyAnimation for slide in/out when docked autohide is enabled
        # Optional progress-bar effect (shared with regular/image-viewer settings).
        self._progress_effect_mode = "off"
        self._progress_effect_phase = 0.0
        self._progress_effect_is_playing = False
        self._progress_effect_cycle_sec = 2.4
        self._progress_effect_last_stylesheet = ""
        self._progress_effect_last_tick = time.perf_counter()
        self._progress_effect_timer = QTimer(self)
        self._progress_effect_timer.setInterval(33)
        self._progress_effect_timer.setTimerType(Qt.TimerType.PreciseTimer)
        self._progress_effect_timer.timeout.connect(self._on_progress_effect_tick)
        
        # Create transparent hover area widget for hotspot (similar to archived address bar implementation)
        # Create as a top-level window that stays on top and is frameless
        # Use Tool window type so it doesn't appear in taskbar but can receive mouse events
        self._autohide_hover_area = QWidget()
        self._autohide_hover_area.setWindowFlags(
            Qt.WindowType.FramelessWindowHint | 
            Qt.WindowType.WindowStaysOnTopHint |
            Qt.WindowType.Tool  # Tool windows don't appear in taskbar but can receive events
        )
        self._autohide_hover_area.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self._autohide_hover_area.setStyleSheet("background-color: transparent;")
        self._autohide_hover_area.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, False)
        self._autohide_hover_area.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, True)  # Don't steal focus
        self._autohide_hover_area.hide()  # Hidden by default
        
        # Mouse enter/leave events for hover area
        def hover_area_enter(event):
            if self.isMinimized():
                return
            ha = getattr(self, "_autohide_hover_area", None)
            logger.debug(
                "[nano autohide] hover_area_enter: autohide_on=%s docked=%s is_autohidden=%s "
                "hover_vis=%s nano_vis=%s win_opacity=%.3f",
                self.nano_autohide_when_docked,
                self._docked_edge,
                self._is_autohidden,
                ha.isVisible() if ha else None,
                self.isVisible(),
                float(self.windowOpacity()) if self.isVisible() else -1.0,
            )
            if self.nano_autohide_when_docked and self._docked_edge and self._is_autohidden:
                logger.debug("[nano autohide] hover_area_enter -> _run_autohide_reveal()")
                self._run_autohide_reveal()
            elif self.nano_autohide_when_docked and self._docked_edge and self._autohide_reveal_should_failsafe():
                logger.info("[nano autohide] hover_area_enter -> _recover_stuck_autohide_reveal()")
                self._recover_stuck_autohide_reveal()
            else:
                logger.debug(
                    "[nano autohide] hover_area_enter -> reveal skipped (need autohide+docked+is_autohidden)"
                )
        
        def hover_area_leave(event):
            if self.isMinimized():
                return
            if self.nano_autohide_when_docked and self._docked_edge and not self._is_autohidden:
                # Small delay before hiding to prevent flicker
                # Reuse a single timer so repeated leave/enter doesn't create many native timers on Windows.
                if not getattr(self, "_autohide_leave_check_timer", None):
                    self._autohide_leave_check_timer = QTimer(self)
                    self._autohide_leave_check_timer.setSingleShot(True)
                    self._autohide_leave_check_timer.timeout.connect(self._check_autohide_after_leave)
                self._autohide_leave_check_timer.stop()
                self._autohide_leave_check_timer.start(150)
        
        self._autohide_hover_area.enterEvent = hover_area_enter
        self._autohide_hover_area.leaveEvent = hover_area_leave
        
        # Autohide indicator sliver: created lazily when first needed (docked + indicator) to avoid extra window/timer handles at startup
        self._autohide_sliver = None
        
        # Initialize resize edge widgets to None (will be created after UI setup)
        self._left_resize_edge = None
        self._right_resize_edge = None
        
        # Initialize track info for info icon
        self._current_track_info = None
        self._current_track_title = None  # Playing track title (Track Info popup header)
        # Initialize album info for info icon
        self._current_album_info = None
        self._current_album_header = {}
        self._current_supported_by_html = None  # "Supported by" section for Album Info second tab
        
        # Setup UI
        self.setup_ui()
        self._sync_progress_effect_from_settings(force_refresh=True)
        
        # Install event filter for window snapping and drag handling
        self.installEventFilter(self)
        
        # Create invisible resize edge widgets (left and right) - must be after UI setup and _resize_threshold is set
        self._create_resize_edges()
        
        # Enable drag-and-drop on the window
        self.setAcceptDrops(True)
        
        # Track if dragging over album button for visual feedback
        self._dragging_over_album_btn = False
        
        # Enable drag-and-drop on album button and install event filter
        if hasattr(self, 'album_menu_btn'):
            self.album_menu_btn.setAcceptDrops(True)
            self.album_menu_btn.installEventFilter(self)
        
        # TODO: Add all controls, menus, progress bar, etc.
    
    def get_palette(self):
        """Return main window theme palette so nano and its popups (e.g. TrackInfoPopup) are theme-aware."""
        if getattr(self, 'parent_window', None) and hasattr(self.parent_window, 'get_palette'):
            try:
                p = self.parent_window.get_palette()
                if p and isinstance(p, dict):
                    return p
            except Exception:
                pass
        return dict(DARK_THEME) if DARK_THEME else {}
    
    def setup_ui(self):
        """Setup the nano player UI."""
        # Main horizontal layout: cover art on left, controls/progress on right
        main_layout = QHBoxLayout(self)
        main_layout.setContentsMargins(0, 0, 0, 0)
        main_layout.setSpacing(0)
        
        # Cover art display (left side, spans both rows)
        self.cover_art_label = QLabel()
        self.cover_art_label.setFixedWidth(50)  # Fixed width, height will match window height
        self.cover_art_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        # Set size policy to Fixed to prevent layout from recalculating it during resize
        self.cover_art_label.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
        # Outer frame is drawn in NanoPlayerWindow.paintEvent but sits under opaque children; draw left/top/bottom
        # on the cover so the border continues around the art (same outline rule as apply_theme_styles / _nano_frame_outline).
        _nano_def_frame_bg = "#2b2b2b"
        _nano_def_cover_outline = (
            _darken_hex(_nano_def_frame_bg, 0.12)
            if _hex_luminance(_nano_def_frame_bg) > 0.5
            else _lighten_hex(_nano_def_frame_bg, 0.22)
        )
        self.cover_art_label.setStyleSheet(f"""
            QLabel {{
                background-color: #1a1a1a;
                border-left: 1px solid {_nano_def_cover_outline};
                border-top: 1px solid {_nano_def_cover_outline};
                border-bottom: 1px solid {_nano_def_cover_outline};
                border-right: none;
            }}
        """)
        # Do not use setScaledContents: the label is tall (full nano height) while art is ~square; Qt would
        # upscale the 50×50 pixmap to fill the strip and blur. We scale once in _nano_scaled_cover_pixmap.
        self.cover_art_label.setScaledContents(False)
        # Install event filter to allow dragging from cover art
        self.cover_art_label.installEventFilter(self)
        
        # Container for cover label (image viewer lives in window chrome, like main window title bar).
        class _CoverArtContainer(QWidget):
            IDLE_OPACITY = 0.0  # cover not hovered: buttons hidden
            COVER_HOVER_IDLE_OPACITY = 0.50  # match regular/mini/micro cover_image_source_btn idle
            HOVER_OPACITY = 1.0  # button hovered or keyboard focus ring
            _KEYBOARD_FOCUS_REASONS = (
                Qt.FocusReason.TabFocusReason,
                Qt.FocusReason.BacktabFocusReason,
                Qt.FocusReason.ShortcutFocusReason,
            )

            def __init__(self, cover_label, parent=None):
                super().__init__(parent)
                self._cover_label = cover_label
                self._cover_label.setParent(self)
                self._overlay_buttons = []  # list of {btn, effect, corner: "left"|"right"}

            def add_overlay_button(self, btn, corner="left"):
                corner = "right" if str(corner).lower() == "right" else "left"
                btn.setParent(self)
                btn.raise_()
                effect = QGraphicsOpacityEffect(btn)
                effect.setOpacity(self.IDLE_OPACITY)
                btn.setGraphicsEffect(effect)
                btn.installEventFilter(self)
                self._overlay_buttons.append({"btn": btn, "effect": effect, "corner": corner})
                self._position_overlay_buttons()

            def _overlay_entry_for(self, obj):
                for entry in self._overlay_buttons:
                    if entry.get("btn") is obj:
                        return entry
                return None

            def _overlay_button_emphasized(self, btn):
                """Full opacity when mouse or Tab/Backtab ring is on this button (matches regular cover/artist btn)."""
                try:
                    if btn.underMouse() or btn.property("keyboardFocus") is True:
                        return True
                except RuntimeError:
                    pass
                return False

            def _effective_opacity_for_button(self, btn):
                if self._overlay_button_emphasized(btn):
                    return self.HOVER_OPACITY
                if self.underMouse():
                    return self.COVER_HOVER_IDLE_OPACITY
                return self.IDLE_OPACITY

            def _refresh_overlay_opacities(self):
                for entry in self._overlay_buttons:
                    btn = entry.get("btn")
                    eff = entry.get("effect")
                    if btn and eff:
                        try:
                            eff.setOpacity(self._effective_opacity_for_button(btn))
                        except RuntimeError:
                            pass

            def eventFilter(self, obj, event):
                entry = self._overlay_entry_for(obj)
                if entry:
                    try:
                        et = event.type()
                        if et in (
                            QEvent.Type.Enter,
                            QEvent.Type.Leave,
                            QEvent.Type.FocusIn,
                            QEvent.Type.FocusOut,
                        ):
                            self._refresh_overlay_opacities()
                    except RuntimeError:
                        pass
                return False

            def enterEvent(self, event):
                super().enterEvent(event)
                self._refresh_overlay_opacities()

            def leaveEvent(self, event):
                super().leaveEvent(event)
                self._refresh_overlay_opacities()

            def _position_overlay_buttons(self):
                bw, bh = 22, 22
                margin = 2
                w = max(bw, self.width())
                for entry in self._overlay_buttons:
                    btn = entry.get("btn")
                    if not btn:
                        continue
                    if entry.get("corner") == "right":
                        btn.setGeometry(w - margin - bw, margin, bw, bh)
                    else:
                        btn.setGeometry(margin, margin, bw, bh)
                    btn.raise_()

            def resizeEvent(self, event):
                super().resizeEvent(event)
                r = self.rect()
                self._cover_label.setGeometry(r)
                self._position_overlay_buttons()
        
        self._cover_art_container = _CoverArtContainer(self.cover_art_label, self)
        self._cover_art_container.setFixedWidth(50)
        self._cover_art_container.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Expanding)
        
        # Cover overlay buttons (hidden until cover hover): artist/cover toggle (left), album info (right).
        _def_bg = "#2b2b2b"
        _def_icon = "#e0e0e0"
        _def_outline = _darken_hex(_def_bg, 0.12) if _hex_luminance(_def_bg) > 0.5 else _lighten_hex(_def_bg, 0.22)
        _def_accent = "#4a90e2"
        _nano_cover_overlay_btn_ss = (
            f"QPushButton {{ background-color: {_def_bg}; color: {_def_icon}; "
            f"border: 1px solid {_def_outline}; border-radius: 11px; font-size: 12px; padding: 0px; }}"
            f" QPushButton:hover {{ background-color: {_def_bg}; border-color: {_def_accent}; color: {_def_accent}; }}"
        )
        self.nano_cover_image_source_btn = QPushButton()
        self.nano_cover_image_source_btn.setObjectName("nanoCoverImageSourceBtn")
        self.nano_cover_image_source_btn.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.nano_cover_image_source_btn.setFixedSize(22, 22)
        self.nano_cover_image_source_btn.setToolTip("Show Artist Photo")
        self.nano_cover_image_source_btn.setStyleSheet(_nano_cover_overlay_btn_ss)
        if HAS_QT_AWESOME:
            img_icon = (
                get_icon("fa6s.image", color=_def_icon)
                or get_icon("fa5.image", color=_def_icon)
                or get_icon("image", color=_def_icon)
            )
            if img_icon:
                self.nano_cover_image_source_btn.setIcon(img_icon)
                self.nano_cover_image_source_btn.setIconSize(QSize(14, 14))
            else:
                self.nano_cover_image_source_btn.setText("🖼")
        else:
            self.nano_cover_image_source_btn.setText("🖼")
        self.nano_cover_image_source_btn.clicked.connect(self._on_nano_cover_image_source_clicked)

        self.nano_cover_info_btn = QPushButton()
        self.nano_cover_info_btn.setObjectName("nanoCoverInfoBtn")
        self.nano_cover_info_btn.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.nano_cover_info_btn.setFixedSize(22, 22)
        self.nano_cover_info_btn.setToolTip("Album Info")  # "Artist Info" when cover shows artist photo
        self.nano_cover_info_btn.setStyleSheet(_nano_cover_overlay_btn_ss)
        if HAS_QT_AWESOME:
            ci_icon = (
                get_icon("fa5r.info-circle", color=_def_icon)
                or get_icon("fa5.info-circle", color=_def_icon)
                or get_icon("info-circle", color=_def_icon)
            )
            if ci_icon:
                self.nano_cover_info_btn.setIcon(ci_icon)
                self.nano_cover_info_btn.setIconSize(QSize(14, 14))
            else:
                self.nano_cover_info_btn.setText("ℹ")
        else:
            self.nano_cover_info_btn.setText("ℹ")
        self.nano_cover_info_btn.clicked.connect(self._on_nano_cover_info_clicked)
        self._cover_art_container.add_overlay_button(self.nano_cover_image_source_btn, corner="left")
        self._cover_art_container.add_overlay_button(self.nano_cover_info_btn, corner="right")
        main_layout.addWidget(self._cover_art_container)
        
        # Create loading animation widget for cover art area
        self.cover_art_loading_widget = CoverArtLoadingWidget(self.cover_art_label)
        self.cover_art_loading_widget.hide()  # Hidden by default
        
        # Right side: controls and progress bar
        right_layout = QVBoxLayout()
        # Reduced margins: left margin matches where controls start, right margin 0 so window controls are flush with right edge (like tracklist external info button)
        # Top and bottom margins kept for visual spacing
        right_layout.setContentsMargins(5, 2, 0, 2)  # Left margin aligns with cover art spacing
        right_layout.setSpacing(0)  # No spacing between controls and progress bar
        
        # Controls row
        controls_row = QHBoxLayout()
        controls_row.setSpacing(3)
        controls_row.setContentsMargins(0, 0, 0, 0)  # No margins since parent layout has them
        
        # Button style (house soft fills; theme apply replaces with palette)
        button_style = (
            """
            QPushButton {
                background-color: transparent;
                color: #e0e0e0;
                border: none;
                font-size: 11px;
                padding: 2px;
                outline: none;
            }
            QPushButton:focus {
                outline: none;
                border: none;
            }
            """
            + soft_button_states_qss("#e0e0e0", "#4a90e2")
        )
        
        # Previous album button
        self.prev_album_btn = QPushButton()
        self.prev_album_btn.setFocusPolicy(Qt.FocusPolicy.StrongFocus)  # So hover state works before first click
        if HAS_QT_AWESOME:
            icon = get_icon('step-backward', color='#e0e0e0')
            if icon:
                self.prev_album_btn.setIcon(icon)
            else:
                self.prev_album_btn.setText("⏮️")
        else:
            self.prev_album_btn.setText("⏮️")
        self.prev_album_btn.setToolTip("Previous Album")
        self.prev_album_btn.setFixedSize(22, 22)  # Match playlist title bar
        self.prev_album_btn.setStyleSheet(button_style)
        self.prev_album_btn.clicked.connect(self._on_prev_album)
        controls_row.addWidget(self.prev_album_btn)
        
        # Previous track button
        self.prev_track_btn = QPushButton()
        self.prev_track_btn.setFocusPolicy(Qt.FocusPolicy.StrongFocus)  # So hover state works before first click
        if HAS_QT_AWESOME:
            icon = get_icon('backward', color='#e0e0e0')
            if icon:
                self.prev_track_btn.setIcon(icon)
            else:
                self.prev_track_btn.setText("⏪")
        else:
            self.prev_track_btn.setText("⏪")
        self.prev_track_btn.setToolTip("Previous Track")
        self.prev_track_btn.setFixedSize(22, 22)  # Match playlist title bar
        self.prev_track_btn.setStyleSheet(button_style)
        self.prev_track_btn.clicked.connect(self._on_prev_track)
        controls_row.addWidget(self.prev_track_btn)
        
        # Play/Pause button (with animated border for buffering)
        self.play_pause_btn = AnimatedPlayButton()
        self.play_pause_btn.setFocusPolicy(Qt.FocusPolicy.StrongFocus)  # So hover state works before first click
        if HAS_QT_AWESOME:
            icon = get_icon('play', color='#e0e0e0')
            if icon:
                self.play_pause_btn.setIcon(icon)
            else:
                self.play_pause_btn.setText("▶")
        else:
            self.play_pause_btn.setText("▶")
        self.play_pause_btn.setToolTip("Play/Pause")
        self.play_pause_btn.setFixedSize(22, 22)  # Match playlist title bar
        self.play_pause_btn.setStyleSheet(button_style)
        self.play_pause_btn.clicked.connect(self._on_play_pause)
        controls_row.addWidget(self.play_pause_btn)
        
        self._is_buffering = False  # Track buffering state
        
        # Next track button
        self.next_track_btn = QPushButton()
        self.next_track_btn.setFocusPolicy(Qt.FocusPolicy.StrongFocus)  # So hover state works before first click
        if HAS_QT_AWESOME:
            icon = get_icon('forward', color='#e0e0e0')
            if icon:
                self.next_track_btn.setIcon(icon)
            else:
                self.next_track_btn.setText("⏩")
        else:
            self.next_track_btn.setText("⏩")
        self.next_track_btn.setToolTip("Next Track")
        self.next_track_btn.setFixedSize(22, 22)  # Match playlist title bar
        self.next_track_btn.setStyleSheet(button_style)
        self.next_track_btn.clicked.connect(self._on_next_track)
        controls_row.addWidget(self.next_track_btn)
        
        # Next album button
        self.next_album_btn = QPushButton()
        self.next_album_btn.setFocusPolicy(Qt.FocusPolicy.StrongFocus)  # So hover state works before first click
        if HAS_QT_AWESOME:
            icon = get_icon('step-forward', color='#e0e0e0')
            if icon:
                self.next_album_btn.setIcon(icon)
            else:
                self.next_album_btn.setText("⏭️")
        else:
            self.next_album_btn.setText("⏭️")
        self.next_album_btn.setToolTip("Next Album")
        self.next_album_btn.setFixedSize(22, 22)  # Match playlist title bar
        self.next_album_btn.setStyleSheet(button_style)
        self.next_album_btn.clicked.connect(self._on_next_album)
        controls_row.addWidget(self.next_album_btn)
        
        # Nano playlist toggle button (opens/closes nano's detached playlist)
        self.nano_playlist_btn = QPushButton()
        self.nano_playlist_btn.setFocusPolicy(Qt.FocusPolicy.StrongFocus)  # So hover state works before first click
        # Keep separate icons so checked state can also turn the icon blue (like regular mode active styling)
        self._nano_playlist_icon_off = None
        self._nano_playlist_icon_on = None
        if HAS_QT_AWESOME:
            try:
                self._nano_playlist_icon_off = get_icon('mdi6.list-box', color='#a0a0a0')
                self._nano_playlist_icon_on = get_icon('mdi6.list-box', color='#4a90e2')
            except Exception:
                self._nano_playlist_icon_off = None
                self._nano_playlist_icon_on = None
            if self._nano_playlist_icon_off:
                self.nano_playlist_btn.setIcon(self._nano_playlist_icon_off)
            else:
                self.nano_playlist_btn.setText("≡")
        else:
            self.nano_playlist_btn.setText("≡")
        self.nano_playlist_btn.setToolTip("Playlist")
        self.nano_playlist_btn.setFixedSize(22, 22)  # Match playlist title bar
        self.nano_playlist_btn.setCheckable(True)
        self.nano_playlist_btn.setStyleSheet(button_style)
        # Initialize checked state + icon based on current nano playlist visibility (if any)
        self._sync_nano_playlist_button()
        # Toggle nano-only detached playlist clone (independent from regular modes)
        self.nano_playlist_btn.clicked.connect(lambda: self.parent_window.toggle_nano_detached_playlist() if self.parent_window else None)
        controls_row.addWidget(self.nano_playlist_btn)
        
        # Shuffle button
        self.shuffle_btn = QPushButton()
        self.shuffle_btn.setFocusPolicy(Qt.FocusPolicy.StrongFocus)  # So hover state works before first click
        if HAS_QT_AWESOME:
            icon = get_icon('random', color='#a0a0a0')
            if icon:
                self.shuffle_btn.setIcon(icon)
            else:
                self.shuffle_btn.setText("🎲")
        else:
            self.shuffle_btn.setText("🎲")
        self.shuffle_btn.setToolTip("Shuffle: Off")
        self.shuffle_btn.setFixedSize(22, 22)  # Match playlist title bar
        self.shuffle_btn.setCheckable(True)
        self.shuffle_btn.setStyleSheet(button_style)
        self.shuffle_btn.clicked.connect(self._on_shuffle)
        controls_row.addWidget(self.shuffle_btn)
        
        # Repeat button (match playlist title bar exactly)
        self.repeat_btn = QPushButton()
        self.repeat_btn.setFocusPolicy(Qt.FocusPolicy.StrongFocus)  # So hover state works before first click
        if HAS_QT_AWESOME:
            icon = get_icon('ei.repeat', color='#a0a0a0')  # Use same icon as playlist
            if icon:
                self.repeat_btn.setIcon(icon)
            else:
                self.repeat_btn.setText("♾")
        else:
            self.repeat_btn.setText("♾")
        self.repeat_btn.setToolTip("Repeat: Off")
        self.repeat_btn.setFixedSize(22, 22)  # Match playlist title bar
        self.repeat_btn.setCheckable(True)
        self.repeat_btn.setStyleSheet(button_style)
        self.repeat_btn.clicked.connect(self._on_repeat)
        controls_row.addWidget(self.repeat_btn)
        
        # Volume button (will show popup like main interface; checkable so :checked outline shows when popup is open)
        self.volume_btn = QPushButton()
        self.volume_btn.setFocusPolicy(Qt.FocusPolicy.StrongFocus)  # So hover state works before first click
        self.volume_btn.setCheckable(True)
        if HAS_QT_AWESOME:
            icon = get_icon('volume-up', color='#e0e0e0')
            if icon:
                self.volume_btn.setIcon(icon)
            else:
                self.volume_btn.setText("🔊")
        else:
            self.volume_btn.setText("🔊")
        self.volume_btn.setToolTip("Volume")
        self.volume_btn.setFixedSize(22, 22)  # Match playlist title bar
        self.volume_btn.setStyleSheet(button_style)
        self.volume_btn.clicked.connect(self._on_volume_click)
        controls_row.addWidget(self.volume_btn)
        
        # Account button (same as regular mode: Login/Follow/Wishlist/View album). Outline heart by default; filled when wishlisted.
        self.account_btn = QPushButton()
        self.account_btn.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.account_btn.setCheckable(True)
        if HAS_QT_AWESOME:
            icon = _get_fan_heart_icon(False, "#e0e0e0")
            if icon:
                self.account_btn.setIcon(icon)
            else:
                self.account_btn.setText("❤")
        else:
            self.account_btn.setText("❤")
        self.account_btn.setToolTip("Fan Account (Login/Follow/Wishlist)")
        self.account_btn.setFixedSize(22, 22)
        self.account_btn.setStyleSheet(button_style)
        self._fan_account_menu_open = False
        _nano_fan_acct_filt = FanAccountButtonEventFilter(self.account_btn, self)
        self.account_btn.installEventFilter(_nano_fan_acct_filt)
        self._fan_account_button_filter = _nano_fan_acct_filt
        self.account_btn.clicked.connect(self._on_nano_account_btn_clicked)
        if self.parent_window and hasattr(self.parent_window, "fan_account_state_changed"):
            self.parent_window.fan_account_state_changed.connect(self.update_account_button_icon)
            self.parent_window.fan_account_state_changed.connect(self._patch_open_fan_account_menu_from_cache)
        if self.parent_window and hasattr(self.parent_window, "fan_account_loading_changed"):
            self.parent_window.fan_account_loading_changed.connect(self._set_nano_account_menu_loading)
        controls_row.addWidget(self.account_btn)
        self._account_btn_opacity_effect = QGraphicsOpacityEffect(self.account_btn)
        self._account_btn_opacity_effect.setOpacity(1.0)
        self.account_btn.setGraphicsEffect(self._account_btn_opacity_effect)
        accent_hex = "#4a90e2"
        if self.parent_window and hasattr(self.parent_window, "get_palette"):
            p = self.parent_window.get_palette()
            if p:
                accent_hex = p.get("accent", accent_hex) or accent_hex
        self._account_loading_overlay = LoadingArcOverlay(self.account_btn, accent_hex=accent_hex)
        self._account_loading_overlay.setFixedSize(22, 22)
        self._account_loading_overlay.setGeometry(0, 0, 22, 22)
        self._account_loading_overlay.hide()
        self._account_loading_overlay.raise_()
        
        # Settings/Options button (same options as right-click; uses same cog icon as regular mode top nav)
        self.nano_settings_btn = QPushButton()
        self.nano_settings_btn.setFocusPolicy(Qt.FocusPolicy.StrongFocus)  # So hover state works before first click
        if HAS_QT_AWESOME:
            icon = get_icon('fa5.cog', color='#e0e0e0')
            if not icon:
                icon = get_icon('cog', color='#e0e0e0')
            if icon:
                self.nano_settings_btn.setIcon(icon)
            else:
                self.nano_settings_btn.setText("⚙")
        else:
            self.nano_settings_btn.setText("⚙")
        self.nano_settings_btn.setToolTip("Options")
        self.nano_settings_btn.setFixedSize(22, 22)  # Match playlist title bar
        self.nano_settings_btn.setCheckable(True)  # Accent + thick outline while full options menu open (keyboard)
        self.nano_settings_btn.setStyleSheet(button_style)
        self._settings_menu_open = False
        _nano_settings_menu_filt = SettingsMenuButtonEventFilter(self.nano_settings_btn, self)
        self.nano_settings_btn.installEventFilter(_nano_settings_menu_filt)
        self._settings_menu_button_filter = _nano_settings_menu_filt
        self.nano_settings_btn.clicked.connect(self._on_nano_settings_click)
        controls_row.addWidget(self.nano_settings_btn)
        
        # Track menu button is created in bottom_row below (same pattern as album button)
        
        # Album menu button (expandable) - top row
        self.album_menu_btn = QPushButton()
        self.album_menu_btn.setObjectName("nanoAlbumMenuBtn")
        self.album_menu_btn.setText("Album")
        self.album_menu_btn.setToolTip("Select Album")
        # Set minimum width explicitly (not in stylesheet to avoid conflicts)
        self.album_menu_btn.setMinimumWidth(60)
        # Width will be set to fixed value based on text in _update_button_widths()
        # Set size policy to fixed - width will be set based on text content
        self.album_menu_btn.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
        self.album_menu_btn.setFocusPolicy(Qt.FocusPolicy.StrongFocus)  # So hover state shows on first launch (focus would hide border)
        album_btn_style = button_style + """
            QPushButton {
                text-align: left;
                padding: 2px 0 2px 6px;
                font-size: 11px;
            }
        """
        self.album_menu_btn.setStyleSheet(album_btn_style)
        # Store original style for drag feedback
        self._original_album_btn_style = album_btn_style
        # Create a custom button that clips text and draws in-button info icon (like regular mode)
        def paint_album_with_clipping(event):
            painter = QPainter(self.album_menu_btn)
            painter.setRenderHint(QPainter.RenderHint.Antialiasing)
            option = QStyleOptionButton()
            self.album_menu_btn.initStyleOption(option)
            # When overlay draws the outline (mouse hover or keyboard focus), skip native bevel hover so nothing is clipped by the right strip
            if self._album_suppress_native_hover_bevel_for_nano_paint():
                option.state &= ~QStyle.StateFlag.State_MouseOver
            self.album_menu_btn.style().drawControl(QStyle.ControlElement.CE_PushButtonBevel, option, painter, self.album_menu_btn)
            painter.setClipRect(self.album_menu_btn.rect())
            # "Loading..." placeholder while metadata is loading (use theme text_primary so it contrasts in light/dark themes)
            if (
                getattr(self, '_album_track_buttons_loading', False)
                and not getattr(self, '_nano_album_preview_from_playlist', False)
                and not getattr(self, '_nav_prefetch_album_label_active', False)
            ):
                r = self.album_menu_btn.rect().adjusted(6, 2, -8, -2)  # Match normal text area
                p = self.parent_window.get_palette() if (getattr(self, 'parent_window', None) and hasattr(self.parent_window, 'get_palette')) else {}
                loading_color = p.get("text_primary", "#e0e0e0")
                painter.setPen(QColor(loading_color))
                font = self.album_menu_btn.font()
                font.setPixelSize(11)
                painter.setFont(font)
                painter.drawText(r, Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, "Loading...")
                return
            text_rect, _elide_w = self._nano_album_menu_text_rect_and_elide_width()
            text = self.album_menu_btn.text()
            font = self.album_menu_btn.font()
            font.setPixelSize(11)
            painter.setFont(font)
            text_color = getattr(self, '_theme_text_primary', '#e0e0e0')
            painter.setPen(QColor(text_color))
            icon_column_width = 16 if album_nav_info_icon_eligible(self) else 0
            icon_gap = 4 if icon_column_width > 0 else 0
            _loading_nano_album = getattr(self, "_album_track_buttons_loading", False)
            _active_album = nav_button_marquee_active(self.album_menu_btn, loading=_loading_nano_album)
            _scroll_album_nano = button_marquee_controller(self).scroll_offset(
                self.album_menu_btn, text, _elide_w, active=_active_album, font=font
            )
            if _scroll_album_nano > 0:
                draw_marquee_text(painter, text, text_rect, _scroll_album_nano, host=self)
            else:
                font_metrics = QFontMetrics(font)
                defer_elide = bool(getattr(self, "_nano_metadata_defer_needs_button_widths", False))
                if (
                    not defer_elide
                    and font_metrics.horizontalAdvance(text) > _elide_w
                ):
                    static_text = font_metrics.elidedText(
                        text, Qt.TextElideMode.ElideRight, _elide_w
                    )
                else:
                    static_text = text
                painter.drawText(
                    text_rect,
                    Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
                    static_text,
                )
            if (
                album_nav_info_icon_eligible(self)
                and not self._nano_album_external_info_strip_visible()
            ):
                font_metrics = QFontMetrics(font)
                icon_space = icon_column_width + icon_gap
                layout_rect = self.album_menu_btn.rect().adjusted(6, 2, -(8 + icon_space), -2)
                actual_text_width = font_metrics.horizontalAdvance(text)
                icon_x = layout_rect.left() + actual_text_width + icon_gap
                icon_rect = QRect(icon_x, layout_rect.top(), icon_column_width, layout_rect.height())
                cursor_pos = self.album_menu_btn.mapFromGlobal(QCursor.pos())
                is_hovered = icon_rect.contains(cursor_pos)
                is_info_kb = (
                    self.album_menu_btn.hasFocus()
                    and bool(getattr(self, "_album_nav_info_subfocus", False))
                    and self._nano_album_internal_info_icon_keyboard_eligible()
                )
                button_rect = icon_rect.adjusted(1, 1, -1, -1)
                if is_hovered or is_info_kb:
                    # Keyboard subfocus always draws in-button; mouse uses overlay when strip covers the icon
                    if is_info_kb or not self._nano_internal_album_info_icon_hover_on_overlay():
                        painter.save()
                        painter.setRenderHint(QPainter.RenderHint.Antialiasing, False)
                        self._nano_paint_soft_hover_fill(painter, icon_rect, radius=3)
                        painter.restore()
                    painter.setPen(QColor(text_color))
                is_windows_11 = False
                try:
                    import platform
                    if platform.system() == "Windows" and len(platform.version().split('.')) > 2:
                        build = int(platform.version().split('.')[2])
                        is_windows_11 = build >= 22000
                except Exception:
                    pass
                icon_font = QFont(font)
                icon_font.setPixelSize(14 if is_windows_11 else 6)
                icon_font.setFamily("Times New Roman")
                painter.setFont(icon_font)
                if HAS_QT_AWESOME:
                    try:
                        ic = getattr(self, '_theme_text_primary', '#e0e0e0')
                        icon = get_icon('fa5r.info-circle', color=ic) or get_icon('fa5.info-circle', color=ic) or get_icon('info-circle', color=ic)
                        icon_size = QSize(14, 14) if is_windows_11 else QSize(6, 6)
                        if icon and not icon.isNull():
                            if not paint_icon_centered(painter, icon, button_rect, icon_size):
                                painter.drawText(button_rect, Qt.AlignmentFlag.AlignCenter | Qt.AlignmentFlag.AlignVCenter, "ℹ")
                        else:
                            painter.drawText(button_rect, Qt.AlignmentFlag.AlignCenter | Qt.AlignmentFlag.AlignVCenter, "ℹ")
                    except Exception:
                        painter.drawText(button_rect, Qt.AlignmentFlag.AlignCenter | Qt.AlignmentFlag.AlignVCenter, "ℹ")
                else:
                    painter.drawText(button_rect, Qt.AlignmentFlag.AlignCenter | Qt.AlignmentFlag.AlignVCenter, "ℹ")
                painter.setFont(font)
        self.album_menu_btn.paintEvent = paint_album_with_clipping
        self.album_menu_btn.setMouseTracking(True)
        class NanoAlbumButtonEventFilter(QObject):
            def __init__(self, button, parent_widget, parent=None):
                super().__init__(parent)
                self.button = button
                self.parent_widget = parent_widget
                self._icon_clicked = False
                self._clicked_handler = None
                self._album_menu_close_click = False
            def eventFilter(self, obj, event):
                if obj == self.button:
                    if self.parent_widget._nano_nav_menu_btn_info_subfocus_event(self.button, event, is_album=True):
                        return True
                    # Click to close: if album menu was open, consume (same as regular/image viewer)
                    if (event.type() == QEvent.Type.MouseButtonPress or event.type() == QEvent.Type.MouseButtonRelease) and event.button() == Qt.MouseButton.LeftButton:
                        if getattr(self.parent_widget, '_nano_menu_open', False):
                            if event.type() == QEvent.Type.MouseButtonPress:
                                self._album_menu_close_click = True
                                return True
                            if event.type() == QEvent.Type.MouseButtonRelease and getattr(self, '_album_menu_close_click', False):
                                self._album_menu_close_click = False
                                return True
                    if event.type() in (QEvent.Type.HoverEnter, QEvent.Type.HoverLeave, QEvent.Type.MouseMove, QEvent.Type.FocusIn, QEvent.Type.FocusOut):
                        self.parent_widget._nano_sync_album_outline_overlay_after_input()
                        self.button.update()
                    if event.type() == QEvent.Type.MouseButtonPress and event.button() == Qt.MouseButton.LeftButton:
                        self.parent_widget._nano_nav_menu_btn_clear_info_subfocus_on_press_outside_icon(
                            self.button, event, is_album=True
                        )
                        if album_nav_info_icon_eligible(self.parent_widget):
                            icon_column_width, icon_gap = 16, 4
                            text_rect, _elide_w = self.parent_widget._nano_album_menu_text_rect_and_elide_width(
                                self.button.rect()
                            )
                            text = self.button.text()
                            font = self.button.font()
                            font.setPixelSize(11)
                            font_metrics = QFontMetrics(font)
                            icon_space = icon_column_width + icon_gap
                            layout_rect = self.button.rect().adjusted(6, 2, -(8 + icon_space), -2)
                            actual_text_width = font_metrics.horizontalAdvance(text)
                            icon_x = layout_rect.left() + actual_text_width + icon_gap
                            icon_rect = QRect(icon_x, layout_rect.top(), icon_column_width, layout_rect.height())
                            button_rect = icon_rect.adjusted(1, 1, -1, -1)
                            if button_rect.contains(event.pos()):
                                self._icon_clicked = True
                                try:
                                    self.button.clicked.disconnect()
                                except Exception:
                                    pass
                                main_win = getattr(self.parent_widget, 'parent_window', None)
                                global_pos = self.button.mapToGlobal(event.pos())
                                show_album = getattr(main_win, "show_album_info_popup_at_global_pos", None) if main_win else None
                                if callable(show_album):
                                    show_album(
                                        global_pos,
                                        self.parent_widget._current_album_info,
                                        cached_supported_by_html=getattr(self.parent_widget, '_current_supported_by_html', None),
                                        on_done=self._reconnect,
                                    )
                                    self.parent_widget._album_artist_support_popup = getattr(main_win, '_album_artist_support_popup', None)
                                else:
                                    QTimer.singleShot(100, self._reconnect)
                                return True
                        self._icon_clicked = False
                    elif event.type() == QEvent.Type.MouseButtonRelease and event.button() == Qt.MouseButton.LeftButton:
                        if self._icon_clicked:
                            self._icon_clicked = False
                            return True
                    elif event.type() == QEvent.Type.MouseMove:
                        self.button.update()
                return False
            def _reconnect(self):
                if getattr(self, '_clicked_handler', None) and not qobject_signal_has_receivers(self.button, "clicked"):
                    self.button.clicked.connect(self._clicked_handler)
                self._icon_clicked = False
        nano_album_filter = NanoAlbumButtonEventFilter(self.album_menu_btn, self)
        nano_album_filter._clicked_handler = self._show_album_menu
        self.album_menu_btn.installEventFilter(nano_album_filter)
        self._nano_album_button_filter = nano_album_filter
        self.album_menu_btn.clicked.connect(self._show_album_menu)
        # Enable context menu on right-click
        self.album_menu_btn.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.album_menu_btn.customContextMenuRequested.connect(self._show_album_context_menu)
        # Album button should be added to controls_row (top row) where track button originally was
        # Add it BEFORE stretch and window controls
        controls_row.addWidget(self.album_menu_btn, 0)  # No stretch - fixed width based on text
        
        # Add flexible space between album list and window controls
        controls_row.addStretch(1)
        
        # Create a container widget for the three right buttons with shared background
        # This will cover album list text if it extends past them (same as elapsed time)
        self.right_buttons_container = _NanoGradientPanel(self, corner_radius=2.0)
        # Use Expanding horizontal policy so it extends to the right edge
        self.right_buttons_container.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        # Minimum width so buttons keep consistent spacing when window is resized small
        # Left 6 + 5px spacer + 4×22px buttons + 3×1px spacing + right 2px inner padding = 104px
        # With album info button: +18px (Win11) or 16px (Win7/10) wrapper + 1px spacing
        _win_ctrl_btn = 22
        _win_ctrl_spacing = 1
        _win_ctrl_margin_left = 6
        _win_ctrl_margin_right = 2  # inner right padding - minimal so controls sit close to window edge
        # External info button size: Win 11 = 18px (perfect), Win 7/10 = 16px (a little smaller)
        _is_windows_11_nano = False
        if sys.platform == 'win32':
            try:
                if hasattr(sys, 'getwindowsversion'):
                    _is_windows_11_nano = sys.getwindowsversion().build >= 22000
                else:
                    import platform
                    v = (platform.version() or '').split('.')
                    if len(v) >= 3 and v[-1].isdigit():
                        _is_windows_11_nano = int(v[-1]) >= 22000
            except Exception:
                pass
        self._nano_is_windows_11 = _is_windows_11_nano  # for album info button position and show/hide thresholds
        _win_ctrl_info_width = 18 if _is_windows_11_nano else 16  # album info button size (Win11 vs Win7/10)
        _nano_info_btn_size = 18 if _is_windows_11_nano else 16
        _nano_info_icon_size = 14 if _is_windows_11_nano else 12
        _nano_info_font_size = 7 if _is_windows_11_nano else 6
        _win_ctrl_info_to_pin_spacing = 5  # extra space between album info button and Pin to Top (always in layout)
        self._nano_win_ctrl_min_width = _win_ctrl_margin_left + _win_ctrl_info_to_pin_spacing + 4 * _win_ctrl_btn + 3 * _win_ctrl_spacing + _win_ctrl_margin_right  # 104
        self._nano_win_ctrl_min_width_with_info = self._nano_win_ctrl_min_width + _win_ctrl_info_width + _win_ctrl_spacing  # 104 + 18 + 1 = 123
        self.right_buttons_container.setMinimumWidth(self._nano_win_ctrl_min_width)
        # Set background color to cover text underneath and to the right
        self.right_buttons_container.setStyleSheet("""
            QWidget {
                background-color: transparent;
                border-radius: 2px;
            }
        """)
        # Use a timer to extend container width after layout updates to cover right margin area
        # This ensures the background covers any text that might peek out past the buttons
        def extend_container_width():
            container = self.right_buttons_container
            if not container:
                return
            parent_widget = container.parent()
            if parent_widget:
                # Get the main widget (right_layout's parent - the nano window itself)
                main_widget = parent_widget.parent()
                if main_widget:
                    # Calculate desired width: extend all the way to the right edge
                    container_geo = container.geometry()
                    # Map container's position to main widget coordinates
                    container_left_in_main = container.mapTo(main_widget, container_geo.topLeft())
                    main_right = main_widget.width()
                    # Extend all the way to the right edge (right_layout has 0 right margin so controls are flush)
                    # Add extra safety margin to ensure we cover any text sliver
                    desired_width = main_right - container_left_in_main.x() + 10  # +10 for safety
                    # Never go below base minimum (with or without album info button) so button spacing stays consistent
                    base_min = (getattr(self, '_nano_win_ctrl_min_width_with_info', 123)
                               if (hasattr(self, '_album_info_btn_wrapper') and self._album_info_btn_wrapper and self._album_info_btn_wrapper.isVisible())
                               else getattr(self, '_nano_win_ctrl_min_width', 104))
                    container.setMinimumWidth(max(desired_width, base_min))
        # Store the function for later use
        self._extend_container_width = extend_container_width
        # Call after a short delay to ensure layout is done
        QTimer.singleShot(10, extend_container_width)
        # Also call on resize events
        original_resize_event = self.right_buttons_container.resizeEvent
        def extended_resize_event(event):
            if original_resize_event:
                original_resize_event(event)
            QTimer.singleShot(10, extend_container_width)
        self.right_buttons_container.resizeEvent = extended_resize_event
        right_buttons_layout = QHBoxLayout(self.right_buttons_container)
        # Left padding to add space between albumlist and info button; right 0 so window controls panel is flush
        right_buttons_layout.setContentsMargins(6, 0, 0, 0)
        right_buttons_layout.setSpacing(1)  # Spacing between buttons
        right_buttons_layout.setAlignment(Qt.AlignmentFlag.AlignLeft)  # Align buttons to the left
        
        # Album info button (only visible when album info is available) - appears as window control
        # Win 11: 18x18 (perfect); Win 7/10: 16x16 (a little smaller)
        self.album_info_btn = QPushButton()
        self.album_info_btn.setToolTip("Album Info")
        self.album_info_btn.setFixedSize(_nano_info_btn_size, _nano_info_btn_size)
        self.album_info_btn.setStyleSheet(button_style)
        self.album_info_btn.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        # Set icon - use QtAwesome if available
        if HAS_QT_AWESOME:
            try:
                icon = None
                # Try multiple icon name formats
                icon = get_icon('fa5r.info-circle', color='#e0e0e0')
                if not icon or icon.isNull():
                    icon = get_icon('fa5.info-circle', color='#e0e0e0')
                if not icon or icon.isNull():
                    icon = get_icon('info-circle', color='#e0e0e0')
                if icon and not icon.isNull():
                    self.album_info_btn.setIcon(icon)
                    self.album_info_btn.setIconSize(QSize(_nano_info_icon_size, _nano_info_icon_size))
                else:
                    # Fallback to text with serif font
                    font = self.album_info_btn.font()
                    font.setFamily("Times New Roman")
                    font.setPixelSize(_nano_info_font_size)
                    self.album_info_btn.setFont(font)
                    self.album_info_btn.setText("ℹ")
            except Exception as e:
                logger.debug(f"Error loading album info icon: {e}")
                font = self.album_info_btn.font()
                font.setFamily("Times New Roman")
                font.setPixelSize(_nano_info_font_size)
                self.album_info_btn.setFont(font)
                self.album_info_btn.setText("ℹ")
        else:
            font = self.album_info_btn.font()
            font.setFamily("Times New Roman")
            font.setPixelSize(_nano_info_font_size)
            self.album_info_btn.setFont(font)
            self.album_info_btn.setText("ℹ")
        # Connect to show album info popup (same flow as regular mode via PlayerWindow.show_album_info_popup_at_global_pos)
        def on_album_info_clicked():
            kb_btn = self.album_info_btn if self.album_info_btn.property("keyboardFocus") is True else None
            self._show_nano_album_info_popup(
                anchor_widget=self.album_info_btn,
                keyboard_refocus_widget=kb_btn,
            )
        self.album_info_btn.clicked.connect(on_album_info_clicked)
        # Initially hidden - will be shown when album info is available
        self.album_info_btn.hide()
        # Wrapper: Win 11 = 18x19, button at (0,0); Win 7/10 = 16x17, button at (0,1) so 1px lower
        self._album_info_btn_wrapper = QWidget()
        if _is_windows_11_nano:
            self._album_info_btn_wrapper.setFixedSize(18, 19)
            self._album_info_btn_wrapper.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
            self.album_info_btn.setParent(self._album_info_btn_wrapper)
            self.album_info_btn.setGeometry(0, 0, 18, 18)
        else:
            self._album_info_btn_wrapper.setFixedSize(16, 17)
            self._album_info_btn_wrapper.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
            self.album_info_btn.setParent(self._album_info_btn_wrapper)
            self.album_info_btn.setGeometry(0, 0, 16, 16)  # 1px lower on Win 7/10
        right_buttons_layout.addWidget(self._album_info_btn_wrapper)
        self._album_info_btn_wrapper.hide()  # Hidden until overlap; layout won't reserve space when hidden
        right_buttons_layout.addSpacing(5)  # Extra space between album info button and Pin to Top
        # Window controls panel (pin, image viewer, restore, close) - expands to right edge, only this panel gets the right border
        # Nested inside right_buttons_container (gradient); keep transparent so parent fill shows through
        self._nano_window_controls_container = QWidget()
        self._nano_window_controls_container.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self._nano_window_controls_container.setStyleSheet("QWidget { background-color: transparent; }")
        window_controls_layout = QHBoxLayout(self._nano_window_controls_container)
        window_controls_layout.setContentsMargins(0, 0, 2, 0)  # 2px right to match inner padding so border is flush
        window_controls_layout.setSpacing(1)
        window_controls_layout.setAlignment(Qt.AlignmentFlag.AlignRight)
        # Pin button (always on top) - match main interface icon
        self.pin_btn = QPushButton()
        self.pin_btn.setObjectName("nanoPinBtn")
        self.pin_btn.setFocusPolicy(Qt.FocusPolicy.StrongFocus)  # So hover state works before first click
        self.pin_btn.setToolTip("Pin to Top")
        self.pin_btn.setCheckable(True)
        self.pin_btn.setChecked(self.nano_always_on_top)
        self.pin_btn.setFixedSize(22, 22)  # Match playlist title bar
        self.pin_btn.setStyleSheet(button_style)
        # Set icon color based on initial state
        if HAS_QT_AWESOME:
            icon_color = '#4a90e2' if self.nano_always_on_top else '#a0a0a0'
            icon = get_always_on_top_pin_icon(self.nano_always_on_top, color=icon_color)
            if icon:
                self.pin_btn.setIcon(icon)
            else:
                self.pin_btn.setText("📌")
        else:
            self.pin_btn.setText("📌")
        self.pin_btn.clicked.connect(self._on_pin_toggle)
        window_controls_layout.addWidget(self.pin_btn)

        # Image viewer (chrome row): fa6s.expand (+ fallbacks)
        self.nano_image_viewer_btn = QPushButton()
        self.nano_image_viewer_btn.setObjectName("nanoChromeImageViewerBtn")
        self.nano_image_viewer_btn.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.nano_image_viewer_btn.setFixedSize(22, 22)
        self.nano_image_viewer_btn.setToolTip("Open Image Viewer")
        # Keep button geometry unchanged; apply icon nudge only on Windows 11.
        _nano_iv_style = button_style
        if getattr(self, "_nano_is_windows_11", False):
            _nano_iv_style += " QPushButton#nanoChromeImageViewerBtn { padding: 1px 2px 3px 2px; }"
        self.nano_image_viewer_btn.setStyleSheet(_nano_iv_style)
        if HAS_QT_AWESOME:
            iv_icon = get_chrome_image_viewer_icon("#e0e0e0")
            if iv_icon:
                self.nano_image_viewer_btn.setIcon(iv_icon)
                self.nano_image_viewer_btn.setIconSize(QSize(14, 14))
            else:
                self.nano_image_viewer_btn.setText("⛶")
        else:
            self.nano_image_viewer_btn.setText("⛶")
        self.nano_image_viewer_btn.clicked.connect(
            lambda: self.parent_window.open_image_viewer() if self.parent_window else None
        )
        window_controls_layout.addWidget(self.nano_image_viewer_btn)
        
        # Restore button
        self.restore_btn = QPushButton()
        self.restore_btn.setFocusPolicy(Qt.FocusPolicy.StrongFocus)  # So hover state works before first click
        if HAS_QT_AWESOME:
            icon = _nano_chrome_restore_main_icon("#e0e0e0")
            if icon:
                self.restore_btn.setIcon(icon)
                self.restore_btn.setIconSize(QSize(14, 14))
            else:
                self.restore_btn.setText("⛶")
        else:
            self.restore_btn.setText("⛶")
        self.restore_btn.setToolTip("Restore Main Window")
        self.restore_btn.setFixedSize(22, 22)  # Match playlist title bar
        self.restore_btn.setStyleSheet(button_style)
        self.restore_btn.clicked.connect(self._on_restore)
        window_controls_layout.addWidget(self.restore_btn)
        
        # Close button
        self.close_btn = QPushButton()
        self.close_btn.setFocusPolicy(Qt.FocusPolicy.StrongFocus)  # So hover state works before first click
        if HAS_QT_AWESOME:
            icon = get_icon('times', color='#e0e0e0')
            if icon:
                self.close_btn.setIcon(icon)
            else:
                self.close_btn.setText("✕")
        else:
            self.close_btn.setText("✕")
        self.close_btn.setToolTip("Close")
        self.close_btn.setFixedSize(22, 22)  # Match playlist title bar
        self.close_btn.setStyleSheet(button_style)
        self.close_btn.clicked.connect(self.close)
        window_controls_layout.addWidget(self.close_btn)
        # Close button: when hover bg is red, force a white icon for contrast (match main window + playlist sidebar).
        if HAS_QT_AWESOME:
            # IMPORTANT: do not import/assign QObject inside setup_ui (it would shadow the module-level QObject
            # and break other inner classes that inherit from QObject).
            if not getattr(self, "_nano_close_hover_filter", None):
                class _NanoCloseHoverIconFilter(QObject):
                    def __init__(self, nano, parent=None):
                        super().__init__(parent)
                        self._nano = nano
                    def eventFilter(self, obj, event):
                        try:
                            if event.type() == QEvent.Type.Enter:
                                icon = get_icon("fa5.times", color="#ffffff") or get_icon("times", color="#ffffff")
                                if icon:
                                    obj.setIcon(icon)
                            elif event.type() == QEvent.Type.Leave:
                                icon_color = getattr(self._nano, "_theme_icon_color", "#e0e0e0") or "#e0e0e0"
                                icon = get_icon("fa5.times", color=icon_color) or get_icon("times", color=icon_color)
                                if icon:
                                    obj.setIcon(icon)
                        except Exception:
                            pass
                        return False
                self._nano_close_hover_filter = _NanoCloseHoverIconFilter(self, self.close_btn)
                self.close_btn.installEventFilter(self._nano_close_hover_filter)
        if not getattr(self, "_chrome_mouse_focus_clear_filter", None):
            self._chrome_mouse_focus_clear_filter = ChromeButtonMouseFocusClearFilter(self)
        _nano_chrome_mfc = self._chrome_mouse_focus_clear_filter
        for _nw in (self.pin_btn, self.nano_image_viewer_btn, self.restore_btn, self.close_btn):
            if _nw is not None:
                _nw.installEventFilter(_nano_chrome_mfc)
        right_buttons_layout.addWidget(self._nano_window_controls_container, 1)  # Stretch so panel extends to right edge
        
        # Add the container to the controls row (will render on top of tracklist text)
        # Use stretch factor 0 but allow it to expand to fill remaining space to right edge
        controls_row.addWidget(self.right_buttons_container, 0)  # Will extend to right edge
        
        # Overlay: draw hover outline above the window-controls strip so it is never clipped. Combined shape when
        # external info is visible; album-only shape when the album extends under the strip but info is not shown yet.
        class _AlbumCombinedOutlineOverlay(QWidget):
            def __init__(self, parent_nano):
                super().__init__(parent_nano)
                self._nano = parent_nano
                self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
                self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
            
            def paintEvent(self, event):
                super().paintEvent(event)
                nano = self._nano
                btn = getattr(nano, "album_menu_btn", None)
                if btn is None:
                    QTimer.singleShot(0, self.hide)
                    return
                outline_active = btn.underMouse() or nano._nano_keyboard_focus_ring_active(btn)
                if not outline_active:
                    QTimer.singleShot(0, self.hide)
                    return
                pt_album = btn.mapTo(nano, QPoint(0, 0))
                r_album = QRect(pt_album, btn.size())
                wrapper = getattr(nano, '_album_info_btn_wrapper', None)
                rect_to_draw = None
                if wrapper and wrapper.isVisible():
                    # Union of album button and external info wrapper; soft fill above the right strip
                    pt_wrap = wrapper.mapTo(nano, QPoint(0, 0))
                    r_wrap = QRect(pt_wrap, wrapper.size())
                    # Inset right only; left at union so we get 6px more space on the left
                    combined = r_album.united(r_wrap).adjusted(0, 0, -6, 0)
                    # Right edge: 3px past the external info button (tighter)
                    combined.setRight(r_wrap.right() + 3)
                    # Height: 19px, vertically centered on the combined area
                    center_y = combined.center().y()
                    combined.setTop(int(center_y - 9))
                    combined.setHeight(19)
                    rect_to_draw = combined
                elif nano._album_menu_btn_overlaps_right_controls_strip():
                    center_y = r_album.center().y()
                    solo = QRect(r_album)
                    solo.setTop(int(center_y - 9))
                    solo.setHeight(19)
                    solo.adjust(0, 0, -4, 0)  # inset right: solo fill was a few px past the readable album edge
                    rect_to_draw = solo
                elif nano._nano_keyboard_focus_ring_active(btn) and not btn.underMouse():
                    # Keyboard-only simple case: soft fill (mouse uses stylesheet :hover)
                    rect_to_draw = QRect(r_album)
                r_icon_nano = None
                if nano._nano_internal_album_info_icon_hover_on_overlay():
                    r_icon = nano._nano_album_internal_info_icon_rect_album()
                    if r_icon:
                        r_icon_nano = QRect(btn.mapTo(nano, r_icon.topLeft()), r_icon.size())
                if not rect_to_draw and not r_icon_nano:
                    QTimer.singleShot(0, self.hide)
                    return
                painter = QPainter(self)
                painter.setRenderHint(QPainter.RenderHint.Antialiasing, False)
                if rect_to_draw:
                    nano._nano_paint_soft_hover_fill(painter, rect_to_draw, radius=3)
                if r_icon_nano:
                    nano._nano_paint_soft_hover_fill(painter, r_icon_nano, radius=3)
        
        self._nano_album_combined_outline_overlay = _AlbumCombinedOutlineOverlay(self)
        self._nano_album_combined_outline_overlay.setGeometry(self.rect())
        self._nano_album_combined_outline_overlay.hide()
        self._nano_album_combined_outline_overlay.raise_()
        
        right_layout.addLayout(controls_row)
        
        # Bottom row: progress bar (only under control buttons) and album button
        bottom_row = QHBoxLayout()
        bottom_row.setSpacing(0)  # No spacing - we use fixed spacer widgets for precise control
        bottom_row.setContentsMargins(0, 0, 0, 0)
        # Align to left - no stretch before first widget
        bottom_row.setAlignment(Qt.AlignmentFlag.AlignLeft)
        
        # Progress bar (below controls only, 5px height, clickable and draggable)
        # Width will be constrained to match control buttons width
        self.progress_bar = _NanoPlaybackProgressSlider(self)
        self.progress_bar.setMinimum(0)
        self.progress_bar.setMaximum(1000)  # Use 1000 for smoother seeking
        self.progress_bar.setSingleStep(10)
        self.progress_bar.setPageStep(100)
        self.progress_bar.setValue(0)
        # Hit area: base 12px + top padding so groove/handle aren’t clipped when nudged down slightly
        self.progress_bar.setFixedHeight(12 + _NANO_SLIDER_PAD_TOP_PX)
        self.progress_bar.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        _pt = _NANO_SLIDER_PAD_TOP_PX
        _nano_pg = progress_bar_groove_background("#2b2b2b", "#4a90e2")
        self.progress_bar.setStyleSheet(
            f"""
            QSlider {{
                padding-top: {_pt}px;
            }}
            QSlider::groove:horizontal {{
                background: {_nano_pg};
                height: 5px;
                border-radius: 2px;
            }}
            QSlider::handle:horizontal {{
                background: #4a90e2;
                width: 8px;
                height: 5px;
                border-radius: 2px;
                margin: 0;
            }}
            QSlider::sub-page:horizontal {{
                background: #4a90e2;
                border-radius: 2px;
            }}
        """
            + global_keyboard_focus_ring_qss("#4a90e2")
        )
        self.progress_bar.sliderPressed.connect(self._on_progress_pressed)
        self.progress_bar.sliderReleased.connect(self._on_progress_released)
        self.progress_bar.valueChanged.connect(self._on_progress_changed)
        self._progress_dragging = False
        
        # Override mousePressEvent to handle clicks anywhere on the slider (Windows 10 compatibility)
        # On Windows 10, QSlider doesn't automatically snap to click position like Windows 11
        original_mouse_press = self.progress_bar.mousePressEvent
        def custom_mouse_press_event(event):
            if event.button() == Qt.MouseButton.LeftButton:
                # Calculate position based on click X coordinate
                pos = event.position().x() if hasattr(event, 'position') else event.x()
                slider_width = self.progress_bar.width()
                if slider_width > 0:
                    # Calculate value based on click position (0 to maximum)
                    ratio = pos / slider_width
                    # Clamp ratio to 0-1 range
                    ratio = max(0.0, min(1.0, ratio))
                    # Calculate slider value
                    min_val = self.progress_bar.minimum()
                    max_val = self.progress_bar.maximum()
                    new_value = int(min_val + ratio * (max_val - min_val))
                    # Set the value directly - this will trigger sliderPressed and valueChanged
                    self.progress_bar.setValue(new_value)
                    # Mark as dragging
                    self._progress_dragging = True
                    # Call the original handler to ensure proper event processing
                    if original_mouse_press:
                        original_mouse_press(event)
                else:
                    # Fallback to original behavior if width is 0
                    if original_mouse_press:
                        original_mouse_press(event)
            else:
                # For non-left clicks, use original behavior
                if original_mouse_press:
                    original_mouse_press(event)
        
        self.progress_bar.mousePressEvent = custom_mouse_press_event
        
        # Override mouseMoveEvent to handle dragging (Windows 10 compatibility)
        # This ensures smooth dragging works the same on both Windows 10 and 11
        original_mouse_move = self.progress_bar.mouseMoveEvent
        def custom_mouse_move_event(event):
            if self._progress_dragging and event.buttons() & Qt.MouseButton.LeftButton:
                # Calculate position based on mouse X coordinate
                pos = event.position().x() if hasattr(event, 'position') else event.x()
                slider_width = self.progress_bar.width()
                if slider_width > 0:
                    # Calculate value based on mouse position (0 to maximum)
                    ratio = pos / slider_width
                    # Clamp ratio to 0-1 range
                    ratio = max(0.0, min(1.0, ratio))
                    # Calculate slider value
                    min_val = self.progress_bar.minimum()
                    max_val = self.progress_bar.maximum()
                    new_value = int(min_val + ratio * (max_val - min_val))
                    # Update the value during drag
                    self.progress_bar.setValue(new_value)
                # Call original handler for proper event processing
                if original_mouse_move:
                    original_mouse_move(event)
            else:
                # Not dragging, use original behavior
                if original_mouse_move:
                    original_mouse_move(event)
        
        self.progress_bar.mouseMoveEvent = custom_mouse_move_event
        
        # Install event filter on progress bar to prevent window dragging when interacting with it
        self.progress_bar.installEventFilter(self)
        # Progress bar stretches inside container; container width set in _update_progress_bar_width
        self.progress_bar.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        # Store reference to calculate width later
        self._control_buttons_width = None

        # Progress row container: time_elapsed | progress_bar | time_remaining (matches regular mode, fits under play controls)
        # Minimum width = control buttons width (10*22 + 9*1) so track button stays aligned with album button when resizing smaller
        self._progress_row_min_width = 10 * 22 + 9 * 1  # 229px
        self.progress_row_container = QWidget()
        self.progress_row_container.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
        self.progress_row_container.setMinimumWidth(self._progress_row_min_width)
        progress_row_layout = QHBoxLayout(self.progress_row_container)
        progress_row_layout.setContentsMargins(0, 0, 0, 0)
        progress_row_layout.setSpacing(4)
        _prow_align = Qt.AlignmentFlag.AlignVCenter

        # Elapsed time label (left of progress bar) - same as regular mode
        self.time_elapsed_label = QLabel("00:00")
        self.time_elapsed_label.setStyleSheet("""
            QLabel {
                color: #e0e0e0;
                font-size: 11px;
                padding: 2px 4px;
                background-color: transparent;
                border: none;
            }
            QLabel:hover {
                background-color: transparent;
                border: 1px solid rgba(74, 144, 226, 0.4);
                border-radius: 3px;
            }
        """)
        font_metrics = QFontMetrics(self.time_elapsed_label.font())
        text_width_elapsed = max(font_metrics.horizontalAdvance("00:00"), font_metrics.horizontalAdvance("99:59"))
        self.time_elapsed_label.setMinimumWidth(text_width_elapsed + 12)
        self.time_elapsed_label.setMaximumWidth(text_width_elapsed + 12)
        self.time_elapsed_label.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
        self.time_elapsed_label.setAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        progress_row_layout.addWidget(self.time_elapsed_label, 0, _prow_align)

        # Progress bar (center, stretches to fill container; AlignVCenter with time labels)
        progress_row_layout.addWidget(self.progress_bar, 1, _prow_align)

        # Remaining/total time label (right of progress bar) - same as regular mode, clickable to cycle mode
        self.time_remaining_label = QLabel("00:00")
        self.time_remaining_label.setStyleSheet("""
            QLabel {
                color: #e0e0e0;
                font-size: 11px;
                padding: 2px 4px;
                background-color: transparent;
                border: none;
            }
            QLabel:hover {
                background-color: transparent;
                border: 1px solid rgba(74, 144, 226, 0.4);
                border-radius: 3px;
            }
        """)
        text_width_remaining = max(font_metrics.horizontalAdvance("00:00"), font_metrics.horizontalAdvance("-00:00"))
        self.time_remaining_label.setMinimumWidth(text_width_remaining + 8)
        self.time_remaining_label.setMaximumWidth(text_width_remaining + 8)
        self.time_remaining_label.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
        self.time_remaining_label.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        self.time_remaining_label.setCursor(Qt.CursorShape.PointingHandCursor)
        self.time_remaining_label.mousePressEvent = self._on_time_label_clicked
        self.time_display_mode = self.parent_window.settings.get('nano_time_display_mode', 0)
        progress_row_layout.addWidget(self.time_remaining_label, 0, _prow_align)

        # Wrapper for progress row + spacer: enforces minimum width so track button stays aligned with album button when resizing smaller
        self._progress_row_wrapper = QWidget()
        self._progress_row_wrapper.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
        self._progress_row_wrapper.setMinimumWidth(self._progress_row_min_width + 4)  # progress row + 4px spacer
        progress_wrapper_layout = QHBoxLayout(self._progress_row_wrapper)
        progress_wrapper_layout.setContentsMargins(0, 0, 0, 0)
        progress_wrapper_layout.setSpacing(0)
        progress_wrapper_layout.addWidget(self.progress_row_container, 1)
        fixed_spacer = QWidget()
        fixed_spacer.setFixedWidth(4)
        fixed_spacer.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
        progress_wrapper_layout.addWidget(fixed_spacer, 0)
        self._progress_row_wrapper.setFixedWidth(self._progress_row_min_width + 4)  # initial width
        bottom_row.addWidget(self._progress_row_wrapper, 0)

        # Track menu button (bottom row) - same implementation as album button, second row
        self.track_menu_btn = QPushButton()
        self.track_menu_btn.setObjectName("nanoTrackMenuBtn")
        self.track_menu_btn.setText("Artist - Track")
        self.track_menu_btn.setToolTip("Select Track")
        self.track_menu_btn.setMinimumWidth(80)
        self.track_menu_btn.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
        self.track_menu_btn.setFocusPolicy(Qt.FocusPolicy.StrongFocus)  # So hover state shows on first launch (focus would hide border)
        track_btn_style = button_style + """
            QPushButton {
                text-align: left;
                padding: 2px 0 2px 6px;
                font-size: 11px;
            }
        """
        self.track_menu_btn.setStyleSheet(track_btn_style)
        def paint_track_with_clipping(event):
            painter = QPainter(self.track_menu_btn)
            painter.setRenderHint(QPainter.RenderHint.Antialiasing)
            option = QStyleOptionButton()
            self.track_menu_btn.initStyleOption(option)
            # When combined outline overlay is drawn (track hovered + external info visible), skip button hover bevel
            if self._track_suppress_native_hover_bevel_for_nano_paint():
                option.state &= ~QStyle.StateFlag.State_MouseOver
            self.track_menu_btn.style().drawControl(QStyle.ControlElement.CE_PushButtonBevel, option, painter, self.track_menu_btn)
            painter.setClipRect(self.track_menu_btn.rect())
            # "Loading..." placeholder while metadata is loading (use theme text_primary so it contrasts in light/dark themes)
            if (
                getattr(self, '_album_track_buttons_loading', False)
                and not getattr(self, '_nav_prefetch_track_label_active', False)
            ):
                r = self.track_menu_btn.rect().adjusted(6, 2, -4, -2)  # Match normal text area
                p = self.parent_window.get_palette() if (getattr(self, 'parent_window', None) and hasattr(self.parent_window, 'get_palette')) else {}
                loading_color = p.get("text_primary", "#e0e0e0")
                painter.setPen(QColor(loading_color))
                font = self.track_menu_btn.font()
                font.setPixelSize(11)
                painter.setFont(font)
                painter.drawText(r, Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, "Loading...")
                return
            text_rect, _elide_w_t = self._nano_track_menu_text_rect_and_elide_width()
            text = self.track_menu_btn.text()
            font = self.track_menu_btn.font()
            font.setPixelSize(11)
            painter.setFont(font)
            text_color_t = getattr(self, '_theme_text_primary', '#e0e0e0')
            painter.setPen(QColor(text_color_t))
            icon_column_width = (
                16
                if (
                    not getattr(self, "_album_track_buttons_loading", False)
                    and getattr(self, "_current_track_info", None)
                )
                else 0
            )
            icon_gap = 4 if icon_column_width > 0 else 0
            _loading_nano_track = getattr(self, "_album_track_buttons_loading", False)
            _active_track = nav_button_marquee_active(self.track_menu_btn, loading=_loading_nano_track)
            _scroll_track_nano = button_marquee_controller(self).scroll_offset(
                self.track_menu_btn, text, _elide_w_t, active=_active_track, font=font
            )
            if _scroll_track_nano > 0:
                draw_marquee_text(painter, text, text_rect, _scroll_track_nano, host=self)
            else:
                font_metrics = QFontMetrics(font)
                defer_elide = bool(getattr(self, "_nano_metadata_defer_needs_button_widths", False))
                if (
                    not defer_elide
                    and font_metrics.horizontalAdvance(text) > _elide_w_t
                ):
                    static_text = font_metrics.elidedText(
                        text, Qt.TextElideMode.ElideRight, _elide_w_t
                    )
                else:
                    static_text = text
                painter.drawText(
                    text_rect,
                    Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
                    static_text,
                )
            if (
                not getattr(self, "_album_track_buttons_loading", False)
                and getattr(self, "_current_track_info", None)
                and not self._nano_track_external_info_strip_visible()
            ):
                font_metrics = QFontMetrics(font)
                icon_space = icon_column_width + icon_gap
                layout_rect = self.track_menu_btn.rect().adjusted(6, 2, -(4 + icon_space), -2)
                actual_text_width = font_metrics.horizontalAdvance(text)
                icon_x = layout_rect.left() + actual_text_width + icon_gap
                icon_rect = QRect(icon_x, layout_rect.top(), icon_column_width, layout_rect.height())
                cursor_pos = self.track_menu_btn.mapFromGlobal(QCursor.pos())
                is_hovered = icon_rect.contains(cursor_pos)
                is_info_kb = (
                    self.track_menu_btn.hasFocus()
                    and bool(getattr(self, "_track_nav_info_subfocus", False))
                    and self._nano_track_internal_info_icon_keyboard_eligible()
                )
                button_rect = icon_rect.adjusted(1, 1, -1, -1)
                if is_hovered or is_info_kb:
                    painter.save()
                    painter.setRenderHint(QPainter.RenderHint.Antialiasing, False)
                    self._nano_paint_soft_hover_fill(painter, icon_rect, radius=3)
                    painter.restore()
                    painter.setPen(QColor(text_color_t))
                is_windows_11 = False
                try:
                    import platform
                    if platform.system() == "Windows" and len(platform.version().split('.')) > 2:
                        build = int(platform.version().split('.')[2])
                        is_windows_11 = build >= 22000
                except Exception:
                    pass
                icon_font = QFont(font)
                icon_font.setPixelSize(14 if is_windows_11 else 6)
                icon_font.setFamily("Times New Roman")
                painter.setFont(icon_font)
                if HAS_QT_AWESOME:
                    try:
                        ic = getattr(self, '_theme_text_primary', '#e0e0e0')
                        icon = get_icon('fa5r.info-circle', color=ic) or get_icon('fa5.info-circle', color=ic) or get_icon('info-circle', color=ic)
                        icon_size = QSize(14, 14) if is_windows_11 else QSize(6, 6)
                        if icon and not icon.isNull():
                            if not paint_icon_centered(painter, icon, button_rect, icon_size):
                                painter.drawText(button_rect, Qt.AlignmentFlag.AlignCenter | Qt.AlignmentFlag.AlignVCenter, "ℹ")
                        else:
                            painter.drawText(button_rect, Qt.AlignmentFlag.AlignCenter | Qt.AlignmentFlag.AlignVCenter, "ℹ")
                    except Exception:
                        painter.drawText(button_rect, Qt.AlignmentFlag.AlignCenter | Qt.AlignmentFlag.AlignVCenter, "ℹ")
                else:
                    painter.drawText(button_rect, Qt.AlignmentFlag.AlignCenter | Qt.AlignmentFlag.AlignVCenter, "ℹ")
                painter.setFont(font)
        self.track_menu_btn.paintEvent = paint_track_with_clipping
        self.track_menu_btn.setMouseTracking(True)
        class NanoTrackButtonEventFilter(QObject):
            def __init__(self, button, parent_widget, parent=None):
                super().__init__(parent)
                self.button = button
                self.parent_widget = parent_widget
                self._icon_clicked = False
                self._clicked_handler = None
                self._track_menu_close_click = False
            def eventFilter(self, obj, event):
                if obj == self.button:
                    if self.parent_widget._nano_nav_menu_btn_info_subfocus_event(self.button, event, is_album=False):
                        return True
                    # Click to close: if track menu was open, consume (same as regular/image viewer)
                    if (event.type() == QEvent.Type.MouseButtonPress or event.type() == QEvent.Type.MouseButtonRelease) and event.button() == Qt.MouseButton.LeftButton:
                        if getattr(self.parent_widget, '_nano_menu_open', False):
                            if event.type() == QEvent.Type.MouseButtonPress:
                                self._track_menu_close_click = True
                                return True
                            if event.type() == QEvent.Type.MouseButtonRelease and getattr(self, '_track_menu_close_click', False):
                                self._track_menu_close_click = False
                                return True
                    if event.type() == QEvent.Type.MouseButtonPress and event.button() == Qt.MouseButton.LeftButton:
                        self.parent_widget._nano_nav_menu_btn_clear_info_subfocus_on_press_outside_icon(
                            self.button, event, is_album=False
                        )
                        if hasattr(self.parent_widget, '_current_track_info') and self.parent_widget._current_track_info:
                            icon_column_width, icon_gap = 16, 4
                            text_rect, _elide_w = self.parent_widget._nano_track_menu_text_rect_and_elide_width(
                                self.button.rect()
                            )
                            text = self.button.text()
                            font = self.button.font()
                            font.setPixelSize(11)
                            font_metrics = QFontMetrics(font)
                            actual_text_width = font_metrics.horizontalAdvance(text)
                            icon_x = text_rect.left() + actual_text_width + icon_gap
                            icon_rect = QRect(icon_x, text_rect.top(), icon_column_width, text_rect.height())
                            button_rect = icon_rect.adjusted(1, 1, -1, -1)
                            if button_rect.contains(event.pos()):
                                self._icon_clicked = True
                                try:
                                    self.button.clicked.disconnect()
                                except Exception:
                                    pass
                                formatted_info, link_map = TrackInfoPopup._extract_links_and_format_info(self.parent_widget._current_track_info)
                                if formatted_info:
                                    playing_track_name = getattr(self.parent_widget, "_current_track_title", None)
                                    if not hasattr(self.parent_widget, '_track_info_popup') or not self.parent_widget._track_info_popup:
                                        self.parent_widget._track_info_popup = TrackInfoPopup(self.parent_widget)
                                    self.parent_widget._track_info_popup._link_map = link_map
                                    global_pos = self.button.mapToGlobal(event.pos())
                                    if self.parent_widget._track_info_popup.isVisible():
                                        import re as _re2
                                        unescaped = html.unescape(formatted_info)
                                        norm = _re2.sub(r'\s+', ' ', unescaped.replace('&nbsp;', ' ').replace('&nbsp', ' ').strip())
                                        popup = self.parent_widget._track_info_popup
                                        if (getattr(popup, '_current_text', None) == norm or
                                                (getattr(popup, 'title_label', None) and popup.title_label.text() == "Track Info")):
                                            self.parent_widget._track_info_popup.hide_popup()
                                            QTimer.singleShot(100, self._reconnect)
                                            return True
                                        self.parent_widget._track_info_popup.hide_popup()
                                        QTimer.singleShot(
                                            50,
                                            lambda pw=self.parent_widget, fi=formatted_info, gp=global_pos, tn=playing_track_name: pw._track_info_popup.show_info(
                                                fi, gp, "Track Info", track_name=tn
                                            ),
                                        )
                                    else:
                                        self.parent_widget._track_info_popup.show_info(
                                            formatted_info, global_pos, "Track Info", track_name=playing_track_name
                                        )
                                    QTimer.singleShot(100, self._reconnect)
                                return True
                        self._icon_clicked = False
                    elif event.type() == QEvent.Type.MouseButtonRelease and event.button() == Qt.MouseButton.LeftButton:
                        if self._icon_clicked:
                            self._icon_clicked = False
                            return True
                    elif event.type() in (QEvent.Type.HoverEnter, QEvent.Type.HoverLeave, QEvent.Type.MouseMove, QEvent.Type.FocusIn, QEvent.Type.FocusOut):
                        self.parent_widget._nano_sync_track_outline_overlay_after_input()
                        self.button.update()
                return False
            def _reconnect(self):
                if getattr(self, '_clicked_handler', None) and not qobject_signal_has_receivers(self.button, "clicked"):
                    self.button.clicked.connect(self._clicked_handler)
                self._icon_clicked = False
        nano_track_filter = NanoTrackButtonEventFilter(self.track_menu_btn, self)
        nano_track_filter._clicked_handler = self._show_track_menu
        self.track_menu_btn.installEventFilter(nano_track_filter)
        self._nano_track_button_filter = nano_track_filter
        self.track_menu_btn.clicked.connect(self._show_track_menu)
        self.track_menu_btn.setParent(self)  # Not in layout - positioned manually so left edge stays fixed with album button

        # Container for track info button: background covers track button text when it overlaps (like album row window controls)
        self.track_info_container = _NanoGradientPanel(self, corner_radius=2.0, outline_edges=("right",))
        self.track_info_container.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.track_info_container.setAutoFillBackground(False)
        self.track_info_container.setStyleSheet("""
            QWidget {
                background-color: transparent;
                border-radius: 2px;
            }
        """)
        track_info_container_layout = QHBoxLayout(self.track_info_container)
        # Left 6px + button width + 4px right (slight inset from right edge)
        track_info_container_layout.setContentsMargins(6, 0, 4, 0)
        track_info_container_layout.setSpacing(0)
        # No stretch - button only (matches albumlist). Win 11: 18px; Win 7/10: 16px
        # External track info button (only visible when track info is available)
        # Use same button_style as album external info button - transparent so parent container's #2b2b2b shows through (matches album)
        self.track_info_btn = QPushButton()
        self.track_info_btn.setToolTip("Track Info")
        self.track_info_btn.setFixedSize(_nano_info_btn_size, _nano_info_btn_size)
        self.track_info_btn.setStyleSheet(button_style)
        self.track_info_btn.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        if HAS_QT_AWESOME:
            try:
                icon = get_icon('fa5r.info-circle', color='#e0e0e0') or get_icon('fa5.info-circle', color='#e0e0e0') or get_icon('info-circle', color='#e0e0e0')
                if icon and not icon.isNull():
                    self.track_info_btn.setIcon(icon)
                    self.track_info_btn.setIconSize(QSize(_nano_info_icon_size, _nano_info_icon_size))
                else:
                    font = self.track_info_btn.font()
                    font.setFamily("Times New Roman")
                    font.setPixelSize(_nano_info_font_size)
                    self.track_info_btn.setFont(font)
                    self.track_info_btn.setText("ℹ")
            except Exception:
                font = self.track_info_btn.font()
                font.setFamily("Times New Roman")
                font.setPixelSize(_nano_info_font_size)
                self.track_info_btn.setFont(font)
                self.track_info_btn.setText("ℹ")
        else:
            font = self.track_info_btn.font()
            font.setFamily("Times New Roman")
            font.setPixelSize(_nano_info_font_size)
            self.track_info_btn.setFont(font)
            self.track_info_btn.setText("ℹ")
        def on_track_info_clicked():
            if hasattr(self, '_current_track_info') and self._current_track_info:
                import re as _re
                formatted_info = self._current_track_info.replace('<br>', '\n').replace('<br/>', '\n').replace('<BR>', '\n').replace('<BR/>', '\n')
                formatted_info = _re.sub(r'<[^>]+>', '', formatted_info)
                formatted_info = _re.sub(r'\n{3,}', '\n\n', formatted_info)
                formatted_info = formatted_info.strip()
                if formatted_info:
                    playing_track_name = getattr(self, "_current_track_title", None)
                    if not hasattr(self, '_track_info_popup') or not self._track_info_popup:
                        self._track_info_popup = TrackInfoPopup(self)
                    kb_btn = self.track_info_btn if self.track_info_btn.property("keyboardFocus") is True else None
                    global_pos = self.track_info_btn.mapToGlobal(self.track_info_btn.rect().bottomLeft())
                    if self._track_info_popup.isVisible():
                        import re as _re2
                        unescaped = html.unescape(formatted_info)
                        norm = _re2.sub(r'\s+', ' ', unescaped.replace('&nbsp;', ' ').replace('&nbsp', ' ').strip())
                        popup = self._track_info_popup
                        if (getattr(popup, '_current_text', None) == norm or
                                (getattr(popup, 'title_label', None) and popup.title_label.text() == "Track Info")):
                            self._track_info_popup.hide_popup()
                        else:
                            self._track_info_popup.hide_popup()
                            QTimer.singleShot(
                                50,
                                lambda p=self._track_info_popup, fi=formatted_info, gp=global_pos, kbr=kb_btn, tn=playing_track_name: p.show_info(
                                    fi, gp, "Track Info", keyboard_refocus_widget=kbr, track_name=tn
                                ),
                            )
                    else:
                        self._track_info_popup.show_info(
                            formatted_info,
                            global_pos,
                            "Track Info",
                            keyboard_refocus_widget=kb_btn,
                            track_name=playing_track_name,
                        )
        self.track_info_btn.clicked.connect(on_track_info_clicked)
        self.track_info_btn.hide()
        track_info_container_layout.addWidget(self.track_info_btn, 0)
        self.track_info_container.setParent(self)  # Not in layout - positioned manually with track button

        # Overlay: when track button is hovered and text runs under the right strip, draw a replacement
        # outline above the clipped edge (combined with external info when visible; solo otherwise).
        class _TrackCombinedOutlineOverlay(QWidget):
            def __init__(self, parent_nano):
                super().__init__(parent_nano)
                self._nano = parent_nano
                self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
                self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)

            def paintEvent(self, event):
                super().paintEvent(event)
                nano = self._nano
                nano_rect = nano.rect()
                if self.geometry() != nano_rect:
                    self.setGeometry(nano_rect)
                btn = getattr(nano, "track_menu_btn", None)
                if btn is None:
                    QTimer.singleShot(0, self.hide)
                    return
                outline_active = btn.underMouse() or nano._nano_keyboard_focus_ring_active(btn)
                if not outline_active:
                    QTimer.singleShot(0, self.hide)
                    return
                pt_track = btn.mapTo(nano, QPoint(0, 0))
                r_track = QRect(pt_track, btn.size())
                container = getattr(nano, 'track_info_container', None)
                combined_visible = (
                    container
                    and container.isVisible()
                    and getattr(nano, 'track_info_btn', None)
                    and nano.track_info_btn.isVisible()
                )
                rect_to_draw = None
                if combined_visible:
                    pt_wrap = container.mapTo(nano, QPoint(0, 0))
                    r_wrap = QRect(pt_wrap, container.size())
                    combined = r_track.united(r_wrap).adjusted(0, 0, -6, 0)
                    combined.setRight(r_wrap.right() - 3)  # 3px tighter on the right
                    center_y = combined.center().y()
                    combined.setTop(int(center_y - 9))
                    combined.setHeight(19)
                    rect_to_draw = combined
                elif nano._track_menu_btn_overlaps_info_zone():
                    center_y = r_track.center().y()
                    solo = QRect(r_track)
                    solo.setTop(int(center_y - 9))
                    solo.setHeight(19)
                    clip_x = nano._nano_track_menu_visible_right_clip_in_button()
                    if clip_x is not None:
                        solo.setRight(pt_track.x() + clip_x)
                    else:
                        solo.adjust(0, 0, -4, 0)
                    rect_to_draw = solo
                elif nano._nano_keyboard_focus_ring_active(btn) and not btn.underMouse():
                    rect_to_draw = QRect(r_track)
                if rect_to_draw is None:
                    QTimer.singleShot(0, self.hide)
                    return
                painter = QPainter(self)
                painter.setRenderHint(QPainter.RenderHint.Antialiasing, False)
                nano._nano_paint_soft_hover_fill(painter, rect_to_draw, radius=3)

        self._nano_track_combined_outline_overlay = _TrackCombinedOutlineOverlay(self)
        self._nano_track_combined_outline_overlay.setGeometry(self.rect())
        self._nano_track_combined_outline_overlay.hide()
        self._nano_track_combined_outline_overlay.raise_()

        # Stretch takes remaining space in bottom row; track button and track_info_container are positioned manually on top
        bottom_row.addStretch(1)

        # Extend track info container to right edge so its background covers any overlapping track text (like window controls)
        def extend_track_info_container_width():
            container = self.track_info_container
            if not container:
                return
            parent_widget = container.parent()
            if parent_widget:
                main_widget = parent_widget.parent()
                if main_widget:
                    container_geo = container.geometry()
                    container_left_in_main = container.mapTo(main_widget, container_geo.topLeft())
                    main_right = main_widget.width()
                    desired_width = main_right - container_left_in_main.x() + 10  # right_layout has 0 right margin
                    if desired_width > container_geo.width():
                        container.setMinimumWidth(desired_width)
        self._extend_track_info_container_width = extend_track_info_container_width
        QTimer.singleShot(10, extend_track_info_container_width)
        orig_resize = self.track_info_container.resizeEvent
        def track_info_container_resize_event(event):
            if orig_resize:
                orig_resize(event)
            QTimer.singleShot(10, extend_track_info_container_width)
        self.track_info_container.resizeEvent = track_info_container_resize_event

        right_layout.addLayout(bottom_row)
        
        # Add right layout to main layout
        main_layout.addLayout(right_layout)
        
        # Network manager for loading cover art images
        self.network_manager = QNetworkAccessManager(self)
        self.network_manager.finished.connect(self._on_cover_art_loaded)
        
        # Track current cover art URL to avoid reloading same image
        self._current_cover_art_url = None
        
        # Store current track and album info for highlighting
        self._current_track_number = None
        self._current_album_name = None
        
        # Set initial cover art height
        if hasattr(self, 'cover_art_label'):
            self.cover_art_label.setFixedHeight(self.height())
        
        # Set background color to match main window/playlist title bar (apply_theme_styles will override when theme is available)
        self.setStyleSheet("""
            QDialog {
                background-color: #2b2b2b;
                border: 1px solid #1a1a1a;
            }
        """)
        
        # Apply theme if parent has palette (e.g. when starting in nano mode after theme load)
        if self.parent_window and hasattr(self.parent_window, "get_palette"):
            QTimer.singleShot(0, self.apply_theme_styles)
        
        # Setup update timer for track info and time
        self.update_timer = QTimer(self)
        self.update_timer.timeout.connect(self._update_track_info)
        self.update_timer.start(500)  # Update every 500ms
        QTimer.singleShot(0, self._apply_nano_window_rounding)
        
        # Initial updates (coalesced to reduce singleShots)
        def _nano_init_500():
            self._update_track_info()
            self._sync_shuffle_repeat_buttons()
        QTimer.singleShot(500, _nano_init_500)
        QTimer.singleShot(1000, self._update_cover_art)
        self._apply_nano_tab_order()

    def _nano_close_open_info_popups_for_escape(self) -> bool:
        """Close album/artist or track info popups on Esc (nano is active window). Return True if one closed."""
        pw = getattr(self, "parent_window", None)
        for owner in (pw, self):
            if owner is None:
                continue
            pop = getattr(owner, "_album_artist_support_popup", None)
            try:
                if pop and pop.isVisible():
                    if hasattr(pop, "hide_popup"):
                        pop.hide_popup()
                    else:
                        pop.hide()
                    return True
            except RuntimeError:
                pass
        tip = getattr(self, "_track_info_popup", None)
        try:
            if tip and tip.isVisible():
                tip.hide_popup()
                return True
        except RuntimeError:
            pass
        delegate = getattr(self, "delegate", None)
        dpop = getattr(delegate, "_info_popup", None) if delegate else None
        try:
            if dpop and dpop.isVisible():
                dpop.hide_popup()
                return True
        except RuntimeError:
            pass
        return False

    def reject(self):
        """Esc invokes reject() on QDialog — confirm quit first. Intentional chrome close uses close() → closeEvent, not this."""
        if getattr(self, "_nano_bypass_escape_confirm", False):
            super().reject()
            return
        try:
            if QApplication.activeModalWidget() not in (None, self):
                return
            if QApplication.activePopupWidget() is not None:
                return
        except Exception:
            pass
        if self._nano_close_open_info_popups_for_escape():
            return
        if self._is_any_nano_menu_open():
            return
        pw = self.parent_window
        if pw and hasattr(pw, "_confirm_quit_application"):
            try:
                if pw._confirm_quit_application():
                    super().reject()
            except Exception:
                super().reject()
            return
        super().reject()

    def _apply_nano_menu_themes(self):
        """Apply theme to album and track list menu dialogs (outline, background, scrollbars). Call from apply_theme_styles and before showing menus."""
        if not self.parent_window or not hasattr(self.parent_window, "get_palette"):
            return
        p = self.parent_window.get_palette()
        if not p:
            return
        try:
            bg_main = p.get("bg_main", "#2b2b2b")
            text_primary = p.get("text_primary", "#e0e0e0")
            text_secondary = p.get("text_secondary", "#b0b0b0")
            text_disabled = p.get("text_disabled", "#666666")
            accent = p.get("accent", "#4a90e2")
            accent_hover = p.get("accent_hover") or accent
            outline = _darken_hex(bg_main, 0.12) if _hex_luminance(bg_main) > 0.5 else _lighten_hex(bg_main, 0.22)
            accent_lum = _hex_luminance(accent)
            text_on_accent = "#ffffff" if accent_lum <= 0.5 else "#1e1e1e"
            scroll_handle = accent
            scroll_handle_hover = accent_hover
            scroll_handle_pressed = accent
            scrollbar_ss = (
                f" QScrollBar:vertical {{ background-color: {bg_main}; width: 10px; margin: 0px; border: none; }}"
                f" QScrollBar::handle:vertical {{ background-color: {scroll_handle}; min-height: 24px; border-radius: 2px; margin: 2px 3px; }}"
                f" QScrollBar::handle:vertical:hover {{ background-color: {scroll_handle_hover}; margin: 2px 2px; border-radius: 3px; }}"
                f" QScrollBar::handle:vertical:pressed {{ background-color: {scroll_handle_pressed}; }}"
                " QScrollBar::add-line:vertical { height: 0px; subcontrol-position: bottom; subcontrol-origin: margin; }"
                " QScrollBar::sub-line:vertical { height: 0px; subcontrol-position: top; subcontrol-origin: margin; }"
                " QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical { background: none; }"
            )
            _win11 = RegularPlayerWidget._detect_windows_11()
            item_padding = "0px 8px" if _win11 else "2px 8px"
            item_min_height = "min-height: 18px;" if _win11 else ""
            nano_list_ss = (
                f"QListWidget {{ background-color: {bg_main}; color: {text_primary}; border: 1px solid {outline}; border-radius: 4px; font-size: 11px; }}"
                f" QListWidget::item {{ padding: {item_padding}; border: none; border-radius: 2px; {item_min_height} color: {text_secondary}; }}"
                f" QListWidget::item:selected {{ background-color: {accent}; color: {text_on_accent}; }}"
                f" QListWidget::item:hover {{ background-color: {accent}; color: {text_on_accent}; }}"
                f" QListWidget::item:disabled {{ color: {text_disabled}; }}"
                f" {scrollbar_ss}"
            )
            dialog_frame_ss = f"QDialog {{ background-color: {bg_main}; border: 1px solid {outline}; }}"
            filter_ss = _album_track_menu_filter_search_stylesheet(p)
            dialog_frame_ss = dialog_frame_ss + filter_ss
            style_stats = {"applied": 0, "skipped": 0}
            def _set_style_if_changed(widget, ss):
                if not widget or not hasattr(widget, "setStyleSheet"):
                    return
                try:
                    if hasattr(widget, "styleSheet") and widget.styleSheet() == ss:
                        style_stats["skipped"] += 1
                        return
                except Exception:
                    pass
                try:
                    widget.setStyleSheet(ss)
                    style_stats["applied"] += 1
                except RuntimeError:
                    pass
            if getattr(self, "_album_menu_dialog", None):
                _set_style_if_changed(self._album_menu_dialog, dialog_frame_ss)
            if getattr(self, "_album_list", None):
                _set_style_if_changed(self._album_list, nano_list_ss)
            if getattr(self, "_track_menu_dialog", None):
                _set_style_if_changed(self._track_menu_dialog, dialog_frame_ss)
            if getattr(self, "_track_list", None):
                _set_style_if_changed(self._track_list, nano_list_ss)
            apply_album_track_menu_filter_palette(getattr(self, "_album_menu_filter", None), p)
            if TRACK_MENU_FILTER_ENABLED:
                apply_album_track_menu_filter_palette(getattr(self, "_track_menu_filter", None), p)
            logger.debug(f"[Theme perf] nano_menu styles applied={style_stats['applied']} skipped={style_stats['skipped']}")
        except Exception:
            pass

    def apply_theme_styles(self):
        """Apply current theme palette to nano player (same semantic palette as regular mode)."""
        if not self.parent_window or not hasattr(self.parent_window, "get_palette"):
            return
        p = self.parent_window.get_palette()
        if not p:
            return
        bg_main = p.get("bg_main", "#2b2b2b")
        bg_raised = p.get("bg_raised", "#1a1a1a")
        bg_hover = p.get("bg_hover", "#3a3a3a")
        text_primary = p.get("text_primary", "#e0e0e0")
        text_secondary = p.get("text_secondary", "#b0b0b0")
        text_disabled = p.get("text_disabled", "#666666")
        accent = p.get("accent", "#4a90e2")
        accent_hover = p.get("accent_hover") or accent
        icon_color = p.get("icon_default", "#e0e0e0")
        self._theme_icon_color = icon_color
        # Cache for custom paint on album/track menu buttons (text and in-button icon/hover use theme colors like regular mode)
        self._theme_text_primary = text_primary
        self._theme_bg_hover = bg_hover
        self._theme_accent = accent
        # Window outline: same as regular playlist sidebar (light = slightly darker than bg, dark = slightly lighter)
        outline = _darken_hex(bg_main, 0.12) if _hex_luminance(bg_main) > 0.5 else _lighten_hex(bg_main, 0.22)
        self._nano_frame_bg = bg_main
        self._nano_frame_outline = outline
        # Skip expensive QSS reparsing/polish when nothing changed.
        style_stats = {"applied": 0, "skipped": 0}
        def _set_style_if_changed(widget, ss):
            if not widget or not hasattr(widget, "setStyleSheet"):
                return
            try:
                if hasattr(widget, "styleSheet") and widget.styleSheet() == ss:
                    style_stats["skipped"] += 1
                    return
            except Exception:
                pass
            try:
                widget.setStyleSheet(ss)
                style_stats["applied"] += 1
            except RuntimeError:
                pass
        # Cover art area
        if getattr(self, "cover_art_label", None):
            _set_style_if_changed(
                self.cover_art_label,
                f"QLabel {{ background-color: {bg_raised}; border-left: 1px solid {outline}; "
                f"border-top: 1px solid {outline}; border-bottom: 1px solid {outline}; border-right: none; }}",
            )
        # Main window: with WA_TranslucentBackground, stylesheet fill often does not paint on Windows — draw in paintEvent.
        if int(getattr(self, "_nano_corner_radius", 0) or 0) > 0:
            _set_style_if_changed(self, "QDialog { background: transparent; border: none; }")
        else:
            _set_style_if_changed(self, f"QDialog {{ background-color: {bg_main}; border: 1px solid {outline}; }}")
        # Containers that cover overlapping text: window controls + track info panel = right border only (no left on track strip)
        if getattr(self, "right_buttons_container", None):
            _set_style_if_changed(self.right_buttons_container, "QWidget { background-color: transparent; border-radius: 2px; }")
        if getattr(self, "_nano_window_controls_container", None):
            _set_style_if_changed(self._nano_window_controls_container,
                f"QWidget {{ background-color: transparent; border-top-left-radius: 2px; border-bottom-left-radius: 2px; "
                f"border-top-right-radius: 0; border-bottom-right-radius: 0; border-right: 1px solid {outline}; }}")
        if getattr(self, "track_info_container", None):
            _set_style_if_changed(self.track_info_container,
                f"QWidget {{ background-color: transparent; border-top-left-radius: 2px; border-bottom-left-radius: 2px; "
                f"border-top-right-radius: 0; border-bottom-right-radius: 0; border-right: 1px solid {outline}; }}")
        # Album and track list menus: theme-aware outline, background, scrollbars (match regular mode)
        self._apply_nano_menu_themes()
        # Shared button style: soft fills (house style); keyboard ring + menu-anchor keep 2px accent
        button_ss = (
            f"QPushButton {{ background-color: transparent; color: {text_primary}; border: none; font-size: 11px; padding: 2px; outline: none; }}"
            f" QPushButton:focus:unchecked {{ outline: none; border: none; }}"
            + soft_button_states_qss(text_primary, accent)
            + f" QPushButton#nanoPinBtn:checked {{ color: {accent}; }}"
            + global_keyboard_focus_ring_qss(accent)
            + (
                f" QPushButton:checked[keyboardMenuAnchor=\"true\"] {{ color: {accent}; "
                f"border: 2px solid {accent}; border-radius: 3px; outline: none; }}"
            )
        )
        for attr in (
            "prev_album_btn", "prev_track_btn", "play_pause_btn", "next_track_btn", "next_album_btn",
            "nano_playlist_btn", "shuffle_btn", "repeat_btn", "volume_btn", "account_btn", "nano_settings_btn",
            "album_info_btn", "pin_btn", "nano_image_viewer_btn", "restore_btn", "track_info_btn",
        ):
            btn = getattr(self, attr, None)
            if btn and hasattr(btn, "setStyleSheet"):
                _set_style_if_changed(btn, button_ss)
        ivb = getattr(self, "nano_image_viewer_btn", None)
        if ivb and hasattr(ivb, "setStyleSheet"):
            _ivb_style = button_ss
            if getattr(self, "_nano_is_windows_11", False):
                _ivb_style += ' QPushButton#nanoChromeImageViewerBtn { padding: 1px 2px 3px 2px; }'
            _set_style_if_changed(
                ivb,
                _ivb_style,
            )
        _nano_cover_overlay_ss = (
            global_keyboard_focus_ring_qss(accent)
            + f"QPushButton {{ background-color: {bg_main}; color: {icon_color}; "
            f"border: 1px solid {outline}; border-radius: 11px; font-size: 12px; padding: 0px; outline: none; }}"
            f" QPushButton:hover {{ background-color: {bg_main}; border: 1px solid {accent_hover}; color: {accent_hover}; }}"
            f" QPushButton:pressed {{ background-color: {bg_main}; border: 1px solid {accent_hover}; color: {accent_hover}; }}"
            f" QPushButton:focus:unchecked {{ outline: none; }}"
            f" QPushButton:checked {{ color: {accent}; border: 1px solid {accent}; border-radius: 11px; }}"
            f" QPushButton:checked:hover {{ color: {accent_hover}; border-color: {accent_hover}; }}"
            f" QPushButton:checked:focus[keyboardFocus=\"true\"] {{ outline: none; border: 2px solid {accent}; border-radius: 11px; }}"
            f" QPushButton:checked[keyboardMenuAnchor=\"true\"] {{ outline: none; border: 2px solid {accent}; border-radius: 11px; }}"
        )
        for _cover_overlay_attr in ("nano_cover_image_source_btn", "nano_cover_info_btn"):
            cov_btn = getattr(self, _cover_overlay_attr, None)
            if cov_btn and hasattr(cov_btn, "setStyleSheet"):
                _set_style_if_changed(cov_btn, _nano_cover_overlay_ss)
        # Play button buffering animation: use theme accent
        if getattr(self, "play_pause_btn", None) and hasattr(self.play_pause_btn, "set_accent_hex"):
            try:
                self.play_pause_btn.set_accent_hex(accent)
            except Exception:
                pass
        if getattr(self, "cover_art_loading_widget", None) and hasattr(self.cover_art_loading_widget, "set_accent_hex"):
            try:
                self.cover_art_loading_widget.set_accent_hex(accent)
            except Exception:
                pass
        if getattr(self, "_account_loading_overlay", None) and hasattr(self._account_loading_overlay, "set_accent_hex"):
            try:
                self._account_loading_overlay.set_accent_hex(accent)
            except Exception:
                pass
        # Close button: same as regular (red hover)
        if getattr(self, "close_btn", None):
            _set_style_if_changed(self.close_btn,
                global_keyboard_focus_ring_qss(accent)
                + f"QPushButton {{ background-color: transparent; color: {text_primary}; border: none; font-size: 14px; padding: 2px; }}"
                " QPushButton:hover { background-color: #e81123; color: white; }"
                " QPushButton:focus { outline: none; }")
            if HAS_QT_AWESOME:
                try:
                    icon = get_icon("fa5.times", color=icon_color) or get_icon("times", color=icon_color)
                    if icon and not self.close_btn.underMouse():
                        self.close_btn.setIcon(icon)
                except Exception:
                    pass
        # Album / track menu: no QSS focus border (1px ring from overlay / :hover only — matches mouse in all geometries)
        _nano_menu_kb_no_qss_border = (
            ' QPushButton#nanoAlbumMenuBtn:focus[keyboardFocus="true"] { outline: none; border: none; }'
            ' QPushButton#nanoAlbumMenuBtn:hover:focus[keyboardFocus="true"] { outline: none; border: none; }'
            ' QPushButton#nanoTrackMenuBtn:focus[keyboardFocus="true"] { outline: none; border: none; }'
            ' QPushButton#nanoTrackMenuBtn:hover:focus[keyboardFocus="true"] { outline: none; border: none; }'
        )
        # Album / track menu buttons (with left-align extra)
        album_btn_ss = button_ss + " QPushButton { text-align: left; padding: 2px 0 2px 6px; font-size: 11px; }" + _nano_menu_kb_no_qss_border
        self._original_album_btn_style = album_btn_ss
        if getattr(self, "album_menu_btn", None):
            _set_style_if_changed(self.album_menu_btn, album_btn_ss)
        track_btn_ss = button_ss + " QPushButton { text-align: left; padding: 2px; font-size: 11px; }" + _nano_menu_kb_no_qss_border
        if getattr(self, "track_menu_btn", None):
            _set_style_if_changed(self.track_menu_btn, track_btn_ss)
        # Repaint album/track menu buttons so custom-drawn text uses _theme_text_primary (and hover/accent)
        if getattr(self, "album_menu_btn", None):
            self.album_menu_btn.update()
        if getattr(self, "track_menu_btn", None):
            self.track_menu_btn.update()
        # Progress bar (groove: light theme = slightly darker than bg, dark = slightly lighter; same 0.12 factor)
        if getattr(self, "progress_bar", None):
            self._sync_progress_effect_from_settings(force_refresh=False)
            self._progress_effect_last_stylesheet = ""
            self._apply_progress_bar_effect_style(force=True)
        # Time labels
        for attr in ("time_elapsed_label", "time_remaining_label"):
            lbl = getattr(self, attr, None)
            if lbl and hasattr(lbl, "setStyleSheet"):
                _set_style_if_changed(lbl, f"""
                    QLabel {{ color: {text_primary}; font-size: 11px; padding: 2px 4px; background-color: transparent; border: none; }}
                    QLabel:hover {{ background-color: {rgba_css(text_primary, 0.10)}; border: 1px solid transparent; border-radius: 3px; }}
                """)
        # Refresh icons with theme color
        if HAS_QT_AWESOME:
            icon_map = [
                ("step-backward", "prev_album_btn"), ("backward", "prev_track_btn"), ("play", "play_pause_btn"),
                ("forward", "next_track_btn"), ("step-forward", "next_album_btn"),
                ("mdi6.list-box", "nano_playlist_btn"), ("ei.repeat", "repeat_btn"),
                ("volume-up", "volume_btn"), ("heart", "account_btn"), ("cog", "nano_settings_btn"), ("fa5.cog", "nano_settings_btn"),
            ]
            for icon_name, attr in icon_map:
                btn = getattr(self, attr, None)
                if btn and hasattr(btn, "setIcon"):
                    try:
                        if attr == "account_btn":
                            self.update_account_button_icon()
                            continue
                        checked = getattr(btn, "isChecked", lambda: False) and btn.isChecked()
                        use_accent = attr in ("nano_playlist_btn", "repeat_btn", "nano_settings_btn") and checked
                        color = accent if use_accent else icon_color
                        icon = get_icon(icon_name, color=color)
                        if not icon and icon_name == "cog":
                            icon = get_icon("fa5.cog", color=color)
                        if icon:
                            btn.setIcon(icon)
                        # Cache playlist off/on icons for _sync_nano_playlist_button (theme-aware)
                        if attr == "nano_playlist_btn":
                            self._nano_playlist_icon_off = get_icon("mdi6.list-box", color=icon_color)
                            self._nano_playlist_icon_on = get_icon("mdi6.list-box", color=accent)
                    except Exception:
                        pass
            # Info buttons: same color as album/track menu button text so they match
            for attr, icon_name in [("album_info_btn", "fa5r.info-circle"), ("track_info_btn", "fa5r.info-circle")]:
                btn = getattr(self, attr, None)
                if btn and hasattr(btn, "setIcon"):
                    try:
                        icon = get_icon(icon_name, color=text_primary) or get_icon("fa5.info-circle", color=text_primary) or get_icon("info-circle", color=text_primary)
                        if icon:
                            btn.setIcon(icon)
                    except Exception:
                        pass
            pin_b = getattr(self, "pin_btn", None)
            if pin_b and hasattr(pin_b, "setIcon"):
                try:
                    pin_color = accent if getattr(self, "nano_always_on_top", False) else icon_color
                    icon = get_always_on_top_pin_icon(getattr(self, "nano_always_on_top", False), color=pin_color)
                    if icon:
                        pin_b.setIcon(icon)
                except Exception:
                    pass
            iv_nb = getattr(self, "nano_image_viewer_btn", None)
            if iv_nb and hasattr(iv_nb, "setIcon"):
                try:
                    iv_icon = get_chrome_image_viewer_icon(icon_color)
                    if iv_icon:
                        iv_nb.setIcon(iv_icon)
                        iv_nb.setIconSize(QSize(14, 14))
                    else:
                        iv_nb.setText("⛶")
                        iv_nb.setIcon(QIcon())
                except Exception:
                    pass
            cis_nb = getattr(self, "nano_cover_image_source_btn", None)
            if cis_nb and hasattr(cis_nb, "setIcon"):
                try:
                    img_icon = (
                        get_icon("fa6s.image", color=icon_color)
                        or get_icon("fa5.image", color=icon_color)
                        or get_icon("image", color=icon_color)
                    )
                    if img_icon:
                        cis_nb.setIcon(img_icon)
                        cis_nb.setIconSize(QSize(14, 14))
                        cis_nb.setText("")
                    else:
                        cis_nb.setText("🖼")
                        cis_nb.setIcon(QIcon())
                except Exception:
                    pass
            ci_nb = getattr(self, "nano_cover_info_btn", None)
            if ci_nb and hasattr(ci_nb, "setIcon"):
                try:
                    ci_icon = (
                        get_icon("fa5r.info-circle", color=icon_color)
                        or get_icon("fa5.info-circle", color=icon_color)
                        or get_icon("info-circle", color=icon_color)
                    )
                    if ci_icon:
                        ci_nb.setIcon(ci_icon)
                        ci_nb.setIconSize(QSize(14, 14))
                        ci_nb.setText("")
                    else:
                        ci_nb.setText("ℹ")
                        ci_nb.setIcon(QIcon())
                except Exception:
                    pass
            rb = getattr(self, "restore_btn", None)
            if rb and hasattr(rb, "setIcon"):
                try:
                    icon = _nano_chrome_restore_main_icon(icon_color)
                    if icon:
                        rb.setIcon(icon)
                        rb.setIconSize(QSize(14, 14))
                except Exception:
                    pass
            cb = getattr(self, "close_btn", None)
            if cb and hasattr(cb, "setIcon"):
                try:
                    icon = get_icon("times", color=icon_color)
                    if icon:
                        cb.setIcon(icon)
                except Exception:
                    pass
            try:
                self._sync_shuffle_repeat_buttons()
            except Exception:
                pass
        logger.debug(f"[Theme perf] nano_player styles applied={style_stats['applied']} skipped={style_stats['skipped']}")
        self.update()
    
    def _perform_one_time_resize_trick(self):
        """
        Force layout activation to ensure button geometries are correctly calculated.
        The issue is that when the window first shows, the layout hasn't finished
        calculating sizes for expanding widgets, so button.rect() in paintEvent is wrong.
        Activating the layout forces Qt to calculate all widget sizes immediately.
        """
        # Safety check: only do this once
        if self._one_time_resize_done:
            return
        
        # Check if user is currently resizing - if so, abort immediately
        if self._resize_edge is not None:
            # User is resizing, don't interfere - mark as done so we don't try again
            self._one_time_resize_done = True
            return
        
        # Mark as done immediately to prevent any retries
        self._one_time_resize_done = True
        
        # Only proceed if window is visible and has valid size
        if not self.isVisible() or self.width() <= 0:
            return
        
        try:
            # Force layout to activate - this calculates all widget sizes immediately
            layout = self.layout()
            if layout:
                # activate() forces Qt to calculate and assign sizes to all widgets
                layout.activate()
            
            # Now that layout is activated, update button widths based on calculated sizes
            self._update_button_widths()
            
            # Force buttons to repaint with their now-correct geometries
            if hasattr(self, 'track_menu_btn'):
                self.track_menu_btn.update()
            if hasattr(self, 'album_menu_btn'):
                self.album_menu_btn.update()
            
        except Exception as e:
            logger.debug(f"Error in one-time layout activation: {e}")
    
    def _create_resize_edges(self):
        """Create invisible edge widgets for resize detection."""
        # Ensure _resize_threshold exists before using it
        if not hasattr(self, '_resize_threshold') or self._resize_threshold is None:
            self._resize_threshold = 5  # Default value
        
        try:
            # Left edge widget
            self._left_resize_edge = QWidget(self)
            self._left_resize_edge.setFixedWidth(self._resize_threshold)
            self._left_resize_edge.setCursor(Qt.CursorShape.SizeHorCursor)
            self._left_resize_edge.setStyleSheet("background-color: transparent;")
            self._left_resize_edge.installEventFilter(self)
            self._left_resize_edge.raise_()  # Raise to top so it's always accessible
            
            # Right edge widget
            self._right_resize_edge = QWidget(self)
            self._right_resize_edge.setFixedWidth(self._resize_threshold)
            self._right_resize_edge.setCursor(Qt.CursorShape.SizeHorCursor)
            self._right_resize_edge.setStyleSheet("background-color: transparent;")
            self._right_resize_edge.installEventFilter(self)
            self._right_resize_edge.raise_()  # Raise to top so it's always accessible
            
            # Position edge widgets (will be updated on resize)
            self._update_resize_edge_positions()
        except Exception as e:
            logger.error(f"Error creating resize edges: {e}")
            # Ensure attributes exist even if creation fails
            if not hasattr(self, '_left_resize_edge'):
                self._left_resize_edge = None
            if not hasattr(self, '_right_resize_edge'):
                self._right_resize_edge = None
    
    def _update_resize_edge_positions(self):
        """Update positions of resize edge widgets."""
        if hasattr(self, '_left_resize_edge') and self._left_resize_edge and hasattr(self, '_resize_threshold'):
            self._left_resize_edge.setGeometry(0, 0, self._resize_threshold, self.height())
        if hasattr(self, '_right_resize_edge') and self._right_resize_edge and hasattr(self, '_resize_threshold'):
            self._right_resize_edge.setGeometry(self.width() - self._resize_threshold, 0, self._resize_threshold, self.height())

    def _nano_horizontal_resize_active(self) -> bool:
        return getattr(self, "_resize_edge", None) is not None

    def _cancel_pending_autohide_hide(self) -> None:
        """Drop a scheduled autohide hide (e.g. user started resizing before delay elapsed)."""
        try:
            t = getattr(self, "_autohide_hide_timer", None)
            if t is not None:
                t.stop()
        except Exception:
            pass
        self._autohide_hide_pending = False

    def _apply_nano_horizontal_resize_at_global(self, global_pos) -> None:
        """Resize nano width from a global cursor position while a horizontal edge drag is active."""
        if not self._nano_horizontal_resize_active():
            return
        if self._resize_start_pos is None or self._resize_start_geometry is None:
            return
        delta_x = global_pos.x() - self._resize_start_pos.x()
        if self._resize_edge == "left":
            new_width = self._resize_start_geometry.width() - delta_x
            new_x = self._resize_start_geometry.x() + delta_x
            if new_width < self.minimumWidth():
                new_width = self.minimumWidth()
                new_x = (
                    self._resize_start_geometry.x()
                    + self._resize_start_geometry.width()
                    - new_width
                )
            self.setGeometry(
                new_x,
                self._resize_start_geometry.y(),
                new_width,
                self._resize_start_geometry.height(),
            )
        elif self._resize_edge == "right":
            new_width = self._resize_start_geometry.width() + delta_x
            if new_width < self.minimumWidth():
                new_width = self.minimumWidth()
            self.setGeometry(
                self._resize_start_geometry.x(),
                self._resize_start_geometry.y(),
                new_width,
                self._resize_start_geometry.height(),
            )

    def _begin_nano_horizontal_resize(self, edge: str, global_press_pos) -> None:
        self._resize_edge = edge
        self._resize_start_pos = global_press_pos
        self._resize_start_geometry = self.frameGeometry()
        self._cancel_pending_autohide_hide()
        try:
            self.grabMouse()
        except Exception:
            pass

    def _finish_nano_horizontal_resize(self) -> None:
        try:
            self.releaseMouse()
        except Exception:
            pass
        self._resize_edge = None
        self._resize_start_pos = None
        self._resize_start_geometry = None
    
    def _maybe_clear_album_track_buttons_loading_from_playback_poll(self, result):
        if not getattr(self, "_album_track_buttons_loading", False):
            return
        if not _playback_poll_dom_metadata_allowed(getattr(self, "parent_window", None)):
            return
        if _playback_poll_album_nav_label_ready(result) or _playback_poll_track_nav_label_ready(result):
            self.set_album_track_buttons_loading(False)

    def seed_labels_from_playlist_for_url(self, url) -> None:
        """During navigation, show known playlist album title immediately (track stays Loading...)."""
        self._nano_album_preview_from_playlist = False
        pm = getattr(getattr(self, "parent_window", None), "playlist_manager", None)
        if not pm or not url:
            return
        display = pm.get_url_display_text(url) or pm.get_url_metadata(url)
        if not display or not str(display).strip():
            return
        display = str(display).strip()
        btn = getattr(self, "album_menu_btn", None)
        if btn is None:
            return
        if btn.text() != display:
            btn.setText(display)
            self._update_button_tooltip(btn, display)
            self._schedule_nano_nav_button_layout(needs_width=True)
        self._nano_album_preview_from_playlist = True
        btn.update()

    def set_album_track_buttons_loading(self, loading):
        """Show or hide 'Loading...' placeholder on album/track menu buttons while metadata is loading."""
        was_loading = bool(getattr(self, "_album_track_buttons_loading", False))
        loading = bool(loading)
        if loading:
            # Match regular mode: drop prior track info so width/elide are not sized for an old ℹ column.
            self._current_track_info = None
            self._current_track_number = None
            self._current_track_title = None
            self._current_album_info = None
            self._prev_album_info = None
            self._nano_album_preview_from_playlist = False
            self._nav_prefetch_album_label_active = False
            self._nav_prefetch_track_label_active = False
            try:
                if getattr(self, "track_info_btn", None):
                    self.track_info_btn.hide()
                if getattr(self, "track_info_container", None):
                    self.track_info_container.hide()
                if getattr(self, "album_info_btn", None):
                    self.album_info_btn.hide()
                wrapper = getattr(self, "_album_info_btn_wrapper", None)
                if wrapper is not None:
                    wrapper.hide()
            except RuntimeError:
                pass
        else:
            self._nano_album_preview_from_playlist = False
        self._album_track_buttons_loading = loading
        if hasattr(self, 'album_menu_btn') and self.album_menu_btn:
            self.album_menu_btn.update()
        if hasattr(self, 'track_menu_btn') and self.track_menu_btn:
            self.track_menu_btn.update()
        if was_loading != loading:
            self._schedule_nano_nav_button_layout(needs_width=True)

    def _nano_nav_button_font_metrics(self, button):
        """Metrics for nav button width math — must match paint (11px)."""
        font = QFont(button.font())
        font.setPixelSize(11)
        return QFontMetrics(font)

    def _apply_nano_nav_button_widths_immediate(self) -> None:
        """Resize nav buttons before paint so long prefetch labels are not elided at stale width."""
        if not getattr(self, "track_menu_btn", None):
            return
        self._update_button_widths()
        if hasattr(self, "_position_nano_track_row"):
            try:
                self._position_nano_track_row()
            except Exception:
                pass
        self._nano_metadata_defer_needs_button_widths = False

    def _schedule_nano_nav_button_layout(self, needs_width=False):
        """Coalesce nav button width + info-icon layout after label changes."""
        if needs_width:
            self._nano_metadata_defer_needs_button_widths = True
            self._apply_nano_nav_button_widths_immediate()
        self._nano_metadata_defer_timer.stop()
        self._nano_metadata_defer_timer.start(0)

    def set_album_menu_button_display_text(self, display_text):
        if not display_text or not getattr(self, "album_menu_btn", None):
            return
        try:
            if self.album_menu_btn.text() == display_text:
                self._nav_prefetch_album_label_active = True
                self._nano_sync_nav_loading_placeholder_after_prefetch()
                if not getattr(self, "_album_track_buttons_loading", False):
                    self._apply_nano_nav_button_widths_immediate()
                self.album_menu_btn.update()
                return
            self._nav_prefetch_album_label_active = True
            self._nano_album_preview_from_playlist = False
            self.album_menu_btn.setText(display_text)
            self._update_button_tooltip(self.album_menu_btn, display_text)
            self._nano_sync_nav_loading_placeholder_after_prefetch()
            self._apply_nano_nav_button_widths_immediate()
            self._schedule_nano_nav_button_layout(needs_width=False)
            self.album_menu_btn.update()
        except RuntimeError:
            pass

    def set_track_menu_button_display_text(self, display_text):
        if not display_text or not getattr(self, "track_menu_btn", None):
            return
        try:
            if self.track_menu_btn.text() == display_text:
                self._nav_prefetch_track_label_active = True
                self._nano_sync_nav_loading_placeholder_after_prefetch()
                if not getattr(self, "_album_track_buttons_loading", False):
                    self._apply_nano_nav_button_widths_immediate()
                self.track_menu_btn.update()
                return
            self._nav_prefetch_track_label_active = True
            self.track_menu_btn.setText(display_text)
            self._update_button_tooltip(self.track_menu_btn, display_text)
            self._nano_sync_nav_loading_placeholder_after_prefetch()
            self._apply_nano_nav_button_widths_immediate()
            self._schedule_nano_nav_button_layout(needs_width=False)
            self.track_menu_btn.update()
        except RuntimeError:
            pass

    def _nano_sync_nav_loading_placeholder_after_prefetch(self):
        """Hide Loading... when prefetch/intended labels are ready (per-button handoff)."""
        if not getattr(self, "_album_track_buttons_loading", False):
            return
        win = getattr(self, "parent_window", None)
        album_ready = bool(getattr(self, "_nav_prefetch_album_label_active", False))
        track_ready = bool(getattr(self, "_nav_prefetch_track_label_active", False))
        intended_ready = bool(
            win
            and getattr(win, "_autoplay_intended_track_label_applied", False)
        )
        if album_ready and (track_ready or intended_ready):
            self.set_album_track_buttons_loading(False)

    def apply_nav_metadata_prefetch_labels(self, album_display=None, track_display=None):
        if album_display:
            self.set_album_menu_button_display_text(album_display)
        if track_display:
            self.set_track_menu_button_display_text(track_display)
        if album_display and not track_display:
            try:
                self._apply_intended_track_from_parent()
            except Exception:
                pass
            self._nano_sync_nav_loading_placeholder_after_prefetch()
        if album_display or track_display:
            self._schedule_nano_nav_button_layout(needs_width=True)

    def sync_nav_labels_from_parent_chrome(self) -> None:
        """Hydrate album/track nav buttons when nano opens without a fresh load_url."""
        win = getattr(self, "parent_window", None)
        if not win:
            return

        _placeholder_album = frozenset({"Album", "Albumlist", "Albums", "Loading..."})
        _placeholder_track = frozenset({"Tracklist", "Artist - Track", "Loading..."})

        def _meaningful_album(text) -> bool:
            t = (text or "").strip()
            return bool(t) and t not in _placeholder_album

        def _meaningful_track(text) -> bool:
            t = (text or "").strip()
            return bool(t) and t not in _placeholder_track

        album_display = None
        track_display = None

        for attr in ("regular_player_widget", "micro_player_widget", "mini_player_widget"):
            w = getattr(win, attr, None)
            if not w:
                continue
            ab = getattr(w, "album_menu_btn", None)
            if ab and not album_display:
                try:
                    t = (ab.text() or "").strip()
                    if _meaningful_album(t):
                        album_display = t
                except RuntimeError:
                    pass
            tb = getattr(w, "track_menu_btn", None)
            if tb and not track_display:
                try:
                    t = (tb.text() or "").strip()
                    if _meaningful_track(t):
                        track_display = t
                except RuntimeError:
                    pass

        if not album_display:
            stored = getattr(win, "_nav_prefetch_album_display_text", None)
            if stored and _meaningful_album(stored):
                album_display = str(stored).strip()

        url = None
        try:
            if getattr(win, "web_view", None):
                url = win.web_view.url().toString()
        except Exception:
            url = None

        if url and url not in ("", "about:blank"):
            pm = getattr(win, "playlist_manager", None)
            if pm and not album_display:
                display = pm.get_url_display_text(url) or pm.get_url_metadata(url)
                if display and _meaningful_album(display):
                    album_display = str(display).strip()

        if not album_display or not track_display:
            meta = getattr(win, "_nav_prefetch_metadata", None)
            cache_key = getattr(win, "_nav_prefetch_url", None)
            match = getattr(win, "_tracklist_prefetch_url_keys_match", None)
            if meta and cache_key and callable(match) and match(cache_key):
                if not album_display:
                    pf_album = format_nav_album_button_text(
                        meta.get("album") or "",
                        meta.get("artist") or "",
                    )
                    if pf_album and str(meta.get("artist") or "").strip():
                        album_display = pf_album
                if not track_display:
                    pf_track = format_nav_track_button_text(
                        meta.get("track") or "",
                        meta.get("trackNumber"),
                        album_fallback=meta.get("album") or "",
                    )
                    if pf_track:
                        track_display = pf_track

        if album_display or track_display:
            self.apply_nav_metadata_prefetch_labels(album_display, track_display)
            self.set_album_track_buttons_loading(False)
            return

        if url and url not in ("", "about:blank"):
            try:
                self.seed_labels_from_playlist_for_url(url)
            except Exception:
                pass
        if hasattr(win, "_apply_intended_track_button_label"):
            try:
                win._apply_intended_track_button_label()
            except Exception:
                pass

    def _apply_intended_track_from_parent(self):
        win = getattr(self, "parent_window", None)
        if win and hasattr(win, "_apply_intended_track_button_label"):
            win._apply_intended_track_button_label()

    def _nano_album_menu_icon_space(self) -> int:
        if album_nav_info_icon_eligible(self):
            return 16 + 4
        return 0

    def _nano_album_external_info_strip_visible(self) -> bool:
        wrapper = getattr(self, "_album_info_btn_wrapper", None)
        btn = getattr(self, "album_info_btn", None)
        try:
            return bool(
                wrapper is not None
                and wrapper.isVisible()
                and btn is not None
                and btn.isVisible()
            )
        except RuntimeError:
            return False

    def _nano_widget_left_in_button_coords(self, button, widget) -> int | None:
        """Map another widget's left edge into ``button`` local x."""
        if button is None or widget is None:
            return None
        try:
            return button.mapFromGlobal(widget.mapToGlobal(QPoint(0, 0))).x()
        except RuntimeError:
            return None

    def _nano_album_menu_text_rect_and_elide_width(self, button_rect=None):
        """Readable album label width for paint, marquee, and tooltips.

        The button may stay wide in layout; clip where the right strip (or external
        album-info control) covers the label — same idea as the track row.
        """
        btn = getattr(self, "album_menu_btn", None)
        if btn is None:
            return QRect(), 0
        if button_rect is None:
            button_rect = btn.rect()
        if getattr(self, "_album_track_buttons_loading", False):
            text_rect = button_rect.adjusted(6, 2, -8, -2)
            return text_rect, max(0, text_rect.width())
        icon_space = self._nano_album_menu_icon_space()
        text_left = 6
        text_top = 2
        text_bottom_margin = 2
        default_right_inset = 8 + icon_space

        clip_right = None
        if self._nano_album_external_info_strip_visible():
            clip_right = self._nano_widget_left_in_button_coords(
                btn, getattr(self, "_album_info_btn_wrapper", None)
            )
        elif (
            album_nav_info_icon_eligible(self)
            and self._album_menu_btn_overlaps_right_controls_strip()
        ):
            clip_right = self._nano_widget_left_in_button_coords(
                btn, getattr(self, "right_buttons_container", None)
            )

        if clip_right is not None:
            clip_right = max(
                text_left + 1,
                min(clip_right, button_rect.right() - 8),
            )
            text_rect = QRect(
                text_left,
                text_top,
                clip_right - text_left,
                button_rect.height() - text_top - text_bottom_margin,
            )
            return text_rect, max(0, text_rect.width())

        text_rect = button_rect.adjusted(
            text_left, text_top, -default_right_inset, -text_bottom_margin
        )
        return text_rect, max(0, text_rect.width())

    def _nano_track_menu_icon_space(self) -> int:
        if getattr(self, "_album_track_buttons_loading", False):
            return 0
        if getattr(self, "_current_track_info", None):
            return 16 + 4
        return 0

    def _nano_track_external_info_strip_visible(self) -> bool:
        container = getattr(self, "track_info_container", None)
        btn = getattr(self, "track_info_btn", None)
        try:
            return bool(
                container is not None
                and container.isVisible()
                and btn is not None
                and btn.isVisible()
            )
        except RuntimeError:
            return False

    def _track_menu_btn_overlaps_info_zone(self):
        """True when the track button extends under the right info strip (same geometry as track-info coverage)."""
        if not hasattr(self, "track_menu_btn") or not hasattr(self, "track_info_container"):
            return False
        try:
            track_btn_right = self.track_menu_btn.geometry().right()
            container_left = self.track_info_container.geometry().left()
            return (track_btn_right - container_left) > 0
        except Exception:
            return False

    def _nano_track_menu_visible_right_clip_in_button(self):
        """Right edge of readable track label in button-local x, or None when no overlap clipping applies."""
        btn = getattr(self, "track_menu_btn", None)
        if btn is None:
            return None
        if getattr(self, "_album_track_buttons_loading", False):
            return None
        try:
            if self._nano_track_external_info_strip_visible():
                return self.track_info_container.geometry().left() - btn.geometry().left()
            if self._track_menu_btn_overlaps_info_zone():
                if getattr(self, "_current_track_info", None):
                    return self.track_info_container.geometry().left() - btn.geometry().left()
        except Exception:
            pass
        return None

    def _nano_track_menu_text_rect_and_elide_width(self, button_rect=None):
        """Text clip + elide width for track menu paint, marquee, tooltips, and internal ℹ hits.

        Button width is capped to the window; when text still runs under the right strip only the
        unobstructed left portion is readable. Without track info, text may use the full window
        width (not the reserved external-info zone).
        """
        btn = getattr(self, "track_menu_btn", None)
        if btn is None:
            return QRect(), 0
        if button_rect is None:
            button_rect = btn.rect()
        icon_space = self._nano_track_menu_icon_space()
        text_left = 6
        text_top = 2
        text_bottom_margin = 2
        default_right_inset = 4 + icon_space
        clip_right = self._nano_track_menu_visible_right_clip_in_button()
        if clip_right is not None:
            clip_right = max(
                text_left + 1,
                min(clip_right, button_rect.right() - 4),
            )
            text_rect = QRect(
                text_left,
                text_top,
                clip_right - text_left,
                button_rect.height() - text_top - text_bottom_margin,
            )
            return text_rect, max(0, text_rect.width())
        text_rect = button_rect.adjusted(
            text_left, text_top, -default_right_inset, -text_bottom_margin
        )
        return text_rect, max(0, text_rect.width())

    def _update_button_widths(self):
        """Update track and album button widths based on text content and available space."""
        if not hasattr(self, 'track_menu_btn'):
            return
        
        # Calculate available space (window width minus fixed elements and margins)
        window_width = self.width()
        # If window width is not valid yet, skip (will be called again when window is shown)
        if window_width <= 0:
            return
        # Account for layout margins (left: 5, right: 0) and contents margins (left: 5, right: 3)
        available_width = window_width - 5 - 0 - 5 - 3  # = window_width - 13 (right 0 so controls flush)
        
        # Calculate fixed widths for top row (controls_row)
        # Navigation buttons: 5 buttons * 22px = 110px
        # Spacing between nav buttons: 4 * 1px = 4px (reduced spacing)
        # Shuffle, repeat, volume: 3 * 22px = 66px; account: 22px; settings: 22px; spacing: 2 * 1px (after volume, after account)
        # Additional spacing: 1px (after volume, before track button)
        left_controls_width = 110 + 4 + 66 + 2 + 1 + 1 + 22 + 1  # = 207px (+account btn and spacing)
        # Pin, image viewer, restore, close: 4 * 22px = 88px
        # Spacing between right buttons: 3 * 1px = 3px (reduced spacing)
        right_buttons_width = 88 + 3  # = 91px
        
        # Measure track button text width
        track_text = self.track_menu_btn.text()
        font_metrics = self._nano_nav_button_font_metrics(self.track_menu_btn)
        track_text_width = font_metrics.horizontalAdvance(track_text)
        
        # Add icon space when track info is available (same as album button)
        icon_space_track = (
            (16 + 4)
            if (
                not getattr(self, "_album_track_buttons_loading", False)
                and getattr(self, "_current_track_info", None)
            )
            else 0
        )
        right_margin = 4
        track_text_width_with_padding = track_text_width + 6 + right_margin + icon_space_track
        
        # Cap track width to the window (album already caps). Long titles elide in paint;
        # soft-fill overlays then stay inside the frame instead of bleeding past the right edge.
        try:
            album_left = (
                self.album_menu_btn.geometry().left()
                if getattr(self, "album_menu_btn", None)
                else 5
            )
        except RuntimeError:
            album_left = 5
        max_track_width = max(80, window_width - album_left - 4)
        track_width = max(track_text_width_with_padding, 80)
        track_width = min(track_width, max_track_width)
        self.track_menu_btn.setMinimumWidth(min(80, track_width))
        self.track_menu_btn.setFixedWidth(track_width)
        self.track_menu_btn.updateGeometry()
        # Force layout to re-run so track button gets its new size (layout may have run in resizeEvent before we set width)
        layout = self.layout()
        if layout:
            layout.invalidate()
            layout.activate()
        
        # Update album button width (top row)
        if hasattr(self, 'album_menu_btn'):
            # Album button is in top row, fixed width based on text
            album_text = self.album_menu_btn.text()
            font_metrics = self._nano_nav_button_font_metrics(self.album_menu_btn)
            album_text_width = font_metrics.horizontalAdvance(album_text)
            # Add padding: left 6px + right 8px (match paint text_rect so last character isn't clipped); add icon space when album info available
            icon_space_album = (16 + 4) if album_nav_info_icon_eligible(self) else 0
            album_text_width_with_padding = album_text_width + 6 + 8 + icon_space_album
            
            # Calculate maximum width for album button - prevent overflow past right chrome
            progress_row_width = left_controls_width
            right_side_width = 6 + 18 + 4  # track_info_container left margin + track_info_btn + right padding
            spacing_between = 4  # Spacing between progress row and track button
            minimal_gap = 1
            # Max album width: available - progress row - right side - spacing - gap
            max_album_width = available_width - progress_row_width - right_side_width - spacing_between - minimal_gap
            
            # Set fixed width for album button based on text
            # Limit to max width - text will be clipped by paint event if too long (same as track button)
            album_width = max(album_text_width_with_padding, 60)  # Minimum 60px
            # Limit to max width - if text is too long, it will be clipped
            album_width = min(album_width, max_album_width)  # Don't exceed calculated max
            
            self.album_menu_btn.setFixedWidth(album_width)
        self.album_menu_btn.updateGeometry()
        # Update external album info button visibility: show only when album button text is covered by window controls
        self._update_nano_album_info_button_visibility()
        # Update external track info button visibility: show only when track button text is covered by info zone
        self._update_nano_track_info_button_visibility()
    
    def _album_menu_btn_overlaps_right_controls_strip(self):
        """True when the album button extends under the right strip (same geometry as album-info coverage)."""
        if not hasattr(self, 'album_menu_btn') or not hasattr(self, 'right_buttons_container'):
            return False
        try:
            album_btn_right = self.album_menu_btn.geometry().right()
            container_left = self.right_buttons_container.geometry().left()
            return (album_btn_right - container_left) > 0
        except Exception:
            return False

    def _nano_keyboard_focus_ring_active(self, w):
        """True when ``w`` has Tab/arrow keyboard focus ring (``KeyboardFocusApplication`` dynamic property)."""
        try:
            if w is None or not w.hasFocus():
                return False
            kb = w.property("keyboardFocus")
            return kb is True or str(kb).lower() == "true"
        except RuntimeError:
            return False

    def _nano_soft_hover_qcolor(self):
        """House-style soft hover fill (text_primary @ ~10% alpha)."""
        tp = getattr(self, "_theme_text_primary", "#e0e0e0") or "#e0e0e0"
        try:
            h = tp.lstrip("#")[:6]
            r, g, b = int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16)
        except (ValueError, IndexError):
            r, g, b = 224, 224, 224
        return QColor(r, g, b, 26)

    def _nano_paint_soft_hover_fill(self, painter, rect, radius=3):
        """Draw soft hover fill instead of an accent outline (nano album/track overlays)."""
        if rect is None or not rect.isValid():
            return
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(self._nano_soft_hover_qcolor())
        painter.drawRoundedRect(rect, radius, radius)

    def _nano_sync_album_outline_overlay_after_input(self):
        """Show overlay only when album row may draw an outline; hide when idle.

        Avoids QPainter.CompositionMode_Clear on full-window translucent children (can blank the whole nano
        window on Windows) and avoids stale outline pixels without needing a buffer clear."""
        ov = getattr(self, "_nano_album_combined_outline_overlay", None)
        btn = getattr(self, "album_menu_btn", None)
        if not ov or not btn:
            return
        try:
            active = btn.underMouse() or self._nano_keyboard_focus_ring_active(btn)
            if not active:
                ov.hide()
                return
            ov.show()
            ov.raise_()
            ov.update()
        except RuntimeError:
            pass

    def _nano_sync_track_outline_overlay_after_input(self):
        ov = getattr(self, "_nano_track_combined_outline_overlay", None)
        btn = getattr(self, "track_menu_btn", None)
        if not ov or not btn:
            return
        try:
            active = btn.underMouse() or self._nano_keyboard_focus_ring_active(btn)
            if not active:
                ov.hide()
                return
            ov.show()
            ov.raise_()
            ov.update()
        except RuntimeError:
            pass

    def _album_suppress_native_hover_bevel_for_nano_paint(self):
        """Strip native hover bevel when overlay draws album outline (mouse or keyboard)."""
        btn = getattr(self, "album_menu_btn", None)
        if not btn:
            return False
        try:
            active = btn.underMouse() or self._nano_keyboard_focus_ring_active(btn)
        except RuntimeError:
            return False
        if not active:
            return False
        if getattr(self, "_album_info_btn_wrapper", None) and self._album_info_btn_wrapper.isVisible():
            return True
        if self._album_menu_btn_overlaps_right_controls_strip():
            return True
        return False

    def _track_suppress_native_hover_bevel_for_nano_paint(self):
        """Strip native hover bevel when overlay draws track outline (combined or solo overlap)."""
        btn = getattr(self, "track_menu_btn", None)
        if not btn:
            return False
        try:
            active = btn.underMouse() or self._nano_keyboard_focus_ring_active(btn)
        except RuntimeError:
            return False
        if not active:
            return False
        if (
            getattr(self, "track_info_container", None)
            and self.track_info_container.isVisible()
            and getattr(self, "track_info_btn", None)
            and self.track_info_btn.isVisible()
        ):
            return True
        if self._track_menu_btn_overlaps_info_zone():
            return True
        return False

    def _nano_album_internal_info_icon_keyboard_eligible(self):
        """In-button ℹ is keyboard-reachable when external strip is hidden and the icon is not under the controls."""
        if getattr(self, "_album_track_buttons_loading", False):
            return False
        if not album_nav_info_icon_eligible(self):
            return False
        w = getattr(self, "_album_info_btn_wrapper", None)
        if w is not None and w.isVisible():
            return False
        if self._nano_album_internal_info_icon_obscured_by_right_strip():
            return False
        return True

    def _nano_track_internal_info_icon_keyboard_eligible(self):
        """In-button ℹ is keyboard-reachable when external track info strip is not shown."""
        if getattr(self, "_album_track_buttons_loading", False):
            return False
        if not getattr(self, "_current_track_info", None):
            return False
        c = getattr(self, "track_info_container", None)
        if c is not None and c.isVisible():
            ti = getattr(self, "track_info_btn", None)
            if ti is not None and ti.isVisible():
                return False
        return True

    def _nano_track_internal_info_icon_rect_track(self):
        """Track button-local ℹ rect; must match ``paint_track_with_clipping`` (full-text end, not visible clip)."""
        btn = getattr(self, "track_menu_btn", None)
        if not btn or not getattr(self, "_current_track_info", None):
            return None
        if getattr(self, "_album_track_buttons_loading", False):
            return None
        if self._nano_track_external_info_strip_visible():
            return None
        icon_column_width = 16
        icon_gap = 4
        icon_space = icon_column_width + icon_gap
        text_rect = btn.rect().adjusted(6, 2, -(4 + icon_space), -2)
        text = btn.text()
        font = QFont(btn.font())
        font.setPixelSize(11)
        fm = QFontMetrics(font)
        actual_text_width = fm.horizontalAdvance(text)
        icon_x = text_rect.left() + actual_text_width + icon_gap
        icon_rect = QRect(icon_x, text_rect.top(), icon_column_width, text_rect.height())
        return icon_rect

    def _nano_nav_menu_btn_clear_info_subfocus_on_press_outside_icon(self, button, event, *, is_album: bool):
        if event.type() != QEvent.Type.MouseButtonPress or event.button() != Qt.MouseButton.LeftButton:
            return
        attr = "_album_nav_info_subfocus" if is_album else "_track_nav_info_subfocus"
        rect = (
            self._nano_album_internal_info_icon_rect_album()
            if is_album
            else self._nano_track_internal_info_icon_rect_track()
        )
        if rect is None:
            setattr(self, attr, False)
            return
        if not rect.contains(event.pos()):
            setattr(self, attr, False)

    def _nano_nav_menu_btn_info_subfocus_event(self, button, event, *, is_album: bool):
        """Left/Right between label and in-button ℹ; Enter/Space opens info when subfocus (like regular mode)."""
        attr = "_album_nav_info_subfocus" if is_album else "_track_nav_info_subfocus"
        eligible = (
            self._nano_album_internal_info_icon_keyboard_eligible()
            if is_album
            else self._nano_track_internal_info_icon_keyboard_eligible()
        )
        if event.type() == QEvent.Type.FocusIn:
            record_nav_button_focus_event(button, event)
            setattr(self, attr, False)
            return False
        if event.type() == QEvent.Type.FocusOut:
            setattr(self, attr, False)
            return False
        if event.type() == QEvent.Type.KeyPress and isinstance(event, QKeyEvent):
            if not button.hasFocus():
                return False
            if not eligible:
                if getattr(self, attr, False):
                    setattr(self, attr, False)
                    button.update()
                return False
            if event.modifiers() != Qt.KeyboardModifier.NoModifier:
                return False
            k = event.key()
            ld = button.layoutDirection()
            toward_info = Qt.Key.Key_Right if ld == Qt.LayoutDirection.LeftToRight else Qt.Key.Key_Left
            toward_main = Qt.Key.Key_Left if ld == Qt.LayoutDirection.LeftToRight else Qt.Key.Key_Right
            sub = bool(getattr(self, attr, False))
            if k == toward_info:
                setattr(self, attr, True)
                button.update()
                if is_album:
                    self._nano_sync_album_outline_overlay_after_input()
                else:
                    self._nano_sync_track_outline_overlay_after_input()
                event.accept()
                return True
            if k == toward_main:
                setattr(self, attr, False)
                button.update()
                if is_album:
                    self._nano_sync_album_outline_overlay_after_input()
                else:
                    self._nano_sync_track_outline_overlay_after_input()
                event.accept()
                return True
            if k in (Qt.Key.Key_Space, Qt.Key.Key_Return, Qt.Key.Key_Enter):
                if sub:
                    if is_album:
                        self._nano_open_album_info_from_nav_keyboard(button)
                    else:
                        self._nano_open_track_info_from_nav_keyboard(button)
                    event.accept()
                    return True
        return False

    def _nano_open_album_info_from_nav_keyboard(self, button=None):
        btn = button or getattr(self, "album_menu_btn", None)
        if not btn or not self._nano_album_internal_info_icon_keyboard_eligible():
            return
        r = self._nano_album_internal_info_icon_rect_album()
        if r is None:
            return
        self._show_nano_album_info_popup(
            anchor_widget=btn,
            global_pos=btn.mapToGlobal(r.center()),
            keyboard_refocus_widget=btn,
        )

    def _on_nano_cover_info_clicked(self):
        """Cover overlay info only: Album tab when showing cover art, Artist tab when showing artist photo."""
        pw = getattr(self, "parent_window", None)
        if pw is None or not getattr(pw, "web_view", None):
            pw = self.window() if (hasattr(self, "window") and callable(self.window)) else pw
        if not pw:
            return
        anchor = getattr(self, "nano_cover_info_btn", None)
        kb_ref = anchor if (anchor and anchor.property("keyboardFocus") is True) else None
        if bool(getattr(pw, "_regular_mode_showing_artist", False)):
            self._show_nano_cover_artist_info_popup(
                anchor_widget=anchor, main_win=pw, keyboard_refocus_widget=kb_ref
            )
        else:
            self._show_nano_album_info_popup(anchor_widget=anchor, keyboard_refocus_widget=kb_ref)

    def _show_nano_cover_artist_info_popup(
        self, anchor_widget=None, main_win=None, global_pos=None, keyboard_refocus_widget=None
    ):
        """Open Album/Artist/Support popup on Artist tab (same flow as fan account menu > Artist Info)."""
        win = main_win or getattr(self, "parent_window", None)
        if not win or not hasattr(win, "get_artist_bio_from_fan_runner"):
            return
        if global_pos is None:
            if anchor_widget is not None:
                global_pos = anchor_widget.mapToGlobal(anchor_widget.rect().bottomLeft())
            else:
                global_pos = self.mapToGlobal(self.rect().center())
        try:
            popup = getattr(win, "_album_artist_support_popup", None)
            if popup and popup.isVisible():
                current_tab = getattr(popup, "_stack", None) and popup._stack.currentIndex()
                if current_tab == AlbumArtistSupportPopup.TAB_ARTIST:
                    popup.hide_popup()
                    return
                popup.switch_to_artist_tab()
                return
        except RuntimeError:
            pass
        current_url = ""
        if getattr(win, "web_view", None) and win.web_view.url():
            current_url = win.web_view.url().toString().strip()
        if not current_url:
            return
        album_info = getattr(self, "_current_album_info", None)
        supported_by_html = getattr(self, "_current_supported_by_html", None)

        def on_bio(bio_dict):
            if not bio_dict:
                return
            img_url = (bio_dict.get("bioImageUrl") or "").strip()

            def show_popup(path=None):
                if not getattr(win, "_album_artist_support_popup", None):
                    win._album_artist_support_popup = AlbumArtistSupportPopup(win)
                popup = win._album_artist_support_popup
                popup.show_artist_info(
                    bio_dict,
                    path,
                    global_pos,
                    album_info=album_info,
                    supported_by_html=supported_by_html,
                    keyboard_refocus_widget=keyboard_refocus_widget,
                )
                self._album_artist_support_popup = popup

            if img_url and hasattr(win, "get_or_download_artist_bio_pic"):
                win.get_or_download_artist_bio_pic(img_url, lambda p: show_popup(p))
            else:
                show_popup(None)

        win.get_artist_bio_from_fan_runner(current_url, on_bio)

    def _show_nano_album_info_popup(self, anchor_widget=None, global_pos=None, keyboard_refocus_widget=None):
        main_win = getattr(self, "parent_window", None)
        if not main_win or not getattr(main_win, "web_view", None):
            main_win = self.window() if (hasattr(self, "window") and callable(self.window)) else main_win
        if not main_win:
            return
        if global_pos is None:
            if anchor_widget is not None:
                global_pos = anchor_widget.mapToGlobal(anchor_widget.rect().bottomLeft())
            else:
                global_pos = self.mapToGlobal(self.rect().center())
        show_album = getattr(main_win, "show_album_info_popup_at_global_pos", None) if main_win else None
        if callable(show_album):
            show_album(
                global_pos,
                self._current_album_info,
                cached_supported_by_html=getattr(self, "_current_supported_by_html", None),
                on_done=None,
                keyboard_refocus_widget=keyboard_refocus_widget,
            )
            self._album_artist_support_popup = getattr(main_win, "_album_artist_support_popup", None)

    def _nano_open_track_info_from_nav_keyboard(self, button=None):
        btn = button or getattr(self, "track_menu_btn", None)
        if not btn or not self._nano_track_internal_info_icon_keyboard_eligible():
            return
        r = self._nano_track_internal_info_icon_rect_track()
        if r is None:
            return
        global_pos = btn.mapToGlobal(r.center())
        formatted_info, link_map = TrackInfoPopup._extract_links_and_format_info(self._current_track_info)
        if not formatted_info:
            return
        playing_track_name = getattr(self, "_current_track_title", None)
        kb_ref = btn
        if not hasattr(self, "_track_info_popup") or not self._track_info_popup:
            popup_parent, _ = _resolve_popup_parent_and_palette(btn, owner=self)
            self._track_info_popup = TrackInfoPopup(popup_parent)
        try:
            self._track_info_popup._link_map = link_map
        except RuntimeError:
            self._track_info_popup = None
            popup_parent, _ = _resolve_popup_parent_and_palette(btn, owner=self)
            self._track_info_popup = TrackInfoPopup(popup_parent)
            self._track_info_popup._link_map = link_map
        try:
            if self._track_info_popup.isVisible():
                unescaped = html.unescape(formatted_info)
                normalized_formatted = re.sub(
                    r"\s+",
                    " ",
                    unescaped.replace("&nbsp;", " ").replace("&nbsp", " ").strip(),
                )
                popup = self._track_info_popup
                if getattr(popup, "_current_text", None) == normalized_formatted or (
                    getattr(popup, "title_label", None) and popup.title_label.text() == "Track Info"
                ):
                    self._track_info_popup.hide_popup()
                    return
                self._track_info_popup.hide_popup()
                QTimer.singleShot(
                    50,
                    lambda p=self._track_info_popup, fi=formatted_info, gp=global_pos, kbr=kb_ref, tn=playing_track_name: p.show_info(
                        fi, gp, "Track Info", keyboard_refocus_widget=kbr, track_name=tn
                    ),
                )
            else:
                self._track_info_popup.show_info(
                    formatted_info,
                    global_pos,
                    "Track Info",
                    keyboard_refocus_widget=kb_ref,
                    track_name=playing_track_name,
                )
        except RuntimeError:
            self._track_info_popup = None
            popup_parent, _ = _resolve_popup_parent_and_palette(btn, owner=self)
            self._track_info_popup = TrackInfoPopup(popup_parent)
            self._track_info_popup._link_map = link_map
            self._track_info_popup.show_info(
                formatted_info,
                global_pos,
                "Track Info",
                keyboard_refocus_widget=kb_ref,
                track_name=playing_track_name,
            )

    def _nano_album_internal_info_icon_rect_album(self):
        """In-album info icon rect in album_menu_btn coordinates; must match paint_album_with_clipping."""
        if not getattr(self, 'album_menu_btn', None):
            return None
        if not album_nav_info_icon_eligible(self):
            return None
        if getattr(self, '_album_track_buttons_loading', False):
            return None
        if self._nano_album_external_info_strip_visible():
            return None
        btn = self.album_menu_btn
        icon_column_width = 16
        icon_gap = 4
        icon_space = icon_column_width + icon_gap
        layout_rect = btn.rect().adjusted(6, 2, -(8 + icon_space), -2)
        font = QFont(btn.font())
        font.setPixelSize(11)
        fm = QFontMetrics(font)
        actual_text_width = fm.horizontalAdvance(btn.text())
        icon_x = layout_rect.left() + actual_text_width + icon_gap
        return QRect(icon_x, layout_rect.top(), icon_column_width, layout_rect.height())

    def _nano_album_internal_info_icon_obscured_by_right_strip(self):
        """True when the in-button ℹ extends under the window-controls strip (not just when album text does).

        Album can overlap the strip slightly (solo outline) before external info appears (hysteresis); keyboard
        Left/Right to the internal ℹ should still work while the icon is left of the strip."""
        btn = getattr(self, "album_menu_btn", None)
        if btn is None or not hasattr(self, "right_buttons_container"):
            return False
        r = self._nano_album_internal_info_icon_rect_album()
        if r is None:
            return False
        try:
            g = btn.geometry()
            icon_right_nano = g.left() + r.right()
            strip_left = self.right_buttons_container.geometry().left()
            return icon_right_nano > strip_left
        except Exception:
            return False
    
    def _nano_internal_album_info_icon_hover_on_overlay(self):
        """True when the in-button info hover ring should be drawn on the overlay (not clipped by window controls)."""
        if not self._album_menu_btn_overlaps_right_controls_strip():
            return False
        r = self._nano_album_internal_info_icon_rect_album()
        if not r:
            return False
        try:
            pos = self.album_menu_btn.mapFromGlobal(QCursor.pos())
            return r.contains(pos)
        except Exception:
            return False
    
    def _nano_clear_image_viewer_keyboard_emphasis(self):
        """After show/activate, Qt may focus the first tab-stop; clear chrome image viewer focus and return focus to the dialog."""
        btn = getattr(self, "nano_image_viewer_btn", None)
        try:
            if btn and btn.hasFocus():
                btn.clearFocus()
            if self.focusPolicy() != Qt.FocusPolicy.NoFocus:
                self.setFocus(Qt.FocusReason.ActiveWindowFocusReason)
        except RuntimeError:
            pass

    def _apply_nano_tab_order(self):
        """Explicit Tab order: transport → album menu → external album info (if shown) → window controls
        (pin, image viewer, restore, close) → progress → track menu → external track info (if shown)."""
        w = self
        chain = [
            getattr(w, "prev_album_btn", None),
            getattr(w, "prev_track_btn", None),
            getattr(w, "play_pause_btn", None),
            getattr(w, "next_track_btn", None),
            getattr(w, "next_album_btn", None),
            getattr(w, "nano_playlist_btn", None),
            getattr(w, "shuffle_btn", None),
            getattr(w, "repeat_btn", None),
            getattr(w, "volume_btn", None),
            getattr(w, "account_btn", None),
            getattr(w, "nano_settings_btn", None),
            getattr(w, "album_menu_btn", None),
        ]
        ab_info = getattr(w, "album_info_btn", None)
        if ab_info is not None and ab_info.isVisible():
            chain.append(ab_info)
        chain.extend(
            [
                getattr(w, "pin_btn", None),
                getattr(w, "nano_image_viewer_btn", None),
                getattr(w, "restore_btn", None),
                getattr(w, "close_btn", None),
                getattr(w, "progress_bar", None),
                getattr(w, "track_menu_btn", None),
            ]
        )
        tr_info = getattr(w, "track_info_btn", None)
        if tr_info is not None and tr_info.isVisible():
            chain.append(tr_info)
        _nano_chain_widget_tab_order(chain)

    def _nano_focus_row_lists(self):
        """Return (row1, row2) widgets for Up/Down navigation; grouping matches ``_apply_nano_tab_order`` row split."""
        w = self
        row1 = []
        for name in (
            "prev_album_btn",
            "prev_track_btn",
            "play_pause_btn",
            "next_track_btn",
            "next_album_btn",
            "nano_playlist_btn",
            "shuffle_btn",
            "repeat_btn",
            "volume_btn",
            "account_btn",
            "nano_settings_btn",
            "album_menu_btn",
        ):
            x = getattr(w, name, None)
            if x is not None:
                row1.append(x)
        ab_info = getattr(w, "album_info_btn", None)
        if ab_info is not None and ab_info.isVisible():
            row1.append(ab_info)
        for name in ("pin_btn", "nano_image_viewer_btn", "restore_btn", "close_btn"):
            x = getattr(w, name, None)
            if x is not None:
                row1.append(x)
        row2 = []
        pb = getattr(w, "progress_bar", None)
        if pb is not None:
            row2.append(pb)
        tm = getattr(w, "track_menu_btn", None)
        if tm is not None:
            row2.append(tm)
        tr = getattr(w, "track_info_btn", None)
        if tr is not None and tr.isVisible():
            row2.append(tr)
        return row1, row2

    def _update_nano_album_info_button_visibility(self):
        """Show external album info button only when album button text is being covered by the window controls area.
        Uses hysteresis: show when coverage > show_tolerance; hide when coverage <= hide_tolerance (so they act independently).
        Win 11 uses one set of thresholds; Win 7/10 use separate thresholds for alignment differences.
        """
        if not hasattr(self, 'album_info_btn') or not hasattr(self, 'album_menu_btn') or not hasattr(self, 'right_buttons_container'):
            return
        # Separate thresholds per OS: Win 11 vs Win 7/10 (different alignment)
        if getattr(self, '_nano_is_windows_11', True):
            show_tolerance = 10   # px of coverage required before showing external info button
            hide_tolerance = 29   # px of coverage at which to hide (hide before it entirely uncovers)
        else:
            show_tolerance = 10   # Win 7/10: show when covered by more than this
            hide_tolerance = 29   # Win 7/10: hide when covered by this much or less
        try:
            album_btn_right = self.album_menu_btn.geometry().right()
            container_left = self.right_buttons_container.geometry().left()
            coverage = album_btn_right - container_left  # how many px of album button extend into controls area
            is_currently_visible = (hasattr(self, '_album_info_btn_wrapper') and self._album_info_btn_wrapper and
                                    self._album_info_btn_wrapper.isVisible())
            has_album_nav = album_nav_info_icon_eligible(self)
            # Hysteresis: if visible, hide when coverage <= hide_tolerance OR album row not loaded; if hidden, show when covered and loaded
            if is_currently_visible:
                if coverage <= hide_tolerance or not has_album_nav:
                    self.album_info_btn.hide()
                    if hasattr(self, '_album_info_btn_wrapper') and self._album_info_btn_wrapper:
                        self._album_info_btn_wrapper.hide()
                    self._nano_sync_album_outline_overlay_after_input()
                    # Shrink container minimum so spacing stays same without info button
                    if hasattr(self, 'right_buttons_container') and hasattr(self, '_nano_win_ctrl_min_width'):
                        self.right_buttons_container.setMinimumWidth(self._nano_win_ctrl_min_width)
                # else keep visible (covered and has_album_info)
            else:
                if coverage > show_tolerance and has_album_nav:
                    if hasattr(self, '_album_info_btn_wrapper') and self._album_info_btn_wrapper:
                        self._album_info_btn_wrapper.show()
                    self.album_info_btn.show()
                    self._nano_sync_album_outline_overlay_after_input()
                    # Grow container minimum so spacing stays same with info button
                    if hasattr(self, 'right_buttons_container') and hasattr(self, '_nano_win_ctrl_min_width_with_info'):
                        self.right_buttons_container.setMinimumWidth(self._nano_win_ctrl_min_width_with_info)
                # else keep hidden
        except Exception as e:
            logger.debug(f"Error updating nano album info button visibility: {e}")
        self._apply_nano_tab_order()

    def _update_nano_track_info_button_visibility(self):
        """Show external track info button only when track button text is covered by the track info area.
        Uses hysteresis: show when coverage > show_tolerance AND has track info; hide when coverage <= hide_tolerance OR when no track info.
        """
        if not hasattr(self, 'track_info_btn') or not hasattr(self, 'track_info_container') or not hasattr(self, 'track_menu_btn'):
            return
        # Info zone = rightmost area where external track info button sits (6 + 18 + 4 px)
        info_zone_width = 6 + 18 + 4
        right_edge = self.width()  # Match _position_nano_track_row: container extends to window edge
        info_zone_left = right_edge - info_zone_width
        show_tolerance = 25   # px of track button extending into info zone before showing
        hide_tolerance = 25  # px at which to hide (hide before track text entirely uncovers)
        try:
            track_btn_right = self.track_menu_btn.geometry().right()
            is_currently_visible = self.track_info_container.isVisible()
            has_track_info = bool(
                not getattr(self, "_album_track_buttons_loading", False)
                and getattr(self, "_current_track_info", None)
            )
            if is_currently_visible:
                if track_btn_right <= info_zone_left + hide_tolerance or not has_track_info:
                    self.track_info_btn.hide()
                    self.track_info_container.hide()
                    self._nano_sync_track_outline_overlay_after_input()
            else:
                if track_btn_right > info_zone_left + show_tolerance and has_track_info:
                    self.track_info_container.show()
                    self.track_info_btn.show()
                    self.track_menu_btn.raise_()
                    self.track_info_container.raise_()  # Container on top so its background covers track text
                    self._nano_sync_track_outline_overlay_after_input()
                    if hasattr(self, '_left_resize_edge') and self._left_resize_edge:
                        self._left_resize_edge.raise_()
                    if hasattr(self, '_right_resize_edge') and self._right_resize_edge:
                        self._right_resize_edge.raise_()
        except Exception as e:
            logger.debug(f"Error updating nano track info button visibility: {e}")
        self._apply_nano_tab_order()

    def _refresh_nano_external_info_visibility_after_restore(self):
        """Refresh album and track external info button visibility after restore from autohide/undock.
        showEvent does not run when window was only moved offscreen; this ensures visibility is correct.
        """
        self._update_nano_album_info_button_visibility()
        self._update_nano_track_info_button_visibility()

    def _clear_autohide_cooldown(self):
        self._autohide_cooldown = False

    def _suppress_autohide_chrome_for_os_minimize(self):
        """Hide hotspot + sliver immediately and ignore mouse hits while taskbar-minimized (defer timer can run later)."""
        ha = getattr(self, "_autohide_hover_area", None)
        if ha:
            try:
                ha.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
                ha.hide()
            except RuntimeError:
                pass
        sl = getattr(self, "_autohide_sliver", None)
        if sl:
            try:
                sl.hide_sliver(immediate=True)
            except Exception:
                pass

    def _schedule_autohide_hover_update_deferred(self):
        self._autohide_hover_defer_timer.stop()
        self._autohide_hover_defer_timer.start(0)

    def _nano_show_phase_0_begin(self):
        self.activateWindow()
        self._update_track_info()
        QTimer.singleShot(0, self._nano_clear_image_viewer_keyboard_emphasis)

    def _nano_show_phase_50(self):
        if hasattr(self, '_extend_container_width'):
            self._extend_container_width()
        self._update_progress_bar_width()
        self._position_nano_track_row()
        self._update_nano_album_info_button_visibility()
        self._update_nano_track_info_button_visibility()
        if getattr(self, '_nano_track_combined_outline_overlay', None):
            self._nano_track_combined_outline_overlay.raise_()
        if getattr(self, '_nano_album_combined_outline_overlay', None):
            self._nano_album_combined_outline_overlay.raise_()

    def _nano_show_phase_100_one_time_resize(self):
        if not self._one_time_resize_done:
            self._perform_one_time_resize_trick()

    def _nano_show_phase_200(self):
        self._update_nano_album_info_button_visibility()
        self._update_nano_track_info_button_visibility()

    def _nano_show_phase_500(self):
        self._update_nano_album_info_button_visibility()
        self._update_nano_track_info_button_visibility()
        self._update_cover_art()
        if hasattr(self, "sync_cover_display_source"):
            self.sync_cover_display_source()

    def _check_nano_dock_on_startup(self):
        screen = QApplication.primaryScreen()
        if not screen:
            return
        screen_geometry = screen.availableGeometry()
        window_geometry = self.frameGeometry()
        dist_to_top = abs(window_geometry.top() - screen_geometry.top())
        dist_to_bottom = abs(window_geometry.bottom() - screen_geometry.bottom())
        if dist_to_top < self._snap_threshold and dist_to_top <= dist_to_bottom:
            top_y = screen_geometry.top() - self._dock_flush_offset
            self.move(window_geometry.left(), top_y)
            self._docked_edge = 'top'
            self._docked_y_position = top_y
            if self.nano_autohide_when_docked:
                self._autohide_timer.start()
            self._request_full_width_sliver_ignition()
            self._schedule_autohide_hover_update_deferred()
            self._bump_autohide_enable_grace_for_redock()
        elif dist_to_bottom < self._snap_threshold:
            bottom_y = screen_geometry.bottom() - window_geometry.height() + self._dock_flush_offset
            self.move(window_geometry.left(), bottom_y)
            self._docked_edge = 'bottom'
            self._docked_y_position = bottom_y
            if self.nano_autohide_when_docked:
                self._autohide_timer.start()
            self._request_full_width_sliver_ignition()
            self._schedule_autohide_hover_update_deferred()
            self._bump_autohide_enable_grace_for_redock()

    def _run_nano_resize_batch(self):
        self._update_progress_bar_width()
        self._update_button_widths()
        self._position_nano_track_row()
        self._update_nano_album_info_button_visibility()
        self._update_nano_track_info_button_visibility()
        if hasattr(self, '_extend_container_width'):
            self._extend_container_width()
        if getattr(self, '_nano_album_combined_outline_overlay', None):
            self._nano_album_combined_outline_overlay.setGeometry(self.rect())
            self._nano_album_combined_outline_overlay.raise_()
        if getattr(self, '_nano_track_combined_outline_overlay', None):
            self._nano_track_combined_outline_overlay.setGeometry(self.rect())
            self._nano_track_combined_outline_overlay.raise_()

    def _apply_deferred_nano_metadata_layout(self):
        if hasattr(self, '_update_nano_album_info_button_visibility'):
            self._update_nano_album_info_button_visibility()
        if hasattr(self, '_update_nano_track_info_button_visibility'):
            self._update_nano_track_info_button_visibility()
        if getattr(self, '_nano_metadata_defer_needs_button_widths', False):
            self._update_button_widths()
            self._nano_metadata_defer_needs_button_widths = False
        if getattr(self, 'album_menu_btn', None):
            self.album_menu_btn.update()
        if getattr(self, 'track_menu_btn', None):
            self.track_menu_btn.update()
    
    def showEvent(self, event):
        """Handle window show: layout/theme/cover, phased layout updates, dock/autohide, autohide hover/sliver."""
        super().showEvent(event)
        if self.parent_window and hasattr(self.parent_window, "get_palette"):
            self.apply_theme_styles()
        if hasattr(self, 'cover_art_label'):
            self.cover_art_label.setFixedHeight(self.height())
        
        # Update loading widget position and size to match cover art
        if hasattr(self, 'cover_art_loading_widget') and self.cover_art_loading_widget:
            self.cover_art_loading_widget.setGeometry(0, 0, self.cover_art_label.width(), self.cover_art_label.height())
        
        # Force layout activation FIRST to ensure all widget sizes are calculated
        # This is critical - without this, expanding widgets (like our buttons) may have
        # incorrect rect() values in their paint events
        layout = self.layout()
        if layout:
            layout.activate()  # Force layout to calculate all widget sizes immediately
        
        # Use processEvents to ensure window has valid size before calculating
        QApplication.processEvents()
        
        # Now update button widths based on the activated layout
        self._update_button_widths()
        # Position track row immediately so track overlay has correct geometry on first paint (album row is in layout; track row is manual)
        self._update_progress_bar_width()
        self._position_nano_track_row()
        
        # Phased layout updates (reusable single-shot timers; avoids per-show QTimer.singleShot allocations)
        self._nano_show_timer_0.start(0)
        self._nano_show_timer_50.start(50)
        if not self._one_time_resize_done:
            self._nano_show_timer_100.start(100)
        self._nano_show_timer_200.start(200)
        self._nano_show_timer_500.start(500)
        QTimer.singleShot(0, self._nano_clear_image_viewer_keyboard_emphasis)
        QTimer.singleShot(0, self._apply_windows_taskbar_minimize_native)

        # Check if URL is currently loading and show loading animation
        self._check_and_show_loading_animation()

        # --- Autohide / dock / repeat overlay (was a second showEvent; merged so layout path above actually runs) ---
        if hasattr(self, 'parent_window') and self.parent_window:
            if hasattr(self.parent_window, 'playlist_sidebar') and self.parent_window.playlist_sidebar:
                repeat_mode = getattr(self.parent_window.playlist_sidebar, 'repeat_mode', 0)
                if hasattr(self, '_update_repeat_overlay_nano'):
                    self._update_repeat_overlay_nano(repeat_mode)
        
        if hasattr(self, 'cover_art_label') and self.cover_art_label:
            self.cover_art_label.show()

        # showEvent also runs on OS minimize/restore. Do not clear autohidden state or saved pre-hide
        # geometry while still autohidden+docked — that prevents changeEvent from revealing from taskbar.
        _skip_autohide_geometry_reset = self.isMinimized() or (
            getattr(self, "_is_autohidden", False)
            and self._docked_edge
            and self.nano_autohide_when_docked
        )
        if not _skip_autohide_geometry_reset:
            self._is_autohidden = False
            screen = QApplication.primaryScreen()
            if screen:
                screen_geometry = screen.geometry()
                current_pos = self.pos()
                window_height = self.height()
                sliver_size = 2
                
                is_off_screen = current_pos.x() > screen_geometry.right() + 1000
                is_in_sliver = False
                
                if self._docked_edge == 'top':
                    expected_sliver_y = screen_geometry.top() - window_height + sliver_size
                    is_in_sliver = abs(current_pos.y() - expected_sliver_y) < 5
                elif self._docked_edge == 'bottom':
                    expected_sliver_y = screen_geometry.bottom() - sliver_size
                    is_in_sliver = abs(current_pos.y() - expected_sliver_y) < 5
                
                if is_off_screen or is_in_sliver:
                    self.setWindowOpacity(1.0)
                    if hasattr(self, '_autohide_saved_pos') and self._autohide_saved_pos is not None:
                        self.move(self._autohide_saved_pos)
                        self._autohide_saved_pos = None
                    elif self._docked_edge and self._docked_y_position is not None:
                        if self._docked_edge == 'top':
                            self.move(self.x(), screen_geometry.top() - self._dock_flush_offset)
                            self._docked_y_position = screen_geometry.top() - self._dock_flush_offset
                        elif self._docked_edge == 'bottom':
                            bottom_y = screen_geometry.bottom() - self.height() + self._dock_flush_offset
                            self.move(self.x(), bottom_y)
                            self._docked_y_position = bottom_y
                    else:
                        if self.parent_window:
                            saved_pos = self.parent_window.settings.get("nano_player_position", None)
                            if saved_pos and len(saved_pos) == 2:
                                saved_pos_point = QPoint(saved_pos[0], saved_pos[1])
                                screen_at = QApplication.screenAt(saved_pos_point)
                                if screen_at:
                                    self.move(saved_pos_point)
                                else:
                                    screens = QApplication.screens()
                                    target_screen = None
                                    min_distance = float('inf')
                                    
                                    for s in screens:
                                        screen_geom = s.geometry()
                                        screen_center = screen_geom.center()
                                        distance = ((saved_pos_point.x() - screen_center.x()) ** 2 + 
                                                   (saved_pos_point.y() - screen_center.y()) ** 2) ** 0.5
                                        if distance < min_distance:
                                            min_distance = distance
                                            target_screen = s
                                    
                                    if not target_screen:
                                        target_screen = QApplication.primaryScreen()
                                    
                                    target_geometry = target_screen.availableGeometry()
                                    clamp_x = max(target_geometry.left(), min(saved_pos_point.x(), target_geometry.right() - self.width()))
                                    clamp_y = max(target_geometry.top(), min(saved_pos_point.y(), target_geometry.bottom() - self.height()))
                                    self.move(clamp_x, clamp_y)
                            else:
                                self.move(
                                    screen_geometry.center().x() - self.width() // 2,
                                    screen_geometry.center().y() - self.height() // 2
                                )
        
        if hasattr(self, '_autohide_saved_pos') and not _skip_autohide_geometry_reset:
            self._autohide_saved_pos = None
        
        if not self._docked_edge:
            self._dock_check_timer.stop()
            self._dock_check_timer.start(100)
        
        self._autohide_cooldown = True
        self._autohide_cooldown_timer.stop()
        self._autohide_cooldown_timer.start(2000)
        
        if self._docked_edge and self.nano_autohide_when_docked:
            self._request_full_width_sliver_ignition()
            self._schedule_autohide_hover_update_deferred()
    
    def _update_progress_bar_width(self):
        """Update progress row container width to match control buttons (time + progress bar fit under play controls)."""
        if not hasattr(self, 'progress_row_container') or not hasattr(self, 'prev_album_btn'):
            return
        
        try:
            # Right edge = last play-control button (settings button; was volume before we added settings)
            right_btn = getattr(self, 'nano_settings_btn', None) or getattr(self, 'volume_btn', None)
            if (right_btn and right_btn.isVisible() and
                hasattr(self, 'prev_album_btn') and self.prev_album_btn.isVisible()):
                # Get the right edge of the last control button
                right_edge = right_btn.geometry().right()
                # Get the left edge of the first button (prev_album_btn)
                prev_left = self.prev_album_btn.geometry().left()
                # Progress row (elapsed | bar | remaining) spans same width as player controls
                # Never go below minimum so track button stays aligned with album button when window is resized smaller
                buttons_width = max(right_edge - prev_left, getattr(self, '_progress_row_min_width', 229))
                if buttons_width > 0:
                    self.progress_row_container.setFixedWidth(buttons_width)
                    self.progress_row_container.updateGeometry()
                    if hasattr(self, '_progress_row_wrapper'):
                        wrapper_width = buttons_width + 4
                        self._progress_row_wrapper.setFixedWidth(wrapper_width)
                        self._progress_row_wrapper.setMinimumWidth(max(wrapper_width, self._progress_row_min_width + 4))
                        self._progress_row_wrapper.updateGeometry()
                    return
        except Exception as e:
            logger.debug(f"Error calculating progress bar width from geometry: {e}")
        
        # Fallback: use same width as control row (10 * 22px + 9 * 1px spacing = 229px)
        buttons_width = getattr(self, '_progress_row_min_width', 10 * 22 + 9 * 1)
        if hasattr(self, 'progress_row_container'):
            self.progress_row_container.setFixedWidth(buttons_width)
            self.progress_row_container.updateGeometry()
            if hasattr(self, '_progress_row_wrapper'):
                wrapper_width = buttons_width + 4
                self._progress_row_wrapper.setFixedWidth(wrapper_width)
                self._progress_row_wrapper.setMinimumWidth(max(wrapper_width, self._progress_row_min_width + 4))
                self._progress_row_wrapper.updateGeometry()
    
    def _position_nano_track_row(self):
        """Position track button and track info container manually so track button's left edge is fixed to album button (layout cannot move it)."""
        if not (hasattr(self, 'album_menu_btn') and self.album_menu_btn and
                hasattr(self, 'track_menu_btn') and self.track_menu_btn and
                hasattr(self, 'track_info_container') and self.track_info_container and
                hasattr(self, '_progress_row_wrapper') and self._progress_row_wrapper):
            return
        try:
            # Album and track buttons are both children of self - same coordinate system
            album_left = self.album_menu_btn.geometry().left()
            wrapper_geo = self._progress_row_wrapper.geometry()
            bottom_y = wrapper_geo.top()
            row_height = wrapper_geo.height()
            track_width = self.track_menu_btn.width() or self.track_menu_btn.sizeHint().width() or self.track_menu_btn.minimumWidth() or 80
            self.track_menu_btn.setGeometry(album_left, bottom_y, track_width, row_height)
            # Position container to window right edge; 4px right padding for slight inset
            right_edge = self.width()
            # Container only in rightmost strip: 6px left + 18px button + 4px right = 28px
            info_zone_width = 6 + 18 + 4
            info_width = min(info_zone_width, max(0, right_edge - album_left))
            info_left = right_edge - info_width
            self.track_info_container.setGeometry(info_left, bottom_y, info_width, row_height)
            self.track_menu_btn.show()
            self.track_info_container.show()
            self.track_menu_btn.raise_()
            self.track_info_container.raise_()  # Container on top so its #2b2b2b background covers track text (matches album row)
            # Set overlay geometry to full nano rect (fixes cut-off before first resize)
            if getattr(self, '_nano_album_combined_outline_overlay', None):
                self._nano_album_combined_outline_overlay.setGeometry(self.rect())
            if getattr(self, '_nano_track_combined_outline_overlay', None):
                self._nano_track_combined_outline_overlay.setGeometry(self.rect())
                self._nano_track_combined_outline_overlay.raise_()
            # Keep resize edges on top so user can still drag
            if hasattr(self, '_left_resize_edge') and self._left_resize_edge:
                self._left_resize_edge.raise_()
            if hasattr(self, '_right_resize_edge') and self._right_resize_edge:
                self._right_resize_edge.raise_()
            # Show/hide external track info button only when track text is covered by info zone
            self._update_nano_track_info_button_visibility()
            # Re-raise overlays so they stay on top after any visibility/raise in the batch
            if getattr(self, '_nano_track_combined_outline_overlay', None):
                self._nano_track_combined_outline_overlay.raise_()
            if getattr(self, '_nano_album_combined_outline_overlay', None):
                self._nano_album_combined_outline_overlay.raise_()
        except Exception as e:
            logger.debug(f"Error positioning nano track row: {e}")
    
    def resizeEvent(self, event):
        """Handle window resize - update edge widget positions."""
        # Force progress row + wrapper to minimum width before layout runs so track button stays aligned with album button
        self._update_progress_bar_width()
        super().resizeEvent(event)
        self._apply_nano_window_rounding()
        self._update_resize_edge_positions()
        # Ensure edge widgets stay on top after resize
        if hasattr(self, '_left_resize_edge') and self._left_resize_edge:
            self._left_resize_edge.raise_()
        if hasattr(self, '_right_resize_edge') and self._right_resize_edge:
            self._right_resize_edge.raise_()
        if getattr(self, '_nano_album_combined_outline_overlay', None):
            self._nano_album_combined_outline_overlay.setGeometry(self.rect())
            self._nano_album_combined_outline_overlay.raise_()
        if getattr(self, '_nano_track_combined_outline_overlay', None):
            self._nano_track_combined_outline_overlay.setGeometry(self.rect())
            self._nano_track_combined_outline_overlay.raise_()
        # Ensure cover art stays visible during resize (prevent it from disappearing)
        if hasattr(self, 'cover_art_label') and self.cover_art_label:
            try:
                self.cover_art_label.setFixedHeight(self.height())
            except Exception:
                pass
            was_visible = self.cover_art_label.isVisible()
            if not was_visible:
                self.cover_art_label.show()
            if hasattr(self, '_current_cover_art_url') and self._current_cover_art_url:
                if (hasattr(self, 'parent_window') and self.parent_window and
                    hasattr(self.parent_window, '_cover_art_cache') and
                    self._current_cover_art_url in self.parent_window._cover_art_cache):
                    self._refresh_nano_cover_from_parent_cache()
        
        # Update button widths based on text content
        self._update_button_widths()
        # Reposition track row + external track info button now (not only in debounced batch).
        # _update_nano_track_info_button_visibility uses track_menu_btn.geometry(); geometry stays stale
        # until _position_nano_track_row runs — album row uses layout, track row is manual (same as showEvent).
        self._position_nano_track_row()
        # Debounced resize batch (reuses _nano_resize_batch_timer; last resize wins)
        self._nano_resize_batch_timer.stop()
        self._nano_resize_batch_timer.start(25)
        # Don't update cover art during resize - nano window height is fixed
        if hasattr(self, 'cover_art_loading_widget') and self.cover_art_loading_widget:
            if hasattr(self, 'cover_art_label') and self.cover_art_label:
                self.cover_art_loading_widget.setGeometry(0, 0, self.cover_art_label.width(), self.cover_art_label.height())
        # Force layout update (don't call processEvents() here to avoid conflicts with manual resize)
        # But ensure cover art stays visible after layout update
        if hasattr(self, 'track_menu_btn') and hasattr(self, 'album_menu_btn'):
            self.updateGeometry()
            # Re-ensure cover art is visible after geometry update
            if hasattr(self, 'cover_art_label') and self.cover_art_label:
                if not self.cover_art_label.isVisible():
                    self.cover_art_label.show()
                if hasattr(self, '_current_cover_art_url') and self._current_cover_art_url:
                    if (hasattr(self, 'parent_window') and self.parent_window and
                        hasattr(self.parent_window, '_cover_art_cache') and
                        self._current_cover_art_url in self.parent_window._cover_art_cache):
                        self._refresh_nano_cover_from_parent_cache()
    
    def eventFilter(self, obj, event):
        """Handle events for window dragging, snapping, album menu delete key, and drag-and-drop."""
        # Handle drag-and-drop on album button
        if hasattr(self, 'album_menu_btn') and obj == self.album_menu_btn:
            if event.type() == QEvent.Type.DragEnter:
                if event.mimeData().hasUrls() or event.mimeData().hasText():
                    event.acceptProposedAction()
                    # Add visual feedback (highlight)
                    self._dragging_over_album_btn = True
                    # Update button style to show highlight (theme accent with alpha)
                    accent_hex = getattr(self, '_theme_accent', '#4a90e2')
                    try:
                        h = accent_hex.lstrip('#')[:6]
                        r, g, b = int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16)
                        rgba_light = f"rgba({r},{g},{b},0.35)"
                        rgba_hover = f"rgba({r},{g},{b},0.5)"
                    except (ValueError, IndexError):
                        rgba_light = "rgba(74, 144, 226, 0.35)"
                        rgba_hover = "rgba(74, 144, 226, 0.5)"
                    highlight_style = (getattr(self, '_original_album_btn_style', '') or '') + f"""
                        QPushButton {{ background-color: {rgba_light} !important; }}
                        QPushButton:hover {{ background-color: {rgba_hover} !important; }}
                    """
                    self.album_menu_btn.setStyleSheet(highlight_style)
                    self.album_menu_btn.update()
                    return True
                else:
                    event.ignore()
                    return True
            elif event.type() == QEvent.Type.DragMove:
                # Keep accepting while dragging over button
                if event.mimeData().hasUrls() or event.mimeData().hasText():
                    event.acceptProposedAction()
                    return True
                else:
                    event.ignore()
                    return True
            elif event.type() == QEvent.Type.DragLeave:
                # Remove visual feedback
                self._dragging_over_album_btn = False
                # Restore original style (remove highlight)
                if hasattr(self, '_original_album_btn_style'):
                    self.album_menu_btn.setStyleSheet(self._original_album_btn_style)
                self.album_menu_btn.update()
                return True
            elif event.type() == QEvent.Type.Drop:
                # Extract all URLs
                urls = []
                if event.mimeData().hasUrls():
                    url_list = event.mimeData().urls()
                    urls = [url.toString() for url in url_list]
                elif event.mimeData().hasText():
                    text = event.mimeData().text().strip()
                    if text:
                        lines = [line.strip() for line in text.split('\n') if line.strip()]
                        urls = lines
                
                if not urls:
                    event.ignore()
                    # Remove visual feedback
                    self._dragging_over_album_btn = False
                    if hasattr(self, '_original_album_btn_style'):
                        self.album_menu_btn.setStyleSheet(self._original_album_btn_style)
                    self.album_menu_btn.update()
                    return True
                
                # Process all URLs - add to playlist (centralized in PlayerWindow)
                if self.parent_window:
                    if hasattr(self.parent_window, 'add_urls_to_playlist'):
                        added_count, skipped_count = self.parent_window.add_urls_to_playlist(urls)
                    else:
                        added_count, skipped_count = (0, len(urls))

                    # Show feedback message
                    if len(urls) > 1:
                        msg = QMessageBox(self)
                        msg.setWindowTitle("Add URLs")
                        if added_count > 0 and skipped_count > 0:
                            msg.setText(f"Added {added_count} URL(s) to playlist.\nSkipped {skipped_count} (duplicates or invalid).")
                        elif added_count > 0:
                            msg.setText(f"Added {added_count} URL(s) to playlist.")
                        else:
                            msg.setText("No URLs added. All were duplicates or invalid.")
                        apply_themed_message_box(msg, parent=self.parent_window or self)
                        msg.exec()
                    elif len(urls) == 1:
                        # Single URL - show tooltip feedback
                        if added_count > 0:
                            message = "URL added to playlist"
                        else:
                            message = "URL not added (duplicate or invalid)"
                        global_pos = self.album_menu_btn.mapToGlobal(self.album_menu_btn.rect().center())
                        QToolTip.showText(global_pos, message, self.album_menu_btn, QRect(), 2000)
                
                # Remove visual feedback
                self._dragging_over_album_btn = False
                if hasattr(self, '_original_album_btn_style'):
                    self.album_menu_btn.setStyleSheet(self._original_album_btn_style)
                self.album_menu_btn.update()
                
                event.acceptProposedAction()
                return True
        
        # Handle delete key in album menu
        if hasattr(self, '_album_list') and obj == self._album_list and event.type() == QEvent.Type.KeyPress:
            if event.key() == Qt.Key.Key_Delete:
                self._delete_selected_albums()
                return True
        
        # Prevent window dragging when interacting with progress bar
        if hasattr(self, 'progress_bar') and obj == self.progress_bar:
            # Let the slider handle all its own events
            return False
        
        # Handle dragging from cover art label
        if hasattr(self, 'cover_art_label') and obj == self.cover_art_label:
            if event.type() == QEvent.Type.MouseButtonPress:
                if event.button() == Qt.MouseButton.LeftButton:
                    # Start dragging from cover art
                    self._drag_position = event.globalPosition().toPoint() - self.frameGeometry().topLeft()
                    if self.parent_window:
                        self.parent_window._is_dragging_nano_player_window = True
                        self.parent_window._nano_player_snapped_during_drag = False
                    return True
            elif event.type() == QEvent.Type.MouseMove:
                # Handle dragging
                if self._drag_position is not None and event.buttons() == Qt.MouseButton.LeftButton:
                    new_pos = event.globalPosition().toPoint() - self._drag_position
                    
                    # If docked, check if user is trying to drag away (undock)
                    if self._docked_edge and self._docked_y_position is not None:
                        screen = QApplication.primaryScreen()
                        if screen:
                            screen_geometry = screen.availableGeometry()
                            # Check if intended Y position is far enough from edge to undock
                            should_undock = False
                            if self._docked_edge == 'top':
                                if abs(new_pos.y() - screen_geometry.top()) > self._snap_threshold * 2:
                                    should_undock = True
                            elif self._docked_edge == 'bottom':
                                window_height = self.height()
                                if abs(new_pos.y() + window_height - screen_geometry.bottom()) > self._snap_threshold * 2:
                                    should_undock = True
                            
                            if should_undock:
                                # Undock and allow normal movement
                                self._undock()
                                self.move(new_pos)
                                # Check for snapping (which may dock again)
                                self._check_snap_to_edges()
                            else:
                                # Still docked - constrain to horizontal movement only
                                self.move(new_pos.x(), self._docked_y_position)
                        else:
                            # No screen info - just constrain to horizontal
                            self.move(new_pos.x(), self._docked_y_position)
                    else:
                        # Normal dragging - allow both X and Y movement
                        self.move(new_pos)
                        # Check for snapping (which may dock)
                        self._check_snap_to_edges()
                    # Snap nano player to nano playlist when close (mirror of main window snapping to detached playlist)
                    # After snapping, update _drag_position so the window stays stuck to the edge (next move = snapped + delta)
                    if self.parent_window and not getattr(self.parent_window, 'nano_playlist_window_linked', False) and not getattr(self.parent_window, '_moving_nano_player_programmatically', False):
                        if hasattr(self.parent_window, '_handle_nano_player_snapping') and self.parent_window._handle_nano_player_snapping():
                            self.parent_window._nano_player_snapped_during_drag = True
                            self._drag_position = event.globalPosition().toPoint() - QPoint(self.x(), self.y())
                    return True
            elif event.type() == QEvent.Type.MouseButtonRelease:
                if event.button() == Qt.MouseButton.LeftButton:
                    if self.parent_window and getattr(self.parent_window, '_nano_player_snapped_during_drag', False) and hasattr(self.parent_window, 'nano_detached_playlist_window') and self.parent_window.nano_detached_playlist_window:
                        pr = self.parent_window.nano_player_window.geometry()
                        plr = self.parent_window.nano_detached_playlist_window.geometry()
                        main_left, main_right = pr.x(), pr.x() + pr.width()
                        main_top, main_bottom = pr.y(), pr.y() + pr.height()
                        pl_left, pl_right = plr.x(), plr.x() + plr.width()
                        pl_top, pl_bottom = plr.y(), plr.y() + plr.height()
                        h_dist = 0
                        v_dist = 0
                        if pl_right < main_left:
                            h_dist = main_left - pl_right
                        elif pl_left > main_right:
                            h_dist = pl_left - main_right
                        if pl_bottom < main_top:
                            v_dist = main_top - pl_bottom
                        elif pl_top > main_bottom:
                            v_dist = pl_top - main_bottom
                        total_dist = (h_dist ** 2 + v_dist ** 2) ** 0.5
                        if total_dist <= self.parent_window._nano_snap_threshold:
                            self.parent_window._toggle_nano_playlist_window_linking(True)
                            self.parent_window._nano_windows_docked = True
                            if hasattr(self.parent_window, '_check_nano_windows_dock_to_screen_edge'):
                                self.parent_window._check_nano_windows_dock_to_screen_edge()
                    if self.parent_window:
                        self.parent_window._nano_player_snapped_during_drag = False
                        self.parent_window._is_dragging_nano_player_window = False
                    self._drag_position = None
                    return True
            return False
        
        # Handle resize edge widgets (check if they exist first and are not None)
        if (hasattr(self, '_left_resize_edge') and self._left_resize_edge is not None and
            hasattr(self, '_right_resize_edge') and self._right_resize_edge is not None and
            (obj == self._left_resize_edge or obj == self._right_resize_edge)):
            if event.type() == QEvent.Type.MouseButtonPress:
                if event.button() == Qt.MouseButton.LeftButton:
                    edge = 'left' if obj == self._left_resize_edge else 'right'
                    self._begin_nano_horizontal_resize(
                        edge, event.globalPosition().toPoint()
                    )
                    return True
            elif event.type() == QEvent.Type.MouseMove:
                if self._nano_horizontal_resize_active():
                    if event.buttons() == Qt.MouseButton.LeftButton:
                        self._apply_nano_horizontal_resize_at_global(
                            event.globalPosition().toPoint()
                        )
                        return True
            elif event.type() == QEvent.Type.MouseButtonRelease:
                if event.button() == Qt.MouseButton.LeftButton:
                    if self._nano_horizontal_resize_active():
                        self._finish_nano_horizontal_resize()
                    return True
            return False
        
        # Handle window dragging and snapping
        if obj == self:
            # Handle mouse events for dragging
            if event.type() == QEvent.Type.MouseButtonPress:
                if event.button() == Qt.MouseButton.LeftButton:
                    # Check if click is on a button, slider, or label - don't drag in that case
                    # EXCEPT: allow dragging from cover art label
                    click_pos = event.position().toPoint()
                    child = self.childAt(click_pos)
                    
                    # Walk up the widget hierarchy to check if we're clicking on a control
                    widget = child
                    while widget:
                        # Allow dragging from cover art label
                        if hasattr(self, 'cover_art_label') and widget == self.cover_art_label:
                            # Start dragging from cover art
                            self._drag_position = event.globalPosition().toPoint() - self.frameGeometry().topLeft()
                            return True
                        if isinstance(widget, (QPushButton, QSlider, QLabel, QListWidget)):
                            # Click is on a control (but not cover art) - don't start dragging
                            return False
                        widget = widget.parentWidget() if hasattr(widget, 'parentWidget') else None
                    
                    # Not on a control - start dragging
                    self._drag_position = event.globalPosition().toPoint() - self.frameGeometry().topLeft()
                    if self.parent_window:
                        self.parent_window._is_dragging_nano_player_window = True
                        self.parent_window._nano_player_snapped_during_drag = False
                    return True
            elif event.type() == QEvent.Type.MouseMove:
                if self._nano_horizontal_resize_active():
                    if event.buttons() & Qt.MouseButton.LeftButton:
                        self._apply_nano_horizontal_resize_at_global(
                            event.globalPosition().toPoint()
                        )
                        return True
                # Handle dragging
                if self._drag_position is not None:
                    # Once dragging has started, continue dragging regardless of what widget we're over
                    # (only check on press, not during move)
                    new_pos = event.globalPosition().toPoint() - self._drag_position
                    
                    # If docked, check if user is trying to drag away (undock)
                    if self._docked_edge and self._docked_y_position is not None:
                        screen = QApplication.primaryScreen()
                        if screen:
                            screen_geometry = screen.availableGeometry()
                            # Check if intended Y position is far enough from edge to undock
                            should_undock = False
                            if self._docked_edge == 'top':
                                if abs(new_pos.y() - screen_geometry.top()) > self._snap_threshold * 2:
                                    should_undock = True
                            elif self._docked_edge == 'bottom':
                                window_height = self.height()
                                if abs(new_pos.y() + window_height - screen_geometry.bottom()) > self._snap_threshold * 2:
                                    should_undock = True
                            
                            if should_undock:
                                # Undock and allow normal movement
                                self._undock()
                                self.move(new_pos)
                                # Check for snapping (which may dock again)
                                self._check_snap_to_edges()
                            else:
                                # Still docked - constrain to horizontal movement only
                                self.move(new_pos.x(), self._docked_y_position)
                        else:
                            # No screen info - just constrain to horizontal
                            self.move(new_pos.x(), self._docked_y_position)
                    else:
                        # Normal dragging - allow both X and Y movement
                        self.move(new_pos)
                        # Check for snapping (which may dock)
                        self._check_snap_to_edges()
                    # Snap nano player to nano playlist when close (mirror of main window snapping to detached playlist)
                    # After snapping, update _drag_position so the window stays stuck to the edge (next move = snapped + delta)
                    if self.parent_window and not getattr(self.parent_window, 'nano_playlist_window_linked', False) and not getattr(self.parent_window, '_moving_nano_player_programmatically', False):
                        if hasattr(self.parent_window, '_handle_nano_player_snapping') and self.parent_window._handle_nano_player_snapping():
                            self.parent_window._nano_player_snapped_during_drag = True
                            self._drag_position = event.globalPosition().toPoint() - QPoint(self.x(), self.y())
                    return True
            elif event.type() == QEvent.Type.MouseButtonRelease:
                if event.button() == Qt.MouseButton.LeftButton:
                    if self.parent_window and getattr(self.parent_window, '_nano_player_snapped_during_drag', False) and hasattr(self.parent_window, 'nano_detached_playlist_window') and self.parent_window.nano_detached_playlist_window:
                        pr = self.parent_window.nano_player_window.geometry()
                        plr = self.parent_window.nano_detached_playlist_window.geometry()
                        main_left, main_right = pr.x(), pr.x() + pr.width()
                        main_top, main_bottom = pr.y(), pr.y() + pr.height()
                        pl_left, pl_right = plr.x(), plr.x() + plr.width()
                        pl_top, pl_bottom = plr.y(), plr.y() + plr.height()
                        h_dist = 0
                        v_dist = 0
                        if pl_right < main_left:
                            h_dist = main_left - pl_right
                        elif pl_left > main_right:
                            h_dist = pl_left - main_right
                        if pl_bottom < main_top:
                            v_dist = main_top - pl_bottom
                        elif pl_top > main_bottom:
                            v_dist = pl_top - main_bottom
                        total_dist = (h_dist ** 2 + v_dist ** 2) ** 0.5
                        if total_dist <= self.parent_window._nano_snap_threshold:
                            self.parent_window._toggle_nano_playlist_window_linking(True)
                            self.parent_window._nano_windows_docked = True
                            if hasattr(self.parent_window, '_check_nano_windows_dock_to_screen_edge'):
                                self.parent_window._check_nano_windows_dock_to_screen_edge()
                    if self.parent_window:
                        self.parent_window._nano_player_snapped_during_drag = False
                        self.parent_window._is_dragging_nano_player_window = False
                    self._drag_position = None
                    self._finish_nano_horizontal_resize()
                    self.setCursor(Qt.CursorShape.ArrowCursor)
                    return True
            elif event.type() == QEvent.Type.Leave:
                # Reset cursor when mouse leaves window (if not actively resizing)
                if not self._nano_horizontal_resize_active():
                    self.setCursor(Qt.CursorShape.ArrowCursor)
                return False
        
        return super().eventFilter(obj, event)
    
    def dragEnterEvent(self, event: QDragEnterEvent):
        """Handle drag enter event on the nano player window"""
        # Only accept if it's a URL or text (not web content)
        if event.mimeData().hasUrls() or event.mimeData().hasText():
            event.acceptProposedAction()
        else:
            event.ignore()
    
    def dropEvent(self, event: QDropEvent):
        """Handle drop event on the nano player window - load first URL"""
        # Check if drop is over album button - if so, let it handle it
        if hasattr(self, 'album_menu_btn'):
            pos = event.position().toPoint()
            album_btn_rect = self.album_menu_btn.geometry()
            if album_btn_rect.contains(pos):
                # Let album button handle it
                return
        
        # Extract first URL
        url = None
        if event.mimeData().hasUrls():
            urls = event.mimeData().urls()
            if urls:
                url = urls[0].toString()
        elif event.mimeData().hasText():
            text = event.mimeData().text().strip()
            if text:
                lines = [line.strip() for line in text.split('\n') if line.strip()]
                if lines:
                    url = lines[0]
        
        if not url:
            event.ignore()
            return
        
        # Validate URL before processing
        # Try to resolve redirects if it's not already a Bandcamp URL
        resolved_url = None
        if self.parent_window and hasattr(self.parent_window, 'resolve_url_redirects'):
            resolved_url = self.parent_window.resolve_url_redirects(url)
        
        if resolved_url:
            url = resolved_url
        
        # Check if it's a Bandcamp URL
        if 'bandcamp.com' not in url.lower():
            # Not a Bandcamp URL - show message
            themed_warning(self, "Invalid URL", "Please enter a Bandcamp URL")
            event.ignore()
            return
        
        # Process URL using parent window's handler (same as main window)
        if self.parent_window:
            self.parent_window._handle_global_drop(url)
        
        event.acceptProposedAction()
    
    def _add_nano_autohide_to_menu(self, menu, icon_color=None):
        """Add Autohide Nano when Docked toggle and Autohide Settings (opens Settings → Nano). Used by right-click and full options menu."""
        p = self.get_palette()
        if icon_color is None:
            icon_color = p.get('icon_default', '#e0e0e0') if p else '#e0e0e0'
        # Autohide Nano when Docked — use toggled(bool), not triggered + manual flip (Qt already toggles checkable actions).
        autohide_action = QAction("Autohide Nano when Docked", self)
        autohide_action.setCheckable(True)
        autohide_action.blockSignals(True)
        autohide_action.setChecked(self.nano_autohide_when_docked)
        autohide_action.blockSignals(False)

        def on_autohide_toggled(checked):
            was_on = self.nano_autohide_when_docked
            self.parent_window.settings["nano_autohide_when_docked"] = bool(checked)
            self.parent_window.save_settings()
            newly_on = bool(checked) and not was_on
            logger.debug(
                "[nano autohide] context_menu toggled: checked=%s was_on=%s newly_on=%s "
                "settings_flag=%s docked=%s",
                checked,
                was_on,
                newly_on,
                self.parent_window.settings.get("nano_autohide_when_docked"),
                self._docked_edge,
            )

            def _apply_after_menu_close():
                # Same apply path as Settings → OK; defer until QMenu.exec() returns.
                logger.debug("[nano autohide] context_menu deferred apply_autohide_policy (singleShot 0)")
                self.apply_autohide_policy_from_settings(
                    newly_enabled_autohide=newly_on, source="context_menu"
                )
                pw = self.parent_window
                if pw and hasattr(pw, "_sync_settings_dialog_nano_from_settings"):
                    pw._sync_settings_dialog_nano_from_settings()

            QTimer.singleShot(0, _apply_after_menu_close)

        autohide_action.toggled.connect(on_autohide_toggled)
        mark_menu_action_keep_open_on_trigger(autohide_action)
        menu.addAction(autohide_action)
        # Autohide Settings... (opens Settings dialog to Nano page)
        autohide_settings_action = QAction("Autohide Options...", self)
        autohide_settings_action.setToolTip("Open Settings to the Nano page (sensitivity, delay, indicator)")
        if HAS_QT_AWESOME:
            icon = get_icon('cog', color=icon_color)
            if not icon:
                icon = get_icon('sliders-h', color=icon_color)
            if icon:
                autohide_settings_action.setIcon(icon)
        autohide_settings_action.triggered.connect(
            lambda: self.parent_window._open_settings_dialog("nano") if (self.parent_window and hasattr(self.parent_window, '_open_settings_dialog')) else None
        )
        menu.addAction(autohide_settings_action)
        menu.addSeparator()
    
    def _show_nano_right_click_menu(self, global_pos):
        """Show pared-down right-click menu (matches regular mode player context menu + nano autohide settings). Uses SubmenuFriendlyMenu so submenus stay open when overlapping."""
        p = self.parent_window.get_palette() if (self.parent_window and hasattr(self.parent_window, 'get_palette')) else {}
        icon_color = p.get('icon_default', '#e0e0e0')
        menu = _SubmenuFriendlyMenu(self)
        self._context_menu = menu
        
        # Paste URL
        paste_url_action = QAction("Paste URL", self)
        if HAS_QT_AWESOME:
            icon = get_icon('paste', color=icon_color)
            if icon:
                paste_url_action.setIcon(icon)
        else:
            paste_url_action.setText("📋 Paste URL")
        paste_url_action.triggered.connect(lambda: self.parent_window.on_paste_url() if self.parent_window else None)
        menu.addAction(paste_url_action)
        
        menu.addSeparator()
        
        current_url = None
        if self.parent_window and hasattr(self.parent_window, 'web_view') and self.parent_window.web_view:
            current_url = self.parent_window.web_view.url().toString()
        
        if current_url and current_url != "about:blank":
            open_browser_action = QAction("Open in Browser", self)
            if HAS_QT_AWESOME:
                icon = get_icon('external-link-alt', color=icon_color)
                if icon:
                    open_browser_action.setIcon(icon)
            else:
                open_browser_action.setText("🌐 Open in Browser")
            open_browser_action.triggered.connect(lambda: QDesktopServices.openUrl(QUrl(current_url)))
            menu.addAction(open_browser_action)
            
            copy_url_action = QAction("Copy URL", self)
            if HAS_QT_AWESOME:
                icon = get_icon('copy', color=icon_color)
                if icon:
                    copy_url_action.setIcon(icon)
            else:
                copy_url_action.setText("📋 Copy URL")
            def copy_url_with_feedback():
                QApplication.clipboard().setText(current_url)
                global_pos_fb = self.mapToGlobal(self.rect().center())
                QToolTip.showText(global_pos_fb, "URL copied", self, QRect(), 1500)
            copy_url_action.triggered.connect(copy_url_with_feedback)
            menu.addAction(copy_url_action)
            
            menu.addSeparator()
        
        # Reload URL and Clear Cache
        reload_url_action = QAction("Reload URL", self)
        if HAS_QT_AWESOME:
            icon = get_icon('mdi.reload', color=icon_color)
            if not icon:
                icon = get_icon('mdi6.reload', color=icon_color)
            if icon:
                reload_url_action.setIcon(icon)
        if current_url and current_url != "about:blank":
            def on_reload_url(u):
                if self.parent_window:
                    self.parent_window.load_url(u)
                    if self.parent_window.settings.get("theme") == "album" and u and "bandcamp.com" in u.lower():
                        self.parent_window.schedule_sample_album_colors(500)
            reload_url_action.triggered.connect(lambda checked=False, u=current_url: on_reload_url(u))
        else:
            reload_url_action.setEnabled(False)
        menu.addAction(reload_url_action)
        clear_cache_action = QAction("Clear Cache", self)
        if HAS_QT_AWESOME:
            icon = get_icon('trash-alt', color=icon_color)
            if icon:
                clear_cache_action.setIcon(icon)
        clear_cache_action.triggered.connect(lambda: self.parent_window._clear_web_cache() if self.parent_window else None)
        menu.addAction(clear_cache_action)
        menu.addSeparator()
        
        self._add_nano_autohide_to_menu(menu, icon_color)
        
        menu.addSeparator()
        
        # Settings... (unified dialog)
        settings_action = QAction("Settings...", self)
        if HAS_QT_AWESOME:
            icon = get_icon('cog', color=icon_color)
            if not icon:
                icon = get_icon('sliders-h', color=icon_color)
            if icon:
                settings_action.setIcon(icon)
        settings_action.triggered.connect(lambda: self.parent_window._open_settings_dialog("general") if (self.parent_window and hasattr(self.parent_window, '_open_settings_dialog')) else None)
        menu.addAction(settings_action)
        
        # Theme... (opens Settings with Themes tab)
        theme_action = QAction("Theme…", self)
        if HAS_QT_AWESOME:
            icon = get_icon('palette', color=icon_color)
            if not icon:
                icon = get_icon('fill-drip', color=icon_color)
            if icon:
                theme_action.setIcon(icon)
        theme_action.triggered.connect(lambda: self.parent_window._open_theme_picker() if (self.parent_window and hasattr(self.parent_window, '_open_theme_picker')) else None)
        menu.addAction(theme_action)
        
        _menu_ac = (p.get("accent", "#4a90e2") if p else "#4a90e2")
        _menu_bg = (p.get("bg_main", "#2b2b2b") if p else "#2b2b2b")
        _menu_sep = progress_bar_groove_background(_menu_bg, _menu_ac)
        menu.setStyleSheet(theme_menu_stylesheet(p) if (theme_menu_stylesheet and p) else f"""
            QMenu {{ background-color: #2b2b2b; color: #e0e0e0; border: 1px solid {_menu_ac}; border-radius: 4px; padding: 4px; }}
            QMenu::item {{ padding: 6px 20px 6px 30px; border-radius: 2px; }}
            QMenu::item:selected {{ background-color: {_menu_ac}; color: #ffffff; }}
            QMenu::item:disabled {{ color: #666666; }}
            QMenu::separator {{ height: 1px; background-color: {_menu_sep}; margin: 4px 0; }}
        """)
        
        menu.exec(global_pos)
        self._context_menu = None
    
    def contextMenuEvent(self, event):
        """Handle right-click context menu on nano player - shows pared-down menu (regular mode right-click + nano autohide). Settings button shows full options menu."""
        self._show_nano_right_click_menu(event.globalPos())
    
    def _refresh_nano_settings_cog_icon(self, menu_open: bool):
        """Theme accent while full options menu is open; default icon color when closed."""
        btn = getattr(self, "nano_settings_btn", None)
        if not btn or not HAS_QT_AWESOME or not self.parent_window:
            return
        try:
            p = self.parent_window.get_palette() if hasattr(self.parent_window, "get_palette") else {}
        except Exception:
            p = {}
        color = (p.get("accent", "#4a90e2") if p else "#4a90e2") if menu_open else (p.get("icon_default", "#e0e0e0") if p else "#e0e0e0")
        icon = get_icon("cog", color=color) or get_icon("fa5.cog", color=color)
        if icon:
            try:
                btn.setIcon(icon)
            except RuntimeError:
                pass

    def _show_nano_full_options_menu(self, global_pos):
        """Show full options menu (same as settings/cog menu in regular mode). Used when user clicks the nano settings button."""
        p = self.get_palette()
        icon_color = p.get('icon_default', '#e0e0e0') if p else '#e0e0e0'
        menu = _NanoFullOptionsMenu(self)
        self._context_menu = menu
        
        # Paste URL
        paste_url_action = QAction("Paste URL", self)
        if HAS_QT_AWESOME:
            icon = get_icon('paste', color=icon_color)
            if icon:
                paste_url_action.setIcon(icon)
        else:
            paste_url_action.setText("📋 Paste URL")
        paste_url_action.triggered.connect(lambda: self.parent_window.on_paste_url() if self.parent_window else None)
        menu.addAction(paste_url_action)
        
        menu.addSeparator()
        
        # Get current page URL for "Open in Browser" and "Copy URL"
        current_url = None
        if self.parent_window and hasattr(self.parent_window, 'web_view') and self.parent_window.web_view:
            current_url = self.parent_window.web_view.url().toString()
        
        if current_url and current_url != "about:blank":
            # Open in Browser
            open_browser_action = QAction("Open in Browser", self)
            if HAS_QT_AWESOME:
                icon = get_icon('external-link-alt', color=icon_color)
                if icon:
                    open_browser_action.setIcon(icon)
            else:
                open_browser_action.setText("🌐 Open in Browser")
            open_browser_action.triggered.connect(lambda: QDesktopServices.openUrl(QUrl(current_url)))
            menu.addAction(open_browser_action)
            
            # Copy URL
            copy_url_action = QAction("Copy URL", self)
            if HAS_QT_AWESOME:
                icon = get_icon('copy', color=icon_color)
                if icon:
                    copy_url_action.setIcon(icon)
            else:
                copy_url_action.setText("📋 Copy URL")
            def copy_url_with_feedback():
                QApplication.clipboard().setText(current_url)
                global_pos = self.mapToGlobal(self.rect().center())
                QToolTip.showText(global_pos, "URL copied", self, QRect(), 1500)
            copy_url_action.triggered.connect(copy_url_with_feedback)
            menu.addAction(copy_url_action)
            
            menu.addSeparator()
        
        self._add_nano_autohide_to_menu(menu, icon_color)
        
        # Check for Updates
        check_updates_action = QAction("Check for Updates...", self)
        if HAS_QT_AWESOME:
            icon = get_icon('sync', color=icon_color)
            if icon:
                check_updates_action.setIcon(icon)
        check_updates_action.triggered.connect(lambda: self.parent_window.check_for_updates() if self.parent_window else None)
        menu.addAction(check_updates_action)
        
        menu.addSeparator()
        
        # Settings... (unified dialog)
        settings_action = QAction("Settings...", self)
        if HAS_QT_AWESOME:
            icon = get_icon('cog', color=icon_color)
            if not icon:
                icon = get_icon('sliders-h', color=icon_color)
            if icon:
                settings_action.setIcon(icon)
        settings_action.triggered.connect(lambda: self.parent_window._open_settings_dialog("general") if (self.parent_window and hasattr(self.parent_window, '_open_settings_dialog')) else None)
        menu.addAction(settings_action)
        
        # Theme... (opens Settings with Themes tab)
        theme_action = QAction("Theme…", self)
        if HAS_QT_AWESOME:
            icon = get_icon('palette', color=icon_color)
            if not icon:
                icon = get_icon('fill-drip', color=icon_color)
            if icon:
                theme_action.setIcon(icon)
        theme_action.triggered.connect(lambda: self.parent_window._open_theme_picker() if (self.parent_window and hasattr(self.parent_window, '_open_theme_picker')) else None)
        menu.addAction(theme_action)
        
        # Clear Cache
        clear_cache_action = QAction("Clear Cache", self)
        if HAS_QT_AWESOME:
            icon = get_icon('trash-alt', color=icon_color)
            if icon:
                clear_cache_action.setIcon(icon)
        clear_cache_action.triggered.connect(lambda: self.parent_window._clear_web_cache() if self.parent_window else None)
        menu.addAction(clear_cache_action)
        
        menu.addSeparator()
        
        # About
        about_action = QAction("About", self)
        if HAS_QT_AWESOME:
            icon = get_icon('info-circle', color=icon_color)
            if icon:
                about_action.setIcon(icon)
        about_action.triggered.connect(lambda: self.parent_window._show_about_dialog() if self.parent_window else None)
        menu.addAction(about_action)
        
        # Donate on Ko-fi (same as regular mode settings menu)
        donate_action = QAction("Donate on Ko-fi", self)
        donate_action.setToolTip("Open Ko-fi in your browser to support development.")
        if HAS_QT_AWESOME:
            icon = get_icon("coffee", color=icon_color)
            if not icon:
                icon = get_icon("mug-hot", color=icon_color)
            if icon:
                donate_action.setIcon(icon)
        donate_action.triggered.connect(lambda: webbrowser.open("https://ko-fi.com/bshurikan"))
        menu.addAction(donate_action)
        
        # GitHub Repository (same as regular mode settings menu)
        github_action = QAction("GitHub Repository", self)
        if HAS_QT_AWESOME:
            icon = get_icon('external-link-alt', color=icon_color)
            if icon:
                github_action.setIcon(icon)
        github_action.triggered.connect(lambda: webbrowser.open(GITHUB_URL))
        menu.addAction(github_action)
        
        # Report Issue (same as regular mode settings menu)
        report_issue_action = QAction("Report Issue", self)
        if HAS_QT_AWESOME:
            icon = get_icon('bug', color=icon_color)
            if icon:
                report_issue_action.setIcon(icon)
        report_issue_action.triggered.connect(lambda: webbrowser.open(f"{GITHUB_URL}/issues"))
        menu.addAction(report_issue_action)
        
        menu.addSeparator()
        
        # Developer Tools (only when Settings → Advanced → Show developer options in menu)
        if self.parent_window and self.parent_window.settings.get("show_developer_options_in_menu", False):
            if hasattr(self.parent_window, "webview_inspect_action"):
                menu.addAction(self.parent_window.webview_inspect_action)
            dev_tools_action = QAction("Developer Tools", self)
            if HAS_QT_AWESOME:
                icon = get_icon('code', color=icon_color)
                if icon:
                    dev_tools_action.setIcon(icon)
            dev_tools_action.setShortcut(QKeySequence("F12"))
            dev_tools_action.triggered.connect(lambda: self.parent_window.toggle_dev_tools() if self.parent_window else None)
            menu.addAction(dev_tools_action)
            if hasattr(self.parent_window, "copy_runtime_diag_action"):
                menu.addAction(self.parent_window.copy_runtime_diag_action)
            menu.addSeparator()
        
        # Quit
        quit_action = QAction("Quit", self)
        if HAS_QT_AWESOME:
            icon = get_icon('times', color=icon_color)
            if icon:
                quit_action.setIcon(icon)
        quit_action.triggered.connect(lambda: self.parent_window.close() if self.parent_window else None)
        menu.addAction(quit_action)
        
        # Style the menu (theme-aware, same as right-click menu)
        _menu_ac = (p.get("accent", "#4a90e2") if p else "#4a90e2")
        _menu_bg = (p.get("bg_main", "#2b2b2b") if p else "#2b2b2b")
        _menu_sep = progress_bar_groove_background(_menu_bg, _menu_ac)
        menu.setStyleSheet(theme_menu_stylesheet(p) if (theme_menu_stylesheet and p) else f"""
            QMenu {{
                background-color: #2b2b2b;
                color: #e0e0e0;
                border: 1px solid {_menu_ac};
                border-radius: 4px;
                padding: 4px;
            }}
            QMenu::item {{
                padding: 6px 20px 6px 30px;
                border-radius: 2px;
            }}
            QMenu::item:selected {{
                background-color: {_menu_ac};
                color: #ffffff;
            }}
            QMenu::item:disabled {{
                color: #666666;
            }}
            QMenu::separator {{
                height: 1px;
                background-color: {_menu_sep};
                margin: 4px 0;
            }}
        """)
        
        filt = getattr(self, "_settings_menu_button_filter", None)
        if filt is not None:
            filt._settings_menu_close_click = False
        nano_btn = getattr(self, "nano_settings_btn", None)
        kb_menu_anchor = is_button_keyboard_focus_ring_active(nano_btn)
        if nano_btn:
            nano_btn.setChecked(True)
            if kb_menu_anchor:
                nano_btn.setProperty("keyboardMenuAnchor", True)
                KeyboardFocusApplication._polish_kb(nano_btn)
            self._refresh_nano_settings_cog_icon(True)
        self._settings_menu_open = True
        try:
            menu.exec(global_pos)
        finally:
            QTimer.singleShot(0, lambda: setattr(self, "_settings_menu_open", False))
        if nano_btn:
            nano_btn.setChecked(False)
            if kb_menu_anchor:
                nano_btn.setProperty("keyboardMenuAnchor", False)
                KeyboardFocusApplication._polish_kb(nano_btn)
            self._refresh_nano_settings_cog_icon(False)
        # Clear menu reference after it closes
        self._context_menu = None
    
    def _on_nano_settings_click(self):
        """Show full options menu (same as regular mode settings/cog) - menu opens below the settings button."""
        if not hasattr(self, 'nano_settings_btn') or not self.nano_settings_btn:
            return
        global_pos = self.nano_settings_btn.mapToGlobal(QPoint(0, self.nano_settings_btn.height()))
        self._show_nano_full_options_menu(global_pos)
    
    def _check_snap_to_edges(self):
        """Check if window should snap to top or bottom edge of screen, and handle docking."""
        # If already docked, don't check for snapping (allow smooth dragging)
        if self._docked_edge:
            return
        
        screen = self._screen_for_nano_window()
        if not screen:
            return
        
        screen_geometry = screen.availableGeometry()
        window_geometry = self.frameGeometry()
        
        # Calculate distances to edges
        dist_to_top = abs(window_geometry.top() - screen_geometry.top())
        dist_to_bottom = abs(window_geometry.bottom() - screen_geometry.bottom())
        
        # Check which edge is closer and snap to it if within threshold
        # Use _dock_flush_offset so the nano is flush with screen/taskbar (no 1px gap from border)
        if dist_to_top < self._snap_threshold and dist_to_top <= dist_to_bottom:
            # Snap to top edge (nudge up so top is flush)
            top_y = screen_geometry.top() - self._dock_flush_offset
            self.move(window_geometry.left(), top_y)
            self._docked_edge = 'top'
            self._docked_y_position = top_y
            # Start autohide timer if enabled (but don't trigger immediately)
            if self.nano_autohide_when_docked:
                self._autohide_timer.start()
                # Don't call _initial_autohide immediately - let showEvent set cooldown first
                # The timer will handle autohide after cooldown expires
            self._request_full_width_sliver_ignition()
            self._schedule_autohide_hover_update_deferred()
            self._bump_autohide_enable_grace_for_redock()
        elif dist_to_bottom < self._snap_threshold:
            # Snap to bottom edge (nudge down so bottom is flush)
            bottom_y = screen_geometry.bottom() - window_geometry.height() + self._dock_flush_offset
            self.move(window_geometry.left(), bottom_y)
            self._docked_edge = 'bottom'
            self._docked_y_position = bottom_y
            # Start autohide timer if enabled (but don't trigger immediately)
            if self.nano_autohide_when_docked:
                self._autohide_timer.start()
                # Don't call _initial_autohide immediately - let showEvent set cooldown first
                # The timer will handle autohide after cooldown expires
            self._request_full_width_sliver_ignition()
            self._schedule_autohide_hover_update_deferred()
            self._bump_autohide_enable_grace_for_redock()

    def _screen_for_nano_window(self):
        """Get the monitor associated with the nano window (fallback to primary)."""
        # When autohiding we intentionally move the *actual* window off-screen.
        # That makes `screenAt(frameGeometry().center())` sometimes resolve to the wrong
        # monitor (often the primary monitor) on secondary-monitor layouts.
        # Use the saved (pre-autohide) position instead so the edge sliver/hover stay anchored.
        if getattr(self, "_is_autohidden", False) and getattr(self, "_autohide_saved_pos", None) is not None:
            try:
                saved_pos = self._autohide_saved_pos
                center = QPoint(
                    saved_pos.x() + max(1, self.width()) // 2,
                    saved_pos.y() + max(1, self.height()) // 2,
                )
                screen = QApplication.screenAt(center)
                if screen:
                    return screen
            except Exception:
                pass

        geom = self.frameGeometry()
        center = geom.center() if geom and geom.isValid() else QPoint(
            self.x() + max(1, self.width()) // 2,
            self.y() + max(1, self.height()) // 2
        )
        screen = QApplication.screenAt(center)
        if screen:
            return screen
        return QApplication.primaryScreen()
    
    def _is_nano_playlist_docked(self):
        """True if the nano playlist is linked (attached) to the nano player and visible.

        Used for autohide-with-nano, extended hover/sliver width, and reveal sync.
        ``nano_playlist_was_docked`` in settings only records saved snap geometry for restore;
        it must not alone tie the playlist to nano autohide — only explicit linking does.
        """
        if not self.parent_window or not getattr(self.parent_window, 'nano_detached_playlist_window', None):
            return False
        pl = self.parent_window.nano_detached_playlist_window
        if not pl.isVisible():
            return False
        return bool(getattr(self.parent_window, 'nano_playlist_window_linked', False))
    
    def _is_any_nano_menu_open(self):
        """True if any nano or nano-playlist menu is open (so autohide should not hide)."""
        if self._context_menu and self._context_menu.isVisible():
            return True
        if getattr(self, '_nano_menu_open', False):
            return True
        if getattr(self, '_album_menu_dialog', None) and self._album_menu_dialog.isVisible():
            return True
        if getattr(self, '_track_menu_dialog', None) and self._track_menu_dialog.isVisible():
            return True
        if self.parent_window and getattr(self.parent_window, '_nano_playlist_menu_open', False):
            return True
        sb = getattr(self.parent_window, "nano_playlist_sidebar", None) if self.parent_window else None
        if sb is not None and sb.is_playlist_search_filter_shell_open():
            return True
        return False

    def _cursor_over_nano_playlist_search_filter_shell(self, global_pos):
        pw = getattr(self, "parent_window", None)
        sb = getattr(pw, "nano_playlist_sidebar", None) if pw else None
        if sb is None:
            return False
        return sb.cursor_over_playlist_search_filter_shell(global_pos)
    
    def _sync_nano_autohide_prefs_from_settings(self):
        """Apply nano_autohide_* from parent_window.settings (same fields as Settings → Nano)."""
        pw = getattr(self, "parent_window", None)
        if not pw:
            return
        s = pw.settings
        self.nano_autohide_when_docked = bool(s.get("nano_autohide_when_docked", False))
        self.nano_autohide_sensitivity = max(5, min(200, int(s.get("nano_autohide_sensitivity", 10))))
        try:
            self.nano_autohide_delay_seconds = max(0.0, min(10.0, float(s.get("nano_autohide_delay_seconds", 1.0))))
        except (TypeError, ValueError):
            self.nano_autohide_delay_seconds = 1.0
        self.nano_autohide_transition = _normalize_nano_autohide_transition(s.get("nano_autohide_transition", "fade"))
        self.nano_autohide_indicator = bool(s.get("nano_autohide_indicator", True))
        _wm = str(s.get("nano_autohide_indicator_width_mode", "player") or "player").strip().lower()
        self.nano_autohide_indicator_width_mode = _wm if _wm in ("player", "screen") else "player"
        _breath = s.get("nano_autohide_indicator_breathing", "breathing")
        if _breath in (False, "off"):
            self.nano_autohide_indicator_breathing = "off"
        elif _breath in ("static",):
            self.nano_autohide_indicator_breathing = "static"
        elif _breath in ("pulse", "pulsing", "beat", "beat_flash"):
            self.nano_autohide_indicator_breathing = "pulse"
        elif _breath in (True, "on", "breathing", "constant", "regular", "delayed"):
            self.nano_autohide_indicator_breathing = "breathing"
        else:
            self.nano_autohide_indicator_breathing = "breathing"
        try:
            self.nano_autohide_indicator_cycle_sec = max(0.4, min(4.0, float(s.get("nano_autohide_indicator_cycle_sec", 1.2))))
        except (TypeError, ValueError):
            self.nano_autohide_indicator_cycle_sec = 1.2
        _h = s.get("nano_autohide_indicator_height", _AUTOHIDE_SLIVER_HEIGHT_DEFAULT)
        try:
            self.nano_autohide_indicator_height = max(1, min(10, int(_h))) if _h is not None else _AUTOHIDE_SLIVER_HEIGHT_DEFAULT
        except (TypeError, ValueError):
            self.nano_autohide_indicator_height = _AUTOHIDE_SLIVER_HEIGHT_DEFAULT
        if hasattr(self, "_autohide_sliver") and self._autohide_sliver:
            try:
                self._autohide_sliver.set_animation_mode(self.nano_autohide_indicator_breathing)
                self._autohide_sliver.set_height(self.nano_autohide_indicator_height)
            except Exception:
                pass

    def apply_autohide_policy_from_settings(self, newly_enabled_autohide=False, source="unknown"):
        """Single path for Settings → OK and context menu: read parent_window.settings, sync nano, start/stop autohide.
        newly_enabled_autohide: True if transition was off→on (schedule initial docked hide)."""
        logger.debug(
            "[nano autohide] apply_autohide_policy_from_settings: source=%s newly_enabled=%s "
            "before_sync nano_attr_on=%s settings_flag=%s docked=%s is_autohidden=%s",
            source,
            newly_enabled_autohide,
            self.nano_autohide_when_docked,
            (getattr(self.parent_window, "settings", {}) or {}).get("nano_autohide_when_docked"),
            self._docked_edge,
            self._is_autohidden,
        )
        self._sync_nano_autohide_prefs_from_settings()
        logger.debug(
            "[nano autohide] apply_autohide_policy: after_sync source=%s autohide_on=%s transition=%s "
            "delay_s=%s sensitivity=%s is_autohidden=%s",
            source,
            self.nano_autohide_when_docked,
            getattr(self, "nano_autohide_transition", None),
            getattr(self, "nano_autohide_delay_seconds", None),
            getattr(self, "nano_autohide_sensitivity", None),
            self._is_autohidden,
        )
        if not self.nano_autohide_indicator and hasattr(self, "_autohide_sliver") and self._autohide_sliver:
            try:
                self._autohide_sliver.hide_sliver()
            except Exception:
                pass
        if self.nano_autohide_when_docked and self._docked_edge:
            self._autohide_timer.start()
            logger.debug(
                "[nano autohide] apply_autohide_policy: branch=enable source=%s timer_started "
                "sched_initial_hide=%s",
                source,
                newly_enabled_autohide,
            )
            if newly_enabled_autohide:
                self._autohide_hide_timer.stop()
                self._autohide_hide_pending = False
                self._autohide_enable_grace_until = time.monotonic() + 1.5
                self._autohide_enable_initial_timer.stop()
                self._autohide_enable_initial_timer_source = source
                self._autohide_enable_initial_timer.start(500)
            else:
                self._update_autohide_hover_area()
        else:
            logger.debug(
                "[nano autohide] apply_autohide_policy: branch=disable source=%s "
                "autohide_on=%s docked=%s",
                source,
                self.nano_autohide_when_docked,
                self._docked_edge,
            )
            self._autohide_timer.stop()
            self._autohide_hide_timer.stop()
            self._autohide_hide_pending = False
            self._autohide_enable_grace_until = 0.0
            self._autohide_enable_initial_timer.stop()
            if self._is_autohidden:
                if hasattr(self, "_autohide_saved_pos") and self._autohide_saved_pos:
                    self.move(self._autohide_saved_pos)
                    self._autohide_saved_pos = None
                self.setWindowOpacity(1.0)
                self.show()
                self._is_autohidden = False
                self._refresh_nano_external_info_visibility_after_restore()
            if hasattr(self, "_update_autohide_hover_area"):
                self._update_autohide_hover_area()
    
    def _initial_autohide(self, force=False, _source=""):
        """Initially move window off-screen when autohide is enabled after docking.
        Cooldown blocks this after showEvent so idle autohide does not steal the window; use force=True when
        the user explicitly enables autohide (menu or Settings) so the hotspot is installed."""
        logger.debug(
            "[nano autohide] _initial_autohide: source=%s force=%s cooldown=%s docked=%s "
            "autohide_on=%s already_hidden=%s visible=%s",
            _source or "?",
            force,
            getattr(self, "_autohide_cooldown", None),
            self._docked_edge,
            self.nano_autohide_when_docked,
            self._is_autohidden,
            self.isVisible(),
        )
        if not force and self._autohide_cooldown:
            logger.debug("[nano autohide] _initial_autohide: skipped (cooldown)")
            return
        if self.isMinimized():
            logger.debug("[nano autohide] _initial_autohide: skipped (OS minimized)")
            return

        if self._docked_edge and self.nano_autohide_when_docked and not self._is_autohidden:
            # Move window fully offscreen (no sliver) so it stays hidden when taskbar autohides
            if self.isVisible():
                logger.debug("[nano autohide] _initial_autohide -> _perform_autohide_hide_offscreen()")
                self._perform_autohide_hide_offscreen()
            else:
                logger.debug("[nano autohide] _initial_autohide: skip hide (nano not visible)")
        else:
            logger.debug(
                "[nano autohide] _initial_autohide: skip (need docked+autohide+not already autohidden)"
            )
    
    def _undock(self):
        """Undock window from edge."""
        self._docked_edge = None
        self._docked_y_position = None
        self._autohide_timer.stop()
        self._autohide_hide_timer.stop()
        self._autohide_hide_pending = False
        self._autohide_enable_initial_timer.stop()
        for attr in (
            '_nano_show_timer_0',
            '_nano_show_timer_50',
            '_nano_show_timer_100',
            '_nano_show_timer_200',
            '_nano_show_timer_500',
            '_nano_resize_batch_timer',
            '_dock_check_timer',
            '_nano_metadata_defer_timer',
        ):
            t = getattr(self, attr, None)
            if t is not None and isinstance(t, QTimer):
                try:
                    t.stop()
                except Exception:
                    pass
        # Hide hover area and sliver
        if hasattr(self, '_autohide_hover_area') and self._autohide_hover_area:
            self._autohide_hover_area.hide()
        if hasattr(self, '_autohide_sliver') and self._autohide_sliver:
            self._autohide_sliver.hide_sliver()
        # Restore window position if it was autohidden
        if self._is_autohidden:
            if hasattr(self, '_autohide_saved_pos') and self._autohide_saved_pos:
                self.move(self._autohide_saved_pos)
                self._autohide_saved_pos = None
            self.setWindowOpacity(1.0)
            self.show()
            self._is_autohidden = False
            if getattr(self, '_nano_playlist_was_visible_before_autohide', False) and self.parent_window and getattr(self.parent_window, 'nano_detached_playlist_window', None):
                self.parent_window.nano_detached_playlist_window.show()
                self.parent_window.nano_detached_playlist_window.raise_()
                self._nano_playlist_was_visible_before_autohide = False
            self._autohide_playlist_saved_rect = None
            self._refresh_nano_external_info_visibility_after_restore()
        
        # Ensure cover art stays visible when undocking (prevent it from disappearing)
        if hasattr(self, 'cover_art_label') and self.cover_art_label:
            if not self.cover_art_label.isVisible():
                self.cover_art_label.show()
            if hasattr(self, '_current_cover_art_url') and self._current_cover_art_url:
                if (hasattr(self, 'parent_window') and self.parent_window and
                    hasattr(self.parent_window, '_cover_art_cache') and
                    self._current_cover_art_url in self.parent_window._cover_art_cache):
                    self._refresh_nano_cover_from_parent_cache()
        
        # Also ensure cover art stays visible after geometry update (with small delay to ensure layout is ready)
        QTimer.singleShot(10, lambda: self._ensure_cover_art_visible_after_undock())
    
    def _ensure_cover_art_visible_after_undock(self):
        """Ensure cover art is visible after undocking (called with delay after geometry update)."""
        if hasattr(self, 'cover_art_label') and self.cover_art_label:
            if not self.cover_art_label.isVisible():
                self.cover_art_label.show()
            if hasattr(self, '_current_cover_art_url') and self._current_cover_art_url:
                if (hasattr(self, 'parent_window') and self.parent_window and
                    hasattr(self.parent_window, '_cover_art_cache') and
                    self._current_cover_art_url in self.parent_window._cover_art_cache):
                    self._refresh_nano_cover_from_parent_cache()
    
    def _autohide_keep_full_width_sliver_visible(self):
        """Full-screen-width indicator: keep edge sliver visible while docked+autohide (no hide on nano reveal)."""
        return (
            getattr(self, "nano_autohide_indicator_width_mode", "player") == "screen"
            and getattr(self, "nano_autohide_indicator", True)
            and bool(self._docked_edge)
            and bool(self.nano_autohide_when_docked)
        )

    def _hide_autohide_sliver_for_edge_cleanup(self):
        """Hide the dock edge sliver when tearing down autohide UI. Screen-wide uses reverse ignition; player-width is immediate."""
        if not hasattr(self, "_autohide_sliver") or not self._autohide_sliver:
            return
        try:
            screen_wide = getattr(self, "nano_autohide_indicator_width_mode", "player") == "screen"
            self._autohide_sliver.hide_sliver(immediate=not screen_wide)
        except Exception:
            pass

    def _request_full_width_sliver_ignition(self):
        """Next AutohideSliverWindow.show_sliver replays screen-wide lightsaber ignition (enter nano / redock)."""
        if (
            getattr(self, "nano_autohide_indicator_width_mode", "player") == "screen"
            and getattr(self, "nano_autohide_indicator", True)
            and self.nano_autohide_when_docked
            and self._docked_edge
        ):
            self._force_full_width_sliver_ignition = True

    def _on_autohide_enable_initial_timer(self):
        src = getattr(self, "_autohide_enable_initial_timer_source", "") or "timer"
        self._initial_autohide(force=True, _source=f"delayed500|{src}")
    
    def _update_autohide_hover_area(self):
        """Update the autohide hover area position and size based on docking state."""
        pw = getattr(self, "parent_window", None)
        # Hide edge chrome when: main is not in nano mode, OR this nano window is fully hidden (exit to regular,
        # image viewer from nano, etc.). Docked autohide keeps isVisible() True while off-screen; hide() clears it.
        if pw is not None:
            main_for_nano = getattr(pw, "_main_window_hidden_for_nano", False)
            if not main_for_nano or not self.isVisible() or self.isMinimized():
                logger.debug(
                    "[nano autohide] _update_autohide_hover_area: early_exit main_for_nano=%s nano_visible=%s "
                    "minimized=%s (hide hover/sliver)",
                    main_for_nano,
                    self.isVisible(),
                    self.isMinimized(),
                )
                if hasattr(self, "_autohide_hover_area") and self._autohide_hover_area:
                    self._autohide_hover_area.hide()
                if self.isMinimized() and hasattr(self, "_autohide_sliver") and self._autohide_sliver:
                    try:
                        self._autohide_sliver.hide_sliver(immediate=True)
                    except Exception:
                        pass
                else:
                    self._hide_autohide_sliver_for_edge_cleanup()
                return

        if not hasattr(self, '_autohide_hover_area') or not self._autohide_hover_area:
            logger.debug("[nano autohide] _update_autohide_hover_area: early_exit no_hover_widget")
            self._hide_autohide_sliver_for_edge_cleanup()
            return
        
        if not self._docked_edge or not self.nano_autohide_when_docked:
            logger.debug(
                "[nano autohide] _update_autohide_hover_area: early_exit not_docked_or_autohide_off "
                "docked=%s autohide_on=%s",
                self._docked_edge,
                self.nano_autohide_when_docked,
            )
            self._autohide_hover_area.hide()
            self._hide_autohide_sliver_for_edge_cleanup()
            return
        
        screen = self._screen_for_nano_window()
        if not screen:
            logger.debug("[nano autohide] _update_autohide_hover_area: early_exit no_screen")
            return
        
        screen_geometry = screen.availableGeometry()
        # Use nano's horizontal position and width (default); when playlist was docked, span both for a single hover zone.
        # Optional mode: sliver/hover span full screen edge on the monitor where the nano is docked.
        if self._is_autohidden and getattr(self, '_autohide_saved_pos', None) is not None:
            nano_left = self._autohide_saved_pos.x()
            nano_width = self.frameGeometry().width()
        else:
            nano_left = self.frameGeometry().left()
            nano_width = self.frameGeometry().width()
        nano_right = nano_left + nano_width
        hover_left = nano_left
        hover_right = nano_right
        if getattr(self, '_autohide_playlist_saved_rect', None) is not None:
            pr = self._autohide_playlist_saved_rect
            hover_left = min(hover_left, pr.left())
            hover_right = max(hover_right, pr.right())
        if getattr(self, "nano_autohide_indicator_width_mode", "player") == "screen":
            hover_left = screen_geometry.left()
            hover_right = screen_geometry.right()
        # Clamp to screen so we don't position the hover area offscreen
        hover_left = max(screen_geometry.left(), hover_left)
        hover_right = min(screen_geometry.right(), hover_right)
        hover_width = max(0, hover_right - hover_left)
        
        # Lazy-create sliver only when docked (avoids extra window + timer until needed)
        if self._docked_edge and self._autohide_sliver is None:
            self._autohide_sliver = AutohideSliverWindow(self)
            self._autohide_sliver.hide()
        
        # Position hover area at the docked edge (nano only or nano + docked playlist)
        if self._docked_edge == 'top':
            new_geom = QRect(
                hover_left,
                screen_geometry.top(),
                hover_width,
                self.nano_autohide_sensitivity
            )
            if hasattr(self, '_autohide_sliver') and self._autohide_sliver:
                self._autohide_sliver.set_dock_edge('top')
                # availableGeometry = taskbar-aware; nudge 1px toward edge so sliver is flush
                sliver_y_top = screen_geometry.top() - 1
                h = getattr(self, 'nano_autohide_indicator_height', _AUTOHIDE_SLIVER_HEIGHT_DEFAULT)
                self._autohide_sliver.setGeometry(hover_left, sliver_y_top, hover_width, h)
        elif self._docked_edge == 'bottom':
            new_geom = QRect(
                hover_left,
                screen_geometry.bottom() - self.nano_autohide_sensitivity,
                hover_width,
                self.nano_autohide_sensitivity
            )
            if hasattr(self, '_autohide_sliver') and self._autohide_sliver:
                self._autohide_sliver.set_dock_edge('bottom')
                # availableGeometry = taskbar-aware; nudge 1px toward edge so sliver is flush
                h = getattr(self, 'nano_autohide_indicator_height', _AUTOHIDE_SLIVER_HEIGHT_DEFAULT)
                sliver_y_bottom = screen_geometry.bottom() - h + 1
                self._autohide_sliver.setGeometry(hover_left, sliver_y_bottom, hover_width, h)
        else:
            new_geom = None

        # Only apply geometry when it actually changes (prevents churn + spurious enter/leave events).
        try:
            if new_geom is not None:
                last = getattr(self, "_autohide_hover_area_last_geom", None)
                if last is None or last != new_geom:
                    self._autohide_hover_area.setGeometry(new_geom)
                    self._autohide_hover_area_last_geom = QRect(new_geom)
        except Exception:
            pass
        
        # Show hotspot when autohidden (nano off-edge) or when not visible for other reasons — but never while
        # OS-minimized (taskbar): minimized top-levels often report not visible, which would wrongly show the sliver.
        if not self.isMinimized() and (self._is_autohidden or not self.isVisible()):
            try:
                _hg = self._autohide_hover_area.geometry()
            except Exception:
                _hg = None
            logger.debug(
                "[nano autohide] _update_autohide_hover_area: branch=show_hotspot is_autohidden=%s "
                "nano_visible=%s hover_geom=%s",
                self._is_autohidden,
                self.isVisible(),
                _hg,
            )
            # Make sure it's shown and can receive mouse events
            self._autohide_hover_area.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, False)
            # Show and raise the hover area
            if not self._autohide_hover_area.isVisible():
                self._autohide_hover_area.show()
            self._autohide_hover_area.raise_()
            # Show indicator sliver at the edge when enabled (matches nano outline; gradient pulse every 12s)
            if getattr(self, 'nano_autohide_indicator', True) and hasattr(self, '_autohide_sliver') and self._autohide_sliver and self._docked_edge:
                self._autohide_sliver.set_slide_opacity_full()
                _fi = getattr(self, "_force_full_width_sliver_ignition", False)
                if _fi:
                    self._force_full_width_sliver_ignition = False
                self._autohide_sliver.show_sliver(force_ignition=_fi)
            # Ensure it's on top and can receive events
            self._autohide_hover_area.setWindowState(Qt.WindowState.WindowNoState)
            # Avoid forcing a nested event loop here; it can cascade enter/leave events and timer creation on Windows.
            self._autohide_hover_area.update()
        else:
            logger.debug(
                "[nano autohide] _update_autohide_hover_area: branch=hide_hotspot "
                "(nano visible and not autohidden — hover not interactive)"
            )
            # Hide hover area when window is visible (mouse over window keeps it visible)
            self._autohide_hover_area.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
            self._autohide_hover_area.hide()
            if hasattr(self, '_autohide_sliver') and self._autohide_sliver:
                if self._autohide_keep_full_width_sliver_visible():
                    self._autohide_sliver.set_slide_opacity_full()
                    _fi = getattr(self, "_force_full_width_sliver_ignition", False)
                    if _fi:
                        self._force_full_width_sliver_ignition = False
                    self._autohide_sliver.show_sliver(force_ignition=_fi)
                else:
                    self._autohide_sliver.hide_sliver()
    
    def reveal_for_playlist_drag(self):
        """Reveal the nano player window when it is autohidden, so the user can see where to attach the playlist they are dragging. Does not show the playlist window (user is dragging it)."""
        if self.isMinimized():
            return
        if not self._docked_edge or not self.nano_autohide_when_docked or not self._is_autohidden:
            return
        self._run_autohide_reveal()

    def _check_autohide_after_leave(self):
        """Check if window should hide after mouse leaves hover area."""
        if self.isMinimized():
            return
        if not self._docked_edge or not self.nano_autohide_when_docked:
            return
        if getattr(self.parent_window, '_is_dragging_nano_playlist_window', False):
            return
        # Don't autohide while user is resizing (avoids flash when resize drag borders on hover)
        if self._nano_horizontal_resize_active():
            return
        
        # Don't autohide if any nano or nano-playlist menu is open
        if self._is_any_nano_menu_open():
            return
        
        # Check if mouse is over the window, any menu/dialog, or docked playlist
        global_pos = QCursor.pos()
        window_geometry = self.frameGeometry()
        mouse_over_window = window_geometry.contains(global_pos)
        
        mouse_over_menu = False
        if self._context_menu and self._context_menu.isVisible():
            try:
                mouse_over_menu = self._context_menu.geometry().contains(global_pos)
            except RuntimeError:
                pass
        if not mouse_over_menu and getattr(self, '_album_menu_dialog', None) and self._album_menu_dialog.isVisible():
            try:
                mouse_over_menu = QRect(self._album_menu_dialog.mapToGlobal(QPoint(0, 0)), self._album_menu_dialog.size()).contains(global_pos)
            except RuntimeError:
                pass
        if not mouse_over_menu and getattr(self, '_track_menu_dialog', None) and self._track_menu_dialog.isVisible():
            try:
                mouse_over_menu = QRect(self._track_menu_dialog.mapToGlobal(QPoint(0, 0)), self._track_menu_dialog.size()).contains(global_pos)
            except RuntimeError:
                pass
        if not mouse_over_menu and self._cursor_over_nano_playlist_search_filter_shell(global_pos):
            mouse_over_menu = True
        
        mouse_over_playlist = False
        if self._is_nano_playlist_docked():
            pl = self.parent_window.nano_detached_playlist_window
            pl_rect = QRect(pl.mapToGlobal(QPoint(0, 0)), pl.size())
            mouse_over_playlist = pl_rect.contains(global_pos)
        
        # Don't hide during grace period after reveal (lets user move onto nano)
        if time.monotonic() < getattr(self, '_autohide_reveal_grace_until', 0):
            return
        # Schedule hide (with delay) if mouse is not over window, menu, or docked playlist
        if not mouse_over_window and not mouse_over_menu and not mouse_over_playlist:
            self._schedule_autohide_hide()
    
    def _get_autohide_animation_ms(self):
        """Duration (ms) for autohide motion/fades (0 = no timed animation). Clamped 0–600; default 200.
        Meaning depends on nano_autohide_transition: slide = position (+ sliver); instant = sliver only when masked; fade = window opacity + sliver."""
        try:
            w = self.parent_window.settings.get("nano_autohide_animation_ms", 200)
            v = int(w)
        except (TypeError, ValueError):
            v = 200
        return max(0, min(600, v))

    def _autohide_crossfade_opacity_duration_ms(self, base_ms):
        """Opacity runs longer than position on fade / slide_fade so the cross-fade reads clearly."""
        if base_ms <= 0:
            return 0
        # ~1.65× motion duration (capped) so window opacity spends more time in the mid-range
        return int(min(960, round(base_ms * 1.65)))

    def _autohide_transition_mode(self):
        """Normalized autohide transition id (slide, instant, fade, slide_elastic, …)."""
        return _normalize_nano_autohide_transition(getattr(self, "nano_autohide_transition", "fade"))

    def _autohide_transition_sync_playlist_motion(self, trans):
        """Playlist animates with nano for these modes (not instant)."""
        return trans in (
            "fade", "slide", "slide_elastic", "slide_overshoot", "slide_fade",
        )

    def _autohide_attached_playlist_window(self):
        pw = getattr(self, "parent_window", None)
        if not pw:
            return None
        return getattr(pw, "nano_detached_playlist_window", None)

    def _finalize_autohide_playlist_hidden(self):
        """After playlist has animated off with nano (or at end of fade): hide and reset opacity.

        Only runs when this autohide pass included the linked playlist (flag set in
        _perform_autohide_hide_offscreen). Must not hide when the playlist is detached —
        _after_hide_move_done always runs for nano slide/fade and used to call this
        unconditionally, which hid the playlist even when not linked.
        """
        if not getattr(self, "_nano_playlist_was_visible_before_autohide", False):
            return
        pl = self._autohide_attached_playlist_window()
        if not pl:
            return
        try:
            pl.hide()
            pl.setWindowOpacity(1.0)
        except RuntimeError:
            pass

    def _stop_autohide_pos_animation(self):
        anim = getattr(self, "_autohide_pos_anim", None)
        if anim is None:
            return
        self._autohide_pos_anim = None
        try:
            anim.stop()
            anim.deleteLater()
        except Exception:
            pass

    def _snap_autohide_pos_animation_to_end(self):
        """Complete any running slide so pos() is stable before save/move (avoids mid-animation saved_pos)."""
        anim = getattr(self, "_autohide_pos_anim", None)
        if anim is None:
            return
        try:
            anim.setCurrentTime(anim.duration())
        except Exception:
            pass
        self._autohide_pos_anim = None
        try:
            anim.stop()
            anim.deleteLater()
        except Exception:
            pass

    def _position_autohide_sliver_mask_for_animation(self, slide_opacity_start=None):
        """Show the edge sliver above nano during slide so movement reads as into the slot, not past it.
        slide_opacity_start: if set (e.g. 0.0 for fade-in), sliver opacity before show_sliver; else full opacity."""
        if not getattr(self, "nano_autohide_indicator", True):
            return False
        if not self._docked_edge or not self.nano_autohide_when_docked:
            return False
        if self._docked_edge not in ("top", "bottom"):
            return False
        screen = self._screen_for_nano_window()
        if not screen:
            return False
        if self._autohide_sliver is None:
            self._autohide_sliver = AutohideSliverWindow(self)
            self._autohide_sliver.hide()
        screen_geometry = screen.availableGeometry()
        if self._is_autohidden and getattr(self, "_autohide_saved_pos", None) is not None:
            nano_left = self._autohide_saved_pos.x()
            nano_width = self.frameGeometry().width()
        else:
            nano_left = self.frameGeometry().left()
            nano_width = self.frameGeometry().width()
        nano_right = nano_left + nano_width
        hover_left = nano_left
        hover_right = nano_right
        if getattr(self, "_autohide_playlist_saved_rect", None) is not None:
            pr = self._autohide_playlist_saved_rect
            hover_left = min(hover_left, pr.left())
            hover_right = max(hover_right, pr.right())
        if getattr(self, "nano_autohide_indicator_width_mode", "player") == "screen":
            hover_left = screen_geometry.left()
            hover_right = screen_geometry.right()
        hover_left = max(screen_geometry.left(), hover_left)
        hover_right = min(screen_geometry.right(), hover_right)
        hover_width = max(0, hover_right - hover_left)
        h = getattr(self, "nano_autohide_indicator_height", _AUTOHIDE_SLIVER_HEIGHT_DEFAULT)
        h = max(1, min(10, int(h)))
        if self._docked_edge == "top":
            self._autohide_sliver.set_dock_edge("top")
            sliver_y_top = screen_geometry.top() - 1
            self._autohide_sliver.setGeometry(hover_left, sliver_y_top, hover_width, h)
        else:
            self._autohide_sliver.set_dock_edge("bottom")
            sliver_y_bottom = screen_geometry.bottom() - h + 1
            self._autohide_sliver.setGeometry(hover_left, sliver_y_bottom, hover_width, h)
        if slide_opacity_start is not None:
            self._autohide_sliver.set_slide_opacity(slide_opacity_start)
        else:
            self._autohide_sliver.set_slide_opacity_full()
        self._autohide_sliver.show_sliver()
        return True

    def _autohide_reveal_target_point(self):
        if getattr(self, "_autohide_saved_pos", None) is not None:
            return QPoint(self._autohide_saved_pos)
        if self._docked_edge == "top" and self._docked_y_position is not None:
            return QPoint(self.x(), int(self._docked_y_position))
        if self._docked_edge == "bottom" and self._docked_y_position is not None:
            return QPoint(self.x(), int(self._docked_y_position))
        return self.pos()

    def _autohide_frame_is_past_hide_line(self):
        """True if the nano frame is still in the off-screen band used after autohide hide (not docked visible)."""
        if self._docked_edge not in ("top", "bottom"):
            return False
        screen = self._screen_for_nano_window()
        if not screen:
            return False
        sg = screen.availableGeometry()
        fg = self.frameGeometry()
        if self._docked_edge == "top":
            return fg.bottom() < sg.top() - 8
        return fg.top() > sg.bottom() + 8

    def _autohide_reveal_should_failsafe(self):
        """Stuck reveal: _is_autohidden is False but opacity ~0 or frame still off-screen (interrupted animation)."""
        if not self.nano_autohide_when_docked or not self._docked_edge or self._is_autohidden:
            return False
        if not self.isVisible():
            return False
        # Fade/slide+fade reveal (and fade hide) legitimately hold opacity near 0 while _autohide_pos_anim runs.
        # _check_autohide (100ms) would otherwise call _recover_stuck_autohide_reveal and snap to full opacity.
        if getattr(self, "_autohide_pos_anim", None) is not None:
            return False
        try:
            op = float(self.windowOpacity())
        except Exception:
            op = 1.0
        if op < 0.08:
            return True
        if self._autohide_frame_is_past_hide_line():
            return True
        return False

    def _recover_stuck_autohide_reveal(self):
        """Force nano back on-screen after a failed/stuck reveal (hover hotspot uses this when failsafe triggers)."""
        if self.isMinimized():
            return
        logger.info(
            "[nano autohide] _recover_stuck_autohide_reveal: pos=%s opacity=%.3f docked=%s",
            self.pos(),
            float(self.windowOpacity()),
            self._docked_edge,
        )
        self._snap_autohide_pos_animation_to_end()
        self._autohide_hide_timer.stop()
        self._autohide_hide_pending = False
        target = self._autohide_reveal_target_point()
        self.show()
        self.setWindowOpacity(1.0)
        self.move(target)
        if hasattr(self, "_autohide_sliver") and self._autohide_sliver:
            try:
                self._autohide_sliver.set_slide_opacity_full()
            except Exception:
                pass
        self._apply_autohide_reveal_after_move()

    def _bump_autohide_enable_grace_for_redock(self):
        """Brief grace after snapping to dock so hide scheduling does not race geometry (undock/redock vs menu toggle)."""
        if not getattr(self, "nano_autohide_when_docked", False):
            return
        t = time.monotonic() + 0.45
        if t > getattr(self, "_autohide_enable_grace_until", 0):
            self._autohide_enable_grace_until = t

    def bump_autohide_grace_after_external_reveal(self, *, grace_secs: float | None = None) -> None:
        """Keep nano visible after IV (or similar overlay) closes — autohide must not fire instantly."""
        if not getattr(self, "nano_autohide_when_docked", False) or not self._docked_edge:
            return
        delay = float(getattr(self, "nano_autohide_delay_seconds", 1.0) or 0.0)
        if grace_secs is None:
            grace_secs = max(2.5, delay + 1.5)
        t = time.monotonic() + float(grace_secs)
        if t > getattr(self, "_autohide_reveal_grace_until", 0):
            self._autohide_reveal_grace_until = t
        if t > getattr(self, "_autohide_enable_grace_until", 0):
            self._autohide_enable_grace_until = t
        self._autohide_hide_pending = False
        try:
            self._autohide_hide_timer.stop()
        except Exception:
            pass
        if getattr(self, "_is_autohidden", False):
            try:
                self._run_autohide_reveal()
            except Exception:
                pass
        else:
            try:
                self.setWindowOpacity(1.0)
            except Exception:
                pass
            try:
                self._update_autohide_hover_area()
            except Exception:
                pass

    def _apply_autohide_reveal_after_move(self):
        """After nano is back on-screen (instant or end of slide-in): playlist, grace, refresh."""
        self._autohide_hide_timer.stop()
        self._autohide_hide_pending = False
        if getattr(self, "_nano_playlist_was_visible_before_autohide", False) and self.parent_window and getattr(self.parent_window, "nano_detached_playlist_window", None):
            pl = self.parent_window.nano_detached_playlist_window
            pl.setWindowOpacity(1.0)
            pl.show()
            pl.raise_()
            self._nano_playlist_was_visible_before_autohide = False
        self._autohide_playlist_saved_rect = None
        self._refresh_nano_external_info_visibility_after_restore()
        # Ensure a short grace after the animation ends (covers any clock jitter vs. start-of-reveal grace).
        _t = time.monotonic() + self._AUTOHIDE_REVEAL_GRACE_SECS
        if _t > getattr(self, "_autohide_reveal_grace_until", 0):
            self._autohide_reveal_grace_until = _t
        if getattr(self, "nano_always_on_top", False):
            try:
                self.raise_()
            except RuntimeError:
                pass
        self._update_autohide_hover_area()

    def _reveal_attached_playlist_with_instant_nano(self):
        """Show docked playlist in the same moment as instant nano reveal (before optional sliver-only fade)."""
        if not getattr(self, "_nano_playlist_was_visible_before_autohide", False):
            return
        pl = self._autohide_attached_playlist_window()
        pr = getattr(self, "_autohide_playlist_saved_rect", None)
        if not pl or pr is None or not pr.isValid():
            self._nano_playlist_was_visible_before_autohide = False
            return
        try:
            pl.setGeometry(pr)
            pl.setWindowOpacity(1.0)
            pl.show()
            pl.raise_()
        except RuntimeError:
            pass
        self._nano_playlist_was_visible_before_autohide = False

    def _run_autohide_reveal(self):
        """Reveal nano from off-screen. Behavior depends on nano_autohide_transition (slide | instant | fade)."""
        if self.isMinimized():
            return
        if not self._is_autohidden:
            logger.debug(
                "[nano autohide] _run_autohide_reveal: skipped (not _is_autohidden) opacity=%.3f",
                float(self.windowOpacity()),
            )
            return
        logger.debug(
            "[nano autohide] _run_autohide_reveal: starting pos=%s opacity=%.3f transition=%s",
            self.pos(),
            float(self.windowOpacity()),
            getattr(self, "nano_autohide_transition", None),
        )
        self._snap_autohide_pos_animation_to_end()
        # _is_autohidden becomes False before the fade/slide finishes, so _check_autohide can otherwise
        # schedule a hide while the window is still transparent or off-screen — stopping the animation
        # leaves windowOpacity stuck near 0. Grace from reveal start + animation length matches _apply_* end grace.
        _ms = self._get_autohide_animation_ms()
        target = self._autohide_reveal_target_point()
        saved_nano_for_pl = QPoint(self._autohide_saved_pos) if getattr(self, "_autohide_saved_pos", None) is not None else None
        if getattr(self, "_autohide_saved_pos", None) is not None:
            self._autohide_saved_pos = None
        self.show()
        # Reassert Z-order when pinned on top: show() alone does not always restore stacking above other apps
        # after autohide (Windows may leave us below the foreground app until activate). Sliver uses raise_ in
        # show_sliver(); nano reveal should too so the panel matches the sliver’s “always visible” affordance.
        if getattr(self, "nano_always_on_top", False):
            try:
                self.raise_()
            except RuntimeError:
                pass
        self._is_autohidden = False
        if hasattr(self, "_autohide_hover_area") and self._autohide_hover_area:
            self._autohide_hover_area.hide()
        masked = self._position_autohide_sliver_mask_for_animation()
        if not masked:
            if hasattr(self, "_autohide_sliver") and self._autohide_sliver:
                self._autohide_sliver.hide_sliver()
        ms = _ms
        if ms <= 0:
            self.setWindowOpacity(1.0)
            self.move(target)
            self._apply_autohide_reveal_after_move()
            return
        self._stop_autohide_pos_animation()
        if masked:
            self._autohide_sliver.set_slide_opacity_full()
        trans = self._autohide_transition_mode()
        # Avoid one frame at full opacity at the pre-reveal position (pl_win.show() can flush paints).
        if trans in ("fade", "slide_fade"):
            self.setWindowOpacity(0.0)
        else:
            self.setWindowOpacity(1.0)
        op_ms = (
            self._autohide_crossfade_opacity_duration_ms(ms)
            if trans in ("fade", "slide_fade")
            else ms
        )
        _dur = max(ms, op_ms) if trans in ("fade", "slide_fade") else ms
        _extra = (_dur / 1000.0) + 0.08 if _dur > 0 else 0.0
        self._autohide_reveal_grace_until = time.monotonic() + self._AUTOHIDE_REVEAL_GRACE_SECS + _extra
        pr_rect = getattr(self, "_autohide_playlist_saved_rect", None)
        pl_win = self._autohide_attached_playlist_window()
        sync_pl = (
            getattr(self, "_nano_playlist_was_visible_before_autohide", False)
            and pr_rect is not None
            and pr_rect.isValid()
            and saved_nano_for_pl is not None
            and pl_win is not None
            and self._autohide_transition_sync_playlist_motion(trans)
        )
        pl_start = None
        pl_end = None
        if sync_pl:
            pl_tl = pr_rect.topLeft()
            nano_off = self.pos()
            pl_start = pl_tl + (nano_off - saved_nano_for_pl)
            pl_end = pl_tl
            pl_win.raise_()
            # Fade: final rect + invisible before show(). Slide+fade: invisible at pl_start (both avoid a bright flash).
            if trans == "fade":
                pl_win.setWindowOpacity(0.0)
                pl_win.setGeometry(QRect(pl_end, pr_rect.size()))
            elif trans == "slide_fade":
                pl_win.setWindowOpacity(0.0)
                pl_win.setGeometry(QRect(pl_start, pr_rect.size()))
            else:
                pl_win.setGeometry(QRect(pl_start, pr_rect.size()))
            pl_win.show()
            if trans not in ("fade", "slide_fade"):
                pl_win.setWindowOpacity(1.0)

        def _on_reveal_done():
            self._autohide_pos_anim = None
            self.setWindowOpacity(1.0)
            if sync_pl and pl_win:
                try:
                    pl_win.setWindowOpacity(1.0)
                except RuntimeError:
                    pass
            self._apply_autohide_reveal_after_move()

        if trans == "fade":
            # Pure opacity: snap to revealed geometry, then fade in (no slide — that is slide_fade).
            self.move(target)
            self.setWindowOpacity(0.0)
            if sync_pl and pl_win:
                pl_win.setWindowOpacity(0.0)
            ease_op = QEasingCurve.Type.InOutQuad
            par = QParallelAnimationGroup(self)
            op_a = QPropertyAnimation(self, b"windowOpacity", self)
            op_a.setDuration(op_ms)
            op_a.setStartValue(0.0)
            op_a.setEndValue(1.0)
            op_a.setEasingCurve(QEasingCurve(ease_op))
            par.addAnimation(op_a)
            if masked and not self._autohide_keep_full_width_sliver_visible():
                eff = self._autohide_sliver._ensure_slide_opacity_effect()
                sliver_fade = QPropertyAnimation(eff, b"opacity", self)
                sliver_fade.setDuration(op_ms)
                sliver_fade.setStartValue(1.0)
                sliver_fade.setEndValue(0.0)
                sliver_fade.setEasingCurve(QEasingCurve(ease_op))
                par.addAnimation(sliver_fade)
            if sync_pl and pl_win:
                pl_op = QPropertyAnimation(pl_win, b"windowOpacity", self)
                pl_op.setDuration(op_ms)
                pl_op.setStartValue(0.0)
                pl_op.setEndValue(1.0)
                pl_op.setEasingCurve(QEasingCurve(ease_op))
                par.addAnimation(pl_op)
            par.finished.connect(_on_reveal_done)
            self._autohide_pos_anim = par
            par.start()
            return

        if trans == "instant":
            self.move(target)
            self._reveal_attached_playlist_with_instant_nano()
            if masked:
                if self._autohide_keep_full_width_sliver_visible():
                    if self._autohide_sliver is not None:
                        self._autohide_sliver.set_slide_opacity_full()
                    _on_reveal_done()
                else:
                    eff = self._autohide_sliver._ensure_slide_opacity_effect()
                    fade_anim = QPropertyAnimation(eff, b"opacity", self)
                    fade_anim.setDuration(ms)
                    fade_anim.setStartValue(1.0)
                    fade_anim.setEndValue(0.0)
                    fade_anim.setEasingCurve(QEasingCurve(QEasingCurve.Type.OutCubic))
                    fade_anim.finished.connect(_on_reveal_done)
                    self._autohide_pos_anim = fade_anim
                    fade_anim.start()
            else:
                _on_reveal_done()
            return

        if trans == "slide_fade":
            self.setWindowOpacity(0.0)
            if sync_pl and pl_win:
                pl_win.setWindowOpacity(0.0)
            ease_pos = QEasingCurve.Type.OutCubic
            ease_op = QEasingCurve.Type.InOutQuad
            par = QParallelAnimationGroup(self)
            pos_a = QPropertyAnimation(self, b"pos", self)
            pos_a.setDuration(ms)
            pos_a.setStartValue(self.pos())
            pos_a.setEndValue(target)
            pos_a.setEasingCurve(QEasingCurve(ease_pos))
            par.addAnimation(pos_a)
            op_a = QPropertyAnimation(self, b"windowOpacity", self)
            op_a.setDuration(op_ms)
            op_a.setStartValue(0.0)
            op_a.setEndValue(1.0)
            op_a.setEasingCurve(QEasingCurve(ease_op))
            par.addAnimation(op_a)
            if masked and not self._autohide_keep_full_width_sliver_visible():
                eff = self._autohide_sliver._ensure_slide_opacity_effect()
                sliver_fade = QPropertyAnimation(eff, b"opacity", self)
                sliver_fade.setDuration(op_ms)
                sliver_fade.setStartValue(1.0)
                sliver_fade.setEndValue(0.0)
                sliver_fade.setEasingCurve(QEasingCurve(ease_op))
                par.addAnimation(sliver_fade)
            if sync_pl and pl_win and pl_start is not None and pl_end is not None:
                pl_pos = QPropertyAnimation(pl_win, b"pos", self)
                pl_pos.setDuration(ms)
                pl_pos.setStartValue(pl_start)
                pl_pos.setEndValue(pl_end)
                pl_pos.setEasingCurve(QEasingCurve(ease_pos))
                par.addAnimation(pl_pos)
                pl_op = QPropertyAnimation(pl_win, b"windowOpacity", self)
                pl_op.setDuration(op_ms)
                pl_op.setStartValue(0.0)
                pl_op.setEndValue(1.0)
                pl_op.setEasingCurve(QEasingCurve(ease_op))
                par.addAnimation(pl_op)
            par.finished.connect(_on_reveal_done)
            self._autohide_pos_anim = par
            par.start()
            return

        ease_out = _autohide_pos_easing_out_type(trans)
        # slide (smooth), slide_elastic, slide_overshoot
        if masked:
            group = QParallelAnimationGroup(self)
            pos_anim = QPropertyAnimation(self, b"pos", self)
            pos_anim.setDuration(ms)
            pos_anim.setStartValue(self.pos())
            pos_anim.setEndValue(target)
            pos_anim.setEasingCurve(QEasingCurve(ease_out))
            group.addAnimation(pos_anim)
            if not self._autohide_keep_full_width_sliver_visible():
                eff = self._autohide_sliver._ensure_slide_opacity_effect()
                sliver_fade = QPropertyAnimation(eff, b"opacity", self)
                sliver_fade.setDuration(ms)
                sliver_fade.setStartValue(1.0)
                sliver_fade.setEndValue(0.0)
                sliver_fade.setEasingCurve(QEasingCurve(QEasingCurve.Type.OutCubic))
                group.addAnimation(sliver_fade)
            if sync_pl and pl_win and pl_start is not None and pl_end is not None:
                pl_pos = QPropertyAnimation(pl_win, b"pos", self)
                pl_pos.setDuration(ms)
                pl_pos.setStartValue(pl_start)
                pl_pos.setEndValue(pl_end)
                pl_pos.setEasingCurve(QEasingCurve(ease_out))
                group.addAnimation(pl_pos)
            group.finished.connect(_on_reveal_done)
            self._autohide_pos_anim = group
            group.start()
            return
        if sync_pl and pl_win and pl_start is not None and pl_end is not None:
            group = QParallelAnimationGroup(self)
            anim = QPropertyAnimation(self, b"pos", self)
            anim.setDuration(ms)
            anim.setStartValue(self.pos())
            anim.setEndValue(target)
            anim.setEasingCurve(QEasingCurve(ease_out))
            group.addAnimation(anim)
            pl_pos = QPropertyAnimation(pl_win, b"pos", self)
            pl_pos.setDuration(ms)
            pl_pos.setStartValue(pl_start)
            pl_pos.setEndValue(pl_end)
            pl_pos.setEasingCurve(QEasingCurve(ease_out))
            group.addAnimation(pl_pos)
            group.finished.connect(_on_reveal_done)
            self._autohide_pos_anim = group
            group.start()
            return
        anim = QPropertyAnimation(self, b"pos", self)
        anim.setDuration(ms)
        anim.setStartValue(self.pos())
        anim.setEndValue(target)
        anim.setEasingCurve(QEasingCurve(ease_out))
        anim.finished.connect(_on_reveal_done)
        self._autohide_pos_anim = anim
        anim.start()

    def _finalize_autohide_hidden_state(self):
        """After nano is fully off-screen (instant or end of slide-out)."""
        if self.isMinimized():
            self._autohide_hide_pending = False
            self._autohide_pos_anim = None
            return
        self._autohide_pos_anim = None
        self._is_autohidden = True
        self._autohide_hide_pending = False
        logger.debug(
            "[nano autohide] _finalize_autohide_hidden_state: is_autohidden=True pos=%s opacity=%.3f "
            "-> _update_autohide_hover_area",
            self.pos(),
            float(self.windowOpacity()),
        )
        self._update_autohide_hover_area()

    def _perform_autohide_hide_offscreen(self):
        """Save position, hide docked playlist if any, slide or move nano off-screen."""
        if self.isMinimized():
            self._autohide_hide_pending = False
            logger.debug("[nano autohide] _perform_autohide_hide_offscreen: skipped (OS minimized)")
            return
        if self._nano_horizontal_resize_active():
            self._autohide_hide_pending = False
            logger.debug("[nano autohide] _perform_autohide_hide_offscreen: skipped (horizontal resize)")
            return
        logger.debug(
            "[nano autohide] _perform_autohide_hide_offscreen: start pos=%s opacity=%.3f transition=%s ms=%s",
            self.pos(),
            float(self.windowOpacity()),
            self._autohide_transition_mode(),
            self._get_autohide_animation_ms(),
        )
        self._snap_autohide_pos_animation_to_end()
        screen = self._screen_for_nano_window()
        if not screen:
            logger.debug("[nano autohide] _perform_autohide_hide_offscreen: abort (no screen)")
            self._autohide_hide_pending = False
            return
        current_pos = self.pos()
        if current_pos is not None:
            self._autohide_saved_pos = current_pos
        screen_rect = screen.geometry()
        window_height = self.height()
        if self._docked_edge == "top":
            end = QPoint(self.x(), screen_rect.top() - window_height - 20)
        elif self._docked_edge == "bottom":
            end = QPoint(self.x(), screen_rect.bottom() + 20)
        else:
            self._autohide_hide_pending = False
            return
        ms = self._get_autohide_animation_ms()
        trans = self._autohide_transition_mode()
        op_ms = (
            self._autohide_crossfade_opacity_duration_ms(ms)
            if trans in ("fade", "slide_fade")
            else ms
        )
        if self._is_nano_playlist_docked():
            pl = self.parent_window.nano_detached_playlist_window
            self._autohide_playlist_saved_rect = QRect(pl.mapToGlobal(QPoint(0, 0)), pl.size())
            self._nano_playlist_was_visible_before_autohide = True
            if ms <= 0 or trans == "instant":
                pl.hide()
        else:
            self._autohide_playlist_saved_rect = None
            self._nano_playlist_was_visible_before_autohide = False
        if ms <= 0:
            self.setWindowOpacity(1.0)
            self._position_autohide_sliver_mask_for_animation()
            self.move(end)
            self._finalize_autohide_hidden_state()
            return
        self._stop_autohide_pos_animation()
        self.setWindowOpacity(1.0)
        # Full-width pinned sliver: do not zero opacity at hide start (would flash hidden → visible at end).
        if self._autohide_keep_full_width_sliver_visible():
            masked = self._position_autohide_sliver_mask_for_animation()
        else:
            masked = self._position_autohide_sliver_mask_for_animation(slide_opacity_start=0.0)
        pl_win = None
        if self._is_nano_playlist_docked() and ms > 0 and self._autohide_transition_sync_playlist_motion(trans):
            pl_win = self._autohide_attached_playlist_window()
        slide_delta = end - current_pos

        def _after_hide_move_done():
            self._autohide_pos_anim = None
            self._finalize_autohide_playlist_hidden()
            self._finalize_autohide_hidden_state()

        def _after_hide_fade_then_move():
            self._autohide_pos_anim = None
            self._finalize_autohide_playlist_hidden()
            self.move(end)
            self._finalize_autohide_hidden_state()

        if trans == "fade":
            if masked:
                par = QParallelAnimationGroup(self)
                nano_fade = QPropertyAnimation(self, b"windowOpacity", self)
                nano_fade.setDuration(op_ms)
                nano_fade.setStartValue(1.0)
                nano_fade.setEndValue(0.0)
                nano_fade.setEasingCurve(QEasingCurve(QEasingCurve.Type.InOutQuad))
                par.addAnimation(nano_fade)
                if not self._autohide_keep_full_width_sliver_visible():
                    eff = self._autohide_sliver._ensure_slide_opacity_effect()
                    sliver_fade = QPropertyAnimation(eff, b"opacity", self)
                    sliver_fade.setDuration(op_ms)
                    sliver_fade.setStartValue(0.0)
                    sliver_fade.setEndValue(1.0)
                    sliver_fade.setEasingCurve(QEasingCurve(QEasingCurve.Type.InOutQuad))
                    par.addAnimation(sliver_fade)
                if pl_win:
                    pl_fade = QPropertyAnimation(pl_win, b"windowOpacity", self)
                    pl_fade.setDuration(op_ms)
                    pl_fade.setStartValue(1.0)
                    pl_fade.setEndValue(0.0)
                    pl_fade.setEasingCurve(QEasingCurve(QEasingCurve.Type.InOutQuad))
                    par.addAnimation(pl_fade)
                par.finished.connect(_after_hide_fade_then_move)
                self._autohide_pos_anim = par
                par.start()
                return
            nano_fade = QPropertyAnimation(self, b"windowOpacity", self)
            nano_fade.setDuration(op_ms)
            nano_fade.setStartValue(1.0)
            nano_fade.setEndValue(0.0)
            nano_fade.setEasingCurve(QEasingCurve(QEasingCurve.Type.InOutQuad))
            if pl_win:
                par = QParallelAnimationGroup(self)
                par.addAnimation(nano_fade)
                pl_fade = QPropertyAnimation(pl_win, b"windowOpacity", self)
                pl_fade.setDuration(op_ms)
                pl_fade.setStartValue(1.0)
                pl_fade.setEndValue(0.0)
                pl_fade.setEasingCurve(QEasingCurve(QEasingCurve.Type.InOutQuad))
                par.addAnimation(pl_fade)
                par.finished.connect(_after_hide_fade_then_move)
                self._autohide_pos_anim = par
                par.start()
            else:
                nano_fade.finished.connect(_after_hide_fade_then_move)
                self._autohide_pos_anim = nano_fade
                nano_fade.start()
            return

        if trans == "instant":
            self.move(end)
            if masked:
                if self._autohide_keep_full_width_sliver_visible():
                    if self._autohide_sliver is not None:
                        self._autohide_sliver.set_slide_opacity_full()
                    _after_hide_move_done()
                else:
                    eff = self._autohide_sliver._ensure_slide_opacity_effect()
                    fade_anim = QPropertyAnimation(eff, b"opacity", self)
                    fade_anim.setDuration(ms)
                    fade_anim.setStartValue(0.0)
                    fade_anim.setEndValue(1.0)
                    fade_anim.setEasingCurve(QEasingCurve(QEasingCurve.Type.InCubic))
                    fade_anim.finished.connect(_after_hide_move_done)
                    self._autohide_pos_anim = fade_anim
                    fade_anim.start()
            else:
                _after_hide_move_done()
            return

        if trans == "slide_fade":
            ease_pos = QEasingCurve.Type.InCubic
            ease_op = QEasingCurve.Type.InOutQuad
            # Match motion duration to opacity: shorter ms made the slide finish off-screen while fade continued.
            hide_dur = op_ms
            par = QParallelAnimationGroup(self)
            nano_fade = QPropertyAnimation(self, b"windowOpacity", self)
            nano_fade.setDuration(hide_dur)
            nano_fade.setStartValue(1.0)
            nano_fade.setEndValue(0.0)
            nano_fade.setEasingCurve(QEasingCurve(ease_op))
            par.addAnimation(nano_fade)
            pos_anim = QPropertyAnimation(self, b"pos", self)
            pos_anim.setDuration(hide_dur)
            pos_anim.setStartValue(self.pos())
            pos_anim.setEndValue(end)
            pos_anim.setEasingCurve(QEasingCurve(ease_pos))
            par.addAnimation(pos_anim)
            if masked and not self._autohide_keep_full_width_sliver_visible():
                eff = self._autohide_sliver._ensure_slide_opacity_effect()
                sliver_fade = QPropertyAnimation(eff, b"opacity", self)
                sliver_fade.setDuration(hide_dur)
                sliver_fade.setStartValue(0.0)
                sliver_fade.setEndValue(1.0)
                sliver_fade.setEasingCurve(QEasingCurve(ease_op))
                par.addAnimation(sliver_fade)
            if pl_win:
                pl_fade = QPropertyAnimation(pl_win, b"windowOpacity", self)
                pl_fade.setDuration(hide_dur)
                pl_fade.setStartValue(1.0)
                pl_fade.setEndValue(0.0)
                pl_fade.setEasingCurve(QEasingCurve(ease_op))
                par.addAnimation(pl_fade)
                pl_pos = QPropertyAnimation(pl_win, b"pos", self)
                pl_pos.setDuration(hide_dur)
                pl_pos.setStartValue(pl_win.pos())
                pl_pos.setEndValue(pl_win.pos() + slide_delta)
                pl_pos.setEasingCurve(QEasingCurve(ease_pos))
                par.addAnimation(pl_pos)
            par.finished.connect(_after_hide_move_done)
            self._autohide_pos_anim = par
            par.start()
            return

        ease_in = _autohide_pos_easing_in_type(trans)
        # slide (smooth), slide_elastic, slide_overshoot
        if masked:
            group = QParallelAnimationGroup(self)
            pos_anim = QPropertyAnimation(self, b"pos", self)
            pos_anim.setDuration(ms)
            pos_anim.setStartValue(self.pos())
            pos_anim.setEndValue(end)
            pos_anim.setEasingCurve(QEasingCurve(ease_in))
            group.addAnimation(pos_anim)
            if not self._autohide_keep_full_width_sliver_visible():
                eff = self._autohide_sliver._ensure_slide_opacity_effect()
                sliver_fade = QPropertyAnimation(eff, b"opacity", self)
                sliver_fade.setDuration(ms)
                sliver_fade.setStartValue(0.0)
                sliver_fade.setEndValue(1.0)
                sliver_fade.setEasingCurve(QEasingCurve(QEasingCurve.Type.InCubic))
                group.addAnimation(sliver_fade)
            if pl_win:
                pl_pos = QPropertyAnimation(pl_win, b"pos", self)
                pl_pos.setDuration(ms)
                pl_pos.setStartValue(pl_win.pos())
                pl_pos.setEndValue(pl_win.pos() + slide_delta)
                pl_pos.setEasingCurve(QEasingCurve(ease_in))
                group.addAnimation(pl_pos)
            group.finished.connect(_after_hide_move_done)
            self._autohide_pos_anim = group
            group.start()
            return
        if pl_win:
            group = QParallelAnimationGroup(self)
            anim = QPropertyAnimation(self, b"pos", self)
            anim.setDuration(ms)
            anim.setStartValue(self.pos())
            anim.setEndValue(end)
            anim.setEasingCurve(QEasingCurve(ease_in))
            group.addAnimation(anim)
            pl_pos = QPropertyAnimation(pl_win, b"pos", self)
            pl_pos.setDuration(ms)
            pl_pos.setStartValue(pl_win.pos())
            pl_pos.setEndValue(pl_win.pos() + slide_delta)
            pl_pos.setEasingCurve(QEasingCurve(ease_in))
            group.addAnimation(pl_pos)
            group.finished.connect(_after_hide_move_done)
            self._autohide_pos_anim = group
            group.start()
            return
        anim = QPropertyAnimation(self, b"pos", self)
        anim.setDuration(ms)
        anim.setStartValue(self.pos())
        anim.setEndValue(end)
        anim.setEasingCurve(QEasingCurve(ease_in))
        anim.finished.connect(_after_hide_move_done)
        self._autohide_pos_anim = anim
        anim.start()

    def _check_autohide(self):
        """Check if window should show/hide based on mouse position relative to screen edge.
        
        Uses a simple timer-based approach that checks if mouse is within sensitivity
        pixels of the docked screen edge.
        """
        if self.isMinimized():
            return
        if not self._docked_edge or not self.nano_autohide_when_docked:
            return
        
        # Don't autohide while user is resizing (avoids flash when resize drag borders on hover)
        if self._nano_horizontal_resize_active():
            return
        
        # Don't autohide if any nano or nano-playlist menu is open
        if self._is_any_nano_menu_open():
            return
        
        # Don't autohide if we're in cooldown (window was just shown)
        if self._autohide_cooldown:
            return
        
        screen = QApplication.primaryScreen()
        if not screen:
            return
        
        # Get global mouse position; hotspot = docked edge of the nano, and only the nano's width (not full screen)
        global_pos = QCursor.pos()
        window_geometry = self.frameGeometry()
        window_height = window_geometry.height()
        # Horizontal span of the nano (when hidden we use saved pos for x)
        if self._is_autohidden and getattr(self, '_autohide_saved_pos', None) is not None:
            nano_left = self._autohide_saved_pos.x()
        else:
            nano_left = window_geometry.left()
        nano_width = window_geometry.width()
        mouse_in_nano_x = nano_left <= global_pos.x() <= nano_left + nano_width
        
        # Hotspot = only the sliver at the nano's docked edge (not the taskbar below or area above)
        # So restrict Y to a thin band at the edge so hovering on the taskbar doesn't reveal
        if self._docked_edge == 'top':
            edge_y = self._docked_y_position if self._docked_y_position is not None else 0
            # Sliver: from edge_y down to edge_y + sensitivity (top edge of nano bar)
            mouse_near_edge = mouse_in_nano_x and (edge_y <= global_pos.y() <= edge_y + self.nano_autohide_sensitivity)
        elif self._docked_edge == 'bottom':
            edge_y = (self._docked_y_position + window_height) if self._docked_y_position is not None else 0
            # Sliver: from edge_y - sensitivity up to edge_y (bottom edge of nano bar; taskbar is below edge_y)
            mouse_near_edge = mouse_in_nano_x and (edge_y - self.nano_autohide_sensitivity <= global_pos.y() <= edge_y)
        else:
            mouse_near_edge = False
        
        # Check if mouse is over the window
        mouse_over_window = window_geometry.contains(global_pos)
        
        # Check if mouse is over any menu or dialog (additional safety check)
        mouse_over_menu = False
        if self._context_menu and self._context_menu.isVisible():
            try:
                menu_geometry = self._context_menu.geometry()
                mouse_over_menu = menu_geometry.contains(global_pos)
            except RuntimeError:
                pass
        if not mouse_over_menu and getattr(self, '_album_menu_dialog', None) and self._album_menu_dialog.isVisible():
            try:
                dlg = self._album_menu_dialog
                mouse_over_menu = QRect(dlg.mapToGlobal(QPoint(0, 0)), dlg.size()).contains(global_pos)
            except RuntimeError:
                pass
        if not mouse_over_menu and getattr(self, '_track_menu_dialog', None) and self._track_menu_dialog.isVisible():
            try:
                dlg = self._track_menu_dialog
                mouse_over_menu = QRect(dlg.mapToGlobal(QPoint(0, 0)), dlg.size()).contains(global_pos)
            except RuntimeError:
                pass
        if not mouse_over_menu and self._cursor_over_nano_playlist_search_filter_shell(global_pos):
            mouse_over_menu = True
        
        # Check if mouse is over docked nano playlist (hovering playlist keeps both visible)
        mouse_over_playlist = False
        if self._is_nano_playlist_docked():
            pl = self.parent_window.nano_detached_playlist_window
            pl_rect = QRect(pl.mapToGlobal(QPoint(0, 0)), pl.size())
            mouse_over_playlist = pl_rect.contains(global_pos)
        
        # Show window if mouse is near docked edge, over window, over menu, or over docked playlist
        if mouse_near_edge or mouse_over_window or mouse_over_menu or mouse_over_playlist:
            if self._is_autohidden:
                logger.debug(
                    "[nano autohide] _check_autohide(100ms): calling _run_autohide_reveal "
                    "near_edge=%s over_win=%s",
                    mouse_near_edge,
                    mouse_over_window,
                )
                self._run_autohide_reveal()
            elif self._autohide_reveal_should_failsafe():
                logger.info("[nano autohide] _check_autohide: _recover_stuck_autohide_reveal()")
                self._recover_stuck_autohide_reveal()
        else:
            # Schedule hide once (with delay) or do it immediately; don't reschedule every 100ms or timer never fires
            if not self._autohide_hide_pending and getattr(self, "_autohide_pos_anim", None) is None:
                self._schedule_autohide_hide()
    
    def _schedule_autohide_hide(self):
        """Schedule the nano to hide after the configured delay. If delay is 0, hide immediately. Only call once per 'mouse left'."""
        if self.isMinimized():
            return
        if not self._docked_edge or not self.nano_autohide_when_docked:
            return
        if self._nano_horizontal_resize_active():
            return
        if getattr(self.parent_window, '_is_dragging_nano_playlist_window', False):
            return
        if time.monotonic() < getattr(self, "_autohide_enable_grace_until", 0):
            return
        if self._is_autohidden or not self.isVisible():
            return
        delay_ms = int(self.nano_autohide_delay_seconds * 1000)
        if delay_ms <= 0:
            self._do_autohide_hide()
            return
        self._autohide_hide_pending = True
        self._autohide_hide_timer.stop()
        self._autohide_hide_timer.start(delay_ms)
    
    def _do_autohide_hide(self):
        """Perform the actual hide (move offscreen). Called after delay or when delay is 0."""
        if self.isMinimized():
            self._autohide_hide_pending = False
            return
        if not self._docked_edge or not self.nano_autohide_when_docked:
            self._autohide_hide_pending = False
            return
        if self._nano_horizontal_resize_active():
            self._autohide_hide_pending = False
            return
        if getattr(self.parent_window, '_is_dragging_nano_playlist_window', False):
            self._autohide_hide_pending = False
            return
        if time.monotonic() < getattr(self, "_autohide_enable_grace_until", 0):
            self._autohide_hide_pending = False
            return
        if self._is_autohidden or not self.isVisible():
            self._autohide_hide_pending = False
            return
        if time.monotonic() < getattr(self, '_autohide_reveal_grace_until', 0):
            self._autohide_hide_pending = False
            return
        # If any menu is open, don't hide
        if self._is_any_nano_menu_open():
            self._autohide_hide_pending = False
            return
        # If mouse is back over nano, any menu/dialog, or docked playlist, don't hide (user returned before delay ended)
        global_pos = QCursor.pos()
        if self.frameGeometry().contains(global_pos):
            self._autohide_hide_pending = False
            return
        if self._context_menu and self._context_menu.isVisible() and self._context_menu.geometry().contains(global_pos):
            self._autohide_hide_pending = False
            return
        if getattr(self, '_album_menu_dialog', None) and self._album_menu_dialog.isVisible():
            try:
                if QRect(self._album_menu_dialog.mapToGlobal(QPoint(0, 0)), self._album_menu_dialog.size()).contains(global_pos):
                    self._autohide_hide_pending = False
                    return
            except RuntimeError:
                pass
        if getattr(self, '_track_menu_dialog', None) and self._track_menu_dialog.isVisible():
            try:
                if QRect(self._track_menu_dialog.mapToGlobal(QPoint(0, 0)), self._track_menu_dialog.size()).contains(global_pos):
                    self._autohide_hide_pending = False
                    return
            except RuntimeError:
                pass
        if self._cursor_over_nano_playlist_search_filter_shell(global_pos):
            self._autohide_hide_pending = False
            return
        if self._is_nano_playlist_docked():
            pl = self.parent_window.nano_detached_playlist_window
            pl_rect = QRect(pl.mapToGlobal(QPoint(0, 0)), pl.size())
            if pl_rect.contains(global_pos):
                self._autohide_hide_pending = False
                return
        self._perform_autohide_hide_offscreen()
    
    def _update_button_tooltip(self, button, full_text):
        """Update button tooltip to show full text if it would be truncated."""
        if not button or not full_text:
            return
        
        try:
            # Get the button's current geometry and font
            font = button.font()
            
            # Nano mode buttons use 11px font and 6px left padding, 1px right padding
            font.setPixelSize(11)
            if hasattr(self, "track_menu_btn") and button == self.track_menu_btn:
                _, available_width = self._nano_track_menu_text_rect_and_elide_width(button.rect())
            elif hasattr(self, "album_menu_btn") and button == self.album_menu_btn:
                _, available_width = self._nano_album_menu_text_rect_and_elide_width(button.rect())
            else:
                available_width = button.rect().adjusted(6, 2, -1, -2).width()

            # Check if text would be truncated
            font_metrics = QFontMetrics(font)
            text_width = font_metrics.horizontalAdvance(full_text)
            
            # Also check using elided text (more reliable)
            elided_text = font_metrics.elidedText(full_text, Qt.TextElideMode.ElideRight, available_width)
            would_be_truncated = (elided_text != full_text) or (text_width > available_width)
            
            # Set tooltip to full text if truncated, otherwise clear it (use default tooltip)
            if is_title_marquee_enabled(self) and would_be_truncated:
                button.setToolTip("")
            elif would_be_truncated:
                button.setToolTip(full_text)
            else:
                # Restore default tooltip based on button type
                if hasattr(self, 'album_menu_btn') and button == self.album_menu_btn:
                    button.setToolTip("Select Album")
                elif hasattr(self, 'track_menu_btn') and button == self.track_menu_btn:
                    button.setToolTip("Select Track")
        except Exception as e:
            # Silently fail - tooltip is not critical
            logger.debug(f"_update_button_tooltip: Error updating tooltip: {e}")
    
    def _on_prev_album(self):
        """Handle previous album button click."""
        if self.parent_window and hasattr(self.parent_window, 'playlist_sidebar') and self.parent_window.playlist_sidebar:
            self.parent_window.playlist_sidebar.load_previous_album()
    
    def _on_prev_track(self):
        """Handle previous track button click."""
        if self.parent_window:
            self.parent_window._trigger_previous_track()
    
    def _on_play_pause(self):
        """Handle play/pause button click."""
        if not self.parent_window or not self.parent_window.web_view or not self.parent_window.web_view.page():
            return
        if hasattr(self.parent_window, "_nb") and self.parent_window._nb() is not None:
            self.parent_window._trigger_play_pause()
            return
        
        # Get saved track number if available (for resuming playback on the same track)
        saved_track_number = None
        if self.parent_window and hasattr(self.parent_window, 'settings'):
            saved_track_number = self.parent_window.settings.get("last_played_track_number")
            if saved_track_number is not None:
                try:
                    saved_track_number = int(saved_track_number)
                except (ValueError, TypeError):
                    saved_track_number = None
        
        # Toggle play/pause via JavaScript with support for loading saved track or first track if needed
        js_code = f"""
        (function() {{
            var audio = document.querySelector('audio');
            
            // If audio exists and is ready, toggle play/pause
            if (audio && audio.readyState >= 2) {{  // HAVE_CURRENT_DATA or higher
                if (audio.paused) {{
                    var playPromise = audio.play();
                    if (playPromise !== undefined) {{
                        playPromise.catch(function(error) {{
                            console.log('Ben\\'s Bandcamp Player: audio.play() failed, trying fallback:', error);
                            // Fallback to clicking play button
                            var playBtn = document.querySelector('button[aria-label*="Play"], button[aria-label*="play"], .playbutton, .play-button');
                            if (playBtn) {{
                                playBtn.click();
                            }}
                        }});
                    }}
                }} else {{
                    audio.pause();
                }}
                return;
            }}
            
            // If audio exists but not ready, try clicking play button
            if (audio) {{
                var playBtn = document.querySelector('button[aria-label*="Play"], button[aria-label*="play"], .playbutton, .play-button');
                if (playBtn) {{
                    playBtn.click();
                    return;
                }}
            }}
            
            // No audio or play button found - need to load track
            // Check if this is a single track page
            var isSingleTrackPage = window.location.href.indexOf('/track/') !== -1;
            var player = document.querySelector('#player');
            
            if (isSingleTrackPage && player) {{
                // For singles, try to find and click the play button directly
                var playBtn = player.querySelector('.playbutton, .play-button, button[title*="play"], button[title*="Play"], button[aria-label*="play"], button[aria-label*="Play"]');
                if (playBtn && playBtn.offsetParent !== null) {{
                    playBtn.click();
                    return;
                }}
            }}
            
            // For albums, try clicking the saved track number or first track
            // Use a function with retry logic to wait for tracklist to be ready
            function loadTrackWithRetry(retryCount) {{
                retryCount = retryCount || 0;
                var maxRetries = 10;
                var retryDelay = 100;
                
                var tracklist = document.querySelector('#tracklist');
                if (!tracklist && retryCount < maxRetries) {{
                    // Tracklist not ready yet, retry
                    setTimeout(function() {{
                        loadTrackWithRetry(retryCount + 1);
                    }}, retryDelay);
                    return;
                }}
                
                if (!tracklist) {{
                    // Tracklist not found after retries, use fallback
                    var playBtn = document.querySelector('button[aria-label*="Play"], button[aria-label*="play"], .playbutton, .play-button');
                    if (playBtn) {{
                        playBtn.click();
                    }}
                    return;
                }}
                
                var targetTrack = null;
                var savedTrackNum = {saved_track_number if saved_track_number is not None else 'null'};
                
                // Try to find saved track number first (if available)
                if (savedTrackNum !== null && savedTrackNum > 0) {{
                    targetTrack = tracklist.querySelector('li.track[data-num="' + savedTrackNum + '"]');
                    // If saved track not found or not playable, fall back to first track
                    if (targetTrack) {{
                        var isPlayable = targetTrack.classList.contains('playable') || 
                                        targetTrack.classList.contains('has-audio') ||
                                        targetTrack.querySelector('.info') !== null;
                        if (!isPlayable) {{
                            targetTrack = null;
                        }}
                    }}
                }}
                
                // If no saved track or saved track not found, use first track
                if (!targetTrack) {{
                    // Find first track - try data-num="1" first, then fall back to first .track element
                    targetTrack = tracklist.querySelector('li.track[data-num="1"]');
                    if (!targetTrack) {{
                        // Fallback: get first track element
                        var tracks = tracklist.querySelectorAll('li.track.playable, li.track.has-audio, li.track');
                        if (tracks.length > 0) {{
                            targetTrack = tracks[0];
                        }}
                    }}
                }}
                
                if (targetTrack) {{
                    var infoDiv = targetTrack.querySelector('.info');
                    
                    // Step 1: Click target track to load it
                    if (infoDiv) {{
                        infoDiv.click();
                    }} else {{
                        targetTrack.click();
                    }}
                    
                    // Step 2: Wait for track to load, then try to play
                    setTimeout(function() {{
                        var audioElement = document.querySelector('audio');
                        if (audioElement) {{
                            var playPromise = audioElement.play();
                            if (playPromise !== undefined) {{
                                playPromise.catch(function(error) {{
                                    // Fallback: try play button
                                    var player = document.querySelector('#player');
                                    var playBtn = player ? player.querySelector('.playbutton, .play-button, button[title*="play"], button[title*="Play"]') : null;
                                    if (playBtn && playBtn.offsetParent !== null) {{
                                        playBtn.click();
                                    }}
                                }});
                            }}
                        }} else {{
                            // Audio not found yet, try play button
                            var player = document.querySelector('#player');
                            var playBtn = player ? player.querySelector('.playbutton, .play-button, button[title*="play"], button[title*="Play"]') : null;
                            if (playBtn && playBtn.offsetParent !== null) {{
                                playBtn.click();
                            }}
                        }}
                    }}, 800); // Wait 800ms for track to load
                    return;
                }} else {{
                    // No track found, use fallback
                    var playBtn = document.querySelector('button[aria-label*="Play"], button[aria-label*="play"], .playbutton, .play-button');
                    if (playBtn) {{
                        playBtn.click();
                    }}
                }}
            }}
            
            // Start loading track with retry
            loadTrackWithRetry();
            
            // Final fallback: try to find any play button
            var playBtn = document.querySelector('button[aria-label*="Play"], button[aria-label*="play"], .playbutton, .play-button');
            if (playBtn) {{
                playBtn.click();
            }}
        }})();
        """
        self.parent_window.web_view.page().runJavaScript(js_code)
    
    def _on_next_track(self):
        """Handle next track button click."""
        if self.parent_window:
            self.parent_window._trigger_next_track()
    
    def _on_next_album(self):
        """Handle next album button click."""
        if self.parent_window and hasattr(self.parent_window, 'playlist_sidebar') and self.parent_window.playlist_sidebar:
            self.parent_window.playlist_sidebar.load_next_album(manual=True)
    
    def _on_shuffle(self):
        """Handle shuffle button toggle - uses centralized PlayerWindow method."""
        if self.parent_window and hasattr(self.parent_window, 'toggle_shuffle'):
            self.parent_window.toggle_shuffle()
    
    def _on_repeat(self):
        """Handle repeat button toggle - uses centralized PlayerWindow method."""
        if self.parent_window and hasattr(self.parent_window, 'toggle_repeat'):
            self.parent_window.toggle_repeat()
    
    def _on_volume_click(self):
        """Handle volume button click - show volume popup."""
        if self.parent_window:
            self.parent_window.show_volume_control(source_btn=self.volume_btn)
    
    def _set_nano_account_menu_loading(self, loading):
        """Dim account button and show loading arc while fetching account state (same as regular mode)."""
        btn = getattr(self, "account_btn", None)
        effect = getattr(self, "_account_btn_opacity_effect", None)
        overlay = getattr(self, "_account_loading_overlay", None)
        if not btn:
            return
        if loading:
            if effect:
                effect.setOpacity(0.5)
            btn.setEnabled(False)
            if overlay:
                overlay.start_animation()
                overlay.show()
        else:
            if effect:
                effect.setOpacity(1.0)
            btn.setEnabled(True)
            if overlay:
                overlay.stop_animation()
                overlay.hide()
        if btn:
            btn.update()
    
    def update_account_button_icon(self, wishlisted=None):
        """Set nano account button icon from wishlist/purchased state: hand-holding-heart when purchased, filled heart when wishlisted, outline otherwise."""
        if not HAS_QT_AWESOME or not getattr(self, "account_btn", None):
            return
        win = self.parent_window
        wishlisted = False
        purchased = False
        following = False
        if win and hasattr(win, "get_fan_account_menu_cached_state") and getattr(win, "web_view", None) and win.web_view.url():
            current_url = win.web_view.url().toString().strip()
            cached = win.get_fan_account_menu_cached_state(current_url)
            if cached:
                wishlisted = bool(cached.get("wishlisted", False))
                purchased = bool(cached.get("purchased", False))
                following = bool(cached.get("following", False))
        p = win.get_palette() if (win and hasattr(win, "get_palette")) else {}
        icon_color = p.get("icon_default", "#e0e0e0") if p else "#e0e0e0"
        accent = p.get("accent", "#4a90e2") if p else "#4a90e2"
        color = accent if (self.account_btn.isChecked()) else icon_color
        icon = _get_fan_heart_icon(wishlisted, color, purchased=purchased, following=following)
        if icon:
            self.account_btn.setIcon(icon)
        self.account_btn.update()

    def _set_nano_account_button_icon_active(self, active):
        """Set account button icon to theme accent when active (menu open), outline/filled when inactive from wishlist state."""
        btn = getattr(self, "account_btn", None)
        if not btn or not HAS_QT_AWESOME:
            return
        if not active:
            self.update_account_button_icon()
            return
        win = self.parent_window
        p = win.get_palette() if (win and hasattr(win, "get_palette")) else {}
        accent = p.get("accent", "#4a90e2") if p else "#4a90e2"
        wishlisted = False
        purchased = False
        following = False
        if win and hasattr(win, "get_fan_account_menu_cached_state") and getattr(win, "web_view", None) and win.web_view.url():
            current_url = win.web_view.url().toString().strip()
            cached = win.get_fan_account_menu_cached_state(current_url)
            if cached:
                wishlisted = bool(cached.get("wishlisted", False))
                purchased = bool(cached.get("purchased", False))
                following = bool(cached.get("following", False))
        icon = _get_fan_heart_icon(wishlisted, accent, purchased=purchased, following=following)
        if icon:
            btn.setIcon(icon)
        btn.update()
    
    def _on_nano_account_btn_clicked(self):
        """Show account menu (same as regular mode: Login/Follow/Wishlist/View album). Uses regular player widget to build menu."""
        win = self.parent_window
        rpw = getattr(win, "regular_player_widget", None) if win else None
        if not win or not hasattr(win, "get_fan_account_menu_state"):
            if rpw and hasattr(rpw, "_build_account_menu"):
                menu = rpw._build_account_menu({}, None)
                if menu:
                    self._exec_nano_account_menu(menu)
            return
        current_url = None
        if getattr(win, "web_view", None) and win.web_view.url():
            current_url = win.web_view.url().toString()
        
        def on_state(state):
            self._set_nano_account_menu_loading(False)
            if rpw and hasattr(rpw, "_build_account_menu"):
                menu = rpw._build_account_menu(state, current_url)
                if menu:
                    self._exec_nano_account_menu(menu)
        
        cached = win.get_fan_account_menu_cached_state(current_url) if hasattr(win, "get_fan_account_menu_cached_state") else None
        if cached is not None and rpw and hasattr(rpw, "_build_account_menu"):
            menu = rpw._build_account_menu(cached, current_url)
            if menu:
                self._exec_nano_account_menu(menu)
            win.get_fan_account_menu_state(current_url, lambda _: None)
        else:
            self._set_nano_account_menu_loading(True)
            win.get_fan_account_menu_state(current_url, on_state)

    def _exec_nano_account_menu(self, menu):
        """Exec the fan menu and keep a ref so live cache patches can update action labels while it's open."""
        self._active_account_menu = menu
        try:
            exec_fan_account_menu(
                menu,
                self.account_btn,
                self,
                lambda b, a: self._set_nano_account_button_icon_active(a),
            )
        finally:
            self._active_account_menu = None

    def _patch_open_fan_account_menu_from_cache(self):
        """While the fan account menu is open, refresh toggle labels/checks from the latest cached fan state."""
        m = getattr(self, "_active_account_menu", None)
        if m is None:
            return
        try:
            if not m.isVisible():
                return
        except RuntimeError:
            return
        win = getattr(self, "parent_window", None)
        if not win or not hasattr(win, "get_fan_account_menu_cached_state"):
            return
        wv = getattr(win, "web_view", None)
        if not wv or not wv.url():
            return
        current_url = wv.url().toString().strip()
        cached = win.get_fan_account_menu_cached_state(current_url)
        if not cached:
            return
        following = bool(cached.get("following", False))
        wishlisted = bool(cached.get("wishlisted", False))
        purchased = bool(cached.get("purchased", False))
        logged_in = bool(cached.get("logged_in", False))
        for a in m.actions():
            try:
                if a.isSeparator() or isinstance(a, QWidgetAction):
                    continue
            except Exception:
                continue
            on = a.objectName() if hasattr(a, "objectName") else ""
            if on == "fan_menu_follow":
                a.blockSignals(True)
                a.setText("Following Artist" if following else "Follow Artist")
                a.setChecked(following)
                a.setEnabled(logged_in)
                a.setToolTip("" if logged_in else "Log in to Follow Artists")
                a.blockSignals(False)
            elif on == "fan_menu_wishlist":
                a.blockSignals(True)
                a.setText("You own this" if purchased else ("Album in Wishlist" if wishlisted else "Wishlist Album"))
                a.setChecked(purchased or wishlisted)
                if not logged_in:
                    a.setEnabled(False)
                    a.setToolTip("Log in to Wishlist Albums")
                elif purchased:
                    a.setEnabled(False)
                    a.setToolTip("You have purchased this album")
                else:
                    a.setEnabled(True)
                    a.setToolTip("")
                a.blockSignals(False)
            elif on == "fan_menu_stay_logged_in":
                chk = bool(getattr(win, "force_auth_restore_on_startup", False))
                a.blockSignals(True)
                a.setChecked(chk)
                a.blockSignals(False)
    
    def _ensure_nano_track_menu_filter_ui(self) -> None:
        if not TRACK_MENU_FILTER_ENABLED:
            return
        if getattr(self, "_track_menu_filter", None) is not None:
            return
        if not getattr(self, "_track_menu_dialog", None):
            return
        row, filt = install_album_track_menu_filter_row(
            self._track_menu_dialog,
            placeholder="Filter tracks…",
            on_changed=self._on_nano_track_menu_filter_changed,
        )
        self._track_menu_filter_row = row
        self._track_menu_filter = filt

    def _ensure_nano_album_menu_filter_ui(self) -> None:
        if getattr(self, "_album_menu_filter", None) is not None:
            return
        if not getattr(self, "_album_menu_dialog", None):
            return
        row, filt = install_album_track_menu_filter_row(
            self._album_menu_dialog,
            placeholder="Filter albums…",
            on_changed=self._on_nano_album_menu_filter_changed,
        )
        self._album_menu_filter_row = row
        self._album_menu_filter = filt

    def _on_nano_track_menu_filter_changed(self, _text: str = "") -> None:
        self._rebuild_nano_track_menu_list_from_filter()

    def _on_nano_album_menu_filter_changed(self, _text: str = "") -> None:
        self._rebuild_nano_album_menu_list_from_filter()

    def _sync_nano_album_menu_drag_drop_mode(self) -> None:
        album_list = getattr(self, "_album_list", None)
        if album_list is None:
            return
        filt = getattr(self, "_album_menu_filter", None)
        query = _album_track_menu_filter_query(filt.text() if filt is not None else "")
        if query:
            album_list.setDragDropMode(QListWidget.DragDropMode.NoDragDrop)
        else:
            preferred = QListWidget.DragDropMode.InternalMove
            if hasattr(album_list, "_preferred_drag_drop_mode"):
                album_list._preferred_drag_drop_mode = preferred
            album_list.setDragDropMode(preferred)

    def _sync_playlist_sidebars_after_album_menu_edit(self) -> None:
        pw = self.parent_window
        if pw and hasattr(pw, "update_playlist_display"):
            try:
                pw.update_playlist_display(preserve_scroll=True)
            except Exception:
                pass

    def _refresh_nano_album_menu_after_playlist_edit(self) -> None:
        if not getattr(self, "_album_menu_dialog", None):
            return
        try:
            if not self._album_menu_dialog.isVisible():
                return
        except RuntimeError:
            return
        self._album_menu_filter_source = self._build_nano_album_menu_filter_entries()
        self._rebuild_nano_album_menu_list_from_filter()

    def _show_nano_album_menu_list_context_menu(self, position):
        album_list = getattr(self, "_album_list", None)
        if not album_list or not album_list.itemAt(position):
            return
        pw = self.parent_window
        if pw and hasattr(pw, "_ensure_playlist_manager"):
            pw._ensure_playlist_manager()
        sb = getattr(pw, "playlist_sidebar", None) if pw else None
        if not sb:
            return
        clicked_item = album_list.itemAt(position)

        def _on_play():
            item = album_list.currentItem() or clicked_item
            if item:
                self._on_album_clicked(item, keyboard_activation=True)

        sb.run_album_row_context_menu(
            album_list,
            position,
            on_play=_on_play,
            on_closed=self._refresh_nano_album_menu_after_playlist_edit,
            for_album_menu=True,
        )

    def _rebuild_nano_album_menu_list_from_filter(self, *, reset_filter: bool = False) -> None:
        album_list = getattr(self, "_album_list", None)
        if album_list is None:
            return
        filt = getattr(self, "_album_menu_filter", None)
        if reset_filter and filt is not None:
            try:
                filt.blockSignals(True)
                filt.clear()
                filt.blockSignals(False)
            except RuntimeError:
                pass
        query = _album_track_menu_filter_query(filt.text() if filt is not None else "")
        self._album_menu_suppress_reorder_sync = True
        try:
            album_list.clear()
            for entry in getattr(self, "_album_menu_filter_source", None) or []:
                label = str(entry.get("display_text") or "")
                if not _album_track_menu_text_matches_filter(query, label, str(entry.get("url") or "")):
                    continue
                item = QListWidgetItem(label)
                item.setData(Qt.ItemDataRole.UserRole, entry.get("url"))
                thumb_ap = entry.get("thumb_ap")
                if thumb_ap:
                    item.setData(Qt.ItemDataRole.UserRole + 4, thumb_ap)
                item.setData(Qt.ItemDataRole.UserRole + 1, False)
                album_list.addItem(item)
        finally:
            self._album_menu_suppress_reorder_sync = False
        self._highlight_current_album()
        self._sync_nano_album_menu_drag_drop_mode()

    def _rebuild_nano_track_menu_list_from_filter(self, *, reset_filter: bool = False) -> None:
        track_list = getattr(self, "_track_list", None)
        if track_list is None:
            return
        filt = getattr(self, "_track_menu_filter", None)
        if reset_filter and filt is not None:
            try:
                filt.blockSignals(True)
                filt.clear()
                filt.blockSignals(False)
            except RuntimeError:
                pass
        query = _album_track_menu_filter_query(filt.text() if filt is not None else "")
        track_list.clear()
        for entry in getattr(self, "_track_menu_filter_source", None) or []:
            label = str(entry.get("display_text") or "")
            track_data = entry.get("track_data") or {}
            full_title = str(track_data.get("fullTitle") or "")
            if not _album_track_menu_text_matches_filter(query, label, full_title):
                continue
            item = QListWidgetItem(label)
            item.setData(Qt.ItemDataRole.UserRole, track_data)
            item.setData(Qt.ItemDataRole.UserRole + 1, False)
            if not track_data.get("isPlayable", True):
                item.setForeground(QColor("#888888"))
                item.setFlags(item.flags() & ~Qt.ItemFlag.ItemIsEnabled)
            track_list.addItem(item)
        if self._current_track_number is not None:
            self._highlight_current_track()

    def _build_nano_album_menu_filter_entries(self) -> list[dict]:
        entries: list[dict] = []
        if not self.parent_window or not hasattr(self.parent_window, "playlist_manager"):
            return entries
        playlist_items = (
            self.parent_window.playlist_manager.get_playlist_with_metadata()
            if hasattr(self.parent_window.playlist_manager, "get_playlist_with_metadata")
            else self.parent_window.playlist_manager.get_playlist()
        )
        for pl_item in playlist_items:
            if isinstance(pl_item, dict):
                url = pl_item.get("url", "")
                stored_display_text = pl_item.get("display_text")
                stored_thumb_path = pl_item.get("thumbnail_path")
            else:
                url = pl_item
                stored_display_text = None
                stored_thumb_path = None
            display_text = stored_display_text
            if not display_text and hasattr(self.parent_window.playlist_manager, "get_url_display_text"):
                display_text = self.parent_window.playlist_manager.get_url_display_text(url)
            if not display_text:
                if self.parent_window and hasattr(self.parent_window, "extract_artist_album_from_url"):
                    extracted = self.parent_window.extract_artist_album_from_url(url)
                    if extracted:
                        display_text = extracted
                if not display_text:
                    try:
                        from urllib.parse import urlparse
                        parsed = urlparse(url)
                        path_parts = [p for p in parsed.path.strip("/").split("/") if p]
                        if len(path_parts) >= 2 and path_parts[0] in ["album", "track"]:
                            hostname = parsed.hostname or ""
                            artist = None
                            if ".bandcamp.com" in hostname.lower():
                                subdomain = hostname.lower().replace(".bandcamp.com", "")
                                if "-" in subdomain:
                                    artist = " ".join(word.capitalize() for word in subdomain.split("-"))
                                else:
                                    import re
                                    words = re.findall(r"[a-z]+|[A-Z][a-z]*", subdomain)
                                    if len(words) > 1:
                                        artist = " ".join(word.capitalize() for word in words)
                                    else:
                                        artist = subdomain.capitalize()
                            name = path_parts[1]
                            name = " ".join(word.capitalize() for word in name.split("-"))
                            display_text = f"{name} by {artist}" if artist else name
                        elif len(path_parts) == 1:
                            display_text = path_parts[0].replace("-", " ").title()
                        else:
                            display_text = url.split("/")[-1] if "/" in url else url
                    except Exception:
                        display_text = url.split("/")[-1] if "/" in url else url
            thumb_ap = self._resolve_playlist_thumbnail_path_for_nano_menu(url, stored_thumb_path)
            entries.append(
                {
                    "display_text": str(display_text or ""),
                    "url": url,
                    "thumb_ap": thumb_ap,
                }
            )
        return entries

    def _show_track_menu(self):
        """Show track menu with tracks from current album (read-only, double-click to play)."""
        # Create a dialog-based menu (like playlist) for resizable list
        if not hasattr(self, '_track_menu_dialog') or not self._track_menu_dialog:
            self._track_menu_dialog = QDialog(self)
            self._track_menu_dialog.setWindowTitle("Tracks")
            self._track_menu_dialog.setWindowFlags(Qt.WindowType.FramelessWindowHint | Qt.WindowType.Popup)
            self._track_menu_dialog.setStyleSheet("""
                QDialog {
                    background-color: #2b2b2b;
                    border: 1px solid #4a90e2;
                    border-top: 1px solid #4a90e2;
                    border-right: 1px solid #4a90e2;
                    border-bottom: 1px solid #4a90e2;
                    border-left: 1px solid #4a90e2;
                }
            """)
            # Clear focus from track menu button when menu closes so hover state works again (same as volume/album menu)
            self._track_menu_dialog.finished.connect(self._on_track_menu_finished)
            
            layout = QVBoxLayout(self._track_menu_dialog)
            layout.setContentsMargins(1, 1, 1, 1)  # 1px margin to account for border
            layout.setSpacing(0)
            
            # List widget for tracks (read-only)
            self._track_list = DraggableTracklistWidget()
            # Use same Windows 11 detection as album list (tighter spacing on Win11 to match albumlist menu)
            _nano_track_is_windows_11 = RegularPlayerWidget._detect_windows_11()
            _nano_track_item_padding = "0px 8px" if _nano_track_is_windows_11 else "2px 8px"
            _nano_track_item_min_height = "min-height: 18px;" if _nano_track_is_windows_11 else ""
            self._track_list.setStyleSheet("""
                QListWidget {
                    background-color: #2b2b2b;
                    color: #e0e0e0;
                    border: none;
                    font-size: 11px;
                }
                QListWidget::item {
                    padding: """ + _nano_track_item_padding + """;
                    border: none;
                    """ + _nano_track_item_min_height + """
                }
                QListWidget::item:selected {
                    background-color: #4a90e2;
                    color: #ffffff;
                }
                QListWidget::item:hover {
                    background-color: #3a3a3a;
                }
            """)
            self._track_list.setSelectionMode(QListWidget.SelectionMode.SingleSelection)
            self._track_list.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)  # Hide horizontal scrollbar
            self._track_list.setDragDropMode(QAbstractItemView.DragDropMode.DragOnly)
            # Enable mouse tracking for hover state detection
            self._track_list.setMouseTracking(True)
            # Enable tooltips
            self._track_list.setToolTipDuration(3000)  # Show tooltips for 3 seconds
            self._track_list.itemClicked.connect(self._on_track_clicked)
            self._track_list.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
            self._track_list.customContextMenuRequested.connect(self._show_nano_track_list_context_menu)
            _install_album_menu_list_keyboard_handlers(self._track_list, self._on_track_clicked)
            
            # Use TracklistDelegate for two-column layout (title on left, duration on right)
            # Show info icons in the tracklist menu (visual only, non-clickable)
            track_delegate = TracklistDelegate(hide_info_icons=False, visual_only_icons=True)
            track_delegate._view = self._track_list  # Store view reference for info popup
            self._track_list.setItemDelegate(track_delegate)
            install_tracklist_keyboard_row_highlight_filter(self._track_list)
            
            # No need for viewport filter since icons are visual-only (non-clickable)
            class TracklistViewportFilter(QObject):
                def __init__(self, delegate, view, parent=None):
                    super().__init__(parent)
                    self.delegate = delegate
                    self.view = view
                
                def eventFilter(self, obj, event):
                    # Handle mouse button press to catch icon clicks
                    if event.type() == QEvent.Type.MouseButtonPress and event.button() == Qt.MouseButton.LeftButton:
                        # Get the item at click position
                        index = self.view.indexAt(event.pos())
                        if index.isValid():
                            track_data = index.data(Qt.ItemDataRole.UserRole)
                            if track_data:
                                track_info = track_data.get('trackInfo')
                                if track_info:
                                    # Calculate icon position (same as in paint method)
                                    icon_column_width = 16
                                    left_padding = 8
                                    right_padding = 4
                                    item_rect = self.view.visualRect(index)
                                    text_rect = QRect(item_rect.x() + left_padding, item_rect.y() + 2, 
                                                    item_rect.width() - left_padding - right_padding, item_rect.height() - 4)
                                    
                                    duration = track_data.get('duration', '')
                                    if duration:
                                        font = self.view.font()
                                        metrics = QFontMetrics(font)
                                        actual_duration_width = metrics.horizontalAdvance(duration)
                                        min_duration_width = metrics.horizontalAdvance("12:34:0")
                                        duration_width = max(actual_duration_width, min_duration_width) + 2
                                        duration_right = text_rect.right()
                                        duration_left = duration_right - duration_width
                                        icon_left = duration_left - icon_column_width
                                    else:
                                        title_right = text_rect.right() - icon_column_width - 4
                                        icon_left = title_right + 4
                                    
                                    icon_rect = QRect(icon_left, text_rect.top(), icon_column_width, text_rect.height())
                                    
                                    # Check if click is within icon area
                                    click_pos = event.pos()
                                    if icon_rect.contains(click_pos):
                                        # Icon was clicked - block the itemClicked signal
                                        from PySide6.QtCore import QSignalBlocker
                                        blocker = QSignalBlocker(self.view)
                                        
                                        # Store blocker to keep it active until after itemClicked would fire
                                        if not hasattr(self.delegate, '_signal_blockers'):
                                            self.delegate._signal_blockers = []
                                        self.delegate._signal_blockers.append(blocker)
                                        
                                        # Mark this row as having icon clicked (only for this specific click)
                                        clicked_row = index.row()
                                        if not hasattr(self.delegate, '_icon_clicked_indexes'):
                                            self.delegate._icon_clicked_indexes = set()
                                        self.delegate._icon_clicked_indexes.add(clicked_row)
                                        
                                        # On press, just mark it and consume the event to prevent itemClicked
                                        # The actual popup will be shown on release
                                        if event.type() == QEvent.Type.MouseButtonPress:
                                            return True  # Consume press event immediately to prevent itemClicked
                                        
                                        # On release, show the popup
                                        if event.type() == QEvent.Type.MouseButtonRelease:
                                            # Format and show popup
                                            import re as _re
                                            formatted_info = track_info.replace('<br>', '\n').replace('<br/>', '\n').replace('<BR>', '\n').replace('<BR/>', '\n')
                                            formatted_info = _re.sub(r'<[^>]+>', '', formatted_info)
                                            formatted_info = _re.sub(r'\n{3,}', '\n\n', formatted_info)
                                            formatted_info = formatted_info.strip()
                                            row_track_name = track_name_from_tracklist_item_data(track_data)
                                            
                                            if formatted_info:
                                                if not self.delegate._info_popup:
                                                    popup_parent, _ = _resolve_popup_parent_and_palette(self.view, owner=self)
                                                    self.delegate._info_popup = TrackInfoPopup(popup_parent)
                                                
                                                global_pos = self.view.mapToGlobal(click_pos)
                                                
                                                # Check if popup is already showing the same info - if so, just toggle it
                                                if self.delegate._info_popup.isVisible():
                                                    # Same normalization as show_info (unescape then normalize) so second click closes
                                                    import re as re_module
                                                    unescaped = html.unescape(formatted_info)
                                                    normalized_formatted = re_module.sub(r'\s+', ' ', unescaped.replace('&nbsp;', ' ').replace('&nbsp', ' ').strip())
                                                    popup = self.delegate._info_popup
                                                    if (getattr(popup, '_current_text', None) == normalized_formatted or
                                                            (getattr(popup, 'title_label', None) and popup.title_label.text() == "Track Info")):
                                                        # Same info - just hide it
                                                        self.delegate._info_popup.hide_popup()
                                                        # Clear the icon clicked flag immediately when hiding
                                                        if hasattr(self.delegate, '_icon_clicked_indexes'):
                                                            self.delegate._icon_clicked_indexes.discard(clicked_row)
                                                        return True
                                                    else:
                                                        # Different info - close old, show new
                                                        self.delegate._info_popup.hide_popup()
                                                        # Show new popup after a brief delay
                                                        QTimer.singleShot(
                                                            50,
                                                            lambda p=self.delegate._info_popup, fi=formatted_info, gp=global_pos, tn=row_track_name: p.show_info(
                                                                fi, gp, "Track Info", track_name=tn
                                                            ),
                                                        )
                                                else:
                                                    # No popup showing - show it immediately
                                                    self.delegate._info_popup.show_info(
                                                        formatted_info, global_pos, "Track Info", track_name=row_track_name
                                                    )
                                            
                                            # Clear flag and remove blocker after signal would have fired
                                            # Use a longer delay to ensure the itemClicked signal has been processed
                                            def cleanup():
                                                # Always clear the icon clicked index for this row
                                                if hasattr(self.delegate, '_icon_clicked_indexes'):
                                                    self.delegate._icon_clicked_indexes.discard(clicked_row)
                                                # Remove and release the blocker
                                                if hasattr(self.delegate, '_signal_blockers') and blocker in self.delegate._signal_blockers:
                                                    self.delegate._signal_blockers.remove(blocker)
                                                # Explicitly release the blocker
                                                try:
                                                    blocker.__exit__(None, None, None)
                                                except:
                                                    pass
                                            QTimer.singleShot(300, cleanup)  # Increased delay to ensure signal processing is complete
                                            
                                            return True  # Consume the release event to prevent itemClicked
                    
                    return False  # Let other events pass through
            
            # Viewport filter not installed - icons are visual-only (non-clickable)
            # viewport_filter = TracklistViewportFilter(track_delegate, self._track_list)
            # viewport = self._track_list.viewport()
            # viewport.installEventFilter(viewport_filter)
            # self._track_list.installEventFilter(viewport_filter)
            # self._track_list_viewport_filter = viewport_filter
            
            # Set minimum/maximum constraints (actual height will be calculated based on items)
            self._track_list.setMinimumHeight(100)
            self._track_list.setMaximumHeight(600)
            # Don't set fixed height here - will be calculated based on items
            
            # Make dialog resizable
            self._track_menu_dialog.setMinimumSize(200, 100)
            self._track_menu_dialog.setMaximumSize(400, 600)
            # Don't set initial size here - will be calculated based on items
            
            layout.addWidget(self._track_list)
            self._ensure_nano_track_menu_filter_ui()
            
            # Track resize events to save height (allow list to resize with dialog)
            def on_track_menu_resize(event):
                if self._track_menu_dialog and self._track_list:
                    new_height = self._track_menu_dialog.height()
                    list_h = album_track_menu_list_height_for_dialog(
                        new_height, getattr(self, "_track_menu_filter_row", None)
                    )
                    self._track_list.resize(self._track_list.width(), list_h)
                    if self.parent_window:
                        self.parent_window.settings['nano_track_menu_height'] = new_height
                        self.parent_window.save_settings()
                super(QDialog, self._track_menu_dialog).resizeEvent(event)
            
            self._track_menu_dialog.resizeEvent = on_track_menu_resize
        
        # Populate tracks
        self._track_menu_filter_source = []
        
        if self.parent_window and self.parent_window.web_view and self.parent_window.web_view.page():
            # Shared coalesced DOM extract (same as RegularPlayerWidget._show_track_menu — one runJavaScript per URL)
            def on_tracks_received(result):
                if result and isinstance(result, list):
                    self._track_data = {}  # Store track index mapping
                    self._track_menu_filter_source = []
                    for track_info in result:
                        track_index = track_info.get('index', 0)
                        track_title = track_info.get('title', 'Track')
                        data_num = track_info.get('dataNum')
                        is_playable = track_info.get('isPlayable', True)
                        duration = track_info.get('duration', '')
                        track_info_text = track_info.get('trackInfo')  # Extract track info
                        
                        # Format display text: "01. Track Name" (zero-padded track number with period)
                        # Use data_num if available (1-based), otherwise use track_index + 1
                        if data_num:
                            track_num = int(data_num)
                        else:
                            track_num = track_index + 1  # Convert 0-based index to 1-based
                        
                        # Validate duration - only use if it looks like a time
                        validated_duration = None
                        if duration:
                            dur_strip = duration.strip()
                            # Must be pure time: digits, colons, dots, spaces only (reject "02:33 video" etc.)
                            is_time_only = bool(re.match(r'^[\d:\.\s]+$', dur_strip))
                            is_valid_duration = is_time_only and ((':' in dur_strip) or (len(dur_strip) <= 10 and dur_strip.replace('.', '').replace(':', '').replace(' ', '').isdigit()))
                            if is_valid_duration and track_title.lower() not in duration.lower():
                                validated_duration = dur_strip
                        # Pre-release placeholders / missing duration → unplayable (match regular jump list)
                        if validated_duration in ('00:00', '0:00', '00:01', '0:01'):
                            validated_duration = None
                        if not validated_duration:
                            is_playable = False
                        
                        # Display text is just the track number and title (duration will be shown in right column by delegate)
                        display_text = f"{track_num:02d}. {track_title}"
                        
                        raw_u = track_info.get("url")
                        track_url = (raw_u or "").strip() if raw_u else ""
                        track_data = {'index': track_index, 'dataNum': data_num, 'isPlayable': is_playable, 'duration': validated_duration, 'fullTitle': track_title, 'trackInfo': track_info_text, 'url': track_url or None}
                        self._track_menu_filter_source.append(
                            {
                                "display_text": display_text,
                                "track_data": track_data,
                            }
                        )
                        self._track_data[track_index] = track_title
                    
                    self._rebuild_nano_track_menu_list_from_filter(reset_filter=True)
                    if self._current_track_number is not None:
                        self._highlight_current_track()
                    
                    # Calculate ideal height based on number of items
                    item_count = len(result)
                    if item_count > 0:
                        # Force layout update to ensure items are rendered
                        self._track_list.updateGeometry()
                        QApplication.processEvents()
                        
                        # Calculate actual item height from the first item if available
                        if self._track_list.item(0):
                            # Get the visual item height (size hint)
                            item_height = self._track_list.sizeHintForRow(0)
                            if item_height <= 0:
                                # Fallback: estimate item height: padding (4px top + 4px bottom) + font height (~11px) = ~19px per item
                                item_height = 19
                        else:
                            # Fallback: estimate item height
                            item_height = 19
                        # Add 2px for borders
                        filter_hdr = album_track_menu_filter_header_height(
                            getattr(self, "_track_menu_filter_row", None)
                        )
                        ideal_height = item_count * item_height + 2 + filter_hdr
                        
                        # Get screen/viewport bounds (use top of button, same as regular mode)
                        menu_width = 250
                        btn_pos = self.track_menu_btn.mapToGlobal(self.track_menu_btn.rect().topLeft())
                        # Use nano window's current screen so menu appears on same monitor as nano (multi-monitor fix)
                        screen = self.screen()
                        if not screen and self.parent_window:
                            screen = self.parent_window.screen()
                        if not screen:
                            screen = QApplication.primaryScreen()
                        if screen:
                            screen_geometry = screen.availableGeometry()
                            space_above = btn_pos.y() - screen_geometry.top()
                            space_below = screen_geometry.bottom() - btn_pos.y()
                            max_available_height = min(max(space_above, space_below) - 5, 600)
                            
                            if ideal_height <= max_available_height:
                                dialog_height = ideal_height
                            else:
                                dialog_height = max_available_height
                            dialog_height = min(dialog_height, 600)
                            dialog_height = max(dialog_height, 100)
                            
                            self._track_menu_dialog.resize(menu_width, dialog_height)
                            list_h = album_track_menu_list_height_for_dialog(
                                dialog_height, getattr(self, "_track_menu_filter_row", None)
                            )
                            self._track_list.resize(self._track_list.width(), list_h)
                            
                            if btn_pos.y() - dialog_height >= screen_geometry.top() + 5:
                                dialog_y = btn_pos.y() - dialog_height - 2
                            else:
                                dialog_y = btn_pos.y() + self.track_menu_btn.height() + 2
                            dialog_x = btn_pos.x()
                            if dialog_x + menu_width > screen_geometry.right():
                                dialog_x = screen_geometry.right() - menu_width
                            if dialog_x < screen_geometry.left():
                                dialog_x = screen_geometry.left()
                            self._track_menu_dialog.move(dialog_x, dialog_y)
                        else:
                            dialog_height = min(ideal_height, 600)
                            dialog_height = max(dialog_height, 100)
                            self._track_menu_dialog.resize(250, dialog_height)
                            self._track_list.setFixedHeight(dialog_height - 2)
                            dialog_x = btn_pos.x()
                            self._track_menu_dialog.move(dialog_x, btn_pos.y() - dialog_height - 2)
                    else:
                        # No tracks - use default height
                        btn_pos = self.track_menu_btn.mapToGlobal(self.track_menu_btn.rect().topLeft())
                        dialog_x = btn_pos.x()
                        self._track_menu_dialog.move(dialog_x, btn_pos.y() - self._track_menu_dialog.height() - 2)
                    
                    QTimer.singleShot(0, self._exec_track_menu_after_theme)
                else:
                    # No tracks found
                    item = QListWidgetItem("No tracks available")
                    item.setFlags(Qt.ItemFlag.NoItemFlags)
                    self._track_list.addItem(item)
                    btn_pos = self.track_menu_btn.mapToGlobal(self.track_menu_btn.rect().topLeft())
                    dialog_x = btn_pos.x()
                    self._track_menu_dialog.move(dialog_x, btn_pos.y() + self.track_menu_btn.height() + 2)
                    QTimer.singleShot(0, self._exec_track_menu_after_theme)

            pw = self.parent_window
            if hasattr(pw, "fetch_bandcamp_tracklist_from_page"):
                pw.fetch_bandcamp_tracklist_from_page(on_tracks_received)
            else:
                from modules.bandcamp_tracklist_extract import TRACKLIST_EXTRACT_JS
                self.parent_window.web_view.page().runJavaScript(TRACKLIST_EXTRACT_JS, on_tracks_received)
        else:
            item = QListWidgetItem("No tracks available")
            item.setFlags(Qt.ItemFlag.NoItemFlags)
            self._track_list.addItem(item)
            menu_width = 250
            btn_pos = self.track_menu_btn.mapToGlobal(self.track_menu_btn.rect().topLeft())
            # Use nano window's current screen so menu appears on same monitor as nano (multi-monitor fix)
            screen = self.screen()
            if not screen and self.parent_window:
                screen = self.parent_window.screen()
            if not screen:
                screen = QApplication.primaryScreen()
            if screen:
                screen_geometry = screen.availableGeometry()
                dialog_height = self._track_menu_dialog.height()
                if btn_pos.y() - dialog_height >= screen_geometry.top() + 5:
                    dialog_y = btn_pos.y() - dialog_height - 2
                else:
                    dialog_y = btn_pos.y() + self.track_menu_btn.height() + 2
                dialog_x = btn_pos.x()
                if dialog_x + menu_width > screen_geometry.right():
                    dialog_x = screen_geometry.right() - menu_width
                if dialog_x < screen_geometry.left():
                    dialog_x = screen_geometry.left()
                self._track_menu_dialog.move(dialog_x, dialog_y)
            else:
                self._track_menu_dialog.move(btn_pos.x(), btn_pos.y() - self._track_menu_dialog.height() - 2)
            QTimer.singleShot(0, self._exec_track_menu_after_theme)
    
    def _show_nano_track_list_context_menu(self, position):
        if not getattr(self, "_track_list", None) or not self.parent_window:
            return
        item = self._track_list.itemAt(position)
        if not item:
            return
        if not isinstance(item.data(Qt.ItemDataRole.UserRole), dict):
            return
        pw = self.parent_window
        if hasattr(pw, "_ensure_playlist_manager"):
            pw._ensure_playlist_manager()
        sb = getattr(pw, "playlist_sidebar", None)
        if not sb:
            return
        sb.run_track_row_context_menu(
            self._track_list,
            item,
            self._track_list.mapToGlobal(position),
            on_play=lambda: self._on_track_clicked(item, keyboard_activation=True),
        )

    def _on_track_clicked(self, item, *, keyboard_activation=False):
        """Handle track click - play the selected track using same method as autoplay."""
        track_data = item.data(Qt.ItemDataRole.UserRole)
        if track_data is None or not self.parent_window or not self.parent_window.web_view or not self.parent_window.web_view.page():
            return
        # Single-track pages: restart from beginning (same as regular mode tracklist / playlist tracks tab)
        try:
            current_url = self.parent_window.web_view.url().toString() if self.parent_window.web_view else ""
        except Exception:
            current_url = ""
        if "/track/" in current_url:
            try:
                pw = self.parent_window
                if hasattr(pw, "_cancel_autoplay_retry_for_user_track_choice"):
                    pw._cancel_autoplay_retry_for_user_track_choice()
            except Exception:
                pass
            self.parent_window.web_view.page().runJavaScript(RESTART_SINGLE_TRACK_JS)
            self._track_menu_dialog.close()
            return
        # Get track index and data-num if available
        track_index = track_data if isinstance(track_data, int) else track_data.get('index', 0)
        data_num = track_data.get('dataNum') if isinstance(track_data, dict) else None
        tn = None
        try:
            if data_num is not None:
                ds = str(data_num).strip()
                if ds.isdigit():
                    tn = int(ds)
            if tn is None and track_index is not None:
                tn = int(track_index) + 1
        except Exception:
            tn = None
        js_code = album_track_play_click_js(data_num, track_index)
        try:
            pw = self.parent_window
            if hasattr(pw, "_cancel_autoplay_retry_for_user_track_choice"):
                pw._cancel_autoplay_retry_for_user_track_choice()
            if tn is not None and hasattr(pw, "_set_now_playing_track_immediate"):
                pw._set_now_playing_track_immediate(tn)
        except Exception:
            pass
        self.parent_window._play_album_track_click(data_num, track_index)
        self._track_menu_dialog.close()
    
    def _show_album_context_menu(self, position):
        """Show playlist menu on right-click of album button. Deferred so it works on first open."""
        QTimer.singleShot(0, lambda pos=position: self._show_album_context_menu_impl(pos))

    def _show_album_context_menu_impl(self, position):
        """Build and show playlist context menu (called deferred for first-open reliability)."""
        if not self.parent_window:
            return
        # Ensure playlist manager and sidebar are ready (fixes first-time not working)
        if hasattr(self.parent_window, '_ensure_playlist_manager'):
            self.parent_window._ensure_playlist_manager()
        if not hasattr(self.parent_window, 'playlist_sidebar') or not self.parent_window.playlist_sidebar:
            return
        
        # Access playlist sidebar methods
        playlist_sidebar = self.parent_window.playlist_sidebar
        pw = self.parent_window
        palette = pw.get_palette() if (pw and hasattr(pw, 'get_palette')) else (DARK_THEME if DARK_THEME else {})
        
        # Create menu using the same method as playlist sidebar
        menu = QMenu(self)
        _menu_ac = palette.get("accent", "#4a90e2") if palette else "#4a90e2"
        _menu_bg = palette.get("bg_main", "#2b2b2b") if palette else "#2b2b2b"
        _menu_sep = progress_bar_groove_background(_menu_bg, _menu_ac)
        menu.setStyleSheet(theme_menu_stylesheet(palette) if theme_menu_stylesheet else f"""
            QMenu {{ background-color: #2b2b2b; color: #e0e0e0; border: 1px solid {_menu_ac}; border-radius: 4px; padding: 2px; }}
            QMenu::item {{ padding: 6px 20px; border-radius: 2px; }}
            QMenu::item:selected {{ background-color: {_menu_ac}; color: #ffffff; }}
            QMenu::item:disabled {{ color: #666; }}
            QMenu::separator {{ height: 1px; background-color: {_menu_sep}; margin: 4px 8px; }}
        """)
        
        # Show currently loaded playlist at the top (inactive, accent color)
        current_playlist_name = self.parent_window.playlist_manager.get_current_playlist_name()
        
        # Use QWidgetAction to create a styled label
        current_playlist_widget = QWidget()
        current_playlist_layout = QHBoxLayout(current_playlist_widget)
        current_playlist_layout.setContentsMargins(20, 6, 20, 6)
        current_playlist_label = QLabel(f"Current: {current_playlist_name}")
        current_playlist_label.setStyleSheet(f"color: {palette.get('accent', '#4a90e2')}; font-weight: normal;")
        current_playlist_layout.addWidget(current_playlist_label)
        
        current_playlist_action = QWidgetAction(self)
        current_playlist_action.setDefaultWidget(current_playlist_widget)
        current_playlist_action.setEnabled(False)
        menu.addAction(current_playlist_action)
        
        menu.addSeparator()
        
        # Save Playlist (updates current)
        save_action = QAction("Save Playlist", self)
        if HAS_QT_AWESOME:
            icon = get_icon('save', color=palette.get('icon_default', '#e0e0e0'))
            if icon:
                save_action.setIcon(icon)
        else:
            save_action.setText("💾 Save Playlist")
        save_action.triggered.connect(playlist_sidebar.save_current_playlist)
        menu.addAction(save_action)
        
        # Save Playlist As...
        save_as_action = QAction("Save Playlist As...", self)
        if HAS_QT_AWESOME:
            icon = get_icon('save', color=palette.get('icon_default', '#e0e0e0'))
            if icon:
                save_as_action.setIcon(icon)
        else:
            save_as_action.setText("💾 Save As...")
        save_as_action.triggered.connect(playlist_sidebar.save_playlist_as)
        menu.addAction(save_as_action)
        
        menu.addSeparator()
        
        # Load Album List (submenu with name + edit/delete icons per entry; populated by playlist_sidebar on aboutToShow)
        load_menu = QMenu("Load Album List", self)
        load_menu.setStyleSheet(menu.styleSheet())
        load_menu.aboutToShow.connect(lambda: playlist_sidebar._populate_load_album_list_menu(load_menu, root_menu=menu))
        load_action = menu.addMenu(load_menu)
        if HAS_QT_AWESOME:
            icon = get_icon('folder-open', color='#e0e0e0')
            if icon:
                load_action.setIcon(icon)
        else:
            load_action.setText("📂 Load Album List")
        
        menu.addSeparator()
        
        # Export Playlist URLs
        export_action = QAction("Export Playlist URLs", self)
        if HAS_QT_AWESOME:
            icon = get_icon('file-export', color='#e0e0e0')
            if icon:
                export_action.setIcon(icon)
        else:
            export_action.setText("📤 Export Playlist URLs")
        export_action.triggered.connect(playlist_sidebar.export_playlist_urls)
        menu.addAction(export_action)
        
        # Import Playlist URLs
        import_action = QAction("Import Playlist URLs", self)
        if HAS_QT_AWESOME:
            icon = get_icon('file-import', color='#e0e0e0')
            if icon:
                import_action.setIcon(icon)
        else:
            import_action.setText("📥 Import Playlist URLs")
        import_action.triggered.connect(playlist_sidebar.import_playlist_urls)
        menu.addAction(import_action)
        
        menu.addSeparator()
        
        # Clear Playlist
        clear_action = QAction("Clear Playlist", self)
        if HAS_QT_AWESOME:
            icon = get_icon('trash', color='#e0e0e0')
            if icon:
                clear_action.setIcon(icon)
        else:
            clear_action.setText("🗑 Clear Playlist")
        clear_action.triggered.connect(playlist_sidebar.clear_playlist)
        menu.addAction(clear_action)
        
        menu.addSeparator()
        
        # Close Menu
        close_menu_action = QAction("Close Menu", self)
        if HAS_QT_AWESOME:
            icon = get_icon('times', color='#e0e0e0')
            if icon:
                close_menu_action.setIcon(icon)
        else:
            close_menu_action.setText("✕ Close Menu")
        close_menu_action.triggered.connect(lambda: menu.close())
        menu.addAction(close_menu_action)
        
        # Show menu at cursor/button position
        if position is not None:
            global_pos = self.album_menu_btn.mapToGlobal(position)
        else:
            global_pos = self.album_menu_btn.mapToGlobal(self.album_menu_btn.rect().bottomLeft())
        menu.exec(global_pos)

    def _nano_restore_nav_menu_btn_keyboard_focus(self, btn):
        """After dialog menu closes, return Tab-style focus + ring to album/track button (deferred)."""
        if btn is None:
            return
        try:
            btn.setFocus(Qt.FocusReason.TabFocusReason)
            force_keyboard_focus_ring(btn)
        except RuntimeError:
            pass

    def _resolve_playlist_thumbnail_path_for_nano_menu(self, url, stored_thumb_path=None):
        """Resolve absolute thumbnail path for nano album menu using playlist manager cache rules."""
        pw = getattr(self, "parent_window", None)
        pm = getattr(pw, "playlist_manager", None) if pw else None
        if not pm:
            return None
        try:
            if stored_thumb_path:
                ap = pm._to_absolute_path(stored_thumb_path) if hasattr(pm, "_to_absolute_path") else stored_thumb_path
                if ap and os.path.exists(ap):
                    return ap
            thumb_path = pm.get_url_thumbnail_path(url) if hasattr(pm, "get_url_thumbnail_path") else None
            if not thumb_path:
                return None
            ap = pm._to_absolute_path(thumb_path) if hasattr(pm, "_to_absolute_path") else thumb_path
            if ap and os.path.exists(ap):
                return ap
        except Exception:
            return None
        return None

    def _sync_nano_album_menu_thumbnail_roles_from_cache(self):
        """Refresh nano album-menu thumbnail roles from the same on-disk cache used by playlist rows."""
        album_list = getattr(self, "_album_list", None)
        if album_list is None:
            return
        for i in range(album_list.count()):
            item = album_list.item(i)
            if item is None:
                continue
            if item.data(Qt.ItemDataRole.UserRole + 4):
                continue
            url = item.data(Qt.ItemDataRole.UserRole)
            if not url:
                continue
            ap = self._resolve_playlist_thumbnail_path_for_nano_menu(url)
            if ap:
                item.setData(Qt.ItemDataRole.UserRole + 4, ap)
        try:
            album_list.viewport().update()
        except Exception:
            pass

    def _enqueue_missing_nano_album_menu_thumbnails(self):
        """Queue missing nano album-menu thumbnails through PlayerWindow enqueue_thumbnail_fetches."""
        pw = getattr(self, "parent_window", None)
        album_list = getattr(self, "_album_list", None)
        pm = getattr(pw, "playlist_manager", None) if pw else None
        if not pw or album_list is None or not pm:
            return
        if not hasattr(pw, "enqueue_thumbnail_fetches"):
            return
        to_enqueue = []
        for i in range(album_list.count()):
            item = album_list.item(i)
            if item is None:
                continue
            if item.data(Qt.ItemDataRole.UserRole + 4):
                continue
            url = item.data(Qt.ItemDataRole.UserRole)
            if not url:
                continue
            has_thumb = False
            try:
                if hasattr(pw, "_thumbnail_cache_trusted_on_disk"):
                    has_thumb = bool(pw._thumbnail_cache_trusted_on_disk(url))
                elif hasattr(pm, "has_resolved_thumbnail_file"):
                    has_thumb = bool(pm.has_resolved_thumbnail_file(url))
            except Exception:
                has_thumb = False
            if not has_thumb:
                to_enqueue.append(url)
        if to_enqueue:
            try:
                pw.enqueue_thumbnail_fetches(to_enqueue)
            except Exception:
                pass

    def _start_nano_album_menu_thumbnail_refresh_timer(self):
        """While nano album menu is open, poll cache so new thumbnails appear without reopening."""
        if not hasattr(self, "_nano_album_menu_thumb_refresh_timer") or self._nano_album_menu_thumb_refresh_timer is None:
            self._nano_album_menu_thumb_refresh_timer = QTimer(self)
            self._nano_album_menu_thumb_refresh_timer.setSingleShot(False)
            self._nano_album_menu_thumb_refresh_timer.timeout.connect(self._sync_nano_album_menu_thumbnail_roles_from_cache)
        self._nano_album_menu_thumb_refresh_timer.start(700)

    def _stop_nano_album_menu_thumbnail_refresh_timer(self):
        t = getattr(self, "_nano_album_menu_thumb_refresh_timer", None)
        if t is not None:
            try:
                t.stop()
            except Exception:
                pass

    def _on_album_menu_finished(self, *args):
        """After album list dialog closes: refocus album button if menu was opened via keyboard (Enter/Space); else clear for hover."""
        self._stop_nano_album_menu_thumbnail_refresh_timer()
        restore = getattr(self, "_nano_album_menu_restore_focus_after_close", False)
        self._nano_album_menu_restore_focus_after_close = False
        if restore:
            QTimer.singleShot(0, lambda b=self.album_menu_btn: self._nano_restore_nav_menu_btn_keyboard_focus(b))
            return
        if hasattr(self, 'album_menu_btn') and self.album_menu_btn and self.album_menu_btn.hasFocus():
            self.album_menu_btn.clearFocus()
        if self.focusPolicy() != Qt.FocusPolicy.NoFocus:
            self.setFocus()
        elif hasattr(self, 'progress_bar') and self.progress_bar and self.progress_bar.focusPolicy() != Qt.FocusPolicy.NoFocus:
            self.progress_bar.setFocus()

    def _on_track_menu_finished(self, *args):
        """After track list dialog closes: refocus track button if opened via keyboard; else clear for hover."""
        restore = getattr(self, "_nano_track_menu_restore_focus_after_close", False)
        self._nano_track_menu_restore_focus_after_close = False
        if restore:
            QTimer.singleShot(0, lambda b=self.track_menu_btn: self._nano_restore_nav_menu_btn_keyboard_focus(b))
            return
        if hasattr(self, 'track_menu_btn') and self.track_menu_btn and self.track_menu_btn.hasFocus():
            self.track_menu_btn.clearFocus()
        if self.focusPolicy() != Qt.FocusPolicy.NoFocus:
            self.setFocus()
        elif hasattr(self, 'progress_bar') and self.progress_bar and self.progress_bar.focusPolicy() != Qt.FocusPolicy.NoFocus:
            self.progress_bar.setFocus()

    def _clear_track_menu_btn_focus(self):
        """Clear focus from track menu button so hover works when menu opens (call before exec)."""
        if hasattr(self, 'track_menu_btn') and self.track_menu_btn and self.track_menu_btn.hasFocus():
            self.track_menu_btn.clearFocus()
        if self.focusPolicy() != Qt.FocusPolicy.NoFocus:
            self.setFocus()
        elif hasattr(self, 'progress_bar') and self.progress_bar and self.progress_bar.focusPolicy() != Qt.FocusPolicy.NoFocus:
            self.progress_bar.setFocus()

    def _exec_track_menu_after_theme(self):
        """Apply nano menu theme then show track menu (deferred so palette is current on first open)."""
        self._nano_track_menu_restore_focus_after_close = (
            getattr(self, "track_menu_btn", None)
            and self.track_menu_btn.property("keyboardFocus") is True
        )
        self._nano_menu_open = True
        self._apply_nano_menu_themes()
        self._clear_track_menu_btn_focus()
        if getattr(self, "_track_menu_dialog", None) and getattr(self, "_track_list", None):
            self._track_menu_dialog.show()

            def _track_menu_shown_focus():
                filt = getattr(self, "_track_menu_filter", None)
                if filt is not None:
                    try:
                        filt.setFocus(Qt.FocusReason.PopupFocusReason)
                        return
                    except RuntimeError:
                        pass
                tl = self._track_list
                if not tl:
                    return
                tl.update()
                tl.viewport().update()
                _focus_track_menu_list_widget(tl)

            QTimer.singleShot(0, _track_menu_shown_focus)
        self._track_menu_dialog.exec()
        QTimer.singleShot(0, lambda: setattr(self, '_nano_menu_open', False))

    def _show_album_menu(self):
        """Show album menu with playlist contents (full features: rearrange, delete, drag, double-click to load)."""
        # Create a dialog-based menu (like playlist) for resizable list with full features
        if not hasattr(self, '_album_menu_dialog') or not self._album_menu_dialog:
            self._album_menu_dialog = QDialog(self)
            self._album_menu_dialog.setWindowTitle("Album List")
            self._album_menu_dialog.setWindowFlags(Qt.WindowType.FramelessWindowHint | Qt.WindowType.Popup)
            # Clear focus from album button when menu closes so hover state works again (same fix as volume button)
            self._album_menu_dialog.finished.connect(self._on_album_menu_finished)
            self._album_menu_dialog.setStyleSheet("""
                QDialog {
                    background-color: #2b2b2b;
                    border: 1px solid #4a90e2;
                    border-top: 1px solid #4a90e2;
                    border-right: 1px solid #4a90e2;
                    border-bottom: 1px solid #4a90e2;
                    border-left: 1px solid #4a90e2;
                }
            """)
            
            layout = QVBoxLayout(self._album_menu_dialog)
            layout.setContentsMargins(1, 1, 1, 1)  # 1px margin to account for border
            layout.setSpacing(0)
            
            # List widget for playlist (full features)
            self._album_list = DraggablePlaylistWidget()
            self._album_list._preferred_drag_drop_mode = QListWidget.DragDropMode.InternalMove
            
            # Apply Windows 11 detection for consistent spacing
            is_windows_11 = RegularPlayerWidget._detect_windows_11()
            if is_windows_11:
                item_padding = "0px 8px"
                item_min_height = "min-height: 18px;"
            else:
                item_padding = "2px 8px"
                item_min_height = ""
            
            album_stylesheet = """
                QListWidget {
                    background-color: #2b2b2b;
                    color: #e0e0e0;
                    border: none;
                    font-size: 11px;
                }
                QListWidget::item {
                    padding: """ + item_padding + """;
                    border: none;
                    """ + item_min_height + """
                }
                QListWidget::item:selected {
                    background-color: #4a90e2;
                    color: #ffffff;
                }
                QListWidget::item:hover {
                    background-color: #3a3a3a;
                }
            """
            self._album_list.setStyleSheet(album_stylesheet)
            self._album_list.setSelectionMode(QListWidget.SelectionMode.SingleSelection)
            self._album_list.setDragDropMode(QListWidget.DragDropMode.InternalMove)
            self._album_list.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)  # Hide horizontal scrollbar
            # Enable mouse tracking for hover state detection and tooltips
            self._album_list.setMouseTracking(True)
            try:
                self._album_list.viewport().setMouseTracking(True)
            except RuntimeError:
                pass
            # Enable tooltips
            self._album_list.setToolTipDuration(3000)  # Show tooltips for 3 seconds
            self._album_list.itemClicked.connect(self._on_album_clicked)
            self._album_list.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
            self._album_list.customContextMenuRequested.connect(self._show_nano_album_menu_list_context_menu)
            _install_album_menu_list_keyboard_handlers(self._album_list, self._on_album_clicked)
            install_album_menu_keyboard_row_highlight_filter(self._album_list)
            
            # Set custom delegate for highlighting current album (blue text, no background) + thumbnails
            show_cover_art = True
            show_numbering = True
            try:
                if self.parent_window and hasattr(self.parent_window, 'settings'):
                    show_cover_art = bool(self.parent_window.settings.get('playlist_show_cover_art', True))
                    show_numbering = bool(self.parent_window.settings.get('playlist_show_numbering', True))
            except Exception:
                show_cover_art = True
                show_numbering = True
            album_delegate = NanoMenuDelegate(show_cover_art=show_cover_art, show_numbering=show_numbering)
            self._album_list.setItemDelegate(album_delegate)
            
            # Set minimum/maximum constraints (actual height will be calculated based on items)
            self._album_list.setMinimumHeight(100)
            self._album_list.setMaximumHeight(600)
            # Don't set fixed height here - will be calculated based on items
            
            # Make dialog resizable
            self._album_menu_dialog.setMinimumSize(200, 100)
            self._album_menu_dialog.setMaximumSize(400, 600)
            # Don't set initial size here - will be calculated based on items
            
            layout.addWidget(self._album_list)
            self._ensure_nano_album_menu_filter_ui()
        else:
            # Menu already exists (it gets reused). Re-sync display toggles from settings each time we open.
            try:
                show_cover_art = True
                show_numbering = True
                if self.parent_window and hasattr(self.parent_window, 'settings'):
                    show_cover_art = bool(self.parent_window.settings.get('playlist_show_cover_art', True))
                    show_numbering = bool(self.parent_window.settings.get('playlist_show_numbering', True))
                if hasattr(self, '_album_list') and self._album_list:
                    ad = self._album_list.itemDelegate()
                    if isinstance(ad, NanoMenuDelegate):
                        ad.show_cover_art = bool(show_cover_art)
                        ad.show_numbering = bool(show_numbering)
                    else:
                        self._album_list.setItemDelegate(
                            NanoMenuDelegate(show_cover_art=bool(show_cover_art), show_numbering=bool(show_numbering))
                        )
                    self._album_list.viewport().update()
            except Exception:
                pass
            
            # Connect signals for reordering
            self._album_list.model().rowsMoved.connect(self._on_playlist_reordered)
            
            # Track resize events to save height (allow list to resize with dialog)
            def on_album_menu_resize(event):
                if self._album_menu_dialog and self._album_list:
                    new_height = self._album_menu_dialog.height()
                    list_h = album_track_menu_list_height_for_dialog(
                        new_height, getattr(self, "_album_menu_filter_row", None)
                    )
                    self._album_list.resize(self._album_list.width(), list_h)
                    if self.parent_window:
                        self.parent_window.settings['nano_album_menu_height'] = new_height
                        self.parent_window.save_settings()
                super(QDialog, self._album_menu_dialog).resizeEvent(event)
            
            self._album_menu_dialog.resizeEvent = on_album_menu_resize
            
            # Install event filter for delete key
            self._album_list.installEventFilter(self)
        
        # Populate playlist
        self._album_menu_filter_source = self._build_nano_album_menu_filter_entries()
        self._rebuild_nano_album_menu_list_from_filter(reset_filter=True)
        
        # Clear any default selection (Qt may auto-select first item)
        self._album_list.clearSelection()
        
        # Calculate ideal height based on number of items
        item_count = len(getattr(self, "_album_menu_filter_source", None) or [])
        if item_count > 0:
            # Force layout update to ensure items are rendered
            self._album_list.updateGeometry()
            QApplication.processEvents()
            
            # Calculate actual item height from the first item if available
            if self._album_list.item(0):
                # Get the visual item height (size hint)
                item_height = self._album_list.sizeHintForRow(0)
                if item_height <= 0:
                    # Fallback: estimate item height: padding (4px top + 4px bottom) + font height (~11px) = ~19px per item
                    item_height = 19
            else:
                # Fallback: estimate item height
                item_height = 19
            # Add 2px for borders + filter row
            filter_hdr = album_track_menu_filter_header_height(
                getattr(self, "_album_menu_filter_row", None)
            )
            ideal_height = item_count * item_height + 2 + filter_hdr
            
            # Get screen/viewport bounds (use top of button for positioning, same as regular mode)
            menu_width = 250
            btn_pos = self.album_menu_btn.mapToGlobal(self.album_menu_btn.rect().topLeft())
            # Use nano window's current screen so menu appears on same monitor as nano (multi-monitor fix)
            screen = self.screen()
            if not screen and self.parent_window:
                screen = self.parent_window.screen()
            if not screen:
                screen = QApplication.primaryScreen()
            if screen:
                screen_geometry = screen.availableGeometry()
                space_above = btn_pos.y() - screen_geometry.top()
                space_below = screen_geometry.bottom() - btn_pos.y()
                max_available_height = min(max(space_above, space_below) - 2, 600)
                
                if ideal_height <= 600:
                    dialog_height = ideal_height
                else:
                    dialog_height = max_available_height
                dialog_height = min(dialog_height, 600)
                dialog_height = max(dialog_height, 100)
                
                self._album_menu_dialog.resize(menu_width, dialog_height)
                list_h = album_track_menu_list_height_for_dialog(
                    dialog_height, getattr(self, "_album_menu_filter_row", None)
                )
                self._album_list.resize(self._album_list.width(), list_h)
                self._album_menu_dialog.updateGeometry()
                self._album_list.updateGeometry()
                
                # Open upward when enough space; otherwise open downward below the button (not over it)
                if btn_pos.y() - dialog_height >= screen_geometry.top() + 5:
                    dialog_y = btn_pos.y() - dialog_height - 2
                else:
                    dialog_y = btn_pos.y() + self.album_menu_btn.height() + 2
                # Center menu over button
                dialog_x = btn_pos.x()
                if dialog_x + menu_width > screen_geometry.right():
                    dialog_x = screen_geometry.right() - menu_width
                if dialog_x < screen_geometry.left():
                    dialog_x = screen_geometry.left()
                self._album_menu_dialog.move(dialog_x, dialog_y)
            else:
                # Fallback: use ideal height or max
                dialog_height = min(ideal_height, 600)
                dialog_height = max(dialog_height, 100)
                self._album_menu_dialog.resize(250, dialog_height)
                self._album_list.setFixedHeight(dialog_height - 2)
                self._album_menu_dialog.updateGeometry()
                self._album_list.updateGeometry()
                btn_pos = self.album_menu_btn.mapToGlobal(self.album_menu_btn.rect().topLeft())
                dialog_x = btn_pos.x()
                self._album_menu_dialog.move(dialog_x, btn_pos.y() - dialog_height - 2)
        else:
            # Empty playlist - use default height
            item = QListWidgetItem("Playlist is empty")
            item.setFlags(Qt.ItemFlag.NoItemFlags)
            self._album_list.addItem(item)
            btn_pos = self.album_menu_btn.mapToGlobal(self.album_menu_btn.rect().topLeft())
            dialog_x = btn_pos.x()
            self._album_menu_dialog.move(dialog_x, btn_pos.y() - self._album_menu_dialog.height() - 2)
        
        # Apply theme then show (deferred so palette is current on first open, like regular mode aboutToShow)
        def _clear_album_btn_focus():
            if hasattr(self, 'album_menu_btn') and self.album_menu_btn and self.album_menu_btn.hasFocus():
                self.album_menu_btn.clearFocus()
            if self.focusPolicy() != Qt.FocusPolicy.NoFocus:
                self.setFocus()
        def _album_menu_apply_theme_and_exec():
            self._nano_album_menu_restore_focus_after_close = (
                getattr(self, "album_menu_btn", None)
                and self.album_menu_btn.property("keyboardFocus") is True
            )
            self._nano_menu_open = True
            self._apply_nano_menu_themes()
            # Keep nano album-menu thumbnails in sync with the shared playlist thumbnail pipeline.
            self._sync_nano_album_menu_thumbnail_roles_from_cache()
            self._enqueue_missing_nano_album_menu_thumbnails()
            self._start_nano_album_menu_thumbnail_refresh_timer()
            _clear_album_btn_focus()
            self._album_menu_dialog.show()
            if getattr(self, "_album_list", None):
                def _album_menu_shown_focus():
                    filt = getattr(self, "_album_menu_filter", None)
                    if filt is not None:
                        try:
                            filt.setFocus(Qt.FocusReason.PopupFocusReason)
                            return
                        except RuntimeError:
                            pass
                    _focus_album_menu_list_widget(self._album_list)

                QTimer.singleShot(0, _album_menu_shown_focus)
            self._album_menu_dialog.exec()
            QTimer.singleShot(0, lambda: setattr(self, '_nano_menu_open', False))
        QTimer.singleShot(0, _album_menu_apply_theme_and_exec)
    
    def _ensure_nano_album_menu_reorder_timer(self):
        if getattr(self, "_album_menu_reorder_timer", None) is None:
            self._album_menu_reorder_timer = QTimer(self)
            self._album_menu_reorder_timer.setSingleShot(True)
            self._album_menu_reorder_timer.timeout.connect(self._apply_nano_album_menu_reorder)

    def _on_playlist_reordered(self, parent, start, end, destination, row):
        """Handle playlist reordering in album menu."""
        if getattr(self, "_album_menu_suppress_reorder_sync", False):
            return
        if not getattr(self, "_album_list", None):
            return
        new_order = []
        for i in range(self._album_list.count()):
            item = self._album_list.item(i)
            if item:
                url = item.data(Qt.ItemDataRole.UserRole)
                if url:
                    new_order.append(url)
        if not new_order:
            return
        self._album_menu_pending_reorder = new_order
        self._ensure_nano_album_menu_reorder_timer()
        self._album_menu_reorder_timer.stop()
        self._album_menu_reorder_timer.start(0)

    def _apply_nano_album_menu_reorder(self):
        new_order = getattr(self, "_album_menu_pending_reorder", None)
        if not new_order or not self.parent_window or not hasattr(self.parent_window, "playlist_manager"):
            return
        self.parent_window.playlist_manager.reorder_playlist(new_order)
        self._album_menu_filter_source = self._build_nano_album_menu_filter_entries()
        self._sync_playlist_sidebars_after_album_menu_edit()
        self._album_menu_pending_reorder = None
        if getattr(self, "_album_list", None) is not None:
            try:
                self._album_list.clearSelection()
                self._album_list._reorder_drag_press_row = -1
            except RuntimeError:
                pass
    
    def _on_album_clicked(self, item, *, keyboard_activation=False):
        """Handle album click - load the selected album."""
        url = item.data(Qt.ItemDataRole.UserRole)
        if url and self.parent_window:
            self.parent_window.load_url(url, is_user_initiated=True)
            self._album_menu_dialog.close()
    
    def _highlight_current_track(self, scroll_to_item=True):
        """Highlight the currently playing track in the track list menu. scroll_to_item=False avoids fighting user scroll (e.g. in periodic updates)."""
        if not hasattr(self, '_track_list') or not self._track_list:
            return
        
        # Use stored current track number
        current_track_num = self._current_track_number
        if current_track_num is None:
            # Fallback: try to extract from button text
            track_btn_text = self.track_menu_btn.text()
            if track_btn_text and track_btn_text != "Artist - Track":
                try:
                    # Track button format is "01. Track Name" or "01. Track Name (Artist)"
                    track_num_str = track_btn_text.split('.')[0].strip()
                    current_track_num = int(track_num_str)
                except (ValueError, IndexError):
                    return
            else:
                return
        
        # Clear all items' current marker
        for i in range(self._track_list.count()):
            item = self._track_list.item(i)
            if item:
                item.setData(Qt.ItemDataRole.UserRole + 1, False)
        
        # Find and highlight the matching track
        for i in range(self._track_list.count()):
            item = self._track_list.item(i)
            if item:
                # Get track data to check track number
                track_data = item.data(Qt.ItemDataRole.UserRole)
                if track_data:
                    # Check if this item matches the current track number
                    data_num = track_data.get('dataNum') if isinstance(track_data, dict) else None
                    track_index = track_data.get('index', 0) if isinstance(track_data, dict) else track_data
                    
                    # Match by data_num (preferred) or by index
                    item_track_num = None
                    if data_num:
                        try:
                            item_track_num = int(data_num)
                        except (ValueError, TypeError):
                            pass
                    
                    if item_track_num is None:
                        # Fallback: use index + 1 (convert 0-based to 1-based)
                        item_track_num = track_index + 1
                    
                    if item_track_num == current_track_num:
                        # This is the current track - highlight it
                        item.setData(Qt.ItemDataRole.UserRole + 1, True)
                        if scroll_to_item:
                            from modules.player_widgets import _scroll_jump_list_item_to_center
                            _scroll_jump_list_item_to_center(self._track_list, item)
                        break
    
    def _highlight_current_album(self, scroll_to_item=True):
        """Highlight the currently playing album in the album list menu by matching URL. scroll_to_item=False avoids fighting user scroll (e.g. in periodic updates)."""
        if not hasattr(self, '_album_list') or not self._album_list:
            return
        
        # Get current URL from parent window's web view
        current_url = None
        if self.parent_window and hasattr(self.parent_window, 'web_view') and self.parent_window.web_view:
            current_url = self.parent_window.web_view.url().toString()
        
        # Fallback: try to get from settings
        if not current_url and self.parent_window:
            current_url = self.parent_window.settings.get("last_played_url")
        
        if not current_url:
                return
        
        normalized_current_url = normalize_bandcamp_page_url(
            current_url, lowercase=True, strip_fragment=False, strip_query=True
        )
        
        # Clear all items' current marker
        for i in range(self._album_list.count()):
            item = self._album_list.item(i)
            if item:
                item.setData(Qt.ItemDataRole.UserRole + 1, False)
        
        # Find and highlight the matching album by URL
        for i in range(self._album_list.count()):
            item = self._album_list.item(i)
            if item:
                item_url = item.data(Qt.ItemDataRole.UserRole)
                if item_url:
                    normalized_item_url = normalize_bandcamp_page_url(
                        item_url, lowercase=True, strip_fragment=False, strip_query=True
                    )
                    
                    # Match by normalized URL
                    if normalized_item_url == normalized_current_url:
                        # This is the current album - highlight it
                        item.setData(Qt.ItemDataRole.UserRole + 1, True)
                        # Clear selection state to prevent white outline
                        item.setSelected(False)
                        # Force repaint
                        self._album_list.update()
                        if scroll_to_item:
                            from modules.player_widgets import _scroll_jump_list_item_to_center
                            _scroll_jump_list_item_to_center(self._album_list, item)
                        break
    
    def _on_time_label_clicked(self, event):
        """Handle time label click - cycle between display modes."""
        # Cycle between modes: 0 = elapsed/total, 1 = elapsed/remaining
        self.time_display_mode = (self.time_display_mode + 1) % 2
        
        # Save preference
        if self.parent_window:
            self.parent_window.settings['nano_time_display_mode'] = self.time_display_mode
            self.parent_window.save_settings()
        
        # Trigger immediate update to show new mode
        self._update_track_info()
    
    def _delete_selected_albums(self):
        """Delete selected albums from playlist."""
        selected_items = self._album_list.selectedItems()
        if not selected_items:
            return

        urls_to_remove = []
        for item in selected_items:
            url = item.data(Qt.ItemDataRole.UserRole)
            if url:
                urls_to_remove.append(url)

        pm = getattr(self.parent_window, "playlist_manager", None) if self.parent_window else None
        if urls_to_remove and pm is not None:
            pm.remove_urls(urls_to_remove)

        for item in selected_items:
            row = self._album_list.row(item)
            self._album_list.takeItem(row)

        pw = self.parent_window
        if pw and hasattr(pw, "sync_playlist_thumbnail_fetch_scope"):
            try:
                pw.sync_playlist_thumbnail_fetch_scope()
            except Exception:
                pass

        # Refresh all playlist views (regular, nano, image viewer) so they show the change immediately
        if pw and hasattr(pw, "update_playlist_display"):
            pw.update_playlist_display(preserve_scroll=True)
        self._refresh_nano_album_menu_after_playlist_edit()
    
    def _apply_windows_taskbar_minimize_native(self):
        try:
            from modules.player_widgets import _windows_frameless_enable_taskbar_minimize

            _windows_frameless_enable_taskbar_minimize(self)
        except Exception:
            pass

    def _on_album_selected(self, url):
        """Handle album selection from menu - load the selected album."""
        if self.parent_window:
            self.parent_window.load_url(url, is_user_initiated=True)
    
    def _on_pin_toggle(self):
        """Handle pin button toggle - toggle always on top."""
        # True if user used Tab/Space/Enter (keyboardFocus still set); False after mouse (cleared on release).
        _restore_keyboard_pin_focus = self.pin_btn.property("keyboardFocus") is True
        self.nano_always_on_top = self.pin_btn.isChecked()
        if self.parent_window:
            self.parent_window.settings['nano_always_on_top'] = self.nano_always_on_top
            self.parent_window.save_settings()
        
        # Update window flags
        flags = Qt.WindowType.FramelessWindowHint | Qt.WindowType.Window
        if self.nano_always_on_top:
            flags |= Qt.WindowType.WindowStaysOnTopHint
        self.setWindowFlags(flags)
        self.show()  # Must show again after changing window flags
        QTimer.singleShot(0, self._apply_windows_taskbar_minimize_native)
        self._apply_nano_window_rounding()
        if self.parent_window and hasattr(self.parent_window, "_sync_settings_dialog_window_flags"):
            self.parent_window._sync_settings_dialog_window_flags()
        if self.parent_window and hasattr(self.parent_window, "_sync_volume_popup_window_flags"):
            self.parent_window._sync_volume_popup_window_flags()
            self.parent_window._schedule_volume_popup_stack_refresh()
        if self.parent_window and hasattr(self.parent_window, "_sync_playlist_search_filter_popup_window_flags"):
            self.parent_window._sync_playlist_search_filter_popup_window_flags()
            self.parent_window._schedule_playlist_search_filter_popup_stack_refresh()
        
        # Update icon color (theme-aware: accent when pinned, icon_default when unpinned)
        if HAS_QT_AWESOME:
            accent = "#4a90e2"
            icon_color = "#a0a0a0"
            if self.parent_window and hasattr(self.parent_window, "get_palette"):
                p = self.parent_window.get_palette()
                if p:
                    accent = p.get("accent", accent)
                    icon_color = p.get("icon_default", icon_color)
            color = accent if self.nano_always_on_top else icon_color
            icon = get_always_on_top_pin_icon(self.nano_always_on_top, color=color)
            if icon:
                self.pin_btn.setIcon(icon)
        
        # After setWindowFlags: re-pin keyboard focus+ring for Space/Enter/Tab; mouse users get focus cleared.
        def _nano_pin_focus_after_toggle():
            try:
                if _restore_keyboard_pin_focus and hasattr(self, "pin_btn") and self.pin_btn:
                    self.pin_btn.setFocus(Qt.FocusReason.TabFocusReason)
                    pin = self.pin_btn
                    QTimer.singleShot(0, lambda: force_keyboard_focus_ring(pin))
                    return
                if hasattr(self, "pin_btn") and self.pin_btn and self.pin_btn.hasFocus():
                    self.pin_btn.clearFocus()
                if self.focusPolicy() != Qt.FocusPolicy.NoFocus:
                    self.setFocus()
                elif hasattr(self, "progress_bar") and self.progress_bar and self.progress_bar.focusPolicy() != Qt.FocusPolicy.NoFocus:
                    self.progress_bar.setFocus()
            except RuntimeError:
                pass
        QTimer.singleShot(0, _nano_pin_focus_after_toggle)
    
    def changeEvent(self, event):
        """Sync autohide chrome on OS minimize/restore; if still autohidden when un-minimized, reveal nano once."""
        if event.type() == QEvent.Type.WindowStateChange:
            min_now = self.isMinimized()
            if min_now != getattr(self, "_nano_last_window_minimized", False):
                self._nano_last_window_minimized = min_now
                if min_now:
                    self._suppress_autohide_chrome_for_os_minimize()
                    self._schedule_autohide_hover_update_deferred()
                else:
                    def _nano_restore_from_os_minimize():
                        if self.isMinimized():
                            return
                        try:
                            if (
                                self._is_autohidden
                                and self._docked_edge
                                and self.nano_autohide_when_docked
                            ):
                                self._run_autohide_reveal()
                            else:
                                self._schedule_autohide_hover_update_deferred()
                        except Exception:
                            self._schedule_autohide_hover_update_deferred()

                    QTimer.singleShot(0, _nano_restore_from_os_minimize)
        super().changeEvent(event)
    
    def _on_restore(self):
        """Handle restore button click - restore main window."""
        logger.debug("Nano player restore button clicked")
        if self.parent_window:
            # Directly call _exit_nano_mode to ensure it's called
            # (showNormal() might not trigger changeEvent if window is hidden, not minimized)
            if hasattr(self.parent_window, '_main_window_hidden_for_nano') and self.parent_window._main_window_hidden_for_nano:
                logger.debug("Calling _exit_nano_mode from restore button")
                self.parent_window._exit_nano_mode()
            else:
                logger.debug("Not in nano mode, using showNormal() fallback")
                # Fallback: try showNormal() if not in nano mode
                self.parent_window.showNormal()
                self.parent_window.raise_()
                self.parent_window.activateWindow()

    def _nano_chrome_shaded(self):
        """True when Settings → Themes → Style is Shaded (subtle chrome gradients)."""
        pw = getattr(self, "parent_window", None)
        return chrome_style_is_shaded(getattr(pw, "settings", None) if pw else None)

    def _nano_frame_gradient_colors(self):
        """Top and bottom QColor for the nano window vertical fill (shared with _NanoGradientPanel)."""
        bg = getattr(self, "_nano_frame_bg", None) or "#2b2b2b"
        lum = _hex_luminance(bg)
        lighten = 0.04 if lum > 0.55 else 0.09
        return QColor(_lighten_hex(bg, lighten)), QColor(bg)

    def _nano_gradient_vertical_in_widget(self, widget):
        """QLinearGradient in widget coords matching this window's background (same line in window space)."""
        p0 = widget.mapFromGlobal(self.mapToGlobal(QPoint(0, 0)))
        p1 = widget.mapFromGlobal(self.mapToGlobal(QPoint(0, max(0, self.height() - 1))))
        grad = QLinearGradient(QPointF(p0), QPointF(p1))
        c0, c1 = self._nano_frame_gradient_colors()
        grad.setColorAt(0.0, c0)
        grad.setColorAt(1.0, c1)
        return grad

    def _nano_window_shape_path(self, rf: QRectF, radius: float) -> QPainterPath:
        """Outer shape: square top-left and bottom-left corners; rounded top-right and bottom-right only (cover art stays rectangular on the left)."""
        x, y, w, h = rf.left(), rf.top(), rf.width(), rf.height()
        r = float(radius)
        path = QPainterPath()
        if r <= 0.0:
            path.addRect(rf)
            return path
        r = min(r, w / 2.0, h / 2.0)
        path.moveTo(x, y)
        path.lineTo(x + w - r, y)
        path.arcTo(QRectF(x + w - 2 * r, y, 2 * r, 2 * r), 90, -90)
        path.lineTo(x + w, y + h - r)
        path.arcTo(QRectF(x + w - 2 * r, y + h - 2 * r, 2 * r, 2 * r), 0, -90)
        path.lineTo(x, y + h)
        path.lineTo(x, y)
        path.closeSubpath()
        return path

    def paintEvent(self, event):
        """Opaque rounded panel: translucent top-level windows do not get a reliable QSS fill on Windows."""
        radius = int(getattr(self, "_nano_corner_radius", 0) or 0)
        if radius <= 0:
            super().paintEvent(event)
            return
        outline = getattr(self, "_nano_frame_outline", None) or "#3a3a3a"
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        r = self.rect()
        rf = QRectF(r)
        fill_path = self._nano_window_shape_path(rf, float(radius))
        if self._nano_chrome_shaded():
            c0, c1 = self._nano_frame_gradient_colors()
            grad = QLinearGradient(QPointF(rf.left(), rf.top()), QPointF(rf.left(), rf.bottom()))
            grad.setColorAt(0.0, c0)
            grad.setColorAt(1.0, c1)
            painter.fillPath(fill_path, QBrush(grad))
        else:
            bg = getattr(self, "_nano_frame_bg", None) or "#2b2b2b"
            painter.fillPath(fill_path, QColor(bg))
        # Stroke inset by 0.5px so the full 1px line sits inside the widget (matches QSS borders on child panels).
        inset = 0.5
        stroke_rf = rf.adjusted(inset, inset, -inset, -inset)
        stroke_radius = max(0.0, float(radius) - inset)
        if stroke_rf.width() > 1.0 and stroke_rf.height() > 1.0:
            stroke_path = self._nano_window_shape_path(stroke_rf, stroke_radius)
            pen = QPen(QColor(outline))
            pen.setWidth(1)
            pen.setCosmetic(True)
            pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
            painter.setPen(pen)
            painter.strokePath(stroke_path, pen)
        painter.end()
        super().paintEvent(event)

    def _apply_nano_window_rounding(self):
        """Apply mask to the frameless nano top-level window (rounded on the right edge only)."""
        try:
            radius = int(getattr(self, "_nano_corner_radius", 0))
            if radius <= 0:
                self.clearMask()
                return
            r = self.rect()
            if r.width() <= 1 or r.height() <= 1:
                return
            path = self._nano_window_shape_path(QRectF(r), float(radius))
            self.setMask(QRegion(path.toFillPolygon().toPolygon()))
        except Exception:
            pass
    
    def _on_progress_pressed(self):
        """Handle progress bar press - start dragging."""
        self._progress_dragging = True
    
    def _on_progress_released(self):
        """Handle progress bar release - seek to position."""
        self._progress_dragging = False
        self._seek_nano_progress_bar_from_slider()

    def _seek_nano_progress_bar_from_slider(self):
        """Seek web audio to match progress_bar value (0–1000). Used on release and keyboard."""
        if not (self.parent_window and self.parent_window.web_view and self.parent_window.web_view.page()):
            return
        js_code = """
        (function() {
            var audio = document.querySelector('audio');
            if (audio && audio.duration) {
                return audio.duration;
            }
            return 0;
        })();
        """

        def on_duration_received(duration):
            if duration and duration > 0:
                slider_value = self.progress_bar.value()
                seek_seconds = (slider_value / 1000.0) * duration
                seek_js = f"""
                (function() {{
                    var audio = document.querySelector('audio');
                    if (audio) {{
                        audio.currentTime = {seek_seconds};
                    }}
                }})();
                """
                self.parent_window._seek_page_audio(seek_seconds, seek_js)

        self.parent_window._page_query(
            js_code,
            on_duration_received,
            lambda: self.parent_window._nb().engine.duration_ms() / 1000.0,
        )
    
    def _on_progress_changed(self, value):
        """Handle progress bar value change (only update if not dragging)."""
        # This is called during dragging, but we only seek on release
        # So we don't need to do anything here
        pass

    def _get_progress_effect_mode_from_settings(self):
        settings = getattr(self.parent_window, "settings", {}) if self.parent_window else {}
        mode = (settings.get("progress_bar_effect", "off") if isinstance(settings, dict) else "off") or "off"
        mode_s = str(mode).strip().lower()
        return mode_s if mode_s in ("off", "gradient", "pulse", "pulse_gradient") else "off"

    def _get_progress_effect_cycle_sec_from_settings(self):
        settings = getattr(self.parent_window, "settings", {}) if self.parent_window else {}
        if isinstance(settings, dict):
            cycle = settings.get("progress_bar_effect_cycle_sec", None)
            if cycle is not None:
                try:
                    return max(0.6, min(3.6, float(cycle)))
                except Exception:
                    pass
            # Backward compatibility for older saved enum value.
            speed = str(settings.get("progress_bar_effect_speed", "normal") or "normal").strip().lower()
            return {"slow": 3.2, "normal": 2.4, "fast": 1.8}.get(speed, 2.4)
        return 2.4

    def _progress_fill_hex(self, accent_hex):
        accent = accent_hex or "#4a90e2"
        if self._progress_effect_mode not in ("pulse", "pulse_gradient"):
            return accent
        if not self._progress_effect_is_playing:
            return accent
        pulse = 0.5 + 0.5 * math.sin(self._progress_effect_phase)
        strength = 0.42 * (pulse ** 1.35)
        if _hex_luminance(accent) > 0.58:
            return _darken_hex(accent, min(0.34, strength * 0.85))
        return _lighten_hex(accent, min(0.42, strength))

    def _build_progress_bar_stylesheet(self, bg_main, accent_hex):
        # Static base only: groove + flat handle. The played fill (solid/gradient/pulse) is painted by
        # _NanoPlaybackProgressSlider.paintEvent, so the sub-page stays transparent and this stylesheet
        # is phase-independent - set once per palette instead of rebuilt + re-applied ~30x/sec.
        progress_groove = progress_bar_groove_background(bg_main, accent_hex)
        pt = _NANO_SLIDER_PAD_TOP_PX
        return (
            f"QSlider {{ background: transparent; border: none; outline: none; padding-top: {pt}px; }}"
            f"QSlider::groove:horizontal {{ background: {progress_groove}; height: 5px; border-radius: 2px; border: none; }}"
            "QSlider::handle:horizontal { background: transparent; width: 8px; height: 5px; border-radius: 2px; margin: 0; border: none; }"
            "QSlider::sub-page:horizontal { background: transparent; border-radius: 2px; border: none; }"
            "QSlider::add-page:horizontal { background: transparent; border: none; }"
        )

    def _progress_fill_paint_spec(self):
        """Params for _NanoPlaybackProgressSlider.paintEvent to draw the played fill directly."""
        if not self.parent_window or not hasattr(self.parent_window, "get_palette"):
            return None
        p = self.parent_window.get_palette()
        if not p:
            return None
        accent = p.get("accent", "#4a90e2")
        return {
            "mode": self._progress_effect_mode,
            "accent_hex": accent,
            "phase": self._progress_effect_phase,
            "is_playing": self._progress_effect_is_playing,
            "fill_hex": self._progress_fill_hex(accent),
        }

    def _repaint_progress_effect_targets(self):
        """Cheap per-frame refresh: repaint the nano progress slider instead of re-applying a stylesheet."""
        pb = getattr(self, "progress_bar", None)
        if pb is not None:
            try:
                pb.update()
            except RuntimeError:
                pass

    def _has_visible_progress_effect_target(self):
        pb = getattr(self, "progress_bar", None)
        try:
            return bool(pb and self.isVisible() and pb.isVisible())
        except RuntimeError:
            return False

    def _update_progress_effect_timer_state(self):
        should_run = (
            self._progress_effect_mode in ("pulse", "pulse_gradient")
            and self._progress_effect_is_playing
            and self._has_visible_progress_effect_target()
        )
        if should_run:
            if not self._progress_effect_timer.isActive():
                self._progress_effect_last_tick = time.perf_counter()
                self._progress_effect_timer.start()
        elif self._progress_effect_timer.isActive():
            self._progress_effect_timer.stop()

    def _set_progress_effect_is_playing(self, is_playing):
        playing = bool(is_playing)
        if self._progress_effect_is_playing == playing:
            return
        self._progress_effect_is_playing = playing
        self._update_progress_effect_timer_state()
        self._apply_progress_bar_effect_style(force=True)
        pw = getattr(self, "parent_window", None)
        if pw is not None and hasattr(pw, "_sync_now_playing_outline_timer"):
            try:
                pw._sync_now_playing_outline_timer()
            except Exception:
                pass

    def _sync_progress_effect_from_settings(self, force_refresh=False):
        mode = self._get_progress_effect_mode_from_settings()
        if mode != self._progress_effect_mode:
            self._progress_effect_mode = mode
            force_refresh = True
        cycle_sec = self._get_progress_effect_cycle_sec_from_settings()
        if abs(cycle_sec - float(getattr(self, "_progress_effect_cycle_sec", 2.4))) > 0.001:
            self._progress_effect_cycle_sec = cycle_sec
            force_refresh = True
        self._update_progress_effect_timer_state()
        if force_refresh:
            self._apply_progress_bar_effect_style(force=True)

    def _apply_progress_bar_effect_style(self, force=False):
        if not getattr(self, "progress_bar", None):
            return
        if not self.parent_window or not hasattr(self.parent_window, "get_palette"):
            return
        p = self.parent_window.get_palette()
        if not p:
            return
        bg_main = p.get("bg_main", "#2b2b2b")
        accent = p.get("accent", "#4a90e2")
        ring_accent = accent
        ss = self._build_progress_bar_stylesheet(bg_main, accent) + global_keyboard_focus_ring_qss(ring_accent)
        if not force and ss == self._progress_effect_last_stylesheet:
            return
        try:
            self.progress_bar.setStyleSheet(ss)
            self._progress_effect_last_stylesheet = ss
        except RuntimeError:
            pass

    def _on_progress_effect_tick(self):
        if not self._has_visible_progress_effect_target():
            self._update_progress_effect_timer_state()
            return
        now = time.perf_counter()
        dt = max(0.0, min(0.25, now - self._progress_effect_last_tick))
        self._progress_effect_last_tick = now
        cycle_sec = max(0.8, float(getattr(self, "_progress_effect_cycle_sec", 2.4)))
        self._progress_effect_phase += dt * ((2.0 * math.pi) / cycle_sec)
        if self._progress_effect_phase > (math.pi * 8.0):
            self._progress_effect_phase = 0.0
        self._repaint_progress_effect_targets()
    
    def _check_and_show_loading_animation(self):
        """Check if URL is loading and show loading animation if needed."""
        if not hasattr(self, 'cover_art_loading_widget') or not self.cover_art_loading_widget:
            return
        
        if not self.parent_window:
            return
        
        # Only show loading animation when URL is actually loading
        is_loading = getattr(self.parent_window, 'is_loading', False)
        
        # Show loading animation only when URL is actively loading
        if is_loading:
            self._show_loading_animation()
        else:
            self._hide_loading_animation()
    
    def _show_loading_animation(self):
        """Show loading animation on cover art (same timing as main window loading overlay)."""
        if hasattr(self, 'cover_art_loading_widget') and self.cover_art_loading_widget:
            # Update position and size; ensure non-zero so spinner is visible even before layout
            if hasattr(self, 'cover_art_label') and self.cover_art_label:
                w = max(1, self.cover_art_label.width() or 50)
                h = max(1, self.cover_art_label.height() or 50)
                self.cover_art_loading_widget.setGeometry(0, 0, w, h)
            self.cover_art_loading_widget.show()
            self.cover_art_loading_widget.raise_()
        if getattr(self, '_autohide_sliver', None) and self._autohide_sliver:
            self._autohide_sliver.set_loading(True)
    
    def _hide_loading_animation(self):
        """Hide loading animation on cover art. Sliver glimmer continues through autoplay (or a short tail if autoplay is off)."""
        if hasattr(self, 'cover_art_loading_widget') and self.cover_art_loading_widget:
            self.cover_art_loading_widget.hide()

    def _nano_cover_label_pixel_size(self):
        """Logical size of the cover QLabel (fills the 50px-wide strip)."""
        lab = getattr(self, "cover_art_label", None)
        if lab is None:
            return 50, 50
        w = max(1, lab.width())
        h = max(1, lab.height())
        return w, h

    def _nano_scaled_cover_pixmap(self, source_pm):
        """Scale full-res cache art to the label (device-pixel aware), crop to fill — same idea as TrackChangeNotification."""
        if source_pm is None or source_pm.isNull():
            return source_pm
        lab = self.cover_art_label
        w, h = self._nano_cover_label_pixel_size()
        try:
            dpr = float(lab.devicePixelRatioF())
        except Exception:
            dpr = 1.0
        if dpr <= 0:
            dpr = 1.0
        dpr = min(max(dpr, 1.0), 3.0)
        tw = int(max(1, round(w * dpr)))
        th = int(max(1, round(h * dpr)))
        scaled = source_pm.scaled(
            tw,
            th,
            Qt.AspectRatioMode.KeepAspectRatioByExpanding,
            Qt.TransformationMode.SmoothTransformation,
        )
        sw, sh = scaled.width(), scaled.height()
        if sw > tw or sh > th:
            x = max(0, (sw - tw) // 2)
            y = max(0, (sh - th) // 2)
            scaled = scaled.copy(x, y, tw, th)
        try:
            scaled.setDevicePixelRatio(dpr)
        except Exception:
            pass
        return scaled

    def _on_nano_cover_image_source_clicked(self):
        """Toggle album cover vs artist photo (same state as regular mode cover/artist button)."""
        pw = getattr(self, "parent_window", None)
        if pw is None or not hasattr(pw, "_on_cover_image_source_clicked"):
            return
        pw._on_cover_image_source_clicked()

    def sync_cover_display_source(self):
        """Apply parent cover/artist toggle state to the nano cover label and overlay tooltip."""
        pw = getattr(self, "parent_window", None)
        lab = getattr(self, "cover_art_label", None)
        if pw is None or lab is None:
            return
        show_artist = bool(getattr(pw, "_regular_mode_showing_artist", False))
        src_btn = getattr(self, "nano_cover_image_source_btn", None)
        if src_btn is not None:
            try:
                src_btn.setToolTip("Show Cover Art" if show_artist else "Show Artist Photo")
            except RuntimeError:
                pass
        info_btn = getattr(self, "nano_cover_info_btn", None)
        if info_btn is not None:
            try:
                info_btn.setToolTip("Artist Info" if show_artist else "Album Info")
            except RuntimeError:
                pass
        if not show_artist:
            self._refresh_nano_cover_from_parent_cache()
            url = getattr(self, "_current_cover_art_url", None) or getattr(pw, "_current_cover_art_url", None)
            cache = getattr(pw, "_cover_art_cache", None)
            if url and cache and url in cache:
                pm = cache[url]
                if pm is not None and not pm.isNull():
                    self.apply_nano_cover_from_source_pixmap(pm)
            return
        reg = getattr(pw, "regular_player_widget", None)
        pm = getattr(reg, "_current_artist_bio_pixmap", None) if reg else None
        if pm is None or pm.isNull():
            pm = getattr(pw, "_prefetched_artist_bio_pixmap", None)
        if pm is None or pm.isNull():
            return
        try:
            stretch = bool(pw.settings.get("regular_mode_artist_stretch", True))
        except Exception:
            stretch = True
        try:
            if stretch and hasattr(pw, "_apply_artist_cover_to_label"):
                pw._apply_artist_cover_to_label(pm, lab)
            elif hasattr(pw, "_apply_artist_contain_to_label"):
                pw._apply_artist_contain_to_label(pm, lab)
        except Exception:
            pass

    def apply_nano_cover_from_source_pixmap(self, source_pm):
        """Paint nano cover from full-resolution (or network) pixmap; avoids double-scale blur."""
        if not hasattr(self, "cover_art_label") or not self.cover_art_label:
            return
        if source_pm is None or source_pm.isNull():
            return
        pw = getattr(self, "parent_window", None)
        if pw is not None and bool(getattr(pw, "_regular_mode_showing_artist", False)):
            return
        self.cover_art_label.setPixmap(self._nano_scaled_cover_pixmap(source_pm))
        self.cover_art_label.update()

    def _refresh_nano_cover_from_parent_cache(self):
        """Re-run scaling from shared cache (resize / HiDPI)."""
        url = getattr(self, "_current_cover_art_url", None)
        pw = getattr(self, "parent_window", None)
        if not url or pw is None or not hasattr(pw, "_cover_art_cache"):
            return
        cache = pw._cover_art_cache
        if url not in cache:
            return
        pm = cache[url]
        if pm is None or pm.isNull():
            return
        self.apply_nano_cover_from_source_pixmap(pm)

    def _update_cover_art(self):
        """Update cover art display by fetching image URL from page."""
        if not hasattr(self, 'cover_art_label') or not self.cover_art_label:
            return
        
        if not self.parent_window or not self.parent_window.web_view or not self.parent_window.web_view.page():
            return

        win = self.parent_window
        if getattr(win, "is_loading", False):
            loading_url = getattr(win, "_url_we_are_loading", None) or ""
            cache = getattr(win, "_cover_art_cache", None)
            if loading_url and cache and loading_url in cache:
                return

        # If main window already has this URL in cache (e.g. from _preload_cover_art), use it and skip JS/network
        current_url = getattr(self.parent_window, '_current_cover_art_url', None)
        cache = getattr(self.parent_window, '_cover_art_cache', None)
        if current_url and cache and current_url in cache:
            self._current_cover_art_url = current_url
            pixmap = cache[current_url]
            self.apply_nano_cover_from_source_pixmap(pixmap)
            self._hide_loading_animation()
            return

        # Show loading animation only if URL is currently loading
        # (Don't show it just for cover art updates - only during URL loading)
        if getattr(self.parent_window, 'is_loading', False):
            self._show_loading_animation()

        js_code = BANDCAMP_COVER_ART_CAROUSEL_JS
        
        def on_url_received(url):
            # Hide loading animation if page is no longer loading (cover art might load later)
            if not getattr(self.parent_window, 'is_loading', False):
                self._hide_loading_animation()

            pw = getattr(self, "parent_window", None)
            if pw and hasattr(pw, "_resolve_cover_art_url"):
                url = pw._resolve_cover_art_url(url)
            if pw and url and hasattr(pw, "_apply_discovered_cover_art_url"):
                try:
                    page_url = pw.web_view.url().toString() if pw.web_view else ""
                    page_norm = pw._norm_bandcamp_page_url_for_guard(page_url)
                    load_id = getattr(pw, "_current_load_id", None)
                    if pw._apply_discovered_cover_art_url(url, page_url, load_id, page_norm):
                        return
                except Exception:
                    pass
            
            if url and hasattr(self, 'cover_art_label') and self.cover_art_label:
                # Only update if URL has changed
                current_url = getattr(self, '_current_cover_art_url', None)
                if url != current_url:
                    self._current_cover_art_url = url
                    
                    # Check shared cache first
                    if (hasattr(self, 'parent_window') and self.parent_window and
                        hasattr(self.parent_window, '_cover_art_cache') and
                        url in self.parent_window._cover_art_cache):
                        # Use cached pixmap immediately
                        pixmap = self.parent_window._cover_art_cache[url]
                        self.apply_nano_cover_from_source_pixmap(pixmap)
                        self._hide_loading_animation()
                    else:
                        # Load image
                        self._load_cover_art_image(url)
            elif not url:
                # No cover art URL found - hide animation if page is no longer loading
                if not getattr(self.parent_window, 'is_loading', False):
                    self._hide_loading_animation()
        
        self.parent_window.web_view.page().runJavaScript(js_code, on_url_received)
    
    def _sync_buffering_animation_from_poll(self):
        self._buffering_off_streak = 0
        self._update_buffering_state(
            getattr(self, "_last_poll_is_buffering", False),
            force=True,
        )

    def _update_buffering_state(self, is_buffering, *, force=False):
        """Update buffering animation on play button. While autoplay is pending (e.g. late-recovery delay), keep showing spinner."""
        if not hasattr(self, 'play_pause_btn'):
            return
        win = getattr(self, 'parent_window', None)
        if win and getattr(win, '_autoplay_pending_play_button_loading', False):
            is_buffering = True
        elif (
            not force
            and not is_buffering
            and getattr(self, "_is_buffering", False)
        ):
            streak = int(getattr(self, "_buffering_off_streak", 0)) + 1
            self._buffering_off_streak = streak
            if streak < 3:
                return
        else:
            self._buffering_off_streak = 0

        if is_buffering == getattr(self, "_is_buffering", False):
            return
        self._is_buffering = is_buffering
        if isinstance(self.play_pause_btn, AnimatedPlayButton):
            self.play_pause_btn.set_buffering(is_buffering)

        if hasattr(self, 'parent_window') and self.parent_window:
            if hasattr(self.parent_window, '_image_viewer_controls'):
                image_viewer_controls = self.parent_window._image_viewer_controls
                if 'play_pause_btn' in image_viewer_controls:
                    image_viewer_play_btn = image_viewer_controls['play_pause_btn']
                    if isinstance(image_viewer_play_btn, AnimatedPlayButton):
                        image_viewer_play_btn.set_buffering(is_buffering)
    
    def _load_cover_art_image(self, url):
        """Load cover art image from URL."""
        if not url or not hasattr(self, 'cover_art_label') or not self.cover_art_label:
            return
        pw = getattr(self, "parent_window", None)
        inflight = getattr(pw, "_cover_art_download_inflight", None) if pw else None
        if inflight is not None and url in inflight:
            return
        if inflight is not None:
            inflight.add(url)
        try:
            request = QNetworkRequest(QUrl(url))
            reply = self.network_manager.get(request)
            reply.setProperty('url', url)  # Store URL for verification
        except Exception as e:
            if inflight is not None:
                inflight.discard(url)
            logger.debug(f"Error loading cover art: {e}")
    
    def _on_cover_art_loaded(self, reply):
        """Handle cover art image loaded."""
        try:
            if reply.error() == QNetworkReply.NetworkError.NoError:
                url = reply.property('url')
                # Verify URL matches current (in case multiple requests)
                if url and hasattr(self, '_current_cover_art_url') and url == self._current_cover_art_url:
                    data = reply.readAll()
                    pixmap = QPixmap()
                    if pixmap.loadFromData(data):
                        # Store in shared cache if parent_window exists
                        if hasattr(self, 'parent_window') and self.parent_window:
                            if not hasattr(self.parent_window, '_cover_art_cache'):
                                self.parent_window._cover_art_cache = {}
                            self.parent_window._cover_art_cache[url] = pixmap
                            self.parent_window._current_cover_art_url = url
                            # Update all other modes immediately
                            self.parent_window._update_all_modes_cover_art()
                            # Persist to disk so next load can use cache (same as main preload path)
                            if hasattr(self.parent_window, '_save_cover_art_to_disk') and self.parent_window.web_view:
                                page_url = self.parent_window.web_view.url().toString()
                                self.parent_window._save_cover_art_to_disk(pixmap, page_url, cover_art_url=url)
                            if hasattr(self.parent_window, "_maybe_refresh_hq_album_art"):
                                try:
                                    self.parent_window._maybe_refresh_hq_album_art(url, page_url)
                                except Exception:
                                    pass

                        if hasattr(self, 'cover_art_label') and self.cover_art_label:
                            self.apply_nano_cover_from_source_pixmap(pixmap)
                            # Hide loading animation when cover art is successfully loaded
                            self._hide_loading_animation()
                else:
                    # URL mismatch or error - hide animation if page is no longer loading
                    if not getattr(self.parent_window, 'is_loading', False):
                        self._hide_loading_animation()
            else:
                # Network error - hide animation if page is no longer loading
                if not getattr(self.parent_window, 'is_loading', False):
                    self._hide_loading_animation()
        except Exception as e:
            logger.debug(f"Error processing cover art: {e}")
            # Hide animation on error if page is no longer loading
            if not getattr(self.parent_window, 'is_loading', False):
                self._hide_loading_animation()
        finally:
            u = reply.property("url") if reply else None
            pw = getattr(self, "parent_window", None)
            if u and pw and hasattr(pw, "_cover_art_download_inflight"):
                try:
                    pw._cover_art_download_inflight.discard(u)
                except Exception:
                    pass
            if reply and hasattr(reply, "deleteLater"):
                reply.deleteLater()
    
    def _update_track_info(self):
        """Update track info, time display, and progress bar."""
        # Safety check - don't update if window is being destroyed
        if not self or not self.isVisible():
            return
        
        if not self.parent_window or not self.parent_window.web_view or not self.parent_window.web_view.page():
            return

        win = self.parent_window
        if not _playback_poll_dom_metadata_allowed(win):
            return

        finish_assignments = ""
        if win and hasattr(win, "_playback_finish_poll_from_ui_poll_active"):
            try:
                if win._playback_finish_poll_from_ui_poll_active():
                    finish_assignments = win._get_playback_finish_poll_info_assignments_js()
            except Exception:
                finish_assignments = ""
        
        js_code = """
        (function() {
            var info = {};
            
            // Get artist and track
            var artistEl = document.querySelector('.tralbum-artist');
            var albumEl = document.querySelector('.tralbum-name');
            
            // Try multiple selectors to get the track title and track number
            var trackEl = null;
            var trackNumber = null;
            // Method 1: Look for track title span (not track number)
            var currentTrack = document.querySelector('.current-track');
            if (currentTrack) {
                // Find track number span
                var trackNumEl = currentTrack.querySelector('.track-number, .track-num');
                if (trackNumEl) {
                    trackNumber = trackNumEl.textContent.trim();
                    // Remove any non-digit characters, keep just the number
                    trackNumber = trackNumber.replace(/[^\\d]/g, '');
                }
                // If no track number class, try to find it in spans
                if (!trackNumber) {
                    var spans = currentTrack.querySelectorAll('span');
                    for (var i = 0; i < spans.length; i++) {
                        var span = spans[i];
                        var text = span.textContent.trim();
                        // Check if this span is just a number (likely track number)
                        if (/^\\d+$/.test(text)) {
                            trackNumber = text;
                            break;
                        }
                    }
                }
                // Find span that's not the track number (the actual track title)
                var spans = currentTrack.querySelectorAll('span');
                for (var i = 0; i < spans.length; i++) {
                    var span = spans[i];
                    var classes = span.className || '';
                    var text = span.textContent.trim();
                    // Skip track number spans
                    if (!classes.includes('track-number') && 
                        !classes.includes('track-num') && 
                        text && 
                        text.length > 0 &&
                        !/^\\d+$/.test(text)) {  // Not just a number
                        trackEl = span;
                        break;
                    }
                }
            }
            // Method 2: Fallback to .track-title
            if (!trackEl) {
                trackEl = document.querySelector('.track-title');
            }
            // Method 3: Fallback to any span in .current-track (last resort)
            if (!trackEl && currentTrack) {
                trackEl = currentTrack.querySelector('span:not(.track-number):not(.track-num)');
            }
            
            if (artistEl) {
                var artistText = artistEl.textContent.trim();
                info.artist = artistText.replace(/^by\\s+/i, '');
            }
            if (trackEl) {
                var trackText = trackEl.textContent.trim();
                // Remove track number if it's at the start (e.g., "1. Track Name" -> "Track Name")
                trackText = trackText.replace(/^\\d+\\.?\\s*/, '');
                info.track = trackText;
            }
            // Store track number if found
            if (trackNumber) {
                info.trackNumber = trackNumber;
            }
            // Prefer full title from TralbumData when we know the track index (avoids bcTruncate "2517 ..." in .current-track)
            if (trackNumber && window.TralbumData && window.TralbumData.trackinfo) {
                try {
                    var tiIdx = parseInt(trackNumber, 10) - 1;
                    if (tiIdx >= 0 && tiIdx < window.TralbumData.trackinfo.length) {
                        var titem = window.TralbumData.trackinfo[tiIdx];
                        var tt = titem && (titem.title || titem.track_title);
                        if (tt && String(tt).trim()) {
                            info.track = String(tt).trim();
                        }
                    }
                } catch (e) {}
            }
            if (info.track) {
                info.track = info.track.replace(/\\s*\\.{3}\\s*$/g, '').replace(/\\s*…\\s*$/g, '').trim();
            }

            // Single-track fallback: some /track/ pages don't expose .current-track consistently
            var isSingleTrackPage = (window.location.pathname && window.location.pathname.indexOf('/track/') !== -1) ||
                                   (window.location.href && window.location.href.indexOf('/track/') !== -1);
            if (isSingleTrackPage) {
                if (!info.track || info.track.trim().length === 0) {
                    try {
                        if (window.TralbumData && window.TralbumData.trackinfo && window.TralbumData.trackinfo.length > 0) {
                            var ti = window.TralbumData.trackinfo[0];
                            if (ti && (ti.title || ti.track_title)) {
                                info.track = (ti.title || ti.track_title);
                            }
                        }
                    } catch (e) {}
                    if (!info.track || info.track.trim().length === 0) {
                        var el = document.querySelector('h2.trackTitle, .trackTitle, #name-section h2, #name-section .trackTitle');
                        if (el && el.textContent) info.track = el.textContent.trim();
                    }
                    if (!info.track || info.track.trim().length === 0) {
                        var og = document.querySelector('meta[property=\"og:title\"]');
                        if (og && og.content) {
                            var t = og.content.trim();
                            var commaBy = t.split(', by ');
                            info.track = commaBy[0] ? commaBy[0].trim() : t;
                        }
                    }
                }
                if (!info.trackNumber || String(info.trackNumber).trim().length === 0) {
                    info.trackNumber = '1';
                }
            }
            if (albumEl) {
                info.album = albumEl.textContent.trim();
            }
            
            // Extract track info from info-expando for current track
            var trackInfo = null;
            // Try to find the current track in the tracklist
            var tracklist = document.querySelector('#tracklist');
            if (tracklist && trackNumber) {
                // Find the track element with matching data-num
                var trackEl = tracklist.querySelector('li.track[data-num="' + trackNumber + '"]');
                if (!trackEl) {
                    // Fallback: find by position (trackNumber is 1-based)
                    var trackElements = tracklist.querySelectorAll('li.track.playable, li.track.has-audio, li.track');
                    var trackIndex = parseInt(trackNumber) - 1;
                    if (trackIndex >= 0 && trackIndex < trackElements.length) {
                        trackEl = trackElements[trackIndex];
                    }
                }
                if (trackEl) {
                    var infoExpando = trackEl.querySelector('.info-expando');
                    if (infoExpando) {
                        // Get all section elements with content
                        var sections = infoExpando.querySelectorAll('section');
                        var infoParts = [];
                        sections.forEach(function(section) {
                            // Get heading (h5) if present
                            var heading = section.querySelector('h5');
                            var headingText = heading ? heading.textContent.trim() : '';
                            
                            // Get paragraph content
                            var paragraphs = section.querySelectorAll('p');
                            paragraphs.forEach(function(p) {
                                var pText = p.innerHTML.trim(); // Use innerHTML to preserve <br> tags
                                if (pText) {
                                    if (headingText && headingText !== 'CREDITS') {
                                        infoParts.push(headingText + ': ' + pText);
                                    } else {
                                        infoParts.push(pText);
                                    }
                                }
                            });
                        });
                        
                        if (infoParts.length > 0) {
                            // Join parts with double newline for separation, preserve <br> tags
                            trackInfo = infoParts.join('\\n\\n');
                        }
                    }
                }
            }
            if (trackInfo) {
                info.trackInfo = trackInfo;
            }
            
            var releaseDateEl = document.querySelector('#tralbum-credits .release-date')
                || document.querySelector('.release-date');
            var releaseDate = releaseDateEl ? releaseDateEl.textContent.trim() : null;
            if (releaseDate) {
                info.releaseDate = releaseDate;
            }

            // Extract album info from about-tralbum and credits sections
            var albumInfo = null;
            var albumInfoParts = [];
            
            // Extract "About" section
            var aboutSection = document.querySelector('#about-tralbum');
            if (aboutSection) {
                var aboutText = aboutSection.querySelector('.expando-text');
                if (aboutText) {
                    var aboutContent = aboutText.innerHTML.trim();
                    if (aboutContent) {
                        albumInfoParts.push('About\\n' + aboutContent);
                    }
                }
            }
            
            // Extract "Credits" section - try multiple selectors
            var creditsSection = document.querySelector('#tralbum-credits');
            var creditsDiv = null;
            if (creditsSection) {
                creditsDiv = creditsSection.querySelector('.credits');
            }
            if (!creditsDiv) {
                creditsDiv = document.querySelector('.credits');
            }
            if (creditsDiv) {
                var creditsText = creditsDiv.querySelector('.expando-text');
                if (creditsText) {
                    var creditsContent = creditsText.innerHTML.trim();
                    if (creditsContent) {
                        albumInfoParts.push('Credits\\n' + creditsContent);
                    }
                } else {
                    var directText = creditsDiv.innerHTML.trim();
                    if (directText) {
                        albumInfoParts.push('Credits\\n' + directText);
                    }
                }
            }
            
            // Combine all parts with double newline separation
            if (albumInfoParts.length > 0) {
                albumInfo = albumInfoParts.join('\\n\\n');
            }
            
            if (albumInfo) {
                info.albumInfo = albumInfo;
            }
            
            // Extract "Supported by" (collected-by tralbum collectors) section HTML for second tab
            // Supported by: mobile #supporters / section.supporters-container; desktop .collected-by.collectors
            var supportersEl = document.querySelector('#supporters') || document.querySelector('section.supporters-container')
                || document.querySelector('.collected-by.tralbum.collectors') || document.querySelector('.collected-by.collectors');
            if (supportersEl) {
                var html = supportersEl.innerHTML.trim();
                if (html && html.length > 0) {
                    info.supportedByHtml = html;
                }
            }
            
            // Get time info and buffering state
            var audio = document.querySelector('audio');
            if (audio) {
                info.isPlaying = !audio.paused;
                info.currentTime = audio.currentTime || 0;
                info.duration = audio.duration || 0;
                
                // Detect buffering/seeking state
                // Buffering occurs when:
                // 1. Audio is seeking (user scrubbed or track changed)
                // 2. Audio is playing but doesn't have enough data (readyState < 4 = HAVE_ENOUGH_DATA)
                // 3. Network is actively loading (networkState === 2 = NETWORK_LOADING)
                // 4. Audio is waiting for data (readyState < 3 = HAVE_FUTURE_DATA)
                var isSeeking = audio.seeking === true;
                var hasEnoughData = audio.readyState >= 4;  // HAVE_ENOUGH_DATA
                var isNetworkLoading = audio.networkState === 2;  // NETWORK_LOADING
                var hasFutureData = audio.readyState >= 3;  // HAVE_FUTURE_DATA
                
                // Consider buffering if:
                // - Currently seeking, OR
                // - Playing but not enough data loaded, OR
                // - Network is actively loading data
                info.isBuffering = isSeeking || 
                                  (info.isPlaying && !hasEnoughData) || 
                                  (info.isPlaying && isNetworkLoading && !hasFutureData);
            } else {
                info.isBuffering = false;
            }

            /*__BP_FINISH_POLL__*/
            
            return info;
        })();
        """
        js_code = js_code.replace("/*__BP_FINISH_POLL__*/", finish_assignments)
        
        def on_info_received(result):
            if not result:
                return
            win = getattr(self, "parent_window", None)
            if win and hasattr(win, "_maybe_process_playback_finish_from_ui_poll"):
                try:
                    win._maybe_process_playback_finish_from_ui_poll(result)
                except Exception:
                    pass
            detected_track_num = _detected_track_number_from_playback_result(result)
            suppress_autoplay_track_ui = _should_suppress_track_ui_from_parent(
                win, detected_track_num
            )
            try:
                self._maybe_clear_album_track_buttons_loading_from_playback_poll(result)
            except RuntimeError:
                pass
            old_track_info = getattr(self, '_current_track_info', None)
            album_handoff = bool(
                win and getattr(win, "nav_prefetch_album_handoff_active", None)
                and win.nav_prefetch_album_handoff_active()
            )
            track_text_changed = False
            album_text_changed = False
            if suppress_autoplay_track_ui:
                if win and hasattr(win, "_apply_intended_track_button_label"):
                    if not getattr(win, "_autoplay_intended_track_label_applied", False):
                        win._apply_intended_track_button_label()
                self._nano_sync_nav_loading_placeholder_after_prefetch()
            elif _playback_poll_nav_track_update_allowed(win, result, detected_track_num):
                self.set_album_track_buttons_loading(False)
                # Update track menu button text (single line, sanitized - match regular mode for pre-order pages)
                artist = result.get('artist', '')
                track = result.get('track', '')
                track_number = result.get('trackNumber', '')
                track_clean = _sanitize_track_button_text(track)
                album_fallback = _normalize_album_display_text((result.get('album') or '').strip())
                # Format: 01. Track Name (zero-padded); fallback to album or "Track" when track is time junk / multi-line
                if track_number and track_clean:
                    try:
                        track_num = int(track_number)
                        formatted_number = f"{track_num:02d}"
                        display_text = f"{formatted_number}. {track_clean}"
                    except (ValueError, TypeError):
                        display_text = f"{track_number}. {track_clean}"
                elif track_clean:
                    display_text = track_clean
                elif album_fallback:
                    display_text = album_fallback
                else:
                    display_text = "Track"
                if self.track_menu_btn.text() != display_text:
                    self.track_menu_btn.setText(display_text)
                    self._update_button_tooltip(self.track_menu_btn, display_text)
                    track_text_changed = True
                
                # Extract and store track info for info icon display
                track_info_text = result.get('trackInfo')  # Extract track info
                self._current_track_info = track_info_text if track_info_text else None
                new_track_title = track_clean or (track or "").strip() or None
                self._current_track_title = new_track_title
            
            # Extract and store album info for info icon display (defer during prefetch handoff)
            if not album_handoff:
                album_info_text = result.get('albumInfo')  # Extract album info
                self._current_album_info = album_info_text if album_info_text else None
                sync_album_header_from_playback_result(self, result)
            self._current_supported_by_html = result.get('supportedByHtml') if result.get('supportedByHtml') else None
            # If Album Info popup is open, refresh its content so it shows the new album (e.g. on URL change); keep open with placeholder if no album info
            if getattr(self, '_album_artist_support_popup', None) and self._album_artist_support_popup.isVisible():
                popup = self._album_artist_support_popup
                player_sb = getattr(self, '_current_supported_by_html', None)
                if self._current_album_info and str(self._current_album_info).strip():
                    formatted_info, link_map = TrackInfoPopup._extract_links_and_format_info(self._current_album_info)
                else:
                    formatted_info, link_map = "", {}
                def _apply_support_tab(sb_html):
                    h = sb_html if sb_html is not None else player_sb
                    try:
                        if popup and popup.isVisible():
                            if formatted_info and str(formatted_info).strip():
                                popup.update_content(formatted_info, link_map, "Album Info", supported_by_html=h)
                            else:
                                popup.update_content("", {}, "Album Info", supported_by_html=h)
                    except RuntimeError:
                        pass
                win = getattr(self, "parent_window", None)
                if win and getattr(win, "fetch_supported_by_html_from_fan_runner_then", None):
                    url = (win.web_view.url().toString() or "") if getattr(win, "web_view", None) and win.web_view and win.web_view.url() else ""
                    cached = win.get_fan_account_menu_cached_state(url) if url and getattr(win, "get_fan_account_menu_cached_state", None) else None
                    purchased = bool(cached and cached.get("purchased"))
                    if not purchased and getattr(win, "_is_url_in_purchased_set", None) and url:
                        purchased = bool(win._is_url_in_purchased_set(url))
                    if purchased:
                        win.fetch_supported_by_html_from_fan_runner_then(_apply_support_tab)
                        return
                _apply_support_tab(player_sb)
            # Repaint album/track menu buttons so in-button info icons show/hide when info availability changes
            if hasattr(self, 'album_menu_btn') and self.album_menu_btn:
                self.album_menu_btn.update()
            if hasattr(self, 'track_menu_btn') and self.track_menu_btn:
                self.track_menu_btn.update()
            
            # Update album menu button text (full text, no truncation - will expand with button)
            # Normalize and strip PRE-ORDER like regular mode (pre-order pages can return blank or raw labels)
            if _playback_poll_nav_button_metadata_update_allowed(win, result):
                def _norm_display(s):
                    return re.sub(r'\s+', ' ', (s or '').strip()).strip()
                album = _norm_display(result.get('album', ''))
                artist = _norm_display(result.get('artist', ''))
                if album and artist:
                    # Use "Album by Artist" format and strip PRE-ORDER (match regular mode)
                    display_text = _normalize_album_display_text(f"{album} by {artist}")
                    if not display_text:
                        # Normalization stripped everything (e.g. pre-order label only) - use fallback
                        if self.album_menu_btn.text() != "Album":
                            self.album_menu_btn.setText("Album")
                            self._update_button_tooltip(self.album_menu_btn, "Album")
                            album_text_changed = True
                        self._current_album_name = None
                    else:
                        if self.album_menu_btn.text() != display_text:
                            self.album_menu_btn.setText(display_text)
                            self._update_button_tooltip(self.album_menu_btn, display_text)
                            album_text_changed = True
                        self._current_album_name = album  # Store for highlighting
                        # Save this metadata to the playlist for the current URL
                        if self.parent_window and self.parent_window.web_view:
                            current_url = self.parent_window.web_view.url().toString()
                            if current_url and current_url != 'about:blank':
                                # Get playlist manager and save metadata
                                pm = getattr(self.parent_window, "playlist_manager", None)
                                if pm and pm.has_url(current_url):
                                    pm.update_url_metadata(current_url, display_text)
                else:
                    if not _playback_poll_should_defer_album_nav_fallback(self, win):
                        if self.album_menu_btn.text() != "Album":
                            self.album_menu_btn.setText("Album")
                            self._update_button_tooltip(self.album_menu_btn, "Album")
                            album_text_changed = True
                        self._current_album_name = None
            
            icon_layout_changed = (
                old_track_info != self._current_track_info
                or (
                    not album_handoff
                    and getattr(self, '_prev_album_info', None) != self._current_album_info
                )
            )
            if icon_layout_changed:
                self._prev_album_info = self._current_album_info
            if track_text_changed or album_text_changed or icon_layout_changed:
                self._apply_nano_nav_button_widths_immediate()
                self._schedule_nano_nav_button_layout(needs_width=False)
            
            # Store current track number for highlighting and persistence
            if suppress_autoplay_track_ui and win:
                lock = getattr(win, "_autoplay_notify_target_track", None)
                if lock is not None:
                    try:
                        self._current_track_number = int(lock)
                    except (TypeError, ValueError):
                        pass
            if not suppress_autoplay_track_ui:
                track_number = result.get('trackNumber', '')
                if track_number:
                    try:
                        new_track_num = int(track_number)
                        track_changed = (self._current_track_number != new_track_num)
                        should_update_track_number = True
                        if self.parent_window:
                            is_startup = getattr(self.parent_window, '_is_startup_load', False)
                            autoplay_on_startup = getattr(self.parent_window, 'autoplay_on_startup', False)
                            saved_track = self.parent_window.settings.get("last_played_track_number")
                            if is_startup and autoplay_on_startup and saved_track is not None:
                                try:
                                    saved_track_int = int(saved_track)
                                    if new_track_num != saved_track_int:
                                        should_update_track_number = False
                                        logger.debug(
                                            f"Nano player: Skipping track number update during startup "
                                            f"(detected {new_track_num}, saved {saved_track_int})"
                                        )
                                except (ValueError, TypeError):
                                    pass
                        if should_update_track_number:
                            self._current_track_number = new_track_num
                            if self.parent_window:
                                self.parent_window._current_track_number = self._current_track_number
                                if track_changed:
                                    self.parent_window.save_settings()
                    except (ValueError, TypeError):
                        self._current_track_number = None
                        if self.parent_window:
                            self.parent_window._current_track_number = None
                else:
                    self._current_track_number = None
                    if self.parent_window:
                        self.parent_window._current_track_number = None
            
            # Update buffering state for play button animation
            is_buffering = bool(result.get('isBuffering', False))
            is_playing = bool(result.get('isPlaying', False))
            self._last_poll_is_buffering = is_buffering
            self._set_progress_effect_is_playing(is_playing)
            # Clear autoplay-pending flag when playback has started so spinner doesn't stay stuck
            win = getattr(self, 'parent_window', None)
            if win and is_playing and not is_buffering and getattr(win, '_autoplay_pending_play_button_loading', False):
                streak = int(getattr(win, "_autoplay_playback_stable_streak", 0)) + 1
                win._autoplay_playback_stable_streak = streak
                if streak >= 2:
                    win._autoplay_playback_stable_streak = 0
                    win._set_play_button_autoplay_pending(False)
            elif win is not None:
                win._autoplay_playback_stable_streak = 0
            # Cancel progress-100 fallback (reload + 7s force_hide) when playback started so we don't interrupt
            if win and is_playing and getattr(win, '_progress100_fallback_this_load', False):
                win._progress100_playback_started = True
                if getattr(win, '_progress100_force_hide_timer', None) and win._progress100_force_hide_timer.isActive():
                    win._progress100_force_hide_timer.stop()
            self._update_buffering_state(is_buffering)
            
            # Update cover art
            self._update_cover_art()
            
            # Update highlighting in menus if they're open (do not scroll - avoids fighting user scroll)
            if hasattr(self, '_track_list') and self._track_list and self._track_list.count() > 0:
                self._highlight_current_track(scroll_to_item=False)
            if hasattr(self, '_album_list') and self._album_list and self._album_list.count() > 0:
                self._highlight_current_album(scroll_to_item=False)
            # Update nano and image viewer playlist sidebars track highlighting (tracks tab)
            if hasattr(self, 'parent_window') and self.parent_window:
                for sidebar_attr in ('nano_playlist_sidebar', 'image_viewer_playlist_sidebar'):
                    sidebar = getattr(self.parent_window, sidebar_attr, None) if hasattr(self.parent_window, sidebar_attr) else None
                    if sidebar and getattr(sidebar, 'active_tab', None) == 'tracks':
                        if hasattr(sidebar, '_highlight_playlist_tracklist'):
                            sidebar._highlight_playlist_tracklist()
            
            # Update time display (elapsed left, remaining/total right - matches regular mode)
            current_time = result.get('currentTime', 0)
            duration = result.get('duration', 0)
            if duration > 0:
                current_mins = int(current_time // 60)
                current_secs = int(current_time % 60)
                current_str = f"{current_mins:02d}:{current_secs:02d}"
                if hasattr(self, 'time_elapsed_label') and self.time_elapsed_label:
                    self.time_elapsed_label.setText(current_str)
                if hasattr(self, 'time_remaining_label') and self.time_remaining_label:
                    if self.time_display_mode == 0:
                        total_mins = int(duration // 60)
                        total_secs = int(duration % 60)
                        self.time_remaining_label.setText(f"{total_mins:02d}:{total_secs:02d}")
                    else:
                        remaining = duration - current_time
                        remaining_mins = int(remaining // 60)
                        remaining_secs = int(remaining % 60)
                        self.time_remaining_label.setText(f"-{remaining_mins:02d}:{remaining_secs:02d}")
            else:
                if hasattr(self, 'time_elapsed_label') and self.time_elapsed_label:
                    self.time_elapsed_label.setText("00:00")
                if hasattr(self, 'time_remaining_label') and self.time_remaining_label:
                    self.time_remaining_label.setText("00:00")
            
            # Update progress bar (only if not dragging)
            if not self._progress_dragging and duration > 0:
                progress_value = int((current_time / duration) * 1000)
                self.progress_bar.setValue(progress_value)
            
            # Update play/pause button icon (use theme icon_default like regular mode)
            is_playing = result.get('isPlaying', False)
            icon_color = "#e0e0e0"
            if self.parent_window and hasattr(self.parent_window, "get_palette"):
                p = self.parent_window.get_palette()
                if p:
                    icon_color = p.get("icon_default", "#e0e0e0")
            set_play_pause_button_playing_state(self.play_pause_btn, is_playing, icon_color)
            
            # Sync shuffle and repeat button states
            self._sync_shuffle_repeat_buttons()
            
            # Sliver breathing: run only while music is playing
            if hasattr(self, '_autohide_sliver') and self._autohide_sliver:
                self._autohide_sliver.set_playback_playing(is_playing)
                # Stop loading glimmer when playback starts on the loaded page (not stale isPlaying during navigation)
                if is_playing and not getattr(win, "is_loading", False) and self._autohide_sliver._loading:
                    self._autohide_sliver.set_loading(False)
                    # Event flash when playback starts (e.g. autoplay) – same as manual play
                    if not getattr(self, '_sliver_was_playing', False):
                        self._autohide_sliver.trigger_event_flash(1.0)
                self._sliver_was_playing = is_playing
        
        pw = getattr(self, "parent_window", None)
        if pw is not None and hasattr(pw, "_record_webengine_poll_dispatch"):
            pw._record_webengine_poll_dispatch("nano_ui_poll")
        nb = self.parent_window._nb() if hasattr(self.parent_window, "_nb") else None
        if nb is not None:
            on_info_received(nb.playback_info())
            return
        self.parent_window.web_view.page().runJavaScript(js_code, on_info_received)
    
    def _sync_shuffle_repeat_buttons(self):
        """Sync shuffle and repeat button states from centralized PlayerWindow state (with defensive checks). Uses theme palette: icon_default when inactive, accent when active (same as regular mode)."""
        try:
            icon_inactive = "#a0a0a0"
            icon_active = "#4a90e2"
            if self.parent_window and hasattr(self.parent_window, "get_palette"):
                p = self.parent_window.get_palette()
                if p:
                    icon_inactive = p.get("icon_default", "#e0e0e0")
                    icon_active = p.get("accent", "#4a90e2")
            if not (self.parent_window and hasattr(self.parent_window, 'shuffle_mode') and hasattr(self.parent_window, 'repeat_mode')):
                return
            shuffle_mode = getattr(self.parent_window, 'shuffle_mode', 0)
            repeat_mode = getattr(self.parent_window, 'repeat_mode', 0)
            if hasattr(self, 'shuffle_btn') and self.shuffle_btn:
                apply_shuffle_button_state(self.shuffle_btn, shuffle_mode, icon_active, icon_inactive, repeat_mode=repeat_mode)
            if hasattr(self, 'repeat_btn') and self.repeat_btn:
                apply_repeat_button_state(self.repeat_btn, repeat_mode, icon_active, icon_inactive)
                self._update_repeat_overlay_nano(repeat_mode)
            if hasattr(self.parent_window, '_detached_repeat_btn') and self.parent_window._detached_repeat_btn:
                apply_repeat_button_state(
                    self.parent_window._detached_repeat_btn,
                    repeat_mode,
                    icon_active,
                    icon_inactive,
                )
                if hasattr(self.parent_window, '_update_detached_repeat_overlay'):
                    QTimer.singleShot(0, lambda: self.parent_window._update_detached_repeat_overlay(repeat_mode))
            if (hasattr(self.parent_window, '_detached_shuffle_btn') and self.parent_window._detached_shuffle_btn
                    and hasattr(self.parent_window, 'playlist_sidebar') and self.parent_window.playlist_sidebar):
                apply_shuffle_button_state(
                    self.parent_window._detached_shuffle_btn,
                    shuffle_mode,
                    icon_active,
                    icon_inactive,
                    repeat_mode=repeat_mode,
                )
        except (AttributeError, RuntimeError) as e:
            # Playlist sidebar might be destroyed or in invalid state - ignore sync errors
            logger.debug(f"Nano player sync error (non-critical): {e}")
            pass
    
    def _sync_nano_playlist_button(self):
        """Sync nano playlist button checked state + icon color based on nano playlist visibility."""
        try:
            if not hasattr(self, 'nano_playlist_btn') or not self.nano_playlist_btn:
                return
            is_visible = False
            if (self.parent_window and
                hasattr(self.parent_window, 'nano_detached_playlist_window') and
                self.parent_window.nano_detached_playlist_window):
                try:
                    is_visible = self.parent_window.nano_detached_playlist_window.isVisible()
                except Exception:
                    is_visible = False

            self.nano_playlist_btn.blockSignals(True)
            self.nano_playlist_btn.setChecked(bool(is_visible))
            self.nano_playlist_btn.blockSignals(False)

            # Swap icon color when active (use theme: icon_default when off, accent when on)
            if HAS_QT_AWESOME:
                try:
                    icon_off = getattr(self, '_nano_playlist_icon_off', None)
                    icon_on = getattr(self, '_nano_playlist_icon_on', None)
                    if is_visible and icon_on and not icon_on.isNull():
                        self.nano_playlist_btn.setIcon(icon_on)
                    elif icon_off and not icon_off.isNull():
                        self.nano_playlist_btn.setIcon(icon_off)
                except Exception:
                    pass
        except Exception:
            pass
    
    def _update_repeat_overlay_nano(self, repeat_mode):
        """Update overlay on nano player repeat button based on mode:
        - Mode 2 (Track): "1" overlay (white)
        - Other modes: no overlay
        """
        if not hasattr(self, 'repeat_btn') or not self.repeat_btn:
            return
        
        # Remove existing overlay if it exists
        if hasattr(self, '_repeat_overlay_label_nano') and self._repeat_overlay_label_nano is not None:
            try:
                self._repeat_overlay_label_nano.deleteLater()
            except (AttributeError, RuntimeError):
                pass  # Label might already be deleted
            self._repeat_overlay_label_nano = None
        
        # Show overlay only for mode 1 (Repeat Track - "1")
        if repeat_mode == 1:
            # Create overlay label
            from PySide6.QtWidgets import QLabel
            from PySide6.QtCore import Qt
            
            # Set overlay text to "1" for mode 2 (track)
            overlay_text = "1"
            
            # Theme-aware overlay color: contrast with theme bg (white on dark, dark on light)
            try:
                p = self.parent_window.get_palette() if self.parent_window else None
                bg_main = (p or {}).get("bg_main", "#2b2b2b")
                if hasattr(bg_main, "name"):
                    bg_main = bg_main.name()
                overlay_color = "#ffffff" if _hex_luminance(str(bg_main)) < 0.5 else "#1a1a1e"
            except Exception:
                overlay_color = "#ffffff"
            
            # Create overlay as child of button's parent widget to ensure it's on top
            # Get the button's parent widget (the container)
            button_parent = self.repeat_btn.parent()
            if button_parent:
                self._repeat_overlay_label_nano = QLabel(overlay_text, button_parent)
            else:
                # Fallback to button itself if no parent
                self._repeat_overlay_label_nano = QLabel(overlay_text, self.repeat_btn)
            
            self._repeat_overlay_label_nano.setAlignment(Qt.AlignmentFlag.AlignCenter)
            # Make overlay transparent to mouse events so clicks pass through to button
            self._repeat_overlay_label_nano.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
            self._repeat_overlay_label_nano.setStyleSheet(f"""
                QLabel {{
                    background-color: transparent;
                    color: {overlay_color};
                    font-weight: bold;
                    font-size: 11px;
                    border: none;
                }}
            """)
            # Position will be updated when button is shown/resized
            # Use a method to update position
            def update_overlay_position():
                if hasattr(self, '_repeat_overlay_label_nano') and self._repeat_overlay_label_nano and self.repeat_btn:
                    try:
                        # Get button position relative to its parent widget
                        btn_pos = self.repeat_btn.pos()
                        btn_size = self.repeat_btn.size()
                        overlay_size = 12  # Smaller overlay to ensure it stays within button bounds
                        # Calculate position relative to button's parent, centered on button
                        x = btn_pos.x() + (btn_size.width() - overlay_size) // 2
                        y = btn_pos.y() + (btn_size.height() - overlay_size) // 2
                        # Ensure overlay stays within button bounds
                        x = max(btn_pos.x(), min(x, btn_pos.x() + btn_size.width() - overlay_size))
                        y = max(btn_pos.y(), min(y, btn_pos.y() + btn_size.height() - overlay_size))
                        self._repeat_overlay_label_nano.setGeometry(x, y, overlay_size, overlay_size)
                        self._repeat_overlay_label_nano.show()
                        self._repeat_overlay_label_nano.raise_()
                    except (RuntimeError, AttributeError):
                        pass  # Button or overlay might have been deleted
            
            # Update position immediately and after layout settle (coalesced to avoid extra timers)
            QTimer.singleShot(0, update_overlay_position)
            QTimer.singleShot(200, update_overlay_position)
        else:
            # Ensure overlay is removed for other modes
            if hasattr(self, '_repeat_overlay_label_nano') and self._repeat_overlay_label_nano:
                self._repeat_overlay_label_nano.hide()
        
    def _save_nano_position(self):
        """Save nano player position and size to settings."""
        if not self.parent_window:
            return
        
        try:
            # Save position
            pos = self.pos()
            self.parent_window.settings['nano_player_position'] = [pos.x(), pos.y()]
            
            # Save size
            size = self.size()
            self.parent_window.settings['nano_player_size'] = f"{size.width()}x{size.height()}"
            
            # Save autohide settings
            self.parent_window.settings['nano_autohide_when_docked'] = self.nano_autohide_when_docked
            self.parent_window.settings['nano_autohide_sensitivity'] = self.nano_autohide_sensitivity
            self.parent_window.settings['nano_autohide_transition'] = getattr(
                self, "nano_autohide_transition", "fade"
            )
            
            self.parent_window.save_settings()
        except Exception as e:
            logger.debug(f"Error saving nano player position: {e}")
    
    def moveEvent(self, event):
        """Handle window move event - save position when moved."""
        super().moveEvent(event)
        # Save position when window is moved (debounced to avoid too many saves)
        if not hasattr(self, '_position_save_timer'):
            self._position_save_timer = QTimer(self)
            self._position_save_timer.setSingleShot(True)
            self._position_save_timer.timeout.connect(self._save_nano_position)
        
        # Debounce saves - only save after 500ms of no movement
        self._position_save_timer.stop()
        self._position_save_timer.start(500)
    
    def hideEvent(self, event):
        """Handle window hide event - sync autohide hover/sliver (e.g. hide full-width sliver when leaving nano), save position."""
        super().hideEvent(event)
        for attr in (
            '_nano_show_timer_0',
            '_nano_show_timer_50',
            '_nano_show_timer_100',
            '_nano_show_timer_200',
            '_nano_show_timer_500',
            '_nano_resize_batch_timer',
            '_dock_check_timer',
            '_nano_metadata_defer_timer',
        ):
            t = getattr(self, attr, None)
            if t is not None and isinstance(t, QTimer):
                try:
                    t.stop()
                except Exception:
                    pass
        self._update_autohide_hover_area()

        # Save position when hidden (e.g., when switching back to main interface)
        self._save_nano_position()
    
    def closeEvent(self, event):
        """Handle window close - save nano state (position, playlist geometry), then close entire app."""
        # Stop all nano timers to avoid QEventDispatcherWin32 handle exhaustion and orphaned timers
        for attr in (
            '_autohide_timer',
            '_autohide_hide_timer',
            '_autohide_enable_initial_timer',
            '_autohide_hover_defer_timer',
            '_autohide_cooldown_timer',
            '_dock_check_timer',
            '_nano_resize_batch_timer',
            '_nano_show_timer_0',
            '_nano_show_timer_50',
            '_nano_show_timer_100',
            '_nano_show_timer_200',
            '_nano_show_timer_500',
            '_nano_metadata_defer_timer',
            'update_timer',
            '_position_save_timer',
        ):
            t = getattr(self, attr, None)
            if t is not None and isinstance(t, QTimer):
                try:
                    t.stop()
                except Exception:
                    pass
        # Clean up sliver and its timer first (releases timer handle before window)
        if hasattr(self, '_autohide_sliver') and self._autohide_sliver:
            try:
                self._autohide_sliver._glow_anim_timer.stop()
            except Exception:
                pass
            self._autohide_sliver.hide_sliver(immediate=True)
            self._autohide_sliver.deleteLater()
            self._autohide_sliver = None
        # Clean up hover area
        if hasattr(self, '_autohide_hover_area') and self._autohide_hover_area:
            self._autohide_hover_area.hide()
            self._autohide_hover_area.deleteLater()
            self._autohide_hover_area = None
        
        # Save nano state before closing so main window's closeEvent restores correctly on next launch
        self._save_nano_position()
        if self.parent_window and hasattr(self.parent_window, '_save_nano_playlist_geometry'):
            try:
                self.parent_window._save_nano_playlist_geometry()
            except Exception:
                pass
        
        # Close entire app (same as close on main window)
        if self.parent_window:
            self.parent_window.close()
        # QDialog.closeEvent() calls reject() while visible, which would show the Esc quit-confirm again.
        # Chrome X is intentional; accept the close like QWidget without going through reject().
        QWidget.closeEvent(self, event)


