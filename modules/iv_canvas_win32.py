"""Win32 helpers for IV canvas subprocess window sync (Windows only)."""

from __future__ import annotations

import sys
from typing import Any, Optional


def get_window_rect(hwnd: int) -> tuple[int, int, int, int] | None:
    """Return physical (x, y, w, h) for a top-level HWND, or None if unavailable."""
    if sys.platform != "win32":
        return None
    handle = int(hwnd or 0)
    if handle <= 0:
        return None
    try:
        import ctypes

        user32 = ctypes.windll.user32  # type: ignore[attr-defined]
        if not user32.IsWindow(handle):
            return None
        rect = ctypes.wintypes.RECT()
        if not user32.GetWindowRect(handle, ctypes.byref(rect)):
            return None
        x = int(rect.left)
        y = int(rect.top)
        w = max(1, int(rect.right - rect.left))
        h = max(1, int(rect.bottom - rect.top))
        return (x, y, w, h)
    except Exception:
        return None


def hwnd_dpi_scale(hwnd: int = 0) -> float:
    """Physical/logical scale for an HWND (GetDpiForWindow / 96). Falls back to 1.0."""
    if sys.platform != "win32":
        return 1.0
    handle = int(hwnd or 0)
    if handle <= 0:
        return 1.0
    try:
        import ctypes

        user32 = ctypes.windll.user32  # type: ignore[attr-defined]
        if not user32.IsWindow(handle):
            return 1.0
        get_dpi = getattr(user32, "GetDpiForWindow", None)
        if get_dpi is None:
            return 1.0
        dpi = int(get_dpi(handle) or 0)
        if dpi <= 0:
            return 1.0
        return max(1.0, float(dpi) / 96.0)
    except Exception:
        return 1.0


def widget_dpi_scale(widget: Any = None, hwnd: int = 0) -> float:
    """Best-effort DPR for Qt logical → Win32 physical conversion."""
    if widget is not None:
        try:
            dpr = float(widget.devicePixelRatioF())
            if dpr > 0.0:
                return dpr
        except Exception:
            pass
        try:
            screen = widget.screen()
            if screen is not None:
                dpr = float(screen.devicePixelRatio())
                if dpr > 0.0:
                    return dpr
        except Exception:
            pass
    scale = hwnd_dpi_scale(hwnd)
    return scale if scale > 0.0 else 1.0


def logical_to_native_xywh(
    x: int,
    y: int,
    w: int,
    h: int,
    scale: float,
) -> tuple[int, int, int, int]:
    """Convert Qt logical frameGeometry to Win32 SetWindowPos physical pixels."""
    s = float(scale) if scale and scale > 0.0 else 1.0
    if abs(s - 1.0) < 1e-6:
        return int(x), int(y), max(1, int(w)), max(1, int(h))
    return (
        int(round(float(x) * s)),
        int(round(float(y) * s)),
        max(1, int(round(float(w) * s))),
        max(1, int(round(float(h) * s))),
    )


def move_window_hwnd(
    hwnd: int,
    *,
    x: int,
    y: int,
    w: int,
    h: int,
    move_only: bool = True,
) -> bool:
    """Move/resize a top-level HWND using physical screen pixels (SetWindowPos)."""
    if sys.platform != "win32":
        return False
    handle = int(hwnd or 0)
    if handle <= 0:
        return False
    try:
        import ctypes

        user32 = ctypes.windll.user32  # type: ignore[attr-defined]
        if not user32.IsWindow(handle):
            return False
        SWP_NOZORDER = 0x0004
        SWP_NOACTIVATE = 0x0010
        SWP_NOSIZE = 0x0001
        flags = SWP_NOZORDER | SWP_NOACTIVATE
        if move_only:
            flags |= SWP_NOSIZE
            return bool(
                user32.SetWindowPos(handle, None, int(x), int(y), 0, 0, flags)
            )
        return bool(
            user32.SetWindowPos(
                handle,
                None,
                int(x),
                int(y),
                max(1, int(w)),
                max(1, int(h)),
                flags,
            )
        )
    except Exception:
        return False


def move_window_hwnd_qt(
    hwnd: int,
    *,
    x: int,
    y: int,
    w: int,
    h: int,
    move_only: bool = True,
    widget: Any = None,
    scale: Optional[float] = None,
) -> bool:
    """Move/resize HWND from Qt logical coordinates (frameGeometry / client size).

    Qt High-DPI uses logical pixels; SetWindowPos expects physical pixels. Passing
    logical sizes unscaled makes the canvas HWND half-size at 200% DPI and fights
    drift-heal (live ≈ stable / dpr).
    """
    handle = int(hwnd or 0)
    if handle <= 0:
        return False
    if scale is None:
        scale = widget_dpi_scale(widget, handle)
    nx, ny, nw, nh = logical_to_native_xywh(x, y, w, h, float(scale or 1.0))
    return move_window_hwnd(
        handle, x=nx, y=ny, w=nw, h=nh, move_only=move_only
    )


def move_canvas_hwnd(
    hwnd: int,
    *,
    x: int,
    y: int,
    w: int,
    h: int,
    move_only: bool = True,
    widget: Any = None,
    scale: Optional[float] = None,
) -> bool:
    """Move/resize canvas (or chrome) HWND from Qt logical coordinates."""
    if widget is not None or scale is not None:
        return move_window_hwnd_qt(
            hwnd,
            x=x,
            y=y,
            w=w,
            h=h,
            move_only=move_only,
            widget=widget,
            scale=scale,
        )
    return move_window_hwnd(hwnd, x=x, y=y, w=w, h=h, move_only=move_only)


def set_window_visible(hwnd: int, visible: bool) -> bool:
    """Show or hide a top-level HWND without Qt."""
    if sys.platform != "win32":
        return False
    handle = int(hwnd or 0)
    if handle <= 0:
        return False
    try:
        import ctypes

        user32 = ctypes.windll.user32  # type: ignore[attr-defined]
        if not user32.IsWindow(handle):
            return False
        cmd = 5 if visible else 0  # SW_SHOW / SW_HIDE
        return bool(user32.ShowWindow(handle, cmd))
    except Exception:
        return False


def stack_window_above(hwnd: int, hwnd_insert_after: int, *, no_redraw: bool = True) -> bool:
    """Place *hwnd* directly above *hwnd_insert_after* without moving, resizing, or activating."""
    if sys.platform != "win32":
        return False
    top = int(hwnd or 0)
    after = int(hwnd_insert_after or 0)
    if top <= 0 or after <= 0:
        return False
    try:
        import ctypes

        user32 = ctypes.windll.user32  # type: ignore[attr-defined]
        if not user32.IsWindow(top) or not user32.IsWindow(after):
            return False
        SWP_NOMOVE = 0x0002
        SWP_NOSIZE = 0x0001
        SWP_NOACTIVATE = 0x0010
        SWP_NOREDRAW = 0x0080
        flags = SWP_NOMOVE | SWP_NOSIZE | SWP_NOACTIVATE
        if no_redraw:
            flags |= SWP_NOREDRAW
        return bool(user32.SetWindowPos(top, after, 0, 0, 0, 0, flags))
    except Exception:
        return False


def activate_window_hwnd(hwnd: int) -> bool:
    """Bring HWND to foreground so Qt chrome can paint :hover after canvas menu dismiss.

    Uses AttachThreadInput when SetForegroundWindow alone is blocked by Windows focus rules
    (common after clicking a WS_EX_NOACTIVATE canvas HWND).
    """
    if sys.platform != "win32":
        return False
    handle = int(hwnd or 0)
    if handle <= 0:
        return False
    try:
        import ctypes

        user32 = ctypes.windll.user32  # type: ignore[attr-defined]
        kernel32 = ctypes.windll.kernel32  # type: ignore[attr-defined]
        if not user32.IsWindow(handle):
            return False

        SW_SHOW = 5
        fg = int(user32.GetForegroundWindow() or 0)
        cur_tid = int(kernel32.GetCurrentThreadId() or 0)
        fg_tid = int(user32.GetWindowThreadProcessId(fg, None) or 0) if fg else 0
        our_tid = int(user32.GetWindowThreadProcessId(handle, None) or 0)
        attached_fg = False
        attached_our = False
        try:
            if fg and fg_tid and cur_tid and fg_tid != cur_tid:
                attached_fg = bool(user32.AttachThreadInput(cur_tid, fg_tid, True))
            if our_tid and cur_tid and our_tid != cur_tid:
                attached_our = bool(user32.AttachThreadInput(cur_tid, our_tid, True))
            try:
                user32.BringWindowToTop(handle)
            except Exception:
                pass
            try:
                user32.ShowWindow(handle, SW_SHOW)
            except Exception:
                pass
            ok = bool(user32.SetForegroundWindow(handle))
            try:
                user32.SetActiveWindow(handle)
            except Exception:
                pass
            try:
                user32.SetFocus(handle)
            except Exception:
                pass
            return ok or bool(user32.GetForegroundWindow() == handle)
        finally:
            if attached_our:
                try:
                    user32.AttachThreadInput(cur_tid, our_tid, False)
                except Exception:
                    pass
            if attached_fg:
                try:
                    user32.AttachThreadInput(cur_tid, fg_tid, False)
                except Exception:
                    pass
    except Exception:
        return False


def post_mousemove_hwnd(hwnd: int, client_x: int, client_y: int) -> bool:
    """Post WM_MOUSEMOVE to HWND (client coords) to restart native mouse-leave/hover tracking."""
    if sys.platform != "win32":
        return False
    handle = int(hwnd or 0)
    if handle <= 0:
        return False
    try:
        import ctypes

        user32 = ctypes.windll.user32  # type: ignore[attr-defined]
        if not user32.IsWindow(handle):
            return False
        WM_MOUSEMOVE = 0x0200
        x = max(0, int(client_x)) & 0xFFFF
        y = max(0, int(client_y)) & 0xFFFF
        lparam = (y << 16) | x
        return bool(user32.PostMessageW(handle, WM_MOUSEMOVE, 0, lparam))
    except Exception:
        return False


def post_click_hwnd(hwnd: int, client_x: int, client_y: int) -> bool:
    """Post a silent left click to HWND (client coords).

    Used to wake Qt/Windows mouse tracking after a WS_EX_NOACTIVATE canvas click
    dismisses an IV menu — same recovery path as a real chrome click, without moving
    the cursor.
    """
    if sys.platform != "win32":
        return False
    handle = int(hwnd or 0)
    if handle <= 0:
        return False
    try:
        import ctypes

        user32 = ctypes.windll.user32  # type: ignore[attr-defined]
        if not user32.IsWindow(handle):
            return False
        WM_LBUTTONDOWN = 0x0201
        WM_LBUTTONUP = 0x0202
        MK_LBUTTON = 0x0001
        x = max(0, int(client_x)) & 0xFFFF
        y = max(0, int(client_y)) & 0xFFFF
        lparam = (y << 16) | x
        down = bool(user32.PostMessageW(handle, WM_LBUTTONDOWN, MK_LBUTTON, lparam))
        up = bool(user32.PostMessageW(handle, WM_LBUTTONUP, 0, lparam))
        return down or up
    except Exception:
        return False


def track_mouse_leave_hwnd(hwnd: int) -> bool:
    """Re-arm TrackMouseEvent(TME_LEAVE) so hover leave/enter can resume after NOACTIVATE canvas."""
    if sys.platform != "win32":
        return False
    handle = int(hwnd or 0)
    if handle <= 0:
        return False
    try:
        import ctypes
        from ctypes import wintypes

        user32 = ctypes.windll.user32  # type: ignore[attr-defined]
        if not user32.IsWindow(handle):
            return False

        class TRACKMOUSEEVENT(ctypes.Structure):
            _fields_ = [
                ("cbSize", wintypes.DWORD),
                ("dwFlags", wintypes.DWORD),
                ("hwndTrack", wintypes.HWND),
                ("dwHoverTime", wintypes.DWORD),
            ]

        TME_LEAVE = 0x00000002
        tme = TRACKMOUSEEVENT()
        tme.cbSize = ctypes.sizeof(TRACKMOUSEEVENT)
        tme.dwFlags = TME_LEAVE
        tme.hwndTrack = handle
        tme.dwHoverTime = 0
        return bool(user32.TrackMouseEvent(ctypes.byref(tme)))
    except Exception:
        return False


def bring_window_topmost(hwnd: int, *, activate: bool = False, no_redraw: bool = True) -> bool:
    """Move a window to the top of the topmost Z band (HWND_TOPMOST)."""
    if sys.platform != "win32":
        return False
    handle = int(hwnd or 0)
    if handle <= 0:
        return False
    try:
        import ctypes

        user32 = ctypes.windll.user32  # type: ignore[attr-defined]
        if not user32.IsWindow(handle):
            return False
        HWND_TOPMOST = -1
        SWP_NOMOVE = 0x0002
        SWP_NOSIZE = 0x0001
        SWP_NOACTIVATE = 0x0010
        SWP_NOREDRAW = 0x0080
        flags = SWP_NOMOVE | SWP_NOSIZE
        if not activate:
            flags |= SWP_NOACTIVATE
        if no_redraw:
            flags |= SWP_NOREDRAW
        return bool(user32.SetWindowPos(handle, HWND_TOPMOST, 0, 0, 0, 0, flags))
    except Exception:
        return False


def window_has_topmost_style(hwnd: int) -> bool:
    """True when HWND has WS_EX_TOPMOST extended style."""
    if sys.platform != "win32":
        return False
    handle = int(hwnd or 0)
    if handle <= 0:
        return False
    try:
        import ctypes

        user32 = ctypes.windll.user32  # type: ignore[attr-defined]
        if not user32.IsWindow(handle):
            return False
        GWL_EXSTYLE = -20
        WS_EX_TOPMOST = 0x00000008
        get_long = getattr(user32, "GetWindowLongPtrW", None) or user32.GetWindowLongW
        return bool(int(get_long(handle, GWL_EXSTYLE)) & WS_EX_TOPMOST)
    except Exception:
        return False


def clear_window_topmost(hwnd: int, *, no_redraw: bool = True) -> bool:
    """Remove HWND from the topmost Z band (HWND_NOTOPMOST)."""
    if sys.platform != "win32":
        return False
    handle = int(hwnd or 0)
    if handle <= 0:
        return False
    try:
        import ctypes

        user32 = ctypes.windll.user32  # type: ignore[attr-defined]
        if not user32.IsWindow(handle):
            return False
        HWND_NOTOPMOST = -2
        SWP_NOMOVE = 0x0002
        SWP_NOSIZE = 0x0001
        SWP_NOACTIVATE = 0x0010
        SWP_NOREDRAW = 0x0080
        flags = SWP_NOMOVE | SWP_NOSIZE | SWP_NOACTIVATE
        if no_redraw:
            flags |= SWP_NOREDRAW
        return bool(user32.SetWindowPos(handle, HWND_NOTOPMOST, 0, 0, 0, 0, flags))
    except Exception:
        return False


def is_window_above(top_hwnd: int, bottom_hwnd: int) -> bool:
    """True when *top_hwnd* is the same as or above *bottom_hwnd* in Z order."""
    if sys.platform != "win32":
        return False
    top = int(top_hwnd or 0)
    bottom = int(bottom_hwnd or 0)
    if top <= 0 or bottom <= 0:
        return False
    try:
        import ctypes

        user32 = ctypes.windll.user32  # type: ignore[attr-defined]
        if not user32.IsWindow(top) or not user32.IsWindow(bottom):
            return False
        top_topmost = window_has_topmost_style(top)
        bottom_topmost = window_has_topmost_style(bottom)
        if top_topmost and not bottom_topmost:
            return True
        if bottom_topmost and not top_topmost:
            return False
        GW_HWNDPREV = 3
        seen: set[int] = set()
        current = bottom
        while current and current not in seen:
            if current == top:
                return True
            seen.add(current)
            current = int(user32.GetWindow(current, GW_HWNDPREV))
        return False
    except Exception:
        return False


def stack_chrome_above_canvas(
    chrome_hwnd: int,
    canvas_hwnd: int,
    *,
    allow_topmost: bool = True,
    chrome_pinned: bool = False,
    force: bool = False,
) -> bool:
    """Keep chrome above canvas. When pinned, both stay topmost above other apps."""
    chrome = int(chrome_hwnd or 0)
    canvas = int(canvas_hwnd or 0)
    if chrome <= 0 or canvas <= 0:
        return False
    if not force and is_window_above(chrome, canvas):
        return True
    if allow_topmost and chrome_pinned:
        bring_window_topmost(canvas, activate=False)
        if not bring_window_topmost(chrome, activate=False):
            return False
    if not stack_window_above(chrome, canvas):
        return False
    return is_window_above(chrome, canvas)


def set_window_no_activate(hwnd: int) -> bool:
    """WS_EX_NOACTIVATE — clicks hit the window but do not activate it or steal focus."""
    if sys.platform != "win32":
        return False
    handle = int(hwnd or 0)
    if handle <= 0:
        return False
    try:
        import ctypes

        user32 = ctypes.windll.user32  # type: ignore[attr-defined]
        if not user32.IsWindow(handle):
            return False
        GWL_EXSTYLE = -20
        WS_EX_NOACTIVATE = 0x08000000
        get_long = getattr(user32, "GetWindowLongPtrW", None) or user32.GetWindowLongW
        set_long = getattr(user32, "SetWindowLongPtrW", None) or user32.SetWindowLongW
        ex_style = int(get_long(handle, GWL_EXSTYLE))
        updated = ex_style | WS_EX_NOACTIVATE
        if updated == ex_style:
            return True
        set_long(handle, GWL_EXSTYLE, updated)
        SWP_NOMOVE = 0x0002
        SWP_NOSIZE = 0x0001
        SWP_NOZORDER = 0x0004
        SWP_NOACTIVATE = 0x0010
        SWP_FRAMECHANGED = 0x0020
        SWP_NOREDRAW = 0x0080
        flags = SWP_NOMOVE | SWP_NOSIZE | SWP_NOZORDER | SWP_NOACTIVATE | SWP_FRAMECHANGED | SWP_NOREDRAW
        return bool(user32.SetWindowPos(handle, None, 0, 0, 0, 0, flags))
    except Exception:
        return False


def set_window_tool_window(hwnd: int) -> bool:
    """WS_EX_TOOLWINDOW (+ clear APPWINDOW) so the canvas does not own a taskbar button."""
    if sys.platform != "win32":
        return False
    handle = int(hwnd or 0)
    if handle <= 0:
        return False
    try:
        import ctypes

        user32 = ctypes.windll.user32  # type: ignore[attr-defined]
        if not user32.IsWindow(handle):
            return False
        GWL_EXSTYLE = -20
        WS_EX_TOOLWINDOW = 0x00000080
        WS_EX_APPWINDOW = 0x00040000
        get_long = getattr(user32, "GetWindowLongPtrW", None) or user32.GetWindowLongW
        set_long = getattr(user32, "SetWindowLongPtrW", None) or user32.SetWindowLongW
        ex_style = int(get_long(handle, GWL_EXSTYLE))
        updated = (ex_style | WS_EX_TOOLWINDOW) & ~WS_EX_APPWINDOW
        if updated == ex_style:
            return True
        set_long(handle, GWL_EXSTYLE, updated)
        SWP_NOMOVE = 0x0002
        SWP_NOSIZE = 0x0001
        SWP_NOZORDER = 0x0004
        SWP_NOACTIVATE = 0x0010
        SWP_FRAMECHANGED = 0x0020
        SWP_NOREDRAW = 0x0080
        flags = SWP_NOMOVE | SWP_NOSIZE | SWP_NOZORDER | SWP_NOACTIVATE | SWP_FRAMECHANGED | SWP_NOREDRAW
        return bool(user32.SetWindowPos(handle, None, 0, 0, 0, 0, flags))
    except Exception:
        return False
