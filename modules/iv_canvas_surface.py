"""IV canvas subprocess: cover + viz surface (Phase 1)."""

from __future__ import annotations

import logging
import os
import sys
from typing import Any, Callable, NamedTuple, Optional

from PySide6.QtCore import Qt, QTimer, QSize, QPoint, QRect, QEvent, QObject, QRunnable, QThreadPool, Signal
from PySide6.QtGui import QImage, QImageReader, QPixmap, QPainter, QColor, QDragEnterEvent, QDropEvent
from PySide6.QtWidgets import QWidget

from modules.app_constants import APP_DISPLAY_NAME
from modules.iv_canvas_cover import IvCanvasCover, build_cover_display_qimage
from modules.iv_url_loading_overlay import IvUrlLoadingOverlay
from modules.iv_canvas_viz_engine import IvCanvasVizEngine

logger = logging.getLogger("bandcamp.iv_canvas")


class _CoverLoadResult(NamedTuple):
    display: QImage
    source: QImage
    cover_rect: tuple[int, int, int, int]
    fit_contain: bool
    primed_blur_cache: bool


class _IvCoverLoadBridge(QObject):
    """Marshals cover file decode from QThreadPool back onto the subprocess GUI thread."""

    finished = Signal(int, object)  # seq, _CoverLoadResult
    failed = Signal(int)  # seq


class _IvCoverLoadRunnable(QRunnable):
    """Decode + composite cover off the GUI thread for atomic subprocess swap."""

    def __init__(
        self,
        bridge: _IvCoverLoadBridge,
        seq: int,
        path: str,
        *,
        fit_contain: bool,
        label_w: int,
        label_h: int,
        fullscreen: bool,
        letterbox_blur: bool,
    ) -> None:
        super().__init__()
        self._bridge = bridge
        self._seq = seq
        self._path = path
        self._fit_contain = fit_contain
        self._label_w = max(1, int(label_w))
        self._label_h = max(1, int(label_h))
        self._fullscreen = bool(fullscreen)
        self._letterbox_blur = bool(letterbox_blur)

    def run(self) -> None:
        try:
            reader = QImageReader(self._path)
            reader.setAutoTransform(True)
            expected = reader.size()
            img = reader.read()
            if img.isNull():
                self._bridge.failed.emit(self._seq)
                return
            if reader.error() != QImageReader.ImageReaderError.UnknownError:
                self._bridge.failed.emit(self._seq)
                return
            if expected.isValid() and expected.width() > 0 and expected.height() > 0:
                ew, eh = int(expected.width()), int(expected.height())
                if img.width() < int(ew * 0.85) or img.height() < int(eh * 0.85):
                    logger.warning(
                        "IV canvas subprocess: truncated cover decode %dx%d expected %dx%d path=%r",
                        img.width(),
                        img.height(),
                        ew,
                        eh,
                        self._path[:80],
                    )
                    self._bridge.failed.emit(self._seq)
                    return
            use_blur = bool(self._fullscreen and self._letterbox_blur)
            display, capped, cover_rect = build_cover_display_qimage(
                img,
                self._label_w,
                self._label_h,
                fit_contain=bool(self._fit_contain),
                fullscreen=self._fullscreen,
                letterbox_blur=self._letterbox_blur,
            )
            if display.isNull():
                self._bridge.failed.emit(self._seq)
                return
            self._bridge.finished.emit(
                self._seq,
                _CoverLoadResult(
                    display,
                    capped,
                    (
                        int(cover_rect.x()),
                        int(cover_rect.y()),
                        int(cover_rect.width()),
                        int(cover_rect.height()),
                    ),
                    bool(self._fit_contain),
                    use_blur,
                ),
            )
        except Exception:
            try:
                self._bridge.failed.emit(self._seq)
            except Exception:
                pass


class _IvPointerRelayFilter(QObject):
    """Forward canvas mouse moves to the main process for autohide hit-testing."""

    def __init__(
        self,
        callback: Optional[Callable[[int, int], None]],
        interact_callback: Optional[Callable[[], None]] = None,
        *,
        context_menu_callback: Optional[Callable[[int, int], None]] = None,
        blocked_getter: Optional[Callable[[], bool]] = None,
        parent=None,
    ) -> None:
        super().__init__(parent)
        self._callback = callback
        self._interact_callback = interact_callback
        self._context_menu_callback = context_menu_callback
        self._blocked_getter = blocked_getter
        self._right_click_pressed = False

    def _relay_blocked(self) -> bool:
        getter = self._blocked_getter
        if not callable(getter):
            return False
        try:
            return bool(getter())
        except Exception:
            return False

    def eventFilter(self, obj, event) -> bool:
        et = event.type()
        if self._relay_blocked():
            # Keep canvas visible but swallow mouse input while IV menus are open.
            if et in (
                QEvent.Type.MouseButtonPress,
                QEvent.Type.MouseButtonRelease,
                QEvent.Type.MouseButtonDblClick,
            ):
                try:
                    btn = event.button()
                except Exception:
                    btn = None
                if et == QEvent.Type.MouseButtonPress and btn == Qt.MouseButton.RightButton:
                    self._right_click_pressed = True
                elif (
                    et == QEvent.Type.MouseButtonRelease
                    and btn == Qt.MouseButton.RightButton
                    and self._right_click_pressed
                ):
                    self._right_click_pressed = False
                    cb = self._context_menu_callback
                    if callable(cb):
                        try:
                            g = event.globalPosition().toPoint()
                        except Exception:
                            try:
                                g = event.globalPos()
                            except Exception:
                                g = None
                        if g is not None:
                            try:
                                cb(int(g.x()), int(g.y()))
                            except Exception as exc:
                                logger.debug("IV canvas context menu relay failed: %s", exc)
                    else:
                        interact = self._interact_callback
                        if callable(interact):
                            try:
                                interact()
                            except Exception as exc:
                                logger.debug("IV canvas interact relay failed: %s", exc)
                    return True
                interact = self._interact_callback
                if callable(interact):
                    try:
                        interact()
                    except Exception as exc:
                        logger.debug("IV canvas interact relay failed: %s", exc)
                return True
            if et == QEvent.Type.MouseMove:
                return True
            return False
        if et in (QEvent.Type.MouseButtonPress, QEvent.Type.MouseButtonDblClick):
            interact = self._interact_callback
            if callable(interact):
                try:
                    interact()
                except Exception as exc:
                    logger.debug("IV canvas interact relay failed: %s", exc)
        if et != QEvent.Type.MouseMove:
            return False
        callback = self._callback
        if not callable(callback):
            return False
        try:
            g = event.globalPosition().toPoint()
        except Exception:
            try:
                g = event.globalPos()
            except Exception:
                return False
        try:
            callback(int(g.x()), int(g.y()))
        except Exception as exc:
            logger.debug("IV canvas pointer relay failed: %s", exc)
        return False


class IvCanvasSurface(QWidget):
    """Full canvas stack: cover art + viz (runs in the subprocess)."""

    def __init__(self) -> None:
        super().__init__(None)
        self._fullscreen = False
        self._pinned = True
        self._settings: dict[str, Any] = {}
        self._geometry_applied = False
        self._cover_loaded = False
        self._playback = {
            "current_time": 0.0,
            "duration": 0.0,
            "playing": False,
        }
        self._loading = False
        self._applying_remote_geometry = False
        self._geometry_report_callback: Optional[Callable[[dict[str, int | bool]], None]] = None
        self._drag_begin_callback: Optional[Callable[[], None]] = None
        self._drag_end_callback: Optional[Callable[[], None]] = None
        self._url_drop_callback: Optional[Callable[[str], None]] = None
        self._pointer_move_callback: Optional[Callable[[int, int], None]] = None
        self._pan_autohide_suppress_callback: Optional[Callable[[bool], None]] = None
        self._canvas_interact_callback: Optional[Callable[[], None]] = None
        self._context_menu_callback: Optional[Callable[[int, int], None]] = None
        self._fullscreen_toggle_callback: Optional[Callable[[], None]] = None
        self._escape_callback: Optional[Callable[[], None]] = None
        self._hwnd_report_callback: Optional[Callable[[int], None]] = None
        self._escape_shortcut = None
        self._reported_hwnd: Optional[int] = None
        self._chrome_hwnd: Optional[int] = None
        self._pointer_relay_blocked = False
        self._chrome_win32_last_xy: Optional[tuple[int, int]] = None
        self._chrome_hwnd_sync_allowed = False
        self._canvas_win32_drag_active = False
        self._pending_geometry_report: Optional[dict[str, int | bool]] = None
        self._geometry_report_timer: Optional[QTimer] = None
        self._last_remote_geometry: Optional[tuple[int, int, int, int]] = None
        self._last_reported_geometry: Optional[tuple[int, int, int, int]] = None
        self._geometry_echo_tolerance_px = 2
        self._pending_remote_geometry_kw: Optional[dict[str, Any]] = None
        self._geometry_apply_timer = QTimer(self)
        self._geometry_apply_timer.setSingleShot(True)
        self._geometry_apply_timer.timeout.connect(self._flush_coalesced_remote_geometry)
        self.setWindowTitle(f"{APP_DISPLAY_NAME} - Image Viewer Canvas")
        self._apply_window_flags(pinned=True)
        self.setMinimumSize(635, 635)

        # Slim cover: avoid modules.widgets (heavy) on subprocess cold start.
        self.cover = IvCanvasCover(self)
        self.cover.setGeometry(self.rect())
        self.cover._dialog_ref = self
        self.cover._on_window_drag_started = self._on_cover_window_drag_started
        self.cover._on_window_drag_finished = self._on_cover_window_drag_finished
        self.cover._on_pan_autohide_suppress_changed = self._on_cover_pan_autohide_suppress_changed
        self.cover.show()
        self._pointer_relay_filter = _IvPointerRelayFilter(
            None,
            None,
            blocked_getter=lambda: bool(self._pointer_relay_blocked),
            parent=self.cover,
        )
        self.cover.installEventFilter(self._pointer_relay_filter)

        # URL drops land on the cover HWND (separate process); forward to main via IPC.
        self.setAcceptDrops(True)
        self.cover.setAcceptDrops(True)
        self.cover.dragEnterEvent = self.dragEnterEvent  # type: ignore[method-assign]
        self.cover.dragMoveEvent = self.dragMoveEvent  # type: ignore[method-assign]
        self.cover.dropEvent = self.dropEvent  # type: ignore[method-assign]

        self._viz = IvCanvasVizEngine(self, self.cover, settings_getter=lambda: self._settings)
        self._viz.set_playback_getter(lambda: dict(self._playback))
        self._viz.set_loading_getter(lambda: bool(self._loading))
        self._loading_overlay = IvUrlLoadingOverlay(self, draw_dim=True)
        # Loading overlay sits above the cover and is not mouse-transparent.
        self._loading_overlay.setAcceptDrops(True)
        self._loading_overlay.dragEnterEvent = self.dragEnterEvent  # type: ignore[method-assign]
        self._loading_overlay.dragMoveEvent = self.dragMoveEvent  # type: ignore[method-assign]
        self._loading_overlay.dropEvent = self.dropEvent  # type: ignore[method-assign]
        self._cover_load_bridge: Optional[_IvCoverLoadBridge] = None
        self._cover_load_seq = 0
        self._cover_load_inflight_seq = 0
        self._inflight_cover_load_path: Optional[str] = None
        self._cover_load_result_callback: Optional[Callable[[bool, str], None]] = None
        self._canvas_presented_callback: Optional[Callable[[], None]] = None
        self._canvas_presented_sent = False
        self._canvas_presented_pending = False
        self._canvas_presented_gen = 0
        # Gate first map until main reveals chrome (avoids canvas-then-chrome lag).
        self._entry_show_gated = True
        self._entry_show_allowed = False
        self._entry_show_failsafe: Optional[QTimer] = None

    def set_cover_load_result_callback(
        self, callback: Optional[Callable[[bool, str], None]]
    ) -> None:
        self._cover_load_result_callback = callback

    def set_canvas_presented_callback(
        self, callback: Optional[Callable[[], None]]
    ) -> None:
        self._canvas_presented_callback = callback

    def _notify_cover_load_result(self, ok: bool) -> None:
        cb = self._cover_load_result_callback
        path = str(self._inflight_cover_load_path or "")
        if cb is not None:
            try:
                cb(bool(ok), path)
            except Exception:
                pass

    def _reset_entry_show_gate(self) -> None:
        self._entry_show_gated = True
        self._entry_show_allowed = False
        timer = self._entry_show_failsafe
        if timer is not None:
            try:
                timer.stop()
            except Exception:
                pass
            self._entry_show_failsafe = None

    def _reset_canvas_presented_gate(self) -> None:
        self._canvas_presented_sent = False
        self._canvas_presented_pending = False
        self._canvas_presented_gen = int(getattr(self, "_canvas_presented_gen", 0) or 0) + 1

    def _entry_map_blocked(self) -> bool:
        return bool(self._entry_show_gated and not self._entry_show_allowed)

    def _arm_entry_show_failsafe(self) -> None:
        timer = self._entry_show_failsafe
        if timer is None:
            timer = QTimer(self)
            timer.setSingleShot(True)
            timer.timeout.connect(self._entry_show_failsafe_fired)
            self._entry_show_failsafe = timer
        if not timer.isActive():
            timer.start(2000)

    def _entry_show_failsafe_fired(self) -> None:
        if not self._entry_map_blocked():
            return
        logger.debug("IV canvas: entry show failsafe — mapping without chrome ack")
        self.apply_entry_show()

    def apply_entry_show(self) -> None:
        """Map the window after main has revealed chrome (or failsafe)."""
        self._entry_show_allowed = True
        self._entry_show_gated = False
        timer = self._entry_show_failsafe
        if timer is not None:
            try:
                timer.stop()
            except Exception:
                pass
        if self._geometry_applied and self._cover_loaded:
            self._maybe_show(present=False)

    def _schedule_canvas_presented(self, *, force: bool = False) -> None:
        """Ack main once cover+geometry are ready (chrome reveals, then canvas_show)."""
        if force:
            self._canvas_presented_sent = False
            self._canvas_presented_pending = False
            self._canvas_presented_gen = int(getattr(self, "_canvas_presented_gen", 0) or 0) + 1
        if self._canvas_presented_sent or self._canvas_presented_pending:
            return
        if not (self._geometry_applied and self._cover_loaded):
            return
        self._canvas_presented_pending = True
        gen = int(getattr(self, "_canvas_presented_gen", 0) or 0)
        # Immediate — no singleShot lag; canvas stays unmapped until canvas_show.
        self._emit_canvas_presented(gen)

    def _emit_canvas_presented(self, gen: int = 0) -> None:
        if int(gen) != int(getattr(self, "_canvas_presented_gen", 0) or 0):
            return
        self._canvas_presented_pending = False
        if self._canvas_presented_sent:
            return
        if not self._cover_loaded or not self._geometry_applied:
            return
        # When entry-gated, window is intentionally still hidden.
        if not self._entry_map_blocked() and not self.isVisible():
            return
        self._canvas_presented_sent = True
        if self._entry_map_blocked():
            self._arm_entry_show_failsafe()
        cb = self._canvas_presented_callback
        if cb is not None:
            try:
                cb()
            except Exception:
                pass

    def _ensure_cover_load_bridge(self) -> _IvCoverLoadBridge:
        bridge = self._cover_load_bridge
        if bridge is not None:
            return bridge
        bridge = _IvCoverLoadBridge(self)
        self._cover_load_bridge = bridge
        bridge.finished.connect(self._on_cover_load_finished)
        bridge.failed.connect(self._on_cover_load_failed)
        return bridge

    def _next_cover_load_seq(self) -> int:
        seq = int(self._cover_load_seq or 0) + 1
        self._cover_load_seq = seq
        self._cover_load_inflight_seq = seq
        return seq

    def _cancel_cover_load(self) -> None:
        """Drop stale async decodes (nav, clear, or superseded cover IPC)."""
        self._cover_load_seq = int(self._cover_load_seq or 0) + 1
        self._cover_load_inflight_seq = 0

    def _on_cover_load_finished(self, seq: int, result: object) -> None:
        if seq != int(self._cover_load_inflight_seq or 0):
            return
        self._cover_load_inflight_seq = 0
        if not isinstance(result, _CoverLoadResult):
            return
        if result.display is None or result.display.isNull():
            self._notify_cover_load_result(False)
            return
        self._apply_cover_atomic(result)
        self._notify_cover_load_result(True)

    def _on_cover_load_failed(self, seq: int) -> None:
        if seq != int(self._cover_load_inflight_seq or 0):
            return
        self._cover_load_inflight_seq = 0
        logger.warning("IV canvas subprocess: async cover decode failed")
        self._notify_cover_load_result(False)

    def _apply_cover_atomic(self, result: _CoverLoadResult) -> None:
        proxy = _SettingsProxy(self._settings)
        self.cover._fit_contain = result.fit_contain
        self._image_viewer_parent_window = proxy
        self.cover._dialog_ref = self
        self.cover._image_viewer_parent_window = proxy
        self.cover.apply_atomic_swap(
            result.display,
            result.source,
            QRect(*result.cover_rect),
            fit_contain=result.fit_contain,
            primed_blur_cache=result.primed_blur_cache,
        )
        logger.debug(
            "IV canvas subprocess: atomic cover swap display=%dx%d source=%dx%d blur_cache=%s",
            result.display.width(),
            result.display.height(),
            result.source.width(),
            result.source.height(),
            result.primed_blur_cache,
        )
        self._cover_loaded = True
        self.cover.show()
        self._viz.on_resized()
        if self._settings:
            self._viz.apply_settings(self._settings)
        if self._loading:
            self._loading_overlay.raise_()
        else:
            self._viz.show_after_loading()
            self._maybe_show(present=False)
            # Re-ack on each cover apply so mobile→HQ can release a deferred chrome hold.
            self._schedule_canvas_presented(force=True)

    def _apply_cover_pixmap(self, pm: QPixmap, *, fit_contain: bool) -> None:
        proxy = _SettingsProxy(self._settings)
        self.cover._fit_contain = fit_contain
        self._image_viewer_parent_window = proxy
        self.cover._dialog_ref = self
        self.cover._image_viewer_parent_window = proxy
        self.cover.setPixmap(pm)
        self._cover_loaded = True
        self.cover.show()
        self._viz.on_resized()
        if self._settings:
            self._viz.apply_settings(self._settings)
        if self._loading:
            self._loading_overlay.raise_()
        else:
            self._viz.show_after_loading()
            self._maybe_show(present=False)
            self._schedule_canvas_presented(force=True)

    def set_geometry_report_callback(
        self, callback: Optional[Callable[[dict[str, int | bool]], None]]
    ) -> None:
        self._geometry_report_callback = callback

    def set_drag_callbacks(
        self,
        *,
        begin: Optional[Callable[[], None]] = None,
        end: Optional[Callable[[], None]] = None,
    ) -> None:
        self._drag_begin_callback = begin
        self._drag_end_callback = end

    def set_url_drop_callback(self, callback: Optional[Callable[[str], None]]) -> None:
        self._url_drop_callback = callback

    @staticmethod
    def _mime_has_droppable_url(mime) -> bool:
        try:
            if mime is None:
                return False
            if mime.hasUrls():
                return True
            if mime.hasText() and str(mime.text() or "").strip():
                return True
        except Exception:
            return False
        return False

    @staticmethod
    def _extract_url_from_mime(mime) -> str:
        """Best-effort Bandcamp/URL extract (mirrors main-process IV drop parsing)."""
        try:
            if mime is None:
                return ""
            if mime.hasUrls():
                urls = mime.urls()
                if urls:
                    return str(urls[0].toString() or "").strip()
            if mime.hasText():
                text = str(mime.text() or "").strip()
                if not text:
                    return ""
                for line in text.splitlines():
                    line = line.strip()
                    if line:
                        return line
        except Exception:
            return ""
        return ""

    def dragEnterEvent(self, event: QDragEnterEvent) -> None:
        if self._mime_has_droppable_url(event.mimeData()):
            event.acceptProposedAction()
        else:
            event.ignore()

    def dragMoveEvent(self, event) -> None:
        if self._mime_has_droppable_url(event.mimeData()):
            event.acceptProposedAction()
        else:
            event.ignore()

    def dropEvent(self, event: QDropEvent) -> None:
        url = self._extract_url_from_mime(event.mimeData())
        if not url:
            event.ignore()
            return
        event.acceptProposedAction()
        callback = self._url_drop_callback
        if callable(callback):
            try:
                callback(url)
            except Exception as exc:
                logger.debug("IV canvas url drop callback failed: %s", exc)

    def _on_cover_window_drag_started(self) -> None:
        if self._pointer_relay_blocked:
            return
        if self._canvas_drag_win32_enabled() and int(self._chrome_hwnd or 0) > 0:
            self._canvas_win32_drag_active = True
        callback = self._drag_begin_callback
        if callable(callback):
            try:
                callback()
            except Exception as exc:
                logger.debug("IV canvas drag begin callback failed: %s", exc)

    def _on_cover_window_drag_finished(self) -> None:
        if self._pointer_relay_blocked:
            return
        self._canvas_win32_drag_active = False
        self._chrome_win32_last_xy = None
        self._flush_user_geometry_report(force=True)
        callback = self._drag_end_callback
        if callable(callback):
            try:
                callback()
            except Exception as exc:
                logger.debug("IV canvas drag end callback failed: %s", exc)

    def set_pointer_move_callback(
        self, callback: Optional[Callable[[int, int], None]]
    ) -> None:
        self._pointer_move_callback = callback
        self._pointer_relay_filter._callback = callback

    def set_pan_autohide_suppress_callback(
        self, callback: Optional[Callable[[bool], None]]
    ) -> None:
        self._pan_autohide_suppress_callback = callback

    def _on_cover_pan_autohide_suppress_changed(self, active: bool) -> None:
        callback = self._pan_autohide_suppress_callback
        if not callable(callback):
            return
        try:
            callback(bool(active))
        except Exception as exc:
            logger.debug("IV canvas pan suppress callback failed: %s", exc)

    def set_canvas_interact_callback(
        self, callback: Optional[Callable[[], None]]
    ) -> None:
        self._canvas_interact_callback = callback
        self._pointer_relay_filter._interact_callback = callback

    def set_context_menu_callback(
        self, callback: Optional[Callable[[int, int], None]]
    ) -> None:
        self._context_menu_callback = callback
        self.cover._on_context_menu_request = callback
        self._pointer_relay_filter._context_menu_callback = callback

    def set_fullscreen_toggle_callback(
        self, callback: Optional[Callable[[], None]]
    ) -> None:
        self._fullscreen_toggle_callback = callback
        self.cover._on_fullscreen_toggle_request = callback

    def set_escape_callback(self, callback: Optional[Callable[[], None]]) -> None:
        """Esc → IPC close/escape (ApplicationShortcut; best-effort with NOACTIVATE)."""
        self._escape_callback = callback
        try:
            from PySide6.QtGui import QKeySequence, QShortcut
        except Exception:
            return
        sc = self._escape_shortcut
        if sc is None:
            try:
                sc = QShortcut(QKeySequence(Qt.Key.Key_Escape), self)
                sc.setContext(Qt.ShortcutContext.ApplicationShortcut)
                sc.activated.connect(self._on_escape_shortcut)
                self._escape_shortcut = sc
            except Exception:
                self._escape_shortcut = None

    def _on_escape_shortcut(self) -> None:
        cb = self._escape_callback
        if callable(cb):
            try:
                cb()
            except Exception:
                pass

    def is_logical_fullscreen(self) -> bool:
        """True when chrome/host reports IV fullscreen (Win32 sync; Qt state may differ)."""
        return bool(self._fullscreen)

    def set_hwnd_report_callback(
        self, callback: Optional[Callable[[int], None]]
    ) -> None:
        self._hwnd_report_callback = callback
        self._reported_hwnd = None
        self._schedule_hwnd_report()

    def set_chrome_hwnd(self, hwnd: int) -> None:
        handle = int(hwnd or 0)
        if handle <= 0:
            self._chrome_hwnd = None
            self._chrome_win32_last_xy = None
            return
        self._chrome_hwnd = handle
        self._chrome_win32_last_xy = None
        logger.info("IV canvas subprocess cached chrome HWND=%s", handle)

    def set_chrome_hwnd_sync_allowed(self, allowed: bool) -> None:
        self._chrome_hwnd_sync_allowed = bool(allowed)
        if not allowed:
            self._chrome_win32_last_xy = None

    def set_pointer_relay_blocked(self, blocked: bool) -> None:
        self._pointer_relay_blocked = bool(blocked)
        if not blocked:
            self.reset_menu_geometry_state()
            self.set_chrome_hwnd_sync_allowed(False)

    def reset_menu_geometry_state(self) -> None:
        """Drop stale Win32 drag/sync state after IV menus close."""
        self._chrome_win32_last_xy = None
        self._canvas_win32_drag_active = False
        self._pending_geometry_report = None
        timer = self._geometry_report_timer
        if timer is not None and timer.isActive():
            timer.stop()
        cover = getattr(self, "cover", None)
        if cover is None:
            return
        cover._is_window_dragging = False
        cover._window_drag_start_global = None
        cover._dialog_pos_at_drag_start = None
        cover._window_drag_chrome_notified = False
        if getattr(cover, "_pan_delay_timer", None) is not None:
            try:
                cover._pan_delay_timer.stop()
            except Exception:
                pass
        cover._is_panning = False
        cover._click_start_pos = None
        cover._last_pan_point = None
        if hasattr(cover, "_set_pan_autohide_suppress"):
            try:
                cover._set_pan_autohide_suppress(False)
            except Exception:
                pass

    def apply_menu_state(self, open: bool) -> None:
        """Main-process IV menu open/close — keep subprocess drag state in sync."""
        if open:
            self.set_chrome_hwnd_sync_allowed(False)
        else:
            self.reset_menu_geometry_state()
            self.set_chrome_hwnd_sync_allowed(False)

    def apply_shader_resize_pause(self, paused: bool) -> None:
        """Freeze shader GL renders while the main process grip-resizes IV."""
        try:
            self._viz.set_shader_resize_paused(bool(paused))
        except Exception:
            pass

    def _canvas_drag_win32_enabled(self) -> bool:
        try:
            from modules.iv_canvas_startup import iv_canvas_chrome_drag_win32_enabled

            return iv_canvas_chrome_drag_win32_enabled()
        except Exception:
            return False

    def _try_sync_chrome_win32_during_canvas_drag(self) -> bool:
        """Move main-process chrome HWND in lockstep while the user drags the canvas."""
        if not self._chrome_hwnd_sync_allowed:
            return False
        if self._pointer_relay_blocked:
            return False
        if not self._canvas_drag_win32_enabled():
            return False
        if not getattr(self.cover, "_is_window_dragging", False):
            return False
        hwnd = int(self._chrome_hwnd or 0)
        if hwnd <= 0:
            return False
        fg = self.frameGeometry()
        x = int(fg.x())
        y = int(fg.y())
        if self._chrome_win32_last_xy == (x, y):
            return True
        from modules.iv_canvas_win32 import move_canvas_hwnd

        # Canvas frameGeometry is logical; chrome SetWindowPos needs physical.
        if not move_canvas_hwnd(
            hwnd,
            x=x,
            y=y,
            w=int(fg.width()),
            h=int(fg.height()),
            move_only=True,
            widget=self,
        ):
            self._chrome_hwnd = None
            self._chrome_win32_last_xy = None
            return False
        self._chrome_win32_last_xy = (x, y)
        return True

    def _schedule_hwnd_report(self) -> None:
        if sys.platform != "win32":
            return
        QTimer.singleShot(0, self._report_hwnd_if_ready)

    def _report_hwnd_if_ready(self) -> None:
        if sys.platform != "win32" or not self.isVisible():
            return
        callback = self._hwnd_report_callback
        if not callable(callback):
            return
        try:
            hwnd = int(self.winId())
        except Exception:
            return
        if hwnd <= 0 or hwnd == self._reported_hwnd:
            return
        self._reported_hwnd = hwnd
        try:
            callback(hwnd)
        except Exception as exc:
            logger.debug("IV canvas HWND report failed: %s", exc)

    def showEvent(self, event) -> None:
        super().showEvent(event)
        self._schedule_hwnd_report()

    def _frame_geometry_fields(self) -> dict[str, int | bool]:
        fg = self.frameGeometry()
        if self._canvas_drag_win32_enabled():
            fs = bool(self._fullscreen)
        else:
            fs = bool(self.windowState() & Qt.WindowState.WindowFullScreen)
        return {
            "x": int(fg.x()),
            "y": int(fg.y()),
            "w": max(1, int(fg.width())),
            "h": max(1, int(fg.height())),
            "fullscreen": fs,
        }

    def _fields_to_xywh(self, fields: dict[str, int | bool]) -> tuple[int, int, int, int]:
        return (
            int(fields["x"]),
            int(fields["y"]),
            max(1, int(fields["w"])),
            max(1, int(fields["h"])),
        )

    def _geometry_near(
        self,
        a: tuple[int, int, int, int],
        b: tuple[int, int, int, int],
        *,
        tolerance: Optional[int] = None,
    ) -> bool:
        tol = self._geometry_echo_tolerance_px if tolerance is None else tolerance
        return all(abs(a[i] - b[i]) <= tol for i in range(4))

    def _should_report_geometry(self, xywh: tuple[int, int, int, int]) -> bool:
        if self._last_remote_geometry and self._geometry_near(xywh, self._last_remote_geometry):
            return False
        if self._last_reported_geometry and self._geometry_near(xywh, self._last_reported_geometry):
            return False
        return True

    def _report_geometry_if_local(self) -> None:
        if self._pointer_relay_blocked:
            return
        if self._applying_remote_geometry:
            return
        if not self._geometry_applied or not self._cover_loaded:
            return
        if not getattr(self.cover, "_is_window_dragging", False):
            return
        if self._try_sync_chrome_win32_during_canvas_drag():
            return
        callback = self._geometry_report_callback
        if not callable(callback):
            return
        self._pending_geometry_report = self._frame_geometry_fields()
        timer = self._geometry_report_timer
        if timer is None:
            timer = QTimer(self)
            timer.setSingleShot(True)
            timer.timeout.connect(self._flush_geometry_report)
            self._geometry_report_timer = timer
        if not timer.isActive():
            timer.start(16)

    def _flush_geometry_report(self) -> None:
        self._flush_user_geometry_report(force=False)

    def _flush_user_geometry_report(self, *, force: bool) -> None:
        if self._pointer_relay_blocked:
            self._pending_geometry_report = None
            return
        if self._applying_remote_geometry:
            return
        if not self._geometry_applied or not self._cover_loaded:
            return
        if not force and not getattr(self.cover, "_is_window_dragging", False):
            return
        callback = self._geometry_report_callback
        payload = self._pending_geometry_report or self._frame_geometry_fields()
        self._pending_geometry_report = None
        if not callable(callback):
            return
        xywh = self._fields_to_xywh(payload)
        if not self._should_report_geometry(xywh):
            return
        self._last_reported_geometry = xywh
        try:
            callback(payload)
        except Exception as exc:
            logger.debug("IV canvas geometry report failed: %s", exc)

    def _apply_window_flags(self, *, pinned: bool) -> None:
        flags = Qt.WindowType.FramelessWindowHint | Qt.WindowType.Window
        if pinned:
            flags |= Qt.WindowType.WindowStaysOnTopHint
        if self._canvas_drag_win32_enabled():
            flags |= Qt.WindowType.WindowDoesNotAcceptFocus
        self.setWindowFlags(flags)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, True)
        self._schedule_win32_no_activate()

    def _schedule_win32_no_activate(self) -> None:
        if not self._canvas_drag_win32_enabled() or sys.platform != "win32":
            return
        QTimer.singleShot(0, self._apply_win32_no_activate)

    def _apply_win32_no_activate(self) -> None:
        if not self._canvas_drag_win32_enabled() or sys.platform != "win32":
            return
        try:
            hwnd = int(self.winId())
        except Exception:
            return
        if hwnd <= 0:
            return
        try:
            from modules.iv_canvas_win32 import set_window_no_activate, set_window_tool_window

            if set_window_no_activate(hwnd):
                logger.debug("IV canvas WS_EX_NOACTIVATE applied hwnd=%s", hwnd)
            if set_window_tool_window(hwnd):
                logger.debug("IV canvas WS_EX_TOOLWINDOW applied hwnd=%s", hwnd)
        except Exception as exc:
            logger.debug("IV canvas WS_EX_NOACTIVATE/TOOLWINDOW failed: %s", exc)

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self.cover.setGeometry(self.rect())
        self._loading_overlay.setGeometry(self.rect())
        self._viz.on_resized()
        self._report_geometry_if_local()

    def _ensure_win32_topmost_if_pinned(self) -> None:
        """Win32 topmost for canvas when pinned (Qt hint skipped in win32 drag mode)."""
        if not self._pinned or not self._canvas_drag_win32_enabled() or sys.platform != "win32":
            return
        try:
            hwnd = int(self.winId())
        except Exception:
            return
        if hwnd <= 0:
            return
        try:
            from modules.iv_canvas_win32 import bring_window_topmost

            bring_window_topmost(hwnd, activate=False)
        except Exception:
            pass

    def _maybe_show(self, *, present: bool = True) -> None:
        if not (self._geometry_applied and self._cover_loaded):
            return
        if self._entry_map_blocked():
            # Cover+geometry ready — tell main to reveal chrome; stay unmapped until canvas_show.
            if present:
                self._schedule_canvas_presented()
            return
        self.show()
        self._schedule_win32_topmost_if_pinned()
        logger.info(
            "IV canvas subprocess visible (%sx%s at %s,%s)",
            self.width(),
            self.height(),
            self.x(),
            self.y(),
        )
        self._schedule_hwnd_report()
        if present:
            self._schedule_canvas_presented()

    def apply_standby(self) -> None:
        """Hide and reset so the warm pool can reclaim this process for the next IV open."""
        try:
            self._viz.set_shader_resize_paused(False)
        except Exception:
            pass
        try:
            self.hide()
        except Exception:
            pass
        self._geometry_applied = False
        self._cover_loaded = False
        self._reset_canvas_presented_gate()
        self._reset_entry_show_gate()
        self._cancel_cover_load()
        self._fullscreen = False
        self._loading = False
        self._pointer_relay_blocked = False
        self._chrome_hwnd = None
        self._chrome_win32_last_xy = None
        self._chrome_hwnd_sync_allowed = False
        self._canvas_win32_drag_active = False
        self._last_remote_geometry = None
        self._last_reported_geometry = None
        self._reported_hwnd = None
        self.reset_menu_geometry_state()
        try:
            self._loading_overlay.hide_loading()
        except Exception:
            pass
        cover = getattr(self, "cover", None)
        if cover is not None:
            try:
                cover._original_pixmap = None
                cover._fit_contain = False
                cover._zoom_factor = 1.0
                cover._base_zoom_factor = 1.0
                cover._min_zoom = 1.0
                cover._pan_offset = QPoint(0, 0)
                cover._update_display()
            except Exception:
                pass
        try:
            self._viz.hide_for_loading()
        except Exception:
            pass
        logger.info("IV canvas subprocess standby (warm pool)")

    def clear_cover_display(self) -> None:
        """Clear the visible cover without full standby (fresh IV open / warm claim)."""
        self._cancel_cover_load()
        self._cover_loaded = False
        self._reset_canvas_presented_gate()
        self._reset_entry_show_gate()
        cover = getattr(self, "cover", None)
        if cover is not None:
            try:
                cover._original_pixmap = None
                cover._fit_contain = False
                cover._zoom_factor = 1.0
                cover._base_zoom_factor = 1.0
                cover._min_zoom = 1.0
                cover._pan_offset = QPoint(0, 0)
                cover._update_display()
            except Exception:
                pass

    def moveEvent(self, event) -> None:
        super().moveEvent(event)
        if self._try_sync_chrome_win32_during_canvas_drag():
            return
        self._report_geometry_if_local()

    def changeEvent(self, event) -> None:
        super().changeEvent(event)
        if event.type() == QEvent.Type.WindowStateChange:
            self._report_geometry_if_local()

    def apply_geometry(
        self,
        *,
        x: int,
        y: int,
        w: int,
        h: int,
        fullscreen: bool,
        pinned: bool,
        visible: bool,
        position_sync: bool = True,
    ) -> None:
        if getattr(self, "_canvas_win32_drag_active", False):
            return
        self._pending_remote_geometry_kw = {
            "x": int(x),
            "y": int(y),
            "w": int(w),
            "h": int(h),
            "fullscreen": bool(fullscreen),
            "pinned": bool(pinned),
            "visible": bool(visible),
            "position_sync": bool(position_sync),
        }
        timer = self._geometry_apply_timer
        if not timer.isActive():
            self._flush_coalesced_remote_geometry()
            timer.start(16)

    def _flush_coalesced_remote_geometry(self) -> None:
        kw = getattr(self, "_pending_remote_geometry_kw", None)
        if not isinstance(kw, dict):
            return
        self._pending_remote_geometry_kw = None
        self._apply_geometry_impl(**kw)

    def _apply_geometry_impl(
        self,
        *,
        x: int,
        y: int,
        w: int,
        h: int,
        fullscreen: bool,
        pinned: bool,
        visible: bool,
        position_sync: bool = True,
    ) -> None:
        if pinned != self._pinned:
            self._pinned = pinned
            self._apply_window_flags(pinned=pinned)
            self._reported_hwnd = None
            if visible and not self._entry_map_blocked():
                self.show()
        self._fullscreen = bool(fullscreen)
        self._geometry_applied = True
        fg = self.frameGeometry()
        if not position_sync:
            x = int(fg.x())
            y = int(fg.y())
        remote_xywh = (int(x), int(y), max(1, int(w)), max(1, int(h)))
        self._last_remote_geometry = remote_xywh
        fg = self.frameGeometry()
        fs = bool(self.windowState() & Qt.WindowState.WindowFullScreen)
        win32_geo = self._canvas_drag_win32_enabled()
        geom_ok = (
            fg.width() == remote_xywh[2]
            and fg.height() == remote_xywh[3]
            and fg.x() == remote_xywh[0]
            and fg.y() == remote_xywh[1]
        )
        fs_ok = (win32_geo and not fs) or (not win32_geo and fullscreen == fs)
        if (
            visible
            and self.isVisible()
            and pinned == self._pinned
            and fs_ok
            and geom_ok
        ):
            cw, ch = int(self.cover.width()), int(self.cover.height())
            if cw != remote_xywh[2] or ch != remote_xywh[3] or (
                self._fullscreen and not fs
            ):
                self._refresh_cover_layout_for_geometry(
                    fullscreen=bool(fullscreen),
                    frame_wh=(remote_xywh[2], remote_xywh[3]),
                )
            return
        if (
            visible
            and self.isVisible()
            and pinned == self._pinned
            and not fullscreen
            and not fs
            and fg.width() == remote_xywh[2]
            and fg.height() == remote_xywh[3]
            and (fg.x() != remote_xywh[0] or fg.y() != remote_xywh[1])
        ):
            self._applying_remote_geometry = True
            try:
                self.move(remote_xywh[0], remote_xywh[1])
            finally:
                QTimer.singleShot(50, lambda: setattr(self, "_applying_remote_geometry", False))
            return
        self._applying_remote_geometry = True
        try:
            self._apply_remote_frame_geometry(remote_xywh, fullscreen=bool(fullscreen))
            if not visible:
                self.hide()
                return
            self._maybe_show()
            if bool(fullscreen):
                fw, fh = remote_xywh[2], remote_xywh[3]
                QTimer.singleShot(
                    0,
                    lambda w=fw, h=fh: self._refresh_cover_layout_for_geometry(
                        fullscreen=True, frame_wh=(w, h)
                    ),
                )
                QTimer.singleShot(
                    50,
                    lambda w=fw, h=fh: self._refresh_cover_layout_for_geometry(
                        fullscreen=True, frame_wh=(w, h)
                    ),
                )
        finally:
            QTimer.singleShot(50, lambda: setattr(self, "_applying_remote_geometry", False))
            self._schedule_hwnd_report()

    def _apply_remote_frame_geometry(
        self,
        remote_xywh: tuple[int, int, int, int],
        *,
        fullscreen: bool,
    ) -> None:
        x, y, w, h = remote_xywh
        win32_geo = self._canvas_drag_win32_enabled()
        if fullscreen:
            if win32_geo:
                state = self.windowState()
                if state & Qt.WindowState.WindowFullScreen:
                    self.setWindowState(state & ~Qt.WindowState.WindowFullScreen)
                self.setGeometry(int(x), int(y), int(w), int(h))
            else:
                state = self.windowState()
                if not (state & Qt.WindowState.WindowFullScreen):
                    self.setWindowState(state | Qt.WindowState.WindowFullScreen)
        else:
            state = self.windowState()
            if state & Qt.WindowState.WindowFullScreen:
                self.setWindowState(state & ~Qt.WindowState.WindowFullScreen)
            self.setGeometry(int(x), int(y), int(w), int(h))
        self._refresh_cover_layout_for_geometry(
            fullscreen=fullscreen, frame_wh=(int(w), int(h))
        )
        self._schedule_win32_topmost_if_pinned()

    def _schedule_win32_topmost_if_pinned(self) -> None:
        if not self._pinned or not self._canvas_drag_win32_enabled() or sys.platform != "win32":
            return
        self._ensure_win32_topmost_if_pinned()
        QTimer.singleShot(0, self._ensure_win32_topmost_if_pinned)
        QTimer.singleShot(50, self._ensure_win32_topmost_if_pinned)

    def _refresh_cover_layout_for_geometry(
        self,
        *,
        fullscreen: Optional[bool] = None,
        frame_wh: Optional[tuple[int, int]] = None,
    ) -> None:
        fs = bool(self._fullscreen if fullscreen is None else fullscreen)
        if frame_wh:
            fw, fh = int(frame_wh[0]), int(frame_wh[1])
            self.cover.setGeometry(0, 0, max(1, fw), max(1, fh))
        else:
            self.cover.setGeometry(self.rect())
        self.cover._calculate_fill_zoom()
        self.cover._min_zoom = self.cover._base_zoom_factor
        if fs:
            self.cover._zoom_factor = self.cover._base_zoom_factor
            self.cover._pan_offset = QPoint(0, 0)
        self.cover._update_display()
        self._viz.on_resized()

    def apply_settings(self, data: dict[str, Any]) -> None:
        if isinstance(data, dict):
            self._settings.update(data)
        self._viz.apply_settings(self._settings)
        self._viz.on_resized()

    def apply_playback(self, data: dict[str, Any]) -> None:
        if not isinstance(data, dict):
            return
        self._playback["current_time"] = float(data.get("current_time", 0) or 0)
        self._playback["duration"] = float(data.get("duration", 0) or 0)
        self._playback["playing"] = bool(data.get("playing", False))
        self._viz.on_playback_changed()
        if not self._loading:
            self._viz.ensure_animating()

    def apply_loading(self, loading: bool) -> None:
        self._loading = bool(loading)
        try:
            if self._loading:
                if self._cover_loaded:
                    self.cover.show()
                self._viz.hide_for_loading()
                self._loading_overlay.show_loading()
            else:
                self._loading_overlay.hide_loading()
                if self._cover_loaded:
                    self.cover.show()
                self._viz.show_after_loading()
        except Exception:
            pass

    def apply_cover(self, data: dict[str, Any]) -> None:
        path = str(data.get("path") or "").strip()
        if not path or not os.path.isfile(path):
            logger.warning("IV canvas subprocess: cover path missing %r", path)
            return
        fit_contain = bool(data.get("fit_contain", False))
        label_size = self.cover._effective_label_size()
        label_w = max(1, int(label_size.width() or self.width() or 635))
        label_h = max(1, int(label_size.height() or self.height() or 635))
        fullscreen = bool(self._fullscreen)
        letterbox_blur = bool(
            self._settings.get("image_viewer_fullscreen_blurred_letterbox", True)
        )
        self._inflight_cover_load_path = path
        seq = self._next_cover_load_seq()
        bridge = self._ensure_cover_load_bridge()
        QThreadPool.globalInstance().start(
            _IvCoverLoadRunnable(
                bridge,
                seq,
                path,
                fit_contain=fit_contain,
                label_w=label_w,
                label_h=label_h,
                fullscreen=fullscreen,
                letterbox_blur=letterbox_blur,
            )
        )

    def apply_cover_transform(self, data: dict[str, Any]) -> None:
        try:
            if "fullscreen" in data:
                self._fullscreen = bool(data.get("fullscreen"))
            incoming_fs = bool(data.get("fullscreen", self._fullscreen))
            self.cover._fit_contain = bool(data.get("fit_contain", False))
            letterbox = data.get("letterbox_blur")
            if letterbox is not None:
                self._settings["image_viewer_fullscreen_blurred_letterbox"] = bool(letterbox)
            # Never shrink to stale host label dimensions; cover always tracks canvas surface.
            fw, fh = int(self.width()), int(self.height())
            if fw > 0 and fh > 0:
                self.cover.setGeometry(0, 0, fw, fh)
            else:
                self.cover.setGeometry(self.rect())
            self.cover._calculate_fill_zoom()
            self.cover._min_zoom = self.cover._base_zoom_factor
            if incoming_fs:
                self.cover._zoom_factor = self.cover._base_zoom_factor
                self.cover._pan_offset = QPoint(0, 0)
            else:
                host_base = float(data.get("base_zoom", self.cover._base_zoom_factor) or 0)
                host_zoom = float(data.get("zoom", self.cover._zoom_factor))
                if host_base > 0 and abs(host_zoom - host_base) > 1e-6:
                    self.cover._zoom_factor = self.cover._base_zoom_factor * (
                        host_zoom / host_base
                    )
                else:
                    self.cover._zoom_factor = self.cover._base_zoom_factor
                self.cover._pan_offset = QPoint(
                    int(data.get("pan_x", 0)), int(data.get("pan_y", 0))
                )
            self.cover._update_display()
            self._viz.on_resized()
            self._viz.raise_layers()
        except Exception as exc:
            logger.debug("cover transform apply failed: %s", exc)

    def paintEvent(self, event) -> None:
        painter = QPainter(self)
        try:
            painter.fillRect(self.rect(), QColor("#000000"))
        finally:
            painter.end()
        super().paintEvent(event)


class _SettingsProxy:
    """Minimal parent_window stand-in for cover letterbox settings lookup."""

    def __init__(self, settings: dict[str, Any]) -> None:
        self.settings = settings
