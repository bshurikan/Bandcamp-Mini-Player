"""Tests for IV canvas subprocess IPC helpers."""

from modules.iv_canvas_ipc import (
    close_message,
    decode_messages,
    encode_message,
    geometry_message,
    ready_message,
    socket_name,
)


def test_socket_name():
    assert socket_name("abc123") == "BeniIVCanvas_abc123"


def test_encode_decode_geometry_roundtrip():
    msg = geometry_message(
        x=10,
        y=20,
        w=635,
        h=635,
        fullscreen=False,
        pinned=True,
        visible=True,
    )
    buf = bytearray(encode_message(msg))
    buf.extend(encode_message(close_message()))
    buf.extend(encode_message(ready_message(pid=12345)))
    decoded, rest = decode_messages(buf)
    assert rest == bytearray()
    assert decoded[0]["type"] == "geometry"
    assert decoded[0]["w"] == 635
    assert decoded[1]["type"] == "close"
    assert decoded[2]["pid"] == 12345


def test_decode_partial_line():
    buf = bytearray(encode_message({"type": "ping"}))
    part = buf[:5]
    decoded, rest = decode_messages(bytearray(part))
    assert decoded == []
    assert rest == bytearray(part)


def test_geometry_report_message():
    from modules.iv_canvas_ipc import geometry_report_message

    msg = geometry_report_message(x=100, y=200, w=640, h=640, fullscreen=True)
    assert msg["type"] == "geometry_report"
    assert msg["x"] == 100
    assert msg["fullscreen"] is True


def test_canvas_hwnd_message():
    from modules.iv_canvas_ipc import canvas_hwnd_message, chrome_hwnd_message

    msg = canvas_hwnd_message(hwnd=123456)
    assert msg == {"type": "canvas_hwnd", "hwnd": 123456}
    chrome = chrome_hwnd_message(hwnd=654321)
    assert chrome == {"type": "chrome_hwnd", "hwnd": 654321}


def test_canvas_interact_message():
    from modules.iv_canvas_ipc import canvas_interact_message

    assert canvas_interact_message() == {"type": "canvas_interact"}


def test_canvas_drag_and_pointer_move_messages():
    from modules.iv_canvas_ipc import (
        canvas_drag_begin_message,
        canvas_drag_end_message,
        pointer_move_message,
    )

    assert canvas_drag_begin_message() == {"type": "canvas_drag_begin"}
    assert canvas_drag_end_message() == {"type": "canvas_drag_end"}
    move = pointer_move_message(x=100, y=200)
    assert move == {"type": "pointer_move", "x": 100, "y": 200}


def test_standby_message():
    from modules.iv_canvas_ipc import standby_message

    assert standby_message() == {"type": "standby"}


def test_shader_resize_pause_message():
    from modules.iv_canvas_ipc import shader_resize_pause_message

    assert shader_resize_pause_message(paused=True) == {
        "type": "shader_resize_pause",
        "paused": True,
    }
    assert shader_resize_pause_message(paused=False) == {
        "type": "shader_resize_pause",
        "paused": False,
    }


def test_canvas_presented_message():
    from modules.iv_canvas_ipc import canvas_presented_message, canvas_show_message

    assert canvas_presented_message() == {"type": "canvas_presented"}
    assert canvas_show_message() == {"type": "canvas_show"}


def test_clear_cover_message():
    from modules.iv_canvas_ipc import clear_cover_message

    assert clear_cover_message() == {"type": "clear_cover"}


def test_canvas_escape_message():
    from modules.iv_canvas_ipc import canvas_escape_message

    assert canvas_escape_message() == {"type": "canvas_escape"}


def test_cleanup_iv_canvas_session_dir(tmp_path, monkeypatch):
    import tempfile

    from modules import iv_canvas_offload as offload

    monkeypatch.setattr(tempfile, "gettempdir", lambda: str(tmp_path))
    session_id = "test_sess_cleanup"
    root = offload._session_dir(session_id)
    (root / "cover_a.png").write_bytes(b"abc")
    nested = root / "nested"
    nested.mkdir()
    (nested / "x.bin").write_bytes(b"xyz")

    offload.cleanup_iv_canvas_session_dir(session_id, remove_root=False)
    assert root.exists()
    assert list(root.iterdir()) == []

    (root / "again.jpg").write_bytes(b"d")
    offload.cleanup_iv_canvas_session_dir(session_id, remove_root=True)
    assert not root.exists()
