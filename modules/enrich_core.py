"""Qt-free enrichment core shared by the GUI and the background helper process.

This module is the single seam through which a release URL becomes enrichment data: tralbum
fetch + parse, structured search fields, nav/display text, artist-bio image resolution, and
(Pillow-based) tiny-thumbnail generation. It composes the existing Qt-free building blocks in
``modules.utils`` and ``modules.bandcamp_tralbum_prefetch`` into a handful of high-level, plain
functions whose inputs and outputs are JSON-serializable.

HARD CONSTRAINT: no PySide6 / Qt imports anywhere in this module (directly or transitively at import
time). Everything here must run headless inside a subprocess. Image scaling uses Pillow, imported
lazily so the module still imports cleanly when Pillow is absent (the GUI keeps using QPixmap for its
own on-screen scaling; only the helper / headless regen path needs Pillow).

The GUI currently re-implements equivalent logic inline (e.g. ``PlayerWindow._resolve_artist_bio_image_url``
and ``_try_regenerate_playlist_thumbnail_from_cover_art``). Those callers can be routed through here
incrementally; keeping the behavior byte-identical is the whole point of this extraction, so the
helper and the GUI produce the same cache files and the same normalized join keys.
"""

from __future__ import annotations

import hashlib
import io
import logging
import urllib.request
from pathlib import Path
from typing import Any, Callable, Optional
from urllib.parse import urlparse

from modules.utils import (
    bandcamp_bcbits_album_art_url_with_format,
    canonical_bandcamp_match_url,
    fetch_bandcamp_page_html,
    normalize_bandcamp_page_url,
)
from modules.bandcamp_tralbum_prefetch import (
    artist_bio_image_lookup_from_bandcamp_html,
    artist_thumb_cache_key,
    cover_art_url_from_tralbum_json,
    desktop_bandcamp_user_agent,
    fetch_release_tralbum,
    format_nav_album_button_text,
    nav_metadata_from_tralbum_json,
    search_fields_from_tralbum_json,
    tralbum_ids_from_json,
)

logger = logging.getLogger(__name__)

ShouldStop = Optional[Callable[[], bool]]

# bcbits ``_<n>`` size tier requested for tiny playlist thumbnails. Mirrors
# ``PlayerWindow.PLAYLIST_THUMBNAIL_BCBITS_FORMAT``: the 160px ``_7`` tier is ~19x fewer pixels than
# the default ~700px ``_5`` and looks identical once scaled to an 18px tile.
PLAYLIST_THUMBNAIL_BCBITS_FORMAT = 7
# Hard ceiling for a cover-art download (the 160px tier is tiny; this just bounds a pathological response).
_THUMB_DOWNLOAD_MAX_BYTES = 4 * 1024 * 1024


def album_url_hash(url: str) -> Optional[str]:
    """MD5 of the normalized album/page URL — the ``thumbnails/<hash>.jpg`` cache key.

    Mirrors ``PlayerWindow._album_url_hash`` exactly (lowercase, strip query, keep fragment-strip via
    ``normalize_bandcamp_page_url`` defaults) so the helper writes to the same files the GUI reads.
    """
    try:
        key = normalize_bandcamp_page_url(url or "", lowercase=True, strip_query=True)
        if not key:
            return None
        return hashlib.md5(key.encode("utf-8")).hexdigest()
    except Exception:
        return None


def match_key(url: str) -> str:
    """Canonical normalized join key (delegates to the shared Qt-free normalizer)."""
    return canonical_bandcamp_match_url(url)


def search_metadata_complete(search) -> bool:
    """True when structured search metadata is complete (inverse of playlist entry_needs_search_enrichment)."""
    if not isinstance(search, dict) or not search:
        return False
    has_label = bool((search.get("artist") or "").strip()) or bool((search.get("album") or "").strip())
    has_tracks = bool(search.get("tracks"))
    has_track_refs = bool(search.get("track_refs"))
    has_tags = bool(search.get("tags"))
    if not has_label:
        return False
    if has_tracks and not has_track_refs:
        return False
    if not has_tracks and not has_tags:
        return False
    return True


def work_kinds_satisfied(
    kinds: int,
    existing: Optional[dict],
    *,
    install_root: Optional[Path] = None,
    thumb_dir: Optional[str] = None,
) -> int:
    """Return kind bits in *kinds* already satisfied in enrichment and/or on disk.

    Shared by the helper process (per-item skip), the GUI enqueue dedupe, and bulk
    ``work_queue`` purge on helper startup so stale rows are removed without walking them
    one-by-one each session.
    """
    from modules.results_store import KIND_ARTIST_BIO, KIND_META, KIND_SEARCH, KIND_THUMB

    if not isinstance(existing, dict):
        return 0
    root = Path(install_root) if install_root else None
    if thumb_dir:
        tdir = Path(thumb_dir)
    elif root:
        tdir = root / "thumbnails"
    else:
        tdir = None
    bio_dir = (root / "artist_bio") if root else None

    satisfied = 0
    search = existing.get("search")
    if kinds & (KIND_META | KIND_SEARCH) and search_metadata_complete(search):
        satisfied |= KIND_META | KIND_SEARCH
    if kinds & KIND_THUMB:
        tp = (existing.get("thumbnail_path") or "").strip()
        if tp and tdir is not None:
            try:
                path = Path(tp)
                if not path.is_absolute():
                    path = tdir.parent / tp
                if path.is_file():
                    satisfied |= KIND_THUMB
            except Exception:
                pass
    if kinds & KIND_ARTIST_BIO:
        from modules.bandcamp_tralbum_prefetch import artist_thumb_key_is_none

        key = (existing.get("artist_thumb_key") or "").strip()
        if key:
            if artist_thumb_key_is_none(key):
                satisfied |= KIND_ARTIST_BIO
            elif bio_dir is not None and (bio_dir / f"{key}.jpg").is_file():
                satisfied |= KIND_ARTIST_BIO
    return int(satisfied) & int(kinds)


def enrich_release(
    page_url: str,
    *,
    cached_ids: Optional[dict] = None,
    timeout: float = 12.0,
    should_stop: ShouldStop = None,
) -> dict:
    """Fetch + parse one release into a plain, JSON-serializable enrichment dict.

    Composes the existing Qt-free building blocks (API-first tralbum fetch, falling back to desktop
    HTML) with no Qt and no GUI state, so the identical code path runs in-process today and inside the
    background helper later.

    Returns a dict with keys:
      - ``ok`` (bool): True when a tralbum was fetched and parsed.
      - ``source`` (str): ``'api'``, ``'html'``, or ``''`` (nothing fetched).
      - ``ids`` (dict | None): band/tralbum ids (merged with any ``cached_ids``), reusable next time.
      - ``display_text`` (str | None): formatted ``"Album by Artist"`` for the nav button / sidebar row.
      - ``nav`` (dict): nav metadata ({album, artist, track, trackNumber, ...}).
      - ``search_fields`` (dict): structured search metadata (artist/album/year/tags/tracks/...).
      - ``cover_art_url`` (str | None): full-size cover art URL when present in the tralbum JSON.

    *should_stop* is forwarded to the fetch layer so a user "Cancel" is honored mid-request.
    """
    url = (page_url or "").strip()
    result: dict = {
        "ok": False,
        "source": "",
        "ids": cached_ids if isinstance(cached_ids, dict) else None,
        "display_text": None,
        "nav": {},
        "search_fields": {},
        "cover_art_url": None,
    }
    if not url:
        return result

    tralbum, ids, source = fetch_release_tralbum(
        url, cached_ids=cached_ids, timeout=timeout, should_stop=should_stop
    )
    if isinstance(ids, dict) and ids:
        result["ids"] = ids
    result["source"] = source or ""
    if not isinstance(tralbum, dict) or not tralbum:
        return result

    nav = nav_metadata_from_tralbum_json(tralbum, url) or {}
    search_fields = search_fields_from_tralbum_json(tralbum, url) or {}
    cover = cover_art_url_from_tralbum_json(tralbum)
    display = format_nav_album_button_text(nav.get("album") or "", nav.get("artist") or "")
    # Backfill ids from the fetched payload if the fetch layer didn't return them.
    if not isinstance(result["ids"], dict):
        merged_ids = tralbum_ids_from_json(tralbum, url)
        if isinstance(merged_ids, dict):
            result["ids"] = merged_ids

    result.update(
        ok=True,
        nav=nav,
        search_fields=search_fields,
        cover_art_url=(cover or None),
        display_text=display,
    )
    return result


def resolve_artist_bio_image(
    album_url: str,
    *,
    bio_image_url_hint: str = "",
    timeout: float = 10.0,
) -> tuple[str, bool]:
    """Resolve an artist bio image URL from a hint, the album HTML, or the artist root page.

    Qt-free mirror of ``PlayerWindow._resolve_artist_bio_image_url``. Returns ``(img_url, definitive)``.
    ``definitive`` is True only when a fetch succeeded AND the markup *definitively* showed an imageless
    bio container (safe to confirm a permanent ``__none__`` placeholder). It is False in every uncertain
    case (all fetches errored, or a fetch succeeded but the bio container / image markup couldn't be
    parsed). Callers MUST NOT cache a ``__none__`` placeholder when ``definitive`` is False, because a
    transient failure or an unrecognized layout is otherwise indistinguishable from a genuinely
    image-less bio.
    """
    hint = (bio_image_url_hint or "").strip()
    if hint:
        return hint, True
    url = (album_url or "").strip()
    if not url:
        return "", False

    any_fetch_ok = False
    saw_definitive_absence = False
    try:
        html = fetch_bandcamp_page_html(url, timeout=timeout)
        any_fetch_ok = True
        img_url, absence = artist_bio_image_lookup_from_bandcamp_html(html or "")
        if img_url:
            return img_url, True
        if absence is True:
            saw_definitive_absence = True
    except Exception as exc:
        logger.debug("[enrich_core] Album HTML fetch failed %s: %s", url[:80], exc)
    try:
        parsed = urlparse(url)
        if parsed.scheme and parsed.netloc:
            root = f"{parsed.scheme}://{parsed.netloc}/"
            html = fetch_bandcamp_page_html(root, timeout=timeout)
            any_fetch_ok = True
            img_url, absence = artist_bio_image_lookup_from_bandcamp_html(html or "")
            if img_url:
                return img_url, True
            if absence is True:
                saw_definitive_absence = True
    except Exception as exc:
        logger.debug("[enrich_core] Artist root fetch failed %s: %s", url[:80], exc)
    return "", (any_fetch_ok and saw_definitive_absence)


def _scale_image_to_thumbnail_jpeg(image_src: Any, dst_path: str, *, size: int, quality: int) -> bool:
    """Scale a Pillow-openable source (path or file-like) to a tiny JPEG. Qt-free.

    Matches the GUI's ``QPixmap.scaled(size, size, KeepAspectRatioByExpanding, SmoothTransformation)``
    followed by ``save(..., "JPG", 70)``: scale so the image *covers* the ``size × size`` box (the
    larger of the two scale factors), preserving aspect ratio with high-quality resampling, then write
    JPEG. Like ``KeepAspectRatioByExpanding``, the result is not cropped to exactly ``size × size`` —
    one dimension may exceed ``size`` for non-square art (square Bandcamp art yields ``size × size``).

    Pillow is imported lazily so this module still imports without it; returns False (logged) if Pillow
    is unavailable or the source can't be decoded.
    """
    try:
        from PIL import Image
    except Exception:
        logger.debug("[enrich_core] Pillow unavailable; cannot scale thumbnail headless")
        return False
    try:
        with Image.open(image_src) as im:
            im = im.convert("RGB")
            w, h = im.size
            if w <= 0 or h <= 0:
                return False
            scale = max(size / float(w), size / float(h))
            new_w = max(size, int(round(w * scale)))
            new_h = max(size, int(round(h * scale)))
            tiny = im.resize((new_w, new_h), Image.LANCZOS)
            tiny.save(dst_path, "JPEG", quality=quality)
        return True
    except Exception as exc:
        logger.debug("[enrich_core] thumbnail scale failed: %s", exc)
        return False


def make_thumbnail_jpeg_from_cover(
    src_path: str,
    dst_path: str,
    *,
    size: int = 18,
    quality: int = 70,
) -> bool:
    """Scale an on-disk cover image to a tiny JPEG using Pillow (Qt-free). See ``_scale_image_to_thumbnail_jpeg``."""
    return _scale_image_to_thumbnail_jpeg(src_path, dst_path, size=size, quality=quality)


def download_bytes(url: str, *, timeout: float = 12.0, max_bytes: int = _THUMB_DOWNLOAD_MAX_BYTES) -> bytes:
    """GET raw bytes with a desktop UA, bounded to ``max_bytes`` (Qt-free; used for cover-art images)."""
    if not url:
        return b""
    req = urllib.request.Request(url.strip(), headers={"User-Agent": desktop_bandcamp_user_agent()})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        data = resp.read(max_bytes + 1)
    if len(data) > max_bytes:
        data = data[:max_bytes]
    return data


def resolve_thumbnail(
    page_url: str,
    cover_art_url: Optional[str],
    thumb_dir,
    *,
    fmt: int = PLAYLIST_THUMBNAIL_BCBITS_FORMAT,
    size: int = 18,
    quality: int = 70,
    timeout: float = 12.0,
) -> Optional[str]:
    """Produce ``<thumb_dir>/<album_url_hash>.jpg`` for a release; returns the path or None. Qt-free.

    Cache-first: if the tiny thumb already exists on disk it's returned without any network. Otherwise
    the bcbits cover URL is rewritten to the small ``_<fmt>`` tier (160px by default — the same tier the
    GUI fetches), downloaded, and Pillow-scaled to ``size``. This is the GIL-heavy decode/scale work
    moved off the GUI process. ``thumb_dir`` must be the GUI's ``thumbnails/`` dir so both processes
    share one cache (the hash is identical to ``PlayerWindow._album_url_hash``).
    """
    h = album_url_hash(page_url)
    if not h:
        return None
    thumb_dir = Path(thumb_dir)
    dst = thumb_dir / f"{h}.jpg"
    if dst.is_file():
        return str(dst)
    if not cover_art_url:
        return None
    art_url = bandcamp_bcbits_album_art_url_with_format(cover_art_url, fmt)
    try:
        data = download_bytes(art_url, timeout=timeout)
    except Exception as exc:
        logger.debug("[enrich_core] cover download failed %s: %s", art_url[:80], exc)
        return None
    if not data:
        return None
    try:
        thumb_dir.mkdir(parents=True, exist_ok=True)
    except Exception:
        return None
    if _scale_image_to_thumbnail_jpeg(io.BytesIO(data), str(dst), size=size, quality=quality):
        return str(dst)
    return None


__all__ = [
    "album_url_hash",
    "match_key",
    "enrich_release",
    "resolve_artist_bio_image",
    "make_thumbnail_jpeg_from_cover",
    "resolve_thumbnail",
    "download_bytes",
    "artist_thumb_cache_key",
]
