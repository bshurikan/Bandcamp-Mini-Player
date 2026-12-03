"""Parse desktop Bandcamp HTML ``data-tralbum`` JSON into shared tracklist extract rows."""

from __future__ import annotations

import html as html_module
import json
import logging
import re
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from typing import Any, Optional
from urllib.parse import urljoin, urlparse

from modules.bandcamp_http import bandcamp_urlopen
from modules.bandcamp_tracklist_extract import normalize_track_duration
from modules.utils import (
    _normalize_album_display_text,
    _sanitize_track_button_text,
    read_http_body_capped,
)

logger = logging.getLogger(__name__)

_rate_limit_lock = threading.Lock()
_rate_limit_until: float = 0.0
_rate_limit_backoff_sec: float = 45.0

# Web-engine (embedded Chromium) 429 observation. Chromium surfaces a rate-limited subresource as a
# burst of console messages (one per failed request) and never exposes the ``Retry-After`` header to
# us, so we debounce: collapse a burst into a single header-less cooldown note. Without this, each
# console line would re-enter the escalating backoff (×1.5) and over-inflate the pause from one event.
_webengine_429_lock = threading.Lock()
_webengine_429_last_note_ts: float = 0.0
_WEBENGINE_429_DEBOUNCE_SEC = 30.0

# Shared client-side request pacer (token bucket) across ALL blocking Bandcamp API/HTML request
# pipelines (enrichment, metadata/thumbnail prefetch, artist-thumb piggyback). Each pipeline used
# to pace itself independently, so when several overlapped (e.g. startup thumbnail batch + piggyback
# + facet warmup) the aggregate request rate spiked and tripped Bandcamp's IP-based 429s. A single
# shared bucket caps the *combined* steady-state rate so it stays under the throttle threshold while
# still allowing a small burst. Only blocking worker-thread fetches consume tokens; the Qt async
# image/CDN downloads (f4.bcbits.com) are not gated here.
_request_bucket_lock = threading.Lock()
_REQUEST_BUCKET_RATE = 2.0       # tokens refilled per second (sustained aggregate request rate)
_REQUEST_BUCKET_CAPACITY = 3.0   # max burst of back-to-back requests before pacing kicks in
# "Slow" pacing for long backfills. Bandcamp throttles by *cumulative* request volume (a 429 lands
# after ~75 hits even when evenly spaced), so when a deep backlog (100s of URLs) is draining we drop
# the shared rate to ~1 req / 2s to stay under that cap far longer. Restored once the backlog clears.
_REQUEST_BUCKET_SLOW_RATE = 0.5
_REQUEST_BUCKET_SLOW_CAPACITY = 1.0
_request_bucket_slow = False
_request_bucket_tokens: float = _REQUEST_BUCKET_CAPACITY
_request_bucket_last: float = 0.0  # monotonic timestamp of last refill (0 = uninitialized)
# Independent subsystems (backfill, enrichment, …) can each request slow pacing; the effective rate
# is slow while ANY source wants it. This lets a large auto/manual enrich run pace itself like a
# backfill on huge libraries without clobbering the backfill's own toggle (and vice versa).
_pacing_slow_sources: set[str] = set()

# Process is shutting down: makes every shared wait bail immediately and stops NEW blocking fetches
# from starting, so worker threads (enrichment, metadata/thumbnail backfill) unwind promptly on close
# instead of lingering on the global pacer or a fresh request.
_network_shutdown = threading.Event()


def bandcamp_begin_network_shutdown() -> None:
    """Signal all shared Bandcamp request paths to stand down (app shutdown). Idempotent, any thread."""
    _network_shutdown.set()


def bandcamp_network_shutdown_requested() -> bool:
    return _network_shutdown.is_set()


def bandcamp_set_request_pacing_slow(active: bool, *, source: str = "backfill") -> None:
    """Request (or release) slow pacing for *source*; effective slow = any active source.

    Idempotent per source; safe to call from any thread. Used by the thumbnail/metadata backfill and
    by large enrichment runs so a deep request backlog doesn't trip Bandcamp's cumulative-volume 429.
    Each caller must balance its own ``True``/``False`` for a given *source* (the backfill toggles a
    single ``"backfill"`` source by level; enrich uses a per-run source string)."""
    global _request_bucket_slow, _request_bucket_tokens
    with _request_bucket_lock:
        if bool(active):
            _pacing_slow_sources.add(source)
        else:
            _pacing_slow_sources.discard(source)
        new_slow = bool(_pacing_slow_sources)
        if new_slow == _request_bucket_slow:
            return
        _request_bucket_slow = new_slow
        cap = _REQUEST_BUCKET_SLOW_CAPACITY if new_slow else _REQUEST_BUCKET_CAPACITY
        if _request_bucket_tokens > cap:
            _request_bucket_tokens = cap
    logger.debug(
        "[Bandcamp] request pacing slow=%s sources=%s", new_slow, sorted(_pacing_slow_sources)
    )
    try:
        from modules.bandcamp_shared_budget import enabled as _shared_enabled
        from modules.bandcamp_shared_budget import set_pacing_slow as _shared_slow

        if _shared_enabled():
            _shared_slow(bool(active), source=source)
    except Exception:
        pass


def bandcamp_is_request_pacing_slow() -> bool:
    try:
        from modules.bandcamp_shared_budget import enabled as _shared_enabled
        from modules.bandcamp_shared_budget import is_pacing_slow as _shared_is_slow

        if _shared_enabled() and _shared_is_slow():
            return True
    except Exception:
        pass
    with _request_bucket_lock:
        return _request_bucket_slow


def bandcamp_acquire_request_slot(*, should_stop: Optional[Any] = None, max_wait: float = 30.0) -> bool:
    """Block until a shared request token is available, then consume it.

    Paces the aggregate Bandcamp request rate across pipelines to stay under the IP 429 threshold.
    Sleeps in short, cancellable slices. *should_stop* is an optional zero-arg callable polled while
    waiting; when it returns truthy the wait aborts and no token is consumed (returns ``False``).
    Returns ``True`` once a token was taken (or after *max_wait* as a safety valve so a fetch never
    stalls indefinitely)."""
    try:
        from modules.bandcamp_shared_budget import acquire_request_slot as _shared_acquire
        from modules.bandcamp_shared_budget import enabled as _shared_enabled

        if _shared_enabled():
            return _shared_acquire(should_stop=should_stop, max_wait=max_wait)
    except Exception:
        pass
    global _request_bucket_tokens, _request_bucket_last
    if _network_shutdown.is_set():
        return False
    deadline = time.monotonic() + max(0.0, max_wait)
    poll = 0.05
    while True:
        if _network_shutdown.is_set():
            return False
        if should_stop is not None:
            try:
                if should_stop():
                    return False
            except Exception:
                pass
        with _request_bucket_lock:
            rate = _REQUEST_BUCKET_SLOW_RATE if _request_bucket_slow else _REQUEST_BUCKET_RATE
            cap = _REQUEST_BUCKET_SLOW_CAPACITY if _request_bucket_slow else _REQUEST_BUCKET_CAPACITY
            now = time.monotonic()
            if _request_bucket_last <= 0.0:
                _request_bucket_last = now
            elapsed = now - _request_bucket_last
            if elapsed > 0:
                _request_bucket_tokens = min(cap, _request_bucket_tokens + elapsed * rate)
                _request_bucket_last = now
            if _request_bucket_tokens >= 1.0:
                _request_bucket_tokens -= 1.0
                return True
            needed = (1.0 - _request_bucket_tokens) / max(0.01, rate)
        if now >= deadline:
            # Safety valve: don't stall a fetch forever; take a (possibly negative) token and go.
            with _request_bucket_lock:
                _request_bucket_tokens -= 1.0
            return True
        time.sleep(min(poll, max(0.0, needed), max(0.0, deadline - now)))


def bandcamp_rate_limited() -> bool:
    try:
        from modules.bandcamp_shared_budget import enabled as _shared_enabled
        from modules.bandcamp_shared_budget import rate_limited as _shared_rl

        if _shared_enabled() and _shared_rl():
            return True
    except Exception:
        pass
    with _rate_limit_lock:
        return time.monotonic() < _rate_limit_until


def bandcamp_rate_limit_remaining_sec() -> float:
    try:
        from modules.bandcamp_shared_budget import enabled as _shared_enabled
        from modules.bandcamp_shared_budget import rate_limit_remaining_sec as _shared_rem

        if _shared_enabled():
            rem = float(_shared_rem() or 0.0)
            if rem > 0:
                return rem
    except Exception:
        pass
    with _rate_limit_lock:
        return max(0.0, _rate_limit_until - time.monotonic())


def _parse_retry_after(value: Any) -> Optional[float]:
    """Parse an HTTP ``Retry-After`` value (delta-seconds or HTTP-date) into seconds-from-now."""
    if value is None:
        return None
    try:
        s = str(value).strip()
    except Exception:
        return None
    if not s:
        return None
    try:
        return float(int(s))
    except ValueError:
        pass
    try:
        from email.utils import parsedate_to_datetime
        import datetime as _dt

        dt = parsedate_to_datetime(s)
        if dt is None:
            return None
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=_dt.timezone.utc)
        delta = (dt - _dt.datetime.now(_dt.timezone.utc)).total_seconds()
        return max(0.0, delta)
    except Exception:
        return None


def _http_error_retry_after(exc: BaseException) -> Optional[str]:
    """Best-effort read of the ``Retry-After`` header from a urllib HTTPError."""
    try:
        headers = getattr(exc, "headers", None)
        if headers is not None:
            return headers.get("Retry-After")
    except Exception:
        pass
    return None


def bandcamp_note_rate_limit(
    *,
    code: Optional[int] = None,
    exc: Optional[BaseException] = None,
    retry_after: Any = None,
) -> None:
    """Extend shared cooldown after Bandcamp HTTP 429.

    When the server sends a ``Retry-After`` header (*retry_after*), honor it precisely (clamped to
    a sane ceiling) instead of the fixed escalating client backoff — this keeps pauses as short as
    Bandcamp actually wants while still seeding the escalating fallback for any header-less 429s.
    """
    is_429 = code == 429
    if not is_429 and isinstance(exc, urllib.error.HTTPError):
        is_429 = exc.code == 429
    if not is_429:
        return
    if retry_after is None and exc is not None:
        retry_after = _http_error_retry_after(exc)
    ra = _parse_retry_after(retry_after)
    global _rate_limit_until, _rate_limit_backoff_sec
    wait = 0.0
    with _rate_limit_lock:
        now = time.monotonic()
        if ra is not None and ra > 0:
            wait = min(600.0, max(1.0, ra))
            _rate_limit_until = max(_rate_limit_until, now + wait)
            _rate_limit_backoff_sec = min(300.0, max(45.0, wait * 1.5))
            logger.debug("[Bandcamp] rate limit — honoring Retry-After %.0fs", wait)
        else:
            wait = min(300.0, max(45.0, _rate_limit_backoff_sec))
            _rate_limit_until = max(_rate_limit_until, now + wait)
            _rate_limit_backoff_sec = min(300.0, wait * 1.5)
            logger.debug("[Bandcamp] rate limit — pausing %.0fs", wait)
    if wait > 0:
        try:
            from modules.bandcamp_shared_budget import enabled as _shared_enabled
            from modules.bandcamp_shared_budget import note_rate_limit as _shared_note

            if _shared_enabled():
                _shared_note(wait_sec=wait, backoff_sec=_rate_limit_backoff_sec)
        except Exception:
            pass


def bandcamp_note_webengine_rate_limit(source_url: str = "") -> bool:
    """Feed a 429 observed by the embedded web engine into the shared cooldown (debounced).

    The embedded Chromium player and the ``urllib`` enrichment/prefetch clients share only the
    user's public IP, so a playback-triggered 429 means enrichment should also stand down. The
    web engine never gives us the response ``Retry-After`` header, so this seeds the header-less
    escalating fallback in :func:`bandcamp_note_rate_limit`.

    Debounced to one note per :data:`_WEBENGINE_429_DEBOUNCE_SEC`: a single rate-limited page load
    emits many 429 console lines, and forwarding each would multiply the backoff (×1.5 per call)
    and inflate the cooldown from one event. Returns True if this call actually armed the cooldown.
    """
    global _webengine_429_last_note_ts
    now = time.monotonic()
    with _webengine_429_lock:
        if (now - _webengine_429_last_note_ts) < _WEBENGINE_429_DEBOUNCE_SEC:
            return False
        _webengine_429_last_note_ts = now
    logger.info(
        "[Bandcamp] web-engine 429 observed%s; arming shared cooldown so enrichment stands down",
        f" ({source_url})" if source_url else "",
    )
    bandcamp_note_rate_limit(code=429)
    return True


def bandcamp_clear_rate_limit_backoff() -> None:
    global _rate_limit_backoff_sec
    with _rate_limit_lock:
        _rate_limit_backoff_sec = 45.0


def bandcamp_rate_limit_sleep_if_needed(
    *, max_wait: float = 180.0, should_stop: Optional[Any] = None
) -> bool:
    """Sleep until the shared rate-limit window passes. Returns True if we slept.

    *should_stop* is an optional zero-arg callable polled between short sleep slices; when it
    returns truthy the sleep aborts early. This keeps long (45-300s) rate-limit cooldowns
    cancellable so a user "Cancel" during enrichment is honored within ~0.25s instead of
    blocking on a single multi-second ``time.sleep``.
    """
    waited = False
    poll = 0.25
    while True:
        if _network_shutdown.is_set():
            return waited
        if should_stop is not None:
            try:
                if should_stop():
                    return waited
            except Exception:
                pass
        remaining = bandcamp_rate_limit_remaining_sec()
        if remaining <= 0:
            return waited
        chunk = min(remaining, max(0.5, max_wait))
        # Sleep in small slices so should_stop() can break out of long cooldowns promptly.
        slept = 0.0
        while slept < chunk:
            if _network_shutdown.is_set():
                return True
            if should_stop is not None:
                try:
                    if should_stop():
                        return True
                except Exception:
                    pass
            time.sleep(min(poll, chunk - slept))
            slept += poll
            waited = True
        if remaining <= chunk:
            return waited


def bandcamp_rate_limit_status_message() -> Optional[str]:
    remaining = bandcamp_rate_limit_remaining_sec()
    if remaining <= 0:
        return None
    return f"Bandcamp rate limit - pausing {int(remaining) + 1}s…"


_DESKTOP_FETCH_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
)


def desktop_bandcamp_user_agent() -> str:
    return _DESKTOP_FETCH_UA


def extract_tralbum_json_from_html(html_text: str) -> Optional[dict]:
    """Return parsed ``data-tralbum`` JSON from desktop release HTML, or None."""
    if not html_text or not isinstance(html_text, str):
        return None
    m = re.search(
        r'<script[^>]*\bdata-tralbum=(["\'])([\s\S]*?)\1',
        html_text,
        re.IGNORECASE,
    )
    if not m:
        return None
    raw = html_module.unescape(m.group(2)).strip()
    if not raw:
        return None
    try:
        data = json.loads(raw)
    except json.JSONDecodeError:
        logger.debug("[Tracklist prefetch] data-tralbum JSON parse failed")
        return None
    return data if isinstance(data, dict) else None


def _trackinfo_array(tralbum: dict) -> list:
    ti = tralbum.get("trackinfo")
    if isinstance(ti, list) and ti:
        return [x for x in ti if isinstance(x, dict)]
    tracks = tralbum.get("tracks")
    if isinstance(tracks, list) and tracks:
        return [x for x in tracks if isinstance(x, dict)]
    return []


def _page_path_kind(page_url: str) -> str:
    base = (page_url or "").split("#")[0].split("?")[0].lower()
    if "/track/" in base:
        return "track"
    if "/album/" in base:
        return "album"
    return ""


def _track_title(item: dict, index: int) -> str:
    for key in ("title", "track_title", "name"):
        val = item.get(key)
        if val is not None and str(val).strip():
            return str(val).strip()
    return f"Track {index + 1}"


def trackinfo_stream_url(item: dict) -> Optional[str]:
    """Resolve a playable MP3 URL from tralbum trackinfo / mobile ``tracks`` row.

    Desktop HTML often uses ``file: {"mp3-128": "//..."}``. Mobile API rows frequently put the
    same dict under ``streaming_url`` (or a bare string URL). Native playback and UI playability
    must agree on this shape.
    """
    if not isinstance(item, dict):
        return None
    for key in ("streaming_url", "file"):
        files = item.get(key)
        if isinstance(files, dict) and files:
            url = files.get("mp3-128")
            if not (isinstance(url, str) and url.strip()):
                url = next(
                    (v for v in files.values() if isinstance(v, str) and v.strip()),
                    None,
                )
            if isinstance(url, str) and url.strip():
                url = url.strip()
                return "https:" + url if url.startswith("//") else url
        elif isinstance(files, str) and files.strip():
            url = files.strip()
            return "https:" + url if url.startswith("//") else url
    return None


def _trackinfo_is_playable(item: dict, duration_str: Optional[str]) -> bool:
    """True only when the row has a real stream (or explicit streaming), not purchase-only."""
    if not isinstance(item, dict):
        return False
    if duration_str in ("00:00", "0:00", "00:01", "0:01"):
        return False
    streaming = item.get("streaming")
    if streaming is False or streaming == 0:
        return False
    if trackinfo_stream_url(item):
        return True
    # No stream file → unplayable (preorder / purchase-only / video-only).
    return False


def _track_row_url(item: dict, page_url: str, index: int, kind: str) -> Optional[str]:
    for key in ("title_link", "track_link", "url", "track_url"):
        val = item.get(key)
        if isinstance(val, str) and val.strip():
            return urljoin(page_url, val.strip())
    if kind == "track":
        base = (page_url or "").split("#")[0].split("?")[0]
        return base or None
    slug = item.get("track_slug") or item.get("slug")
    if isinstance(slug, str) and slug.strip() and kind == "album":
        try:
            p = urlparse(page_url)
            root = f"{p.scheme or 'https'}://{p.netloc}"
            album_path = (p.path or "").rstrip("/")
            if "/album/" in album_path.lower():
                return f"{root}{album_path}/track/{slug.strip()}"
        except Exception:
            pass
    return None


def tracks_from_tralbum_json(tralbum: Any, page_url: str) -> list[dict]:
    """Build ``TRACKLIST_EXTRACT_JS``-compatible rows from tralbum JSON."""
    if not isinstance(tralbum, dict):
        return []
    page_url = (page_url or "").strip()
    kind = _page_path_kind(page_url)
    trackinfo = _trackinfo_array(tralbum)
    if not trackinfo and kind == "track":
        current = tralbum.get("current")
        if isinstance(current, dict):
            trackinfo = [current]
    if not trackinfo:
        return []

    out: list[dict] = []
    for index, item in enumerate(trackinfo):
        if not isinstance(item, dict):
            continue
        duration_raw = item.get("duration")
        if duration_raw is None:
            duration_raw = item.get("length")
        duration_norm = normalize_track_duration(duration_raw)
        duration_str = duration_norm if duration_norm else ""
        title = _track_title(item, index)
        data_num = item.get("track_num") or item.get("track_number") or (index + 1)
        try:
            data_num_str = str(int(data_num))
        except (TypeError, ValueError):
            data_num_str = str(index + 1)
        row = {
            "index": index,
            "title": title,
            "dataNum": data_num_str,
            "isPlayable": _trackinfo_is_playable(item, duration_str or None),
            "duration": duration_str,
            "trackInfo": None,
            "url": _track_row_url(item, page_url, index, kind),
        }
        out.append(row)
    return out


def tracklist_from_desktop_html(html_text: str, page_url: str) -> list[dict]:
    """Parse desktop HTML and return normalized track rows (may be empty)."""
    tralbum = extract_tralbum_json_from_html(html_text)
    if not tralbum:
        return []
    return tracks_from_tralbum_json(tralbum, page_url)


def _artist_from_tralbum(tralbum: dict) -> str:
    def _pick(val: Any) -> str:
        if isinstance(val, str) and val.strip():
            return val.strip()
        if isinstance(val, dict):
            for key in ("name", "title", "artist", "band_name"):
                nested = val.get(key)
                if isinstance(nested, str) and nested.strip():
                    return nested.strip()
        return ""

    for key in ("artist", "band_name", "artist_name", "publisher"):
        picked = _pick(tralbum.get(key))
        if picked:
            return picked
    band = tralbum.get("band")
    picked = _pick(band)
    if picked:
        return picked
    current = tralbum.get("current")
    if isinstance(current, dict):
        for key in ("artist", "band_name", "artist_name", "publisher"):
            picked = _pick(current.get(key))
            if picked:
                return picked
        picked = _pick(current.get("band"))
        if picked:
            return picked
    return ""


def _current_type_is_album(current: dict) -> bool:
    ctype = str(current.get("type") or "").strip().lower()
    return ctype in ("a", "album")


def _album_title_from_tralbum(tralbum: dict, page_url: str) -> str:
    kind = _page_path_kind(page_url)
    current = tralbum.get("current")
    if not isinstance(current, dict):
        current = {}
    for key in ("album_title", "album_name", "package_title"):
        for src in (tralbum, current):
            if not isinstance(src, dict):
                continue
            val = src.get(key)
            if isinstance(val, str) and val.strip():
                return val.strip()
    if kind == "album" or _current_type_is_album(current):
        title = current.get("title")
        if isinstance(title, str) and title.strip():
            return title.strip()
    return ""


def _track_fields_from_tralbum(tralbum: dict, page_url: str) -> tuple[str, Optional[int]]:
    kind = _page_path_kind(page_url)
    current = tralbum.get("current")
    if not isinstance(current, dict):
        current = {}
    trackinfo = _trackinfo_array(tralbum)
    if kind == "track":
        if current:
            title = _track_title(current, 0)
            num = current.get("track_num") or current.get("track_number")
            try:
                return title, int(num) if num is not None else 1
            except (TypeError, ValueError):
                return title, 1
        if trackinfo:
            item = trackinfo[0]
            num = item.get("track_num") or item.get("track_number") or 1
            try:
                return _track_title(item, 0), int(num)
            except (TypeError, ValueError):
                return _track_title(item, 0), 1
        return "", None
    if trackinfo:
        item = trackinfo[0]
        num = item.get("track_num") or item.get("track_number") or 1
        try:
            return _track_title(item, 0), int(num)
        except (TypeError, ValueError):
            return _track_title(item, 0), 1
    if current and not _current_type_is_album(current):
        title = _track_title(current, 0)
        num = current.get("track_num") or current.get("track_number")
        try:
            return title, int(num) if num is not None else None
        except (TypeError, ValueError):
            return title, None
    return "", None


def nav_metadata_from_tralbum_json(tralbum: Any, page_url: str) -> dict:
    """Album/artist/track labels for nav buttons (playback-poll compatible keys).

  On album pages only album/artist are returned — track label is chosen by autoplay
  (resume / first track) once the tracklist is ready, not from ``trackinfo[0]``.

  On ``/track/`` singles the album nav button uses the track title (Bandcamp
  ``.tralbum-name`` / DOM poll ``album`` field), formatted as ``Track by Artist``.
    """
    if not isinstance(tralbum, dict):
        return {}
    kind = _page_path_kind(page_url)
    artist = _artist_from_tralbum(tralbum)
    out: dict = {}
    if artist:
        out["artist"] = artist
    if kind == "track":
        track, track_number = _track_fields_from_tralbum(tralbum, page_url)
        if track:
            out["track"] = track
            out["album"] = track
        if track_number is not None:
            out["trackNumber"] = track_number
    else:
        album = _album_title_from_tralbum(tralbum, page_url)
        if album:
            out["album"] = album
    return out


def format_nav_album_button_text(album: str, artist: str) -> Optional[str]:
    album_n = _normalize_album_display_text((album or "").strip())
    artist_n = _normalize_album_display_text((artist or "").strip())
    if album_n and artist_n:
        return _normalize_album_display_text(f"{album_n} by {artist_n}")
    if album_n:
        return album_n
    if artist_n:
        return artist_n
    return None


def bandcamp_search_tag_label(raw: Any) -> str:
    """Human-readable tag name from Bandcamp tralbum tag objects or legacy saved strings."""
    if raw is None:
        return ""
    if isinstance(raw, dict):
        name = (raw.get("name") or raw.get("norm_name") or "").strip()
        return name
    s = str(raw).strip()
    if not s:
        return ""
    if s.startswith("{"):
        try:
            import ast

            parsed = ast.literal_eval(s)
            if isinstance(parsed, dict):
                return bandcamp_search_tag_label(parsed)
        except (ValueError, SyntaxError, TypeError):
            pass
    return s


def bandcamp_search_tags_from_raw(tags_raw: Any) -> list[str]:
    """Normalize tralbum tags/keywords to plain label strings (deduped, order preserved)."""
    raw_list: list[Any] = []
    if isinstance(tags_raw, list):
        raw_list = tags_raw
    elif isinstance(tags_raw, str) and tags_raw.strip():
        raw_list = [t.strip() for t in re.split(r"[,;]", tags_raw) if t.strip()]
    out: list[str] = []
    seen: set[str] = set()
    for raw in raw_list:
        label = bandcamp_search_tag_label(raw)
        if not label:
            continue
        key = label.lower()
        if key in seen:
            continue
        seen.add(key)
        out.append(label)
    return out


def search_fields_from_tralbum_json(tralbum: Any, page_url: str) -> dict:
    """Structured search metadata from tralbum JSON (no extra network)."""
    if not isinstance(tralbum, dict):
        return {}
    nav = nav_metadata_from_tralbum_json(tralbum, page_url)
    out: dict = {}
    artist = (nav.get("artist") or "").strip()
    album = (nav.get("album") or "").strip()
    if artist:
        out["artist"] = artist
    if album:
        out["album"] = album
    release_date = ""
    current = tralbum.get("current")
    if not isinstance(current, dict):
        current = {}
    for key in ("publish_date", "release_date", "synthetic_release_date", "album_release_date"):
        for src in (tralbum, current):
            if not isinstance(src, dict):
                continue
            val = src.get(key)
            if val is not None and str(val).strip():
                release_date = str(val).strip()
                break
        if release_date:
            break
    if release_date:
        out["release_date"] = release_date
        year_m = re.search(r"\b(19|20)\d{2}\b", release_date)
        if year_m:
            out["year"] = year_m.group(0)
    tags_raw = tralbum.get("tags")
    if tags_raw is None:
        tags_raw = tralbum.get("keywords")
    tags = bandcamp_search_tags_from_raw(tags_raw)
    if tags:
        out["tags"] = tags
    trackinfo = _trackinfo_array(tralbum)
    track_titles: list[str] = []
    for index, item in enumerate(trackinfo or []):
        if isinstance(item, dict):
            title = _track_title(item, index)
            if title:
                track_titles.append(title)
    if track_titles:
        out["tracks"] = track_titles
    rows = tracks_from_tralbum_json(tralbum, page_url)
    track_refs: list[dict] = []
    for row in rows:
        if not isinstance(row, dict):
            continue
        title = (row.get("title") or "").strip()
        if not title:
            continue
        track_refs.append({"title": title, "url": (row.get("url") or "").strip() or None})
    if track_refs:
        out["track_refs"] = track_refs
    return out


ARTIST_THUMB_NONE_KEY = "__none__"
ARTIST_THUMB_NONE_FILENAME = "__none__.jpg"


def artist_thumb_key_is_none(cache_key: str) -> bool:
    """True when the artist deliberately has no Bandcamp bio image (placeholder row)."""
    return (cache_key or "").strip() == ARTIST_THUMB_NONE_KEY


def artist_thumb_cache_key(image_url: str) -> str:
    """Disk cache key for artist_bio/{key}.jpg (MD5 of image URL)."""
    import hashlib

    return hashlib.md5((image_url or "").strip().encode("utf-8")).hexdigest()


def _legacy_artist_bio_image_url(html: str) -> str:
    """Best-effort bio image URL via the original loose patterns (used only as a 'found' fallback)."""
    patterns = (
        r'class="[^"]*artists-bio-pic[^"]*"[^>]*>\s*<img[^>]+(?:src|data-src)="([^"]+)"',
        r'id="artist-profile"[\s\S]{0,6000}?<img[^>]+(?:src|data-src)="([^"]+)"',
        r'class="[^"]*bio-pic[^"]*"[\s\S]{0,3000}?<img[^>]+(?:src|data-src)="([^"]+)"',
    )
    for pattern in patterns:
        match = re.search(pattern, html, re.I)
        if not match:
            continue
        url = html_module.unescape((match.group(1) or "").strip())
        if url and not url.lower().startswith("data:"):
            return url
    return ""


def artist_bio_image_lookup_from_bandcamp_html(html: str):
    """Locate the artist bio image in Bandcamp album/artist HTML (no JS) as a tri-state.

    Returns ``(img_url, absence)``:
      * ``(url, False)`` – a bio image was found.
      * ``("", True)``   – the bio container was located and *definitively* has no image, so it is
                           safe to confirm a permanent ``__none__`` placeholder.
      * ``("", None)``   – inconclusive: the bio structure wasn't found, or image-bearing markup was
                           present but couldn't be parsed. Callers MUST NOT mint a permanent
                           placeholder here — the artist must stay retryable so an unrecognized or
                           changed layout can never freeze an artist that actually has a bio pic.
    """
    if not html:
        return "", None

    # Locate the artist bio section. '#bio-container' is the standard signed-out container;
    # '#artist-profile' is an older variant.
    start = html.find('id="bio-container"')
    if start == -1:
        start = html.find('id="artist-profile"')
    if start == -1:
        # No recognizable bio structure: try the legacy patterns purely to *find* an image, but
        # never claim a definitive absence from a page whose layout we don't understand.
        url = _legacy_artist_bio_image_url(html)
        return (url, False) if url else ("", None)

    # Bound the search to the slice before the first reliable post-image anchor, so we never pick up
    # an unrelated <img> from elsewhere on the page. These anchors all sit *after* the bio picture.
    end = len(html)
    for anchor in (
        'id="band-name-location"',
        'id="following-actions"',
        'signed-out-artists-bio-text',
    ):
        i = html.find(anchor, start)
        if i != -1 and i < end:
            end = i
    section = html[start:end]

    # Primary: the band-photo <img> (its src is the _21 thumbnail used as the cache key elsewhere).
    for m in re.finditer(r'<img\b[^>]*>', section, re.I):
        tag = m.group(0)
        if 'band-photo' not in tag.lower():
            continue
        src = re.search(r'(?:src|data-src)="([^"]+)"', tag, re.I)
        if src:
            url = html_module.unescape((src.group(1) or "").strip())
            if url and not url.lower().startswith("data:"):
                return url, False

    # Fallback: the popupImage lightbox href (full-size original).
    for pat in (
        r'class="[^"]*\bpopupImage\b[^"]*"[^>]*href="([^"]+)"',
        r'href="([^"]+)"[^>]*class="[^"]*\bpopupImage\b[^"]*"',
    ):
        m = re.search(pat, section, re.I)
        if m:
            url = html_module.unescape((m.group(1) or "").strip())
            if url and not url.lower().startswith("data:"):
                return url, False

    # Fallback: any <img> inside an artists-bio-pic block.
    m = re.search(
        r'class="[^"]*artists-bio-pic[^"]*"[\s\S]{0,1200}?<img[^>]+(?:src|data-src)="([^"]+)"',
        section,
        re.I,
    )
    if m:
        url = html_module.unescape((m.group(1) or "").strip())
        if url and not url.lower().startswith("data:"):
            return url, False

    # No image URL extracted. Declare a *definitive* absence only when the bio slice shows no
    # image-bearing markup at all; if such markup is present but unparsed, stay inconclusive so a
    # genuine bio pic is never frozen as '__none__'.
    low = section.lower()
    if ("<img" in low) or ("artists-bio-pic" in low) or ("popupimage" in low):
        return "", None
    return "", True


def artist_bio_image_url_from_bandcamp_html(html: str) -> str:
    """Backward-compatible wrapper: return just the bio image URL (or '')."""
    if not html:
        return ""
    url, _absence = artist_bio_image_lookup_from_bandcamp_html(html)
    return url or ""


def format_nav_track_button_text(
    track: str,
    track_number: Any = None,
    *,
    album_fallback: str = "",
) -> Optional[str]:
    track_clean = _sanitize_track_button_text(track)
    album_fallback_n = _normalize_album_display_text((album_fallback or "").strip())
    if track_number is not None and track_clean:
        try:
            track_num = int(track_number)
            return f"{track_num:02d}. {track_clean}"
        except (TypeError, ValueError):
            return f"{track_number}. {track_clean}"
    if track_clean:
        return track_clean
    if album_fallback_n:
        return album_fallback_n
    return None


def nav_metadata_from_desktop_html(html_text: str, page_url: str) -> dict:
    """Parse desktop HTML and return nav button metadata (may be empty)."""
    tralbum = extract_tralbum_json_from_html(html_text)
    if not tralbum:
        return {}
    return nav_metadata_from_tralbum_json(tralbum, page_url)


_OG_IMAGE_RE_1 = re.compile(
    r'property=["\']og:image["\'][^>]*content=["\']([^"\']+)["\']',
    re.IGNORECASE,
)
_OG_IMAGE_RE_2 = re.compile(
    r'content=["\']([^"\']+)["\'][^>]*property=["\']og:image["\']',
    re.IGNORECASE,
)
_POPUP_IMAGE_RE = re.compile(
    r'class=["\']popupImage["\'][^>]*href=["\']([^"\']+)["\']',
    re.IGNORECASE,
)
_POPUP_IMAGE_RE_2 = re.compile(
    r'href=["\']([^"\']+)["\'][^>]*class=["\']popupImage["\']',
    re.IGNORECASE,
)


def extract_popup_image_url_from_html(html_text: str) -> Optional[str]:
    """Return the main album art URL from Bandcamp's ``a.popupImage`` lightbox link, when present."""
    if not html_text or not isinstance(html_text, str):
        return None
    for pattern in (_POPUP_IMAGE_RE, _POPUP_IMAGE_RE_2):
        m = pattern.search(html_text)
        if not m:
            continue
        url = (m.group(1) or "").strip()
        if url and "bcbits.com" in url.lower():
            return url
    return None


def extract_og_image_from_html(html_text: str) -> Optional[str]:
    """Return ``og:image`` content from desktop/mobile HTML, or None."""
    if not html_text or not isinstance(html_text, str):
        return None
    m = _OG_IMAGE_RE_1.search(html_text)
    if not m:
        m = _OG_IMAGE_RE_2.search(html_text)
    if not m:
        return None
    url = (m.group(1) or "").strip()
    return url or None


def _art_id_from_tralbum(tralbum: dict) -> Optional[int]:
    current = tralbum.get("current")
    sources = [tralbum]
    if isinstance(current, dict):
        sources.append(current)
    for src in sources:
        if not isinstance(src, dict):
            continue
        for key in ("art_id", "art_id_mobile"):
            val = src.get(key)
            if val is None:
                continue
            try:
                n = int(val)
            except (TypeError, ValueError):
                continue
            if n > 0:
                return n
    return None


def bandcamp_bcbits_url_from_art_id(
    art_id: int,
    *,
    host: str = "https://f4.bcbits.com",
    fmt: int = 5,
) -> str:
    """Build a standard Bandcamp album-art ``bcbits`` URL from ``data-tralbum`` ``art_id``."""
    token = f"a{int(art_id):010d}"
    return f"{host.rstrip('/')}/img/{token}_{int(fmt)}.jpg"


def cover_art_url_from_desktop_html(html_text: str) -> Optional[str]:
    """Authoritative main cover URL from desktop HTML (``popupImage``, ``art_id``, then ``og:image``)."""
    popup = extract_popup_image_url_from_html(html_text)
    og = extract_og_image_from_html(html_text)
    tralbum = extract_tralbum_json_from_html(html_text)
    host = "https://f4.bcbits.com"
    for candidate in (popup, og):
        if candidate and "bcbits.com" in candidate.lower():
            try:
                parsed = urlparse(candidate)
                if parsed.scheme and parsed.netloc:
                    host = f"{parsed.scheme}://{parsed.netloc}"
            except Exception:
                pass
            break
    if popup:
        return popup
    if tralbum:
        art_id = _art_id_from_tralbum(tralbum)
        if art_id:
            return bandcamp_bcbits_url_from_art_id(art_id, host=host)
    if og and "bcbits.com" in og.lower():
        return og
    return og


# Shared by PlayerWindow, player widgets, and nano — prefer popup lightbox art, then square carousel slide.
BANDCAMP_COVER_ART_CAROUSEL_JS = """
(function() {
    try {
        function pickImgSrc(img) {
            if (!img) return null;
            var imgSrc = img.getAttribute('data-src') || img.getAttribute('data-lazy-src');
            if (!imgSrc) {
                var srcset = img.getAttribute('srcset');
                if (srcset) {
                    var srcsetParts = srcset.split(',').map(function(s) { return s.trim(); });
                    if (srcsetParts.length > 0) {
                        var lastEntry = srcsetParts[srcsetParts.length - 1];
                        imgSrc = lastEntry.split(/\\s+/)[0];
                    }
                }
            }
            if (!imgSrc) {
                imgSrc = img.src || img.getAttribute('src');
            }
            return imgSrc || null;
        }
        function looksLikePackageMockup(img) {
            if (!img) return true;
            var w = img.naturalWidth || img.width || 0;
            var h = img.naturalHeight || img.height || 0;
            if (w <= 0 || h <= 0) return false;
            var ratio = w / h;
            return ratio > 1.22 || ratio < 0.82;
        }
        var popup = document.querySelector('a.popupImage');
        if (popup) {
            var href = popup.getAttribute('href') || popup.href || '';
            if (href && href.indexOf('bcbits.com') >= 0) {
                return href;
            }
        }
        var albumArt = document.querySelector('#tralbum-art-carousel');
        if (!albumArt) {
            return null;
        }
        var candidates = [];
        var items = albumArt.querySelectorAll('.carousel-item');
        if (!items || !items.length) {
            items = [albumArt];
        }
        for (var i = 0; i < items.length; i++) {
            var img = items[i].querySelector('img');
            var src = pickImgSrc(img);
            if (!src || src.indexOf('bcbits.com') < 0) continue;
            var score = 0;
            if (items[i].classList && items[i].classList.contains('active')) score += 2;
            if (img && !looksLikePackageMockup(img)) score += 5;
            candidates.push({src: src, score: score});
        }
        if (candidates.length) {
            candidates.sort(function(a, b) { return b.score - a.score; });
            return candidates[0].src;
        }
        var fallback = albumArt.querySelector('img');
        return pickImgSrc(fallback);
    } catch (e) {
        return null;
    }
})();
"""


def extract_script_data_attr_json(html_text: str, attr_name: str) -> Optional[dict]:
    """Parse JSON from a ``<script>`` tag attribute (e.g. ``data-fan``, ``data-tralbum``)."""
    if not html_text or not attr_name:
        return None
    m = re.search(
        rf'<script[^>]*\b{re.escape(attr_name)}=(["\'])([\s\S]*?)\1',
        html_text,
        re.IGNORECASE,
    )
    if not m:
        return None
    raw = html_module.unescape(m.group(2)).strip()
    if not raw:
        return None
    try:
        data = json.loads(raw)
    except json.JSONDecodeError:
        logger.debug("[Fan html] JSON parse failed for %s", attr_name)
        return None
    return data if isinstance(data, dict) else None


def _purchased_hint_from_desktop_html(html_text: str) -> bool:
    """Best-effort purchased detection from server-rendered desktop HTML."""
    if not html_text:
        return False
    return bool(
        re.search(
            r'class=["\'][^"\']*\bin-your-collection\b',
            html_text,
            re.IGNORECASE,
        )
    )


def fan_state_from_desktop_html(html_text: str) -> Optional[dict]:
    """Fan menu fields from desktop release HTML (``data-fan``, follow/collect script attrs)."""
    if not html_text:
        return None
    state = {
        "logged_in": False,
        "username": None,
        "user_pic_url": None,
        "collection_url": None,
        "following": False,
        "wishlisted": False,
        "purchased": False,
    }
    got_signal = False

    fan = extract_script_data_attr_json(html_text, "data-fan")
    if fan is not None:
        got_signal = True
        if isinstance(fan.get("logged_in"), bool):
            state["logged_in"] = fan["logged_in"]
        name = fan.get("name")
        if name is not None and str(name).strip():
            state["username"] = str(name).strip()
        image_id = fan.get("image_id")
        if image_id is not None:
            try:
                state["user_pic_url"] = (
                    f"https://f4.bcbits.com/img/{str(int(image_id)).zfill(9)}_42.jpg"
                )
            except (TypeError, ValueError):
                pass

    follow = extract_script_data_attr_json(html_text, "data-band-follow-info")
    if follow is not None:
        got_signal = True
        if isinstance(follow.get("is_following"), bool):
            state["following"] = follow["is_following"]

    collect = extract_script_data_attr_json(html_text, "data-tralbum-collect-info")
    if collect is not None:
        got_signal = True
        if isinstance(collect.get("is_collected"), bool):
            state["wishlisted"] = collect["is_collected"]
        pipe = collect.get("fan_trackpipe_url")
        if pipe is not None and str(pipe).strip():
            state["collection_url"] = str(pipe).strip()

    if _purchased_hint_from_desktop_html(html_text):
        got_signal = True
        state["purchased"] = True

    if not got_signal:
        return None

    if not state["logged_in"] and (
        state["following"] or state["wishlisted"] or state["purchased"]
    ):
        state["logged_in"] = True

    return state


def fetch_desktop_release_html(
    url: str,
    timeout: float = 12.0,
    *,
    cookie_header: Optional[str] = None,
    should_stop: Optional[Any] = None,
) -> str:
    """GET release page HTML with desktop User-Agent (first ~768 KiB; grows up to a hard ceiling for
    oversized pages so the metadata blob stays reachable)."""
    if not url or not isinstance(url, str):
        raise ValueError("empty url")
    headers = {"User-Agent": desktop_bandcamp_user_agent()}
    if cookie_header:
        headers["Cookie"] = cookie_header
    req = urllib.request.Request(url.strip(), headers=headers)
    bandcamp_rate_limit_sleep_if_needed(should_stop=should_stop)
    bandcamp_acquire_request_slot(should_stop=should_stop)
    if _network_shutdown.is_set():
        return ""
    try:
        with bandcamp_urlopen(req, timeout=timeout) as response:
            raw, _truncated = read_http_body_capped(
                response, _DESKTOP_HTML_PRIMARY_BYTES, _DESKTOP_HTML_HARD_BYTES
            )
            return raw.decode("utf-8", errors="replace")
    except urllib.error.HTTPError as e:
        if e.code == 429:
            bandcamp_note_rate_limit(code=429, retry_after=_http_error_retry_after(e))
        raise


_TRALBUM_MOBILE_API = "https://bandcamp.com/api/mobile/24/tralbum_details"
_TRALBUM_INFO_API = "https://bandcamp.com/api/tralbum/2/info"
# Primary read cap (covers virtually every release) and a hard ceiling we grow to only when the
# response is genuinely larger — e.g. a release whose embedded about/credits/lyrics are bloated with
# "Zalgo" text. Without the grow, such a payload was truncated mid-JSON and failed to decode, so the
# album could never be enriched. The ceiling keeps any single response bounded.
_TRALBUM_API_MAX_BYTES = 512 * 1024
_TRALBUM_API_HARD_BYTES = 8 * 1024 * 1024
# Desktop release HTML: same strategy as the API JSON above.
_DESKTOP_HTML_PRIMARY_BYTES = 768 * 1024
_DESKTOP_HTML_HARD_BYTES = 4 * 1024 * 1024


def _coerce_positive_int(val: Any) -> Optional[int]:
    if val is None:
        return None
    try:
        n = int(val)
    except (TypeError, ValueError):
        return None
    return n if n > 0 else None


def _normalize_tralbum_type(val: Any, page_url: str) -> Optional[str]:
    if isinstance(val, str):
        raw = val.strip().lower()
        if raw in ("a", "album"):
            return "a"
        if raw in ("t", "track"):
            return "t"
    kind = _page_path_kind(page_url)
    if kind == "album":
        return "a"
    if kind == "track":
        return "t"
    return None


def tralbum_ids_from_json(tralbum: Any, page_url: str) -> Optional[dict]:
    """Extract ``band_id`` / ``tralbum_id`` / ``tralbum_type`` from ``data-tralbum`` or API JSON."""
    if not isinstance(tralbum, dict):
        return None
    current = tralbum.get("current")
    if not isinstance(current, dict):
        current = {}
    tralbum_id = _coerce_positive_int(tralbum.get("id") or current.get("id"))
    band_id = _coerce_positive_int(tralbum.get("band_id") or current.get("band_id"))
    tralbum_type = _normalize_tralbum_type(
        current.get("type") or tralbum.get("type"),
        page_url,
    )
    if band_id is None or tralbum_id is None or not tralbum_type:
        return None
    return {
        "band_id": band_id,
        "tralbum_id": tralbum_id,
        "tralbum_type": tralbum_type,
    }


def tralbum_ids_from_desktop_html(html_text: str, page_url: str) -> Optional[dict]:
    tralbum = extract_tralbum_json_from_html(html_text)
    if not tralbum:
        return None
    return tralbum_ids_from_json(tralbum, page_url)


def _tralbum_dict_shape(data: Any) -> bool:
    return isinstance(data, dict) and (
        isinstance(data.get("trackinfo"), list)
        or isinstance(data.get("current"), dict)
        or isinstance(data.get("tracks"), list)
    )


def unwrap_tralbum_api_payload(data: Any) -> Optional[dict]:
    """Normalize Bandcamp mobile / tralbum API JSON to a ``data-tralbum``-like dict."""
    if _tralbum_dict_shape(data):
        return data
    if not isinstance(data, dict):
        return None
    for key in ("results", "result", "tralbum", "item", "details"):
        inner = data.get(key)
        if _tralbum_dict_shape(inner):
            return inner
        if isinstance(inner, dict):
            for nested_key in ("tralbum", "item", "details", "results"):
                nested = inner.get(nested_key)
                if _tralbum_dict_shape(nested):
                    return nested
    return None


def _fetch_tralbum_api_json(
    api_base: str, params: dict, *, referer: str, timeout: float, should_stop: Optional[Any] = None
) -> Optional[dict]:
    query = urllib.parse.urlencode(params)
    url = f"{api_base}?{query}"
    headers = {
        "User-Agent": desktop_bandcamp_user_agent(),
        "Accept": "application/json, text/plain, */*",
    }
    if referer:
        headers["Referer"] = referer
    req = urllib.request.Request(url, headers=headers)
    bandcamp_acquire_request_slot(should_stop=should_stop)
    if _network_shutdown.is_set():
        return None
    truncated = False
    try:
        with bandcamp_urlopen(req, timeout=timeout) as response:
            raw, truncated = read_http_body_capped(
                response, _TRALBUM_API_MAX_BYTES, _TRALBUM_API_HARD_BYTES
            )
    except urllib.error.HTTPError as e:
        if e.code == 429:
            bandcamp_note_rate_limit(code=429, retry_after=_http_error_retry_after(e))
        logger.debug("[Tralbum API] fetch failed for %s (%s): %s", api_base, referer[:80], e)
        return None
    except (urllib.error.URLError, TimeoutError, OSError) as e:
        logger.debug("[Tralbum API] fetch failed for %s (%s): %s", api_base, referer[:80], e)
        return None
    try:
        data = json.loads(raw.decode("utf-8", errors="replace"))
    except json.JSONDecodeError:
        if truncated:
            logger.debug(
                "[Tralbum API] JSON decode failed for %s (%s): response exceeded %d-byte ceiling",
                api_base,
                referer[:80],
                _TRALBUM_API_HARD_BYTES,
            )
        else:
            logger.debug("[Tralbum API] JSON decode failed for %s (%s)", api_base, referer[:80])
        return None
    return data if isinstance(data, dict) else None


def fetch_tralbum_via_api(
    ids: dict,
    page_url: str,
    *,
    timeout: float = 12.0,
    should_stop: Optional[Any] = None,
) -> Optional[dict]:
    """GET release metadata from Bandcamp tralbum APIs when numeric IDs are known."""
    if not isinstance(ids, dict):
        return None
    band_id = _coerce_positive_int(ids.get("band_id"))
    tralbum_id = _coerce_positive_int(ids.get("tralbum_id"))
    tralbum_type = ids.get("tralbum_type")
    if not isinstance(tralbum_type, str):
        tralbum_type = None
    tralbum_type = (tralbum_type or "").strip().lower()
    if tralbum_type in ("album", "a"):
        tralbum_type = "a"
    elif tralbum_type in ("track", "t"):
        tralbum_type = "t"
    else:
        tralbum_type = _normalize_tralbum_type(None, page_url)
    if band_id is None or tralbum_id is None or not tralbum_type:
        return None
    referer = (page_url or "https://bandcamp.com/").strip()
    params = {
        "band_id": band_id,
        "tralbum_id": tralbum_id,
        "tralbum_type": tralbum_type,
    }
    bandcamp_rate_limit_sleep_if_needed(should_stop=should_stop)
    for api_base in (_TRALBUM_MOBILE_API, _TRALBUM_INFO_API):
        if bandcamp_rate_limited():
            break
        if should_stop is not None:
            try:
                if should_stop():
                    break
            except Exception:
                pass
        payload = _fetch_tralbum_api_json(
            api_base, params, referer=referer, timeout=timeout, should_stop=should_stop
        )
        tralbum = unwrap_tralbum_api_payload(payload) if payload else None
        if tralbum:
            logger.debug(
                "[Tralbum API] ok via %s for %s (band=%s id=%s type=%s)",
                api_base.rsplit("/", 1)[-1],
                referer[:80],
                band_id,
                tralbum_id,
                tralbum_type,
            )
            return tralbum
    return None


def cover_art_url_from_tralbum_json(tralbum: Any) -> Optional[str]:
    """Canonical cover URL from tralbum JSON (``art_id``), matching desktop HTML behavior."""
    if not isinstance(tralbum, dict):
        return None
    art_id = _art_id_from_tralbum(tralbum)
    if not art_id:
        return None
    return bandcamp_bcbits_url_from_art_id(art_id)


def tracklist_from_tralbum_json(tralbum: Any, page_url: str) -> list[dict]:
    """Build track rows from tralbum JSON (HTML or API)."""
    return tracks_from_tralbum_json(tralbum, page_url)


def fetch_release_tralbum(
    page_url: str,
    *,
    cached_ids: Optional[dict] = None,
    timeout: float = 12.0,
    should_stop: Optional[Any] = None,
) -> tuple[Optional[dict], Optional[dict], str]:
    """Fetch tralbum JSON API-first when IDs are cached, else desktop HTML.

    Returns ``(tralbum_dict, ids_dict, source)`` where ``source`` is ``api``, ``html``, or ``''``.

    *should_stop* is an optional zero-arg callable that makes the rate-limit cooldown and the shared
    request-pacer waits cancellable (so a user "Cancel" during enrichment is honored mid-fetch).
    """
    bandcamp_rate_limit_sleep_if_needed(should_stop=should_stop)
    ids = cached_ids if isinstance(cached_ids, dict) else None
    if ids:
        tralbum = fetch_tralbum_via_api(ids, page_url, timeout=timeout, should_stop=should_stop)
        if tralbum:
            bandcamp_clear_rate_limit_backoff()
            merged_ids = tralbum_ids_from_json(tralbum, page_url) or ids
            return tralbum, merged_ids, "api"
    if bandcamp_rate_limited():
        return None, ids, ""
    html_text = None
    try:
        html_text = fetch_desktop_release_html(page_url, timeout=timeout, should_stop=should_stop)
    except Exception as e:
        logger.debug("[Tralbum prefetch] HTML fetch failed for %s: %s", page_url[:80], e)
    if not html_text:
        return None, ids, ""
    tralbum = extract_tralbum_json_from_html(html_text)
    if not tralbum:
        return None, ids, ""
    bandcamp_clear_rate_limit_backoff()
    merged_ids = tralbum_ids_from_json(tralbum, page_url) or ids
    return tralbum, merged_ids, "html"
