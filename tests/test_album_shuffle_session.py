"""Contract tests for album-shuffle session stack (modes 2/3/4).

NOTE: These assert a pure-function ``modules.album_shuffle_session`` layer that has not been
extracted yet - the equivalent logic currently lives as ``_album_shuffle_*`` methods on
``PlaylistManager``/``PlayerWindow``. The module is skipped (not errored) until that extraction
lands; the tests then become its contract.
"""

import pytest

pytest.importorskip(
    "modules.album_shuffle_session",
    reason="pure-function album_shuffle_session module not extracted yet (logic lives in PlaylistManager)",
)

from modules.album_shuffle_session import (
    album_shuffle_record_forward_visit,
    album_shuffle_sync_session_to_current,
    album_shuffle_update_track_at_cursor,
)


class TestAlbumShuffleSyncSession:
    def test_empty_path_resets_to_current(self):
        path, tracks, cursor = album_shuffle_sync_session_to_current(
            [], [], -1, "https://a.bandcamp.com/album/one", 3
        )
        assert path == ["https://a.bandcamp.com/album/one"]
        assert tracks == [3]
        assert cursor == 0

    def test_mismatch_url_resets_session(self):
        path, tracks, cursor = album_shuffle_sync_session_to_current(
            ["https://a.bandcamp.com/album/old"],
            [2],
            0,
            "https://a.bandcamp.com/album/new",
            5,
        )
        assert path == ["https://a.bandcamp.com/album/new"]
        assert tracks == [5]
        assert cursor == 0

    def test_matching_url_keeps_stack(self):
        path, tracks, cursor = album_shuffle_sync_session_to_current(
            ["https://a.bandcamp.com/album/same", "https://b.bandcamp.com/album/two"],
            [1, 2],
            1,
            "https://b.bandcamp.com/album/two",
            7,
        )
        assert len(path) == 2
        assert cursor == 1


class TestAlbumShuffleUpdateTrack:
    def test_extends_tracks_to_match_path(self):
        tracks = album_shuffle_update_track_at_cursor(
            ["u1", "u2"], [4], 1, 9
        )
        assert tracks == [4, 9]


class TestAlbumShuffleRecordForwardVisit:
    def test_first_visit_appends(self):
        path, tracks, cursor = album_shuffle_record_forward_visit(
            shuffle_mode=3,
            path=[],
            tracks=[],
            cursor=-1,
            current_url=None,
            new_url="https://a.bandcamp.com/album/a",
            current_track_num=1,
        )
        assert path == ["https://a.bandcamp.com/album/a"]
        assert tracks == [1]
        assert cursor == 0

    def test_second_visit_appends_and_records_track(self):
        path, tracks, cursor = album_shuffle_record_forward_visit(
            shuffle_mode=4,
            path=["https://a.bandcamp.com/album/a"],
            tracks=[2],
            cursor=0,
            current_url="https://a.bandcamp.com/album/a",
            new_url="https://b.bandcamp.com/album/b",
            current_track_num=2,
        )
        assert path == [
            "https://a.bandcamp.com/album/a",
            "https://b.bandcamp.com/album/b",
        ]
        assert tracks == [2, 1]
        assert cursor == 1

    def test_duplicate_new_url_at_cursor_is_noop(self):
        path, tracks, cursor = album_shuffle_record_forward_visit(
            shuffle_mode=2,
            path=["https://a.bandcamp.com/album/a"],
            tracks=[3],
            cursor=0,
            current_url="https://a.bandcamp.com/album/a",
            new_url="https://a.bandcamp.com/album/a",
            current_track_num=3,
        )
        assert path == ["https://a.bandcamp.com/album/a"]
        assert tracks == [3]
        assert cursor == 0

    def test_forward_after_back_truncates_redo_branch(self):
        path, tracks, cursor = album_shuffle_record_forward_visit(
            shuffle_mode=3,
            path=[
                "https://a.bandcamp.com/album/a",
                "https://b.bandcamp.com/album/b",
                "https://c.bandcamp.com/album/c",
            ],
            tracks=[1, 2, 3],
            cursor=0,
            current_url="https://a.bandcamp.com/album/a",
            new_url="https://d.bandcamp.com/album/d",
            current_track_num=4,
        )
        assert path == [
            "https://a.bandcamp.com/album/a",
            "https://d.bandcamp.com/album/d",
        ]
        assert tracks == [4, 1]
        assert cursor == 1

    def test_shuffle_mode_off_noop(self):
        path, tracks, cursor = album_shuffle_record_forward_visit(
            shuffle_mode=0,
            path=["x"],
            tracks=[1],
            cursor=0,
            current_url="x",
            new_url="y",
            current_track_num=1,
        )
        assert path == ["x"]
        assert cursor == 0
