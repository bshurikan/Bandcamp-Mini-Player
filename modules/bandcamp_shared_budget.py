"""Cross-process Bandcamp request budget stored in results.sqlite (meta row).

When the GUI and enrich_helper.exe both fetch from Bandcamp, each process used to maintain its
own in-memory token bucket and 429 cooldown — effectively doubling the aggregate rate. This module
serializes acquires and shares cooldown state via the WAL database both processes already open.

Active when :func:`set_db_path` points at ``results.sqlite`` **and** :func:`set_user_enabled` is
True (default). The GUI reads ``shared_request_budget_enabled`` from settings; the helper receives
``--no-shared-budget`` when off. When inactive, :mod:`modules.bandcamp_tralbum_prefetch` keeps the
legacy per-process in-memory limiter only.
"""

from __future__ import annotations

import json
import logging
import sqlite3
import threading
import time
from typing import Any, Optional

logger = logging.getLogger(__name__)

META_KEY = "bandcamp_request_budget"

BUCKET_RATE = 2.0
BUCKET_CAPACITY = 3.0
BUCKET_SLOW_RATE = 0.5
BUCKET_SLOW_CAPACITY = 1.0

_db_path: Optional[str] = None
_user_enabled: bool = True
_lock = threading.Lock()
_thread_local = threading.local()
_rate_limit_cache_until: float = 0.0
_rate_limit_cache_mono: float = 0.0
_RATE_LIMIT_CACHE_SEC = 0.35


def set_user_enabled(enabled: bool) -> None:
    """Toggle the shared limiter without clearing the configured db path."""
    global _user_enabled
    with _lock:
        _user_enabled = bool(enabled)


def set_db_path(path: Optional[str]) -> None:
    """Point both processes at the same results.sqlite (or None to disable the db hook)."""
    global _db_path
    with _lock:
        _db_path = str(path).strip() if path else None
        conn = getattr(_thread_local, "conn", None)
        if conn is not None:
            try:
                conn.close()
            except Exception:
                pass
        _thread_local.conn = None
        _thread_local.db_path = None


def enabled() -> bool:
    return bool(_db_path) and _user_enabled


def _default_state() -> dict:
    now = time.time()
    return {
        "tokens": float(BUCKET_CAPACITY),
        "last_refill": now,
        "slow_sources": [],
        "rate_limit_until_wall": 0.0,
        "rate_limit_backoff_sec": 45.0,
    }


def _get_conn() -> sqlite3.Connection:
    if not _db_path:
        raise RuntimeError("shared budget db path not set")
    path = _db_path
    conn = getattr(_thread_local, "conn", None)
    if conn is not None and getattr(_thread_local, "db_path", None) == path:
        return conn
    if conn is not None:
        try:
            conn.close()
        except Exception:
            pass
    conn = sqlite3.connect(path, timeout=5.0, isolation_level=None)
    conn.execute("PRAGMA busy_timeout=5000")
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute(
        "CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT)"
    )
    _thread_local.conn = conn
    _thread_local.db_path = path
    return conn


def _load_state(conn: sqlite3.Connection) -> dict:
    row = conn.execute(
        "SELECT value FROM meta WHERE key = ?", (META_KEY,)
    ).fetchone()
    if not row or not row[0]:
        return _default_state()
    try:
        data = json.loads(row[0])
    except Exception:
        return _default_state()
    if not isinstance(data, dict):
        return _default_state()
    out = _default_state()
    out.update({k: data[k] for k in out if k in data})
    if not isinstance(out.get("slow_sources"), list):
        out["slow_sources"] = []
    return out


def _save_state(conn: sqlite3.Connection, state: dict) -> None:
    payload = json.dumps(state, separators=(",", ":"))
    conn.execute(
        "INSERT INTO meta(key, value) VALUES(?, ?) "
        "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
        (META_KEY, payload),
    )


def _refill(state: dict, *, now: Optional[float] = None) -> None:
    now = time.time() if now is None else now
    slow = bool(state.get("slow_sources"))
    rate = BUCKET_SLOW_RATE if slow else BUCKET_RATE
    cap = BUCKET_SLOW_CAPACITY if slow else BUCKET_CAPACITY
    last = float(state.get("last_refill") or 0.0)
    if last <= 0.0:
        state["last_refill"] = now
        state["tokens"] = min(cap, float(state.get("tokens") or cap))
        return
    elapsed = max(0.0, now - last)
    if elapsed > 0:
        tokens = float(state.get("tokens") or 0.0)
        state["tokens"] = min(cap, tokens + elapsed * rate)
        state["last_refill"] = now


def rate_limited() -> bool:
    """True while a cross-process 429 cooldown is active."""
    global _rate_limit_cache_until, _rate_limit_cache_mono
    if not enabled():
        return False
    now_mono = time.monotonic()
    if now_mono < _rate_limit_cache_mono:
        return time.time() < _rate_limit_cache_until
    try:
        conn = _get_conn()
        state = _load_state(conn)
        until = float(state.get("rate_limit_until_wall") or 0.0)
        _rate_limit_cache_until = until
        _rate_limit_cache_mono = now_mono + _RATE_LIMIT_CACHE_SEC
        return time.time() < until
    except Exception:
        return False


def rate_limit_remaining_sec() -> float:
    if not enabled():
        return 0.0
    if rate_limited():
        return max(0.0, _rate_limit_cache_until - time.time())
    return 0.0


def note_rate_limit(*, wait_sec: float, backoff_sec: Optional[float] = None) -> None:
    """Extend the shared 429 cooldown (wall clock)."""
    if not enabled() or wait_sec <= 0:
        return
    wait = float(wait_sec)
    try:
        conn = _get_conn()
        conn.execute("BEGIN IMMEDIATE")
        try:
            state = _load_state(conn)
            now = time.time()
            state["rate_limit_until_wall"] = max(
                float(state.get("rate_limit_until_wall") or 0.0), now + wait
            )
            if backoff_sec is not None:
                state["rate_limit_backoff_sec"] = float(backoff_sec)
            _save_state(conn, state)
            conn.execute("COMMIT")
            global _rate_limit_cache_until, _rate_limit_cache_mono
            _rate_limit_cache_until = float(state["rate_limit_until_wall"])
            _rate_limit_cache_mono = time.monotonic() + _RATE_LIMIT_CACHE_SEC
        except Exception:
            try:
                conn.execute("ROLLBACK")
            except Exception:
                pass
            raise
    except Exception as exc:
        logger.debug("[SharedBudget] note_rate_limit failed: %s", exc)


def set_pacing_slow(active: bool, *, source: str = "backfill") -> None:
    if not enabled():
        return
    src = str(source or "backfill")
    try:
        conn = _get_conn()
        conn.execute("BEGIN IMMEDIATE")
        try:
            state = _load_state(conn)
            sources = set(state.get("slow_sources") or [])
            if active:
                sources.add(src)
            else:
                sources.discard(src)
            state["slow_sources"] = sorted(sources)
            _refill(state)
            cap = BUCKET_SLOW_CAPACITY if sources else BUCKET_CAPACITY
            if float(state.get("tokens") or 0.0) > cap:
                state["tokens"] = cap
            _save_state(conn, state)
            conn.execute("COMMIT")
        except Exception:
            try:
                conn.execute("ROLLBACK")
            except Exception:
                pass
            raise
    except Exception as exc:
        logger.debug("[SharedBudget] set_pacing_slow failed: %s", exc)


def is_pacing_slow() -> bool:
    if not enabled():
        return False
    try:
        conn = _get_conn()
        state = _load_state(conn)
        return bool(state.get("slow_sources"))
    except Exception:
        return False


def acquire_request_slot(
    *, should_stop: Optional[Any] = None, max_wait: float = 30.0
) -> bool:
    """Block until the cross-process token bucket grants a slot (or abort / timeout)."""
    if not enabled():
        return True
    deadline = time.time() + max(0.0, max_wait)
    poll = 0.05
    needed = poll
    while time.time() < deadline:
        if should_stop is not None:
            try:
                if should_stop():
                    return False
            except Exception:
                pass
        if rate_limited():
            rem = rate_limit_remaining_sec()
            if rem > 0:
                time.sleep(min(poll, rem, max(0.0, deadline - time.time())))
                continue
        try:
            conn = _get_conn()
            conn.execute("BEGIN IMMEDIATE")
            try:
                state = _load_state(conn)
                now = time.time()
                until = float(state.get("rate_limit_until_wall") or 0.0)
                if now < until:
                    conn.execute("ROLLBACK")
                    time.sleep(min(poll, until - now))
                    continue
                _refill(state, now=now)
                slow = bool(state.get("slow_sources"))
                rate = BUCKET_SLOW_RATE if slow else BUCKET_RATE
                cap = BUCKET_SLOW_CAPACITY if slow else BUCKET_CAPACITY
                tokens = float(state.get("tokens") or 0.0)
                if tokens >= 1.0:
                    state["tokens"] = tokens - 1.0
                    _save_state(conn, state)
                    conn.execute("COMMIT")
                    return True
                needed = (1.0 - tokens) / max(0.01, rate)
                conn.execute("ROLLBACK")
            except Exception:
                try:
                    conn.execute("ROLLBACK")
                except Exception:
                    pass
                raise
        except Exception as exc:
            logger.debug("[SharedBudget] acquire failed: %s", exc)
            return True
        time.sleep(min(poll, needed, max(0.0, deadline - time.time())))
    # Safety valve — match in-process limiter behaviour.
    try:
        conn = _get_conn()
        conn.execute("BEGIN IMMEDIATE")
        state = _load_state(conn)
        _refill(state)
        state["tokens"] = float(state.get("tokens") or 0.0) - 1.0
        _save_state(conn, state)
        conn.execute("COMMIT")
    except Exception:
        pass
    return True
