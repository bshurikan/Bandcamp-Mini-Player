"""Tests for the background enrichment helper (modules.helper_main).

Two layers, both network-free:
  * In-process: drive EnrichHelper's command + work-item logic with stubbed enrich/bio functions.
  * Subprocess: spawn the real helper via ``enrich_helper.py`` (or legacy ``--helper`` dispatch),
    confirm it heartbeats and shuts down cleanly on a `shutdown` command (and on stdin EOF).
"""

import json
import subprocess
import sys
import tempfile
import time
from pathlib import Path

from modules.helper_main import EnrichHelper
from modules.results_store import (
    KIND_ARTIST_BIO,
    KIND_META,
    KIND_SEARCH,
    STATE_DONE,
    STATE_ERROR,
    STATE_NONE_CONFIRMED,
    ResultsStore,
)

ROOT = Path(__file__).resolve().parents[1]


def _helper_with_store(tmp, **kw):
    db = Path(tmp) / "results.sqlite"
    h = EnrichHelper(db, **kw)
    h._store = ResultsStore(db).connect()
    return h


def test_enqueue_command_populates_work_queue():
    td = tempfile.mkdtemp()
    h = _helper_with_store(td)
    try:
        h.handle_command(
            {"cmd": "enqueue", "items": [
                {"url": "https://a.bandcamp.com/album/x", "priority": 1, "kinds": KIND_META},
            ]}
        )
        items = h._store.next_work(limit=10)
        assert len(items) == 1
        assert items[0]["norm_url"] == "https://a.bandcamp.com/album/x"
    finally:
        h._store.close()


def test_process_item_writes_enrichment_and_clears_queue():
    td = tempfile.mkdtemp()

    def fake_enrich(url, **kw):
        return {
            "ok": True,
            "source": "api",
            "display_text": "X by A",
            "nav": {"artist": "A", "album": "X"},
            "search_fields": {"artist": "A", "album": "X", "year": "2020"},
            "cover_art_url": "https://img/x.jpg",
        }

    h = _helper_with_store(td, enrich_fn=fake_enrich)
    try:
        h.handle_command({"cmd": "enqueue", "items": [
            {"url": "https://a.bandcamp.com/album/x", "kinds": KIND_META | KIND_SEARCH},
        ]})
        item = h._store.next_work(limit=1)[0]
        h.process_item(item)

        row = h._store.get_enrichment("https://a.bandcamp.com/album/x")
        assert row["state"] == STATE_DONE
        assert row["display_text"] == "X by A"
        assert row["artist"] == "A"
        assert row["tralbum_source"] == "api"
        assert row["search"]["year"] == "2020"
        assert h._store.work_depth() == 0  # cleared
    finally:
        h._store.close()


def test_process_item_records_error_on_exception():
    td = tempfile.mkdtemp()

    def boom(url, **kw):
        raise RuntimeError("network down")

    h = _helper_with_store(td, enrich_fn=boom)
    try:
        h.handle_command({"cmd": "enqueue", "items": [
            {"url": "https://a.bandcamp.com/album/x", "kinds": KIND_META},
        ]})
        h.process_item(h._store.next_work(limit=1)[0])
        row = h._store.get_enrichment("https://a.bandcamp.com/album/x")
        assert row["state"] == STATE_ERROR
        assert "network down" in (row["error"] or "")
        assert h._store.work_depth() == 0
    finally:
        h._store.close()


def test_artist_bio_resolution_and_none_confirmed():
    td = tempfile.mkdtemp()

    def ok_enrich(url, **kw):
        return {"ok": True, "source": "html", "display_text": "T", "nav": {"artist": "A"},
                "search_fields": {}, "cover_art_url": None}

    # Case 1: a bio image is found.
    def bio_found(url):
        return "https://img/bio.jpg", True

    h = _helper_with_store(td, enrich_fn=ok_enrich, bio_fn=bio_found)
    try:
        h.handle_command({"cmd": "enqueue", "items": [
            {"url": "https://a.bandcamp.com/album/x", "kinds": KIND_META | KIND_ARTIST_BIO},
        ]})
        h.process_item(h._store.next_work(limit=1)[0])
        row = h._store.get_enrichment("https://a.bandcamp.com/album/x")
        assert row["artist_bio_image_url"] == "https://img/bio.jpg"
        assert row["artist_thumb_key"]  # md5 key set
    finally:
        h._store.close()

    # Case 2: definitive absence -> none_confirmed placeholder.
    td2 = tempfile.mkdtemp()

    def bio_absent(url):
        return "", True

    h2 = _helper_with_store(td2, enrich_fn=ok_enrich, bio_fn=bio_absent)
    try:
        h2.handle_command({"cmd": "enqueue", "items": [
            {"url": "https://b.bandcamp.com/album/y", "kinds": KIND_ARTIST_BIO},
        ]})
        h2.process_item(h2._store.next_work(limit=1)[0])
        row = h2._store.get_enrichment("https://b.bandcamp.com/album/y")
        assert row["state"] == STATE_NONE_CONFIRMED
        assert row["artist_thumb_key"] == "__none__"
    finally:
        h2._store.close()


def test_pause_resume_and_auth_commands():
    td = tempfile.mkdtemp()
    h = _helper_with_store(td)
    try:
        assert not h._paused.is_set()
        h.handle_command({"cmd": "pause"})
        assert h._paused.is_set()
        h.handle_command({"cmd": "resume"})
        assert not h._paused.is_set()
        h.handle_command({"cmd": "auth", "cookie_header": "session=abc"})
        assert h._cookie_header == "session=abc"
    finally:
        h._store.close()


def test_prioritize_upgrades_priority():
    td = tempfile.mkdtemp()
    h = _helper_with_store(td)
    try:
        h.handle_command({"cmd": "enqueue", "items": [
            {"url": "https://a.bandcamp.com/album/x", "priority": 2, "kinds": KIND_META},
        ]})
        h.handle_command({"cmd": "prioritize", "urls": ["https://a.bandcamp.com/album/x"], "priority": 0})
        item = h._store.next_work(limit=1)[0]
        assert item["priority"] == 0
    finally:
        h._store.close()


def test_helper_resolves_thumbnail_from_cover(monkeypatch):
    """KIND_THUMB: helper downloads the cover (stubbed), scales it, writes the thumb, sets the path."""
    import io

    import pytest

    Image = pytest.importorskip("PIL.Image")
    import modules.enrich_core as ec

    td = tempfile.mkdtemp()

    def ok_enrich(url, **kw):
        return {
            "ok": True, "source": "api", "display_text": "X by A", "nav": {"artist": "A"},
            "search_fields": {}, "cover_art_url": "https://f4.bcbits.com/img/a1234567890_5.jpg",
        }

    # Avoid network: hand back PNG bytes of a small square "cover".
    buf = io.BytesIO()
    Image.new("RGB", (160, 160), (200, 30, 30)).save(buf, "PNG")
    cover_bytes = buf.getvalue()
    monkeypatch.setattr(ec, "download_bytes", lambda url, **kw: cover_bytes)

    h = _helper_with_store(td, enrich_fn=ok_enrich)
    thumb_dir = Path(td) / "thumbnails"  # temp dir so we don't pollute the repo
    h._thumb_dir = str(thumb_dir)
    try:
        from modules.results_store import KIND_META, KIND_THUMB

        url = "https://a.bandcamp.com/album/x"
        h.handle_command({"cmd": "enqueue", "items": [
            {"url": url, "kinds": KIND_META | KIND_THUMB},
        ]})
        h.process_item(h._store.next_work(limit=1)[0])

        row = h._store.get_enrichment(url)
        assert row["thumbnail_path"]
        p = Path(row["thumbnail_path"])
        assert p.is_file() and p.parent == thumb_dir
        with Image.open(p) as out:
            assert out.format == "JPEG"
            assert min(out.size) >= 18  # covers the 18px box
    finally:
        h._store.close()


def _spawn_helper(db_path):
    enrich_py = ROOT / "enrich_helper.py"
    if enrich_py.is_file():
        cmd = [sys.executable, str(enrich_py), "--db", str(db_path)]
    else:
        cmd = [sys.executable, "bandcamp_pl_gui.py", "--helper", "--db", str(db_path)]
    return subprocess.Popen(
        cmd,
        cwd=str(ROOT),
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )


def test_subprocess_heartbeat_and_shutdown_command():
    td = tempfile.mkdtemp()
    db = Path(td) / "results.sqlite"
    proc = _spawn_helper(db)
    try:
        time.sleep(1.5)  # let it boot + write the first heartbeat
        store = ResultsStore(db).connect()
        status = store.read_status()
        store.close()
        assert status is not None
        assert status["pid"] == proc.pid
        assert status["state"] in ("alive", "paused")

        proc.stdin.write(json.dumps({"cmd": "shutdown"}) + "\n")
        proc.stdin.flush()
        proc.stdin.close()
        assert proc.wait(timeout=10) == 0
    finally:
        if proc.poll() is None:
            proc.kill()


def test_subprocess_enqueue_over_stdin_no_thread_error():
    """Regression: enqueue arriving on the stdin thread must reach the store without the SQLite
    'objects created in a thread can only be used in that same thread' error. We pause first so the
    item stays queued (no network), then verify it landed and stderr is clean."""
    td = tempfile.mkdtemp()
    db = Path(td) / "results.sqlite"
    proc = _spawn_helper(db)
    try:
        time.sleep(0.8)
        proc.stdin.write(json.dumps({"cmd": "pause"}) + "\n")
        proc.stdin.write(json.dumps({
            "cmd": "enqueue",
            "items": [{"url": "https://example.invalid/album/x", "priority": 2, "kinds": 1}],
        }) + "\n")
        proc.stdin.flush()
        time.sleep(1.0)

        store = ResultsStore(db).connect()
        depth = store.work_depth()
        store.close()
        assert depth >= 1  # enqueue applied on the helper's main thread

        proc.stdin.write(json.dumps({"cmd": "shutdown"}) + "\n")
        proc.stdin.flush()
        out, err = proc.communicate(timeout=10)
        assert proc.returncode == 0
        assert "ProgrammingError" not in (err or "")
        assert "thread id" not in (err or "")
    finally:
        if proc.poll() is None:
            proc.kill()


def test_subprocess_exits_on_stdin_eof():
    td = tempfile.mkdtemp()
    db = Path(td) / "results.sqlite"
    proc = _spawn_helper(db)
    try:
        time.sleep(0.8)
        proc.stdin.close()  # EOF: helper must shut down (no orphan)
        assert proc.wait(timeout=10) == 0
    finally:
        if proc.poll() is None:
            proc.kill()
