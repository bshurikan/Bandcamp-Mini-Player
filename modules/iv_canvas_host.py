"""Host-side IV canvas subprocess spawn + geometry sync (Phase 0)."""

from __future__ import annotations

import logging
import subprocess
import sys
import time
import uuid
from pathlib import Path
from typing import Optional

from PySide6.QtCore import QEvent, QObject, QTimer, Qt
from PySide6.QtNetwork import QLocalSocket
from PySide6.QtWidgets import QApplication, QDialog, QWidget

from modules.iv_canvas_ipc import (
    clear_cover_message,
    close_message,
    cover_message,
    cover_transform_message,
    decode_messages,
    encode_message,
    geometry_message,
    loading_message,
    palette_message,
    playback_message,
    chrome_hwnd_message,
    settings_message,
    socket_name,
    standby_message,
)

logger = logging.getLogger("bandcamp.iv_canvas")


def _iv_dialog_alive(dlg) -> bool:
    """True when the IV dialog wrapper is live and visible."""
    if dlg is None:
        return False
    try:
        from modules.qt_compat import is_qobject_deleted

        if is_qobject_deleted(dlg):
            return False
        return bool(dlg.isVisible())
    except RuntimeError:
        return False


def iv_canvas_project_root() -> Path:
    return Path(__file__).resolve().parent.parent


def resolve_iv_canvas_launch(session_id: str) -> tuple[str, list[str], str]:
    """Return (executable, argv, cwd) to spawn the canvas subprocess."""
    from modules.iv_canvas_startup import iv_canvas_startup_step_enabled

    sid = str(session_id)
    if iv_canvas_startup_step_enabled(1):
        if getattr(sys, "frozen", False):
            exe = str(Path(sys.executable).resolve())
            return exe, [exe, "--iv-canvas", "--session", sid], str(Path(exe).parent)
        root = iv_canvas_project_root()
        py = str(Path(sys.executable).resolve())
        return py, [py, "-m", "modules.iv_canvas_main", "--session", sid], str(root)
    if getattr(sys, "frozen", False):
        exe = str(Path(sys.executable).resolve())
        return exe, [exe, "--iv-canvas", "--session", sid], str(Path(exe).parent)
    root = iv_canvas_project_root()
    main_script = root / "bandcamp_pl_gui.py"
    py = str(Path(sys.executable).resolve())
    return py, [py, str(main_script), "--iv-canvas", "--session", sid], str(Path(py).parent)


def _iv_canvas_connect_params() -> tuple[int, int, int, int]:
    """wait_ms, max_attempts, retry_ms, first_delay_ms"""
    from modules.iv_canvas_startup import iv_canvas_startup_step_enabled

    if iv_canvas_startup_step_enabled(5):
        return 800, 100, 150, 200
    return 500, 20, 100, 50


class _IvCanvasGeometryEventFilter(QObject):
    def __init__(self, host: "IvCanvasSubprocessHost", dialog: QDialog) -> None:
        super().__init__(dialog)
        self._host = host
        self._dialog = dialog

    def eventFilter(self, obj, event) -> bool:
        if obj is not self._dialog:
            return False
        if getattr(self._host, "_snapping_chrome_qt", False):
            return False
        if getattr(self._host, "_applying_subprocess_geometry", False):
            return False
        et = event.type()
        if et in (
            QEvent.Type.Resize,
            QEvent.Type.Show,
            QEvent.Type.Hide,
            QEvent.Type.WindowStateChange,
        ):
            kind = {
                QEvent.Type.Resize: "Resize",
                QEvent.Type.Show: "Show",
                QEvent.Type.Hide: "Hide",
                QEvent.Type.WindowStateChange: "WindowStateChange",
            }.get(et, "Event")
            interactive_resize = self._host._iv_interactive_resize_active(self._dialog)
            programmatic = False
            try:
                until = float(
                    getattr(self._dialog, "_iv_programmatic_geometry_until", 0.0) or 0.0
                )
                programmatic = bool(until and time.monotonic() < until)
            except Exception:
                programmatic = False
            if interactive_resize:
                if kind == "Resize":
                    self._host.schedule_coalesced_geometry_sync(
                        self._dialog, reason="grip:Resize", interval_ms=48
                    )
                return False
            if programmatic:
                # Reset/center owns sync via finish helper — avoid racing heal/reconcile.
                return False
            self._host.sync_geometry(self._dialog, reason=f"event:{kind}")
            if kind == "Hide":
                # Fullscreen settle only — OS minimize Hide must not hold chrome panels forever
                # (that left canvas mapped with chrome UI stuck hidden).
                if getattr(self._host, "_subprocess_transition_active", False):
                    hold = getattr(
                        self._dialog, "_iv_hold_chrome_panels_for_geometry_transition", None
                    )
                    if callable(hold):
                        try:
                            hold()
                        except Exception:
                            pass
            if kind in ("Resize", "WindowStateChange") and self._host._win32_position_mode():
                if not interactive_resize:
                    self._host._schedule_live_geometry_reconcile(
                        self._dialog, reason=f"event:{kind}"
                    )
            # Re-assert panel hide when Qt auto-shows during fullscreen settle.
            if (
                kind in ("Show", "WindowStateChange", "Resize")
                and getattr(self._host, "_subprocess_transition_active", False)
            ):
                pw = getattr(self._host, "_parent_window", None)
                hold = getattr(pw, "_iv_hold_chrome_invisible_during_geometry_transition", None)
                if callable(hold):
                    try:
                        hold(self._dialog)
                    except Exception:
                        pass
        elif et == QEvent.Type.Move:
            host = self._host
            dlg = self._dialog
            # Canvas-led Win32 drag: subprocess moves chrome HWND; ignore echo Move events.
            if (
                getattr(host, "_chrome_drag_win32", False)
                and getattr(host, "_canvas_user_drag_active", False)
            ):
                return False
            chrome_drag = bool(getattr(dlg, "_iv_chrome_user_drag_active", False))
            if (
                chrome_drag
                and getattr(host, "_chrome_drag_win32", False)
                and host.try_sync_canvas_win32_move(dlg)
            ):
                pass
            elif chrome_drag and getattr(host, "_chrome_drag_coalesce", False):
                host.schedule_sync_geometry(dlg, reason="strip_drag:Move(coalesced)")
            elif chrome_drag:
                host.sync_geometry(dlg, reason="strip_drag:Move", skip_chrome_raise=True)
            elif host._iv_interactive_resize_active(dlg):
                # TL/TR/BL grips move the chrome origin; keep canvas IPC in lockstep.
                # (Do not run drift-heal — that fights the intentional move.)
                host.schedule_coalesced_geometry_sync(
                    dlg, reason="grip:Move", interval_ms=48
                )
            else:
                programmatic = False
                try:
                    until = float(
                        getattr(dlg, "_iv_programmatic_geometry_until", 0.0) or 0.0
                    )
                    programmatic = bool(until and time.monotonic() < until)
                except Exception:
                    programmatic = False
                if programmatic:
                    return False
                if host._win32_position_mode():
                    if not chrome_drag and not getattr(host, "_canvas_user_drag_active", False):
                        if not host._iv_menu_blocks_chrome_topmost(dlg):
                            host._maybe_heal_chrome_drift_once(
                                dlg, reason="event:Move", throttle_ms=400
                            )
                    return False
                else:
                    host.sync_geometry(dlg, reason="event:Move", skip_chrome_raise=True)
        return False


class IvCanvasSubprocessHost(QObject):
    """Spawns and syncs the IV canvas subprocess for one image-viewer session."""

    def __init__(self, parent_window) -> None:
        super().__init__(parent_window)
        self._parent_window = parent_window
        self._session_id = uuid.uuid4().hex
        self._socket: Optional[QLocalSocket] = None
        self._buffer = bytearray()
        self._process: Optional[subprocess.Popen] = None
        self._dialog: Optional[QDialog] = None
        self._event_filter: Optional[_IvCanvasGeometryEventFilter] = None
        self._ready = False
        self._canvas_only_debug = False
        self._applying_subprocess_geometry = False
        self._canvas_user_drag_active = False
        self._canvas_cover_pan_suppress_autohide = False
        self._subprocess_transition_active = False
        self._iv_position_persist_timer: Optional[QTimer] = None
        self._iv_position_persist_xy: Optional[tuple[int, int]] = None
        self._raise_chrome_timer: Optional[QTimer] = None
        self._raise_chrome_lightweight_next = False
        self._chrome_drag_coalesce = False
        self._chrome_drag_win32 = False
        self._canvas_hwnd: Optional[int] = None
        self._canvas_pointer_relay_blocked = False
        self._menu_geometry_pause_until: float = 0.0
        self._iv_url_load_finish_pending = False
        self._iv_url_sync_loading = False
        self._win32_last_xy: Optional[tuple[int, int]] = None
        self._win32_last_wh: Optional[tuple[int, int]] = None
        self._iv_warm_reclaim_pending: bool = False
        self._stable_chrome_xy: Optional[tuple[int, int]] = None
        self._pending_geometry_reason: str = ""
        self._canvas_menu_dismiss_active: bool = False
        self._canvas_interact_during_menu_blocked_mono: float = 0.0
        self._iv_menu_session_ended_mono: float = 0.0
        self._warm_standby: bool = False
        self._snapping_chrome_qt: bool = False
        self._pending_win32_canvas_geometry: Optional[dict] = None
        self._snap_drift_throttle_until: float = 0.0
        self._heal_drift_throttle_until: float = 0.0
        self._connect_attempts = 0
        self._connect_timer = QTimer(self)
        self._connect_timer.setSingleShot(True)
        self._connect_timer.timeout.connect(self._try_connect)
        self._alive_watch = QTimer(self)
        self._alive_watch.setInterval(2000)
        self._alive_watch.timeout.connect(self._check_process_alive)
        self._stopping = False
        self._runtime_loss_handled = False
        self._last_playback_sent: Optional[tuple[float, float, bool]] = None
        self._last_playback_send_mono: float = 0.0
        self._geometry_sync_timer = QTimer(self)
        self._geometry_sync_timer.setSingleShot(True)
        self._geometry_sync_timer.setTimerType(Qt.TimerType.PreciseTimer)
        self._geometry_sync_timer.timeout.connect(self._flush_scheduled_sync_geometry)
        self._geometry_sync_skip_raise = False
        self._interactive_resize_active = False
        self._grip_sync_paused = False
        self._grip_canvas_detached = False
        self._live_reconcile_epoch = 0
        self._raise_chrome_timer = QTimer(self)
        self._raise_chrome_timer.setSingleShot(True)
        self._raise_chrome_timer.timeout.connect(self._flush_scheduled_raise_iv_chrome)

    @property
    def active(self) -> bool:
        return bool(self._ready and self._socket is not None)

    @property
    def session_id(self) -> str:
        return self._session_id

    def _send(self, payload: dict) -> None:
        sock = self._socket
        if sock is None or sock.state() != QLocalSocket.LocalSocketState.ConnectedState:
            return
        try:
            sock.write(encode_message(payload))
            sock.flush()
        except Exception as exc:
            logger.debug("IV canvas IPC send failed: %s", exc)

    def push_settings(self, parent_window) -> None:
        try:
            from modules.iv_canvas_offload import snapshot_iv_settings

            settings = getattr(parent_window, "settings", {}) or {}
            self._send(settings_message(snapshot_iv_settings(settings)))
        except Exception as exc:
            logger.debug("IV canvas settings push failed: %s", exc)

    def push_palette(self, parent_window) -> None:
        pal = {}
        if hasattr(parent_window, "get_palette"):
            try:
                pal = parent_window.get_palette() or {}
            except Exception:
                pass
        if pal:
            self._send(palette_message(pal))

    def send_playback(self, current_time, duration, playing: bool) -> None:
        ct = float(current_time or 0)
        dur = float(duration or 0)
        play = bool(playing)
        now = time.monotonic()
        last = getattr(self, "_last_playback_sent", None)
        # Always send play/pause flips and first tick; coalesce position while playing (~12 Hz).
        if last is not None:
            last_ct, last_dur, last_play = last
            same_play = last_play == play
            if same_play and abs(last_dur - dur) < 0.05:
                if play and (now - float(getattr(self, "_last_playback_send_mono", 0.0) or 0.0)) < 0.08:
                    if abs(last_ct - ct) < 0.35:
                        return
                elif not play and abs(last_ct - ct) < 0.05:
                    return
        self._last_playback_sent = (ct, dur, play)
        self._last_playback_send_mono = now
        self._send(
            playback_message(
                current_time=ct,
                duration=dur,
                playing=play,
            )
        )

    def _iv_interactive_resize_active(self, dialog: Optional[QDialog] = None) -> bool:
        dlg = dialog or self._dialog
        if dlg is None:
            return False
        if bool(getattr(self, "_interactive_resize_active", False)):
            return True
        if bool(getattr(self, "_grip_sync_paused", False)):
            return True
        if bool(getattr(dlg, "_iv_grip_resize_chrome_hidden", False)):
            return True
        return bool(getattr(dlg, "_iv_grip_drag", None))

    def set_interactive_resize_active(self, active: bool) -> None:
        was = bool(getattr(self, "_interactive_resize_active", False))
        self._interactive_resize_active = bool(active)
        if was != bool(active):
            self._cancel_live_geometry_reconcile()

    def _grip_geometry_sync_paused(self, dialog: Optional[QDialog] = None) -> bool:
        return bool(getattr(self, "_grip_sync_paused", False))

    def set_grip_geometry_sync_paused(
        self, paused: bool, dialog: Optional[QDialog] = None
    ) -> None:
        """Grip-resize mode: subprocess IPC only; defer Win32 HWND realign until release."""
        was = bool(getattr(self, "_grip_sync_paused", False))
        self._grip_sync_paused = bool(paused)
        self._grip_canvas_detached = bool(paused)
        if paused and not was:
            self._cancel_live_geometry_reconcile()
            timer = self._geometry_sync_timer
            if timer is not None and timer.isActive():
                timer.stop()
            self._pending_geometry_reason = ""
            self._geometry_sync_skip_raise = True
        if not paused:
            self._grip_canvas_detached = False

    def _grip_sync_allowed(self, reason: str) -> bool:
        """Allow explicit grip begin/release syncs while grip pause is active."""
        r = str(reason or "")
        return r.startswith("grip:")

    def _cancel_live_geometry_reconcile(self) -> None:
        self._live_reconcile_epoch = int(getattr(self, "_live_reconcile_epoch", 0)) + 1

    def _square_client_side(self, dlg: QDialog) -> int:
        """Match IV dialog square snap (resize handler uses min(w, h))."""
        try:
            cw, ch = int(dlg.width()), int(dlg.height())
            if cw > 0 and ch > 0:
                return max(1, cw if cw == ch else min(cw, ch))
        except Exception:
            pass
        return 635

    def _geometry_wh_for_ipc(self, dlg: QDialog) -> tuple[int, int]:
        """Windowed IV is always square (client); fullscreen uses frame size."""
        if self._iv_dialog_fullscreen(dlg):
            try:
                fg = dlg.frameGeometry()
                return (max(1, int(fg.width())), max(1, int(fg.height())))
            except Exception:
                return (635, 635)
        side = self._square_client_side(dlg)
        return (side, side)

    def _cancel_cover_push_work(self) -> None:
        """Drop in-flight and deferred cover encodes (IV close / warm park)."""
        self._cover_push_inflight_seq = 0
        self._cover_push_deferred = False
        self._pending_cover_push = None
        self._iv_pending_hq_cover_after_load = False
        self._iv_pending_hq_artist_push = False
        self._allow_cover_during_load_push = False
        try:
            from modules.iv_canvas_offload import _cancel_iv_hq_flush_timers

            _cancel_iv_hq_flush_timers(self)
        except Exception:
            pass

    def send_cover(self, path: str, *, fit_contain: bool = False) -> None:
        if getattr(self, "_warm_standby", False) or self._dialog is None:
            return
        dlg = self._dialog
        if dlg is not None and getattr(dlg, "_iv_closing", False):
            return
        self._send(cover_message(path=str(path), fit_contain=fit_contain))

    def send_clear_cover(self) -> None:
        if getattr(self, "_warm_standby", False) or self._dialog is None:
            return
        dlg = self._dialog
        if dlg is not None and getattr(dlg, "_iv_closing", False):
            return
        self._send(clear_cover_message())

    def send_cover_transform(self, **fields) -> None:
        self._send(cover_transform_message(**fields))

    def send_loading(self, loading: bool) -> None:
        self._send(loading_message(loading=bool(loading)))

    def send_shader_resize_pause(self, paused: bool) -> None:
        """Pause/resume shader GL work in the canvas subprocess during grip resize."""
        try:
            from modules.iv_canvas_ipc import shader_resize_pause_message

            self._send(shader_resize_pause_message(paused=bool(paused)))
        except Exception as exc:
            logger.debug("IV canvas shader_resize_pause send failed: %s", exc)

    def send_canvas_show(self) -> None:
        """Map the canvas window after chrome opacity has been revealed."""
        try:
            from modules.iv_canvas_ipc import canvas_show_message

            self._send(canvas_show_message())
        except Exception as exc:
            logger.debug("IV canvas canvas_show send failed: %s", exc)

    def start(self, dialog: QDialog) -> bool:
        from modules.iv_canvas_startup import log_iv_canvas_startup_steps

        log_iv_canvas_startup_steps(context="host")
        if not self._spawn_worker(warm=False):
            return False
        return self.attach_dialog(dialog)

    def start_warm(self) -> bool:
        """Spawn a hidden canvas worker with no IV dialog (idle pre-warm)."""
        from modules.iv_canvas_startup import log_iv_canvas_startup_steps

        log_iv_canvas_startup_steps(context="host-warm")
        return self._spawn_worker(warm=True)

    def _spawn_worker(self, *, warm: bool) -> bool:
        from modules.iv_canvas_startup import (
            iv_canvas_chrome_drag_coalesce_enabled,
            iv_canvas_chrome_drag_win32_enabled,
        )

        self._warm_standby = bool(warm)
        self._dialog = None
        self._stopping = False
        self._runtime_loss_handled = False
        self._last_playback_sent = None
        self._last_playback_send_mono = 0.0
        self._chrome_drag_coalesce = iv_canvas_chrome_drag_coalesce_enabled()
        self._chrome_drag_win32 = iv_canvas_chrome_drag_win32_enabled()
        if not warm:
            if self._chrome_drag_coalesce:
                logger.info("IV canvas chrome drag coalesce: enabled (player-strip drag)")
            if self._chrome_drag_win32:
                logger.info("IV canvas chrome drag win32: enabled (bidirectional HWND sync)")
        exe, cmd, cwd = resolve_iv_canvas_launch(self._session_id)
        creationflags = 0
        if sys.platform == "win32":
            creationflags |= getattr(subprocess, "DETACHED_PROCESS", 0x00000008)
            creationflags |= getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0x00000200)
        try:
            self._process = subprocess.Popen(
                cmd,
                cwd=cwd,
                close_fds=True,
                creationflags=creationflags,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
        except OSError as exc:
            logger.warning("IV canvas subprocess spawn failed: %s", exc)
            self._warm_standby = False
            return False

        self._spawn_cwd = cwd
        self._connect_attempts = 0
        _wait_ms, _max_attempts, _retry_ms, first_delay_ms = _iv_canvas_connect_params()
        self._connect_wait_ms = _wait_ms
        self._connect_max_attempts = _max_attempts
        self._connect_retry_ms = _retry_ms
        QTimer.singleShot(first_delay_ms, self._try_connect)
        logger.info(
            "IV canvas subprocess starting session=%s pid=%s warm=%s",
            self._session_id,
            self._process.pid,
            warm,
        )
        return True

    def attach_dialog(self, dialog: QDialog) -> bool:
        """Bind an IV dialog to a running (possibly pre-warmed) worker."""
        if dialog is None:
            return False
        if self._process is not None and self._process.poll() is not None:
            logger.warning("IV canvas attach failed: subprocess already exited")
            return False
        was_warm_reclaim = bool(self._warm_standby)
        self._warm_standby = False
        self._iv_warm_reclaim_pending = was_warm_reclaim
        self._dialog = dialog
        if was_warm_reclaim and self._ready:
            # Drop any residual warm-pool art before the fresh cover push.
            try:
                self.send_clear_cover()
            except Exception as exc:
                logger.debug("IV canvas warm reclaim clear_cover failed: %s", exc)
        try:
            from modules.iv_canvas_offload import _iv_reset_cover_push_dedup

            _iv_reset_cover_push_dedup(self)
        except Exception:
            self._last_cover_delivered_logical_key = None
            self._last_cover_push_key = None
        self._win32_last_wh = None
        from modules.iv_canvas_startup import (
            iv_canvas_chrome_drag_coalesce_enabled,
            iv_canvas_chrome_drag_win32_enabled,
        )

        self._chrome_drag_coalesce = iv_canvas_chrome_drag_coalesce_enabled()
        self._chrome_drag_win32 = iv_canvas_chrome_drag_win32_enabled()
        if self._chrome_drag_coalesce:
            logger.info("IV canvas chrome drag coalesce: enabled (player-strip drag)")
        if self._chrome_drag_win32:
            logger.info("IV canvas chrome drag win32: enabled (bidirectional HWND sync)")
        if self._event_filter is not None:
            try:
                old = self._event_filter._dialog
                if old is not None:
                    old.removeEventFilter(self._event_filter)
            except Exception:
                pass
            self._event_filter = None
        self._event_filter = _IvCanvasGeometryEventFilter(self, dialog)
        dialog.installEventFilter(self._event_filter)
        if self._ready:
            logger.info(
                "IV canvas warm claim: already ready session=%s pid=%s",
                self._session_id,
                getattr(self._process, "pid", None),
            )
            # Force position_sync so a parked/prewarmed canvas is not left at standby xy.
            self.sync_geometry(dialog, reason="warm:claim", position_sync=True)
            if self._win32_position_mode() and int(self._canvas_hwnd or 0) > 0:
                try:
                    self.realign_win32_canvas_to_chrome(
                        dialog, reason="warm:claim", skip_stack=True
                    )
                    self._sync_subprocess_canvas_qt_to_stable(
                        dialog, reason="warm:claim:hwnd"
                    )
                except Exception as exc:
                    logger.debug("IV canvas warm claim win32 realign failed: %s", exc)
            self._send_chrome_hwnd_to_subprocess()
            pw = self._parent_window
            if pw is not None and hasattr(pw, "_on_iv_canvas_host_ready"):
                try:
                    pw._on_iv_canvas_host_ready(dialog)
                except Exception as exc:
                    logger.debug("IV canvas warm claim ready hook failed: %s", exc)
        return True

    def process_alive(self) -> bool:
        proc = self._process
        return proc is not None and proc.poll() is None

    def _try_connect(self) -> None:
        if self._ready:
            return
        if self._process is not None and self._process.poll() is not None:
            logger.warning(
                "IV canvas subprocess exited before connect (code=%s cwd=%s)",
                self._process.returncode,
                getattr(self, "_spawn_cwd", "?"),
            )
            self._notify_connect_failed()
            return
        sock = self._socket
        if sock is None:
            sock = QLocalSocket(self)
            self._socket = sock
            sock.connected.connect(self._on_connected)
            sock.readyRead.connect(self._on_ready_read)
            sock.errorOccurred.connect(self._on_socket_error)
            sock.disconnected.connect(self._on_socket_disconnected)
        else:
            try:
                sock.abort()
            except Exception:
                pass
        sock.connectToServer(socket_name(self._session_id))
        wait_ms = int(getattr(self, "_connect_wait_ms", 500))
        max_attempts = int(getattr(self, "_connect_max_attempts", 20))
        retry_ms = int(getattr(self, "_connect_retry_ms", 100))
        if not sock.waitForConnected(wait_ms):
            self._connect_attempts += 1
            if self._connect_attempts >= max_attempts:
                logger.warning("IV canvas subprocess connect timed out session=%s", self._session_id)
                self._notify_connect_failed()
                self.stop()
                return
            self._connect_timer.start(retry_ms)

    def _on_connected(self) -> None:
        logger.debug("IV canvas IPC connected session=%s", self._session_id)

    def _on_socket_disconnected(self) -> None:
        if getattr(self, "_stopping", False):
            return
        if not self._ready:
            return
        self._handle_runtime_ipc_loss("disconnected")

    def _on_socket_error(self, err) -> None:
        if self._ready:
            if getattr(self, "_stopping", False):
                return
            self._handle_runtime_ipc_loss(f"socket_error:{err}")
            return
        self._connect_attempts += 1
        max_attempts = int(getattr(self, "_connect_max_attempts", 20))
        retry_ms = int(getattr(self, "_connect_retry_ms", 100))
        if self._connect_attempts >= max_attempts:
            logger.warning("IV canvas IPC connect failed session=%s err=%s", self._session_id, err)
            self._notify_connect_failed()
            self.stop()
            return
        self._connect_timer.start(retry_ms)

    def _check_process_alive(self) -> None:
        if getattr(self, "_stopping", False) or not self._ready:
            return
        proc = self._process
        if proc is not None and proc.poll() is not None:
            self._handle_runtime_ipc_loss("process_exited")

    def _start_alive_watch(self) -> None:
        timer = getattr(self, "_alive_watch", None)
        if timer is None:
            return
        try:
            if not timer.isActive():
                timer.start()
        except Exception:
            pass

    def _stop_alive_watch(self) -> None:
        timer = getattr(self, "_alive_watch", None)
        if timer is None:
            return
        try:
            timer.stop()
        except Exception:
            pass

    def _handle_runtime_ipc_loss(self, reason: str) -> None:
        """Canvas died after ready — drop warm pool or fall back in-process for open IV."""
        if getattr(self, "_stopping", False) or getattr(self, "_runtime_loss_handled", False):
            return
        self._runtime_loss_handled = True
        self._ready = False
        self._stop_alive_watch()
        logger.warning(
            "IV canvas IPC lost session=%s reason=%s warm=%s",
            self._session_id,
            reason,
            bool(getattr(self, "_warm_standby", False)),
        )
        dlg = self._dialog
        pw = self._parent_window
        if getattr(self, "_warm_standby", False) and dlg is None:
            if pw is not None and hasattr(pw, "_on_iv_canvas_warm_failed"):
                try:
                    pw._on_iv_canvas_warm_failed(self)
                except Exception as exc:
                    logger.debug("IV canvas warm-failed hook failed: %s", exc)
            else:
                try:
                    self.stop()
                except Exception:
                    pass
            return
        if pw is not None and dlg is not None and hasattr(pw, "_on_iv_canvas_runtime_failed"):
            try:
                pw._on_iv_canvas_runtime_failed(dlg)
            except Exception as exc:
                logger.debug("IV canvas runtime-failed hook failed: %s", exc)
            return
        try:
            self.stop()
        except Exception:
            pass

    def _on_ready_read(self) -> None:
        sock = self._socket
        if sock is None:
            return
        data = sock.readAll()
        if data:
            self._buffer.extend(bytes(data))
        messages, self._buffer = decode_messages(self._buffer)
        for msg in messages:
            mtype = str(msg.get("type") or "")
            if mtype == "ready" and not self._ready:
                self._ready = True
                self._start_alive_watch()
                logger.info(
                    "IV canvas subprocess ready pid=%s warm=%s",
                    msg.get("pid"),
                    bool(getattr(self, "_warm_standby", False)),
                )
                dlg = self._dialog
                if dlg is None:
                    # Idle pre-warm: stay hidden until attach_dialog().
                    continue
                self.sync_geometry(dlg, reason="subprocess:ready")
                self._send_chrome_hwnd_to_subprocess()
                pw = self._parent_window
                if pw is not None and hasattr(pw, "_on_iv_canvas_host_ready"):
                    try:
                        pw._on_iv_canvas_host_ready(dlg)
                    except Exception as exc:
                        logger.debug("IV canvas host ready hook failed: %s", exc)
            elif mtype == "canvas_hwnd":
                self._on_subprocess_canvas_hwnd(msg)
            elif mtype == "geometry_report":
                self._on_subprocess_geometry_report(msg)
            elif mtype == "canvas_drag_begin":
                self._on_subprocess_canvas_drag_begin()
            elif mtype == "canvas_drag_end":
                self._on_subprocess_canvas_drag_end()
            elif mtype == "url_drop":
                self._on_subprocess_url_drop(msg)
            elif mtype == "canvas_interact":
                self._on_subprocess_canvas_interact()
            elif mtype == "canvas_context_menu":
                self._on_subprocess_canvas_context_menu(msg)
            elif mtype == "canvas_toggle_fullscreen":
                self._on_subprocess_canvas_toggle_fullscreen()
            elif mtype == "canvas_escape":
                self._on_subprocess_canvas_escape()
            elif mtype == "pointer_move":
                self._on_subprocess_pointer_move(msg)
            elif mtype == "cover_pan_suppress":
                self._on_subprocess_cover_pan_suppress(msg)
            elif mtype == "menu_dismiss_click":
                self._on_subprocess_menu_dismiss_click(msg)
            elif mtype == "cover_load_result":
                self._on_subprocess_cover_load_result(msg)
            elif mtype == "canvas_presented":
                self._on_subprocess_canvas_presented()

    def _notify_connect_failed(self) -> None:
        dlg = self._dialog
        pw = self._parent_window
        if getattr(self, "_warm_standby", False) and dlg is None:
            logger.warning(
                "IV canvas warm prewarm connect failed session=%s",
                self._session_id,
            )
            if pw is not None and hasattr(pw, "_on_iv_canvas_warm_failed"):
                try:
                    pw._on_iv_canvas_warm_failed(self)
                except Exception as exc:
                    logger.debug("IV canvas warm-failed hook failed: %s", exc)
            return
        if pw is not None and dlg is not None and hasattr(pw, "_on_iv_canvas_connect_failed"):
            try:
                pw._on_iv_canvas_connect_failed(dlg)
            except Exception as exc:
                logger.debug("IV canvas connect-failed hook failed: %s", exc)

    def _pinned(self) -> bool:
        pw = self._parent_window
        if pw is None:
            return True
        fn = getattr(pw, "image_viewer_always_on_top_enabled", None)
        if callable(fn):
            try:
                return bool(fn())
            except Exception:
                pass
        try:
            return bool(pw.settings.get("image_viewer_always_on_top", True))
        except Exception:
            return True

    def _on_subprocess_canvas_hwnd(self, msg: dict) -> None:
        try:
            hwnd = int(msg.get("hwnd", 0) or 0)
        except (TypeError, ValueError):
            hwnd = 0
        if hwnd <= 0:
            return
        self._canvas_hwnd = hwnd
        self._win32_last_xy = None
        logger.info("IV canvas host cached HWND=%s", hwnd)
        if self._chrome_drag_win32 and sys.platform == "win32":
            try:
                from modules.iv_canvas_win32 import set_window_no_activate

                if set_window_no_activate(hwnd):
                    logger.debug("IV canvas host applied WS_EX_NOACTIVATE hwnd=%s", hwnd)
            except Exception as exc:
                logger.debug("IV canvas host WS_EX_NOACTIVATE failed: %s", exc)
            self._schedule_canvas_topmost_if_pinned()
        self._send_chrome_hwnd_to_subprocess()
        dlg = self._dialog
        if dlg is not None:
            self._stack_chrome_once_at_iv_open(dlg)

    def _stack_chrome_once_at_iv_open(self, dialog: Optional[QDialog] = None) -> None:
        """One-shot realign + raise when both HWNDs exist (IV entry / cover show)."""
        if not self._win32_position_mode():
            return
        dlg = dialog or self._dialog
        if dlg is None or int(self._canvas_hwnd or 0) <= 0:
            return
        if getattr(dlg, "_iv_win32_open_stack_done", False):
            return
        dlg._iv_win32_open_stack_done = True

        def _align_and_stack() -> None:
            if not _iv_dialog_alive(dlg):
                return
            try:
                # HWND report often arrives after claim IPC; snap canvas to chrome then.
                self.realign_win32_canvas_to_chrome(
                    dlg, reason="open:hwnd", skip_stack=True
                )
                self._sync_subprocess_canvas_qt_to_stable(dlg, reason="open:hwnd")
            except Exception:
                pass
            try:
                self._focus_chrome_above_canvas(dlg)
            except Exception:
                pass

        _align_and_stack()
        QTimer.singleShot(50, _align_and_stack)
        QTimer.singleShot(200, _align_and_stack)

    def _send_chrome_hwnd_to_subprocess(self) -> None:
        if not self._chrome_drag_win32 or sys.platform != "win32":
            return
        dlg = self._dialog
        if dlg is None or not dlg.isVisible():
            return
        QTimer.singleShot(0, self._push_chrome_hwnd_now)

    def _push_chrome_hwnd_now(self) -> None:
        if not self._chrome_drag_win32 or sys.platform != "win32":
            return
        dlg = self._dialog
        if dlg is None:
            return
        try:
            hwnd = int(dlg.winId())
        except Exception:
            return
        if hwnd <= 0:
            return
        try:
            self._send(chrome_hwnd_message(hwnd=hwnd))
            logger.info("IV canvas host sent chrome HWND=%s", hwnd)
        except Exception as exc:
            logger.debug("IV canvas chrome HWND send failed: %s", exc)

    def try_sync_canvas_win32_move(self, dialog: Optional[QDialog] = None) -> bool:
        """Move canvas subprocess window directly via Win32 during chrome strip drag."""
        if not self._chrome_drag_win32 or sys.platform != "win32":
            return False
        hwnd = int(self._canvas_hwnd or 0)
        if hwnd <= 0:
            return False
        dlg = dialog or self._dialog
        if dlg is None or not bool(getattr(dlg, "_iv_chrome_user_drag_active", False)):
            return False
        try:
            fg = dlg.frameGeometry()
            x = int(fg.x())
            y = int(fg.y())
            if self._win32_last_xy == (x, y):
                return True
            from modules.iv_canvas_win32 import move_canvas_hwnd

            if not move_canvas_hwnd(
                hwnd,
                x=x,
                y=y,
                w=int(fg.width()),
                h=int(fg.height()),
                move_only=True,
                widget=dlg,
            ):
                self._canvas_hwnd = None
                self._win32_last_xy = None
                return False
            self._win32_last_xy = (x, y)
            self._stable_chrome_xy = (x, y)
            logger.debug("IV canvas win32 move x=%s y=%s hwnd=%s", x, y, hwnd)
            return True
        except Exception as exc:
            logger.debug("IV canvas win32 move failed: %s", exc)
            self._canvas_hwnd = None
            self._win32_last_xy = None
            return False

    def _iv_menu_blocks_chrome_topmost(self, dialog: Optional[QDialog] = None) -> bool:
        """While IV menus are open, avoid HWND_TOPMOST on chrome (keeps popups above chrome).

        Also true during a pending cross-menu switch so canvas is not promoted alone
        (which buries chrome under the cover HWND between menu A and menu B).
        """
        dlg = dialog or self._dialog
        pw = self._parent_window
        if pw is None:
            return False
        ctrls = getattr(pw, "_image_viewer_controls", None) or {}
        if ctrls.get("menu_open") or ctrls.get("modal_controls_menu_open"):
            return True
        try:
            if getattr(pw, "_iv_cross_menu_switch_active", False):
                return True
            if callable(getattr(pw, "_iv_pending_menu_open_fn", None)):
                return True
        except Exception:
            pass
        return False

    def _ensure_canvas_win32_topmost_if_pinned(self) -> bool:
        """Keep canvas HWND topmost when pinned (Qt hint + Win32 for win32 drag mode)."""
        if not self._win32_position_mode() or not self._pinned():
            return False
        # Never promote canvas alone while a menu/cross-switch needs chrome above it.
        if self._iv_menu_blocks_chrome_topmost(self._dialog):
            return False
        hwnd = int(self._canvas_hwnd or 0)
        if hwnd <= 0:
            return False
        try:
            from modules.iv_canvas_win32 import bring_window_topmost

            return bool(bring_window_topmost(hwnd, activate=False))
        except Exception:
            return False

    def _schedule_canvas_topmost_if_pinned(self) -> None:
        """Keep pinned canvas above other apps, then chrome above canvas (never bury chrome)."""
        if not self._win32_position_mode() or not self._pinned():
            return

        def _promote_pair() -> None:
            self._ensure_canvas_win32_topmost_if_pinned()
            dlg = self._dialog
            if dlg is not None:
                try:
                    self.try_stack_chrome_above_canvas(dlg, force=True)
                except Exception:
                    pass

        _promote_pair()
        QTimer.singleShot(0, _promote_pair)
        QTimer.singleShot(50, _promote_pair)

    def try_stack_chrome_above_canvas(
        self,
        dialog: Optional[QDialog] = None,
        *,
        allow_topmost: Optional[bool] = None,
        force: bool = False,
    ) -> bool:
        """Win32 z-order only — no Qt show/raise/repaint (avoids flash on canvas click)."""
        if not self._chrome_drag_win32 or sys.platform != "win32":
            return False
        dlg = dialog or self._dialog
        if dlg is None or not dlg.isVisible():
            return False
        canvas_hwnd = int(self._canvas_hwnd or 0)
        if canvas_hwnd <= 0:
            return False
        try:
            chrome_hwnd = int(dlg.winId())
        except Exception:
            return False
        if chrome_hwnd <= 0:
            return False
        if allow_topmost is None:
            allow_topmost = not self._iv_menu_blocks_chrome_topmost(dlg)
        # While menus block topmost, never force re-stack: SetWindowPos without
        # HWND_TOPMOST can demote chrome under a topmost canvas (chrome "hides").
        if not allow_topmost:
            force = False
        try:
            from modules.iv_canvas_win32 import stack_chrome_above_canvas

            pinned = bool(self._pinned())
            if pinned:
                self._ensure_canvas_win32_topmost_if_pinned()
            return bool(
                stack_chrome_above_canvas(
                    chrome_hwnd,
                    canvas_hwnd,
                    allow_topmost=bool(allow_topmost),
                    chrome_pinned=pinned,
                    force=bool(force),
                )
            )
        except Exception:
            return False
        finally:
            pw = self._parent_window
            if pw is not None:
                try:
                    from modules.iv_canvas_menu_shield import iv_raise_volume_popup

                    iv_raise_volume_popup(pw, dlg)
                except Exception:
                    pass
                if hasattr(pw, "_raise_settings_dialog_above_iv"):
                    try:
                        pw._raise_settings_dialog_above_iv()
                    except Exception:
                        pass

    def _focus_chrome_above_canvas(
        self,
        dialog: Optional[QDialog] = None,
        *,
        allow_topmost: Optional[bool] = None,
        activate: bool = False,
    ) -> bool:
        """Raise chrome above canvas; activate=True on fullscreen enter (focus brings chrome forward)."""
        dlg = dialog or self._dialog
        if not _iv_dialog_alive(dlg):
            return False
        # Fullscreen settle: never raise while canvas still transition-hidden.
        if getattr(self, "_subprocess_transition_active", False):
            return False
        try:
            dlg.raise_()
            if activate:
                dlg.activateWindow()
        except Exception:
            pass
        return bool(self.try_stack_chrome_above_canvas(dlg, allow_topmost=allow_topmost))

    def _schedule_deferred_chrome_stack(
        self,
        dialog: Optional[QDialog] = None,
        *,
        reason: str = "",
        delays_ms: tuple[int, ...] = (50, 150, 300),
        activate: bool = False,
    ) -> None:
        """Re-stack chrome above canvas after subprocess geometry settles (fullscreen enter)."""
        if not self._chrome_drag_win32 or sys.platform != "win32":
            return
        dlg = dialog or self._dialog
        if dlg is None:
            return
        base = str(reason or "stack")

        def _stack_once(tag: str) -> None:
            d = dialog or self._dialog
            if not _iv_dialog_alive(d):
                return
            if getattr(self, "_subprocess_transition_active", False):
                return
            if self._iv_menu_blocks_chrome_topmost(d):
                return
            try:
                stacked = self._focus_chrome_above_canvas(d, activate=activate)
            except RuntimeError:
                return
            try:
                from modules.iv_canvas_geometry_debug import iv_canvas_geometry_debug_enabled
                from modules.iv_canvas_win32 import get_window_rect, is_window_above

                if iv_canvas_geometry_debug_enabled():
                    chrome_hwnd = int(d.winId())
                    canvas_hwnd = int(self._canvas_hwnd or 0)
                    chrome_above = (
                        is_window_above(chrome_hwnd, canvas_hwnd)
                        if canvas_hwnd > 0
                        else None
                    )
                    logger.debug(
                        "[IV geometry] deferred_stack reason=%s stacked=%s chrome_above=%s chrome_hwnd=%s canvas_hwnd=%s",
                        tag,
                        stacked,
                        chrome_above,
                        get_window_rect(chrome_hwnd),
                        get_window_rect(canvas_hwnd),
                    )
            except Exception:
                pass

        for delay_ms in delays_ms:
            QTimer.singleShot(
                delay_ms,
                lambda tag=f"{base}:{delay_ms}ms": _stack_once(tag),
            )

    def _win32_position_mode(self) -> bool:
        return bool(self._chrome_drag_win32) and sys.platform == "win32"

    @staticmethod
    def _iv_dialog_fullscreen(dialog: Optional[QDialog]) -> bool:
        if dialog is None:
            return False
        try:
            return bool(dialog.windowState() & Qt.WindowState.WindowFullScreen)
        except Exception:
            return False

    def _position_sync_for_reason(self, reason: str, *, chrome_drag: bool) -> bool:
        r = str(reason or "")
        if chrome_drag or r.startswith("strip_drag:"):
            return False
        if r.startswith("event:"):
            return False
        # Corner-grip resize: TL/TR/BL move the chrome origin; canvas must follow live xy.
        # (BR is size-only — same path, position is a no-op.)
        if r.startswith("grip:"):
            return True
        # Context-menu reset/center: commit live chrome xy+size to the canvas.
        if r.startswith("programmatic:"):
            return True
        # Warm claim / cold ready must move the canvas HWND+Qt to chrome
        # (prewarm/park may leave the worker at 0,0 or a prior xy).
        if r in (
            "subprocess:ready",
            "subprocess:drag_end",
            "explicit:sync",
            "warm:claim",
            "warm:claim:hwnd",
        ):
            return True
        if r.startswith("reconcile:") or r.startswith("settings_sync"):
            return True
        return False

    def _xy_for_geometry_ipc(
        self,
        dialog: QDialog,
        *,
        live_xy: tuple[int, int],
        position_sync: bool,
    ) -> tuple[int, int]:
        if position_sync:
            self._stable_chrome_xy = (int(live_xy[0]), int(live_xy[1]))
            return self._stable_chrome_xy
        stable = self._stable_chrome_xy
        if stable is not None:
            return stable
        self._stable_chrome_xy = (int(live_xy[0]), int(live_xy[1]))
        return self._stable_chrome_xy

    def _set_chrome_hwnd_sync_allowed(self, allowed: bool) -> None:
        """Tell subprocess whether it may move the chrome HWND (canvas drag only)."""
        try:
            from modules.iv_canvas_ipc import chrome_hwnd_sync_message

            self._send(chrome_hwnd_sync_message(allowed=bool(allowed)))
        except Exception as exc:
            logger.debug("IV canvas chrome_hwnd_sync send failed: %s", exc)

    def _clear_iv_strip_drag_state(self, dialog: Optional[QDialog] = None) -> None:
        dlg = dialog or self._dialog
        if dlg is None:
            return
        try:
            setattr(dlg, "_iv_player_chrome_drag_offset", None)
            setattr(dlg, "_iv_chrome_user_drag_active", False)
            setattr(dlg, "_iv_strip_drag_press_global", None)
            if hasattr(dlg, "_iv_grip_drag"):
                try:
                    delattr(dlg, "_iv_grip_drag")
                except Exception:
                    pass
            try:
                from modules.iv_canvas_geometry_debug import widget_release_mouse

                ctrls = getattr(self._parent_window, "_image_viewer_controls", None) or {}
                widget_release_mouse(ctrls.get("controls_widget"))
                widget_release_mouse(ctrls.get("progress_bar"))
                ctrls["progress_dragging"] = False
            except Exception:
                pass
        except Exception:
            pass

    def _pin_chrome_to_stable(
        self,
        dialog: Optional[QDialog] = None,
        xy: Optional[tuple[int, int]] = None,
    ) -> bool:
        """Commit chrome Qt + native HWND to the stable anchor (Win32 dual-window pin)."""
        if not self._win32_position_mode():
            return False
        dlg = dialog or self._dialog
        stable = xy if xy is not None else self._stable_chrome_xy
        if dlg is None or stable is None:
            return False
        tx, ty = int(stable[0]), int(stable[1])
        self._snapping_chrome_qt = True
        try:
            dlg.move(tx, ty)
            try:
                hwnd = int(dlg.winId())
            except Exception:
                hwnd = 0
            if hwnd > 0:
                fg = dlg.frameGeometry()
                from modules.iv_canvas_win32 import move_window_hwnd_qt

                # dlg.move is logical; SetWindowPos needs physical (× DPR).
                move_window_hwnd_qt(
                    hwnd,
                    x=tx,
                    y=ty,
                    w=int(fg.width()),
                    h=int(fg.height()),
                    move_only=True,
                    widget=dlg,
                )
        except Exception:
            self._snapping_chrome_qt = False
            return False
        finally:
            QTimer.singleShot(0, lambda: setattr(self, "_snapping_chrome_qt", False))
        self._stable_chrome_xy = (tx, ty)
        return True

    def _sync_subprocess_canvas_qt_to_stable(
        self,
        dialog: Optional[QDialog] = None,
        *,
        reason: str = "",
    ) -> None:
        """After Win32 canvas HWND realign, mirror stable xy into subprocess Qt geometry."""
        dlg = dialog or self._dialog
        stable = self._stable_chrome_xy
        if dlg is None or stable is None:
            return
        try:
            self.sync_geometry(
                dlg,
                reason=str(reason or "reconcile:subprocess"),
                position_sync=True,
                skip_chrome_raise=True,
                ignore_geometry_pause=True,
            )
        except Exception:
            pass
        self._schedule_canvas_topmost_if_pinned()

    def _maybe_heal_chrome_drift_once(
        self,
        dialog: Optional[QDialog] = None,
        *,
        reason: str = "",
        throttle_ms: int = 400,
    ) -> bool:
        """Detect Qt chrome drift from stable and run one full dual-window reconcile (no pin loop)."""
        if not self._win32_position_mode():
            return False
        dlg = dialog or self._dialog
        stable = self._stable_chrome_xy
        if dlg is None or stable is None:
            return False
        if getattr(self, "_subprocess_transition_active", False):
            return False
        if self._iv_dialog_fullscreen(dlg):
            return False
        try:
            if not dlg.isVisible():
                return False
        except Exception:
            return False
        if getattr(dlg, "_iv_chrome_user_drag_active", False):
            return False
        if getattr(self, "_canvas_user_drag_active", False):
            return False
        if self._iv_interactive_resize_active(dlg):
            return False
        try:
            until = float(getattr(dlg, "_iv_programmatic_geometry_until", 0.0) or 0.0)
            if until and time.monotonic() < until:
                return False
        except Exception:
            pass
        if self._iv_menu_blocks_chrome_topmost(dlg):
            return False
        try:
            fg = dlg.frameGeometry()
            live = (int(fg.x()), int(fg.y()))
            tol = 3
            if abs(live[0] - stable[0]) <= tol and abs(live[1] - stable[1]) <= tol:
                return False
        except Exception:
            return False
        now = time.monotonic()
        if now < getattr(self, "_heal_drift_throttle_until", 0.0):
            return False
        self._heal_drift_throttle_until = now + (float(throttle_ms) / 1000.0)
        self._log_chrome_drag_context_safe(
            tag="drift:heal",
            dialog=dlg,
            live_xy=live,
            stable_xy=stable,
            reason=reason or "drift",
            force=True,
        )
        logger.info(
            "[IV geometry] drift heal reason=%s live=%s stable=%s",
            reason or "drift",
            live,
            stable,
        )
        return self._reconcile_win32_dual_window(
            dlg,
            reason=f"drift:{reason or 'drift'}",
            xy=stable,
            defer_stack_ms=0,
        )

    def _reconcile_live_win32_geometry(
        self,
        dialog: Optional[QDialog] = None,
        *,
        reason: str = "live",
        skip_stack: bool = False,
        reconcile_epoch: Optional[int] = None,
    ) -> bool:
        """Align canvas HWND + stable anchor to chrome's current frameGeometry (no stale pin)."""
        if not self._win32_position_mode():
            return False
        if (
            reconcile_epoch is not None
            and reconcile_epoch != int(getattr(self, "_live_reconcile_epoch", 0))
        ):
            return False
        dlg = dialog or self._dialog
        if self._iv_interactive_resize_active(dlg):
            return False
        if not _iv_dialog_alive(dlg):
            return False
        if getattr(dlg, "_iv_chrome_user_drag_active", False):
            return False
        if getattr(self, "_canvas_user_drag_active", False):
            return False
        try:
            fg = dlg.frameGeometry()
            live = (int(fg.x()), int(fg.y()))
        except Exception:
            return False
        self._stable_chrome_xy = live
        if not self.realign_win32_canvas_to_chrome(
            dlg, reason=str(reason or "live"), xy=live, skip_stack=True
        ):
            return False
        self._sync_subprocess_canvas_qt_to_stable(
            dlg, reason=f"{reason or 'live'}:subprocess"
        )
        if not skip_stack and not self._iv_menu_blocks_chrome_topmost(dlg):
            self._focus_chrome_above_canvas(dlg)
            if self._iv_dialog_fullscreen(dlg):
                self._schedule_deferred_chrome_stack(
                    dlg, reason=f"{reason or 'live'}:fs"
                )
        logger.debug(
            "[IV geometry] reconcile_live reason=%s xy=%s wh=(%s, %s)",
            reason or "live",
            live,
            int(fg.width()),
            int(fg.height()),
        )
        return True

    def _schedule_live_geometry_reconcile(
        self,
        dialog: Optional[QDialog] = None,
        *,
        reason: str = "",
    ) -> None:
        """Deferred live reconcile after fullscreen resize/state settles (avoids stale stable pin)."""
        if not self._win32_position_mode():
            return
        # Finish path reconciles once settled; avoid racing at transient (0,0).
        if getattr(self, "_subprocess_transition_active", False):
            return
        dlg = dialog or self._dialog
        if dlg is None:
            return
        if self._iv_interactive_resize_active(dlg):
            return
        base = str(reason or "live")
        epoch = int(getattr(self, "_live_reconcile_epoch", 0))
        for delay_ms in (0, 80, 160):
            QTimer.singleShot(
                delay_ms,
                lambda d=dlg, r=base, ms=delay_ms, e=epoch: self._reconcile_live_win32_geometry(
                    d, reason=f"{r}:{ms}ms", reconcile_epoch=e
                ),
            )

    def _post_menu_chrome_refresh(self) -> None:
        dlg = self._dialog
        pw = self._parent_window
        if dlg is None:
            return
        try:
            if pw is not None:
                from modules.player_widgets import restore_iv_chrome_input_after_menu

                restore_iv_chrome_input_after_menu(pw, dlg, reason="post_menu_chrome_refresh")
        except Exception:
            pass
        try:
            from modules.iv_canvas_offload import clear_main_cover_window_drag_state

            clear_main_cover_window_drag_state(pw, dlg)
        except Exception:
            pass
        try:
            fn = getattr(dlg, "_iv_refresh_autohide_pointers_eager", None)
            if callable(fn):
                fn()
        except Exception:
            pass
        if pw is not None and hasattr(pw, "_raise_iv_canvas_chrome_stack"):
            try:
                pw._raise_iv_canvas_chrome_stack(dlg)
            except Exception:
                pass

    def _snap_chrome_qt_to_stable_if_drifted(
        self,
        dialog: Optional[QDialog] = None,
        *,
        reason: str = "",
        force: bool = False,
    ) -> bool:
        """Win32 mode: snap Qt chrome dialog back when HWND coords drift from canvas anchor."""
        if not self._win32_position_mode():
            return False
        dlg = dialog or self._dialog
        stable = self._stable_chrome_xy
        if dlg is None or stable is None:
            return False
        if getattr(dlg, "_iv_chrome_user_drag_active", False):
            return False
        if getattr(self, "_canvas_user_drag_active", False):
            return False
        if not force and self._iv_menu_blocks_chrome_topmost(dlg):
            return False
        try:
            fg = dlg.frameGeometry()
            live = (int(fg.x()), int(fg.y()))
            tol = 3
            if abs(live[0] - stable[0]) <= tol and abs(live[1] - stable[1]) <= tol:
                return False
            self._log_chrome_drag_context_safe(
                tag="drift",
                dialog=dlg,
                live_xy=live,
                stable_xy=stable,
                reason=reason or "drift",
            )
            if not self._pin_chrome_to_stable(dlg, stable):
                return False
            logger.debug(
                "[IV geometry] chrome pin reason=%s live=%s -> stable=%s",
                reason or "drift",
                live,
                stable,
            )
            return True
        except Exception:
            self._snapping_chrome_qt = False
            return False

    def _maybe_snap_chrome_drift_throttled(
        self,
        dialog: Optional[QDialog] = None,
        *,
        reason: str = "",
        throttle_ms: int = 80,
        realign_canvas: bool = False,
    ) -> bool:
        """Snap Qt chrome back to stable when poisoned — no raise_, no geometry IPC."""
        if not self._win32_position_mode():
            return False
        if throttle_ms > 0:
            now = time.monotonic()
            if now < getattr(self, "_snap_drift_throttle_until", 0.0):
                return False
            self._snap_drift_throttle_until = now + (float(throttle_ms) / 1000.0)
        dlg = dialog or self._dialog
        snapped = self._snap_chrome_qt_to_stable_if_drifted(dlg, reason=reason or "drift")
        if snapped and realign_canvas:
            stable = self._stable_chrome_xy
            if stable is not None:
                self.realign_win32_canvas_to_chrome(
                    dlg, reason=reason or "drift", xy=stable
                )
        return snapped

    def _reconcile_win32_dual_window(
        self,
        dialog: Optional[QDialog] = None,
        *,
        reason: str = "reconcile",
        xy: Optional[tuple[int, int]] = None,
        defer_stack_ms: int = 0,
    ) -> bool:
        """Commit Qt chrome + realign canvas HWND to the stable anchor (full dual-window heal)."""
        if not self._win32_position_mode():
            return False
        dlg = dialog or self._dialog
        stable = xy if xy is not None else self._stable_chrome_xy
        if dlg is None or stable is None:
            return False
        if getattr(dlg, "_iv_chrome_user_drag_active", False):
            return False
        if getattr(self, "_canvas_user_drag_active", False):
            return False
        self._win32_last_xy = None
        tx, ty = int(stable[0]), int(stable[1])
        if not self._pin_chrome_to_stable(dlg, (tx, ty)):
            return False
        self.realign_win32_canvas_to_chrome(
            dlg, reason=reason, xy=(tx, ty), skip_stack=True
        )
        self._sync_subprocess_canvas_qt_to_stable(dlg, reason=f"{reason}:subprocess")
        defer = max(0, int(defer_stack_ms))
        if defer > 0:
            QTimer.singleShot(
                defer,
                lambda d=dlg, r=str(reason): self._deferred_stack_chrome_after_reconcile(
                    d, reason=r
                ),
            )
        else:
            self.try_stack_chrome_above_canvas(dlg, force=True)
        logger.debug(
            "[IV geometry] reconcile_win32 reason=%s xy=%s defer_stack_ms=%s",
            reason,
            (tx, ty),
            defer,
        )
        try:
            from modules.iv_canvas_geometry_debug import iv_canvas_geometry_debug_enabled
            from modules.iv_canvas_win32 import get_window_rect, is_window_above

            if iv_canvas_geometry_debug_enabled():
                from modules.iv_canvas_win32 import widget_dpi_scale

                chrome_hwnd = int(dlg.winId())
                canvas_hwnd = int(self._canvas_hwnd or 0)
                qt_fg = dlg.frameGeometry()
                qt_xy = (int(qt_fg.x()), int(qt_fg.y()))
                qt_wh = (int(qt_fg.width()), int(qt_fg.height()))
                dpr = widget_dpi_scale(dlg, chrome_hwnd)
                chrome_above = (
                    is_window_above(chrome_hwnd, canvas_hwnd)
                    if canvas_hwnd > 0
                    else None
                )
                logger.info(
                    "[IV geometry] reconcile hwnd qt=%s wh=%s dpr=%.3f "
                    "chrome_hwnd=%s canvas_hwnd=%s chrome_above=%s",
                    qt_xy,
                    qt_wh,
                    dpr,
                    get_window_rect(chrome_hwnd),
                    get_window_rect(canvas_hwnd),
                    chrome_above,
                )
                if canvas_hwnd > 0 and chrome_above is False:
                    self.try_stack_chrome_above_canvas(dlg)
                    QTimer.singleShot(50, lambda d=dlg: self.try_stack_chrome_above_canvas(d))
        except Exception:
            pass
        return True

    def _deferred_stack_chrome_after_reconcile(
        self,
        dialog: Optional[QDialog] = None,
        *,
        reason: str = "",
    ) -> None:
        """Restack chrome above canvas after positions settle (avoids topmost poison on menu close)."""
        dlg = dialog or self._dialog
        if not _iv_dialog_alive(dlg):
            return
        if self._iv_menu_blocks_chrome_topmost(dlg):
            return
        if getattr(dlg, "_iv_chrome_user_drag_active", False):
            return
        if getattr(self, "_canvas_user_drag_active", False):
            return
        stable = self._stable_chrome_xy
        if stable is not None:
            tx, ty = int(stable[0]), int(stable[1])
            dlg._iv_strip_drag_target_xy = (tx, ty)
            dlg._iv_strip_drag_last_good_xy = (tx, ty)
        self.try_stack_chrome_above_canvas(dlg, force=True)

    def schedule_chrome_restack_after_menu_canvas_dismiss(
        self, dialog: Optional[QDialog] = None
    ) -> None:
        """After canvas dismisses an IV menu, restack chrome once exec()/cleanup finishes."""
        dlg = dialog or self._dialog
        if dlg is None:
            return
        for delay_ms in (0, 50, 150, 250):
            QTimer.singleShot(
                delay_ms,
                lambda d=dlg: self._try_snap_after_menu_canvas_dismiss(d),
            )

    def _try_snap_after_menu_canvas_dismiss(self, dialog: Optional[QDialog] = None) -> None:
        dlg = dialog or self._dialog
        if not _iv_dialog_alive(dlg):
            return
        pw = self._parent_window
        if pw is not None:
            try:
                from modules.iv_canvas_menu_shield import iv_overlay_interaction_active

                if iv_overlay_interaction_active(pw, dlg):
                    # Another menu already open (cross-menu switch) — leave z-order alone.
                    # Force-stack with allow_topmost=False demotes chrome under canvas.
                    return
            except Exception:
                pass
            try:
                if callable(getattr(pw, "_iv_pending_menu_open_fn", None)) or getattr(
                    pw, "_iv_cross_menu_switch_active", False
                ):
                    # Pending cross-open — do not bury chrome under canvas.
                    return
            except Exception:
                pass
        self._snap_chrome_after_menu_close()

    def _snap_chrome_after_menu_close(self) -> None:
        now = time.monotonic()
        if now - getattr(self, "_last_menu_snap_mono", 0.0) < 0.12:
            return
        self._last_menu_snap_mono = now
        dlg = self._dialog
        if dlg is None:
            return
        self._clear_iv_strip_drag_state(dlg)
        self._set_chrome_hwnd_sync_allowed(False)
        # Reconcile must push geometry to the subprocess; do not let the relay-unblock pause block it.
        self._menu_geometry_pause_until = 0.0
        try:
            from modules.iv_canvas_offload import clear_main_cover_window_drag_state

            clear_main_cover_window_drag_state(self._parent_window, dlg)
        except Exception:
            pass
        self._log_chrome_drag_context_safe(
            tag="menu:close:after_clear",
            dialog=dlg,
            stable_xy=self._stable_chrome_xy,
            reason="menu:close",
            force=True,
            reset_episode=True,
        )
        # Context-menu reset/center owns geometry — a full menu:close reconcile can
        # raise the canvas HWND (pinned topmost) after our restack and hide chrome.
        programmatic = False
        try:
            until = float(getattr(dlg, "_iv_programmatic_geometry_until", 0.0) or 0.0)
            programmatic = bool(until and time.monotonic() < until)
        except Exception:
            programmatic = False
        if programmatic:
            finish = getattr(dlg, "_iv_finish_programmatic_geometry_fn", None)
            self.try_stack_chrome_above_canvas(dlg, force=True)
            if callable(finish):
                for delay_ms, tag in (
                    (0, "menu_close"),
                    (80, "menu_close:settle"),
                    (200, "menu_close:late"),
                ):
                    QTimer.singleShot(
                        delay_ms,
                        lambda t=tag, fn=finish: fn(t),
                    )
            else:
                for delay_ms in (0, 80, 200):
                    QTimer.singleShot(
                        delay_ms,
                        lambda d=dlg: self.try_stack_chrome_above_canvas(d, force=True),
                    )
            QTimer.singleShot(0, self._post_menu_chrome_refresh)
            QTimer.singleShot(120, self._post_menu_chrome_refresh)
            return
        if not self._win32_position_mode():
            self.try_stack_chrome_above_canvas(dlg, force=True)
            return
        # Defer topmost restack so HWND positions settle before z-order promotion.
        self._reconcile_win32_dual_window(dlg, reason="menu:close", defer_stack_ms=80)

        def _menu_close_settle(d=dlg):
            # Cross-menu open or a new overlay may land before this settle; never bury chrome.
            pw = self._parent_window
            if pw is not None:
                try:
                    from modules.iv_canvas_menu_shield import iv_overlay_interaction_active

                    if iv_overlay_interaction_active(pw, d) or callable(
                        getattr(pw, "_iv_pending_menu_open_fn", None)
                    ) or getattr(pw, "_iv_cross_menu_switch_active", False):
                        # Leave z-order alone — force-stack while menu/cross blocks topmost demotes chrome.
                        return
                except Exception:
                    pass
            self._reconcile_win32_dual_window(
                d, reason="menu:close:settle", defer_stack_ms=0
            )

        QTimer.singleShot(160, _menu_close_settle)
        QTimer.singleShot(0, self._post_menu_chrome_refresh)
        QTimer.singleShot(120, self._post_menu_chrome_refresh)

    def _reanchor_chrome_after_canvas_click(self, dialog: Optional[QDialog] = None) -> None:
        """One-shot snap + realign after canvas click (no per-hover raise loop)."""
        dlg = dialog or self._dialog
        if dlg is None or not self._win32_position_mode():
            return
        self._restack_chrome_for_canvas_interact(dlg)
        stable = self._stable_chrome_xy
        self._reconcile_win32_dual_window(
            dlg, reason="canvas:click", xy=stable, defer_stack_ms=0
        )

    def push_iv_menu_state(self, open: bool) -> None:
        try:
            from modules.iv_canvas_ipc import menu_state_message

            self._send(menu_state_message(open=bool(open)))
            dlg = self._dialog
            if dlg is not None:
                self._clear_iv_strip_drag_state(dlg)
            self._set_chrome_hwnd_sync_allowed(False)
            self.set_canvas_pointer_relay_blocked(bool(open))
        except Exception as exc:
            logger.debug("IV canvas menu_state send failed: %s", exc)

    def _log_chrome_drag_context_safe(
        self,
        *,
        tag: str,
        dialog: Optional[QDialog] = None,
        live_xy: Optional[tuple[int, int]] = None,
        stable_xy: Optional[tuple[int, int]] = None,
        reason: str = "",
        force: bool = False,
        reset_episode: bool = False,
    ) -> None:
        dlg = dialog or self._dialog
        try:
            from modules.iv_canvas_geometry_debug import (
                log_chrome_drag_context,
                reset_chrome_drift_context_episode,
            )

            if reset_episode:
                reset_chrome_drift_context_episode()
            log_chrome_drag_context(
                tag=tag,
                parent_window=self._parent_window,
                dialog=dlg,
                live_xy=live_xy,
                stable_xy=stable_xy,
                reason=reason,
                force=force,
            )
        except Exception as exc:
            logger.info(
                "[IV geometry] drag ctx tag=%s reason=%s failed=%s",
                tag,
                reason or "",
                exc,
            )

    def _handle_canvas_click_while_iv_menu_open(self) -> bool:
        """Suppress canvas drag while IV menus are open; dismiss active popup."""
        dlg = self._dialog
        if dlg is None or not self._iv_menu_blocks_chrome_topmost(dlg):
            return False
        pw = self._parent_window
        if pw is not None:
            try:
                popup = QApplication.activePopupWidget()
                if popup is not None:
                    popup.close()
            except Exception:
                pass
        return True

    def _on_subprocess_canvas_context_menu(self, msg: dict) -> None:
        dlg = self._dialog
        if dlg is None:
            return
        show_fn = getattr(dlg, "_show_context_menu", None)
        if not callable(show_fn):
            return
        try:
            x = int(msg.get("x", 0))
            y = int(msg.get("y", 0))
        except (TypeError, ValueError):
            return

        def _show() -> None:
            try:
                from PySide6.QtCore import QPoint

                show_fn(QPoint(x, y))
            except Exception as exc:
                logger.debug("IV canvas context menu show failed: %s", exc)

        QTimer.singleShot(0, _show)

    def _on_subprocess_canvas_toggle_fullscreen(self) -> None:
        dlg = self._dialog
        if dlg is None:
            return
        try:
            dlg._iv_fullscreen_from_canvas = True
        except Exception:
            pass
        toggle_fn = getattr(dlg, "_toggle_fullscreen", None)
        if not callable(toggle_fn):
            return

        def _toggle() -> None:
            try:
                toggle_fn()
            except Exception as exc:
                logger.debug("IV canvas fullscreen toggle failed: %s", exc)

        QTimer.singleShot(0, _toggle)

    def _on_subprocess_canvas_escape(self) -> None:
        """Canvas Esc IPC — run the same Esc path as chrome (zoom → FS → close)."""
        pw = self._parent_window
        dlg = self._dialog
        if pw is None or dlg is None:
            return

        def _run() -> None:
            try:
                try:
                    if dlg.isMinimized():
                        dlg.setWindowState(
                            dlg.windowState() & ~Qt.WindowState.WindowMinimized
                        )
                        dlg.showNormal()
                except RuntimeError:
                    pass
                restore = getattr(dlg, "_iv_window_activate_cb", None)
                if callable(restore):
                    try:
                        restore(force=True)
                    except TypeError:
                        restore()
                if hasattr(pw, "_image_viewer_handle_escape_keypress"):
                    if pw._image_viewer_handle_escape_keypress():
                        return
                closer = getattr(dlg, "_iv_guarded_dialog_close", None)
                if callable(closer):
                    closer()
                elif hasattr(dlg, "close"):
                    dlg.close()
            except Exception as exc:
                logger.debug("IV canvas escape handling failed: %s", exc)

        QTimer.singleShot(0, _run)

    def _on_subprocess_menu_dismiss_click(self, msg: dict) -> None:
        dlg = self._dialog
        pw = self._parent_window
        if dlg is None or pw is None:
            return
        self._canvas_menu_dismiss_active = True
        try:
            from modules.player_widgets import iv_note_canvas_click_dismisses_iv_menu

            iv_note_canvas_click_dismisses_iv_menu(
                self, pw, dlg, reason="menu_dismiss_click"
            )
        except Exception:
            pass
        try:
            from modules.player_widgets import _iv_forward_canvas_click_to_chrome

            _iv_forward_canvas_click_to_chrome(
                dlg,
                pw,
                int(msg.get("x", 0)),
                int(msg.get("y", 0)),
            )
        except Exception as exc:
            logger.debug("IV canvas menu dismiss forward failed: %s", exc)
        self.schedule_chrome_restack_after_menu_canvas_dismiss(dlg)

    def realign_win32_canvas_to_chrome(
        self,
        dialog: Optional[QDialog] = None,
        *,
        reason: str = "realign",
        xy: Optional[tuple[int, int]] = None,
        skip_stack: bool = False,
    ) -> bool:
        """Move canvas HWND to match chrome dialog frame (Win32 position mode)."""
        if not self._win32_position_mode():
            return False
        hwnd = int(self._canvas_hwnd or 0)
        dlg = dialog or self._dialog
        if hwnd <= 0 or dlg is None or not dlg.isVisible():
            return False
        try:
            fg = dlg.frameGeometry()
            w, h = self._geometry_wh_for_ipc(dlg)
            if xy is not None:
                x, y = int(xy[0]), int(xy[1])
            else:
                x = int(fg.x())
                y = int(fg.y())
            last_xy = getattr(self, "_win32_last_xy", None)
            last_wh = getattr(self, "_win32_last_wh", None)
            if last_xy == (x, y) and last_wh == (w, h):
                return True
            from modules.iv_canvas_win32 import move_canvas_hwnd, widget_dpi_scale

            move_only = False
            dpr = widget_dpi_scale(dlg, hwnd)
            if not move_canvas_hwnd(
                hwnd,
                x=x,
                y=y,
                w=w,
                h=h,
                move_only=move_only,
                widget=dlg,
                scale=dpr,
            ):
                self._canvas_hwnd = None
                self._win32_last_xy = None
                return False
            self._stable_chrome_xy = (x, y)
            self._win32_last_xy = (x, y)
            self._win32_last_wh = (w, h)
            self._schedule_canvas_topmost_if_pinned()
            if not skip_stack:
                self.try_stack_chrome_above_canvas(dlg)
            if reason:
                logger.debug(
                    "[IV geometry] realign_win32 reason=%s xy=%s wh=%s dpr=%.3f",
                    reason,
                    (x, y),
                    (w, h),
                    dpr,
                )
            return True
        except Exception as exc:
            logger.debug("IV canvas realign_win32 failed: %s", exc)
            return False

    def _pause_geometry_briefly(self, seconds: float = 0.45) -> None:
        """Suppress geometry sync / pointer autohide briefly after menu guard ends."""
        self._menu_geometry_pause_until = max(
            self._menu_geometry_pause_until,
            time.monotonic() + max(0.0, float(seconds)),
        )

    def _geometry_pause_active(self, dialog: Optional[QDialog] = None) -> bool:
        dlg = dialog or self._dialog
        if dlg is not None and self._iv_menu_blocks_chrome_topmost(dlg):
            return True
        return time.monotonic() < getattr(self, "_menu_geometry_pause_until", 0.0)

    def set_canvas_pointer_relay_blocked(self, blocked: bool) -> None:
        """Tell subprocess to stop relaying canvas hover while IV menus are open."""
        want = bool(blocked)
        if getattr(self, "_canvas_pointer_relay_blocked", False) == want:
            return
        self._canvas_pointer_relay_blocked = want
        if not want:
            self._pause_geometry_briefly()
            # Prefer try_snap: skips when another IV menu is already opening (cross-menu switch).
            QTimer.singleShot(0, self._try_snap_after_menu_canvas_dismiss)
        try:
            from modules.iv_canvas_ipc import canvas_pointer_relay_message

            self._send(canvas_pointer_relay_message(blocked=want))
            logger.debug("IV canvas pointer relay blocked=%s", want)
        except Exception as exc:
            logger.debug("IV canvas pointer relay block failed: %s", exc)

    def _restack_chrome_for_canvas_interact(self, dialog: Optional[QDialog] = None) -> None:
        """Win32-only restack when canvas click steals focus — avoids Qt repaint flash."""
        dlg = dialog or self._dialog
        if not _iv_dialog_alive(dlg) or getattr(self, "_canvas_only_debug", False):
            return
        if self._iv_menu_blocks_chrome_topmost(dlg):
            return
        if not self._chrome_drag_win32 or sys.platform != "win32":
            self._raise_iv_chrome(dlg)
            return
        canvas_hwnd = int(self._canvas_hwnd or 0)
        if canvas_hwnd <= 0:
            self._raise_iv_chrome(dlg)
            return
        try:
            chrome_hwnd = int(dlg.winId())
        except Exception:
            self._raise_iv_chrome(dlg)
            return
        if chrome_hwnd <= 0:
            self._raise_iv_chrome(dlg)
            return
        try:
            self.try_stack_chrome_above_canvas(dlg, force=True)
        except Exception:
            pass

    def _raise_iv_chrome(self, dialog: Optional[QDialog] = None) -> None:
        """Keep IV chrome above the canvas subprocess (both may be stay-on-top)."""
        dlg = dialog or self._dialog
        if not _iv_dialog_alive(dlg) or getattr(self, "_canvas_only_debug", False):
            return
        if getattr(self, "_subprocess_transition_active", False):
            return
        try:
            if self._win32_position_mode():
                self._focus_chrome_above_canvas(dlg)
            else:
                self.try_stack_chrome_above_canvas(dlg)
                dlg.raise_()
        except Exception:
            pass

    def _apply_coalesced_geometry_step(
        self,
        dialog: Optional[QDialog] = None,
        *,
        reason: str = "",
        skip_chrome_raise: bool = True,
    ) -> None:
        dlg = dialog or self._dialog
        if dlg is None:
            return
        r = str(reason or "coalesced")
        # Grip resize: detached from Win32 — subprocess resizes via IPC only.
        if self._grip_geometry_sync_paused(dlg) and bool(
            getattr(self, "_grip_canvas_detached", False)
        ):
            self.sync_geometry(
                dlg,
                reason=r,
                skip_chrome_raise=bool(skip_chrome_raise),
                ignore_geometry_pause=True,
            )
            if r.startswith("grip:") and self._win32_position_mode():
                self.try_stack_chrome_above_canvas(dlg)
            return
        self.sync_geometry(
            dlg,
            reason=r,
            skip_chrome_raise=bool(skip_chrome_raise),
            ignore_geometry_pause=True,
        )

    def schedule_coalesced_geometry_sync(
        self,
        dialog: Optional[QDialog] = None,
        *,
        reason: str = "",
        interval_ms: int = 8,
    ) -> None:
        """Coalesce geometry IPC during high-frequency chrome/canvas moves (strip drag, grip resize)."""
        dlg = dialog or self._dialog
        if dlg is None:
            return
        self._geometry_sync_skip_raise = True
        self._pending_geometry_reason = str(reason or "coalesced")
        timer = self._geometry_sync_timer
        interval = max(1, int(interval_ms))
        if not timer.isActive():
            self._apply_coalesced_geometry_step(
                dlg, reason=self._pending_geometry_reason, skip_chrome_raise=True
            )
            timer.start(interval)

    def schedule_sync_geometry(
        self, dialog: Optional[QDialog] = None, *, reason: str = ""
    ) -> None:
        """Coalesce dialog Move events during strip drag only (~120Hz)."""
        dlg = dialog or self._dialog
        if dlg is None:
            return
        chrome_drag = bool(getattr(dlg, "_iv_chrome_user_drag_active", False))
        if not chrome_drag:
            return
        if self._chrome_drag_win32 and sys.platform == "win32":
            return
        self.schedule_coalesced_geometry_sync(
            dlg, reason=str(reason or "strip_drag:Move(coalesced)")
        )

    def flush_scheduled_geometry_sync(self, dialog: Optional[QDialog] = None) -> None:
        """Apply any pending coalesced geometry immediately (e.g. chrome drag release)."""
        timer = self._geometry_sync_timer
        if timer is not None and timer.isActive():
            timer.stop()
            self._flush_scheduled_sync_geometry()

    def reconcile_canvas_after_strip_drag(self, dialog: Optional[QDialog] = None) -> None:
        """Win32 drag ends — reconcile poisoned frameGeometry + canvas HWND."""
        self._win32_last_xy = None
        self.flush_scheduled_geometry_sync(dialog)
        dlg = dialog or self._dialog
        if dlg is None:
            return
        target = getattr(dlg, "_iv_strip_drag_last_good_xy", None) or getattr(
            dlg, "_iv_strip_drag_target_xy", None
        )
        if self._win32_position_mode() and target is not None:
            tx, ty = int(target[0]), int(target[1])
            self._stable_chrome_xy = (tx, ty)
            self._pin_chrome_to_stable(dlg, (tx, ty))
            self.realign_win32_canvas_to_chrome(dlg, reason="strip_drag:reconcile", xy=(tx, ty))
            self._sync_subprocess_canvas_qt_to_stable(dlg, reason="strip_drag:reconcile")
            self._raise_iv_chrome_stack(dlg)
            return
        self.sync_geometry(dlg, reason="strip_drag:reconcile", position_sync=True)
        self._raise_iv_chrome_stack(dlg)

    def reconcile_canvas_after_canvas_drag(
        self,
        dialog: Optional[QDialog] = None,
        *,
        pending: Optional[dict] = None,
    ) -> None:
        """Win32 canvas drag ends — commit subprocess position to Qt + stable anchor."""
        dlg = dialog or self._dialog
        if dlg is None or not pending or not self._win32_position_mode():
            return
        x = int(pending.get("x", 0))
        y = int(pending.get("y", 0))
        w = max(1, int(pending.get("w", 635)))
        h = max(1, int(pending.get("h", 635)))
        self._win32_last_xy = None
        self._stable_chrome_xy = (x, y)
        self._applying_subprocess_geometry = True
        try:
            self._pin_chrome_to_stable(dlg, (x, y))
        except Exception:
            pass
        finally:
            QTimer.singleShot(50, lambda: setattr(self, "_applying_subprocess_geometry", False))
        self.realign_win32_canvas_to_chrome(dlg, reason="canvas_drag:reconcile", xy=(x, y))
        self._schedule_iv_position_persist(x, y)
        if not self._geometry_pause_active(dlg):
            self.sync_geometry(
                dlg,
                reason="subprocess:drag_end",
                position_sync=True,
                skip_chrome_raise=True,
            )
        self.try_stack_chrome_above_canvas(dlg)

    def _flush_scheduled_sync_geometry(self) -> None:
        dlg = self._dialog
        if dlg is None:
            return
        skip_raise = self._geometry_sync_skip_raise
        self._geometry_sync_skip_raise = False
        reason = str(getattr(self, "_pending_geometry_reason", "") or "strip_drag:Move(coalesced)")
        self._pending_geometry_reason = ""
        self._apply_coalesced_geometry_step(
            dlg, reason=reason, skip_chrome_raise=skip_raise
        )

    def _flush_scheduled_raise_iv_chrome(self) -> None:
        dlg = self._dialog
        if dlg is None or getattr(self, "_canvas_user_drag_active", False):
            return
        if self._raise_chrome_lightweight_next:
            self._restack_chrome_for_canvas_interact(dlg)
        else:
            self._raise_iv_chrome_stack(dlg)

    def _schedule_raise_iv_chrome(
        self, dialog: Optional[QDialog] = None, *, lightweight: bool = False
    ) -> None:
        """Coalesce chrome re-stack requests (canvas click/focus can bury chrome on Windows)."""
        if getattr(self, "_canvas_user_drag_active", False):
            return
        dlg = dialog or self._dialog
        if dlg is None:
            return
        self._raise_chrome_lightweight_next = bool(lightweight)
        timer = self._raise_chrome_timer
        if not timer.isActive():
            timer.start(0)

    def _on_subprocess_url_drop(self, msg: dict) -> None:
        """URL dropped on dual-process canvas — same load path as dropping on IV chrome/player."""
        url = str(msg.get("url") or "").strip()
        if not url:
            return
        pw = self._parent_window
        if pw is None:
            return
        try:
            if hasattr(pw, "_safe_handle_dragdrop_load"):
                pw._safe_handle_dragdrop_load(url, reason="iv_canvas_url_drop")
            elif hasattr(pw, "_handle_global_drop"):
                pw._handle_global_drop(url)
            else:
                logger.debug("IV canvas url drop: no load handler on parent")
        except Exception as exc:
            logger.debug("IV canvas url drop handling failed: %s", exc)

    def _on_subprocess_canvas_interact(self) -> None:
        dlg = self._dialog
        pw = self._parent_window
        if pw is not None and dlg is not None:
            try:
                from modules.player_widgets import (
                    iv_note_canvas_click_dismisses_iv_menu,
                    iv_should_note_canvas_menu_dismiss,
                )

                relay_blocked = bool(self._canvas_pointer_relay_blocked)
                await_arm = bool(getattr(dlg, "_iv_await_canvas_interact_for_arm", False))
                session_end = float(getattr(self, "_iv_menu_session_ended_mono", 0.0) or 0.0)
                session_age_s = (
                    (time.monotonic() - session_end) if session_end > 0.0 else None
                )
                if iv_should_note_canvas_menu_dismiss(
                    self, dlg, relay_blocked=relay_blocked, session_age_s=session_age_s
                ):
                    reason = (
                        "canvas_interact:menu_blocked"
                        if relay_blocked
                        else "canvas_interact:menu_session"
                    )
                    iv_note_canvas_click_dismisses_iv_menu(self, pw, dlg, reason=reason)
                    try:
                        from modules.iv_canvas_geometry_debug import iv_canvas_geometry_debug_enabled

                        if iv_canvas_geometry_debug_enabled():
                            logger.info(
                                "[IV hover] canvas_interact note relay_blocked=%s await=%s session_age=%s",
                                relay_blocked,
                                await_arm,
                                None if session_age_s is None else round(session_age_s, 3),
                            )
                    except Exception:
                        pass
            except Exception:
                pass
        if pw is not None:
            try:
                if (
                    hasattr(pw, "is_volume_popup_open")
                    and pw.is_volume_popup_open()
                    and hasattr(pw, "_volume_popup_iv_hosted")
                    and pw._volume_popup_iv_hosted()
                ):
                    pw._hide_volume_popup(reason="outside_click_canvas")
                    return
            except Exception:
                logger.debug("IV canvas volume dismiss on interact failed", exc_info=True)
        if dlg is not None and self._iv_menu_blocks_chrome_topmost(dlg):
            pw = self._parent_window
            if pw is not None:
                try:
                    popup = QApplication.activePopupWidget()
                    if popup is not None:
                        # QMenu popups (fan account, settings, etc.): close only;
                        # iv_overlay_session_end handles autohide cleanup.
                        popup.close()
                    else:
                        from modules.player_widgets import _iv_dismiss_iv_menus_on_canvas_click

                        _iv_dismiss_iv_menus_on_canvas_click(pw)
                except Exception:
                    logger.debug("IV canvas menu dismiss on interact failed", exc_info=True)
            try:
                if pw is not None:
                    from modules.player_widgets import (
                        mark_iv_post_menu_hover_fixup_pending,
                        restore_iv_chrome_input_after_menu,
                    )

                    mark_iv_post_menu_hover_fixup_pending(pw, dlg)
                    restore_iv_chrome_input_after_menu(
                        pw, dlg, reason="canvas_interact:menu_dismiss"
                    )
                    QTimer.singleShot(
                        0,
                        lambda p=pw, d=dlg: restore_iv_chrome_input_after_menu(
                            p, d, reason="canvas_interact:menu_dismiss:deferred"
                        ),
                    )
            except Exception:
                pass
            self.schedule_chrome_restack_after_menu_canvas_dismiss(dlg)
            return
        dlg = self._dialog
        if self._chrome_drag_win32 and sys.platform == "win32":
            if dlg is not None and not self._iv_menu_blocks_chrome_topmost(dlg):
                self._reanchor_chrome_after_canvas_click(dlg)
            return
        if dlg is None or getattr(self, "_canvas_user_drag_active", False):
            return
        self._schedule_raise_iv_chrome(dlg, lightweight=False)

    def _raise_iv_chrome_stack(
        self, dialog: Optional[QDialog] = None, *, skip_chrome_raise: bool = False
    ) -> None:
        """Raise IV dialog and autohide hotspots/controls above the canvas subprocess."""
        dlg = dialog or self._dialog
        if dlg is not None and getattr(dlg, "_iv_chrome_suppressed_for_canvas_drag", False):
            return
        if not skip_chrome_raise:
            self._raise_iv_chrome(dlg)
        pw = self._parent_window
        if pw is not None and hasattr(pw, "_raise_iv_autohide_layers"):
            try:
                pw._raise_iv_autohide_layers(dlg, skip_chrome_raise=True)
            except TypeError:
                try:
                    pw._raise_iv_autohide_layers(dlg)
                except Exception:
                    pass
            except Exception:
                pass
        if not self._win32_position_mode():
            self._snap_chrome_qt_to_stable_if_drifted(dlg, reason="raise_stack")
        # Settings shares the topmost tier with pinned IV — keep it above after chrome restack.
        if pw is not None and hasattr(pw, "_raise_settings_dialog_above_iv"):
            try:
                pw._raise_settings_dialog_above_iv()
            except Exception:
                pass

    def _schedule_iv_position_persist(self, x: int, y: int) -> None:
        self._iv_position_persist_xy = (int(x), int(y))
        timer = self._iv_position_persist_timer
        if timer is None:
            timer = QTimer(self)
            timer.setSingleShot(True)
            timer.timeout.connect(self._flush_iv_position_persist)
            self._iv_position_persist_timer = timer
        timer.start(350)

    def _on_subprocess_canvas_drag_begin(self) -> None:
        """User is dragging the canvas — Win32 keeps chrome synced; else hide chrome."""
        if getattr(self, "_canvas_only_debug", False):
            return
        if self._handle_canvas_click_while_iv_menu_open():
            return
        self._canvas_user_drag_active = True
        dlg = self._dialog
        if dlg is None:
            return
        if self._chrome_drag_win32:
            self._set_chrome_hwnd_sync_allowed(True)
            self._send_chrome_hwnd_to_subprocess()
            return
        pw = self._parent_window
        if pw is not None and hasattr(pw, "_suppress_iv_chrome_for_canvas_drag"):
            try:
                pw._suppress_iv_chrome_for_canvas_drag(dlg)
            except Exception:
                pass
        self.sync_geometry(dlg, skip_chrome_raise=True)

    def _on_subprocess_canvas_drag_end(self) -> None:
        """Canvas drag finished — restore chrome at the synced position."""
        if getattr(self, "_canvas_only_debug", False):
            return
        dlg = self._dialog
        pending = self._pending_win32_canvas_geometry
        self._pending_win32_canvas_geometry = None
        self._canvas_user_drag_active = False
        if dlg is None:
            return
        self._set_chrome_hwnd_sync_allowed(False)
        if self._geometry_pause_active(dlg):
            self._pending_win32_canvas_geometry = None
            pending = None
        pw = self._parent_window
        try:
            if self._chrome_drag_win32:
                if pending:
                    guard = float(getattr(dlg, "_iv_open_geometry_guard_until", 0) or 0)
                    if guard > time.monotonic():
                        fg = dlg.frameGeometry()
                        px = int(pending.get("x", 0))
                        py = int(pending.get("y", 0))
                        if abs(px - fg.x()) > 4 or abs(py - fg.y()) > 4:
                            logger.debug(
                                "IV canvas: ignore stale drag reconcile on open "
                                "pending=(%s,%s) chrome=(%s,%s)",
                                px,
                                py,
                                fg.x(),
                                fg.y(),
                            )
                            self.realign_win32_canvas_to_chrome(
                                dlg, reason="open:stale_drag_guard", skip_stack=True
                            )
                            self._sync_subprocess_canvas_qt_to_stable(
                                dlg, reason="open:stale_drag_guard"
                            )
                            self.try_stack_chrome_above_canvas(dlg)
                            return
                    self.reconcile_canvas_after_canvas_drag(dlg, pending=pending)
                    return
            elif pw is not None and hasattr(pw, "_restore_iv_chrome_after_canvas_drag"):
                pw._restore_iv_chrome_after_canvas_drag(dlg)
            if not self._geometry_pause_active(dlg):
                self.sync_geometry(dlg, reason="subprocess:drag_end", position_sync=True)
                self._raise_iv_chrome_stack(dlg)
        except Exception as exc:
            logger.debug("IV canvas drag end chrome restore failed: %s", exc)

    def _apply_subprocess_geometry_report(self, msg: dict) -> None:
        """Mirror subprocess canvas geometry onto the IV chrome dialog (Qt reconcile)."""
        if self._geometry_pause_active():
            return
        dlg = self._dialog
        if dlg is None:
            return
        x = int(msg.get("x", 0))
        y = int(msg.get("y", 0))
        w = max(1, int(msg.get("w", 635)))
        h = max(1, int(msg.get("h", 635)))
        fg = dlg.frameGeometry()
        if (
            abs(fg.x() - x) <= 2
            and abs(fg.y() - y) <= 2
            and abs(fg.width() - w) <= 2
            and abs(fg.height() - h) <= 2
        ):
            return
        self._applying_subprocess_geometry = True
        try:
            fullscreen = bool(msg.get("fullscreen"))
            if fullscreen:
                state = dlg.windowState()
                if not (state & Qt.WindowState.WindowFullScreen):
                    dlg.setWindowState(state | Qt.WindowState.WindowFullScreen)
            else:
                state = dlg.windowState()
                if state & Qt.WindowState.WindowFullScreen:
                    dlg.setWindowState(state & ~Qt.WindowState.WindowFullScreen)
                if fg.width() == w and fg.height() == h:
                    dlg.move(x, y)
                else:
                    dlg.setGeometry(x, y, w, h)
            self._schedule_iv_position_persist(x, y)
            self._stable_chrome_xy = (int(x), int(y))
            logger.debug(
                "IV canvas geometry report from subprocess x=%s y=%s w=%s h=%s fs=%s",
                x,
                y,
                w,
                h,
                fullscreen,
            )
        except Exception as exc:
            logger.debug("IV canvas subprocess geometry apply failed: %s", exc)
        finally:
            QTimer.singleShot(50, lambda: setattr(self, "_applying_subprocess_geometry", False))

    def _on_subprocess_pointer_move(self, msg: dict) -> None:
        dlg = self._dialog
        if (
            dlg is not None
            and self._win32_position_mode()
            and not getattr(self, "_canvas_user_drag_active", False)
            and not self._iv_menu_blocks_chrome_topmost(dlg)
        ):
            self._maybe_heal_chrome_drift_once(
                dlg, reason="pointer_move", throttle_ms=400
            )
        if dlg is not None and self._geometry_pause_active(dlg):
            return
        if (
            dlg is not None
            and not getattr(self, "_canvas_user_drag_active", False)
            and not getattr(self, "_canvas_cover_pan_suppress_autohide", False)
            and not self._iv_menu_blocks_chrome_topmost(dlg)
            and not self._win32_position_mode()
        ):
            self._schedule_raise_iv_chrome(dlg)
        pw = self._parent_window
        if pw is None or not hasattr(pw, "_on_iv_canvas_pointer_move"):
            return
        try:
            pw._on_iv_canvas_pointer_move(int(msg.get("x", 0)), int(msg.get("y", 0)))
        except Exception as exc:
            logger.debug("IV canvas pointer move hook failed: %s", exc)

    def _on_subprocess_cover_pan_suppress(self, msg: dict) -> None:
        """Zoomed cover drag-pan in subprocess — block autohide hotspot reveals."""
        self._canvas_cover_pan_suppress_autohide = bool(msg.get("active", False))

    def _flush_iv_position_persist(self) -> None:
        xy = self._iv_position_persist_xy
        if xy is None:
            return
        pw = self._parent_window
        if pw is None or not hasattr(pw, "settings"):
            return
        try:
            pw.settings["image_viewer_position"] = [xy[0], xy[1]]
            if hasattr(pw, "save_settings"):
                pw.save_settings()
        except Exception:
            pass

    def _on_subprocess_cover_load_result(self, msg: dict) -> None:
        try:
            from modules.iv_canvas_offload import handle_iv_subprocess_cover_load_result

            handle_iv_subprocess_cover_load_result(
                self,
                self._parent_window,
                bool(msg.get("ok")),
                str(msg.get("path") or ""),
            )
        except Exception as exc:
            logger.debug("IV canvas cover load result handling failed: %s", exc)

    def _on_subprocess_canvas_presented(self) -> None:
        """Canvas is visible with cover — reveal held chrome so both appear together."""
        try:
            from modules.iv_canvas_offload import handle_iv_subprocess_canvas_presented

            handle_iv_subprocess_canvas_presented(self, self._parent_window)
        except Exception as exc:
            logger.debug("IV canvas presented handling failed: %s", exc)

    def _on_subprocess_geometry_report(self, msg: dict) -> None:
        """User moved/resized the canvas window — mirror onto the IV chrome dialog."""
        if getattr(self, "_canvas_only_debug", False):
            return
        if not getattr(self, "_canvas_user_drag_active", False):
            return
        if self._chrome_drag_win32:
            self._pending_win32_canvas_geometry = dict(msg)
            return
        self._apply_subprocess_geometry_report(msg)

    def sync_geometry(
        self,
        dialog: Optional[QDialog] = None,
        *,
        skip_chrome_raise: bool = False,
        reason: str = "",
        position_sync: Optional[bool] = None,
        ignore_geometry_pause: bool = False,
    ) -> None:
        dlg = dialog or self._dialog
        if (
            not ignore_geometry_pause
            and dlg is not None
            and bool(getattr(self, "_grip_sync_paused", False))
            and not self._grip_sync_allowed(reason)
        ):
            return
        if (
            not ignore_geometry_pause
            and dlg is not None
            and self._geometry_pause_active(dlg)
        ):
            return
        sock = self._socket
        if dlg is None or sock is None or sock.state() != QLocalSocket.LocalSocketState.ConnectedState:
            return
        # Canvas-led Win32 drag: subprocess owns canvas position; main must not echo IPC.
        if (
            self._chrome_drag_win32
            and getattr(self, "_canvas_user_drag_active", False)
            and not bool(getattr(dlg, "_iv_chrome_user_drag_active", False))
        ):
            return
        try:
            fg = dlg.frameGeometry()
            live_xy = (int(fg.x()), int(fg.y()))
            wh = self._geometry_wh_for_ipc(dlg)
            chrome_drag = bool(getattr(dlg, "_iv_chrome_user_drag_active", False))
            canvas_drag = bool(getattr(self, "_canvas_user_drag_active", False))
            if position_sync is None:
                position_sync = self._position_sync_for_reason(reason, chrome_drag=chrome_drag)
            xy = self._xy_for_geometry_ipc(dlg, live_xy=live_xy, position_sync=bool(position_sync))
            fullscreen = self._iv_dialog_fullscreen(dlg)
            if fullscreen and not chrome_drag and not canvas_drag:
                position_sync = True
                xy = live_xy
                self._stable_chrome_xy = xy
            if getattr(self, "_subprocess_transition_active", False):
                visible = False
            elif getattr(dlg, "_iv_closing", False) or getattr(self, "_warm_standby", False):
                visible = False
            elif getattr(self, "_canvas_user_drag_active", False):
                visible = True
            else:
                # Qt reports isVisible()=True while minimized — canvas must still hide with chrome.
                try:
                    minimized = bool(dlg.isMinimized()) or bool(
                        dlg.windowState() & Qt.WindowState.WindowMinimized
                    )
                except RuntimeError:
                    minimized = False
                if minimized or getattr(dlg, "_iv_os_minimized", False):
                    visible = False
                else:
                    try:
                        visible = dlg.isVisible()
                    except RuntimeError:
                        visible = True
            if getattr(self, "_canvas_only_debug", False):
                visible = True
            msg = geometry_message(
                x=xy[0],
                y=xy[1],
                w=wh[0],
                h=wh[1],
                fullscreen=fullscreen,
                pinned=self._pinned(),
                visible=visible,
                reason=str(reason or ""),
                position_sync=bool(position_sync),
            )
            sock.write(encode_message(msg))
            sock.flush()
            try:
                from modules.iv_canvas_geometry_debug import log_geometry_sync

                log_geometry_sync(
                    reason=str(reason or ""),
                    sent_xy=xy,
                    live_xy=live_xy,
                    stable_xy=self._stable_chrome_xy,
                    wh=wh,
                    position_sync=bool(position_sync),
                    chrome_drag=chrome_drag,
                    canvas_drag=canvas_drag,
                    win32=self._win32_position_mode(),
                )
            except Exception:
                logger.debug(
                    "IV canvas geometry x=%s y=%s w=%s h=%s fs=%s vis=%s reason=%s pos_sync=%s",
                    msg["x"],
                    msg["y"],
                    msg["w"],
                    msg["h"],
                    msg["fullscreen"],
                    msg["visible"],
                    msg.get("reason", ""),
                    msg.get("position_sync", True),
                )
            if (
                not skip_chrome_raise
                and visible
                and not getattr(self, "_subprocess_transition_active", False)
                and not getattr(self, "_canvas_user_drag_active", False)
                and not bool(getattr(dlg, "_iv_grip_drag", None))
                and not bool(getattr(dlg, "_iv_grip_resize_chrome_hidden", False))
                and not self._iv_interactive_resize_active(dlg)
                and not bool(getattr(dlg, "_iv_chrome_user_drag_active", False))
                and not self._iv_menu_blocks_chrome_topmost(dlg)
            ):
                if self._chrome_drag_win32 and sys.platform == "win32":
                    self._focus_chrome_above_canvas(dlg)
                    if fullscreen:
                        self._schedule_deferred_chrome_stack(
                            dlg, reason=f"sync:{reason or 'geometry'}:fs"
                        )
                else:
                    self._raise_iv_chrome_stack(dlg)
        except Exception as exc:
            logger.debug("IV canvas geometry sync failed: %s", exc)

    def park_for_reuse(self) -> bool:
        """Detach from the IV dialog and keep the ready worker for the next open."""
        self._cancel_cover_push_work()
        if not self._ready or not self.process_alive():
            return False
        sock = self._socket
        if sock is None or sock.state() != QLocalSocket.LocalSocketState.ConnectedState:
            return False
        dlg = self._dialog
        if dlg is not None and self._event_filter is not None:
            try:
                dlg.removeEventFilter(self._event_filter)
            except Exception:
                pass
        self._event_filter = None
        self._dialog = None
        self._warm_standby = True
        self._canvas_user_drag_active = False
        self._canvas_cover_pan_suppress_autohide = False
        self._subprocess_transition_active = False
        self._canvas_pointer_relay_blocked = False
        self._canvas_menu_dismiss_active = False
        self._canvas_interact_during_menu_blocked_mono = 0.0
        self._iv_menu_session_ended_mono = 0.0
        self._win32_last_xy = None
        self._win32_last_wh = None
        self._stable_chrome_xy = None
        self._pending_win32_canvas_geometry = None
        self._iv_warm_reclaim_pending = False
        self._last_playback_sent = None
        try:
            from modules.iv_canvas_offload import _iv_reset_cover_push_dedup

            _iv_reset_cover_push_dedup(self)
        except Exception:
            self._last_cover_delivered_logical_key = None
        try:
            from modules.iv_canvas_offload import cleanup_iv_canvas_session_dir

            cleanup_iv_canvas_session_dir(self._session_id, remove_root=False)
        except Exception:
            pass
        self._last_cover_push_key = None
        self._cover_push_deferred = False
        self._pending_cover_push = None
        self._cover_push_file_cache = {}
        self._iv_pending_hq_cover_after_load = False
        self._iv_pending_hq_artist_push = False
        self._iv_url_load_finish_pending = False
        self._iv_url_sync_loading = False
        try:
            sock.write(encode_message(standby_message()))
            sock.flush()
        except Exception as exc:
            logger.debug("IV canvas standby send failed: %s", exc)
            return False
        # Hide via geometry IPC as a belt-and-suspenders with standby.
        try:
            sock.write(
                encode_message(
                    geometry_message(
                        x=0,
                        y=0,
                        w=635,
                        h=635,
                        fullscreen=False,
                        pinned=self._pinned(),
                        visible=False,
                        reason="warm:park",
                        position_sync=False,
                    )
                )
            )
            sock.flush()
        except Exception:
            pass
        logger.info(
            "IV canvas parked for warm pool session=%s pid=%s",
            self._session_id,
            getattr(self._process, "pid", None),
        )
        return True

    def stop(self, *, wait_timeout: float = 2.0) -> None:
        """Stop the canvas worker.

        ``wait_timeout`` is how long to wait for a clean exit before terminate/kill.
        App shutdown should pass a small value (e.g. 0.2) so close doesn't stall up to 2s
        when the idle-prewarm worker is alive.
        """
        self._stopping = True
        self._stop_alive_watch()
        self._cancel_cover_push_work()
        try:
            from modules.iv_canvas_offload import cleanup_iv_canvas_session_dir

            cleanup_iv_canvas_session_dir(self._session_id, remove_root=True)
        except Exception:
            pass
        sock = self._socket
        if sock is not None and sock.state() == QLocalSocket.LocalSocketState.ConnectedState:
            try:
                sock.write(encode_message(close_message()))
                sock.flush()
                sock.waitForBytesWritten(150 if wait_timeout < 1.0 else 300)
            except Exception:
                pass
            try:
                sock.disconnectFromServer()
            except Exception:
                pass
        self._socket = None
        self._ready = False
        self._canvas_hwnd = None
        self._win32_last_xy = None
        self._stable_chrome_xy = None
        self._pending_win32_canvas_geometry = None
        proc = self._process
        self._process = None
        if proc is not None and proc.poll() is None:
            try:
                proc.wait(timeout=max(0.05, float(wait_timeout)))
            except Exception:
                try:
                    proc.terminate()
                except Exception:
                    pass
                try:
                    proc.wait(timeout=0.2)
                except Exception:
                    try:
                        proc.kill()
                    except Exception:
                        pass
        dlg = self._dialog
        if dlg is not None and self._event_filter is not None:
            try:
                dlg.removeEventFilter(self._event_filter)
            except Exception:
                pass
        self._event_filter = None
        self._dialog = None
        logger.info("IV canvas subprocess stopped session=%s", self._session_id)
