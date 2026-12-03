"""Smoke tests for the 2026-06-28 startup / shutdown / large-playlist perf work.

Covers the pieces that are testable without standing up a full ``PlayerWindow``:

- **Compile guard** for the three touched modules (catches syntax/indentation regressions
  in the huge ``player_window.py`` without importing it).
- **Global-hotkeys shutdown fast path** - ``terminate_helper_process`` only touches the tracked
  child and is a no-op for ``None`` / already-exited processes (this is what shutdown now calls
  instead of the ~0.5s stray-process scan).
- **Async thumbnail loader** - decodes off the GUI thread, caches the result, honours the
  fail-TTL for missing files, and clears cleanly.

Qt-dependent tests run headless (``QT_QPA_PLATFORM=offscreen``) and skip if a ``QApplication``
cannot be created in the environment.

Run from the project root:

    python -m pytest tests/test_perf_session_smoke.py -v
"""

import os
import py_compile
import sys
import time
from pathlib import Path

import pytest

# Headless Qt so this runs in CI / over SSH without a display.
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


# --------------------------------------------------------------------------------------
# Compile guard (no import side effects)
# --------------------------------------------------------------------------------------

TOUCHED_FILES = [
    "modules/playlist.py",
    "modules/player_window.py",
    "modules/global_hotkeys_launcher.py",
]


@pytest.mark.parametrize("rel", TOUCHED_FILES)
def test_touched_files_compile(rel):
    path = ROOT / rel
    assert path.exists(), f"expected file missing: {rel}"
    py_compile.compile(str(path), doraise=True)


# --------------------------------------------------------------------------------------
# Global-hotkeys shutdown fast path
# --------------------------------------------------------------------------------------

def test_terminate_helper_process_none_is_noop():
    from modules.global_hotkeys_launcher import terminate_helper_process

    # Must not raise - shutdown calls this when no helper was launched this run.
    terminate_helper_process(None)


def test_terminate_helper_process_skips_already_exited():
    from modules.global_hotkeys_launcher import terminate_helper_process

    class _Exited:
        def __init__(self):
            self.terminated = False
            self.killed = False

        def poll(self):
            return 0  # already exited

        def terminate(self):
            self.terminated = True

        def kill(self):
            self.killed = True

        def wait(self, timeout=None):
            return 0

    proc = _Exited()
    terminate_helper_process(proc)
    assert not proc.terminated and not proc.killed


def test_terminate_helper_process_terminates_running():
    from modules.global_hotkeys_launcher import terminate_helper_process

    class _Running:
        def __init__(self):
            self.terminated = False

        def poll(self):
            return None  # still running

        def terminate(self):
            self.terminated = True

        def wait(self, timeout=None):
            return 0

        def kill(self):
            pass

    proc = _Running()
    terminate_helper_process(proc)
    assert proc.terminated


# --------------------------------------------------------------------------------------
# Async thumbnail loader (Qt)
# --------------------------------------------------------------------------------------

@pytest.fixture(scope="module")
def qapp():
    try:
        from PySide6.QtWidgets import QApplication
    except Exception as exc:  # pragma: no cover - environment-dependent
        pytest.skip(f"PySide6 unavailable: {exc}")
    app = QApplication.instance()
    if app is None:
        try:
            app = QApplication([])
        except Exception as exc:  # pragma: no cover - no display backend
            pytest.skip(f"cannot create QApplication: {exc}")
    yield app


def _pump_until(app, predicate, timeout=5.0):
    """Spin the event loop (delivers queued cross-thread signals) until predicate() is true."""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        app.processEvents()
        if predicate():
            return True
        time.sleep(0.01)
    return predicate()


def _make_image(path, size=64, color=0xFF3366):
    from PySide6.QtGui import QImage

    qi = QImage(size, size, QImage.Format.Format_RGB32)
    qi.fill(color)
    assert qi.save(str(path)), f"failed to write test image {path}"


def test_async_thumbnail_loader_singleton(qapp):
    from modules.playlist import get_async_thumbnail_loader

    assert get_async_thumbnail_loader() is get_async_thumbnail_loader()


def test_async_thumbnail_loader_decodes_and_caches(qapp, tmp_path):
    from modules.playlist import _AsyncThumbnailLoader

    img_path = tmp_path / "thumb.png"
    _make_image(img_path)

    loader = _AsyncThumbnailLoader()
    key_path = str(img_path)

    # First call schedules a background decode and returns None immediately.
    assert loader.get(key_path, 18) is None

    # After the worker thread decodes and the queued signal is delivered, a pixmap is cached.
    assert _pump_until(qapp, lambda: loader.get(key_path, 18) is not None), \
        "thumbnail was never decoded"
    pm = loader.get(key_path, 18)
    assert pm is not None and not pm.isNull()

    # Cached: returns the same pixmap object without re-decoding.
    assert loader.get(key_path, 18) is pm

    # clear_path forgets it (next get re-schedules and returns None).
    loader.clear_path(key_path)
    assert loader.get(key_path, 18) is None


def test_async_thumbnail_loader_missing_file_fail_ttl(qapp, tmp_path):
    from modules.playlist import _AsyncThumbnailLoader

    loader = _AsyncThumbnailLoader()
    missing = str(tmp_path / "nope.png")
    key = (missing, 18)

    assert loader.get(missing, 18) is None
    # Worker marks the key failed (does not crash on an unreadable path).
    assert _pump_until(qapp, lambda: key in loader._failed), "missing file was not marked failed"

    # Within the fail TTL, get stays None and does NOT re-queue a doomed decode.
    assert loader.get(missing, 18) is None
    with loader._lock:
        assert key not in loader._pending


def test_async_thumbnail_loader_clear_all(qapp, tmp_path):
    from modules.playlist import _AsyncThumbnailLoader

    img_path = tmp_path / "thumb2.png"
    _make_image(img_path, color=0x33CC99)

    loader = _AsyncThumbnailLoader()
    key_path = str(img_path)
    loader.get(key_path, 18)
    assert _pump_until(qapp, lambda: loader.get(key_path, 18) is not None)

    loader.clear_all()
    assert loader._cache == {}
    assert loader._failed == {}


if __name__ == "__main__":
    sys.exit(pytest.main([__file__, "-v"]))
