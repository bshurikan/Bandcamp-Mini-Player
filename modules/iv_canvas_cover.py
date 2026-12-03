"""Slim IV canvas cover widget for the subprocess.

Avoids importing ``modules.widgets`` (and its heavy dependency graph) so the
canvas cold start only pays for zoom/pan/drag + letterbox blur — not the
full main-process widget stack.
"""

from __future__ import annotations

import logging
from typing import Callable, Optional

from PySide6.QtCore import Qt, QTimer, QSize, QPoint, QRect
from PySide6.QtGui import QPixmap, QImage, QPainter, QCursor
from PySide6.QtWidgets import QLabel

from modules.utils import HQ_ALBUM_VIEWER_MAX_PIXEL_DIM

logger = logging.getLogger("bandcamp.iv_canvas")

# IV subprocess: cap decode/composite source (aligned with HQ album viewer disk cache).
_IV_COVER_MAX_SOURCE_DIM = HQ_ALBUM_VIEWER_MAX_PIXEL_DIM


def _cap_qimage_long_edge(img: QImage, max_dim: int) -> QImage:
    if img.isNull() or max_dim <= 0:
        return img
    w, h = img.width(), img.height()
    if w <= 0 or h <= 0 or max(w, h) <= max_dim:
        return img
    scale = max_dim / max(w, h)
    nw, nh = max(1, int(w * scale)), max(1, int(h * scale))
    return img.scaled(
        nw,
        nh,
        Qt.AspectRatioMode.KeepAspectRatio,
        Qt.TransformationMode.SmoothTransformation,
    )


def _gaussian_blur_qimage(img: QImage, radius=20, max_size=280, target_size=None) -> QImage:
    """Blurred QImage for fullscreen letterbox (thread-safe; no QPixmap)."""
    if img.isNull():
        return QImage()
    if img.format() != QImage.Format.Format_ARGB32 and img.format() != QImage.Format.Format_RGB32:
        img = img.convertToFormat(QImage.Format.Format_ARGB32)
    w, h = img.width(), img.height()
    if w <= 0 or h <= 0:
        return img.copy()
    if max(w, h) > max_size:
        scale = max_size / max(w, h)
        nw, nh = max(1, int(w * scale)), max(1, int(h * scale))
        img = img.scaled(
            nw,
            nh,
            Qt.AspectRatioMode.IgnoreAspectRatio,
            Qt.TransformationMode.SmoothTransformation,
        )
        w, h = img.width(), img.height()
    sigma = max(1.0, min(radius / 2.0, min(w, h) / 8.0))
    try:
        import numpy as np
        from scipy.ndimage import gaussian_filter

        bpl = img.bytesPerLine()
        buf = np.frombuffer(img.constBits(), dtype=np.uint8, count=bpl * h).reshape((h, bpl))
        arr = np.array(buf[:, : w * 4], dtype=np.uint8).reshape((h, w, 4))
        for c in range(4):
            arr[:, :, c] = gaussian_filter(arr[:, :, c], sigma=sigma, mode="nearest")
        arr = np.clip(arr, 0, 255).astype(np.uint8)
        out = QImage(arr.data, w, h, w * 4, QImage.Format.Format_ARGB32).copy()
    except Exception:
        small = img.scaled(
            48,
            48,
            Qt.AspectRatioMode.KeepAspectRatio,
            Qt.TransformationMode.SmoothTransformation,
        )
        out = small.scaled(
            w,
            h,
            Qt.AspectRatioMode.IgnoreAspectRatio,
            Qt.TransformationMode.SmoothTransformation,
        )
    if target_size and (target_size.width() != w or target_size.height() != h):
        out = out.scaled(
            target_size.width(),
            target_size.height(),
            Qt.AspectRatioMode.IgnoreAspectRatio,
            Qt.TransformationMode.SmoothTransformation,
        )
    return out


def build_cover_display_qimage(
    source: QImage,
    label_w: int,
    label_h: int,
    *,
    fit_contain: bool,
    fullscreen: bool,
    letterbox_blur: bool,
    max_source_dim: int = _IV_COVER_MAX_SOURCE_DIM,
) -> tuple[QImage, QImage, QRect]:
    """Build final cover framebuffer off the GUI thread for atomic swap."""
    capped = _cap_qimage_long_edge(source, max_source_dim)
    if capped.isNull() or label_w <= 0 or label_h <= 0:
        return QImage(), capped, QRect()

    sw, sh = capped.width(), capped.height()
    scale_x = label_w / sw
    scale_y = label_h / sh
    if fullscreen:
        label_is_landscape = label_w > label_h
        base_zoom = scale_y if label_is_landscape else scale_x
    elif fit_contain:
        base_zoom = min(scale_x, scale_y)
    else:
        base_zoom = max(scale_x, scale_y)

    scaled_w = max(1, int(sw * base_zoom))
    scaled_h = max(1, int(sh * base_zoom))
    scaled = capped.scaled(
        scaled_w,
        scaled_h,
        Qt.AspectRatioMode.KeepAspectRatio,
        Qt.TransformationMode.SmoothTransformation,
    )

    use_blur = bool(fullscreen and letterbox_blur)
    if use_blur:
        display = _gaussian_blur_qimage(
            capped,
            radius=24,
            max_size=280,
            target_size=QSize(label_w, label_h),
        )
        if display.isNull():
            display = QImage(label_w, label_h, QImage.Format.Format_RGB32)
            display.fill(Qt.GlobalColor.black)
    else:
        display = QImage(label_w, label_h, QImage.Format.Format_RGB32)
        display.fill(Qt.GlobalColor.black)

    center_x = (label_w - scaled.width()) // 2
    center_y = (label_h - scaled.height()) // 2
    painter = QPainter(display)
    painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
    painter.drawImage(center_x, center_y, scaled)
    painter.end()
    return display, capped, QRect(center_x, center_y, scaled.width(), scaled.height())


def _gaussian_blur_pixmap(pixmap, radius=20, max_size=280, target_size=None):
    """Blurred copy for fullscreen letterbox; NumPy/SciPy when available, else scale fallback."""
    if not pixmap or pixmap.isNull():
        return QPixmap()
    img = pixmap.toImage()
    if img.format() != QImage.Format.Format_ARGB32 and img.format() != QImage.Format.Format_RGB32:
        img = img.convertToFormat(QImage.Format.Format_ARGB32)
    w, h = img.width(), img.height()
    if w <= 0 or h <= 0:
        return pixmap.copy()
    if max(w, h) > max_size:
        scale = max_size / max(w, h)
        nw, nh = max(1, int(w * scale)), max(1, int(h * scale))
        img = img.scaled(
            nw,
            nh,
            Qt.AspectRatioMode.IgnoreAspectRatio,
            Qt.TransformationMode.SmoothTransformation,
        )
        w, h = img.width(), img.height()
    sigma = max(1.0, min(radius / 2.0, min(w, h) / 8.0))
    try:
        import numpy as np
        from scipy.ndimage import gaussian_filter

        bpl = img.bytesPerLine()
        buf = np.frombuffer(img.constBits(), dtype=np.uint8, count=bpl * h).reshape((h, bpl))
        arr = np.array(buf[:, : w * 4], dtype=np.uint8).reshape((h, w, 4))
        for c in range(4):
            arr[:, :, c] = gaussian_filter(arr[:, :, c], sigma=sigma, mode="nearest")
        arr = np.clip(arr, 0, 255).astype(np.uint8)
        out = QImage(arr.data, w, h, w * 4, QImage.Format.Format_ARGB32).copy()
        result = QPixmap.fromImage(out)
    except Exception:
        small = pixmap.scaled(
            48,
            48,
            Qt.AspectRatioMode.KeepAspectRatio,
            Qt.TransformationMode.SmoothTransformation,
        )
        result = small.scaled(
            w,
            h,
            Qt.AspectRatioMode.IgnoreAspectRatio,
            Qt.TransformationMode.SmoothTransformation,
        )
    if target_size and (target_size.width() != w or target_size.height() != h):
        result = result.scaled(
            target_size.width(),
            target_size.height(),
            Qt.AspectRatioMode.IgnoreAspectRatio,
            Qt.TransformationMode.SmoothTransformation,
        )
    return result


class IvCanvasCover(QLabel):
    """Subprocess cover: pan/zoom/window-drag without importing widgets.py."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self._cover_rect = None
        self._original_pixmap = None
        self._zoom_factor = 1.0
        self._base_zoom_factor = 1.0
        self._pan_offset = QPoint(0, 0)
        self._last_pan_point = None
        self._is_panning = False
        self._min_zoom = 1.0
        self._max_zoom = 5.0
        self._zoom_level = 1
        self._click_start_pos = None
        self._drag_threshold = 5
        self._pan_delay_timer = QTimer(self)
        self._pan_delay_timer.setSingleShot(True)
        self._pan_delay_timer.timeout.connect(self._enable_panning)
        self._pan_delay_ms = 150
        self._is_window_dragging = False
        self._window_drag_start_global = None
        self._dialog_pos_at_drag_start = None
        self._window_drag_chrome_notified = False
        self._pan_autohide_suppress_active = False
        self._on_window_drag_started = None
        self._on_window_drag_finished = None
        self._dialog_ref = None
        self._image_viewer_parent_window = None
        self._fit_contain = False
        self._pending_fullscreen_toggle_after_release = False
        self._right_click_pressed = False
        self._on_context_menu_request: Optional[Callable[[int, int], None]] = None
        self._on_fullscreen_toggle_request: Optional[Callable[[], None]] = None
        self._arrow_pan_px = 48
        self.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.setMouseTracking(True)
        self.setFocusPolicy(Qt.FocusPolicy.WheelFocus)

    def _run_deferred_fullscreen_toggle(self):
        req = getattr(self, "_on_fullscreen_toggle_request", None)
        if callable(req):
            try:
                req()
            except Exception:
                pass
            return
        dlg = getattr(self, "_dialog_ref", None)
        if dlg is None:
            return
        try:
            if not dlg.isVisible():
                return
        except RuntimeError:
            return
        try:
            dlg._iv_fullscreen_from_canvas = True
        except Exception:
            pass
        toggle_fn = getattr(dlg, "_toggle_fullscreen", None)
        if not callable(toggle_fn):
            return
        try:
            toggle_fn()
        except Exception:
            pass

    def _maybe_run_pending_fullscreen_toggle_on_release(self, button) -> bool:
        if not self._pending_fullscreen_toggle_after_release:
            return False
        if button not in (Qt.MouseButton.LeftButton, Qt.MouseButton.MiddleButton):
            return False
        self._pending_fullscreen_toggle_after_release = False
        QTimer.singleShot(0, self._run_deferred_fullscreen_toggle)
        return True

    def _is_viewer_fullscreen(self) -> bool:
        dlg = getattr(self, "_dialog_ref", None)
        if dlg is not None:
            try:
                if bool(dlg.windowState() & Qt.WindowState.WindowFullScreen):
                    return True
            except RuntimeError:
                pass
            if bool(getattr(dlg, "_fullscreen", False)):
                return True
        label_size = self.size()
        if label_size.width() <= 0 or label_size.height() <= 0:
            return False
        try:
            from PySide6.QtGui import QGuiApplication

            screen = QGuiApplication.primaryScreen()
        except Exception:
            screen = None
        if screen is not None:
            try:
                screen_size = screen.geometry().size()
                width_match = abs(label_size.width() - screen_size.width()) < 20
                height_match = abs(label_size.height() - screen_size.height()) < 20
                if width_match and height_match:
                    return True
            except Exception:
                pass
        return False

    def _effective_label_size(self) -> QSize:
        label_size = self.size()
        dlg = getattr(self, "_dialog_ref", None)
        if dlg is not None and bool(getattr(dlg, "_fullscreen", False)):
            try:
                fw = int(dlg.width())
                fh = int(dlg.height())
            except Exception:
                fw, fh = 0, 0
            if fw > 0 and fh > 0 and (
                fw != label_size.width() or fh != label_size.height()
            ):
                return QSize(fw, fh)
        return label_size

    def setPixmap(self, pixmap):  # noqa: N802 — Qt API
        self._original_pixmap = pixmap
        self._calculate_fill_zoom()
        self._zoom_factor = self._base_zoom_factor
        self._zoom_level = 1
        self._pan_offset = QPoint(0, 0)
        self._min_zoom = self._base_zoom_factor
        self._update_display()

    def apply_atomic_swap(
        self,
        display: QImage,
        capped_source: QImage,
        cover_rect: QRect,
        *,
        fit_contain: bool,
        primed_blur_cache: bool = False,
    ) -> None:
        """Swap pre-built display framebuffer without synchronous _update_display()."""
        if display.isNull():
            return
        self._fit_contain = fit_contain
        self._original_pixmap = (
            QPixmap.fromImage(capped_source) if not capped_source.isNull() else QPixmap()
        )
        self._calculate_fill_zoom()
        self._zoom_factor = self._base_zoom_factor
        self._zoom_level = 1
        self._pan_offset = QPoint(0, 0)
        self._min_zoom = self._base_zoom_factor
        self._cover_rect = cover_rect
        label_size = self._effective_label_size()
        if primed_blur_cache and not self._original_pixmap.isNull():
            display_pm = QPixmap.fromImage(display)
            self._blurred_letterbox_cache = display_pm.copy()
            self._blurred_letterbox_cache_key = (
                id(self._original_pixmap),
                label_size.width(),
                label_size.height(),
            )
        else:
            self._blurred_letterbox_cache = None
            self._blurred_letterbox_cache_key = None
        super().setPixmap(QPixmap.fromImage(display))

    def _calculate_fill_zoom(self) -> None:
        if not self._original_pixmap or self._original_pixmap.isNull():
            self._base_zoom_factor = 1.0
            return
        label_size = self._effective_label_size()
        if label_size.width() <= 0 or label_size.height() <= 0:
            self._base_zoom_factor = 1.0
            return
        pixmap_size = self._original_pixmap.size()
        scale_x = label_size.width() / pixmap_size.width()
        scale_y = label_size.height() / pixmap_size.height()
        is_fullscreen = self._is_viewer_fullscreen()
        if is_fullscreen:
            label_is_landscape = label_size.width() > label_size.height()
            self._base_zoom_factor = scale_y if label_is_landscape else scale_x
        elif getattr(self, "_fit_contain", False):
            self._base_zoom_factor = min(scale_x, scale_y)
        else:
            self._base_zoom_factor = max(scale_x, scale_y)

    def _update_display(self) -> None:
        if not self._original_pixmap or self._original_pixmap.isNull():
            self._cover_rect = self.rect()
            super().setPixmap(QPixmap())
            return

        label_size = self._effective_label_size()
        if label_size.width() > 0 and label_size.height() > 0:
            old_base_zoom = self._base_zoom_factor
            self._calculate_fill_zoom()
            if old_base_zoom > 0 and self._base_zoom_factor != old_base_zoom:
                zoom_ratio = self._zoom_factor / old_base_zoom
                self._zoom_factor = self._base_zoom_factor * zoom_ratio
                self._min_zoom = self._base_zoom_factor

        if self._zoom_factor < self._min_zoom:
            self._zoom_factor = self._min_zoom
            self._pan_offset = QPoint(0, 0)

        scaled_size = QSize(
            int(self._original_pixmap.width() * self._zoom_factor),
            int(self._original_pixmap.height() * self._zoom_factor),
        )
        scaled_pixmap = self._original_pixmap.scaled(
            scaled_size,
            Qt.AspectRatioMode.KeepAspectRatio,
            Qt.TransformationMode.SmoothTransformation,
        )
        if label_size.width() <= 0 or label_size.height() <= 0:
            label_size = scaled_pixmap.size()

        is_fullscreen = self._is_viewer_fullscreen()
        use_blurred_letterbox = False
        if is_fullscreen and getattr(self, "_dialog_ref", None):
            parent_win = getattr(self, "_image_viewer_parent_window", None)
            if parent_win is None:
                parent_win = getattr(self._dialog_ref, "_image_viewer_parent_window", None)
            if parent_win and getattr(parent_win, "settings", None):
                use_blurred_letterbox = parent_win.settings.get(
                    "image_viewer_fullscreen_blurred_letterbox", True
                )

        if use_blurred_letterbox and self._original_pixmap and not self._original_pixmap.isNull():
            cache_key = (id(self._original_pixmap), label_size.width(), label_size.height())
            cached = getattr(self, "_blurred_letterbox_cache", None)
            cache_key_ok = getattr(self, "_blurred_letterbox_cache_key", None) == cache_key
            if cached and not cached.isNull() and cache_key_ok and cached.size() == label_size:
                display_pixmap = cached.copy()
            else:
                display_pixmap = _gaussian_blur_pixmap(
                    self._original_pixmap,
                    radius=24,
                    max_size=280,
                    target_size=label_size,
                )
                if display_pixmap.isNull():
                    display_pixmap = QPixmap(label_size)
                    display_pixmap.fill(Qt.GlobalColor.black)
                else:
                    self._blurred_letterbox_cache = display_pixmap.copy()
                    self._blurred_letterbox_cache_key = cache_key
        else:
            display_pixmap = QPixmap(label_size)
            display_pixmap.fill(Qt.GlobalColor.black)
            if getattr(self, "_blurred_letterbox_cache_key", None) is not None:
                self._blurred_letterbox_cache = None
                self._blurred_letterbox_cache_key = None

        painter = QPainter(display_pixmap)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        center_x = (label_size.width() - scaled_pixmap.width()) // 2
        center_y = (label_size.height() - scaled_pixmap.height()) // 2

        _last_fs = getattr(self, "_image_viewer_was_fullscreen", False)
        if _last_fs and not is_fullscreen:
            self._fullscreen_pan_reset_done = False
        self._image_viewer_was_fullscreen = is_fullscreen

        if is_fullscreen and self._zoom_factor == self._min_zoom:
            self._pan_offset = QPoint(0, 0)
            x = center_x
            y = center_y
        else:
            if is_fullscreen and self._zoom_factor > self._min_zoom:
                if not getattr(self, "_fullscreen_pan_reset_done", False):
                    self._pan_offset = QPoint(0, 0)
                    self._fullscreen_pan_reset_done = True
            x = center_x + self._pan_offset.x()
            y = center_y + self._pan_offset.y()
            rw = label_size.width() - scaled_pixmap.width()
            rh = label_size.height() - scaled_pixmap.height()
            if rw <= 0:
                x = max(rw, min(x, 0))
            else:
                x = max(0, min(x, rw))
            if rh <= 0:
                y = max(rh, min(y, 0))
            else:
                y = max(0, min(y, rh))
            self._pan_offset = QPoint(x - center_x, y - center_y)

        self._cover_rect = QRect(x, y, scaled_pixmap.width(), scaled_pixmap.height())
        painter.drawPixmap(x, y, scaled_pixmap)
        painter.end()
        super().setPixmap(display_pixmap)

    def get_cover_rect(self) -> QRect:
        return getattr(self, "_cover_rect", None) or self.rect()

    def _apply_zoom_at_anchor(self, new_zoom: float, mouse_pos: QPoint) -> None:
        if not self._original_pixmap or self._original_pixmap.isNull():
            return
        old_zoom = self._zoom_factor
        self._zoom_factor = max(self._min_zoom, min(self._max_zoom, new_zoom))
        if self._zoom_factor == self._min_zoom:
            self._pan_offset = QPoint(0, 0)
        if self._zoom_factor == old_zoom:
            return
        label_center = QPoint(self.width() // 2, self.height() // 2)
        if self._is_viewer_fullscreen():
            mouse_offset = QPoint(0, 0)
        else:
            mouse_offset = mouse_pos - label_center
        zoom_ratio = self._zoom_factor / old_zoom
        self._pan_offset = QPoint(
            int((self._pan_offset.x() - mouse_offset.x()) * zoom_ratio + mouse_offset.x()),
            int((self._pan_offset.y() - mouse_offset.y()) * zoom_ratio + mouse_offset.y()),
        )
        self._update_display()

    def wheelEvent(self, event) -> None:
        if not self._original_pixmap or self._original_pixmap.isNull():
            return
        mouse_pos = event.position().toPoint()
        zoom_delta = event.angleDelta().y() / 120.0
        new_zoom = self._zoom_factor * (1.0 + zoom_delta * 0.1)
        self._apply_zoom_at_anchor(new_zoom, mouse_pos)
        if self._is_zoomed_in():
            self.setFocus(Qt.FocusReason.MouseFocusReason)

    def keyPressEvent(self, event) -> None:
        if not self._is_zoomed_in():
            super().keyPressEvent(event)
            return
        if event.modifiers() & (
            Qt.KeyboardModifier.ControlModifier
            | Qt.KeyboardModifier.AltModifier
            | Qt.KeyboardModifier.MetaModifier
        ):
            super().keyPressEvent(event)
            return
        k = event.key()
        if k not in (
            Qt.Key.Key_Left,
            Qt.Key.Key_Right,
            Qt.Key.Key_Up,
            Qt.Key.Key_Down,
        ):
            super().keyPressEvent(event)
            return
        step = self._arrow_pan_px
        if event.modifiers() & Qt.KeyboardModifier.ShiftModifier:
            step *= 3
        if k == Qt.Key.Key_Left:
            delta = QPoint(step, 0)
        elif k == Qt.Key.Key_Right:
            delta = QPoint(-step, 0)
        elif k == Qt.Key.Key_Up:
            delta = QPoint(0, step)
        else:
            delta = QPoint(0, -step)
        self._pan_offset += delta
        self._update_display()
        event.accept()

    def _is_zoomed_in(self) -> bool:
        return (
            self._original_pixmap is not None
            and not self._original_pixmap.isNull()
            and self._zoom_factor > self._min_zoom
        )

    def reset_view(self) -> None:
        self._zoom_level = 1
        self._zoom_factor = self._base_zoom_factor
        self._pan_offset = QPoint(0, 0)
        self._update_display()

    def reset_view_or_toggle_fullscreen(self) -> None:
        if self._is_zoomed_in():
            self.reset_view()
            return
        self._pending_fullscreen_toggle_after_release = True

    def _request_context_menu(self, global_pos: QPoint) -> None:
        req = getattr(self, "_on_context_menu_request", None)
        if not callable(req):
            return
        try:
            req(int(global_pos.x()), int(global_pos.y()))
        except Exception:
            pass

    def _set_pan_autohide_suppress(self, active: bool) -> None:
        """Tell main process to ignore autohide hotspots during zoomed drag-pan."""
        want = bool(active)
        if want == bool(getattr(self, "_pan_autohide_suppress_active", False)):
            return
        self._pan_autohide_suppress_active = want
        cb = getattr(self, "_on_pan_autohide_suppress_changed", None)
        if not callable(cb):
            return
        try:
            cb(want)
        except Exception:
            pass

    def mousePressEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.RightButton:
            self._right_click_pressed = True
            event.accept()
            return
        if event.button() == Qt.MouseButton.MiddleButton:
            self.reset_view_or_toggle_fullscreen()
            event.accept()
            return
        if event.button() == Qt.MouseButton.LeftButton:
            self._click_start_pos = event.position().toPoint()
            self._last_pan_point = event.position().toPoint()
            if self._pan_delay_timer:
                self._pan_delay_timer.stop()
            if self._is_zoomed_in():
                self._is_panning = False
                self._is_window_dragging = False
                self._set_pan_autohide_suppress(True)
                self._pan_delay_timer.start(self._pan_delay_ms)
                self.setCursor(Qt.CursorShape.ClosedHandCursor)
                self.setFocus(Qt.FocusReason.MouseFocusReason)
            else:
                self._is_panning = False
                self._is_window_dragging = False
                self._window_drag_chrome_notified = False
                dialog_ref = getattr(self, "_dialog_ref", None)
                # Main-process offload chrome sets _iv_canvas_offload_active and disables
                # window-drag on its cover; the subprocess surface must keep drag enabled.
                if (
                    not self._is_viewer_fullscreen()
                    and dialog_ref is not None
                    and not getattr(dialog_ref, "_iv_canvas_offload_active", False)
                ):
                    self._window_drag_start_global = event.globalPosition().toPoint()
                    self._dialog_pos_at_drag_start = dialog_ref.pos()
                else:
                    self._window_drag_start_global = None
                    self._dialog_pos_at_drag_start = None
                self.setCursor(Qt.CursorShape.ArrowCursor)

    def mouseDoubleClickEvent(self, event) -> None:
        try:
            if event.button() == Qt.MouseButton.LeftButton:
                if self._pan_delay_timer:
                    self._pan_delay_timer.stop()
                self._is_panning = False
                self._click_start_pos = None
                self._last_pan_point = None
                self.setCursor(Qt.CursorShape.ArrowCursor)
                self.reset_view_or_toggle_fullscreen()
                event.accept()
                return
        except Exception:
            pass
        try:
            super().mouseDoubleClickEvent(event)
        except Exception:
            pass

    def _enable_panning(self) -> None:
        if self._click_start_pos is not None and self._last_pan_point is not None:
            current_pos = self.mapFromGlobal(QCursor.pos())
            move_distance = (current_pos - self._click_start_pos).manhattanLength()
            if move_distance > self._drag_threshold:
                self._is_panning = True
                self._last_pan_point = current_pos

    def mouseMoveEvent(self, event) -> None:
        current_global = event.globalPosition().toPoint()
        current_pos = event.position().toPoint()
        dialog_ref = getattr(self, "_dialog_ref", None)
        if dialog_ref is not None and getattr(dialog_ref, "_iv_canvas_offload_active", False):
            self._is_window_dragging = False
            self._window_drag_start_global = None
            self._dialog_pos_at_drag_start = None
            self._window_drag_chrome_notified = False
        elif (
            not self._is_zoomed_in()
            and not self._is_viewer_fullscreen()
            and self._window_drag_start_global is not None
            and dialog_ref is not None
        ):
            move_distance = (current_global - self._window_drag_start_global).manhattanLength()
            started = getattr(self, "_on_window_drag_started", None)
            hide_threshold = 1 if callable(started) else (self._drag_threshold + 1)
            if (
                not self._window_drag_chrome_notified
                and move_distance >= hide_threshold
                and callable(started)
            ):
                started()
                self._window_drag_chrome_notified = True
            if not self._is_window_dragging and move_distance > self._drag_threshold:
                self._is_window_dragging = True
                if self._pan_delay_timer:
                    self._pan_delay_timer.stop()
                self.setCursor(Qt.CursorShape.SizeAllCursor)
            if self._is_window_dragging and self._dialog_pos_at_drag_start is not None:
                delta = current_global - self._window_drag_start_global
                dialog_ref.move(
                    self._dialog_pos_at_drag_start.x() + delta.x(),
                    self._dialog_pos_at_drag_start.y() + delta.y(),
                )
            return

        if self._click_start_pos is not None:
            move_distance = (current_pos - self._click_start_pos).manhattanLength()
            if move_distance > self._drag_threshold * 2:
                if self._pan_delay_timer:
                    self._pan_delay_timer.stop()
                self._is_panning = True

        if self._is_panning and self._last_pan_point:
            delta = current_pos - self._last_pan_point
            self._pan_offset += delta
            self._last_pan_point = current_pos
            self._update_display()

    def mouseReleaseEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.RightButton:
            if self._right_click_pressed:
                self._right_click_pressed = False
                try:
                    g = event.globalPosition().toPoint()
                except Exception:
                    g = event.globalPos()
                self._request_context_menu(g)
            event.accept()
            return
        if event.button() == Qt.MouseButton.LeftButton:
            self._maybe_run_pending_fullscreen_toggle_on_release(event.button())
            was_window_dragging = self._is_window_dragging
            chrome_hide_notified = bool(getattr(self, "_window_drag_chrome_notified", False))
            if self._pan_delay_timer:
                self._pan_delay_timer.stop()
            self._set_pan_autohide_suppress(False)
            self._is_panning = False
            self._is_window_dragging = False
            self._window_drag_start_global = None
            self._dialog_pos_at_drag_start = None
            self._last_pan_point = None
            self._click_start_pos = None
            self._window_drag_chrome_notified = False
            self.setCursor(Qt.CursorShape.ArrowCursor)
            if (was_window_dragging or chrome_hide_notified) and callable(
                getattr(self, "_on_window_drag_finished", None)
            ):
                self._on_window_drag_finished()
            return
        if event.button() == Qt.MouseButton.MiddleButton:
            if self._maybe_run_pending_fullscreen_toggle_on_release(event.button()):
                event.accept()
                return
        try:
            super().mouseReleaseEvent(event)
        except Exception:
            pass

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self._update_display()
