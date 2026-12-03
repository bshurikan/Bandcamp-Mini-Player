"""Off-process loading spinner entry (``--overlay-spinner``).

Owns a tiny Qt event loop so the loading chrome stays smooth while the main GUI hitches.
Commands arrive as JSON-lines on stdin (same transport style as the enrich helper)::

    {"cmd": "show", "x": 0, "y": 0, "w": 320, "h": 240, "status": "Loading...", "tips": false, "compact": false, "owner_hwnd": 0}
    {"cmd": "move", "x": 0, "y": 0, "w": 320, "h": 240, "compact": false}
    {"cmd": "status", "text": "Shutting Down...", "tips": false, "tip": null}
    {"cmd": "raise"}
    {"cmd": "hide"}
    {"cmd": "shutdown"}

``x``/``y`` are global screen coordinates. ``owner_hwnd`` is a Win32 owner (not SetParent).
"""

from __future__ import annotations

import json
import logging
import queue
import sys
import threading
from typing import Any, Optional

from PySide6.QtWidgets import QApplication
from PySide6.QtCore import QTimer

from modules.overlay_spinner_window import OverlaySpinnerWindow

logger = logging.getLogger("bandcamp.overlay_spinner")


class OverlaySpinnerProcess:
    def __init__(self) -> None:
        self._win = OverlaySpinnerWindow()
        self._cmd_q: queue.Queue = queue.Queue()
        self._poll = QTimer()
        self._poll.setInterval(16)
        self._poll.timeout.connect(self._drain_commands)
        self._poll.start()
        self._stdin_thread = threading.Thread(
            target=self._stdin_loop, name="overlay-spinner-stdin", daemon=True
        )
        self._stdin_thread.start()
        # Native HWND early so the host can SetWindowPos during parent-window drag (IV-style).
        self._ensure_native()
        self._emit_ready()

    def _stdin_loop(self) -> None:
        # Read UTF-8 bytes explicitly — Windows text stdin often uses cp1252 and mojibakes "…".
        try:
            stream = getattr(sys.stdin, "buffer", None) or sys.stdin
            while True:
                raw = stream.readline()
                if not raw:
                    break
                if isinstance(raw, bytes):
                    line = raw.decode("utf-8", "replace").strip()
                else:
                    line = (raw or "").strip()
                if not line:
                    continue
                try:
                    msg = json.loads(line)
                except Exception:
                    continue
                if isinstance(msg, dict):
                    self._cmd_q.put(msg)
        except Exception:
            pass
        self._cmd_q.put({"cmd": "shutdown"})

    def _drain_commands(self) -> None:
        while True:
            try:
                msg = self._cmd_q.get_nowait()
            except queue.Empty:
                break
            self._handle(msg)

    def _ensure_native(self) -> None:
        """Force a native window handle so we can set HWND owner before first visible show."""
        try:
            self._win.winId()
        except Exception:
            pass

    def _spinner_hwnd(self) -> int:
        try:
            return int(self._win._hwnd() or 0)
        except Exception:
            return 0

    def _emit_ready(self) -> None:
        hwnd = self._spinner_hwnd()
        try:
            # Host parses ``hwnd=`` for direct SetWindowPos sync (no IPC lag on drag).
            sys.stdout.write(f"overlay_spinner_ready hwnd={hwnd}\n")
            sys.stdout.flush()
        except Exception:
            pass

    def _emit_shown(self) -> None:
        hwnd = self._spinner_hwnd()
        try:
            sys.stdout.write(f"overlay_spinner_shown hwnd={hwnd}\n")
            sys.stdout.flush()
        except Exception:
            pass

    def _handle(self, msg: dict[str, Any]) -> None:
        cmd = str(msg.get("cmd") or "").strip().lower()
        if cmd == "shutdown":
            try:
                self._win.hide_chrome()
            except Exception:
                pass
            app = QApplication.instance()
            if app is not None:
                app.quit()
            return
        if cmd == "hide":
            self._win.hide_chrome()
            return
        if cmd == "raise":
            try:
                self._win.raise_topmost()
            except Exception:
                pass
            return
        if cmd == "status":
            self._win.set_chrome(
                status=msg.get("text"),
                tips=bool(msg.get("tips", False)),
                tip_text=msg.get("tip"),
                compact=bool(msg.get("compact", False)),
                status_compact=bool(msg.get("status_compact", False)),
            )
            return
        if cmd in ("show", "move"):
            # Win32 owner only (never SetParent into the Qt cover — opaque paint hides WS_CHILD).
            owner = int(msg.get("owner_hwnd") or msg.get("parent_hwnd") or 0)
            if owner:
                self._ensure_native()
                self._win.apply_owner_hwnd(owner)
            self._win.set_chrome(
                status=msg.get("status"),
                tips=bool(msg.get("tips", False)),
                tip_text=msg.get("tip"),
                compact=bool(msg.get("compact", False)),
                status_compact=bool(msg.get("status_compact", False)),
            )
            x = int(msg.get("x") or 0)
            y = int(msg.get("y") or 0)
            w = msg.get("w")
            h = msg.get("h")
            if cmd == "show":
                self._win.show_at(x, y, w, h)
                self._emit_shown()
            else:
                # Prefer host-side Win32 moves during drag; IPC move remains a fallback.
                ww = max(120, int(w)) if w else self._win.width()
                hh = max(100, int(h)) if h else self._win.height()
                # One geometry write so move+resize does not briefly paint at the old spot.
                self._win.setFixedSize(ww, hh)
                self._win.setGeometry(x, y, ww, hh)
                if self._win.isVisible():
                    self._win.raise_topmost()
            return


def run(argv: Optional[list[str]] = None) -> int:
    args = list(argv if argv is not None else sys.argv[1:])
    args = [a for a in args if a != "--overlay-spinner"]
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s - %(name)s - %(levelname)s - %(message)s",
        stream=sys.stderr,
    )
    app = QApplication([sys.argv[0], *args] if args else [sys.argv[0]])
    app.setQuitOnLastWindowClosed(False)
    OverlaySpinnerProcess()
    return int(app.exec())


if __name__ == "__main__":
    raise SystemExit(run(sys.argv[1:]))
