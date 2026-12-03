"""Persistent cache + parallel fetch for vanity/custom-domain → *.bandcamp.com redirects."""

from __future__ import annotations

import json
import logging
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from typing import Callable, Optional
from urllib.parse import urlparse

from modules.utils import normalize_bandcamp_page_url, resolve_http_url_redirects_to_bandcamp

logger = logging.getLogger(__name__)

VANITY_CACHE_FILE = Path(__file__).resolve().parent.parent / "bandcamp_vanity_redirect_cache.json"
VANITY_CACHE_MAX_ENTRIES = 2500
# Parallelism across *different* hosts; each host is serialized separately (see _host_semaphore).
VANITY_RESOLVE_MAX_WORKERS = 3
VANITY_RESOLVE_MAX_429_RETRIES = 4
# After this many consecutive HTTP 429s on one host, skip remaining URLs on that host for this batch.
_VANITY_HOST_429_TRIP_COUNT = 3
_VANITY_HOST_TRIP_SECONDS = 45.0
_VANITY_HOST_PACE_SEC = 0.12

_cache_lock = threading.RLock()
_cache_loaded = False
_cache: dict[str, str] = {}
_dirty = False
_host_state_lock = threading.Lock()
_host_semaphores: dict[str, threading.Semaphore] = {}
_host_consecutive_429: dict[str, int] = {}
_host_trip_until: dict[str, float] = {}


def _vanity_cache_key(url: str) -> Optional[str]:
    if not url or not isinstance(url, str):
        return None
    t = url.strip()
    if not t:
        return None
    tl = t.lower()
    if "bandcamp.com" in tl:
        return None
    if not (tl.startswith("http://") or tl.startswith("https://")):
        return None
    return normalize_bandcamp_page_url(
        t, lowercase=True, strip_query=True, strip_fragment=True
    )


def _canonical_bandcamp_release(url: str) -> Optional[str]:
    if not url:
        return None
    u = normalize_bandcamp_page_url(url, lowercase=False, strip_query=True, strip_fragment=True)
    if not u:
        return None
    ul = u.lower()
    if "bandcamp.com" not in ul:
        return None
    if "/album/" not in ul and "/track/" not in ul:
        return None
    return u


def ensure_vanity_cache_loaded() -> None:
    global _cache_loaded, _cache
    with _cache_lock:
        if _cache_loaded:
            return
        _cache_loaded = True
        if not VANITY_CACHE_FILE.is_file():
            _cache = {}
            return
        try:
            with open(VANITY_CACHE_FILE, "r", encoding="utf-8") as f:
                data = json.load(f)
            if isinstance(data, dict):
                _cache = {str(k): str(v) for k, v in data.items() if k and v}
            else:
                _cache = {}
        except Exception:
            logger.debug("vanity redirect cache load failed", exc_info=True)
            _cache = {}


def get_cached_vanity_redirect(vanity_url: str) -> Optional[str]:
    """Return cached canonical Bandcamp URL for a vanity release URL, or None on miss."""
    key = _vanity_cache_key(vanity_url)
    if not key:
        return None
    ensure_vanity_cache_loaded()
    with _cache_lock:
        hit = _cache.get(key)
    if hit:
        return _canonical_bandcamp_release(hit) or hit
    return None


def remember_vanity_redirect(vanity_url: str, bandcamp_url: str) -> None:
    """Store a successful vanity → Bandcamp mapping (no-op if not a vanity URL)."""
    key = _vanity_cache_key(vanity_url)
    canon = _canonical_bandcamp_release(bandcamp_url)
    if not key or not canon:
        return
    global _dirty
    ensure_vanity_cache_loaded()
    with _cache_lock:
        prev = _cache.get(key)
        if prev == canon:
            return
        _cache[key] = canon
        if len(_cache) > VANITY_CACHE_MAX_ENTRIES:
            drop = len(_cache) - VANITY_CACHE_MAX_ENTRIES
            for old_key in list(_cache.keys())[:drop]:
                _cache.pop(old_key, None)
        _dirty = True


def flush_vanity_cache() -> None:
    """Persist cache to disk when it changed since the last flush."""
    global _dirty
    with _cache_lock:
        if not _dirty:
            return
        to_save = dict(_cache)
        _dirty = False
    try:
        with open(VANITY_CACHE_FILE, "w", encoding="utf-8") as f:
            json.dump(to_save, f, indent=0)
    except Exception:
        logger.debug("vanity redirect cache save failed", exc_info=True)
        with _cache_lock:
            _dirty = True


def _vanity_host(url: str) -> str:
    try:
        return (urlparse((url or "").strip()).netloc or "").lower()
    except Exception:
        return ""


def _host_semaphore(host: str) -> threading.Semaphore:
    with _host_state_lock:
        sem = _host_semaphores.get(host)
        if sem is None:
            sem = threading.Semaphore(1)
            _host_semaphores[host] = sem
        return sem


def _host_is_tripped(host: str) -> bool:
    if not host:
        return False
    with _host_state_lock:
        until = _host_trip_until.get(host, 0.0)
    return time.monotonic() < until


def _note_host_resolve(host: str, *, rate_limited: bool, resolved: bool) -> None:
    if not host:
        return
    with _host_state_lock:
        if resolved:
            _host_consecutive_429[host] = 0
            return
        if not rate_limited:
            return
        n = _host_consecutive_429.get(host, 0) + 1
        _host_consecutive_429[host] = n
        if n >= _VANITY_HOST_429_TRIP_COUNT:
            _host_consecutive_429[host] = 0
            _host_trip_until[host] = time.monotonic() + _VANITY_HOST_TRIP_SECONDS
            logger.info(
                "Vanity resolve: rate-limit circuit open for %s (~%.0fs); "
                "skipping remaining URLs on this host for this import",
                host,
                _VANITY_HOST_TRIP_SECONDS,
            )


def _resolve_one_vanity(
    raw: str,
    *,
    timeout: float,
    user_agent: Optional[str],
    max_429_retries: int,
) -> Optional[str]:
    host = _vanity_host(raw)
    if _host_is_tripped(host):
        return None
    sem = _host_semaphore(host) if host else None
    if sem is not None:
        sem.acquire()
    try:
        if _host_is_tripped(host):
            return None
        outcome: dict = {}
        resolved = resolve_http_url_redirects_to_bandcamp(
            raw,
            timeout=timeout,
            user_agent=user_agent,
            max_429_retries=max_429_retries,
            use_cache=True,
            outcome=outcome,
        )
        canon = None
        if resolved:
            canon = _canonical_bandcamp_release(resolved) or resolved
        _note_host_resolve(
            host,
            rate_limited=bool(outcome.get("rate_limited")),
            resolved=bool(canon),
        )
        if host and _VANITY_HOST_PACE_SEC > 0:
            time.sleep(_VANITY_HOST_PACE_SEC)
        return canon
    finally:
        if sem is not None:
            sem.release()


def resolve_vanity_urls_parallel(
    urls: list[str],
    *,
    timeout: float = 10.0,
    user_agent: Optional[str] = None,
    max_workers: int = VANITY_RESOLVE_MAX_WORKERS,
    max_429_retries: int = VANITY_RESOLVE_MAX_429_RETRIES,
    cancel_ev: Optional[threading.Event] = None,
    on_progress: Optional[Callable[[int, int, str], None]] = None,
) -> dict[str, Optional[str]]:
    """Resolve many vanity URLs; uses disk cache and a bounded thread pool for network misses.

    Returns a map of each distinct input string (stripped) → canonical Bandcamp URL or None.
    """
    ensure_vanity_cache_loaded()
    ordered_unique: list[str] = []
    seen: set[str] = set()
    for raw in urls:
        rs = (raw or "").strip()
        if not rs or rs in seen:
            continue
        seen.add(rs)
        ordered_unique.append(rs)

    out: dict[str, Optional[str]] = {}
    pending_network: list[str] = []
    for rs in ordered_unique:
        if cancel_ev and cancel_ev.is_set():
            out[rs] = None
            continue
        cached = get_cached_vanity_redirect(rs)
        if cached:
            out[rs] = cached
        else:
            pending_network.append(rs)

    n_total = len(ordered_unique)
    n_done = len(out)
    if on_progress and n_done:
        try:
            on_progress(n_done, n_total, "")
        except Exception:
            pass

    if not pending_network or (cancel_ev and cancel_ev.is_set()):
        flush_vanity_cache()
        return out

    # Reset per-batch host trip state so one import does not inherit another's circuit.
    with _host_state_lock:
        _host_consecutive_429.clear()
        _host_trip_until.clear()

    workers = max(1, min(int(max_workers or 1), len(pending_network)))

    def _task(rs: str) -> tuple[str, Optional[str]]:
        if cancel_ev and cancel_ev.is_set():
            return rs, None
        host = _vanity_host(rs)
        if _host_is_tripped(host):
            return rs, None
        try:
            canon = _resolve_one_vanity(
                rs,
                timeout=timeout,
                user_agent=user_agent,
                max_429_retries=max_429_retries,
            )
            return rs, canon
        except Exception:
            logger.debug("vanity parallel resolve failed for %s", rs[:80], exc_info=True)
            return rs, None

    with ThreadPoolExecutor(max_workers=workers) as pool:
        futures = {pool.submit(_task, rs): rs for rs in pending_network}
        for fut in as_completed(futures):
            if cancel_ev and cancel_ev.is_set():
                break
            rs = futures[fut]
            try:
                key, canon = fut.result()
            except Exception:
                key, canon = rs, None
            out[key] = canon
            n_done += 1
            if on_progress:
                try:
                    on_progress(n_done, n_total, key)
                except Exception:
                    pass

    for rs in pending_network:
        out.setdefault(rs, None)

    flush_vanity_cache()
    return out
