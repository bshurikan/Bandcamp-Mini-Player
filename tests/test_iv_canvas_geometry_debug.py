"""Tests for IV canvas geometry debug instrumentation."""

from __future__ import annotations

from unittest.mock import MagicMock, patch

from modules.iv_canvas_geometry_debug import (
    IvCanvasGeometryWatchdog,
    iv_canvas_geometry_debug_enabled,
    iv_canvas_geometry_watchdog_enabled,
)


def _fake_frame_geometry(x: int, y: int, w: int, h: int):
    fg = MagicMock()
    fg.x.return_value = x
    fg.y.return_value = y
    fg.width.return_value = w
    fg.height.return_value = h
    return fg


def _fake_iv_dialog(**overrides):
    dlg = MagicMock()
    dlg._iv_chrome_user_drag_active = False
    dlg.isVisible.return_value = True
    for key, val in overrides.items():
        setattr(dlg, key, val)
    return dlg


def test_geometry_debug_disabled_by_default(monkeypatch):
    monkeypatch.delenv("BANDCAMP_IV_GEOMETRY_DEBUG", raising=False)
    monkeypatch.delenv("BANDCAMP_IV_GEOMETRY_WATCHDOG", raising=False)
    assert iv_canvas_geometry_debug_enabled() is False
    assert iv_canvas_geometry_watchdog_enabled() is False


def test_geometry_debug_env_enables_watchdog(monkeypatch):
    monkeypatch.setenv("BANDCAMP_IV_GEOMETRY_DEBUG", "1")
    monkeypatch.delenv("BANDCAMP_IV_GEOMETRY_WATCHDOG", raising=False)
    assert iv_canvas_geometry_debug_enabled() is True
    assert iv_canvas_geometry_watchdog_enabled() is True


def test_watchdog_logs_burst_without_drag(monkeypatch, caplog):
    import logging

    monkeypatch.setenv("BANDCAMP_IV_GEOMETRY_WATCHDOG", "1")
    monkeypatch.setenv("BANDCAMP_IV_GEOMETRY_WATCHDOG_BURST", "3")
    monkeypatch.setenv("BANDCAMP_IV_GEOMETRY_WATCHDOG_WINDOW_MS", "2000")
    monkeypatch.setenv("BANDCAMP_IV_GEOMETRY_WATCHDOG_JUMP_PX", "1000")

    wd = IvCanvasGeometryWatchdog()
    with caplog.at_level(logging.WARNING, logger="bandcamp.iv_canvas"):
        for i in range(4):
            wd.record_host_sync(
                reason=f"event:Resize#{i}",
                sent_xy=(100 + i * 50, 200 + i * 40),
                live_xy=(100 + i * 50, 200 + i * 40),
                wh=(635, 635),
                chrome_drag=False,
                canvas_drag=False,
                win32=True,
            )

    assert any("[IV geometry watchdog]" in rec.message for rec in caplog.records)


def test_schedule_sync_geometry_ignored_without_strip_drag():
    from modules.iv_canvas_host import IvCanvasSubprocessHost

    host = IvCanvasSubprocessHost(None)
    host._chrome_drag_coalesce = True
    dlg = MagicMock()
    dlg._iv_chrome_user_drag_active = False
    host._geometry_sync_timer = MagicMock()
    host._geometry_sync_timer.isActive.return_value = False

    host.schedule_sync_geometry(dlg, reason="strip_drag:Move(coalesced)")

    host._geometry_sync_timer.start.assert_not_called()


def test_schedule_sync_geometry_arms_timer_during_strip_drag():
    from PySide6.QtNetwork import QLocalSocket

    from modules.iv_canvas_host import IvCanvasSubprocessHost

    host = IvCanvasSubprocessHost(None)
    host._chrome_drag_coalesce = True
    host._chrome_drag_win32 = False
    host._dialog = MagicMock()
    host._socket = MagicMock()
    host._socket.state.return_value = QLocalSocket.LocalSocketState.ConnectedState
    timer = MagicMock()
    timer.isActive.return_value = False
    host._geometry_sync_timer = timer
    dlg = MagicMock()
    dlg._iv_chrome_user_drag_active = True
    dlg.frameGeometry.return_value = MagicMock(
        x=lambda: 100, y=lambda: 200, width=lambda: 635, height=lambda: 635
    )
    dlg.windowState.return_value = 0
    dlg.isVisible.return_value = True

    host.schedule_sync_geometry(dlg, reason="strip_drag:Move(coalesced)")

    timer.start.assert_called_once()


def test_watchdog_skips_burst_during_strip_drag(monkeypatch, caplog):
    import logging

    monkeypatch.setenv("BANDCAMP_IV_GEOMETRY_WATCHDOG", "1")
    monkeypatch.setenv("BANDCAMP_IV_GEOMETRY_WATCHDOG_BURST", "2")

    wd = IvCanvasGeometryWatchdog()
    with caplog.at_level(logging.WARNING, logger="bandcamp.iv_canvas"):
        wd.record_host_sync(
            reason="strip_drag:Move",
            sent_xy=(100, 200),
            live_xy=(100, 200),
            wh=(635, 635),
            chrome_drag=True,
            canvas_drag=False,
            win32=True,
        )
        wd.record_host_sync(
            reason="strip_drag:Move",
            sent_xy=(150, 240),
            live_xy=(150, 240),
            wh=(635, 635),
            chrome_drag=True,
            canvas_drag=False,
            win32=True,
        )
        wd.record_host_sync(
            reason="strip_drag:Move",
            sent_xy=(200, 280),
            live_xy=(200, 280),
            wh=(635, 635),
            chrome_drag=True,
            canvas_drag=False,
            win32=True,
        )

    assert not any("[IV geometry watchdog]" in rec.message for rec in caplog.records)


def test_win32_schedule_sync_skipped_during_strip_drag():
    from modules.iv_canvas_host import IvCanvasSubprocessHost

    host = IvCanvasSubprocessHost(None)
    host._chrome_drag_coalesce = True
    host._chrome_drag_win32 = True
    timer = MagicMock()
    timer.isActive.return_value = False
    host._geometry_sync_timer = timer
    dlg = MagicMock()
    dlg._iv_chrome_user_drag_active = True

    host.schedule_sync_geometry(dlg, reason="strip_drag:Move(coalesced)")

    timer.start.assert_not_called()


def test_position_sync_cosmetic_vs_explicit(monkeypatch):
    from modules.iv_canvas_host import IvCanvasSubprocessHost

    monkeypatch.setattr("modules.iv_canvas_host.sys.platform", "win32")
    host = IvCanvasSubprocessHost(None)
    host._chrome_drag_win32 = True

    assert host._position_sync_for_reason("event:Resize", chrome_drag=False) is False
    assert host._position_sync_for_reason("subprocess:ready", chrome_drag=False) is True
    assert host._position_sync_for_reason("warm:claim", chrome_drag=False) is True
    assert host._position_sync_for_reason("strip_drag:Move", chrome_drag=True) is False

    dlg = MagicMock()
    host._stable_chrome_xy = (329, 286)
    xy = host._xy_for_geometry_ipc(dlg, live_xy=(400, 350), position_sync=False)
    assert xy == (329, 286)
    xy2 = host._xy_for_geometry_ipc(dlg, live_xy=(400, 350), position_sync=True)
    assert xy2 == (400, 350)
    assert host._stable_chrome_xy == (400, 350)


def test_geometry_message_includes_position_sync():
    from modules.iv_canvas_ipc import geometry_message

    msg = geometry_message(
        x=1,
        y=2,
        w=3,
        h=4,
        fullscreen=False,
        pinned=True,
        visible=True,
        reason="event:Resize",
        position_sync=False,
    )
    assert msg["reason"] == "event:Resize"
    assert msg["position_sync"] is False


def test_realign_win32_canvas_to_chrome(monkeypatch):
    from modules.iv_canvas_host import IvCanvasSubprocessHost

    monkeypatch.setattr("modules.iv_canvas_host.sys.platform", "win32")
    host = IvCanvasSubprocessHost(None)
    host._chrome_drag_win32 = True
    host._canvas_hwnd = 12345
    dlg = MagicMock()
    dlg.isVisible.return_value = True
    dlg.frameGeometry.return_value = MagicMock(
        x=lambda: 225, y=lambda: 261, width=lambda: 635, height=lambda: 635
    )
    host._dialog = dlg

    moved = []

    def _move(hwnd, *, x, y, w, h, move_only=True):
        moved.append((hwnd, x, y, w, h, move_only))
        return True

    monkeypatch.setattr("modules.iv_canvas_win32.move_canvas_hwnd", _move)
    host.try_stack_chrome_above_canvas = MagicMock(return_value=True)

    assert host.realign_win32_canvas_to_chrome(dlg, reason="settings_sync") is True
    assert moved == [(12345, 225, 261, 635, 635, False)]
    assert host._stable_chrome_xy == (225, 261)


def test_reconcile_strip_drag_ignores_poisoned_frame_geometry(monkeypatch):
    from modules.iv_canvas_host import IvCanvasSubprocessHost

    monkeypatch.setattr("modules.iv_canvas_host.sys.platform", "win32")
    host = IvCanvasSubprocessHost(None)
    host._chrome_drag_win32 = True
    host._canvas_hwnd = 12345
    host._win32_last_xy = (390, 259)
    dlg = MagicMock()
    dlg.isVisible.return_value = True
    dlg._iv_strip_drag_target_xy = (390, 259)
    dlg._iv_strip_drag_last_good_xy = (390, 259)
    dlg.frameGeometry.return_value = MagicMock(
        x=lambda: 786, y=lambda: 292, width=lambda: 635, height=lambda: 635
    )
    host._dialog = dlg
    moved = []

    def _move(hwnd, *, x, y, w, h, move_only=True):
        moved.append((hwnd, x, y, w, h, move_only))
        return True

    monkeypatch.setattr("modules.iv_canvas_win32.move_canvas_hwnd", _move)
    host.try_stack_chrome_above_canvas = MagicMock(return_value=True)
    host._raise_iv_chrome_stack = MagicMock()

    host.reconcile_canvas_after_strip_drag(dlg)

    dlg.move.assert_called_once_with(390, 259)
    assert moved == [(12345, 390, 259, 635, 635, False)]
    assert host._stable_chrome_xy == (390, 259)


def test_canvas_drag_begin_suppressed_while_iv_menu_open():
    from modules.iv_canvas_host import IvCanvasSubprocessHost

    host = IvCanvasSubprocessHost(None)
    host._chrome_drag_win32 = True
    host._dialog = MagicMock()
    host._parent_window = MagicMock()

    with patch.object(host, "_handle_canvas_click_while_iv_menu_open", return_value=True) as handler:
        host._on_subprocess_canvas_drag_begin()

    handler.assert_called_once()
    assert host._canvas_user_drag_active is False


def test_push_iv_menu_state_sends_ipc():
    from modules.iv_canvas_host import IvCanvasSubprocessHost

    host = IvCanvasSubprocessHost(None)
    host._dialog = MagicMock()
    host._send = MagicMock()
    host._clear_iv_strip_drag_state = MagicMock()
    host._set_chrome_hwnd_sync_allowed = MagicMock()
    host.set_canvas_pointer_relay_blocked = MagicMock()
    host.push_iv_menu_state(True)
    host._send.assert_any_call({"type": "menu_state", "open": True})
    host._clear_iv_strip_drag_state.assert_called_with(host._dialog)
    host._set_chrome_hwnd_sync_allowed.assert_called_with(False)
    host.set_canvas_pointer_relay_blocked.assert_called_with(True)

    host._clear_iv_strip_drag_state.reset_mock()
    host._set_chrome_hwnd_sync_allowed.reset_mock()
    host.set_canvas_pointer_relay_blocked.reset_mock()
    host.push_iv_menu_state(False)
    host._send.assert_any_call({"type": "menu_state", "open": False})
    host._clear_iv_strip_drag_state.assert_called_once_with(host._dialog)
    host._set_chrome_hwnd_sync_allowed.assert_called_once_with(False)
    host.set_canvas_pointer_relay_blocked.assert_called_with(False)


def test_menu_dismiss_click_forwards_to_chrome(monkeypatch):
    from modules.iv_canvas_host import IvCanvasSubprocessHost

    host = IvCanvasSubprocessHost(None)
    host._parent_window = MagicMock()
    host._dialog = MagicMock()
    forwarded = []

    def _forward(dlg, pw, gx, gy):
        forwarded.append((dlg, pw, gx, gy))

    monkeypatch.setattr("modules.player_widgets._iv_forward_canvas_click_to_chrome", _forward)
    host._on_subprocess_menu_dismiss_click({"x": 900, "y": 400})

    assert forwarded == [(host._dialog, host._parent_window, 900, 400)]
    assert host._canvas_menu_dismiss_active is True


def test_reconcile_canvas_drag_commits_stable_anchor(monkeypatch):
    from modules.iv_canvas_host import IvCanvasSubprocessHost

    monkeypatch.setattr("modules.iv_canvas_host.sys.platform", "win32")
    host = IvCanvasSubprocessHost(None)
    host._chrome_drag_win32 = True
    host._canvas_hwnd = 12345
    host._stable_chrome_xy = (842, 283)
    dlg = _fake_iv_dialog()
    dlg.frameGeometry.return_value = _fake_frame_geometry(842, 283, 635, 635)
    host._dialog = dlg
    host._socket = MagicMock()
    host._socket.state.return_value = 3  # ConnectedState enum value unused in mock
    moved = []

    def _move(hwnd, *, x, y, w, h, move_only=True):
        moved.append((hwnd, x, y, w, h, move_only))
        return True

    monkeypatch.setattr("modules.iv_canvas_win32.move_canvas_hwnd", _move)
    host.try_stack_chrome_above_canvas = MagicMock(return_value=True)
    host.sync_geometry = MagicMock()

    pending = {"x": 427, "y": 253, "w": 635, "h": 635, "fullscreen": False}
    host.reconcile_canvas_after_canvas_drag(dlg, pending=pending)

    dlg.move.assert_called_once_with(427, 253)
    assert host._stable_chrome_xy == (427, 253)
    assert moved == [(12345, 427, 253, 635, 635, False)]
    host.sync_geometry.assert_called_once()
    assert host.try_stack_chrome_above_canvas.call_count >= 1


def test_pointer_move_triggers_drift_heal_on_win32(monkeypatch):
    from modules.iv_canvas_host import IvCanvasSubprocessHost

    monkeypatch.setattr("modules.iv_canvas_host.sys.platform", "win32")
    host = IvCanvasSubprocessHost(None)
    host._chrome_drag_win32 = True
    host._parent_window = MagicMock()
    host._parent_window._image_viewer_controls = {}
    host._parent_window._on_iv_canvas_pointer_move = MagicMock()
    host._dialog = _fake_iv_dialog()
    host._schedule_raise_iv_chrome = MagicMock()
    host._maybe_heal_chrome_drift_once = MagicMock(return_value=False)

    host._on_subprocess_pointer_move({"x": 500, "y": 300})

    host._schedule_raise_iv_chrome.assert_not_called()
    host._maybe_heal_chrome_drift_once.assert_called_once_with(
        host._dialog, reason="pointer_move", throttle_ms=400
    )
    host._parent_window._on_iv_canvas_pointer_move.assert_called_once_with(500, 300)


def test_raise_iv_chrome_routine_stack_on_win32(monkeypatch):
    from modules.iv_canvas_host import IvCanvasSubprocessHost

    monkeypatch.setattr("modules.iv_canvas_host.sys.platform", "win32")
    host = IvCanvasSubprocessHost(None)
    host._chrome_drag_win32 = True
    host._dialog = MagicMock()
    host._dialog.isVisible.return_value = True
    host.try_stack_chrome_above_canvas = MagicMock(return_value=True)

    host._raise_iv_chrome(host._dialog)

    host.try_stack_chrome_above_canvas.assert_called_once()
    host._dialog.raise_.assert_not_called()


def test_reconcile_skips_when_chrome_drag_active(monkeypatch):
    from modules.iv_canvas_host import IvCanvasSubprocessHost

    monkeypatch.setattr("modules.iv_canvas_host.sys.platform", "win32")
    host = IvCanvasSubprocessHost(None)
    host._chrome_drag_win32 = True
    host._stable_chrome_xy = (752, 245)
    host._dialog = MagicMock()
    host._dialog._iv_chrome_user_drag_active = True
    host._canvas_user_drag_active = False
    host.realign_win32_canvas_to_chrome = MagicMock()

    assert host._reconcile_win32_dual_window(host._dialog, reason="test") is False
    host._dialog.move.assert_not_called()
    host.realign_win32_canvas_to_chrome.assert_not_called()


def test_reconcile_commits_stable_and_realigns_canvas(monkeypatch):
    from modules.iv_canvas_host import IvCanvasSubprocessHost

    monkeypatch.setattr("modules.iv_canvas_host.sys.platform", "win32")
    host = IvCanvasSubprocessHost(None)
    host._chrome_drag_win32 = True
    host._stable_chrome_xy = (752, 245)
    host._dialog = MagicMock()
    host._dialog._iv_chrome_user_drag_active = False
    host._canvas_user_drag_active = False
    host._pin_chrome_to_stable = MagicMock(return_value=True)
    host.realign_win32_canvas_to_chrome = MagicMock(return_value=True)
    host._sync_subprocess_canvas_qt_to_stable = MagicMock()
    host.try_stack_chrome_above_canvas = MagicMock(return_value=True)

    assert host._reconcile_win32_dual_window(host._dialog, reason="test") is True
    host._pin_chrome_to_stable.assert_called_once_with(host._dialog, (752, 245))
    host.realign_win32_canvas_to_chrome.assert_called_once_with(
        host._dialog, reason="test", xy=(752, 245), skip_stack=True
    )
    host._sync_subprocess_canvas_qt_to_stable.assert_called_once()
    host.try_stack_chrome_above_canvas.assert_called_once()


def test_snap_skips_when_hwnd_already_at_stable(monkeypatch):
    from modules.iv_canvas_host import IvCanvasSubprocessHost

    monkeypatch.setattr("modules.iv_canvas_host.sys.platform", "win32")
    host = IvCanvasSubprocessHost(None)
    host._chrome_drag_win32 = True
    host._stable_chrome_xy = (752, 245)
    host._dialog = MagicMock()
    host._dialog._iv_chrome_user_drag_active = False
    host._dialog.frameGeometry.return_value = MagicMock(
        x=lambda: 930, y=lambda: 271, width=lambda: 635, height=lambda: 635
    )
    host._chrome_hwnd_origin = MagicMock(return_value=(752, 245))

    assert host._snap_chrome_qt_to_stable_if_drifted(host._dialog, reason="test") is False
    host._dialog.move.assert_not_called()


def test_maybe_snap_throttle_skips_rapid_calls(monkeypatch):
    import time

    from modules.iv_canvas_host import IvCanvasSubprocessHost

    monkeypatch.setattr("modules.iv_canvas_host.sys.platform", "win32")
    host = IvCanvasSubprocessHost(None)
    host._chrome_drag_win32 = True
    host._stable_chrome_xy = (911, 292)
    host._dialog = MagicMock()
    host._dialog._iv_chrome_user_drag_active = False
    host._snap_chrome_qt_to_stable_if_drifted = MagicMock(return_value=True)
    host._snap_drift_throttle_until = time.monotonic() + 1.0

    assert host._maybe_snap_chrome_drift_throttled(host._dialog, reason="test") is False
    host._snap_chrome_qt_to_stable_if_drifted.assert_not_called()


def test_canvas_hwnd_triggers_iv_open_stack(monkeypatch):
    from modules.iv_canvas_host import IvCanvasSubprocessHost

    monkeypatch.setattr("modules.iv_canvas_host.sys.platform", "win32")
    host = IvCanvasSubprocessHost(None)
    host._chrome_drag_win32 = True
    host._dialog = MagicMock()
    host._dialog.isVisible.return_value = True
    host._stack_chrome_once_at_iv_open = MagicMock()
    host._send_chrome_hwnd_to_subprocess = MagicMock()

    host._on_subprocess_canvas_hwnd({"hwnd": 1053056})

    assert host._canvas_hwnd == 1053056
    host._stack_chrome_once_at_iv_open.assert_called_once()


def test_snap_after_menu_close_realigns_canvas(monkeypatch):
    from modules.iv_canvas_host import IvCanvasSubprocessHost

    monkeypatch.setattr("modules.iv_canvas_host.sys.platform", "win32")
    host = IvCanvasSubprocessHost(None)
    host._chrome_drag_win32 = True
    host._dialog = MagicMock()
    host._stable_chrome_xy = (842, 283)
    host._clear_iv_strip_drag_state = MagicMock()
    host._set_chrome_hwnd_sync_allowed = MagicMock()
    host._reconcile_win32_dual_window = MagicMock(return_value=True)

    host._snap_chrome_after_menu_close()

    host._clear_iv_strip_drag_state.assert_called_once_with(host._dialog)
    host._set_chrome_hwnd_sync_allowed.assert_called_once_with(False)
    host._reconcile_win32_dual_window.assert_called_once_with(
        host._dialog, reason="menu:close", defer_stack_ms=80
    )


def test_menu_close_deferred_stack_reconciles_again(monkeypatch):
    from modules.iv_canvas_host import IvCanvasSubprocessHost

    monkeypatch.setattr("modules.iv_canvas_host.sys.platform", "win32")
    host = IvCanvasSubprocessHost(None)
    host._chrome_drag_win32 = True
    host._stable_chrome_xy = (842, 283)
    host._parent_window = MagicMock()
    host._parent_window._image_viewer_controls = {"menu_open": False}

    class _Dlg:
        pass

    dlg = _Dlg()
    dlg.isVisible = lambda: True
    dlg._iv_chrome_user_drag_active = False
    host._dialog = dlg
    host.try_stack_chrome_above_canvas = MagicMock(return_value=True)

    host._deferred_stack_chrome_after_reconcile(dlg, reason="menu:close")

    assert dlg._iv_strip_drag_target_xy == (842, 283)
    assert dlg._iv_strip_drag_last_good_xy == (842, 283)
    host.try_stack_chrome_above_canvas.assert_called_once()


def test_win32_cosmetic_move_not_position_sync(monkeypatch):
    from modules.iv_canvas_host import IvCanvasSubprocessHost

    monkeypatch.setattr("modules.iv_canvas_host.sys.platform", "win32")
    host = IvCanvasSubprocessHost(None)
    host._chrome_drag_win32 = True
    assert host._win32_position_mode() is True
    assert host._position_sync_for_reason("event:Move", chrome_drag=False) is False


def test_settings_sync_pushes_only_no_win32_realign():
    from modules.iv_canvas_offload import sync_iv_canvas_subprocess

    pw = MagicMock()
    dlg = MagicMock()
    dlg._iv_canvas_offload_active = True
    host = MagicMock()
    host.active = True
    host._win32_position_mode = MagicMock(return_value=True)

    sync_iv_canvas_subprocess(pw, dlg, host=host, cover=False, transform=False, settings=True)
    host.push_settings.assert_called_once_with(pw)
    host.realign_win32_canvas_to_chrome.assert_not_called()
    host._raise_iv_chrome_stack.assert_not_called()


def test_collect_chrome_drag_context_strip_state():
    from modules.iv_canvas_geometry_debug import collect_chrome_drag_context

    pw = MagicMock()
    cw = MagicMock()
    cw.hasMouseGrab.return_value = True
    pw._image_viewer_controls = {"controls_widget": cw, "progress_dragging": False}
    dlg = MagicMock()
    dlg._iv_player_chrome_drag_offset = MagicMock()
    dlg._iv_chrome_user_drag_active = True

    ctx = collect_chrome_drag_context(pw, dlg)

    assert ctx["controls_grab"] is True
    assert ctx["strip_drag_active"] is True
    assert ctx["strip_offset"] is dlg._iv_player_chrome_drag_offset


def test_log_chrome_drag_context_throttles(monkeypatch, caplog):
    import logging

    import modules.iv_canvas_geometry_debug as geom_dbg

    monkeypatch.setattr(geom_dbg, "iv_canvas_geometry_debug_enabled", lambda: True)
    geom_dbg._drift_ctx_last_log_mono = 0.0
    monkeypatch.setattr(geom_dbg.time, "monotonic", lambda: 100.0)

    with caplog.at_level(logging.INFO, logger="bandcamp.iv_canvas"):
        geom_dbg.log_chrome_drag_context(
            tag="drift",
            parent_window=None,
            dialog=None,
            live_xy=(1106, 326),
            stable_xy=(1050, 316),
            reason="pointer_move",
            force=True,
        )
        geom_dbg.log_chrome_drag_context(
            tag="drift",
            parent_window=None,
            dialog=None,
            live_xy=(1108, 326),
            stable_xy=(1050, 316),
            reason="pointer_move",
        )

    drag_logs = [r for r in caplog.records if "drag ctx" in r.message]
    assert len(drag_logs) == 1


def test_widget_has_mouse_grab_without_method():
    from modules.iv_canvas_geometry_debug import widget_has_mouse_grab, widget_release_mouse

    class _Panel:
        pass

    panel = _Panel()
    assert widget_has_mouse_grab(panel) is False
    widget_release_mouse(panel)  # no-op


def test_sync_subprocess_canvas_qt_to_stable_ignores_geometry_pause():
    from modules.iv_canvas_host import IvCanvasSubprocessHost

    host = IvCanvasSubprocessHost(None)
    host._dialog = MagicMock()
    host._stable_chrome_xy = (701, 262)
    calls = []
    host.sync_geometry = MagicMock(side_effect=lambda *a, **kw: calls.append(kw))

    host._sync_subprocess_canvas_qt_to_stable(host._dialog, reason="menu:close:subprocess")

    assert len(calls) == 1
    assert calls[0]["ignore_geometry_pause"] is True
    assert calls[0]["position_sync"] is True


def test_drift_heal_skips_during_subprocess_transition(monkeypatch):
    from modules.iv_canvas_host import IvCanvasSubprocessHost

    monkeypatch.setattr("modules.iv_canvas_host.sys.platform", "win32")
    host = IvCanvasSubprocessHost(None)
    host._chrome_drag_win32 = True
    host._subprocess_transition_active = True
    host._stable_chrome_xy = (636, 202)
    host._dialog = _fake_iv_dialog()
    host._dialog.frameGeometry.return_value = _fake_frame_geometry(0, 0, 1920, 1080)
    host._reconcile_win32_dual_window = MagicMock()

    assert host._maybe_heal_chrome_drift_once(host._dialog, reason="event:Move") is False
    host._reconcile_win32_dual_window.assert_not_called()


def test_drift_heal_skips_when_fullscreen(monkeypatch):
    from PySide6.QtCore import Qt

    from modules.iv_canvas_host import IvCanvasSubprocessHost

    monkeypatch.setattr("modules.iv_canvas_host.sys.platform", "win32")
    host = IvCanvasSubprocessHost(None)
    host._chrome_drag_win32 = True
    host._stable_chrome_xy = (636, 202)
    host._dialog = _fake_iv_dialog(
        windowState=MagicMock(return_value=Qt.WindowState.WindowFullScreen)
    )
    host._dialog.frameGeometry.return_value = _fake_frame_geometry(0, 0, 1920, 1080)
    host._reconcile_win32_dual_window = MagicMock()

    assert host._maybe_heal_chrome_drift_once(host._dialog, reason="event:Move") is False
    host._reconcile_win32_dual_window.assert_not_called()


def test_reconcile_live_win32_uses_frame_geometry(monkeypatch):
    from modules.iv_canvas_host import IvCanvasSubprocessHost

    monkeypatch.setattr("modules.iv_canvas_host.sys.platform", "win32")
    host = IvCanvasSubprocessHost(None)
    host._chrome_drag_win32 = True
    host._stable_chrome_xy = (636, 202)
    host._dialog = _fake_iv_dialog()
    host._dialog.frameGeometry.return_value = _fake_frame_geometry(0, 0, 1920, 1080)
    host.realign_win32_canvas_to_chrome = MagicMock(return_value=True)
    host._sync_subprocess_canvas_qt_to_stable = MagicMock()
    host.try_stack_chrome_above_canvas = MagicMock(return_value=True)

    assert host._reconcile_live_win32_geometry(host._dialog, reason="transition:finish") is True
    assert host._stable_chrome_xy == (0, 0)
    host.realign_win32_canvas_to_chrome.assert_called_once_with(
        host._dialog, reason="transition:finish", xy=(0, 0), skip_stack=True
    )
    host._sync_subprocess_canvas_qt_to_stable.assert_called_once()
    host.try_stack_chrome_above_canvas.assert_called_once()


def test_sync_geometry_uses_live_xy_when_fullscreen(monkeypatch):
    from PySide6.QtCore import Qt
    from PySide6.QtNetwork import QLocalSocket

    from modules.iv_canvas_host import IvCanvasSubprocessHost

    monkeypatch.setattr("modules.iv_canvas_host.sys.platform", "win32")
    host = IvCanvasSubprocessHost(None)
    host._chrome_drag_win32 = True
    host._stable_chrome_xy = (636, 202)
    host._dialog = _fake_iv_dialog(
        windowState=MagicMock(return_value=Qt.WindowState.WindowFullScreen)
    )
    host._dialog.frameGeometry.return_value = _fake_frame_geometry(0, 0, 1920, 1080)
    host._socket = MagicMock()
    host._socket.state.return_value = QLocalSocket.LocalSocketState.ConnectedState
    written = []

    def _write(data):
        written.append(data)

    host._socket.write = _write
    host._socket.flush = MagicMock()
    host.try_stack_chrome_above_canvas = MagicMock()

    host.sync_geometry(host._dialog, reason="event:Resize")

    assert host._stable_chrome_xy == (0, 0)
    assert written, "geometry IPC should be sent"
    payload = written[0].decode("utf-8", errors="replace")
    assert '"x": 0' in payload or '"x":0' in payload
    assert '"y": 0' in payload or '"y":0' in payload
    assert '"w": 1920' in payload or '"w":1920' in payload
    assert '"h": 1080' in payload or '"h":1080' in payload


def test_schedule_deferred_chrome_stack_arms_timers(monkeypatch):
    from modules.iv_canvas_host import IvCanvasSubprocessHost

    monkeypatch.setattr("modules.iv_canvas_host.sys.platform", "win32")
    host = IvCanvasSubprocessHost(None)
    host._chrome_drag_win32 = True
    host._dialog = _fake_iv_dialog()
    host.try_stack_chrome_above_canvas = MagicMock(return_value=True)
    shots = []
    monkeypatch.setattr(
        "modules.iv_canvas_host.QTimer.singleShot",
        lambda ms, fn: shots.append((ms, fn)),
    )

    host._schedule_deferred_chrome_stack(host._dialog, reason="test", delays_ms=(50, 150))

    assert [ms for ms, _ in shots] == [50, 150]
    for _, fn in shots:
        fn()
    assert host.try_stack_chrome_above_canvas.call_count == 2


def test_apply_geometry_win32_fullscreen_uses_geometry_not_qt_fs(monkeypatch):
    from PySide6.QtCore import Qt

    from modules.iv_canvas_surface import IvCanvasSurface

    monkeypatch.setattr(
        "modules.iv_canvas_surface.IvCanvasSurface._canvas_drag_win32_enabled",
        lambda self: True,
    )
    surface = IvCanvasSurface.__new__(IvCanvasSurface)
    surface._canvas_win32_drag_active = False
    surface._pinned = False
    surface._fullscreen = False
    surface._geometry_applied = False
    surface._last_remote_geometry = None
    surface.cover = MagicMock()
    surface._viz = MagicMock()
    surface.hide = MagicMock()
    surface.show = MagicMock()
    surface.isVisible = MagicMock(return_value=True)
    surface._maybe_show = MagicMock()
    surface._schedule_hwnd_report = MagicMock()
    surface._applying_remote_geometry = False
    surface.rect = MagicMock(return_value=MagicMock())
    surface.windowState = MagicMock(return_value=Qt.WindowState.WindowNoState)
    surface.frameGeometry = MagicMock(
        return_value=MagicMock(
            x=MagicMock(return_value=0),
            y=MagicMock(return_value=0),
            width=MagicMock(return_value=635),
            height=MagicMock(return_value=635),
        )
    )
    set_geometry = MagicMock()
    set_window_state = MagicMock()
    surface.setGeometry = set_geometry
    surface.setWindowState = set_window_state

    surface.apply_geometry(
        x=0, y=0, w=1920, h=1080, fullscreen=True, pinned=False, visible=True
    )

    set_geometry.assert_called_once_with(0, 0, 1920, 1080)
    set_window_state.assert_not_called()


def test_sync_geometry_schedules_stack_when_pinned_changes(monkeypatch):
    from PySide6.QtNetwork import QLocalSocket

    from modules.iv_canvas_host import IvCanvasSubprocessHost

    monkeypatch.setattr("modules.iv_canvas_host.sys.platform", "win32")
    host = IvCanvasSubprocessHost(None)
    host._chrome_drag_win32 = True
    host._last_geometry_pinned = True
    host._dialog = _fake_iv_dialog()
    host._dialog.frameGeometry.return_value = _fake_frame_geometry(1066, 229, 635, 635)
    host._socket = MagicMock()
    host._socket.state.return_value = QLocalSocket.LocalSocketState.ConnectedState
    host._socket.write = MagicMock()
    host._socket.flush = MagicMock()
    host.try_stack_chrome_above_canvas = MagicMock(return_value=True)
    host._schedule_deferred_chrome_stack = MagicMock()
    host._pinned = MagicMock(return_value=False)

    host.sync_geometry(host._dialog, reason="explicit:sync")

    host._schedule_deferred_chrome_stack.assert_called_once()
    assert host._last_geometry_pinned is False


def test_deferred_stack_coalesces_stale_generations(monkeypatch):
    from modules.iv_canvas_host import IvCanvasSubprocessHost

    monkeypatch.setattr("modules.iv_canvas_host.sys.platform", "win32")
    host = IvCanvasSubprocessHost(None)
    host._chrome_drag_win32 = True
    host._dialog = _fake_iv_dialog()
    host._canvas_hwnd = 999
    host.try_stack_chrome_above_canvas = MagicMock(return_value=True)
    host._ensure_canvas_not_topmost = MagicMock()
    calls = []

    def _single_shot(ms, fn):
        calls.append((ms, fn))

    monkeypatch.setattr("modules.iv_canvas_host.QTimer.singleShot", _single_shot)

    host._schedule_deferred_chrome_stack(host._dialog, reason="a", delays_ms=(50,))
    host._schedule_deferred_chrome_stack(host._dialog, reason="b", delays_ms=(50,))

    assert host._deferred_stack_gen == 2
    assert len(calls) == 2
    calls[0][1]()  # stale gen=1 should no-op
    host.try_stack_chrome_above_canvas.assert_not_called()
    calls[1][1]()  # current gen=2 should run
    host.try_stack_chrome_above_canvas.assert_called_once()


def test_stack_chrome_pinned_keeps_canvas_topmost(monkeypatch):
    from modules import iv_canvas_win32 as win32

    promoted = []
    stacked = []

    def _is_above(c, v):
        return bool(stacked and stacked[-1] == (c, v))

    monkeypatch.setattr(win32, "is_window_above", _is_above)
    monkeypatch.setattr(
        win32,
        "bring_window_topmost",
        lambda hwnd, **kw: promoted.append(int(hwnd)) or True,
    )
    monkeypatch.setattr(
        win32,
        "stack_window_above",
        lambda c, v, **kw: stacked.append((c, v)) or True,
    )

    assert win32.stack_chrome_above_canvas(100, 200, chrome_pinned=True) is True
    assert promoted == [200, 100]
    assert stacked == [(100, 200)]

    promoted.clear()
    stacked.clear()
    assert win32.stack_chrome_above_canvas(100, 200, chrome_pinned=False) is True
    assert promoted == []
    assert stacked == [(100, 200)]


def test_is_window_above_topmost_band(monkeypatch):
    from modules import iv_canvas_win32 as win32

    monkeypatch.setattr(win32.sys, "platform", "win32")

    class _User32:
        @staticmethod
        def IsWindow(hwnd):
            return hwnd in (100, 200)

        @staticmethod
        def GetWindow(hwnd, _rel):
            return 0

    import ctypes

    monkeypatch.setattr(ctypes, "windll", MagicMock(user32=_User32()))

    monkeypatch.setattr(win32, "window_has_topmost_style", lambda hwnd: hwnd == 100)
    assert win32.is_window_above(100, 200) is True

    monkeypatch.setattr(win32, "window_has_topmost_style", lambda hwnd: hwnd == 200)
    assert win32.is_window_above(100, 200) is False


def test_apply_window_flags_win32_keeps_canvas_topmost_when_pinned(monkeypatch):
    from PySide6.QtCore import Qt

    from modules.iv_canvas_surface import IvCanvasSurface

    monkeypatch.setattr(
        "modules.iv_canvas_surface.IvCanvasSurface._canvas_drag_win32_enabled",
        lambda self: True,
    )
    surface = IvCanvasSurface.__new__(IvCanvasSurface)
    surface._canvas_win32_drag_active = False
    captured = {}

    def _set_flags(flags):
        captured["flags"] = flags

    surface.setWindowFlags = _set_flags
    surface.setAttribute = MagicMock()
    surface._schedule_win32_no_activate = MagicMock()
    surface._schedule_win32_topmost_if_pinned = MagicMock()

    surface._apply_window_flags(pinned=True)

    assert Qt.WindowType.WindowStaysOnTopHint in captured["flags"]
