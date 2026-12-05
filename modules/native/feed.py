"""Bandcamp fan dash feed → dig-list release entries (New from Following).

Uses the authenticated ``fan_dash_feed_updates`` form endpoint (same feed as
bandcamp.com/<user>/feed). Story types ``nr`` (new album) and ``np`` (new track)
are kept; fan-purchase / fan-pick noise (``p`` / ``fp``) is skipped.
"""

from __future__ import annotations

import json
import logging
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from typing import Any, Callable, Optional

from modules.bandcamp_http import bandcamp_urlopen

logger = logging.getLogger(__name__)

FEED_UPDATES_URL = "https://bandcamp.com/fan_dash_feed_updates"
COLLECTION_SUMMARY_URL = "https://bandcamp.com/api/fan/2/collection_summary"
NEW_RELEASE_STORY_TYPES = frozenset({"nr", "np"})
DEFAULT_MAX_RELEASES = 120
MAX_FEED_PAGES = 12
FOLLOWING_FEED_TAB = "following_feed"
FOLLOWING_FEED_DEFAULT_STEM = "New from Following"


@dataclass
class FeedRelease:
    url: str
    title: str = ""
    artist: str = ""
    cover_art_url: Optional[str] = None
    story_type: str = ""
    story_date: Optional[int] = None


def digest_release_kind_label(release: FeedRelease) -> str:
    """User-facing kind under the artist in Following Digest.

    Bandcamp's feed only tags stories as ``nr`` (new release page) or ``np`` (new track page).
    Many singles still ship as ``/album/…`` pages, so the feed cannot tell Album vs Single vs
    Pre-order without a separate tralbum fetch — we label from story type + URL path only.
    """
    story = str(getattr(release, "story_type", "") or "").strip().lower()
    url = str(getattr(release, "url", "") or "").lower()
    if story == "np" or "/track/" in url:
        return "Track"
    if story == "nr" or "/album/" in url:
        return "Album"
    return "Release"


class FeedFetchError(Exception):
    """Raised when the fan feed cannot be loaded (auth, network, or bad payload)."""


def _coerce_int(value: Any) -> Optional[int]:
    try:
        if value is None or value == "":
            return None
        return int(value)
    except (TypeError, ValueError):
        return None


def _normalize_release_url(url: str) -> str:
    s = (url or "").strip()
    if not s:
        return ""
    if s.startswith("//"):
        s = "https:" + s
    s = s.split("#", 1)[0].split("?", 1)[0].rstrip("/")
    return s


def resolve_fan_id(cookie_header: str, *, timeout: float = 20.0) -> int:
    """Resolve the signed-in fan_id via ``/api/fan/2/collection_summary``."""
    if not (cookie_header or "").strip():
        raise FeedFetchError("not signed in")
    headers = {
        "Accept": "application/json, text/javascript, */*; q=0.01",
        "Cookie": cookie_header,
        "Referer": "https://bandcamp.com/",
        "X-Requested-With": "XMLHttpRequest",
    }
    req = urllib.request.Request(COLLECTION_SUMMARY_URL, headers=headers, method="GET")
    try:
        with bandcamp_urlopen(req, timeout=timeout) as resp:
            body = resp.read().decode("utf-8", errors="replace")
    except urllib.error.HTTPError as e:
        if e.code in (401, 403):
            raise FeedFetchError("not signed in") from e
        raise FeedFetchError(f"collection summary HTTP {e.code}") from e
    except urllib.error.URLError as e:
        raise FeedFetchError(f"collection summary network error: {e}") from e
    try:
        data = json.loads(body)
    except json.JSONDecodeError as e:
        raise FeedFetchError("collection summary returned non-JSON") from e
    if not isinstance(data, dict):
        raise FeedFetchError("collection summary returned unexpected payload")
    if data.get("error") or data.get("error_message"):
        msg = data.get("error_message") or data.get("error") or "Bandcamp rejected the request"
        raise FeedFetchError(str(msg))
    fan_id = _coerce_int(data.get("fan_id"))
    if not fan_id:
        raise FeedFetchError("could not determine fan_id (try signing in again)")
    return fan_id


def _post_feed_updates(
    cookie_header: str,
    fan_id: int,
    older_than: int,
    *,
    timeout: float = 25.0,
) -> dict:
    form = urllib.parse.urlencode(
        {"fan_id": str(int(fan_id)), "older_than": str(int(older_than))}
    ).encode("utf-8")
    headers = {
        "Content-Type": "application/x-www-form-urlencoded; charset=UTF-8",
        "Accept": "application/json, text/javascript, */*; q=0.01",
        "Cookie": cookie_header,
        "Origin": "https://bandcamp.com",
        "Referer": "https://bandcamp.com/",
        "X-Requested-With": "XMLHttpRequest",
    }
    req = urllib.request.Request(FEED_UPDATES_URL, data=form, headers=headers, method="POST")
    try:
        with bandcamp_urlopen(req, timeout=timeout) as resp:
            raw = resp.read().decode("utf-8", errors="replace")
    except urllib.error.HTTPError as e:
        if e.code in (401, 403):
            raise FeedFetchError("not signed in") from e
        raise FeedFetchError(f"feed HTTP {e.code}") from e
    except urllib.error.URLError as e:
        raise FeedFetchError(f"feed network error: {e}") from e
    try:
        data = json.loads(raw)
    except json.JSONDecodeError as e:
        raise FeedFetchError("feed returned non-JSON (Client Challenge or HTML?)") from e
    if not isinstance(data, dict):
        raise FeedFetchError("feed returned unexpected payload")
    if data.get("error") or data.get("error_message"):
        msg = data.get("error_message") or data.get("error") or "Bandcamp rejected the feed request"
        text = str(msg)
        if "logged in" in text.lower() or "must be" in text.lower():
            raise FeedFetchError("not signed in")
        raise FeedFetchError(text)
    return data


def _story_to_release(entry: dict) -> Optional[FeedRelease]:
    if not isinstance(entry, dict):
        return None
    story_type = str(entry.get("story_type") or "").strip().lower()
    if story_type not in NEW_RELEASE_STORY_TYPES:
        return None
    url = _normalize_release_url(str(entry.get("item_url") or ""))
    if not url or "bandcamp.com" not in url.lower():
        return None
    if "/album/" not in url.lower() and "/track/" not in url.lower():
        return None
    title = str(entry.get("item_title") or "").strip()
    artist = str(entry.get("band_name") or "").strip()
    art = entry.get("item_art_url")
    if isinstance(art, str) and art.strip():
        cover = art.strip()
        if cover.startswith("//"):
            cover = "https:" + cover
    else:
        cover = None
    story_date = _coerce_int(entry.get("story_date"))
    return FeedRelease(
        url=url,
        title=title,
        artist=artist,
        cover_art_url=cover,
        story_type=story_type,
        story_date=story_date,
    )


def collect_following_feed_releases(
    cookie_header: str,
    *,
    fan_id: Optional[int] = None,
    max_releases: int = DEFAULT_MAX_RELEASES,
    max_pages: int = MAX_FEED_PAGES,
    stop_at_norm_urls: Optional[set] = None,
    normalize_url: Optional[Callable[[str], Optional[str]]] = None,
    should_cancel: Optional[Callable[[], bool]] = None,
    progress: Optional[Callable[[str], None]] = None,
    on_page: Optional[Callable[[list[FeedRelease]], None]] = None,
) -> tuple[list[FeedRelease], str]:
    """Fetch new-release stories from the fan feed (newest first).

    ``stop_at_norm_urls`` stops paging when a known release appears (newest-first
    feed) so callers can skip re-downloading titles already in cache.

    ``on_page`` is invoked with the cumulative new-release list after each page
    (and when the limit is hit) for progressive UI updates.

    Returns ``(releases, stop_reason)`` where ``stop_reason`` is one of
    ``ok``, ``cancelled``, ``limit``, ``anchor``, ``exhausted``.
    """
    if not (cookie_header or "").strip():
        raise FeedFetchError("not signed in")
    should_cancel = should_cancel or (lambda: False)
    progress = progress or (lambda _m: None)
    max_releases = max(1, int(max_releases or DEFAULT_MAX_RELEASES))
    max_pages = max(1, int(max_pages or MAX_FEED_PAGES))
    stop_norms = {n for n in (stop_at_norm_urls or set()) if n}

    def _norm(u: str) -> Optional[str]:
        if normalize_url is not None:
            try:
                return normalize_url(u)
            except Exception:
                return None
        return _normalize_release_url(u).lower() or None

    def _emit_page() -> None:
        if on_page is None:
            return
        try:
            on_page(list(out))
        except Exception:
            logger.debug("feed on_page callback failed", exc_info=True)

    resolved_fan_id = int(fan_id) if fan_id else 0
    if not resolved_fan_id:
        progress("Resolving Bandcamp account…")
        resolved_fan_id = resolve_fan_id(cookie_header)

    older_than = int(time.time())
    out: list[FeedRelease] = []
    seen: set[str] = set()
    stop_reason = "exhausted"

    for page in range(max_pages):
        if should_cancel():
            return out, "cancelled"
        progress(f"Loading feed page {page + 1}…\n\n{len(out)} new release(s) so far")
        data = _post_feed_updates(cookie_header, resolved_fan_id, older_than)
        stories = data.get("stories") if isinstance(data.get("stories"), dict) else {}
        entries = stories.get("entries") if isinstance(stories, dict) else None
        if not isinstance(entries, list) or not entries:
            stop_reason = "exhausted"
            break

        hit_anchor = False
        page_dates: list[int] = []
        page_added = 0
        for entry in entries:
            if should_cancel():
                return out, "cancelled"
            rel = _story_to_release(entry)
            if rel is None:
                continue
            if rel.story_date:
                page_dates.append(rel.story_date)
            key = _norm(rel.url)
            if not key:
                continue
            if key in stop_norms:
                hit_anchor = True
                break
            if key in seen:
                continue
            seen.add(key)
            out.append(rel)
            page_added += 1
            if len(out) >= max_releases:
                _emit_page()
                return out, "limit"

        if page_added:
            _emit_page()

        if hit_anchor:
            return out, "anchor"

        oldest = _coerce_int(stories.get("oldest_story_date")) if isinstance(stories, dict) else None
        if oldest is None and page_dates:
            oldest = min(page_dates)
        if oldest is None or oldest >= older_than:
            stop_reason = "exhausted"
            break
        older_than = oldest
        stop_reason = "ok"

    return out, stop_reason


def feed_releases_to_playlist_entries(releases: list[FeedRelease]) -> list[dict]:
    """Convert feed releases to playlist row dicts (url + optional display/cover)."""
    entries: list[dict] = []
    for rel in releases or []:
        url = _normalize_release_url(rel.url)
        if not url:
            continue
        row: dict[str, Any] = {"url": url}
        if rel.artist and rel.title:
            row["display_text"] = f"{rel.artist} - {rel.title}"
        elif rel.title:
            row["display_text"] = rel.title
        elif rel.artist:
            row["display_text"] = rel.artist
        if rel.cover_art_url:
            row["cover_art_url"] = rel.cover_art_url
        entries.append(row)
    return entries


DIGEST_CACHE_TTL_SEC = 3 * 60 * 60  # 3 hours — startup popup can reuse a recent fetch
DIGEST_OPEN_CACHE_TTL_SEC = 1 * 60 * 60  # 1 hour — manual open auto-refreshes if older
DIGEST_CACHE_FILENAME = "_following_feed_digest_cache.json"
DIGEST_DEFAULT_LIMIT = 40


def feed_releases_to_dicts(releases: list[FeedRelease]) -> list[dict]:
    """Serialize releases for digest UI / disk cache."""
    out: list[dict] = []
    for rel in releases or []:
        out.append(
            {
                "url": rel.url,
                "title": rel.title,
                "artist": rel.artist,
                "cover_art_url": rel.cover_art_url,
                "story_type": rel.story_type,
                "story_date": rel.story_date,
            }
        )
    return out


def feed_dicts_to_releases(rows: list[dict]) -> list[FeedRelease]:
    out: list[FeedRelease] = []
    for row in rows or []:
        if not isinstance(row, dict):
            continue
        url = _normalize_release_url(str(row.get("url") or ""))
        if not url:
            continue
        out.append(
            FeedRelease(
                url=url,
                title=str(row.get("title") or ""),
                artist=str(row.get("artist") or ""),
                cover_art_url=(str(row["cover_art_url"]).strip() if row.get("cover_art_url") else None),
                story_type=str(row.get("story_type") or ""),
                story_date=_coerce_int(row.get("story_date")),
            )
        )
    return out


def digest_cache_path(app_root: Any) -> "Path":
    from pathlib import Path

    return Path(app_root) / DIGEST_CACHE_FILENAME


def _digest_wishlist_url_key(url: str) -> str:
    return (url or "").strip().split("#")[0].split("?")[0].rstrip("/").lower()


def _read_digest_cache_dict(app_root: Any) -> dict:
    from pathlib import Path

    path = Path(app_root) / DIGEST_CACHE_FILENAME
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError, TypeError):
        return {}
    return data if isinstance(data, dict) else {}


def _write_digest_cache_dict(app_root: Any, data: dict) -> None:
    from pathlib import Path

    path = Path(app_root) / DIGEST_CACHE_FILENAME
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(data, indent=1), encoding="utf-8")
        tmp.replace(path)
    except OSError as e:
        logger.debug("digest cache save failed: %s", e)


def load_digest_wishlist_map(app_root: Any) -> dict[str, bool]:
    """URL→wishlisted overrides remembered by Digest (survives reload; ignores feed TTL)."""
    data = _read_digest_cache_dict(app_root)
    raw = data.get("wishlisted")
    if not isinstance(raw, dict):
        return {}
    out: dict[str, bool] = {}
    for url, flag in raw.items():
        key = _digest_wishlist_url_key(str(url))
        if key:
            out[key] = bool(flag)
    return out


def update_digest_wishlist_map(app_root: Any, updates: dict[str, bool]) -> None:
    """Merge wishlist overrides into the digest cache file without dropping feed rows."""
    if not updates:
        return
    data = _read_digest_cache_dict(app_root)
    if not data:
        data = {"saved_at": time.time(), "releases": []}
    wl = data.get("wishlisted")
    if not isinstance(wl, dict):
        wl = {}
    for url, flag in updates.items():
        key = _digest_wishlist_url_key(str(url))
        if key:
            wl[key] = bool(flag)
    data["wishlisted"] = wl
    _write_digest_cache_dict(app_root, data)


def load_digest_cache(
    app_root: Any,
    *,
    max_age_sec: float = DIGEST_CACHE_TTL_SEC,
    allow_stale: bool = False,
) -> Optional[tuple[list[FeedRelease], float]]:
    """Return ``(releases, saved_at)`` if the cache is usable; else None.

    When ``allow_stale`` is True, age is ignored so the UI can show the last
    known list immediately while a background refresh runs.
    """
    data = _read_digest_cache_dict(app_root)
    if not data:
        return None
    saved_at = data.get("saved_at")
    try:
        saved_at_f = float(saved_at)
        age = time.time() - saved_at_f
    except (TypeError, ValueError):
        return None
    if age < 0:
        return None
    if not allow_stale and age > float(max_age_sec):
        return None
    rows = data.get("releases")
    if not isinstance(rows, list) or not rows:
        return None
    releases = feed_dicts_to_releases(rows)
    if not releases:
        return None
    return releases, saved_at_f


def load_digest_cache_fan_id(app_root: Any) -> Optional[int]:
    """Return a previously saved fan_id from the digest cache, if any."""
    data = _read_digest_cache_dict(app_root)
    return _coerce_int(data.get("fan_id")) if data else None


def merge_digest_releases(
    newer: list[FeedRelease],
    baseline: list[FeedRelease],
    *,
    limit: int = DIGEST_DEFAULT_LIMIT,
) -> list[FeedRelease]:
    """Prepend newly fetched releases onto a cached baseline (URL-deduped)."""
    out: list[FeedRelease] = []
    seen: set[str] = set()
    for rel in list(newer or []) + list(baseline or []):
        key = _normalize_release_url(rel.url).lower()
        if not key or key in seen:
            continue
        seen.add(key)
        out.append(rel)
        if len(out) >= max(1, int(limit or DIGEST_DEFAULT_LIMIT)):
            break
    return out


def save_digest_cache(app_root: Any, releases: list[FeedRelease], *, fan_id: Optional[int] = None) -> None:
    existing = _read_digest_cache_dict(app_root)
    wishlisted = existing.get("wishlisted") if isinstance(existing.get("wishlisted"), dict) else {}
    payload = {
        "saved_at": time.time(),
        "fan_id": fan_id,
        "releases": feed_releases_to_dicts(releases),
        "wishlisted": wishlisted,
    }
    _write_digest_cache_dict(app_root, payload)
