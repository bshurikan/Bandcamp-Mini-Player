"""Release model built from Bandcamp tralbum JSON (desktop ``data-tralbum`` or mobile API)."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Optional

from modules.bandcamp_tralbum_prefetch import (
    _trackinfo_array,
    cover_art_url_from_tralbum_json,
    nav_metadata_from_tralbum_json,
    trackinfo_stream_url,
    tracks_from_tralbum_json,
)


@dataclass
class ReleaseTrack:
    index: int
    number: int
    title: str
    artist: str
    duration: float
    stream_url: Optional[str]

    @property
    def playable(self) -> bool:
        return bool(self.stream_url)


@dataclass
class Release:
    url: str
    title: str
    artist: str
    kind: str  # "album" | "track"
    cover_url: Optional[str]
    tracks: list[ReleaseTrack] = field(default_factory=list)
    # TRACKLIST_EXTRACT_JS-compatible rows (same shape the existing tracklist UIs consume)
    ui_tracks: list[dict] = field(default_factory=list)
    nav: dict = field(default_factory=dict)
    streaming_limit: Optional[int] = None
    raw: dict = field(default_factory=dict, repr=False)

    def index_for_number(self, number: int) -> int:
        """Track index for a 1-based Bandcamp track number (``data-num``)."""
        for t in self.tracks:
            if t.number == number:
                return t.index
        return max(0, min(len(self.tracks) - 1, int(number) - 1))

    def playable_numbers(self) -> list[int]:
        return [t.number for t in self.tracks if t.playable]

    def first_playable(self, start: int = 0, step: int = 1) -> int:
        i = start
        while 0 <= i < len(self.tracks):
            if self.tracks[i].playable:
                return i
            i += step
        return -1


def release_from_tralbum(tralbum: Any, page_url: str) -> Optional[Release]:
    if not isinstance(tralbum, dict):
        return None
    kind = "track" if "/track/" in (page_url or "").lower() else "album"
    trackinfo = _trackinfo_array(tralbum)
    if not trackinfo and kind == "track" and isinstance(tralbum.get("current"), dict):
        trackinfo = [tralbum["current"]]
    nav = nav_metadata_from_tralbum_json(tralbum, page_url) or {}
    artist = str(nav.get("artist") or "")
    tracks: list[ReleaseTrack] = []
    for i, item in enumerate(trackinfo):
        if not isinstance(item, dict):
            continue
        try:
            number = int(item.get("track_num") or item.get("track_number") or i + 1)
        except (TypeError, ValueError):
            number = i + 1
        try:
            duration = float(item.get("duration") or 0.0)
        except (TypeError, ValueError):
            duration = 0.0
        tracks.append(
            ReleaseTrack(
                index=i,
                number=number,
                title=str(item.get("title") or item.get("name") or f"Track {i + 1}"),
                artist=str(item.get("artist") or item.get("band_name") or artist),
                duration=duration,
                stream_url=trackinfo_stream_url(item),
            )
        )
    if not tracks:
        return None
    limit = tralbum.get("streaming_limit")
    return Release(
        url=page_url,
        title=str(nav.get("album") or nav.get("track") or ""),
        artist=artist,
        kind=kind,
        cover_url=cover_art_url_from_tralbum_json(tralbum),
        tracks=tracks,
        ui_tracks=tracks_from_tralbum_json(tralbum, page_url),
        nav=dict(nav),
        streaming_limit=limit if isinstance(limit, int) else None,
        raw=tralbum,
    )
