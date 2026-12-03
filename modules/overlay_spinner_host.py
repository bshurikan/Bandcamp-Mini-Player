"""Host for the off-process loading spinner (main GUI side).

Starts the packaged player exe with ``--overlay-spinner`` (frozen) or
``python bandcamp_pl_gui.py --overlay-spinner`` (dev), then drives it with JSON-lines on stdin.
Falls back to in-process overlay animation when the child cannot start.

Bridge with in-process chrome until the child acks ``overlay_spinner_shown``, then the
cover goes black-only and only the click-through TOPMOST child paints the spinner.
Hide the cover first; never SetParent into it (Qt paints over WS_CHILD / blocked clicks).
"""

from __future__ import annotations

import json
import logging
import re
import sys
from pathlib import Path
from typing import TYPE_CHECKING, Any, Optional

from PySide6.QtCore import QObject, QProcess, QRect, QTimer
from PySide6.QtWidgets import QWidget

from modules.overlay_spinner_window import center_chrome_rect

if TYPE_CHECKING:
    pass

logger = logging.getLogger(__name__)

# Soft kill switch if the child window regresses again.
OFFPROCESS_SPINNER_ENABLED = True

_HWND_RE = re.compile(r"\bhwnd=(\d+)\b")


def _resolve_overlay_spinner_launch(install_root: Path) -> tuple[str, list[str]]:
    root = install_root.resolve()
    if getattr(sys, "frozen", False):
        return str(Path(sys.executable).resolve()), ["--overlay-spinner"]
    main_script = root / "bandcamp_pl_gui.py"
    if main_script.is_file():
        return str(Path(sys.executable).resolve()), [str(main_script), "--overlay-spinner"]
    return str(Path(sys.executable).resolve()), ["-m", "modules.overlay_spinner_main"]


class OverlaySpinnerHost(QObject):
    """Owns the spinner child process for a PlayerWindow."""

    def __init__(self, parent_window: QWidget) -> None:
        super().__init__(parent_window)
        self._win = parent_window
        self._proc: Optional[QProcess] = None
        self._ready = False
        # Fail closed when the feature is disabled so all callers use in-process chrome.
        self._failed = not OFFPROCESS_SPINNER_ENABLED
        self._visible = False
        self._pending: Optional[dict[str, Any]] = None
        self._last_geom: Optional[tuple[int, int, int, int]] = None
        self._awaiting_live_notify = False
        self._external_cover: Optional[QWidget] = None
        self._external_owner_hwnd: Optional[int] = None
        # Child spinner HWND — host SetWindowPos during parent drag (same idea as IV canvas).
        self._spinner_hwnd: Optional[int] = None
        self._win32_last_xywh: Optional[tuple[int, int, int, int]] = None
        self._status_compact = False
        self._move_timer = QTimer(self)
        self._move_timer.setSingleShot(True)
        self._move_timer.setInterval(33)
        self._move_timer.timeout.connect(self._flush_pending_move)
        # A few one-shot raises after show (startup QSS storms) — not a repeating TOPMOST pulse
        # (that made the arc feel stiff / stuttery).
        self._raise_burst_left = 0
        self._raise_burst_timer = QTimer(self)
        self._raise_burst_timer.setSingleShot(True)
        self._raise_burst_timer.timeout.connect(self._raise_burst_tick)

    @property
    def active(self) -> bool:
        """True when the off-process spinner is live and should own chrome painting."""
        return bool(
            OFFPROCESS_SPINNER_ENABLED
            and self._ready
            and self._proc is not None
            and not self._failed
        )

    @property
    def failed(self) -> bool:
        return bool(self._failed) or not OFFPROCESS_SPINNER_ENABLED

    def ensure_started(self) -> bool:
        if not OFFPROCESS_SPINNER_ENABLED:
            self._failed = True
            return False
        if self._failed:
            return False
        if self._proc is not None:
            try:
                from PySide6.QtCore import QProcess as _QP

                if self._proc.state() != _QP.ProcessState.NotRunning:
                    return True
            except Exception:
                pass
            self._proc = None
            self._ready = False
        if getattr(sys, "frozen", False):
            install_root = Path(sys.executable).resolve().parent
        else:
            install_root = Path(__file__).resolve().parent.parent
        program, args = _resolve_overlay_spinner_launch(install_root)
        proc = QProcess(self)
        proc.setProgram(program)
        proc.setArguments(args)
        try:
            proc.setWorkingDirectory(str(install_root))
        except Exception:
            pass
        proc.setProcessChannelMode(QProcess.ProcessChannelMode.SeparateChannels)
        proc.readyReadStandardOutput.connect(self._on_stdout)
        proc.readyReadStandardError.connect(self._on_stderr)
        proc.finished.connect(self._on_finished)
        proc.errorOccurred.connect(self._on_error)
        self._proc = proc
        self._ready = False
        proc.start()
        QTimer.singleShot(4000, self._start_timeout)
        logger.info("[OverlaySpinner] launching %s %s", program, args)
        return True

    def _start_timeout(self) -> None:
        if self._ready or self._failed:
            return
        if self._proc is None:
            self._failed = True
            self._request_inprocess_fallback()
            return
        from PySide6.QtCore import QProcess as _QP

        try:
            if self._proc.state() == _QP.ProcessState.Running:
                self._ready = True
                if self._pending:
                    self._send(self._pending)
                    self._pending = None
                    self._awaiting_live_notify = True
                return
        except Exception:
            pass
        logger.warning("[OverlaySpinner] start timeout — falling back to in-process spinner")
        self._failed = True
        was_visible = self._visible
        self._kill_proc()
        if was_visible:
            self._request_inprocess_fallback()

    def _request_inprocess_fallback(self) -> None:
        self._visible = False
        self._awaiting_live_notify = False
        self._raise_burst_timer.stop()
        self._raise_burst_left = 0
        win = self._win
        if win is None:
            return
        try:
            if hasattr(win, "_on_overlay_spinner_fallback"):
                win._on_overlay_spinner_fallback()
        except Exception:
            pass

    def _schedule_raise_burst(self) -> None:
        """Re-assert z-order a few times after show, then stop (no continuous TOPMOST spam)."""
        self._raise_burst_left = 4
        self._raise_burst_timer.stop()
        self._raise_burst_timer.start(0)

    def _raise_burst_tick(self) -> None:
        if not self._visible or self._failed or self._raise_burst_left <= 0:
            self._raise_burst_left = 0
            return
        self.raise_chrome()
        self._raise_burst_left -= 1
        if self._raise_burst_left > 0:
            self._raise_burst_timer.start(120)

    def _notify_chrome_live(self) -> None:
        if not self._visible or not self._ready:
            return
        if not self._awaiting_live_notify:
            return
        self._awaiting_live_notify = False
        win = self._win
        if win is None:
            return
        try:
            if hasattr(win, "_on_overlay_spinner_live"):
                win._on_overlay_spinner_live()
        except Exception:
            pass

    def _ingest_hwnd_from_stdout(self, data: str) -> None:
        """Parse ``hwnd=N`` from child ready/shown lines."""
        try:
            match = _HWND_RE.search(data or "")
            if not match:
                return
            hwnd = int(match.group(1))
            if hwnd > 0 and hwnd != int(self._spinner_hwnd or 0):
                self._spinner_hwnd = hwnd
                self._win32_last_xywh = None
                logger.debug("[OverlaySpinner] child hwnd=%s", hwnd)
        except Exception:
            pass

    def _on_stdout(self) -> None:
        proc = self._proc
        if proc is None:
            return
        try:
            data = bytes(proc.readAllStandardOutput()).decode("utf-8", "replace")
        except Exception:
            return
        self._ingest_hwnd_from_stdout(data)
        if "overlay_spinner_ready" in data:
            self._ready = True
            if self._pending:
                msg = self._pending
                self._pending = None
                self._awaiting_live_notify = True
                self._send(msg)
        if "overlay_spinner_shown" in data:
            self._notify_chrome_live()

    def _on_stderr(self) -> None:
        proc = self._proc
        if proc is None:
            return
        try:
            data = bytes(proc.readAllStandardError()).decode("utf-8", "replace").rstrip()
            if data:
                logger.debug("[OverlaySpinner:err] %s", data)
        except Exception:
            pass

    def _on_finished(self, *_args) -> None:
        was_ready = self._ready
        was_visible = self._visible
        self._proc = None
        self._ready = False
        self._visible = False
        self._spinner_hwnd = None
        self._win32_last_xywh = None
        self._raise_burst_timer.stop()
        self._raise_burst_left = 0
        if was_ready and not getattr(self._win, "_shutdown_overlay_showing", False):
            self._failed = True
            logger.warning("[OverlaySpinner] process exited unexpectedly; in-process fallback")
            if was_visible:
                self._request_inprocess_fallback()

    def _on_error(self, *_args) -> None:
        if not self._ready:
            was_visible = self._visible
            self._failed = True
            self._spinner_hwnd = None
            self._win32_last_xywh = None
            logger.warning("[OverlaySpinner] QProcess error — in-process fallback")
            if was_visible:
                self._request_inprocess_fallback()

    def _owner_hwnd(self) -> int:
        """Main window HWND as Win32 owner (not the cover — avoid SetParent into Qt widgets)."""
        try:
            return int(self._win.winId() or 0)
        except Exception:
            return 0

    def _send(self, msg: dict[str, Any]) -> bool:
        proc = self._proc
        if proc is None:
            return False
        from PySide6.QtCore import QProcess as _QP

        try:
            if proc.state() != _QP.ProcessState.Running:
                return False
            line = (json.dumps(msg, ensure_ascii=True) + "\n").encode("ascii")
            proc.write(line)
            return True
        except Exception as exc:
            logger.debug("[OverlaySpinner] send failed: %s", exc)
            return False

    def _cover_global_rect(self, cover: QWidget | None = None) -> Optional[QRect]:
        widget = cover if cover is not None else self._external_cover
        if widget is None:
            widget = getattr(self._win, "loading_overlay", None)
        if widget is None:
            return None
        try:
            if not widget.isVisible():
                return None
            top_left = widget.mapToGlobal(widget.rect().topLeft())
            return QRect(top_left.x(), top_left.y(), widget.width(), widget.height())
        except Exception:
            return None

    def _compact_flag(self) -> bool:
        try:
            return int(getattr(self._win, "mini_mode_state", 0) or 0) == 2
        except Exception:
            return False

    def show_chrome(
        self,
        *,
        status: str | None = None,
        tips: bool = False,
        tip: str | None = None,
        cover: QWidget | None = None,
        cover_rect: QRect | None = None,
        owner_hwnd: int | None = None,
        parent_hwnd: int | None = None,  # legacy alias → owner
        compact: bool | None = None,
        status_compact: bool = False,
    ) -> bool:
        """Show the off-process chrome. Returns False to signal in-process fallback."""
        if self._failed:
            return False
        if not self.ensure_started():
            return False
        if compact is None:
            compact = self._compact_flag() if cover is None and cover_rect is None else False
        else:
            compact = bool(compact)
        status_compact = bool(status_compact) and not compact
        self._status_compact = status_compact
        if cover is not None:
            self._external_cover = cover
        elif cover_rect is None and parent_hwnd is None:
            self._external_cover = None
            self._status_compact = False
            status_compact = False
        og = cover_rect
        if og is None:
            og = self._cover_global_rect(cover)
        if og is None or og.width() < 40 or og.height() < 40:
            return False
        chrome = center_chrome_rect(
            og, compact=compact, status_compact=status_compact
        )
        hwnd = int(owner_hwnd or parent_hwnd or 0) or self._owner_hwnd()
        if cover is not None and owner_hwnd is None and parent_hwnd is None:
            # Prefer owning to the top-level window that contains the cover.
            try:
                top = cover.window()
                if top is not None:
                    hwnd = int(top.winId() or 0) or hwnd
            except Exception:
                pass
        self._external_owner_hwnd = hwnd
        msg = {
            "cmd": "show",
            "x": chrome.x(),
            "y": chrome.y(),
            "w": chrome.width(),
            "h": chrome.height(),
            "status": status,
            "tips": bool(tips),
            "tip": tip,
            "compact": compact,
            "status_compact": status_compact,
            "owner_hwnd": hwnd,
        }
        self._last_geom = (chrome.x(), chrome.y(), chrome.width(), chrome.height())
        self._visible = True
        self._awaiting_live_notify = True
        self._schedule_raise_burst()
        if not self._ready:
            self._pending = msg
            return True
        return self._send(msg)

    def _try_win32_move_chrome(self, chrome: QRect) -> bool:
        """Move the spinner HWND from this process (no stdin IPC) — glued like IV canvas drag."""
        if sys.platform != "win32":
            return False
        hwnd = int(self._spinner_hwnd or 0)
        if hwnd <= 0:
            return False
        geom = (int(chrome.x()), int(chrome.y()), int(chrome.width()), int(chrome.height()))
        if geom == self._win32_last_xywh:
            self._last_geom = geom
            return True
        try:
            from modules.iv_canvas_win32 import move_window_hwnd_qt

            widget = self._external_cover if self._external_cover is not None else self._win
            same_size = (
                self._last_geom is not None
                and self._last_geom[2] == geom[2]
                and self._last_geom[3] == geom[3]
            )
            ok = bool(
                move_window_hwnd_qt(
                    hwnd,
                    x=geom[0],
                    y=geom[1],
                    w=geom[2],
                    h=geom[3],
                    move_only=same_size,
                    widget=widget,
                )
            )
            if not ok:
                # HWND may be stale after a child restart.
                self._spinner_hwnd = None
                self._win32_last_xywh = None
                return False
            self._win32_last_xywh = geom
            self._last_geom = geom
            return True
        except Exception as exc:
            logger.debug("[OverlaySpinner] win32 move failed: %s", exc)
            self._spinner_hwnd = None
            self._win32_last_xywh = None
            return False

    def sync_geometry(self, cover_rect: QRect | None = None) -> None:
        if not self._visible or self._failed:
            return
        if cover_rect is not None:
            og = cover_rect
        else:
            og = self._cover_global_rect()
        if og is None:
            return
        compact = self._compact_flag() if self._external_cover is None else False
        status_compact = bool(getattr(self, "_status_compact", False)) and not compact
        chrome = center_chrome_rect(
            og, compact=compact, status_compact=status_compact
        )
        geom = (chrome.x(), chrome.y(), chrome.width(), chrome.height())
        if geom == self._last_geom:
            return
        # Prefer host-side SetWindowPos so parent-window drag stays glued (IV path).
        if self._try_win32_move_chrome(chrome):
            self._pending_move = None
            if self._move_timer.isActive():
                self._move_timer.stop()
            return
        hwnd = self._external_owner_hwnd or self._owner_hwnd()
        self._pending_move = {
            "cmd": "move",
            "x": chrome.x(),
            "y": chrome.y(),
            "w": chrome.width(),
            "h": chrome.height(),
            "compact": compact,
            "status_compact": status_compact,
            "owner_hwnd": hwnd,
        }
        if not self._move_timer.isActive():
            self._move_timer.start()

    def _flush_pending_move(self) -> None:
        msg = getattr(self, "_pending_move", None)
        self._pending_move = None
        if not msg or not self._visible:
            return
        chrome = QRect(int(msg["x"]), int(msg["y"]), int(msg["w"]), int(msg["h"]))
        if self._try_win32_move_chrome(chrome):
            return
        self._last_geom = (msg["x"], msg["y"], msg["w"], msg["h"])
        if self._ready:
            self._send(msg)
        else:
            self._pending = {**(self._pending or {}), **msg, "cmd": "show"}

    def set_status(
        self,
        text: str | None = None,
        *,
        tips: bool = False,
        tip: str | None = None,
    ) -> None:
        if not self._visible or self._failed:
            return
        msg = {
            "cmd": "status",
            "text": text,
            "tips": bool(tips),
            "tip": tip,
            "compact": self._compact_flag(),
        }
        if self._ready:
            self._send(msg)
        elif self._pending:
            self._pending.update({"status": text, "tips": tips, "tip": tip})

    def raise_chrome(self) -> None:
        if not self._visible or self._failed or not self._ready:
            return
        self._send({"cmd": "raise"})

    def hide_chrome(self) -> None:
        self._visible = False
        self._awaiting_live_notify = False
        self._external_cover = None
        self._external_owner_hwnd = None
        self._win32_last_xywh = None
        self._status_compact = False
        self._move_timer.stop()
        self._raise_burst_timer.stop()
        self._raise_burst_left = 0
        self._pending_move = None
        if self._ready:
            self._send({"cmd": "hide"})
        self._pending = None

    def shutdown(self) -> None:
        self._visible = False
        self._external_cover = None
        self._external_owner_hwnd = None
        self._spinner_hwnd = None
        self._win32_last_xywh = None
        self._move_timer.stop()
        self._raise_burst_timer.stop()
        self._raise_burst_left = 0
        proc = self._proc
        self._proc = None
        self._ready = False
        if proc is None:
            return
        try:
            self._send_raw(proc, {"cmd": "shutdown"})
        except Exception:
            pass
        try:
            proc.closeWriteChannel()
        except Exception:
            pass
        QTimer.singleShot(200, lambda p=proc: self._escalate_kill(p))

    def _send_raw(self, proc: QProcess, msg: dict) -> None:
        try:
            proc.write((json.dumps(msg, ensure_ascii=True) + "\n").encode("ascii"))
        except Exception:
            pass

    def _escalate_kill(self, proc: QProcess) -> None:
        if proc is None:
            return
        from PySide6.QtCore import QProcess as _QP

        try:
            if proc.state() != _QP.ProcessState.NotRunning:
                proc.kill()
        except Exception:
            pass

    def _kill_proc(self) -> None:
        self._raise_burst_timer.stop()
        self._raise_burst_left = 0
        self._spinner_hwnd = None
        self._win32_last_xywh = None
        proc = self._proc
        self._proc = None
        self._ready = False
        if proc is None:
            return
        try:
            proc.kill()
        except Exception:
            pass
