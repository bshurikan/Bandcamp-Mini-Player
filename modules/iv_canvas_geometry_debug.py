"""IV canvas geometry instrumentation and runaway-sync watchdog."""

from __future__ import annotations

import logging
import os
import time
from collections import deque
from typing import Deque, Optional

logger = logging.getLogger("bandcamp.iv_canvas")


def _env_truthy(name: str, *, default: bool = False) -> bool:
    raw = os.environ.get(name)
    if raw is None:
        return default
    return str(raw).strip().lower() in ("1", "true", "yes", "on")


def iv_canvas_geometry_debug_enabled() -> bool:
    return _env_truthy("BANDCAMP_IV_GEOMETRY_DEBUG")


def iv_volume_popup_debug_enabled() -> bool:
    if _env_truthy("BANDCAMP_IV_VOLUME_DEBUG"):
        return True
    return iv_canvas_geometry_debug_enabled()


def log_iv_volume_popup(message: str, **fields) -> None:
    if not iv_volume_popup_debug_enabled():
        return
    parts = [str(message)]
    for key, value in fields.items():
        parts.append(f"{key}={value}")
    logger.info("[IV volume] %s", " ".join(parts))


def iv_canvas_geometry_watchdog_enabled() -> bool:
    if _env_truthy("BANDCAMP_IV_GEOMETRY_WATCHDOG", default=False):
        return True
    if os.environ.get("BANDCAMP_IV_GEOMETRY_WATCHDOG", "").strip().lower() in (
        "0",
        "false",
        "no",
        "off",
    ):
        return False
    return iv_canvas_geometry_debug_enabled()


def _watchdog_burst_threshold() -> int:
    try:
        return max(2, int(os.environ.get("BANDCAMP_IV_GEOMETRY_WATCHDOG_BURST", "4")))
    except (TypeError, ValueError):
        return 4


def _watchdog_window_ms() -> int:
    try:
        return max(200, int(os.environ.get("BANDCAMP_IV_GEOMETRY_WATCHDOG_WINDOW_MS", "2000")))
    except (TypeError, ValueError):
        return 2000


def _watchdog_jump_px() -> int:
    try:
        return max(1, int(os.environ.get("BANDCAMP_IV_GEOMETRY_WATCHDOG_JUMP_PX", "80")))
    except (TypeError, ValueError):
        return 80


class IvCanvasGeometryWatchdog:
    """Detect bursts of host→subprocess position sync without an active drag."""

    def __init__(self) -> None:
        self._records: Deque[tuple[float, str, tuple[int, int], tuple[int, int]]] = deque()

    def record_host_sync(
        self,
        *,
        reason: str,
        sent_xy: tuple[int, int],
        live_xy: tuple[int, int],
        wh: tuple[int, int],
        chrome_drag: bool,
        canvas_drag: bool,
        win32: bool,
    ) -> None:
        if not iv_canvas_geometry_watchdog_enabled():
            return
        now = time.monotonic() * 1000.0
        window_ms = _watchdog_window_ms()
        while self._records and now - self._records[0][0] > window_ms:
            self._records.popleft()
        self._records.append((now, str(reason or ""), sent_xy, live_xy))
        if chrome_drag or canvas_drag:
            return
        burst = _watchdog_burst_threshold()
        if len(self._records) < burst:
            return
        reasons = [r[1] for r in self._records]
        first_sent = self._records[0][2]
        last_sent = self._records[-1][2]
        jump = max(abs(last_sent[0] - first_sent[0]), abs(last_sent[1] - first_sent[1]))
        logger.warning(
            "[IV geometry watchdog] burst sync without drag: count=%s win32=%s "
            "jump_px=%s wh=%s reasons=%s sent_first=%s sent_last=%s live=%s",
            len(self._records),
            win32,
            jump,
            wh,
            reasons[-burst:],
            first_sent,
            last_sent,
            live_xy,
        )


_watchdog: Optional[IvCanvasGeometryWatchdog] = None


def iv_geometry_watchdog() -> IvCanvasGeometryWatchdog:
    global _watchdog
    if _watchdog is None:
        _watchdog = IvCanvasGeometryWatchdog()
    return _watchdog


_drift_ctx_last_log_mono: float = 0.0
_drift_ctx_episode_id: int = 0


def reset_chrome_drift_context_episode() -> None:
    """Call after menu-close reconcile so the next drift log starts a new episode."""
    global _drift_ctx_episode_id
    _drift_ctx_episode_id += 1


def widget_has_mouse_grab(widget) -> bool:
    if widget is None:
        return False
    fn = getattr(widget, "hasMouseGrab", None)
    if not callable(fn):
        return False
    try:
        return bool(fn())
    except RuntimeError:
        return False


def widget_release_mouse(widget) -> None:
    if widget is None:
        return
    fn = getattr(widget, "releaseMouse", None)
    if not callable(fn):
        return
    try:
        fn()
    except Exception:
        pass


def _describe_widget(widget) -> str:
    if widget is None:
        return "none"
    try:
        name = widget.objectName() or type(widget).__name__
    except RuntimeError:
        return "destroyed"
    except Exception:
        name = type(widget).__name__
    return str(name)


def collect_chrome_drag_context(parent_window, dialog) -> dict:
    """Snapshot drag/grab state across competing IV move paths."""
    ctx: dict = {
        "strip_offset": None,
        "strip_drag_active": False,
        "controls_grab": False,
        "global_grabber": "none",
        "mouse_buttons": 0,
        "cover_window_drag": False,
        "cover_drag_start": None,
        "progress_dragging": False,
        "progress_grab": False,
        "grip_drag": None,
    }
    if dialog is None:
        return ctx
    try:
        ctx["strip_offset"] = getattr(dialog, "_iv_player_chrome_drag_offset", None)
        ctx["strip_drag_active"] = bool(getattr(dialog, "_iv_chrome_user_drag_active", False))
        ctx["grip_drag"] = getattr(dialog, "_iv_grip_drag", None)
    except Exception:
        pass
    ctrls = getattr(parent_window, "_image_viewer_controls", None) or {} if parent_window else {}
    cw = ctrls.get("controls_widget")
    if cw is not None:
        ctx["controls_grab"] = widget_has_mouse_grab(cw)
    pb = ctrls.get("progress_bar")
    if pb is not None:
        ctx["progress_grab"] = widget_has_mouse_grab(pb)
    try:
        ctx["progress_dragging"] = bool(ctrls.get("progress_dragging", False))
    except Exception:
        pass
    try:
        from PySide6.QtWidgets import QApplication

        grabber = QApplication.mouseGrabber()
        ctx["global_grabber"] = _describe_widget(grabber)
        ctx["mouse_buttons"] = int(QApplication.mouseButtons())
    except Exception:
        pass
    image_label = (
        getattr(parent_window, "_image_viewer_image_label", None) if parent_window else None
    )
    if image_label is None and dialog is not None:
        image_label = getattr(dialog, "_image_viewer_image_label", None)
    if image_label is not None:
        try:
            ctx["cover_window_drag"] = bool(getattr(image_label, "_is_window_dragging", False))
            start = getattr(image_label, "_window_drag_start_global", None)
            if start is not None:
                ctx["cover_drag_start"] = (int(start.x()), int(start.y()))
        except Exception:
            pass
    return ctx


def log_chrome_drag_context(
    *,
    tag: str,
    parent_window,
    dialog,
    live_xy: Optional[tuple[int, int]] = None,
    stable_xy: Optional[tuple[int, int]] = None,
    reason: str = "",
    force: bool = False,
    min_interval_s: float = 2.0,
) -> None:
    """Log competing drag/grab state (strip, cover, progress, global grabber)."""
    if not iv_canvas_geometry_debug_enabled():
        return
    global _drift_ctx_last_log_mono
    now = time.monotonic()
    if not force and (now - _drift_ctx_last_log_mono) < max(0.0, float(min_interval_s)):
        return
    _drift_ctx_last_log_mono = now
    ctx = collect_chrome_drag_context(parent_window, dialog)
    logger.info(
        "[IV geometry] drag ctx tag=%s episode=%s reason=%s live=%s stable=%s "
        "strip_offset=%s strip_active=%s controls_grab=%s global_grabber=%s "
        "mouse_buttons=%s cover_drag=%s cover_start=%s progress_drag=%s "
        "progress_grab=%s grip_drag=%s",
        tag,
        _drift_ctx_episode_id,
        reason or "",
        live_xy,
        stable_xy,
        ctx.get("strip_offset"),
        ctx.get("strip_drag_active"),
        ctx.get("controls_grab"),
        ctx.get("global_grabber"),
        ctx.get("mouse_buttons"),
        ctx.get("cover_window_drag"),
        ctx.get("cover_drag_start"),
        ctx.get("progress_dragging"),
        ctx.get("progress_grab"),
        ctx.get("grip_drag"),
    )


def log_geometry_sync(
    *,
    reason: str,
    sent_xy: tuple[int, int],
    live_xy: tuple[int, int],
    stable_xy: Optional[tuple[int, int]],
    wh: tuple[int, int],
    position_sync: bool,
    chrome_drag: bool,
    canvas_drag: bool,
    win32: bool,
) -> None:
    if not iv_canvas_geometry_debug_enabled():
        return
    logger.debug(
        "[IV geometry] sync reason=%s pos_sync=%s sent=%s live=%s stable=%s wh=%s "
        "chrome_drag=%s canvas_drag=%s win32=%s",
        reason,
        position_sync,
        sent_xy,
        live_xy,
        stable_xy,
        wh,
        chrome_drag,
        canvas_drag,
        win32,
    )
    iv_geometry_watchdog().record_host_sync(
        reason=reason,
        sent_xy=sent_xy,
        live_xy=live_xy,
        wh=wh,
        chrome_drag=chrome_drag,
        canvas_drag=canvas_drag,
        win32=win32,
    )
