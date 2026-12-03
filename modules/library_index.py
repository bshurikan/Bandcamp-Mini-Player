"""Shared library snapshot for search, facets, enrich scans, and helper feeds.

Built off-thread in a single pass over saved-list files (reusing the row parse cache).
Consumers on the GUI thread read immutable :class:`LibraryIndex` snapshots via
``PlaylistManager.get_library_index()`` — never block on a full-library walk.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any

from modules.app_constants import PLAYLIST_SEARCH_ENABLED
from modules.utils import coerce_bandcamp_url_string, is_bandcamp_album_or_track_url

SESSION_PLAYLIST_LABEL = "_Session"


@dataclass(frozen=True)
class LibraryIndex:
    """Immutable point-in-time view of the user's saved lists + session queue."""

    library_fingerprint: str
    paths_fingerprint: str
    lists_facet: tuple[dict, ...]
    search_missing_urls: tuple[str, ...]
    entries: tuple[dict, ...]
    all_release_urls: tuple[str, ...]

    def lists_facet_list(self) -> list[dict]:
        return [dict(x) for x in self.lists_facet]

    def search_missing_tasks(self) -> list[tuple]:
        """Lightweight Job A scan rows: only URL is used by callers (``t[2]``)."""
        return [(None, "", url, {}) for url in self.search_missing_urls]


def build_library_index_readonly(pm, queue_snapshot=None) -> LibraryIndex:
    """Thread-safe full-library snapshot (read-only; safe on a worker thread).

    With playlist search off, skip the search-entry corpus / search_missing scan and only build
    list counts (+ URL set for helper consumers if a helper is started later).
    """
    try:
        library_fp = pm.facet_library_fingerprint()
    except Exception:
        library_fp = ""
    try:
        paths_fp = pm.facet_library_paths_fingerprint()
    except Exception:
        paths_fp = ""

    include_search = bool(PLAYLIST_SEARCH_ENABLED)

    lists_facet: list[dict] = []
    try:
        for pl in pm.list_playlist_files():
            name = pl.get("name")
            if not name:
                continue
            path = pl.get("file")
            count = 0
            try:
                rows = pm._read_playlist_rows_cached(path) if path is not None else []
                for entry in rows or []:
                    if isinstance(entry, dict) and coerce_bandcamp_url_string(entry.get("url")):
                        count += 1
            except Exception:
                count = 0
            lists_facet.append(
                {
                    "label": name,
                    "count": count,
                    "display_label": name,
                    "thumb_ap": None,
                }
            )
    except Exception:
        lists_facet = []

    seen_keys: set[str] = set()
    search_missing: list[str] = []
    entries_out: list[dict] = []
    all_urls: list[str] = []
    queue_keys: set[str] = set()

    for item in queue_snapshot or []:
        u = (
            coerce_bandcamp_url_string(item.get("url"))
            if isinstance(item, dict)
            else coerce_bandcamp_url_string(item)
        )
        if not u:
            continue
        key = pm.get_normalized_url_for_match(u)
        if key:
            queue_keys.add(key)

    for item in queue_snapshot or []:
        if not isinstance(item, dict):
            continue
        u = coerce_bandcamp_url_string(item.get("url"))
        if not u or not is_bandcamp_album_or_track_url(u):
            continue
        key = pm.get_normalized_url_for_match(u)
        if not key or key in seen_keys:
            continue
        seen_keys.add(key)
        all_urls.append(u)
        if include_search:
            entries_out.append({**item, "_source_playlist": SESSION_PLAYLIST_LABEL, "_in_queue": True})
            if pm.entry_needs_search_enrichment(item):
                search_missing.append(u)

    for pl in pm.list_playlist_files():
        path = pl.get("file")
        if path is None:
            continue
        rows = pm._read_playlist_rows_cached(path)
        if not rows:
            continue
        name = pl.get("name") or Path(path).stem
        for entry in rows or []:
            if not isinstance(entry, dict):
                continue
            u = coerce_bandcamp_url_string(entry.get("url"))
            if not u or not is_bandcamp_album_or_track_url(u):
                continue
            key = pm.get_normalized_url_for_match(u)
            if not key or key in seen_keys:
                continue
            seen_keys.add(key)
            all_urls.append(u)
            if include_search:
                entries_out.append(
                    {**entry, "_source_playlist": name, "_in_queue": key in queue_keys}
                )
                if pm.entry_needs_search_enrichment(entry):
                    search_missing.append(u)

    return LibraryIndex(
        library_fingerprint=library_fp,
        paths_fingerprint=paths_fp,
        lists_facet=tuple(lists_facet),
        search_missing_urls=tuple(search_missing),
        entries=tuple(entries_out),
        all_release_urls=tuple(all_urls),
    )


def library_index_to_disk_payload(index: LibraryIndex) -> dict[str, Any]:
    return {
        "paths_fingerprint": index.paths_fingerprint,
        "library_fingerprint": index.library_fingerprint,
        "lists_facet": index.lists_facet_list(),
    }


def lists_facet_from_disk_payload(raw: dict) -> list[dict] | None:
    facet = raw.get("lists_facet")
    if not isinstance(facet, list):
        return None
    out = []
    for row in facet:
        if isinstance(row, dict) and row.get("label"):
            out.append(dict(row))
    return out or None
