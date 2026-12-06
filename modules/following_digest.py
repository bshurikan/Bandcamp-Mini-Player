"""Following Digest — visual “what’s new” popup for artists/labels you follow.

Modeless themed dialog: cover + title/artist rows with Preview / Add / Add + Play / Wishlist,
plus Refresh, Open Dig Playlist, and Show on Startup. Reuses ``modules.native.feed``
(same source as New from Following).
"""

from __future__ import annotations

import hashlib
import logging
import threading
import time
import urllib.request
from datetime import datetime
from pathlib import Path
from typing import Callable, Optional

from PySide6.QtCore import (
    Qt,
    QAbstractAnimation,
    QEvent,
    QEasingCurve,
    QPoint,
    QPropertyAnimation,
    QRect,
    QSize,
    QThread,
    Signal,
    QTimer,
    QUrl,
    Property,
)
from PySide6.QtGui import (
    QBrush,
    QColor,
    QConicalGradient,
    QDesktopServices,
    QPainter,
    QPen,
    QPixmap,
)
from PySide6.QtWidgets import (
    QDialog,
    QVBoxLayout,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QScrollArea,
    QWidget,
    QSizePolicy,
    QFrame,
    QApplication,
    QCheckBox,
    QListWidget,
    QListWidgetItem,
)

from modules.bandcamp_http import bandcamp_urlopen
from modules.dialog_theme import (
    resolve_palette,
    themed_logout_dialog_stylesheet,
    copy_stays_on_top_from_reference,
    show_themed_small_ok_dialog,
    wire_dialog_pushbutton_keyboard_focus,
)
from modules.keyboard_focus import KeyboardFocusApplication
from modules.utils import _darken_hex, _hex_luminance
from modules.icons import get_icon, HAS_QT_AWESOME
from modules.native.feed import (
    DIGEST_CACHE_TTL_SEC,
    DIGEST_DEFAULT_LIMIT,
    DIGEST_OPEN_CACHE_TTL_SEC,
    FeedFetchError,
    FeedRelease,
    FOLLOWING_FEED_DEFAULT_STEM,
    FOLLOWING_FEED_TAB,
    collect_following_feed_releases,
    digest_release_kind_label,
    load_digest_cache,
    load_digest_cache_fan_id,
    load_digest_wishlist_map,
    merge_digest_releases,
    resolve_fan_id,
    save_digest_cache,
    update_digest_wishlist_map,
)

logger = logging.getLogger(__name__)

_COVER_PX = 96
# Match playlist Albums-tab nested mini track rows (compact well under the release).
_DIGEST_MINI_TRACK_ROW_H = 20
_DIGEST_MINI_TRACK_WELL_PAD = 6
_DIGEST_MINI_TRACK_LOADING_ROW_H = 24
_DIGEST_MINI_TRACK_SPINNER_PX = 14


class _DigestBusyButton(QPushButton):
    """Digest action button with a circulating accent-gradient border while busy.

    Starts on mouse-down (``pressed``) so feedback is on screen before Preview load work.
    """

    def __init__(self, text: str = "", parent=None, *, accent_hex: str = "#4a90e2"):
        super().__init__(text, parent)
        self._busy = False
        self._accent_hex = accent_hex or "#4a90e2"
        self._rotation_angle = 0.0
        self._pulse_opacity = 1.0
        self._busy_committed = False

        self._rotation_animation = QPropertyAnimation(self, b"rotation_angle")
        self._rotation_animation.setDuration(1400)
        self._rotation_animation.setStartValue(360.0)
        self._rotation_animation.setEndValue(0.0)
        self._rotation_animation.setLoopCount(-1)
        self._rotation_animation.setEasingCurve(QEasingCurve.Type.Linear)

        self._pulse_animation = QPropertyAnimation(self, b"pulse_opacity")
        self._pulse_animation.setDuration(1100)
        self._pulse_animation.setStartValue(0.75)
        self._pulse_animation.setEndValue(1.0)
        self._pulse_animation.setLoopCount(1)
        self._pulse_animation.setEasingCurve(QEasingCurve.Type.InOutSine)

        self._pulse_animation_reverse = QPropertyAnimation(self, b"pulse_opacity")
        self._pulse_animation_reverse.setDuration(1100)
        self._pulse_animation_reverse.setStartValue(1.0)
        self._pulse_animation_reverse.setEndValue(0.75)
        self._pulse_animation_reverse.setLoopCount(1)
        self._pulse_animation_reverse.setEasingCurve(QEasingCurve.Type.InOutSine)

        self._pulse_animation.finished.connect(self._pulse_animation_reverse.start)
        self._pulse_animation_reverse.finished.connect(self._pulse_animation.start)
        self._rotation_animation.valueChanged.connect(self.update)
        self._pulse_animation.valueChanged.connect(self.update)
        self._pulse_animation_reverse.valueChanged.connect(self.update)

        # Instant feedback — before click handler / load work runs.
        self.pressed.connect(self._on_pressed_prime_busy)

    def get_rotation_angle(self) -> float:
        return self._rotation_angle

    def set_rotation_angle(self, value: float) -> None:
        self._rotation_angle = float(value)
        self.update()

    def get_pulse_opacity(self) -> float:
        return self._pulse_opacity

    def set_pulse_opacity(self, value: float) -> None:
        self._pulse_opacity = float(value)
        self.update()

    rotation_angle = Property(float, get_rotation_angle, set_rotation_angle)
    pulse_opacity = Property(float, get_pulse_opacity, set_pulse_opacity)

    def set_accent_hex(self, accent_hex: str) -> None:
        if accent_hex and isinstance(accent_hex, str):
            h = accent_hex.strip().lstrip("#")[:6]
            if len(h) == 6:
                self._accent_hex = "#" + h
                self.update()

    def _on_pressed_prime_busy(self) -> None:
        self.set_busy(True, commit=False)
        try:
            # Sync paint so the border is visible before any deferred Preview work.
            self.repaint()
        except Exception:
            pass

    def set_busy(self, busy: bool, *, commit: bool = True) -> None:
        busy = bool(busy)
        if commit:
            self._busy_committed = busy
        if busy == self._busy:
            if busy and commit:
                self._busy_committed = True
            return
        self._busy = busy
        running = QAbstractAnimation.State.Running
        if busy:
            if self._rotation_animation.state() != running:
                self._rotation_animation.start()
            if (
                self._pulse_animation.state() != running
                and self._pulse_animation_reverse.state() != running
            ):
                self._pulse_animation.start()
        else:
            self._busy_committed = False
            self._rotation_animation.stop()
            self._pulse_animation.stop()
            self._pulse_animation_reverse.stop()
            self._pulse_opacity = 1.0
        self.update()

    def mouseReleaseEvent(self, event) -> None:
        super().mouseReleaseEvent(event)
        # Pressed-then-dragged-off: cancel the primed border unless dialog committed it.
        try:
            if not self._busy_committed and not self.rect().contains(event.position().toPoint()):
                self.set_busy(False, commit=False)
        except Exception:
            pass

    def paintEvent(self, event) -> None:
        super().paintEvent(event)
        if not self._busy:
            return
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        rect = self.rect().adjusted(1, 1, -2, -2)
        if rect.width() < 4 or rect.height() < 4:
            painter.end()
            return
        try:
            r = int(self._accent_hex[1:3], 16)
            g = int(self._accent_hex[3:5], 16)
            b = int(self._accent_hex[5:7], 16)
        except (ValueError, IndexError, TypeError):
            r, g, b = 74, 144, 226
        op = max(0.35, min(1.0, float(self._pulse_opacity)))
        bright = QColor(r, g, b, int(255 * op))
        mid = QColor(r, g, b, int(255 * op * 0.45))
        dim = QColor(r, g, b, int(40 * op))
        cx = rect.center().x()
        cy = rect.center().y()
        grad = QConicalGradient(float(cx), float(cy), float(self._rotation_angle))
        # Bright head → trail → soft gap so it reads as circulating around the border.
        grad.setColorAt(0.0, bright)
        grad.setColorAt(0.22, mid)
        grad.setColorAt(0.55, dim)
        grad.setColorAt(0.78, QColor(r, g, b, 0))
        grad.setColorAt(1.0, bright)
        pen = QPen(QBrush(grad), 2.0)
        pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
        pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        painter.setPen(pen)
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawRoundedRect(rect, 3.0, 3.0)
        painter.end()


class _DigestTrackList(QListWidget):
    """Mini track well that never scrolls itself — wheel always drives the digest page."""

    def wheelEvent(self, event) -> None:
        w = self.parentWidget()
        while w is not None:
            if isinstance(w, QScrollArea):
                # Forward to the page viewport so the expanded well doesn't eat the scroll.
                QApplication.sendEvent(w.viewport(), event)
                return
            w = w.parentWidget()
        event.ignore()


def _format_as_of(ts: float) -> str:
    """Local 'As of Wed Nov 25, 5:32 PM' (no leading zero on the hour)."""
    try:
        dt = datetime.fromtimestamp(float(ts))
    except (TypeError, ValueError, OSError):
        return ""
    hour = dt.strftime("%I").lstrip("0") or "12"
    return f"{dt.strftime('%a %b')} {dt.day}, {hour}:{dt.strftime('%M %p')}"


def _app_root_from_window(win) -> Path:
    try:
        sf = getattr(win, "settings_file", None)
        if sf:
            return Path(sf).resolve().parent
    except Exception:
        pass
    return Path(__file__).resolve().parent.parent


def _cookie_header_from_window(win) -> Optional[str]:
    try:
        native = win._native_fan() if win is not None and hasattr(win, "_native_fan") else None
        if native is not None:
            header = native.session.cookie_header()
            if header:
                return header
    except Exception:
        pass
    return None


class _DigestFetchWorker(QThread):
    progress = Signal(str)
    page_ready = Signal(object)  # cumulative NEW releases so far (list[FeedRelease])
    finished_ok = Signal(object, str)  # list[FeedRelease], stop_reason
    failed = Signal(str)

    def __init__(
        self,
        cookie_header: str,
        fan_id: Optional[int],
        limit: int,
        parent=None,
        *,
        stop_at_norm_urls: Optional[set] = None,
    ):
        super().__init__(parent)
        self._header = cookie_header
        self._fan_id = fan_id
        self._limit = limit
        self._stop_at = {u for u in (stop_at_norm_urls or set()) if u}
        self._cancel = threading.Event()

    def request_cancel(self) -> None:
        self._cancel.set()

    def run(self) -> None:
        try:
            releases, reason = collect_following_feed_releases(
                self._header,
                fan_id=self._fan_id,
                max_releases=self._limit,
                max_pages=6,
                stop_at_norm_urls=self._stop_at or None,
                should_cancel=self._cancel.is_set,
                progress=lambda m: self.progress.emit(m),
                on_page=lambda partial: self.page_ready.emit(list(partial or [])),
            )
            self.finished_ok.emit(list(releases or []), str(reason or "ok"))
        except FeedFetchError as e:
            self.failed.emit(str(e))
        except Exception as e:
            logger.exception("Following digest fetch failed")
            self.failed.emit(str(e))


class _CoverLabel(QLabel):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setFixedSize(_COVER_PX, _COVER_PX)
        self.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.setStyleSheet(
            f"QLabel {{ background-color: rgba(0,0,0,0.25); border-radius: 4px; }}"
        )


def _digest_heart_icon(wishlisted: bool, color: str):
    """Outline heart when not wishlisted; solid when wishlisted (same idea as the fan button)."""
    if not HAS_QT_AWESOME:
        return None
    if wishlisted:
        return get_icon("heart", color=color) or get_icon("fa5s.heart", color=color)
    return (
        get_icon("fa5r.heart", color=color)
        or get_icon("fa5.heart", color=color)
        or get_icon("mdi.heart-outline", color=color)
        or get_icon("heart", color=color)
    )


def _digest_wishlist_url_key(url: str) -> str:
    return (url or "").strip().split("#")[0].split("?")[0].rstrip("/").lower()


def _digest_wishlist_map(win) -> dict:
    """Session map of Digest wishlist overrides (shared across dialog reloads)."""
    if win is None:
        return {}
    m = getattr(win, "_digest_wishlist_by_url", None)
    if not isinstance(m, dict):
        m = {}
        try:
            win._digest_wishlist_by_url = m
        except Exception:
            pass
    return m


def _ensure_digest_wishlist_map_loaded(win) -> dict:
    """Hydrate session map once from the digest cache file."""
    m = _digest_wishlist_map(win)
    if win is None:
        return m
    if getattr(win, "_digest_wishlist_map_loaded", False):
        return m
    try:
        app_root = _app_root_from_window(win)
        disk = load_digest_wishlist_map(app_root)
        if disk:
            m.update(disk)
    except Exception:
        logger.debug("digest wishlist map load failed", exc_info=True)
    try:
        win._digest_wishlist_map_loaded = True
    except Exception:
        pass
    return m


def _remember_digest_wishlist(win, url: str, wishlisted: bool) -> None:
    key = _digest_wishlist_url_key(url)
    if not key:
        return
    m = _digest_wishlist_map(win)
    m[key] = bool(wishlisted)
    try:
        app_root = _app_root_from_window(win)
        update_digest_wishlist_map(app_root, {key: bool(wishlisted)})
    except Exception:
        logger.debug("digest wishlist map save failed", exc_info=True)


def _wishlisted_hint_for_url(win, url: str) -> bool:
    """Best-effort known wishlist state without fetching (digest map / cache / native)."""
    if not url:
        return False
    key = _digest_wishlist_url_key(url)
    if key:
        local = _ensure_digest_wishlist_map_loaded(win)
        if key in local:
            return bool(local[key])
    if not win:
        return False
    try:
        if hasattr(win, "_native_fan_current_flag"):
            if bool(win._native_fan_current_flag(url, "wishlisted")):
                return True
    except Exception:
        pass
    try:
        if hasattr(win, "get_fan_account_menu_cached_state"):
            cached = win.get_fan_account_menu_cached_state(url)
            if isinstance(cached, dict) and cached.get("wishlisted"):
                return True
    except Exception:
        pass
    return False


class _DigestRow(QFrame):
    preview_clicked = Signal(str)
    add_clicked = Signal(str)
    add_play_clicked = Signal(str)
    wishlist_clicked = Signal(str)
    track_clicked = Signal(str, object)  # album_url, track_dict

    def __init__(self, release: FeedRelease, palette: dict, parent=None, *, wishlisted: bool = False):
        super().__init__(parent)
        self.release = release
        self._url = release.url
        self._wishlisted = bool(wishlisted)
        self._palette = dict(palette or {})
        self._icon_color = self._palette.get("text_primary", "#e0e0e0")
        self._tracks_cache: list[dict] = []
        self._tracks_fetch_gen = 0
        self._tracklist_loading_spinner = None
        self._preview_busy = False
        self._add_play_busy = False
        self._artist_lab = None
        self.setObjectName("digestRow")
        # Left column: cover + meta, then mini tracklist under them (stops at the buttons).
        # Right column: action buttons stay top-aligned beside the header only.
        root = QHBoxLayout(self)
        root.setContentsMargins(8, 8, 8, 8)
        root.setSpacing(10)

        main_col = QVBoxLayout()
        main_col.setContentsMargins(0, 0, 0, 0)
        main_col.setSpacing(6)

        header = QHBoxLayout()
        header.setContentsMargins(0, 0, 0, 0)
        header.setSpacing(10)

        self.cover = _CoverLabel(self)
        header.addWidget(self.cover, 0, Qt.AlignmentFlag.AlignTop)

        text_col = QVBoxLayout()
        text_col.setSpacing(2)
        title = release.title or "Untitled"
        artist = release.artist or ""
        self.title_lab = QLabel(title, self)
        self.title_lab.setWordWrap(True)
        text_col.addWidget(self.title_lab)
        if artist:
            self._artist_lab = QLabel(artist, self)
            text_col.addWidget(self._artist_lab)
        self.kind_lab = QLabel(digest_release_kind_label(release), self)
        text_col.addWidget(self.kind_lab)
        text_col.addStretch(1)
        header.addLayout(text_col, 1)
        main_col.addLayout(header, 0)

        self.track_list = _DigestTrackList(self)
        self.track_list.setObjectName("digestTrackList")
        self.track_list.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.track_list.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        # Mini well grows with the row — no inner scrollbar (digest page scroll handles overflow).
        self.track_list.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.track_list.setSelectionMode(QListWidget.SelectionMode.SingleSelection)
        self.track_list.setUniformItemSizes(True)
        self.track_list.setSpacing(0)
        self.track_list.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.track_list.setVisible(False)
        self.track_list.setFixedHeight(0)
        self.track_list.itemClicked.connect(self._on_track_item_clicked)
        main_col.addWidget(self.track_list, 0)
        root.addLayout(main_col, 1)

        # Single stacked column — left-aligned icon+label so the icon column lines up.
        btns = QVBoxLayout()
        btns.setContentsMargins(0, 0, 0, 0)
        btns.setSpacing(4)
        accent0 = self._palette.get("accent", "#4a90e2")
        # Busy buttons: circulating border starts on mouse-down (before load work).
        self.preview_btn = _DigestBusyButton("Preview", self, accent_hex=accent0)
        self.add_btn = QPushButton("Add", self)
        self.add_play_btn = _DigestBusyButton("Add + Play", self, accent_hex=accent0)
        self.wish_btn = QPushButton("Wishlist", self)
        self.preview_btn.setToolTip("Play without adding to the album list")
        self.add_btn.setToolTip("Add to the current album list")
        self.add_play_btn.setToolTip("Add to the album list and start playing")
        self.wish_btn.setToolTip("Toggle Bandcamp wishlist")
        self.preview_btn.clicked.connect(lambda: self.preview_clicked.emit(self._url))
        self.add_btn.clicked.connect(lambda: self.add_clicked.emit(self._url))
        self.add_play_btn.clicked.connect(lambda: self.add_play_clicked.emit(self._url))
        self.wish_btn.clicked.connect(lambda: self.wishlist_clicked.emit(self._url))
        action_btns = (self.preview_btn, self.add_btn, self.add_play_btn, self.wish_btn)
        btn_min_w = 0
        for b in action_btns:
            b.setIconSize(QSize(14, 14))
            b.setSizePolicy(QSizePolicy.Policy.MinimumExpanding, QSizePolicy.Policy.Fixed)
            b.setCursor(Qt.CursorShape.PointingHandCursor)
            try:
                btn_min_w = max(btn_min_w, int(b.sizeHint().width()))
            except Exception:
                pass
            btns.addWidget(b)
        # Equal width column so left-aligned icons form a clean vertical edge.
        btn_min_w = max(btn_min_w, 96)
        for b in action_btns:
            b.setMinimumWidth(btn_min_w)
        btns.addStretch(1)
        root.addLayout(btns, 0)
        root.setAlignment(btns, Qt.AlignmentFlag.AlignTop)
        self.apply_theme(self._palette)

    def _row_stylesheet(self, palette: dict) -> str:
        accent = palette.get("accent", "#4a90e2")
        text = palette.get("text_primary", "#e0e0e0")
        muted = palette.get("text_secondary", "#a0a0a0")
        border = palette.get("border", "#404040")
        well_bg = _darken_hex(palette.get("bg_main", "#2b2b2b"), 0.12)
        return f"""
            QFrame#digestRow {{
                background: transparent;
                border: none;
                border-bottom: 1px solid {border};
            }}
            QPushButton {{
                background: transparent;
                color: {text};
                border: 1px solid {border};
                border-radius: 3px;
                padding: 3px 8px 3px 6px;
                min-height: 20px;
                font-size: 11px;
                text-align: left;
            }}
            QPushButton:hover {{
                border-color: {accent};
                color: {accent};
            }}
            QListWidget#digestTrackList {{
                background-color: {well_bg};
                color: {text};
                border: 1px solid {border};
                border-left: 2px solid {accent};
                border-radius: 4px;
                outline: none;
                font-size: 10px;
                padding: 2px 4px 4px 4px;
            }}
            QListWidget#digestTrackList::item {{
                padding: 0px 6px;
                border: none;
                min-height: {_DIGEST_MINI_TRACK_ROW_H - 2}px;
                max-height: {_DIGEST_MINI_TRACK_ROW_H}px;
            }}
            QListWidget#digestTrackList::item:hover {{
                background-color: rgba(255, 255, 255, 0.06);
            }}
            QListWidget#digestTrackList::item:selected {{
                background-color: transparent;
                color: {accent};
            }}
            QListWidget#digestTrackList::item:disabled {{
                color: {muted};
            }}
            """

    def apply_theme(self, palette: dict) -> None:
        """Restyle this release row to match the live player palette."""
        self._palette = dict(palette or {})
        accent = self._palette.get("accent", "#4a90e2")
        text = self._palette.get("text_primary", "#e0e0e0")
        muted = self._palette.get("text_secondary", "#a0a0a0")
        self._icon_color = text
        try:
            self.setStyleSheet(self._row_stylesheet(self._palette))
            self.title_lab.setStyleSheet(
                f"color: {text}; font-size: 12px; font-weight: 600; border: none;"
            )
            if self._artist_lab is not None:
                self._artist_lab.setStyleSheet(f"color: {muted}; font-size: 11px; border: none;")
            self.kind_lab.setStyleSheet(f"color: {accent}; font-size: 10px; border: none;")
        except RuntimeError:
            return
        if HAS_QT_AWESOME:
            try:
                ic = get_icon("play", color=text)
                if ic:
                    self.preview_btn.setIcon(ic)
                ic = get_icon("plus", color=text)
                if ic:
                    self.add_btn.setIcon(ic)
                ic = get_icon("play", color=text) or get_icon("plus", color=text)
                if ic:
                    self.add_play_btn.setIcon(ic)
            except Exception:
                pass
        for btn in (self.preview_btn, self.add_play_btn):
            if isinstance(btn, _DigestBusyButton):
                try:
                    btn.set_accent_hex(accent)
                except Exception:
                    pass
        self._apply_wishlist_icon()
        try:
            if self.track_list.isVisible():
                # Re-tint current / muted track rows for the new accent.
                now = None
                for i in range(self.track_list.count()):
                    it = self.track_list.item(i)
                    if it is not None and it.isSelected():
                        td = it.data(Qt.ItemDataRole.UserRole)
                        if isinstance(td, dict):
                            try:
                                now = int(td.get("dataNum") or (int(td.get("index", 0)) + 1))
                            except (TypeError, ValueError):
                                now = None
                        break
                self.highlight_track_number(now)
        except RuntimeError:
            pass

    def _apply_wishlist_icon(self) -> None:
        ic = _digest_heart_icon(self._wishlisted, self._icon_color)
        if ic:
            self.wish_btn.setIcon(ic)
        self.wish_btn.setToolTip(
            "Remove from Bandcamp wishlist" if self._wishlisted else "Add to Bandcamp wishlist"
        )

    def set_wishlisted(self, wishlisted: bool) -> None:
        self._wishlisted = bool(wishlisted)
        self._apply_wishlist_icon()

    def set_cover_pixmap(self, pm: QPixmap) -> None:
        if pm is None or pm.isNull():
            return
        scaled = pm.scaled(
            _COVER_PX,
            _COVER_PX,
            Qt.AspectRatioMode.KeepAspectRatioByExpanding,
            Qt.TransformationMode.SmoothTransformation,
        )
        if scaled.width() > _COVER_PX or scaled.height() > _COVER_PX:
            x = max(0, (scaled.width() - _COVER_PX) // 2)
            y = max(0, (scaled.height() - _COVER_PX) // 2)
            scaled = scaled.copy(x, y, _COVER_PX, _COVER_PX)
        self.cover.setPixmap(scaled)

    def collapse_tracklist(self) -> None:
        """Hide the nested mini tracklist (other row was previewed, or dialog reset)."""
        self._tracks_fetch_gen += 1
        self._stop_tracklist_loading_spinner()
        try:
            self.track_list.clear()
            self.track_list.setVisible(False)
            self.track_list.setFixedHeight(0)
        except RuntimeError:
            pass
        self._relayout_digest_host()

    def expand_tracklist(self, tracks: Optional[list] = None) -> None:
        """Show nested mini tracks under this release (Loading… until *tracks* arrive)."""
        if tracks is None and self._tracks_cache:
            tracks = list(self._tracks_cache)
        if tracks is None:
            self._show_tracklist_loading()
            return
        self._populate_tracklist(tracks)

    def _stop_tracklist_loading_spinner(self) -> None:
        spin = getattr(self, "_tracklist_loading_spinner", None)
        self._tracklist_loading_spinner = None
        if spin is None:
            return
        try:
            spin.stop_animation()
        except Exception:
            pass
        try:
            spin.hide()
        except Exception:
            pass

    def _busy_action_button(self, which: str):
        if which == "add_play":
            return getattr(self, "add_play_btn", None)
        return getattr(self, "preview_btn", None)

    def set_action_busy(self, busy: bool, *, which: str = "preview") -> None:
        """Circulating border on Preview / Add+Play (starts on mouse-down; commit here)."""
        busy = bool(busy)
        btn = self._busy_action_button(which)
        if which == "add_play":
            self._add_play_busy = busy
        else:
            self._preview_busy = busy
        if not isinstance(btn, _DigestBusyButton):
            return
        try:
            accent = self._palette.get("accent", "#4a90e2")
            btn.set_accent_hex(accent)
            btn.set_busy(busy, commit=True)
            if busy:
                btn.repaint()
        except RuntimeError:
            pass

    def clear_action_busy(self) -> None:
        if getattr(self, "_preview_busy", False):
            self.set_action_busy(False, which="preview")
        if getattr(self, "_add_play_busy", False):
            self.set_action_busy(False, which="add_play")
        # Also clear primed-but-uncommitted busy (mouse-down only).
        for which in ("preview", "add_play"):
            btn = self._busy_action_button(which)
            if isinstance(btn, _DigestBusyButton) and getattr(btn, "_busy", False):
                try:
                    btn.set_busy(False, commit=True)
                except RuntimeError:
                    pass

    def _show_tracklist_loading(self) -> None:
        """Open the mini well immediately with a tiny spinning placeholder until tracks arrive."""
        self._stop_tracklist_loading_spinner()
        self.track_list.clear()
        muted = self._palette.get("text_secondary", "#a0a0a0")
        accent = self._palette.get("accent", "#4a90e2")
        item = QListWidgetItem()
        item.setFlags(Qt.ItemFlag.NoItemFlags)
        item.setSizeHint(QSize(10, _DIGEST_MINI_TRACK_LOADING_ROW_H))
        self.track_list.addItem(item)

        host = QWidget(self.track_list)
        host.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        row = QHBoxLayout(host)
        row.setContentsMargins(6, 2, 6, 2)
        row.setSpacing(8)

        spinner = None
        try:
            from modules.widgets import LoadingArcOverlay

            spinner = LoadingArcOverlay(host, accent_hex=accent)
            spinner.setFixedSize(_DIGEST_MINI_TRACK_SPINNER_PX, _DIGEST_MINI_TRACK_SPINNER_PX)
            row.addWidget(spinner, 0, Qt.AlignmentFlag.AlignVCenter)
        except Exception:
            spinner = None

        lab = QLabel("Loading tracks…", host)
        lab.setStyleSheet(f"color: {muted}; background: transparent; border: none;")
        row.addWidget(lab, 0, Qt.AlignmentFlag.AlignVCenter)
        row.addStretch(1)

        self.track_list.setItemWidget(item, host)
        self._tracklist_loading_spinner = spinner
        if spinner is not None:
            try:
                spinner.start_animation()
            except Exception:
                pass
        self.track_list.setVisible(True)
        # One taller loading row so the arc has room; real tracks use the compact height.
        h = _DIGEST_MINI_TRACK_LOADING_ROW_H + _DIGEST_MINI_TRACK_WELL_PAD
        self.track_list.setFixedHeight(h)
        self._relayout_digest_host()

    def _populate_tracklist(self, tracks: list) -> None:
        self._stop_tracklist_loading_spinner()
        self._tracks_cache = [t for t in (tracks or []) if isinstance(t, dict) and not t.get("placeholder")]
        self.track_list.clear()
        muted = self._palette.get("text_secondary", "#a0a0a0")
        row_hint = QSize(10, _DIGEST_MINI_TRACK_ROW_H)
        if not self._tracks_cache:
            item = QListWidgetItem("No tracks found")
            item.setFlags(Qt.ItemFlag.NoItemFlags)
            item.setSizeHint(row_hint)
            item.setForeground(QColor(muted))
            self.track_list.addItem(item)
            self.track_list.setVisible(True)
            self._fit_tracklist_height(1)
            return
        for t in self._tracks_cache:
            title = str(t.get("title") or t.get("fullTitle") or "Track").strip()
            data_num = t.get("dataNum")
            track_index = t.get("index", 0)
            try:
                track_num = int(data_num) if data_num is not None else int(track_index) + 1
            except (TypeError, ValueError):
                track_num = int(track_index) + 1 if track_index is not None else 1
            duration = t.get("duration") or ""
            if duration in ("00:00", "0:00", "00:01", "0:01"):
                duration = ""
            is_playable = bool(t.get("isPlayable", True))
            if not duration:
                is_playable = False
            # Compact playlist-style line; duration kept on the same row for the mini well.
            label = f"{track_num:02d}. {title}"
            if duration:
                label = f"{label}   {duration}"
            item = QListWidgetItem(label)
            item.setData(Qt.ItemDataRole.UserRole, dict(t))
            item.setSizeHint(row_hint)
            if not is_playable:
                item.setFlags(item.flags() & ~Qt.ItemFlag.ItemIsEnabled)
                item.setForeground(QColor(muted))
            else:
                item.setFlags(Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsSelectable)
            self.track_list.addItem(item)
        self.track_list.setVisible(True)
        self._fit_tracklist_height(len(self._tracks_cache))

    def _fit_tracklist_height(self, n_rows: int) -> None:
        """Grow the mini well to fit every track — row expands; no inner scrollbar."""
        n = max(1, int(n_rows or 1))
        row_h = _DIGEST_MINI_TRACK_ROW_H
        try:
            hint = self.track_list.sizeHintForRow(0)
            if hint > 0:
                row_h = max(_DIGEST_MINI_TRACK_ROW_H - 2, min(_DIGEST_MINI_TRACK_ROW_H + 2, int(hint)))
        except Exception:
            pass
        h = n * row_h + _DIGEST_MINI_TRACK_WELL_PAD
        self.track_list.setFixedHeight(h)
        self._relayout_digest_host()

    def _relayout_digest_host(self) -> None:
        """Let the digest list host grow with this row so the well isn't clipped."""
        scroll_bar = None
        scroll_val = None
        try:
            w = self.parentWidget()
            while w is not None:
                if isinstance(w, QScrollArea):
                    scroll_bar = w.verticalScrollBar()
                    if scroll_bar is not None:
                        scroll_val = int(scroll_bar.value())
                    break
                w = w.parentWidget()
        except RuntimeError:
            scroll_bar = None
            scroll_val = None
        try:
            host = self.parentWidget()
            if host is not None:
                host.adjustSize()
                lay = host.layout()
                if lay is not None:
                    lay.activate()
        except RuntimeError:
            pass
        # Expanding the mini tracklist used to jump the digest page scroll.
        if scroll_bar is not None and scroll_val is not None:
            try:
                scroll_bar.setValue(scroll_val)
            except RuntimeError:
                pass

    def highlight_track_number(self, track_num: Optional[int]) -> None:
        accent = QColor(self._palette.get("accent", "#4a90e2"))
        text = QColor(self._palette.get("text_primary", "#e0e0e0"))
        muted = QColor(self._palette.get("text_secondary", "#a0a0a0"))
        for i in range(self.track_list.count()):
            it = self.track_list.item(i)
            if it is None:
                continue
            td = it.data(Qt.ItemDataRole.UserRole)
            if not isinstance(td, dict):
                continue
            data_num = td.get("dataNum")
            track_index = td.get("index", 0)
            try:
                tn = int(data_num) if data_num is not None else int(track_index) + 1
            except (TypeError, ValueError):
                tn = None
            enabled = bool(it.flags() & Qt.ItemFlag.ItemIsEnabled)
            if track_num is not None and tn == track_num:
                it.setForeground(accent)
                it.setSelected(True)
            elif enabled:
                it.setForeground(text)
                it.setSelected(False)
            else:
                it.setForeground(muted)
                it.setSelected(False)

    def _on_track_item_clicked(self, item) -> None:
        if item is None:
            return
        td = item.data(Qt.ItemDataRole.UserRole)
        if not isinstance(td, dict):
            return
        if not td.get("isPlayable", True):
            return
        self.track_clicked.emit(self._url, td)


class FollowingDigestDialog(QDialog):
    """Modeless digest of new releases from followed artists/labels."""

    # Emitted from worker threads; slot runs on the GUI thread.
    _cover_ready = Signal(object, str)  # row, path
    _tracks_ready = Signal(object, int, object)  # row, gen, tracks_list

    def __init__(
        self,
        parent_window,
        *,
        force_refresh: bool = False,
        for_startup: bool = False,
    ):
        super().__init__(None)
        self.parent_window = parent_window
        self._force_refresh = bool(force_refresh)
        self._for_startup = bool(for_startup)
        # Startup reuses a longer cache; manual open refreshes after ~1h.
        self._cache_max_age = (
            DIGEST_CACHE_TTL_SEC if self._for_startup else DIGEST_OPEN_CACHE_TTL_SEC
        )
        self._worker: Optional[_DigestFetchWorker] = None
        self._rows: list[_DigestRow] = []
        self._cover_dir = _app_root_from_window(parent_window) / "thumbnails" / "digest"
        self._palette = resolve_palette(parent=parent_window) or {}
        self._cover_ready.connect(self._apply_cover_path)
        self._tracks_ready.connect(self._on_digest_row_tracks_ready)
        # Remember heart state across Digest reloads (feed itself has no wishlist flags).
        _ensure_digest_wishlist_map_loaded(parent_window)

        self.setWindowTitle("Following Digest")
        self.setModal(False)
        self.setAttribute(Qt.WidgetAttribute.WA_QuitOnClose, False)
        # Borderless chrome like Album/Artist info popups.
        self.setWindowFlags(
            Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.Tool
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        copy_stays_on_top_from_reference(self, parent_window)
        self.resize(420, 560)
        self.setMinimumSize(360, 420)
        self._dragging = False
        self._drag_offset = QPoint()
        self._reload_on_show = True

        shell = QVBoxLayout(self)
        shell.setContentsMargins(0, 0, 0, 0)
        shell.setSpacing(0)
        self._container = QFrame(self)
        self._container.setObjectName("digestContainer")
        shell.addWidget(self._container)

        root = QVBoxLayout(self._container)
        # No top margin — title bar owns the top chrome so the whole strip is draggable
        # (including space above the "Following Digest" label).
        root.setContentsMargins(14, 0, 14, 12)
        root.setSpacing(8)

        title_bar = QFrame(self._container)
        title_bar.setObjectName("digestTitleBar")
        title_bar.setFixedHeight(36)
        title_bar.setCursor(Qt.CursorShape.SizeAllCursor)
        title_bar.mousePressEvent = self._title_bar_press
        title_bar.mouseMoveEvent = self._title_bar_move
        title_bar.mouseReleaseEvent = self._title_bar_release
        tb = QHBoxLayout(title_bar)
        tb.setContentsMargins(2, 8, 2, 6)
        tb.setSpacing(8)
        self._title_lab = QLabel("Following Digest", title_bar)
        # Let presses on the label fall through to the title bar for dragging.
        self._title_lab.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        tb.addWidget(self._title_lab)
        tb.addStretch(1)
        self._title_close = QPushButton(title_bar)
        self._title_close.setObjectName("digestTitleClose")
        self._title_close.setToolTip("Close")
        self._title_close.setCursor(Qt.CursorShape.ArrowCursor)
        self._title_close.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self._title_close.clicked.connect(self.close)
        tb.addWidget(self._title_close)
        root.addWidget(title_bar)

        self._header_lab = QLabel("New from artists & labels you follow", self._container)
        root.addWidget(self._header_lab)

        self.status_lab = QLabel("Loading…", self._container)
        self.status_lab.setWordWrap(True)
        root.addWidget(self.status_lab)

        # Well wrapper so the loading cover can fill the blank list area (header/footer stay).
        self.well = QWidget(self._container)
        self.well.setObjectName("digestWell")
        well_layout = QVBoxLayout(self.well)
        well_layout.setContentsMargins(0, 0, 0, 0)
        well_layout.setSpacing(0)

        self.scroll = QScrollArea(self.well)
        self.scroll.setObjectName("digestScroll")
        self.scroll.setWidgetResizable(True)
        self.scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.list_host = QWidget(self.scroll)
        self.list_host.setObjectName("digestListHost")
        self.list_host.setAutoFillBackground(True)
        self.list_layout = QVBoxLayout(self.list_host)
        self.list_layout.setContentsMargins(0, 0, 0, 0)
        self.list_layout.setSpacing(0)
        self.list_layout.addStretch(1)
        self.scroll.setWidget(self.list_host)
        well_layout.addWidget(self.scroll, 1)
        root.addWidget(self.well, 1)

        # Well cover + silky off-process spinner chrome (falls back to in-process CompactLoadingOverlay).
        self._loading_overlay = None
        self._loading_overlay_spinner_active = False
        try:
            from modules.dialogs import CompactLoadingOverlay

            self._loading_overlay = CompactLoadingOverlay(self.well)
            try:
                self._loading_overlay.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
                self._loading_overlay.setAutoFillBackground(False)
            except Exception:
                pass
            if hasattr(self._loading_overlay, "set_cover_parent"):
                self._loading_overlay.set_cover_parent(True)
            if hasattr(self._loading_overlay, "set_cover_dim"):
                self._loading_overlay.set_cover_dim(False)
            if hasattr(self._loading_overlay, "set_offprocess_chrome"):
                self._loading_overlay.set_offprocess_chrome(False)
            self._loading_overlay.hide()
            self._loading_overlay.raise_()
        except Exception:
            logger.debug("digest loading overlay init failed", exc_info=True)
            self._loading_overlay = None
        # Warm the off-process spinner child so first digest open isn't a cold launch.
        try:
            win = self.parent_window
            if win is not None and hasattr(win, "_prewarm_overlay_spinner"):
                win._prewarm_overlay_spinner()
        except Exception:
            pass

        footer = QHBoxLayout()
        footer.setSpacing(8)
        self.refresh_btn = QPushButton("Refresh", self._container)
        self.dig_btn = QPushButton("Open Dig Playlist", self._container)
        self.startup_cb = QCheckBox("Show on Startup", self._container)
        self.startup_cb.setToolTip(
            "Open Following Digest automatically after launch when signed in "
            "(same as Settings → General and the fan menu)."
        )
        # Tab can still reach it; suppress auto-focus outline when the dialog opens.
        self.startup_cb.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        try:
            self.startup_cb.setChecked(
                bool((getattr(parent_window, "settings", None) or {}).get("following_digest_on_startup", True))
            )
        except Exception:
            self.startup_cb.setChecked(True)
        self.startup_cb.toggled.connect(self._on_startup_toggled)
        self.close_btn = QPushButton("Close", self._container)
        self.refresh_btn.setToolTip("Fetch the latest following feed")
        self.dig_btn.setToolTip("Open or create the New from Following dig playlist")
        self.refresh_btn.clicked.connect(lambda: self.reload(force_refresh=True))
        self.dig_btn.clicked.connect(self._open_dig_playlist)
        self.close_btn.clicked.connect(self.close)
        footer.addWidget(self.refresh_btn)
        footer.addWidget(self.dig_btn)
        footer.addStretch(1)
        footer.addWidget(self.startup_cb)
        footer.addWidget(self.close_btn)
        root.addLayout(footer)
        try:
            wire_dialog_pushbutton_keyboard_focus(self)
        except Exception:
            pass
        # Dialog itself can hold focus so open doesn't park on the checkbox.
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.apply_theme(self._palette)

    @staticmethod
    def _chrome_stylesheet(palette: dict) -> str:
        accent = palette.get("accent", "#4a90e2")
        accent_hover = palette.get("accent_hover", accent)
        bg_main = palette.get("bg_main", "#2b2b2b")
        border = palette.get("border_strong", palette.get("border", "#444"))
        if _hex_luminance(bg_main) > 0.5:
            well_bg = _darken_hex(bg_main, 0.08)
        else:
            well_bg = _darken_hex(bg_main, 0.22)
        return (
            themed_logout_dialog_stylesheet(palette, include_line_edit=False)
            + f"""
            QDialog {{
                background: transparent;
                border: none;
            }}
            QFrame#digestContainer {{
                background-color: {bg_main};
                border: 1px solid {accent};
                border-radius: 8px;
            }}
            QFrame#digestTitleBar {{
                background: transparent;
                border: none;
            }}
            QPushButton#digestTitleClose {{
                background: transparent;
                border: none;
                border-radius: 3px;
                padding: 0px;
                min-width: 20px;
                max-width: 20px;
                min-height: 20px;
                max-height: 20px;
            }}
            QPushButton#digestTitleClose:hover {{
                background-color: #ff4444;
                color: #ffffff;
                border: none;
            }}
            QWidget#digestWell {{
                background-color: {well_bg};
                border: none;
            }}
            QScrollArea#digestScroll {{
                border: none;
                background-color: {well_bg};
            }}
            QScrollArea#digestScroll::viewport {{
                background-color: {well_bg};
            }}
            QWidget#digestListHost {{
                background-color: {well_bg};
                border: none;
            }}
            QScrollArea#digestScroll QScrollBar:vertical {{
                background-color: rgba(0, 0, 0, 0);
                width: 10px;
                margin: 0px;
                border: none;
            }}
            QScrollArea#digestScroll QScrollBar::handle:vertical {{
                background-color: {accent};
                min-height: 24px;
                border-radius: 2px;
                margin: 2px 3px;
            }}
            QScrollArea#digestScroll QScrollBar::handle:vertical:hover {{
                background-color: {accent_hover};
                margin: 2px 2px;
                border-radius: 3px;
            }}
            QScrollArea#digestScroll QScrollBar::handle:vertical:pressed {{
                background-color: {accent};
            }}
            QScrollArea#digestScroll QScrollBar::add-line:vertical,
            QScrollArea#digestScroll QScrollBar::sub-line:vertical {{
                height: 0px;
            }}
            QScrollArea#digestScroll QScrollBar::add-page:vertical,
            QScrollArea#digestScroll QScrollBar::sub-page:vertical {{
                background: rgba(0, 0, 0, 0);
            }}
            """
        )

    def apply_theme(self, palette: dict | None = None) -> None:
        """Restyle the open digest to match the live player palette."""
        if palette is None:
            palette = resolve_palette(parent=self.parent_window) or {}
        self._palette = dict(palette or {})
        accent = self._palette.get("accent", "#4a90e2")
        text = self._palette.get("text_primary", "#e0e0e0")
        try:
            self.setStyleSheet(self._chrome_stylesheet(self._palette))
            if getattr(self, "_title_lab", None) is not None:
                self._title_lab.setStyleSheet(
                    f"color: {accent}; font-size: 12px; font-weight: 600; border: none;"
                )
            if getattr(self, "_header_lab", None) is not None:
                self._header_lab.setStyleSheet(
                    f"color: {accent}; font-size: 13px; font-weight: 600;"
                )
            if getattr(self, "status_lab", None) is not None:
                self.status_lab.setStyleSheet(f"color: {text}; font-size: 11px;")
            if getattr(self, "_title_close", None) is not None and HAS_QT_AWESOME:
                ic = get_icon("close", color=text)
                if ic:
                    self._title_close.setIcon(ic)
                    self._title_close.setIconSize(QSize(14, 14))
                elif self._title_close.icon().isNull():
                    self._title_close.setText("×")
        except RuntimeError:
            return
        for row in list(self._rows):
            try:
                row.apply_theme(self._palette)
            except RuntimeError:
                continue

    def _title_bar_press(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self._dragging = True
            self._drag_offset = event.globalPosition().toPoint() - self.frameGeometry().topLeft()
            event.accept()

    def _title_bar_move(self, event):
        if self._dragging and event.buttons() & Qt.MouseButton.LeftButton:
            self.move(event.globalPosition().toPoint() - self._drag_offset)
            event.accept()

    def _title_bar_release(self, event):
        self._dragging = False
        event.accept()

    def _clear_incidental_open_focus(self) -> None:
        """Drop auto-focus on open so Show on Startup doesn't show a focus ring.

        Tab/Backtab still works afterward — the keyboard ring only appears once the
        user actually navigates to the checkbox.
        """
        try:
            cb = getattr(self, "startup_cb", None)
            if cb is not None:
                try:
                    if cb.hasFocus():
                        cb.clearFocus()
                    cb.setProperty("keyboardFocus", False)
                    KeyboardFocusApplication._polish_kb(cb)
                except Exception:
                    pass
            # Prefer parking focus on the dialog itself (no ring) rather than a footer control.
            try:
                self.setFocus(Qt.FocusReason.OtherFocusReason)
            except Exception:
                pass
        except Exception:
            pass

    def showEvent(self, event):
        super().showEvent(event)
        # Qt often auto-focuses the checkbox on open; ring should only appear after Tab.
        QTimer.singleShot(0, self._clear_incidental_open_focus)
        QTimer.singleShot(50, self._clear_incidental_open_focus)
        if getattr(self, "_reload_on_show", False):
            self._reload_on_show = False
            # Startup opens the dialog while the main window is still settling — delay
            # reload so the well has real geometry and the spinner can paint cleanly.
            startup = bool(getattr(self, "_for_startup", False))
            delay_ms = 350 if startup else 0
            if startup:
                # Show spinner immediately so the empty well never flashes raw.
                QTimer.singleShot(0, lambda: self._show_loading_overlay("Loading..."))
            QTimer.singleShot(
                delay_ms, lambda: self.reload(force_refresh=self._force_refresh)
            )

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._sync_loading_overlay_geometry()

    def moveEvent(self, event):
        super().moveEvent(event)
        # Keep off-process spinner glued via host Win32 SetWindowPos (same as main/IV).
        self._sync_loading_overlay_geometry()

    def closeEvent(self, event):
        try:
            self._hide_loading_overlay()
        except Exception:
            pass
        try:
            if self._worker is not None and self._worker.isRunning():
                self._worker.request_cancel()
        except Exception:
            pass
        try:
            self._clear_all_action_busy()
        except Exception:
            pass
        try:
            win = self.parent_window
            if win is not None and hasattr(win, "clear_digest_preview_from_playlist"):
                # Keep settings + in-memory Preview when Dig closes so the Previewing section
                # stays while that release is still loaded (and so restart can restore it).
                # Add / navigate-away paths clear settings explicitly.
                keep_preview = False
                try:
                    preview = (getattr(win, "_digest_preview_url", None) or "").strip()
                    if not preview and isinstance(getattr(win, "settings", None), dict):
                        preview = (win.settings.get("digest_preview_url") or "").strip()
                    current = ""
                    if getattr(win, "web_view", None) is not None and win.web_view is not None:
                        try:
                            current = (win.web_view.url().toString() or "").strip()
                        except Exception:
                            current = ""
                    if not current and isinstance(getattr(win, "settings", None), dict):
                        current = (win.settings.get("last_played_url") or "").strip()
                    if (
                        preview
                        and current
                        and hasattr(win, "_digest_preview_urls_same_release")
                        and win._digest_preview_urls_same_release(preview, current)
                    ):
                        keep_preview = True
                except Exception:
                    keep_preview = False
                if not keep_preview:
                    win.clear_digest_preview_from_playlist(clear_settings=False)
            if win is not None and hasattr(win, "_on_following_digest_closed"):
                win._on_following_digest_closed()
        except Exception:
            logger.debug("digest close clear preview row failed", exc_info=True)
        super().closeEvent(event)

    def _clear_rows(self) -> None:
        while self.list_layout.count():
            item = self.list_layout.takeAt(0)
            w = item.widget()
            if w is not None:
                w.deleteLater()
        self._rows.clear()
        self.list_layout.addStretch(1)

    def _blank_well(self) -> None:
        """Clear list content so the loading cover sits over an empty well."""
        self._clear_rows()
        while self.list_layout.count():
            self.list_layout.takeAt(0)
        self.list_layout.addStretch(1)

    def _loading_overlay_geometry(self) -> QRect:
        """Stable local well rect for the cover — locked after first good size to avoid jump."""
        locked = getattr(self, "_loading_overlay_locked_geom", None)
        if isinstance(locked, QRect) and locked.width() >= 40 and locked.height() >= 40:
            return QRect(locked)
        well = getattr(self, "well", None)
        if well is not None:
            return well.rect()
        return self.rect()

    def _loading_overlay_cover_global_rect(self) -> Optional[QRect]:
        """Global rect for centering the off-process spinner over the digest well."""
        well = getattr(self, "well", None)
        if well is None:
            return None
        try:
            local = self._loading_overlay_geometry()
            top_left = well.mapToGlobal(local.topLeft())
            return QRect(top_left.x(), top_left.y(), max(1, local.width()), max(1, local.height()))
        except Exception:
            return None

    def _lock_loading_overlay_geometry(self, geom: QRect) -> None:
        if geom.width() < 40 or geom.height() < 40:
            return
        # Only lock once per show cycle so a late 1px layout settle doesn't re-center the spinner.
        if getattr(self, "_loading_overlay_locked_geom", None) is not None:
            return
        self._loading_overlay_locked_geom = QRect(geom)

    def _overlay_spinner_host(self):
        win = self.parent_window
        if win is None:
            return None
        try:
            if hasattr(win, "_overlay_spinner_host"):
                return win._overlay_spinner_host()
        except Exception:
            return None
        return getattr(win, "_overlay_spinner", None)

    def _sync_loading_overlay_geometry(self) -> None:
        ov = getattr(self, "_loading_overlay", None)
        if ov is None or not ov.isVisible():
            return
        try:
            # While locked, keep the same rect even if the well briefly reflows.
            ov.setGeometry(self._loading_overlay_geometry())
            ov.raise_()
        except Exception:
            pass
        if getattr(self, "_loading_overlay_spinner_active", False):
            host = self._overlay_spinner_host()
            if host is not None:
                try:
                    host.sync_geometry(self._loading_overlay_cover_global_rect())
                except Exception:
                    pass

    def _restart_inprocess_spinner_anims(self, ov) -> None:
        """Ensure CompactLoadingOverlay rotation/pulse are running (showEvent can miss re-shows)."""
        if ov is None:
            return
        try:
            if hasattr(ov, "set_offprocess_chrome"):
                ov.set_offprocess_chrome(False)
        except Exception:
            pass
        for name in ("_rotation_anim", "_pulse_anim"):
            anim = getattr(ov, name, None)
            if anim is None:
                continue
            try:
                anim.stop()
                anim.start()
            except Exception:
                pass

    def _show_loading_overlay(self, text: str = "Loading...") -> None:
        """Cover the well; prefer silky off-process spinner, fall back to in-process animation."""
        ov = getattr(self, "_loading_overlay", None)
        if ov is None:
            return

        def _paint():
            if ov is None:
                return
            try:
                if not self.isVisible():
                    QTimer.singleShot(16, _paint)
                    return
            except RuntimeError:
                return
            # Prefer live well size until locked; then reuse locked geom for a steady spinner.
            well = getattr(self, "well", None)
            live = well.rect() if well is not None else self.rect()
            if live.width() < 40 or live.height() < 40:
                # Layout not ready yet — try again next tick.
                QTimer.singleShot(16, _paint)
                return
            self._lock_loading_overlay_geometry(live)
            geom = self._loading_overlay_geometry()
            if hasattr(ov, "set_status_text"):
                ov.set_status_text(text)
            if hasattr(ov, "set_cover_parent"):
                try:
                    ov.set_cover_parent(True)
                except Exception:
                    pass
            if hasattr(ov, "set_cover_dim"):
                try:
                    # Well is already dark — cover is just a hit/geometry host for chrome.
                    ov.set_cover_dim(False)
                except Exception:
                    pass
            try:
                ov.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
                ov.setAutoFillBackground(False)
            except Exception:
                pass
            ov.setGeometry(geom)
            # Keep scroll under the cover so list rebuilds never flash through.
            try:
                if getattr(self, "scroll", None) is not None:
                    self.scroll.setEnabled(False)
            except Exception:
                pass

            self._loading_overlay_spinner_active = False
            host = self._overlay_spinner_host()
            host_warm = bool(
                host is not None
                and not getattr(host, "failed", False)
                and getattr(host, "active", False)
            )
            cover_rect = self._loading_overlay_cover_global_rect()
            show_kwargs = dict(
                status=text,
                tips=False,
                tip=None,
                cover=ov,
                cover_rect=cover_rect,
                compact=False,
                status_compact=True,
            )

            if host_warm and cover_rect is not None:
                if hasattr(ov, "set_offprocess_chrome"):
                    try:
                        ov.set_offprocess_chrome(True)
                    except Exception:
                        pass
                ov.show()
                ov.raise_()
                try:
                    ok = bool(host.show_chrome(**show_kwargs))
                except Exception:
                    ok = False
                if ok:
                    try:
                        host.raise_chrome()
                    except Exception:
                        pass
                    self._loading_overlay_spinner_active = True
                    return
                # Show failed — fall through to in-process.
                if hasattr(ov, "set_offprocess_chrome"):
                    try:
                        ov.set_offprocess_chrome(False)
                    except Exception:
                        pass

            # Cold host / fallback: keep in-process animation until the child acks live
            # (setting offprocess=True early freezes the arc with no chrome yet).
            self._restart_inprocess_spinner_anims(ov)
            ov.show()
            ov.raise_()
            ov.update()
            try:
                ov.repaint()
            except Exception:
                pass
            if host is not None and not getattr(host, "failed", False) and cover_rect is not None:
                try:
                    if host.show_chrome(**show_kwargs):
                        # Pending/live handoff — PlayerWindow._on_overlay_spinner_live
                        # will flip the cover to offprocess chrome when the child paints.
                        self._loading_overlay_spinner_active = True
                except Exception:
                    pass

        _paint()

    def _on_overlay_spinner_live(self) -> None:
        """Off-process chrome is on screen — stop painting the in-process arc/logo."""
        if not getattr(self, "_loading_overlay_spinner_active", False):
            return
        ov = getattr(self, "_loading_overlay", None)
        if ov is None or not ov.isVisible():
            return
        try:
            if hasattr(ov, "set_offprocess_chrome"):
                ov.set_offprocess_chrome(True)
        except Exception:
            pass
        host = self._overlay_spinner_host()
        if host is not None:
            try:
                host.raise_chrome()
            except Exception:
                pass

    def _hide_loading_overlay(self) -> None:
        if getattr(self, "_loading_overlay_spinner_active", False):
            host = self._overlay_spinner_host()
            if host is not None:
                try:
                    host.hide_chrome()
                except Exception:
                    pass
            self._loading_overlay_spinner_active = False
        ov = getattr(self, "_loading_overlay", None)
        if ov is not None:
            try:
                if hasattr(ov, "set_offprocess_chrome"):
                    ov.set_offprocess_chrome(False)
            except Exception:
                pass
            ov.hide()
        self._loading_overlay_locked_geom = None
        try:
            if getattr(self, "scroll", None) is not None:
                self.scroll.setEnabled(True)
        except Exception:
            pass

    def _set_busy(self, busy: bool) -> None:
        self.refresh_btn.setEnabled(not busy)
        self.dig_btn.setEnabled(not busy)
        if not busy:
            self._hide_loading_overlay()

    def _show_signed_out_empty(self) -> None:
        """Empty-state CTA when there is no Bandcamp session."""
        self._clear_rows()
        while self.list_layout.count():
            self.list_layout.takeAt(0)
        self.status_lab.setText("Sign in to Bandcamp to see your following digest.")
        accent = self._palette.get("accent", "#4a90e2")
        text = self._palette.get("text_primary", "#e0e0e0")
        muted = self._palette.get("text_secondary", "#a0a0a0")
        host = QWidget(self.list_host)
        col = QVBoxLayout(host)
        col.setContentsMargins(16, 24, 16, 24)
        col.setSpacing(12)
        col.setAlignment(Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignVCenter)
        msg = QLabel("You're not signed in.", host)
        msg.setStyleSheet(f"color: {muted}; font-size: 12px; border: none;")
        msg.setAlignment(Qt.AlignmentFlag.AlignCenter)
        col.addWidget(msg)
        login_btn = QPushButton("Login", host)
        login_btn.setToolTip("Sign in to Bandcamp")
        login_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        login_btn.setStyleSheet(
            f"""
            QPushButton {{
                background: transparent;
                color: {text};
                border: 1px solid {accent};
                border-radius: 4px;
                padding: 8px 28px;
                font-size: 12px;
                min-height: 28px;
            }}
            QPushButton:hover {{
                color: {accent};
            }}
            """
        )
        login_btn.clicked.connect(self._on_login_clicked)
        col.addWidget(login_btn, 0, Qt.AlignmentFlag.AlignHCenter)
        self.list_layout.addStretch(1)
        self.list_layout.addWidget(host, 0, Qt.AlignmentFlag.AlignHCenter)
        self.list_layout.addStretch(1)
        self._set_busy(False)

    def _on_login_clicked(self) -> None:
        win = self.parent_window
        if win is None or not hasattr(win, "_show_bandcamp_login_dialog"):
            return
        try:
            win._show_bandcamp_login_dialog()
        except Exception:
            logger.debug("digest login open failed", exc_info=True)
            return
        # Refresh this dialog once native (or legacy) login finishes.
        native_login = getattr(win, "_native_login_window", None)
        if native_login is not None:
            try:
                native_login.loggedIn.connect(self._on_login_succeeded)
            except Exception:
                pass

    def _on_login_succeeded(self) -> None:
        try:
            self.reload(force_refresh=True)
        except Exception:
            logger.debug("digest reload after login failed", exc_info=True)

    def reload(self, *, force_refresh: bool = False) -> None:
        win = self.parent_window
        app_root = _app_root_from_window(win)
        header = _cookie_header_from_window(win)
        if not header:
            self._show_signed_out_empty()
            return

        # Always paint last-known list first when present (even if stale) so open
        # feels instant; then refresh in the background and stop at known URLs.
        cached = load_digest_cache(
            app_root,
            max_age_sec=self._cache_max_age,
            allow_stale=True,
        )
        baseline: list[FeedRelease] = []
        cached_as_of: Optional[float] = None
        if cached:
            baseline, cached_as_of = cached
            self._populate(
                baseline,
                from_cache=True,
                as_of=cached_as_of,
                quiet=True,
                status_suffix=" · checking for updates…",
            )
            # Fresh cache + not an explicit Refresh: still do a cheap anchor check
            # (usually one page) unless caller forced a full-feeling refresh.
        elif not force_refresh:
            # No cache: keep the spinner until the first page arrives.
            self._set_busy(True)
            self.status_lab.setText("Fetching new releases…")
            self._show_loading_overlay("Loading...")
            self._blank_well()

        fan_id = load_digest_cache_fan_id(app_root)
        if not fan_id:
            try:
                fan_id = resolve_fan_id(header)
            except Exception as e:
                if baseline:
                    self.status_lab.setText(
                        f"{len(baseline)} release(s) (cached) · could not refresh: {e}"
                    )
                    self._set_busy(False)
                    return
                self.status_lab.setText(f"Could not verify account: {e}")
                self._set_busy(False)
                return

        if self._worker is not None and self._worker.isRunning():
            try:
                self._worker.request_cancel()
            except Exception:
                pass

        stop_at = set()
        for rel in baseline:
            key = (rel.url or "").strip().split("#")[0].split("?")[0].rstrip("/").lower()
            if key:
                stop_at.add(key)

        worker = _DigestFetchWorker(
            header,
            fan_id,
            DIGEST_DEFAULT_LIMIT,
            parent=self,
            stop_at_norm_urls=stop_at or None,
        )
        self._worker = worker
        self._digest_fetch_baseline = list(baseline)
        self._digest_fetch_had_cache = bool(baseline)
        self._digest_fetch_shown_progressive = False

        def _on_page(partial):
            new_list = list(partial or [])
            if self._digest_fetch_had_cache:
                if new_list:
                    self.status_lab.setText(
                        f"{len(self._digest_fetch_baseline)} release(s) (cached) · "
                        f"{len(new_list)} new found…"
                    )
                return
            # Cold start: paint pages as they arrive.
            self._populate(
                new_list,
                from_cache=False,
                as_of=time.time(),
                quiet=self._digest_fetch_shown_progressive,
                status_suffix=" · loading more…",
            )
            self._digest_fetch_shown_progressive = True

        def _on_ok(releases, reason: str = "ok"):
            as_of = time.time()
            newer = list(releases or [])
            baseline_now = list(getattr(self, "_digest_fetch_baseline", []) or [])
            if baseline_now:
                merged = merge_digest_releases(
                    newer, baseline_now, limit=DIGEST_DEFAULT_LIMIT
                )
            else:
                merged = merge_digest_releases(newer, [], limit=DIGEST_DEFAULT_LIMIT)
            try:
                save_digest_cache(app_root, merged, fan_id=fan_id)
            except Exception:
                pass
            new_count = len(newer)
            if baseline_now and new_count == 0:
                suffix = " · up to date"
            elif baseline_now and new_count:
                suffix = f" · {new_count} new"
            elif reason == "anchor":
                suffix = ""
            else:
                suffix = ""
            self._populate(
                merged,
                from_cache=False,
                as_of=as_of,
                quiet=bool(baseline_now) or self._digest_fetch_shown_progressive,
                status_suffix=suffix,
            )

        def _on_fail(msg: str):
            if "not signed in" in str(msg).lower():
                self._show_signed_out_empty()
                return
            if getattr(self, "_digest_fetch_had_cache", False):
                n = len(getattr(self, "_digest_fetch_baseline", []) or [])
                self.status_lab.setText(
                    f"{n} release(s) (cached) · refresh failed: {msg}"
                )
                self._set_busy(False)
                return
            self.status_lab.setText(str(msg) or "Could not load following feed.")
            self._set_busy(False)

        worker.progress.connect(
            lambda m: self.status_lab.setText(m)
            if not getattr(self, "_digest_fetch_had_cache", False)
            else None
        )
        worker.page_ready.connect(_on_page)
        worker.finished_ok.connect(_on_ok)
        worker.failed.connect(_on_fail)
        worker.start()

    def _reveal_populated_list(self) -> None:
        """Drop the spinner after rows have been laid out (prevents slatted first paint)."""
        try:
            host = getattr(self, "list_host", None)
            if host is not None:
                host.updateGeometry()
                host.update()
            scroll = getattr(self, "scroll", None)
            if scroll is not None:
                scroll.viewport().update()
        except Exception:
            pass
        self._set_busy(False)
        # Enabling footer controls can re-focus the checkbox — clear incidental ring again.
        QTimer.singleShot(0, self._clear_incidental_open_focus)

    def _populate(
        self,
        releases: list[FeedRelease],
        *,
        from_cache: bool,
        as_of: Optional[float] = None,
        quiet: bool = False,
        status_suffix: str = "",
    ) -> None:
        """Build digest rows; optionally under the loading overlay, then reveal.

        ``quiet`` skips the spinner / blank-well path so cache-first and progressive
        updates can refresh the list without flashing Loading…
        """
        host = getattr(self, "list_host", None)
        scroll = getattr(self, "scroll", None)
        if not quiet:
            # Keep spinner covering the well; freeze list paints so rows don't appear one-by-one.
            try:
                self._show_loading_overlay("Loading...")
            except Exception:
                pass
        updates = []
        for w in (host, scroll):
            if w is None:
                continue
            try:
                updates.append((w, bool(w.updatesEnabled())))
                w.setUpdatesEnabled(False)
            except Exception:
                pass
        try:
            self._clear_rows()
            # Remove the stretch, add rows, re-add stretch
            while self.list_layout.count():
                self.list_layout.takeAt(0)
            if not releases:
                self.status_lab.setText("No new album or track releases in your following feed.")
                self.list_layout.addStretch(1)
            else:
                stamp = _format_as_of(as_of) if as_of else ""
                if stamp:
                    status = f"{len(releases)} new release(s) · As of {stamp}"
                    if from_cache:
                        status += " (cached)"
                else:
                    status = f"{len(releases)} new release(s)"
                    if from_cache:
                        status += " (cached)"
                if status_suffix:
                    status += status_suffix
                self.status_lab.setText(status)
                win = self.parent_window
                for rel in releases:
                    wishlisted = _wishlisted_hint_for_url(win, rel.url)
                    row = _DigestRow(rel, self._palette, self.list_host, wishlisted=wishlisted)
                    row.preview_clicked.connect(self._on_preview)
                    row.add_clicked.connect(self._on_add)
                    row.add_play_clicked.connect(self._on_add_and_play)
                    row.wishlist_clicked.connect(self._on_wishlist)
                    row.track_clicked.connect(self._on_digest_track_clicked)
                    self.list_layout.addWidget(row)
                    self._rows.append(row)
                    if rel.cover_art_url:
                        self._load_cover_async(row, rel.cover_art_url)
                self.list_layout.addStretch(1)
            try:
                if host is not None:
                    host.adjustSize()
                    self.list_layout.activate()
            except Exception:
                pass
        finally:
            for w, was in updates:
                try:
                    if was:
                        w.setUpdatesEnabled(True)
                except Exception:
                    pass
            try:
                ov = getattr(self, "_loading_overlay", None)
                if ov is not None and ov.isVisible():
                    ov.raise_()
            except Exception:
                pass
        if quiet:
            self._set_busy(False)
            QTimer.singleShot(0, self._clear_incidental_open_focus)
        else:
            # One/two ticks later: first paint is complete rows, then drop the spinner.
            QTimer.singleShot(0, self._reveal_populated_list)
            QTimer.singleShot(50, self._reveal_populated_list)

    def _cover_cache_path(self, cover_url: str) -> Path:
        digest = hashlib.sha1(cover_url.encode("utf-8", errors="replace")).hexdigest()[:20]
        ext = ".jpg"
        low = cover_url.lower()
        if ".png" in low:
            ext = ".png"
        elif ".webp" in low:
            ext = ".webp"
        return self._cover_dir / f"{digest}{ext}"

    def _apply_cover_path(self, row: object, path_str: str) -> None:
        if not path_str:
            return
        try:
            if row not in self._rows:
                return
            pm = QPixmap(path_str)
            if not pm.isNull():
                row.set_cover_pixmap(pm)
        except RuntimeError:
            pass

    def _load_cover_async(self, row: _DigestRow, cover_url: str) -> None:
        path = self._cover_cache_path(cover_url)
        if path.is_file() and path.stat().st_size > 0:
            self._apply_cover_path(row, str(path))
            return

        def run():
            try:
                self._cover_dir.mkdir(parents=True, exist_ok=True)
                req = urllib.request.Request(cover_url, method="GET")
                with bandcamp_urlopen(req, timeout=20) as resp:
                    data = resp.read()
                if data:
                    path.write_bytes(data)
                    # Signal marshal (not QTimer) — timers from plain threads never fire.
                    self._cover_ready.emit(row, str(path))
            except Exception as e:
                logger.debug("digest cover fetch failed: %s", e)

        threading.Thread(target=run, name="digest-cover", daemon=True).start()

    def _on_startup_toggled(self, checked: bool) -> None:
        win = self.parent_window
        if win is None:
            return
        try:
            if hasattr(win, "set_following_digest_on_startup"):
                win.set_following_digest_on_startup(bool(checked))
            elif getattr(win, "settings", None) is not None:
                win.settings["following_digest_on_startup"] = bool(checked)
                if hasattr(win, "save_settings"):
                    win.save_settings()
        except Exception:
            logger.debug("digest startup toggle failed", exc_info=True)

    def _load_release_url(self, url: str) -> None:
        win = self.parent_window
        if not win or not url:
            return
        try:
            win.load_url(url, is_user_initiated=True)
        except TypeError:
            try:
                win.load_url(url)
            except Exception:
                logger.debug("digest load_url failed", exc_info=True)
        except Exception:
            logger.debug("digest load_url failed", exc_info=True)

    def _flush_digest_ui_before_load(self) -> None:
        """Paint the expanded mini-list now without pumping timers (facet/theme)."""
        try:
            self.repaint()
        except Exception:
            pass
        try:
            # Paint/UpdateRequest only — full processEvents re-enters deferred heavy work.
            QApplication.sendPostedEvents(None, QEvent.Type.UpdateRequest)
            QApplication.sendPostedEvents(None, QEvent.Type.Paint)
        except Exception:
            pass

    def _arm_digest_preview_nav(self) -> None:
        """Tell PlayerWindow the next load_url is Digest Preview (bypass queue / defer QSS)."""
        win = self.parent_window
        if win is None:
            return
        try:
            win._digest_preview_nav_pending = True
        except Exception:
            pass

    def _defer_load_release_url(self, url: str) -> None:
        """Start load on the next event-loop tick so the mini-list paint is on screen first."""
        self._arm_digest_preview_nav()
        QTimer.singleShot(0, lambda u=url: self._load_release_url(u))

    def _collapse_all_digest_tracklists(self, *, except_url: str | None = None) -> None:
        key = (except_url or "").strip().rstrip("/").lower()
        for row in self._rows:
            try:
                row_key = (row._url or "").strip().rstrip("/").lower()
                if key and row_key == key:
                    continue
                row.collapse_tracklist()
            except RuntimeError:
                continue

    def _show_preview_tracklist(self, url: str) -> None:
        """Expand the mini tracklist under the previewed digest row only."""
        row = self._row_for_url(url)
        self._collapse_all_digest_tracklists(except_url=url)
        if row is None:
            return
        if row._tracks_cache:
            row.expand_tracklist(row._tracks_cache)
            self._refresh_digest_track_highlight(row)
            return
        row.expand_tracklist(None)
        self._fetch_digest_row_tracks(row)

    def _fetch_digest_row_tracks(self, row: _DigestRow) -> None:
        url = (getattr(row, "_url", None) or "").strip()
        if not url:
            return
        gen = int(getattr(row, "_tracks_fetch_gen", 0) or 0) + 1
        row._tracks_fetch_gen = gen
        win = self.parent_window

        def worker():
            tracks = []
            try:
                from modules.bandcamp_tralbum_prefetch import tracks_from_tralbum_json

                # Share PlayerWindow's release-metadata memo/inflight with load_url prefetch
                # so Preview doesn't fire a second Bandcamp tralbum GET.
                tralbum = None
                if win is not None and hasattr(win, "_release_metadata_fetch_blocking"):
                    try:
                        entry = win._release_metadata_fetch_blocking(url, timeout=12.0)
                        tralbum = (entry or {}).get("tralbum") if entry else None
                    except Exception:
                        tralbum = None
                if not tralbum:
                    from modules.bandcamp_tralbum_prefetch import fetch_release_tralbum

                    tralbum, _ids, _src = fetch_release_tralbum(url, timeout=12.0)
                if tralbum:
                    tracks = tracks_from_tralbum_json(tralbum, url) or []
            except Exception:
                logger.debug("digest preview tracklist fetch failed", exc_info=True)
                tracks = []
            # Signal marshal (not QTimer) — timers from plain threads never fire
            # (same pattern as digest cover downloads).
            try:
                self._tracks_ready.emit(row, int(gen), list(tracks or []))
            except RuntimeError:
                pass

        threading.Thread(target=worker, name="digest-preview-tracks", daemon=True).start()

    def _on_digest_row_tracks_ready(self, row: object, gen: int, tracks: object) -> None:
        try:
            if row is None or row not in self._rows:
                return
            if int(getattr(row, "_tracks_fetch_gen", 0) or 0) != int(gen):
                return
            # Only paint if this row is still the active preview target.
            if not row.track_list.isVisible():
                return
            row.expand_tracklist(tracks if isinstance(tracks, list) else [])
            self._refresh_digest_track_highlight(row)
        except RuntimeError:
            pass

    def _digest_now_playing_track_number(self) -> Optional[int]:
        """Same sources as playlist nested-track highlights (incl. nano mirror)."""
        win = self.parent_window
        if win is None:
            return None
        now_num = getattr(win, "_current_track_number", None)
        if now_num is None:
            try:
                nano = getattr(win, "nano_player_window", None)
                if nano is not None:
                    now_num = getattr(nano, "_current_track_number", None)
            except Exception:
                now_num = None
        try:
            return int(now_num) if now_num is not None else None
        except (TypeError, ValueError):
            return None

    def _digest_row_matches_playing_album(self, row: _DigestRow) -> bool:
        """True when this digest row is the album currently loaded/playing."""
        win = self.parent_window
        if win is None or row is None:
            return False
        row_key = _digest_wishlist_url_key(getattr(row, "_url", "") or "")
        if not row_key:
            return False
        candidates = []
        try:
            preview = getattr(win, "_digest_preview_url", None)
            if preview:
                candidates.append(str(preview))
        except Exception:
            pass
        try:
            loading = getattr(win, "_url_we_are_loading", None)
            if loading:
                candidates.append(str(loading))
        except Exception:
            pass
        try:
            bridge = getattr(win, "native_bridge", None)
            eng = getattr(bridge, "engine", None) if bridge is not None else None
            if eng is not None and hasattr(eng, "current_url"):
                nu = eng.current_url()
                if nu:
                    candidates.append(str(nu))
        except Exception:
            pass
        try:
            wv = getattr(win, "web_view", None)
            if wv is not None:
                u = (wv.url().toString() or "").strip()
                if u:
                    candidates.append(u)
        except Exception:
            pass
        try:
            settings = getattr(win, "settings", None) or {}
            last = settings.get("last_played_url") or settings.get("last_url") or settings.get("current_url")
            if last:
                candidates.append(str(last))
        except Exception:
            pass
        if not candidates:
            # No known playing URL yet (early Preview) — still paint from track number.
            return True
        for c in candidates:
            ck = _digest_wishlist_url_key(c)
            if not ck:
                continue
            if ck == row_key or row_key in ck or ck in row_key:
                return True
        return False

    def _refresh_digest_track_highlight(self, row: Optional[_DigestRow] = None) -> None:
        now_num = self._digest_now_playing_track_number()
        targets = [row] if row is not None else list(self._rows)
        for r in targets:
            if r is None:
                continue
            try:
                if not r.track_list.isVisible():
                    continue
                # Only mark the playing album's mini list; clear others so a stale
                # Preview well doesn't keep track 1 selected after navigate-away.
                if self._digest_row_matches_playing_album(r):
                    r.highlight_track_number(now_num)
                else:
                    r.highlight_track_number(None)
            except RuntimeError:
                continue

    def _on_digest_track_clicked(self, album_url: str, track_data: object) -> None:
        """Jump to a track while previewing — same path as playlist nested tracks."""
        if not isinstance(track_data, dict):
            return
        win = self.parent_window
        if win is None:
            return
        data_num = track_data.get("dataNum")
        track_index = track_data.get("index", 0)
        try:
            if hasattr(win, "_cancel_autoplay_retry_for_user_track_choice"):
                win._cancel_autoplay_retry_for_user_track_choice()
        except Exception:
            pass
        tn = None
        try:
            if data_num is not None and str(data_num).strip().isdigit():
                tn = int(str(data_num).strip())
            elif track_index is not None:
                tn = int(track_index) + 1
            if tn is not None and hasattr(win, "_persist_track_resume_on_track_change"):
                if win._persist_track_resume_on_track_change(tn, user_override=True):
                    win._schedule_coalesced_track_resume_settings_flush()
            if tn is not None and hasattr(win, "_set_now_playing_track_immediate"):
                win._set_now_playing_track_immediate(tn)
        except Exception:
            pass
        # Ensure the previewed album is loaded before track click (already is on Preview).
        try:
            cur = ""
            if getattr(win, "web_view", None) is not None:
                cur = (win.web_view.url().toString() or "").strip()
            if album_url and cur and album_url.rstrip("/").lower() not in cur.rstrip("/").lower():
                self._load_release_url(album_url)
        except Exception:
            pass
        try:
            if hasattr(win, "_play_album_track_click"):
                win._play_album_track_click(data_num, track_index)
        except Exception:
            logger.debug("digest track click play failed", exc_info=True)
        row = self._row_for_url(album_url)
        if row is not None:
            row.highlight_track_number(tn)

    def _preview_display_for_url(self, url: str) -> str:
        row = self._row_for_url(url)
        if row is None:
            return ""
        title = ""
        artist = ""
        try:
            rel = getattr(row, "release", None)
            if rel is not None:
                title = str(getattr(rel, "title", "") or "").strip()
                artist = str(getattr(rel, "artist", "") or "").strip()
        except Exception:
            pass
        if title and artist:
            return f"{title} by {artist}"
        return title or artist or ""

    def _clear_all_action_busy(self, *, except_url: str | None = None) -> None:
        skip = (except_url or "").strip().rstrip("/").lower()
        for row in list(self._rows):
            try:
                key = (row._url or "").strip().rstrip("/").lower()
                if skip and key == skip:
                    continue
                row.clear_action_busy()
            except RuntimeError:
                continue
        if not except_url:
            timer = getattr(self, "_preview_busy_failsafe", None)
            if timer is not None:
                timer.stop()

    def clear_preview_action_busy(self) -> None:
        """Public: player calls this when Preview load/autoplay settles."""
        self._clear_all_action_busy()
        # Showcase/default track often lands after the first paint (was stuck on track 1).
        self._refresh_digest_track_highlight()

    def _arm_preview_busy_failsafe(self) -> None:
        timer = getattr(self, "_preview_busy_failsafe", None)
        if timer is None:
            timer = QTimer(self)
            timer.setSingleShot(True)
            timer.timeout.connect(self._clear_all_action_busy)
            self._preview_busy_failsafe = timer
        timer.start(14000)

    def _set_row_action_busy(self, url: str, *, which: str = "preview") -> None:
        """Commit circulating border on the clicked row (already primed on mouse-down)."""
        # Don't clear the primed button — that was the "spinner after the gap" bug.
        self._clear_all_action_busy(except_url=url)
        row = self._row_for_url(url)
        if row is None:
            return
        try:
            # Clear the other busy button on this row (Preview vs Add+Play).
            other = "add_play" if which == "preview" else "preview"
            if which == "preview" and getattr(row, "_add_play_busy", False):
                row.set_action_busy(False, which="add_play")
            elif which == "add_play" and getattr(row, "_preview_busy", False):
                row.set_action_busy(False, which="preview")
            row.set_action_busy(True, which=which)
        except Exception:
            logger.debug("digest action busy failed", exc_info=True)
        self._arm_preview_busy_failsafe()

    def _on_preview(self, url: str) -> None:
        """Play without adding — nest under a temporary Preview section in the playlist."""
        # Border already running from mouse-down; commit it, then defer load work so paint isn't blocked.
        self._set_row_action_busy(url, which="preview")
        self.status_lab.setText("Previewing (not added to album list).")
        try:
            QApplication.sendPostedEvents(None, QEvent.Type.UpdateRequest)
            QApplication.sendPostedEvents(None, QEvent.Type.Paint)
        except Exception:
            pass
        display = self._preview_display_for_url(url) or None
        QTimer.singleShot(0, lambda u=url, d=display: self._continue_preview_after_paint(u, d))

    def _continue_preview_after_paint(self, url: str, display: str | None) -> None:
        """Mini-list + load after the busy border has had a frame to paint."""
        win = self.parent_window
        # Install the Previewing section BEFORE starting load_url so playlist rebuilds /
        # update_current_item during load don't flash an empty header then re-add it.
        if win and url and hasattr(win, "ensure_digest_preview_in_playlist"):
            try:
                win.ensure_digest_preview_in_playlist(url, display_text=display)
            except Exception:
                logger.debug("digest preview ensure playlist row failed", exc_info=True)
        try:
            self._show_preview_tracklist(url)
            self._flush_digest_ui_before_load()
            self._defer_load_release_url(url)
        except Exception:
            logger.debug("digest preview continue failed", exc_info=True)

    def _on_add(self, url: str) -> None:
        win = self.parent_window
        if not win or not url:
            return
        try:
            if hasattr(win, "clear_digest_preview_from_playlist"):
                win.clear_digest_preview_from_playlist()
            added, skipped = win.add_urls_to_playlist([url])
            if added:
                self.status_lab.setText("Added to current album list.")
            elif skipped:
                self.status_lab.setText("Already in the current album list.")
        except Exception:
            logger.debug("digest add failed", exc_info=True)

    def _on_add_and_play(self, url: str) -> None:
        win = self.parent_window
        if not win or not url:
            return
        self._set_row_action_busy(url, which="add_play")
        self.status_lab.setText("Adding — playing…")
        try:
            QApplication.sendPostedEvents(None, QEvent.Type.UpdateRequest)
            QApplication.sendPostedEvents(None, QEvent.Type.Paint)
        except Exception:
            pass
        QTimer.singleShot(0, lambda u=url: self._continue_add_play_after_paint(u))

    def _continue_add_play_after_paint(self, url: str) -> None:
        win = self.parent_window
        if not win or not url:
            return
        try:
            if hasattr(win, "clear_digest_preview_from_playlist"):
                win.clear_digest_preview_from_playlist()
            added, skipped = win.add_urls_to_playlist([url])
            if added:
                self.status_lab.setText("Added — playing.")
            elif skipped:
                self.status_lab.setText("Already in list — playing.")
        except Exception:
            logger.debug("digest add+play add failed", exc_info=True)
        try:
            self._show_preview_tracklist(url)
            self._flush_digest_ui_before_load()
            self._defer_load_release_url(url)
        except Exception:
            logger.debug("digest add+play continue failed", exc_info=True)

    def _row_for_url(self, url: str) -> Optional[_DigestRow]:
        key = (url or "").strip().rstrip("/").lower()
        if not key:
            return None
        for row in self._rows:
            try:
                if (row._url or "").strip().rstrip("/").lower() == key:
                    return row
            except RuntimeError:
                continue
        return None

    def _on_wishlist(self, url: str) -> None:
        win = self.parent_window
        if not win or not url or not hasattr(win, "fan_toggle_wishlist"):
            return
        row = self._row_for_url(url)
        # Drive add/remove from the heart icon — not the single-album fan cache
        # (that miss after reload was filling the heart while Bandcamp uncollected).
        before = bool(row._wishlisted) if row is not None else _wishlisted_hint_for_url(win, url)
        target = not before
        if row is not None:
            row.set_wishlisted(target)
        _remember_digest_wishlist(win, url, target)

        def _done(ok):
            wishlisted = None
            if isinstance(ok, dict) and "wishlisted" in ok:
                wishlisted = bool(ok.get("wishlisted"))
            elif ok is True:
                wishlisted = target
            elif ok is False or isinstance(ok, Exception):
                if row is not None:
                    row.set_wishlisted(before)
                _remember_digest_wishlist(win, url, before)
                if isinstance(ok, Exception):
                    self.status_lab.setText(f"Wishlist failed: {ok}")
                else:
                    self.status_lab.setText("Wishlist update failed.")
                return
            if wishlisted is not None:
                if row is not None:
                    row.set_wishlisted(wishlisted)
                _remember_digest_wishlist(win, url, wishlisted)
            self.status_lab.setText(
                "Added to wishlist." if (wishlisted if wishlisted is not None else target) else "Removed from wishlist."
            )

        try:
            win.fan_toggle_wishlist(url, _done, wishlisted=target)
        except TypeError:
            # Older signature without wishlisted= — still better than nothing.
            try:
                win.fan_toggle_wishlist(url, _done)
            except Exception:
                if row is not None:
                    row.set_wishlisted(before)
                _remember_digest_wishlist(win, url, before)
                logger.debug("digest wishlist failed", exc_info=True)
        except Exception:
            if row is not None:
                row.set_wishlisted(before)
            _remember_digest_wishlist(win, url, before)
            logger.debug("digest wishlist failed", exc_info=True)

    def _open_dig_playlist(self) -> None:
        win = self.parent_window
        if not win:
            return
        sidebar = None
        for attr in ("playlist_sidebar", "nano_playlist_sidebar", "image_viewer_playlist_sidebar"):
            sb = getattr(win, attr, None)
            if sb is not None and hasattr(sb, "import_following_feed"):
                sidebar = sb
                break
        if sidebar is None:
            show_themed_small_ok_dialog(
                self,
                "Following Digest",
                "Playlist UI isn’t ready yet. Try again in a moment.",
            )
            return
        # Prefer loading an existing dig list; otherwise run the create/update flow.
        pm = getattr(win, "playlist_manager", None) or getattr(sidebar, "playlist_manager", None)
        stem = None
        if pm is not None:
            for s in pm.list_linked_stems():
                info = pm.get_linked_collection(s) or {}
                if pm._normalize_fan_tab(info.get("tab")) == FOLLOWING_FEED_TAB:
                    stem = s
                    break
            if not stem:
                # Default name file if present but not yet linked
                candidate = pm.playlists_dir / f"{FOLLOWING_FEED_DEFAULT_STEM}.json"
                if candidate.is_file():
                    stem = FOLLOWING_FEED_DEFAULT_STEM
        if stem and hasattr(sidebar, "load_playlist_from_file"):
            try:
                fp = pm.playlists_dir / f"{stem}.json"
                sidebar.load_playlist_from_file(str(fp), confirm_replace=False)
                self.status_lab.setText(f"Loaded “{stem}”.")
                return
            except Exception:
                logger.debug("digest open dig list failed", exc_info=True)
        try:
            sidebar.import_following_feed()
        except Exception:
            logger.debug("digest import_following_feed failed", exc_info=True)


def open_following_digest(
    parent_window,
    *,
    force_refresh: bool = False,
    for_startup: bool = False,
) -> FollowingDigestDialog:
    """Show (or raise) the shared Following Digest dialog."""
    existing = getattr(parent_window, "_following_digest_dialog", None)
    try:
        if existing is not None and existing.isVisible():
            if force_refresh:
                existing.reload(force_refresh=True)
            elif for_startup:
                # Already open — leave the current list alone.
                pass
            else:
                # Manual re-open: apply the shorter open TTL (may refresh quietly).
                existing._for_startup = False
                existing._cache_max_age = DIGEST_OPEN_CACHE_TTL_SEC
                existing.reload(force_refresh=False)
            existing.raise_()
            existing.activateWindow()
            return existing
    except RuntimeError:
        existing = None
    dlg = FollowingDigestDialog(
        parent_window,
        force_refresh=force_refresh,
        for_startup=for_startup,
    )
    parent_window._following_digest_dialog = dlg
    dlg.show()
    dlg.raise_()
    dlg.activateWindow()
    return dlg
