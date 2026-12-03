"""Unit tests for IV canvas idle prewarm / claim helpers."""

from __future__ import annotations

from types import SimpleNamespace

import pytest


class _FakeWarmHost:
    def __init__(self, *, alive=True, attach_ok=True, ready=True, fire_ready_hook=False):
        self._alive = alive
        self._attach_ok = attach_ok
        self._ready = ready
        self._fire_ready_hook = fire_ready_hook
        self.session_id = "warm-session"
        self._process = SimpleNamespace(pid=4242)
        self._canvas_only_debug = False
        self.stopped = False
        self.deleted = False
        self.attached = None
        self._parent_window = None

    @property
    def active(self) -> bool:
        return bool(self._ready)

    def process_alive(self) -> bool:
        return bool(self._alive)

    def attach_dialog(self, dialog) -> bool:
        if not self._attach_ok:
            return False
        self.attached = dialog
        # Mirror real host: ready warm workers invoke ready hook synchronously.
        if self._fire_ready_hook and self._ready:
            pw = self._parent_window
            if pw is not None and hasattr(pw, "_on_iv_canvas_host_ready"):
                pw._on_iv_canvas_host_ready(dialog)
        return True

    def stop(self) -> None:
        self.stopped = True

    def deleteLater(self) -> None:
        self.deleted = True


def test_claim_warm_host_prefers_prewarm_over_spawn(monkeypatch):
    from modules import player_window as pw_mod

    # Build a minimal stand-in that uses the real claim logic shape without Qt widgets.
    calls = {"cold_starts": 0, "fails": 0}

    class Stub:
        settings = {"image_viewer_canvas_subprocess": True}
        _iv_canvas_warm_host = _FakeWarmHost(ready=True)
        _iv_canvas_host = None

        def _iv_canvas_subprocess_enabled(self):
            return True

        def _iv_canvas_debug_mode(self):
            return "off"

        def _stop_iv_canvas_subprocess(self, *, recycle=None):
            self._iv_canvas_host = None

        def _on_iv_canvas_connect_failed(self, dialog):
            calls["fails"] += 1

    stub = Stub()
    dialog = SimpleNamespace(
        _iv_offload_bundle={"x": 1},
        windowOpacity=lambda: 0.0,
        _iv_canvas_offload_active=False,
    )

    # Import the unbound method and invoke with stub (requires QTimer.singleShot etc.).
    from PySide6.QtCore import QTimer

    monkeypatch.setattr(QTimer, "singleShot", staticmethod(lambda *a, **k: None))
    monkeypatch.setattr(
        "modules.iv_canvas_offload.mark_iv_canvas_offload_pending",
        lambda *a, **k: None,
    )

    # Replace cold host construction — should not be needed on warm claim.
    class ShouldNotSpawn:
        def __init__(self, *a, **k):
            calls["cold_starts"] += 1
            raise AssertionError("cold spawn should not run when warm host claims")

    monkeypatch.setattr("modules.iv_canvas_host.IvCanvasSubprocessHost", ShouldNotSpawn)

    pw_mod.PlayerWindow._start_iv_canvas_subprocess(stub, dialog)

    assert stub._iv_canvas_host is not None
    assert stub._iv_canvas_warm_host is None
    assert stub._iv_canvas_host.attached is dialog
    assert dialog._iv_canvas_host is stub._iv_canvas_host
    assert calls["cold_starts"] == 0
    assert calls["fails"] == 0


def test_warm_claim_assigns_host_before_ready_hook(monkeypatch):
    """Regression: sync ready hook used to run while _iv_canvas_host was still None."""
    from modules import player_window as pw_mod
    from PySide6.QtCore import QTimer

    monkeypatch.setattr(QTimer, "singleShot", staticmethod(lambda *a, **k: None))
    monkeypatch.setattr(
        "modules.iv_canvas_offload.mark_iv_canvas_offload_pending",
        lambda *a, **k: None,
    )

    seen = {"host_at_hook": None}

    class Stub:
        settings = {"image_viewer_canvas_subprocess": True}
        _iv_canvas_warm_host = _FakeWarmHost(ready=True, fire_ready_hook=True)
        _iv_canvas_host = None

        def __init__(self):
            self._iv_canvas_warm_host._parent_window = self

        def _iv_canvas_subprocess_enabled(self):
            return True

        def _iv_canvas_debug_mode(self):
            return "off"

        def _stop_iv_canvas_subprocess(self, *, recycle=None):
            self._iv_canvas_host = None

        def _on_iv_canvas_host_ready(self, dialog):
            seen["host_at_hook"] = getattr(self, "_iv_canvas_host", None)
            dialog._iv_canvas_offload_active = True

        def _on_iv_canvas_connect_failed(self, dialog):
            raise AssertionError("failsafe should not fire after successful warm claim")

    stub = Stub()
    dialog = SimpleNamespace(
        _iv_offload_bundle={"x": 1},
        windowOpacity=lambda: 0.0,
        _iv_canvas_offload_active=False,
    )
    pw_mod.PlayerWindow._start_iv_canvas_subprocess(stub, dialog)
    assert seen["host_at_hook"] is stub._iv_canvas_host
    assert dialog._iv_canvas_offload_active is True


def test_dead_warm_host_falls_back_to_cold_spawn(monkeypatch):
    from modules import player_window as pw_mod
    from PySide6.QtCore import QTimer

    monkeypatch.setattr(QTimer, "singleShot", staticmethod(lambda *a, **k: None))
    monkeypatch.setattr(
        "modules.iv_canvas_offload.mark_iv_canvas_offload_pending",
        lambda *a, **k: None,
    )

    started = {"ok": False}

    class ColdHost:
        def __init__(self, parent):
            self._parent = parent
            self._canvas_only_debug = False
            self._process = SimpleNamespace(pid=99)
            self.session_id = "cold"

        @property
        def active(self):
            return False

        def start(self, dialog):
            started["ok"] = True
            return True

        def deleteLater(self):
            pass

    monkeypatch.setattr("modules.iv_canvas_host.IvCanvasSubprocessHost", ColdHost)

    class Stub:
        settings = {"image_viewer_canvas_subprocess": True}
        _iv_canvas_warm_host = _FakeWarmHost(alive=False)
        _iv_canvas_host = None

        def _iv_canvas_subprocess_enabled(self):
            return True

        def _iv_canvas_debug_mode(self):
            return "off"

        def _stop_iv_canvas_subprocess(self, *, recycle=None):
            self._iv_canvas_host = None

        def _on_iv_canvas_connect_failed(self, dialog):
            raise AssertionError("should not fail after cold start")

    stub = Stub()
    dialog = SimpleNamespace(
        _iv_offload_bundle={},
        windowOpacity=lambda: 0.0,
        _iv_canvas_offload_active=False,
    )
    dead = stub._iv_canvas_warm_host
    pw_mod.PlayerWindow._start_iv_canvas_subprocess(stub, dialog)
    assert started["ok"] is True
    assert dead.stopped is True
    assert stub._iv_canvas_warm_host is None
    assert stub._iv_canvas_host is not None


def test_stop_recycles_ready_host_into_warm_pool():
    from modules import player_window as pw_mod

    class ActiveHost(_FakeWarmHost):
        def park_for_reuse(self):
            self.parked = True
            return True

    host = ActiveHost(ready=True, alive=True)
    host.parked = False

    class Stub:
        settings = {"image_viewer_canvas_subprocess": True, "image_viewer_canvas_prewarm": True}
        _iv_canvas_host = host
        _iv_canvas_warm_host = None

        def _iv_canvas_prewarm_enabled(self):
            return True

    stub = Stub()
    pw_mod.PlayerWindow._stop_iv_canvas_subprocess(stub)
    assert stub._iv_canvas_host is None
    assert stub._iv_canvas_warm_host is host
    assert host.parked is True
    assert host.stopped is False


def test_stop_recycle_false_kills_host():
    from modules import player_window as pw_mod

    host = _FakeWarmHost(ready=True, alive=True)

    class Stub:
        settings = {}
        _iv_canvas_host = host
        _iv_canvas_warm_host = None

        def _iv_canvas_prewarm_enabled(self):
            return True

    stub = Stub()
    pw_mod.PlayerWindow._stop_iv_canvas_subprocess(stub, recycle=False)
    assert stub._iv_canvas_host is None
    assert stub._iv_canvas_warm_host is None
    assert host.stopped is True
