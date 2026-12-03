"""JSON-line IPC between the main app and the IV canvas subprocess (Phase 0)."""

from __future__ import annotations

import json
from typing import Any, Optional


SOCKET_PREFIX = "BeniIVCanvas_"


def socket_name(session_id: str) -> str:
    sid = str(session_id or "").strip()
    if not sid:
        raise ValueError("session_id required")
    return f"{SOCKET_PREFIX}{sid}"


def encode_message(payload: dict[str, Any]) -> bytes:
    return (json.dumps(payload, separators=(",", ":")) + "\n").encode("utf-8")


def decode_messages(buffer: bytearray) -> tuple[list[dict[str, Any]], bytearray]:
    """Split a byte buffer into complete JSON-line messages; return remainder."""
    out: list[dict[str, Any]] = []
    while True:
        try:
            nl = buffer.index(b"\n")
        except ValueError:
            break
        line = bytes(buffer[:nl]).decode("utf-8", errors="replace").strip()
        del buffer[: nl + 1]
        if not line:
            continue
        try:
            obj = json.loads(line)
        except json.JSONDecodeError:
            continue
        if isinstance(obj, dict):
            out.append(obj)
    return out, buffer


def geometry_message(
    *,
    x: int,
    y: int,
    w: int,
    h: int,
    fullscreen: bool,
    pinned: bool,
    visible: bool,
    reason: str = "",
    position_sync: bool = True,
) -> dict[str, Any]:
    return {
        "type": "geometry",
        "x": int(x),
        "y": int(y),
        "w": max(1, int(w)),
        "h": max(1, int(h)),
        "fullscreen": bool(fullscreen),
        "pinned": bool(pinned),
        "visible": bool(visible),
        "reason": str(reason or ""),
        "position_sync": bool(position_sync),
    }


def menu_state_message(*, open: bool) -> dict[str, Any]:
    """Main → subprocess: IV menu open/close (suppress canvas drag during menus)."""
    return {"type": "menu_state", "open": bool(open)}


def menu_dismiss_click_message(*, x: int, y: int) -> dict[str, Any]:
    """Subprocess → main: canvas click while menu open — forward to chrome."""
    return {"type": "menu_dismiss_click", "x": int(x), "y": int(y)}


def geometry_report_message(
    *,
    x: int,
    y: int,
    w: int,
    h: int,
    fullscreen: bool,
) -> dict[str, Any]:
    """Subprocess → main: user moved/resized the canvas window."""
    return {
        "type": "geometry_report",
        "x": int(x),
        "y": int(y),
        "w": max(1, int(w)),
        "h": max(1, int(h)),
        "fullscreen": bool(fullscreen),
    }


def canvas_drag_begin_message() -> dict[str, Any]:
    """Subprocess → main: user started dragging the canvas window."""
    return {"type": "canvas_drag_begin"}


def canvas_drag_end_message() -> dict[str, Any]:
    """Subprocess → main: user finished dragging the canvas window."""
    return {"type": "canvas_drag_end"}


def canvas_interact_message() -> dict[str, Any]:
    """Subprocess → main: user clicked/pressed the canvas — re-stack chrome above."""
    return {"type": "canvas_interact"}


def canvas_context_menu_message(*, x: int, y: int) -> dict[str, Any]:
    """Subprocess → main: right-click on canvas — show IV context menu at global pos."""
    return {"type": "canvas_context_menu", "x": int(x), "y": int(y)}


def canvas_toggle_fullscreen_message() -> dict[str, Any]:
    """Subprocess → main: middle/double-click canvas — toggle IV fullscreen."""
    return {"type": "canvas_toggle_fullscreen"}


def canvas_escape_message() -> dict[str, Any]:
    """Subprocess → main: Esc pressed on canvas (stuck-state safety / close IV)."""
    return {"type": "canvas_escape"}


def pointer_move_message(*, x: int, y: int) -> dict[str, Any]:
    """Subprocess → main: global cursor position for IV autohide hit-testing."""
    return {"type": "pointer_move", "x": int(x), "y": int(y)}


def cover_pan_suppress_message(*, active: bool) -> dict[str, Any]:
    """Subprocess → main: zoomed cover drag-pan — suppress autohide hotspot hit-testing."""
    return {"type": "cover_pan_suppress", "active": bool(active)}


def close_message() -> dict[str, Any]:
    return {"type": "close"}


def standby_message() -> dict[str, Any]:
    """Main → subprocess: hide and reset for warm-pool reuse (do not quit)."""
    return {"type": "standby"}


def ready_message(*, pid: int) -> dict[str, Any]:
    return {"type": "ready", "pid": int(pid)}


def canvas_hwnd_message(*, hwnd: int) -> dict[str, Any]:
    """Subprocess → main: native canvas window handle (Windows HWND as int)."""
    return {"type": "canvas_hwnd", "hwnd": int(hwnd)}


def chrome_hwnd_message(*, hwnd: int) -> dict[str, Any]:
    """Main → subprocess: native IV chrome dialog handle (Windows HWND as int)."""
    return {"type": "chrome_hwnd", "hwnd": int(hwnd)}


def settings_message(data: dict[str, Any]) -> dict[str, Any]:
    return {"type": "settings", "data": dict(data or {})}


def palette_message(data: dict[str, Any]) -> dict[str, Any]:
    return {"type": "palette", "data": dict(data or {})}


def playback_message(
    *,
    current_time: float,
    duration: float,
    playing: bool,
) -> dict[str, Any]:
    return {
        "type": "playback",
        "current_time": float(current_time or 0),
        "duration": float(duration or 0),
        "playing": bool(playing),
    }


def cover_message(*, path: str, fit_contain: bool) -> dict[str, Any]:
    return {"type": "cover", "path": str(path), "fit_contain": bool(fit_contain)}


def clear_cover_message() -> dict[str, Any]:
    """Main → subprocess: drop visible cover before a fresh push (avoids warm-pool flash)."""
    return {"type": "clear_cover"}


def cover_transform_message(**fields: Any) -> dict[str, Any]:
    return {"type": "cover_transform", **fields}


def loading_message(*, loading: bool) -> dict[str, Any]:
    return {"type": "loading", "loading": bool(loading)}


def shader_resize_pause_message(*, paused: bool) -> dict[str, Any]:
    """Main → subprocess: freeze shader GL renders during interactive IV grip resize."""
    return {"type": "shader_resize_pause", "paused": bool(paused)}


def cover_load_result_message(*, ok: bool, path: str) -> dict[str, Any]:
    """Subprocess → main: async cover decode finished (or failed / truncated read)."""
    return {"type": "cover_load_result", "ok": bool(ok), "path": str(path or "")}


def canvas_presented_message() -> dict[str, Any]:
    """Subprocess → main: cover+geometry ready; chrome may reveal, then canvas_show."""
    return {"type": "canvas_presented"}


def canvas_show_message() -> dict[str, Any]:
    """Main → subprocess: map the canvas window (paired with chrome opacity reveal)."""
    return {"type": "canvas_show"}


def canvas_pointer_relay_message(*, blocked: bool) -> dict[str, Any]:
    """Main → subprocess: pause canvas pointer relay while IV menus are open."""
    return {"type": "canvas_pointer_relay", "blocked": bool(blocked)}


def chrome_hwnd_sync_message(*, allowed: bool) -> dict[str, Any]:
    """Main → subprocess: allow moving chrome HWND during canvas drag only."""
    return {"type": "chrome_hwnd_sync", "allowed": bool(allowed)}


def url_drop_message(*, url: str) -> dict[str, Any]:
    """Subprocess → main: Bandcamp URL dropped onto the canvas (load like player drop)."""
    return {"type": "url_drop", "url": str(url or "").strip()}
