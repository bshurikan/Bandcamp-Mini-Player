"""Contract tests for modules.results_store (Qt-free; no network).

Proves the Phase-1 producer->GUI contract: incremental upserts merge rather than clobber, the
``fetch_updated_since`` cursor is lossless and never replays, the work queue is durable and
mergeable, and rows survive reconnect (the helper-restart-resume guarantee).
"""

import tempfile
from pathlib import Path

from modules.results_store import (
    KIND_ALL,
    KIND_META,
    KIND_THUMB,
    STATE_DONE,
    STATE_NONE_CONFIRMED,
    ResultsStore,
)


def _store():
    td = Path(tempfile.mkdtemp())
    return ResultsStore(td / "results.sqlite").connect(), td


def test_latest_cursor_seeds_reader_at_tip():
    """A fresh reader seeded with latest_cursor() must skip the existing backlog and only see new rows."""
    store, _td = _store()
    try:
        assert store.latest_cursor() == 0
        store.upsert_enrichment("https://a.bandcamp.com/album/x", display_text="X by A")
        store.upsert_enrichment("https://b.bandcamp.com/album/y", display_text="Y by B")
        tip = store.latest_cursor()
        assert tip > 0
        # Seeding at the tip means the historical rows are NOT replayed.
        rows, cursor = store.fetch_updated_since(tip)
        assert rows == [] and cursor == tip
        # A row produced after seeding does stream through.
        store.upsert_enrichment("https://c.bandcamp.com/album/z", display_text="Z by C")
        rows, cursor = store.fetch_updated_since(tip)
        assert [r["norm_url"] for r in rows] == ["https://c.bandcamp.com/album/z"]
        assert cursor > tip
    finally:
        store.close()


def test_upsert_and_fetch_updated_since_cursor():
    store, _td = _store()
    try:
        rows, cursor = store.fetch_updated_since(0)
        assert rows == [] and cursor == 0

        t1 = store.upsert_enrichment("https://a.bandcamp.com/album/x", display_text="X by A")
        t2 = store.upsert_enrichment("https://b.bandcamp.com/album/y", display_text="Y by B")
        assert t2 > t1  # strictly monotonic write clock

        rows, cursor = store.fetch_updated_since(0)
        assert [r["norm_url"] for r in rows] == [
            "https://a.bandcamp.com/album/x",
            "https://b.bandcamp.com/album/y",
        ]
        assert cursor == t2

        # Re-polling at the cursor returns nothing (no replay) and leaves the cursor put.
        rows, cursor2 = store.fetch_updated_since(cursor)
        assert rows == [] and cursor2 == cursor
    finally:
        store.close()


def test_partial_upsert_merges_columns():
    store, _td = _store()
    try:
        url = "https://a.bandcamp.com/album/x"
        store.upsert_enrichment(url, display_text="X by A")
        store.upsert_enrichment(url, thumbnail_path="thumbs/abc.jpg")  # different field, later
        row = store.get_enrichment(url)
        assert row["display_text"] == "X by A"      # preserved
        assert row["thumbnail_path"] == "thumbs/abc.jpg"  # merged in
        assert row["state"] == STATE_DONE
    finally:
        store.close()


def test_search_json_roundtrip():
    store, _td = _store()
    try:
        url = "https://a.bandcamp.com/album/x"
        fields = {"artist": "A", "album": "X", "year": "2021", "tags": ["lofi", "jazz"]}
        store.upsert_enrichment(url, search=fields)
        row = store.get_enrichment(url)
        assert row["search"] == fields
    finally:
        store.close()


def test_state_only_update_bumps_cursor():
    store, _td = _store()
    try:
        url = "https://a.bandcamp.com/album/x"
        t1 = store.upsert_enrichment(url, display_text="X by A")
        t2 = store.set_state(url, STATE_NONE_CONFIRMED)
        assert t2 > t1
        rows, _ = store.fetch_updated_since(t1)
        assert len(rows) == 1 and rows[0]["state"] == STATE_NONE_CONFIRMED
    finally:
        store.close()


def test_work_queue_merge_and_drain():
    store, _td = _store()
    try:
        store.enqueue_work([
            {"norm_url": "u1", "url": "https://u1", "priority": 2, "kinds": KIND_META},
            {"norm_url": "u2", "url": "https://u2", "priority": 1, "kinds": KIND_ALL},
        ])
        # Re-enqueue u1 with higher priority + extra kind: should upgrade, not duplicate.
        store.enqueue_work([{"norm_url": "u1", "priority": 0, "kinds": KIND_THUMB}])
        assert store.work_depth() == 2

        items = store.next_work(limit=10)
        assert [i["norm_url"] for i in items] == ["u1", "u2"]  # priority 0 then 1
        u1 = items[0]
        assert u1["priority"] == 0
        assert u1["kinds"] == (KIND_META | KIND_THUMB)
        assert u1["url"] == "https://u1"  # preserved through the priority upgrade

        assert store.delete_work(["u1"]) == 1
        assert store.work_depth() == 1
    finally:
        store.close()


def test_bump_work_to_front_moves_queued_items_ahead():
    store, _td = _store()
    try:
        store.enqueue_work(
            [
                {"norm_url": "u1", "url": "https://u1", "priority": 0},
                {"norm_url": "u2", "url": "https://u2", "priority": 0},
                {"norm_url": "u3", "url": "https://u3", "priority": 0},
            ]
        )
        assert [i["norm_url"] for i in store.next_work(limit=3)] == ["u1", "u2", "u3"]
        assert store.bump_work_to_front(["u3"], priority=0) == 1
        assert [i["norm_url"] for i in store.next_work(limit=3)] == ["u3", "u1", "u2"]
    finally:
        store.close()


def test_stale_work_norms_detects_rows_behind_front_window():
    store, _td = _store()
    try:
        base = 1_000_000
        store.conn.execute(
            "INSERT INTO work_queue (norm_url, url, priority, kinds, enqueued_at) VALUES "
            "('front', 'https://front', 0, 1, ?), "
            "('mid', 'https://mid', 0, 1, ?), "
            "('stale', 'https://stale', 0, 1, ?)",
            (base, base + 10, base + 100),
        )
        store.conn.commit()
        stale = store.stale_work_norms(
            ["front", "mid", "stale"], priority=0, front_window=32
        )
        assert stale == ["stale"]
        assert store.stale_work_norms(["front"], priority=0, front_window=32) == []
    finally:
        store.close()


def test_heartbeat_and_status():
    store, _td = _store()
    try:
        assert store.read_status() is None
        store.enqueue_work([{"norm_url": "u1", "url": "https://u1"}])
        ts = store.heartbeat(pid=4321, state="alive")
        st = store.read_status()
        assert st["pid"] == 4321 and st["state"] == "alive"
        assert st["queue_depth"] == 1 and st["heartbeat_at"] == ts
    finally:
        store.close()


def test_durable_across_reconnect():
    store, td = _store()
    url = "https://a.bandcamp.com/album/x"
    try:
        store.enqueue_work([{"norm_url": "wq", "url": "https://wq"}])
        last = store.upsert_enrichment(url, display_text="X by A")
    finally:
        store.close()

    # Reopen: rows persist and the monotonic clock resumes past the last write.
    store2 = ResultsStore(td / "results.sqlite").connect()
    try:
        assert store2.get_enrichment(url)["display_text"] == "X by A"
        assert store2.work_depth() == 1
        new_ts = store2.upsert_enrichment(url, thumbnail_path="t.jpg")
        assert new_ts > last  # clock did not regress after reconnect
    finally:
        store2.close()


def test_purge_satisfied_work_removes_fully_enriched_rows():
    store, td = _store()
    try:
        thumb_dir = td / "thumbnails"
        thumb_dir.mkdir()
        thumb_file = thumb_dir / "abc.jpg"
        thumb_file.write_bytes(b"x")
        url = "https://a.bandcamp.com/album/x"
        norm = url
        store.enqueue_work(
            [
                {"norm_url": norm, "url": url, "kinds": KIND_META | KIND_THUMB},
                {"norm_url": "https://b.bandcamp.com/album/y", "url": "https://b.bandcamp.com/album/y"},
            ]
        )
        assert store.work_depth() == 2
        store.upsert_enrichment(
            norm,
            search={
                "artist": "A",
                "album": "X",
                "tags": ["jazz"],
            },
            thumbnail_path=str(thumb_file),
        )
        purged = store.purge_satisfied_work(install_root=td)
        assert purged == 1
        assert store.work_depth() == 1
        remaining = store.next_work(limit=10)
        assert len(remaining) == 1
        assert remaining[0]["norm_url"] == "https://b.bandcamp.com/album/y"
    finally:
        store.close()
