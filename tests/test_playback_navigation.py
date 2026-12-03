"""Contract tests for playback boundary decisions (no Qt / WebEngine).

NOTE: These assert a pure-function ``modules.playback_navigation`` layer that has not been
extracted yet - the equivalent logic currently lives as methods on ``PlayerWindow``. The module
is skipped (not errored) until that extraction lands; the tests then become its contract.
"""

import pytest

pytest.importorskip(
    "modules.playback_navigation",
    reason="pure-function playback_navigation module not extracted yet (logic lives in PlayerWindow)",
)

from modules.playback_navigation import (
    is_shuffle_tracks_mode_active,
    resolve_album_end,
    resolve_navigation_action,
    resolve_shuffle_tracks_end,
    resolve_shuffle_tracks_start,
)


class TestShuffleTracksModeActive:
    @pytest.mark.parametrize(
        "shuffle,repeat,expected",
        [
            (1, 0, True),
            (3, 0, True),
            (4, 2, True),
            (4, 0, False),
            (2, 0, False),
            (0, 0, False),
        ],
    )
    def test_modes(self, shuffle, repeat, expected):
        assert is_shuffle_tracks_mode_active(shuffle, repeat) is expected


class TestShuffleTracksEnd:
    def test_repeat_album_reshuffles(self):
        assert resolve_shuffle_tracks_end(2, True) == ("reshuffle_album", {})

    def test_repeat_all_loads_next_album(self):
        assert resolve_shuffle_tracks_end(3, False) == ("load_next_album", {})

    def test_repeat_off_continuous_not_last(self):
        assert resolve_shuffle_tracks_end(0, True, last_in_queue=False) == (
            "load_next_album",
            {},
        )

    def test_repeat_off_continuous_last_in_queue_stops(self):
        assert resolve_shuffle_tracks_end(0, True, last_in_queue=True) == ("stop", {})

    def test_repeat_off_continuous_off_stops(self):
        assert resolve_shuffle_tracks_end(0, False) == ("stop", {})


class TestShuffleTracksStart:
    def test_repeat_album_wraps_to_last_shuffled_track(self):
        sl = [3, 1, 2]
        action, payload = resolve_shuffle_tracks_start(2, sl)
        assert action == "click_track"
        assert payload == {"track_number": 2, "shuffle_index": 2}

    def test_other_modes_load_prev_album(self):
        assert resolve_shuffle_tracks_start(0, [1, 2]) == ("load_prev_album", {})


class TestAlbumEnd:
    def test_repeat_album_shuffle_tracks_reshuffles(self):
        assert resolve_album_end(2, True, shuffle_tracks_mode=True) == (
            "reshuffle_album",
            {},
        )

    def test_repeat_album_normal_restarts_track_one(self):
        assert resolve_album_end(2, True, shuffle_tracks_mode=False) == (
            "click_track",
            {"track_number": 1},
        )

    def test_single_track_continuous_off_stops(self):
        action, _ = resolve_navigation_action(
            "next",
            trigger="auto",
            state={"isSingleUrl": True, "currentTime": 0},
            repeat_mode=0,
            shuffle_mode=0,
            continuous=False,
        )
        assert action == "stop"


class TestResolveNavigationAction:
    def test_repeat_track_on_auto_end(self):
        assert resolve_navigation_action(
            "next", trigger="auto", repeat_mode=1
        ) == ("restart_track", {})

    def test_shuffle_tracks_mid_list_next(self):
        action, payload = resolve_navigation_action(
            "next",
            state={"atLast": False},
            shuffle_mode=1,
            shuffled_track_list=[4, 2, 6],
            shuffled_track_index=0,
        )
        assert action == "click_track"
        assert payload == {"track_number": 2, "shuffle_index": 1}

    def test_shuffle_tracks_at_end_continuous_off_stops(self):
        action, _ = resolve_navigation_action(
            "next",
            state={"atLast": True},
            shuffle_mode=1,
            repeat_mode=0,
            continuous=False,
            shuffled_track_list=[1, 2],
            shuffled_track_index=1,
        )
        assert action == "stop"

    def test_shuffle_tracks_at_end_repeat_album_reshuffles(self):
        action, _ = resolve_navigation_action(
            "next",
            state={},
            shuffle_mode=1,
            repeat_mode=2,
            shuffled_track_list=[1, 2],
            shuffled_track_index=1,
        )
        assert action == "reshuffle_album"

    def test_manual_prev_early_restart(self):
        action, _ = resolve_navigation_action(
            "previous",
            trigger="manual",
            state={"currentTime": 30.0, "atFirst": False},
            shuffle_mode=0,
        )
        assert action == "restart_track"

    def test_normal_mid_album_advance(self):
        action, payload = resolve_navigation_action(
            "next",
            state={"atLast": False},
            shuffle_mode=0,
        )
        assert action == "advance_in_album"
        assert payload["direction"] == "next"

    def test_normal_last_track_continuous_off_stops(self):
        action, _ = resolve_navigation_action(
            "next",
            state={"atLast": True},
            shuffle_mode=0,
            repeat_mode=0,
            continuous=False,
        )
        assert action == "stop"

    def test_super_shuffle_next(self):
        action, _ = resolve_navigation_action(
            "next",
            shuffle_mode=4,
            repeat_mode=0,
        )
        assert action == "load_super_shuffle"

    def test_super_shuffle_downgraded_by_repeat_album_uses_shuffle_tracks(self):
        action, payload = resolve_navigation_action(
            "next",
            shuffle_mode=4,
            repeat_mode=2,
            shuffled_track_list=[9, 3, 7],
            shuffled_track_index=0,
        )
        assert action == "click_track"
        assert payload["track_number"] == 3

    def test_shuffle_albums_at_last_random_next(self):
        action, _ = resolve_navigation_action(
            "next",
            state={"atLast": True},
            shuffle_mode=2,
            repeat_mode=0,
            continuous=True,
        )
        assert action == "load_random_album"

    def test_prev_at_first_repeat_album_goes_to_last_track(self):
        action, payload = resolve_navigation_action(
            "previous",
            state={"atFirst": True, "lastNum": 12},
            shuffle_mode=0,
            repeat_mode=2,
        )
        assert action == "click_track"
        assert payload["track_number"] == 12
