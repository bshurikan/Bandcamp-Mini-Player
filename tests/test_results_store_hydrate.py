"""Tests for folding durable results.sqlite enrichment into playlist rows."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from modules.playlist import PlaylistManager
from modules.results_store import ResultsStore, STATE_DONE


@pytest.fixture
def pm_and_db(tmp_path):
    base = tmp_path
    playlists = base / "Playlists"
    playlists.mkdir()
    session = playlists / "_Session.json"
    session.write_text(
        json.dumps(
            {
                "urls": [
                    {
                        "url": "https://artist.bandcamp.com/album/test-album",
                        "search": {"artist": "Artist", "album": "Test"},
                    }
                ],
                "last_played_url": "",
            }
        ),
        encoding="utf-8",
    )
    pm = PlaylistManager(base_path=base)
    pm.load_playlist(str(session))
    db_path = tmp_path / "results.sqlite"
    store = ResultsStore(db_path).connect()
    norm = pm.get_normalized_url_for_match("https://artist.bandcamp.com/album/test-album")
    store.upsert_enrichment(
        norm,
        state=STATE_DONE,
        artist_thumb_key="abc123thumb",
        artist_bio_image_url="https://f4.bcbits.com/img/000123.jpg",
        search={
            "artist": "Artist",
            "album": "Test",
            "tags": ["rock"],
            "tracks": ["One"],
            "track_refs": ["https://artist.bandcamp.com/track/one"],
        },
    )
    store.close()
    return pm, db_path, norm


def test_results_store_row_maps_artist_thumb_fields():
    row = {
        "search": {"artist": "A"},
        "artist_thumb_key": "key1",
        "artist_bio_image_url": "https://example.com/pic.jpg",
    }
    fields = PlaylistManager._results_store_row_to_entry_fields(row)
    sf = fields.get("search_fields") or {}
    assert sf.get("artist_thumb_key") == "key1"
    assert sf.get("artist_bio_image_url") == "https://example.com/pic.jpg"
    assert sf.get("artist") == "A"


def test_hydrate_session_from_results_store_merges_artist_thumb(pm_and_db):
    pm, db_path, norm = pm_and_db
    item = pm._ensure_url_index()[norm]
    search = item.get("search") or {}
    assert not search.get("artist_thumb_key")

    n = pm.hydrate_session_from_results_store(str(db_path), persist=False)
    assert n == 1

    item = pm._ensure_url_index()[norm]
    search = item.get("search") or {}
    assert search.get("artist_thumb_key") == "abc123thumb"
    assert search.get("artist_bio_image_url") == "https://f4.bcbits.com/img/000123.jpg"
    assert search.get("track_refs")


def test_gap_patch_only_fills_missing_fields(pm_and_db):
    pm, db_path, norm = pm_and_db
    pm.update_url_search_fields(
        "https://artist.bandcamp.com/album/test-album",
        {"artist_thumb_key": "already"},
    )
    entry = pm._ensure_url_index()[norm]
    store = ResultsStore(db_path).connect()
    row = store.get_enrichment(norm)
    store.close()
    fields = PlaylistManager._results_store_row_to_entry_fields(row)
    gap = pm._results_store_gap_patch(entry, fields)
    assert gap is not None
    assert "artist_thumb_key" not in (gap.get("search_fields") or {})
    assert (gap.get("search_fields") or {}).get("artist_bio_image_url")
