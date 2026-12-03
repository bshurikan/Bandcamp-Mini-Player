"""IV canvas subprocess entry (Phase 1: cover + viz)."""

from __future__ import annotations

import argparse
import logging
import os
import sys
import time
from typing import Optional

from PySide6.QtCore import QTimer
from PySide6.QtNetwork import QLocalServer, QLocalSocket
from PySide6.QtWidgets import QApplication

from modules.iv_canvas_ipc import (
    canvas_context_menu_message,
    canvas_drag_begin_message,
    canvas_drag_end_message,
    canvas_escape_message,
    canvas_hwnd_message,
    canvas_interact_message,
    canvas_presented_message,
    canvas_toggle_fullscreen_message,
    close_message,
    cover_load_result_message,
    cover_pan_suppress_message,
    decode_messages,
    encode_message,
    geometry_report_message,
    pointer_move_message,
    ready_message,
    socket_name,
    url_drop_message,
)

logger = logging.getLogger("bandcamp.iv_canvas")


class IvCanvasProcess:
    def __init__(self, session_id: str, *, deferred_surface: bool) -> None:
        self._session_id = session_id
        self._deferred_surface = bool(deferred_surface)
        self._buffer = bytearray()
        self._socket: Optional[QLocalSocket] = None
        self._surface = None
        self._surface_ready = False
        self._ready_sent = False
        self._server = QLocalServer()
        name = socket_name(session_id)
        QLocalServer.removeServer(name)
        if not self._server.listen(name):
            raise RuntimeError(f"IV canvas server could not listen on {name!r}")
        self._server.newConnection.connect(self._on_new_connection)
        self._pending_pointer_xy: Optional[tuple[int, int]] = None
        self._last_pointer_send_mono: float = 0.0
        self._pointer_flush_scheduled = False
        self._pointer_min_interval_s = 0.02  # ~50 Hz coalesce
        if not self._deferred_surface:
            self._build_surface()

    def _build_surface(self) -> None:
        if self._surface is not None:
            return
        from modules.iv_canvas_surface import IvCanvasSurface

        surface = IvCanvasSurface()
        surface.set_geometry_report_callback(self._send_geometry_report)
        surface.set_drag_callbacks(
            begin=self._send_canvas_drag_begin,
            end=self._send_canvas_drag_end,
        )
        surface.set_url_drop_callback(self._send_url_drop)
        surface.set_pointer_move_callback(self._send_pointer_move)
        surface.set_pan_autohide_suppress_callback(self._send_cover_pan_suppress)
        surface.set_canvas_interact_callback(self._send_canvas_interact)
        surface.set_context_menu_callback(self._send_canvas_context_menu)
        surface.set_fullscreen_toggle_callback(self._send_canvas_toggle_fullscreen)
        surface.set_escape_callback(self._send_canvas_escape)
        surface.set_hwnd_report_callback(self._send_canvas_hwnd)
        surface.set_cover_load_result_callback(self._send_cover_load_result)
        surface.set_canvas_presented_callback(self._send_canvas_presented)
        self._surface = surface
        self._surface_ready = True
        if self._socket is not None and not self._ready_sent:
            self._send_ready()

    def init_surface(self) -> None:
        """Step 2: create surface after listen (heavy import off critical path)."""
        self._build_surface()

    @property
    def surface(self):
        return self._surface

    def _send_ready(self) -> None:
        sock = self._socket
        if sock is None or self._ready_sent:
            return
        try:
            sock.write(encode_message(ready_message(pid=os.getpid())))
            sock.flush()
            self._ready_sent = True
        except Exception:
            pass

    def _send_canvas_hwnd(self, hwnd: int) -> None:
        sock = self._socket
        if sock is None:
            return
        try:
            sock.write(encode_message(canvas_hwnd_message(hwnd=int(hwnd))))
            sock.flush()
            logger.info("IV canvas subprocess reported HWND=%s", int(hwnd))
        except Exception as exc:
            logger.debug("IV canvas HWND send failed: %s", exc)

    def _send_canvas_interact(self) -> None:
        sock = self._socket
        if sock is None:
            return
        surface = self._surface
        if surface is not None and surface._canvas_drag_win32_enabled():
            if not getattr(surface, "_pointer_relay_blocked", False):
                return
        try:
            sock.write(encode_message(canvas_interact_message()))
            sock.flush()
        except Exception as exc:
            logger.debug("IV canvas interact send failed: %s", exc)

    def _send_canvas_context_menu(self, x: int, y: int) -> None:
        sock = self._socket
        if sock is None:
            return
        try:
            sock.write(encode_message(canvas_context_menu_message(x=int(x), y=int(y))))
            sock.flush()
        except Exception as exc:
            logger.debug("IV canvas context menu send failed: %s", exc)

    def _send_canvas_toggle_fullscreen(self) -> None:
        sock = self._socket
        if sock is None:
            return
        try:
            sock.write(encode_message(canvas_toggle_fullscreen_message()))
            sock.flush()
        except Exception as exc:
            logger.debug("IV canvas fullscreen toggle send failed: %s", exc)

    def _send_canvas_escape(self) -> None:
        sock = self._socket
        if sock is None:
            return
        try:
            sock.write(encode_message(canvas_escape_message()))
            sock.flush()
        except Exception as exc:
            logger.debug("IV canvas escape send failed: %s", exc)

    def _send_canvas_drag_begin(self) -> None:
        sock = self._socket
        if sock is None:
            return
        try:
            sock.write(encode_message(canvas_drag_begin_message()))
            sock.flush()
        except Exception as exc:
            logger.debug("IV canvas drag begin send failed: %s", exc)

    def _send_canvas_drag_end(self) -> None:
        sock = self._socket
        if sock is None:
            return
        try:
            sock.write(encode_message(canvas_drag_end_message()))
            sock.flush()
        except Exception as exc:
            logger.debug("IV canvas drag end send failed: %s", exc)

    def _send_url_drop(self, url: str) -> None:
        sock = self._socket
        if sock is None:
            return
        text = str(url or "").strip()
        if not text:
            return
        try:
            sock.write(encode_message(url_drop_message(url=text)))
            sock.flush()
            logger.info("IV canvas url drop forwarded len=%s", len(text))
        except Exception as exc:
            logger.debug("IV canvas url drop send failed: %s", exc)

    def _send_pointer_move(self, x: int, y: int) -> None:
        self._pending_pointer_xy = (int(x), int(y))
        now = time.monotonic()
        elapsed = now - float(getattr(self, "_last_pointer_send_mono", 0.0) or 0.0)
        min_iv = float(getattr(self, "_pointer_min_interval_s", 0.02) or 0.02)
        if elapsed >= min_iv:
            self._flush_pointer_move()
            return
        if getattr(self, "_pointer_flush_scheduled", False):
            return
        self._pointer_flush_scheduled = True
        delay_ms = max(1, int((min_iv - elapsed) * 1000.0))
        QTimer.singleShot(delay_ms, self._flush_pointer_move)

    def _flush_pointer_move(self) -> None:
        self._pointer_flush_scheduled = False
        xy = getattr(self, "_pending_pointer_xy", None)
        if xy is None:
            return
        sock = self._socket
        if sock is None:
            return
        try:
            sock.write(encode_message(pointer_move_message(x=int(xy[0]), y=int(xy[1]))))
            sock.flush()
            self._last_pointer_send_mono = time.monotonic()
            self._pending_pointer_xy = None
        except Exception as exc:
            logger.debug("IV canvas pointer move send failed: %s", exc)

    def _send_cover_pan_suppress(self, active: bool) -> None:
        sock = self._socket
        if sock is None:
            return
        try:
            sock.write(encode_message(cover_pan_suppress_message(active=bool(active))))
            sock.flush()
        except Exception as exc:
            logger.debug("IV canvas pan suppress send failed: %s", exc)

    def _send_geometry_report(self, fields: dict) -> None:
        sock = self._socket
        if sock is None:
            return
        try:
            sock.write(
                encode_message(
                    geometry_report_message(
                        x=int(fields.get("x", 0)),
                        y=int(fields.get("y", 0)),
                        w=int(fields.get("w", 635)),
                        h=int(fields.get("h", 635)),
                        fullscreen=bool(fields.get("fullscreen")),
                    )
                )
            )
            sock.flush()
        except Exception as exc:
            logger.debug("IV canvas geometry report send failed: %s", exc)

    def _send_cover_load_result(self, ok: bool, path: str) -> None:
        sock = self._socket
        if sock is None:
            return
        try:
            sock.write(encode_message(cover_load_result_message(ok=bool(ok), path=str(path or ""))))
            sock.flush()
        except Exception as exc:
            logger.debug("IV canvas cover load result send failed: %s", exc)

    def _send_canvas_presented(self) -> None:
        sock = self._socket
        if sock is None:
            return
        try:
            sock.write(encode_message(canvas_presented_message()))
            sock.flush()
        except Exception as exc:
            logger.debug("IV canvas presented send failed: %s", exc)

    def _on_new_connection(self) -> None:
        sock = self._server.nextPendingConnection()
        if sock is None:
            return
        if self._socket is not None:
            try:
                self._socket.disconnect()
            except Exception:
                pass
        self._socket = sock
        self._ready_sent = False
        self._buffer.clear()
        sock.readyRead.connect(self._on_ready_read)
        sock.disconnected.connect(self._on_disconnected)
        if self._surface_ready:
            self._send_ready()
        elif not self._deferred_surface:
            try:
                sock.write(encode_message(ready_message(pid=os.getpid())))
                sock.flush()
                self._ready_sent = True
            except Exception:
                pass

    def _on_disconnected(self) -> None:
        QApplication.instance().quit()

    def _on_ready_read(self) -> None:
        sock = self._socket
        if sock is None:
            return
        data = sock.readAll()
        if data:
            self._buffer.extend(bytes(data))
        messages, self._buffer = decode_messages(self._buffer)
        for msg in messages:
            self._handle_message(msg)

    def _handle_message(self, msg: dict) -> None:
        surface = self._surface
        if surface is None:
            return
        mtype = str(msg.get("type") or "")
        if mtype == "geometry":
            surface.apply_geometry(
                x=int(msg.get("x", 0)),
                y=int(msg.get("y", 0)),
                w=int(msg.get("w", 635)),
                h=int(msg.get("h", 635)),
                fullscreen=bool(msg.get("fullscreen")),
                pinned=bool(msg.get("pinned")),
                visible=bool(msg.get("visible", True)),
                position_sync=bool(msg.get("position_sync", True)),
            )
        elif mtype == "chrome_hwnd":
            if surface is not None:
                try:
                    surface.set_chrome_hwnd(int(msg.get("hwnd", 0) or 0))
                except (TypeError, ValueError):
                    surface.set_chrome_hwnd(0)
        elif mtype == "settings":
            surface.apply_settings(msg.get("data") or {})
        elif mtype == "palette":
            pal = msg.get("data") or {}
            surface._viz.set_palette_getter(lambda p=pal: p)
        elif mtype == "playback":
            surface.apply_playback(msg)
        elif mtype == "cover":
            surface.apply_cover(msg)
        elif mtype == "cover_transform":
            surface.apply_cover_transform(msg)
        elif mtype == "loading":
            surface.apply_loading(bool(msg.get("loading")))
        elif mtype == "shader_resize_pause":
            surface.apply_shader_resize_pause(bool(msg.get("paused")))
        elif mtype == "canvas_pointer_relay":
            surface.set_pointer_relay_blocked(bool(msg.get("blocked")))
        elif mtype == "menu_state":
            surface.apply_menu_state(bool(msg.get("open")))
        elif mtype == "chrome_hwnd_sync":
            surface.set_chrome_hwnd_sync_allowed(bool(msg.get("allowed")))
        elif mtype == "standby":
            surface.apply_standby()
        elif mtype == "clear_cover":
            surface.clear_cover_display()
        elif mtype == "canvas_show":
            surface.apply_entry_show()
        elif mtype == "close":
            QApplication.instance().quit()

    def show_initial(self) -> None:
        if self._surface is not None:
            self._surface.hide()


def _probe_shader_backend(*, blocking: bool) -> None:
    if not blocking:
        return
    try:
        import modules.iv_shader_effects as ivs

        if ivs.shader_effects_available(probe=True):
            logger.info("IV canvas subprocess: shader backend ready")
        else:
            logger.warning("IV canvas subprocess: shader backend unavailable")
    except Exception as exc:
        logger.warning("IV canvas subprocess: shader probe failed: %s", exc)


def run(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="iv-canvas", add_help=True)
    parser.add_argument("--iv-canvas", action="store_true", help="Run IV canvas subprocess")
    parser.add_argument("--session", required=True, help="Unique session id for QLocalServer name")
    args = parser.parse_args(argv)

    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")

    from modules.iv_canvas_startup import (
        iv_canvas_startup_step_enabled,
        log_iv_canvas_startup_steps,
    )

    log_iv_canvas_startup_steps(context="subprocess")
    deferred = iv_canvas_startup_step_enabled(2)

    app = QApplication(sys.argv[:1] or ["BandcampMiniPlayer-IVCanvas"])
    app.setQuitOnLastWindowClosed(True)
    proc = IvCanvasProcess(str(args.session), deferred_surface=deferred)
    if deferred:
        logger.info("IV canvas subprocess listening session=%s pid=%s", args.session, os.getpid())
    else:
        _probe_shader_backend(blocking=True)

    from PySide6.QtCore import QTimer

    if deferred:
        QTimer.singleShot(0, proc.init_surface)
        QTimer.singleShot(0, lambda: _probe_shader_backend(blocking=True))
    proc.show_initial()
    if not deferred:
        logger.info("IV canvas subprocess ready session=%s pid=%s", args.session, os.getpid())
    return int(app.exec())


if __name__ == "__main__":
    raise SystemExit(run())
