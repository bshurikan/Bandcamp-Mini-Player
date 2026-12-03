"""Tests for cross-process Bandcamp budget in results.sqlite."""

import sqlite3
import tempfile
import threading
import time
from pathlib import Path

from modules.bandcamp_shared_budget import (
    BUCKET_CAPACITY,
    acquire_request_slot,
    enabled,
    note_rate_limit,
    rate_limited,
    set_db_path,
    set_pacing_slow,
    set_user_enabled,
)


def _open_db(path: Path) -> None:
    conn = sqlite3.connect(path)
    conn.execute("CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT)")
    conn.commit()
    conn.close()


def test_user_enabled_toggle_without_clearing_db_path():
    td = tempfile.mkdtemp()
    db = Path(td) / "results.sqlite"
    _open_db(db)
    set_db_path(str(db))
    try:
        set_user_enabled(True)
        assert enabled() is True
        set_user_enabled(False)
        assert enabled() is False
        assert acquire_request_slot(max_wait=0.01) is True
        set_user_enabled(True)
        assert enabled() is True
    finally:
        set_user_enabled(True)
        set_db_path(None)


def test_shared_acquire_depletes_tokens_across_connections():
    td = tempfile.mkdtemp()
    db = Path(td) / "results.sqlite"
    _open_db(db)

    set_db_path(str(db))
    try:
        for _ in range(int(BUCKET_CAPACITY)):
            assert acquire_request_slot(max_wait=1.0) is True

        set_db_path(None)
        set_db_path(str(db))

        t0 = time.time()
        assert acquire_request_slot(max_wait=0.15) is True
        assert (time.time() - t0) >= 0.05
    finally:
        set_db_path(None)


def test_shared_rate_limit_visible_after_process_switch():
    td = tempfile.mkdtemp()
    db = Path(td) / "results.sqlite"
    _open_db(db)

    set_db_path(str(db))
    try:
        note_rate_limit(wait_sec=30.0)
        set_db_path(None)
        set_db_path(str(db))
        assert rate_limited() is True
    finally:
        set_db_path(None)


def test_shared_pacing_slow_merges_sources():
    td = tempfile.mkdtemp()
    db = Path(td) / "results.sqlite"
    _open_db(db)

    set_db_path(str(db))
    try:
        set_pacing_slow(True, source="backfill")
        set_db_path(None)
        set_db_path(str(db))
        set_pacing_slow(True, source="enrich:1")
        set_pacing_slow(False, source="backfill")
        set_db_path(None)
        set_db_path(str(db))
        from modules.bandcamp_shared_budget import is_pacing_slow

        assert is_pacing_slow() is True
        set_pacing_slow(False, source="enrich:1")
        assert is_pacing_slow() is False
    finally:
        set_db_path(None)


def test_concurrent_acquire_serializes():
    td = tempfile.mkdtemp()
    db = Path(td) / "results.sqlite"
    _open_db(db)

    set_db_path(str(db))
    try:
        hits = []
        lock = threading.Lock()

        def worker():
            if acquire_request_slot(max_wait=5.0):
                with lock:
                    hits.append(time.time())

        threads = [threading.Thread(target=worker) for _ in range(4)]
        for t in threads:
            t.start()
        for t in threads:
            t.join(timeout=10)

        assert len(hits) == 4
    finally:
        set_db_path(None)
