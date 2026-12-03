"""Image viewer floating chrome backdrop: blurred / transparent / solid (performance-aware)."""
from __future__ import annotations

import logging
from typing import Callable, Dict, Optional, Tuple

from PySide6.QtCore import QPoint, QRect, QSize, Qt, QTimer
from PySide6.QtGui import QBrush, QColor, QPainter, QPen, QPainterPath, QPixmap
from PySide6.QtWidgets import QWidget

from modules.app_constants import (
    IMAGE_VIEWER_UI_BG_BLURRED,
    IMAGE_VIEWER_UI_BG_DEFAULT,
    IMAGE_VIEWER_UI_BG_MODES,
    IMAGE_VIEWER_UI_BG_SOLID,
    IMAGE_VIEWER_UI_BG_TRANSPARENT,
    IMAGE_VIEWER_UI_BLUR_MAX_SIZE,
    IMAGE_VIEWER_UI_BLUR_RADIUS,
    IMAGE_VIEWER_UI_OVERLAY_ALPHA,
    MINI_MICRO_PLAYER_OVERLAY_ALPHA,
)
from modules.widgets import _gaussian_blur_pixmap

logger = logging.getLogger(__name__)

_CHROME_WIDGET_KEYS = ("controls_widget", "modal_controls_container", "playlist_widget")
_REBUILD_SETTLE_MS = 280


def normalize_image_viewer_ui_background(settings: dict) -> str:
    """Resolve settings key with migration from legacy image_viewer_transparent_ui bool."""
    raw = settings.get("image_viewer_ui_background")
    if raw is not None:
        mode = str(raw or "").strip().lower()
        if mode in IMAGE_VIEWER_UI_BG_MODES:
            return mode
    if "image_viewer_transparent_ui" in settings:
        return (
            IMAGE_VIEWER_UI_BG_TRANSPARENT
            if bool(settings.get("image_viewer_transparent_ui", True))
            else IMAGE_VIEWER_UI_BG_SOLID
        )
    return IMAGE_VIEWER_UI_BG_DEFAULT


def image_viewer_at_home_view(image_label) -> bool:
    """True when IV canvas is at fill zoom with no pan offset."""
    if image_label is None:
        return False
    orig = getattr(image_label, "_original_pixmap", None)
    if orig is None or orig.isNull():
        return False
    try:
        zf = float(getattr(image_label, "_zoom_factor", 1.0) or 1.0)
        mz = float(getattr(image_label, "_min_zoom", 1.0) or 1.0)
        if zf > mz + 1e-4:
            return False
    except Exception:
        return False
    pan = getattr(image_label, "_pan_offset", None)
    if pan is not None and pan.manhattanLength() > 1:
        return False
    return True


def _panel_rect_on_image_label(chrome_widget: QWidget, image_label: QWidget) -> QRect:
    try:
        g_tl = chrome_widget.mapToGlobal(QPoint(0, 0))
        g_br = chrome_widget.mapToGlobal(chrome_widget.rect().bottomRight())
        tl = image_label.mapFromGlobal(g_tl)
        br = image_label.mapFromGlobal(g_br)
        return QRect(tl, br).normalized()
    except Exception:
        return QRect()


def _source_rect_for_panel(
    chrome_widget: QWidget,
    image_label: QWidget,
) -> Optional[Tuple[QPixmap, int, int, int, int]]:
    """Return (original_pixmap, src_x, src_y, src_w, src_h) for the panel region, or None."""
    if callable(getattr(image_label, "sample_source_rect_for_chrome_widget", None)):
        try:
            sampled = image_label.sample_source_rect_for_chrome_widget(chrome_widget)
            if sampled:
                return sampled
        except Exception:
            pass
    orig = getattr(image_label, "_original_pixmap", None)
    if orig is None or orig.isNull():
        return None
    cover = None
    if callable(getattr(image_label, "get_cover_rect", None)):
        try:
            cover = image_label.get_cover_rect()
        except Exception:
            cover = None
    if cover is None or cover.width() <= 0 or cover.height() <= 0:
        cover = image_label.rect()
    panel = _panel_rect_on_image_label(chrome_widget, image_label)
    if panel.width() <= 0 or panel.height() <= 0:
        return None
    intersect = panel.intersected(cover)
    zf = float(getattr(image_label, "_zoom_factor", 1.0) or 1.0)
    if zf <= 0:
        zf = 1.0
    ow, oh = orig.width(), orig.height()
    if intersect.isEmpty():
        fx = (panel.center().x() - cover.x()) / max(1.0, float(cover.width()))
        fy = (panel.center().y() - cover.y()) / max(1.0, float(cover.height()))
        fx = max(0.0, min(1.0, fx))
        fy = max(0.0, min(1.0, fy))
        src_w = max(1, int(panel.width() / zf))
        src_h = max(1, int(panel.height() / zf))
        src_x = max(0, min(int(fx * ow - src_w / 2), ow - src_w))
        src_y = max(0, min(int(fy * oh - src_h / 2), oh - src_h))
        return orig, src_x, src_y, src_w, src_h
    src_x = int((intersect.x() - cover.x()) / zf)
    src_y = int((intersect.y() - cover.y()) / zf)
    src_w = max(1, int(intersect.width() / zf))
    src_h = max(1, int(intersect.height() / zf))
    src_x = max(0, min(src_x, ow - 1))
    src_y = max(0, min(src_y, oh - 1))
    src_w = max(1, min(src_w, ow - src_x))
    src_h = max(1, min(src_h, oh - src_y))
    return orig, src_x, src_y, src_w, src_h


def build_iv_chrome_blur_pixmap(
    chrome_widget: QWidget,
    image_label: QWidget,
) -> QPixmap:
    """Crop, scale, and blur the image region behind a chrome panel."""
    target_w = max(1, chrome_widget.width())
    target_h = max(1, chrome_widget.height())
    parsed = _source_rect_for_panel(chrome_widget, image_label)
    if not parsed:
        return QPixmap()
    orig, src_x, src_y, src_w, src_h = parsed
    cropped = orig.copy(src_x, src_y, src_w, src_h)
    if cropped.isNull():
        return QPixmap()
    scaled = cropped.scaled(
        target_w,
        target_h,
        Qt.AspectRatioMode.KeepAspectRatioByExpanding,
        Qt.TransformationMode.SmoothTransformation,
    )
    if scaled.width() > target_w or scaled.height() > target_h:
        crop_x = (scaled.width() - target_w) // 2 if scaled.width() > target_w else 0
        crop_y = (scaled.height() - target_h) // 2 if scaled.height() > target_h else 0
        scaled = scaled.copy(crop_x, crop_y, target_w, target_h)
    blur_max = min(IMAGE_VIEWER_UI_BLUR_MAX_SIZE, max(target_w, target_h))
    return _gaussian_blur_pixmap(
        scaled,
        radius=IMAGE_VIEWER_UI_BLUR_RADIUS,
        max_size=max(blur_max, 96),
        target_size=QSize(target_w, target_h),
    )


def _blur_cache_key(chrome_widget: QWidget, image_label: QWidget) -> Optional[tuple]:
    parsed = _source_rect_for_panel(chrome_widget, image_label)
    if not parsed:
        return None
    orig, src_x, src_y, src_w, src_h = parsed
    return (
        id(orig),
        chrome_widget.width(),
        chrome_widget.height(),
        src_x,
        src_y,
        src_w,
        src_h,
        int(getattr(image_label, "_zoom_factor", 1.0) * 1000),
        getattr(image_label, "_pan_offset", QPoint()).x(),
        getattr(image_label, "_pan_offset", QPoint()).y(),
    )


def repaint_iv_chrome_widgets(parent_window) -> None:
    if not parent_window:
        return
    ctrls = getattr(parent_window, "_image_viewer_controls", None) or {}
    for key in _CHROME_WIDGET_KEYS:
        w = ctrls.get(key)
        if w is not None:
            try:
                w.update()
            except RuntimeError:
                pass


class IVChromeBlurController:
    """Manages interactive fallback + cached blur pixmaps for IV chrome panels."""

    def __init__(
        self,
        dialog,
        parent_window,
        image_label,
        get_mode: Callable[[], str],
    ):
        self._dialog = dialog
        self._parent_window = parent_window
        self._image_label = image_label
        self._get_mode = get_mode
        self._blur_suppressed = False
        self._cache: Dict[int, Tuple[tuple, QPixmap]] = {}
        self._rebuild_timer = QTimer(dialog)
        self._rebuild_timer.setSingleShot(True)
        self._rebuild_timer.timeout.connect(self._on_rebuild_settled)
        self._stagger_prebuild_timer = QTimer(dialog)
        self._stagger_prebuild_timer.setSingleShot(True)
        self._stagger_prebuild_timer.timeout.connect(self._on_stagger_prebuild_tick)
        self._stagger_queue: list = []

    def invalidate_cache(self) -> None:
        self._cache.clear()
        self._stagger_queue.clear()
        self._stagger_prebuild_timer.stop()

    def mark_interactive(self) -> None:
        """Suppress blur during resize; panels fall back to transparent until rebuild settles."""
        if self._get_mode() != IMAGE_VIEWER_UI_BG_BLURRED:
            return
        self._blur_suppressed = True
        self.invalidate_cache()
        self._rebuild_timer.stop()
        repaint_iv_chrome_widgets(self._parent_window)

    def on_panel_geometry_changed(self, delay_ms: int = _REBUILD_SETTLE_MS) -> None:
        if self._get_mode() != IMAGE_VIEWER_UI_BG_BLURRED:
            return
        # Fullscreen transitions: debounce only — keep blur visible; rebuild when layout is final.
        if getattr(self._dialog, "_iv_blur_skip_suppress", False):
            self.schedule_rebuild(min(int(delay_ms), 80))
            return
        self.mark_interactive()
        self.schedule_rebuild(delay_ms)

    def rebuild_now(self) -> None:
        """Prebuild blur caches immediately (e.g. before revealing IV after fullscreen layout)."""
        if self._get_mode() != IMAGE_VIEWER_UI_BG_BLURRED:
            self._blur_suppressed = False
            return
        self._rebuild_timer.stop()
        self._stagger_prebuild_timer.stop()
        self._stagger_queue.clear()
        self._blur_suppressed = False
        if image_viewer_at_home_view(self._image_label):
            self._prune_cache()
            self.prebuild_visible_caches(stagger=False)
        repaint_iv_chrome_widgets(self._parent_window)

    def schedule_rebuild(self, delay_ms: int = _REBUILD_SETTLE_MS) -> None:
        if self._get_mode() != IMAGE_VIEWER_UI_BG_BLURRED:
            self._blur_suppressed = False
            return
        try:
            self._rebuild_timer.start(max(0, int(delay_ms)))
        except Exception:
            self._on_rebuild_settled()

    def notify_view_changed(
        self,
        *,
        interactive: Optional[bool] = None,
        window_moved: bool = False,
    ) -> None:
        if self._get_mode() != IMAGE_VIEWER_UI_BG_BLURRED:
            self._blur_suppressed = False
            return
        if window_moved:
            # Dialog translation only: chrome-to-image mapping unchanged; keep cached blur.
            return
        if interactive is None:
            if image_viewer_at_home_view(self._image_label):
                self.schedule_rebuild(120)
            else:
                self._blur_suppressed = False
                self.invalidate_cache()
                repaint_iv_chrome_widgets(self._parent_window)
            return
        if interactive:
            self._blur_suppressed = False
            self.invalidate_cache()
            repaint_iv_chrome_widgets(self._parent_window)
        else:
            self.schedule_rebuild(120)

    def on_mode_changed(self) -> None:
        self.invalidate_cache()
        self._blur_suppressed = False
        if self._get_mode() == IMAGE_VIEWER_UI_BG_BLURRED:
            img = self._image_label
            if img is not None and hasattr(img, "_update_display"):
                try:
                    img._update_display()
                except Exception:
                    pass
            self.schedule_rebuild(80)
        else:
            repaint_iv_chrome_widgets(self._parent_window)

    def should_paint_blurred(self) -> bool:
        return (
            self._get_mode() == IMAGE_VIEWER_UI_BG_BLURRED
            and not self._blur_suppressed
            and image_viewer_at_home_view(self._image_label)
        )

    def get_blur_pixmap(self, chrome_widget: QWidget) -> Optional[QPixmap]:
        if not self.should_paint_blurred():
            return None
        wid = id(chrome_widget)
        key = _blur_cache_key(chrome_widget, self._image_label)
        if key is None:
            return None
        cached = self._cache.get(wid)
        if cached and cached[0] == key and cached[1] and not cached[1].isNull():
            return cached[1]
        pm = build_iv_chrome_blur_pixmap(chrome_widget, self._image_label)
        if pm.isNull():
            return None
        self._cache[wid] = (key, pm)
        return pm

    def _visible_chrome_widgets(self) -> list:
        widgets = []
        ctrls = getattr(self._parent_window, "_image_viewer_controls", None) or {}
        for name in _CHROME_WIDGET_KEYS:
            w = ctrls.get(name)
            if w is None:
                continue
            try:
                if w.isVisible() and w.width() > 0 and w.height() > 0:
                    widgets.append(w)
            except RuntimeError:
                pass
        return widgets

    def _cache_valid_for_widget(self, chrome_widget: QWidget) -> bool:
        key = _blur_cache_key(chrome_widget, self._image_label)
        if key is None:
            return False
        cached = self._cache.get(id(chrome_widget))
        return bool(
            cached
            and cached[0] == key
            and cached[1]
            and not cached[1].isNull()
        )

    def _prune_cache(self) -> None:
        valid_wids = set()
        ctrls = getattr(self._parent_window, "_image_viewer_controls", None) or {}
        for name in _CHROME_WIDGET_KEYS:
            w = ctrls.get(name)
            if w is not None:
                valid_wids.add(id(w))
        for wid in list(self._cache.keys()):
            if wid not in valid_wids:
                del self._cache[wid]

    def _widgets_needing_prebuild(self) -> list:
        return [w for w in self._visible_chrome_widgets() if not self._cache_valid_for_widget(w)]

    def prebuild_visible_caches(self, *, stagger: bool = True) -> None:
        if not self.should_paint_blurred():
            return
        self._prune_cache()
        pending = self._widgets_needing_prebuild()
        if not pending:
            return
        if stagger and len(pending) > 1:
            self._stagger_queue = list(pending)
            self._stagger_prebuild_timer.start(0)
            return
        for w in pending:
            self.get_blur_pixmap(w)

    def _on_stagger_prebuild_tick(self) -> None:
        if not self.should_paint_blurred():
            self._stagger_queue.clear()
            return
        if not self._stagger_queue:
            return
        w = self._stagger_queue.pop(0)
        try:
            self.get_blur_pixmap(w)
            w.update()
        except RuntimeError:
            pass
        if self._stagger_queue:
            self._stagger_prebuild_timer.start(0)
        else:
            repaint_iv_chrome_widgets(self._parent_window)

    def _on_rebuild_settled(self) -> None:
        if self._get_mode() != IMAGE_VIEWER_UI_BG_BLURRED:
            self._blur_suppressed = False
            repaint_iv_chrome_widgets(self._parent_window)
            return
        self._blur_suppressed = False
        if image_viewer_at_home_view(self._image_label):
            self._prune_cache()
            pending = self._widgets_needing_prebuild()
            if pending:
                self.prebuild_visible_caches(stagger=True)
                if len(pending) <= 1:
                    repaint_iv_chrome_widgets(self._parent_window)
                return
        repaint_iv_chrome_widgets(self._parent_window)


def paint_image_viewer_chrome_panel(
    painter: QPainter,
    chrome_widget: QWidget,
    image_label: QWidget,
    palette: dict,
    controller: Optional[IVChromeBlurController],
    *,
    corner_radius: int = 8,
    transparent_alpha: int = 216,
) -> None:
    """Paint rounded IV chrome: blurred (when idle at home zoom), transparent, or solid."""
    rect = chrome_widget.rect().adjusted(0, 0, -1, -1)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    bg_hex = (palette.get("bg_main", "#2b2b2b") or "#2b2b2b").lstrip("#")[:6]
    try:
        r, g, b = int(bg_hex[0:2], 16), int(bg_hex[2:4], 16), int(bg_hex[4:6], 16)
    except (ValueError, IndexError):
        r, g, b = 0x2B, 0x2B, 0x2B

    mode = IMAGE_VIEWER_UI_BG_TRANSPARENT
    if controller is not None:
        mode = controller._get_mode()

    blur_pm = None
    if controller is not None and mode == IMAGE_VIEWER_UI_BG_BLURRED:
        blur_pm = controller.get_blur_pixmap(chrome_widget)

    if blur_pm is not None and not blur_pm.isNull():
        path = QPainterPath()
        path.addRoundedRect(rect, corner_radius, corner_radius)
        painter.save()
        painter.setClipPath(path)
        painter.drawPixmap(0, 0, blur_pm)
        painter.restore()
        # Blurred: mini/micro-style overlay (70%); transparent mode keeps IV's 85% separately below.
        overlay_a = int(255 * float(MINI_MICRO_PLAYER_OVERLAY_ALPHA))
        painter.setBrush(QBrush(QColor(r, g, b, overlay_a)))
        painter.setPen(QPen(QColor(255, 255, 255, 50), 1))
        painter.drawRoundedRect(rect, corner_radius, corner_radius)
        return

    # Blurred mode while zooming/panning/resizing: fall back to transparent overlay (no per-frame blur).
    paint_mode = mode
    if mode == IMAGE_VIEWER_UI_BG_BLURRED:
        paint_mode = IMAGE_VIEWER_UI_BG_TRANSPARENT

    if paint_mode == IMAGE_VIEWER_UI_BG_SOLID:
        painter.setBrush(QBrush(QColor(r, g, b, 255)))
        painter.setPen(QPen(QColor(255, 255, 255, 80), 1))
    else:
        alpha = transparent_alpha
        if paint_mode == IMAGE_VIEWER_UI_BG_TRANSPARENT and transparent_alpha == 216:
            alpha = int(255 * float(IMAGE_VIEWER_UI_OVERLAY_ALPHA))
        painter.setBrush(QBrush(QColor(r, g, b, alpha)))
        painter.setPen(QPen(QColor(255, 255, 255, 50), 1))
    painter.drawRoundedRect(rect, corner_radius, corner_radius)


class IVChromePanelWidget(QWidget):
    """IV floating panel with reliable paintEvent for blurred/transparent/solid chrome."""

    def __init__(
        self,
        parent=None,
        *,
        image_label=None,
        controller_getter=None,
        palette_getter=None,
        transparent_alpha: int = 216,
    ):
        super().__init__(parent)
        self._iv_image_label = image_label
        self._iv_controller_getter = controller_getter
        self._iv_palette_getter = palette_getter
        self._iv_transparent_alpha = int(transparent_alpha)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setAutoFillBackground(False)

    def paintEvent(self, event):
        painter = QPainter(self)
        controller = self._iv_controller_getter() if self._iv_controller_getter else None
        palette = {}
        if self._iv_palette_getter:
            try:
                palette = self._iv_palette_getter(self) or {}
            except Exception:
                palette = {}
        paint_image_viewer_chrome_panel(
            painter,
            self,
            self._iv_image_label,
            palette,
            controller,
            transparent_alpha=self._iv_transparent_alpha,
        )
        painter.end()
