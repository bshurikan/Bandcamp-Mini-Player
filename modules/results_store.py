"""Qt-free SQLite results store shared by the GUI (reader) and the enrichment helper (writer).

This is the Phase-1 deliverable of the background-helper plan (see
``docs/PLAN_helper-process-architecture.md`` §5). It defines the durable contract between whoever
*produces* enrichment (in-process today, a child process in Phase 2) and the GUI that *consumes* it:

  * ``enrichment``  — one row per normalized release URL; the producer upserts resolved fields, the
                      GUI polls ``fetch_updated_since`` and routes each changed row through its
                      existing coalesced row-refresh path.
  * ``work_queue``  — durable backlog so a producer restart resumes cleanly.
  * ``helper_status`` — a single heartbeat row so the GUI can detect a dead/stalled producer.

Design rules:
  * **WAL mode** so a writer process and a reader process never block each other.
  * **Single writer process** (the architecture's golden rule). The store is still safe for a
    concurrent reader, and ``busy_timeout`` covers brief checkpoint overlaps.
  * The read cursor is ``updated_at`` (epoch ms). To make ``WHERE updated_at > :last_seen`` lossless
    even under sub-millisecond write bursts, the writer forces ``updated_at`` to be **strictly
    monotonic per process** (bump to ``last + 1`` on collisions). With one writer this guarantees
    the GUI never misses or double-applies a change.
  * No Qt, no GUI state — runs headless in a subprocess.

The join key (``norm_url``) MUST be produced by ``modules.enrich_core.match_key`` /
``modules.utils.canonical_bandcamp_match_url`` so it is byte-identical to the GUI's
``PlaylistManager.get_normalized_url_for_match``.
"""

from __future__ import annotations

import json
import logging
import sqlite3
import time
from typing import Any, Iterable, Optional

logger = logging.getLogger(__name__)

SCHEMA_VERSION = 1

# Work-kind bitmask (mirrors plan §5 work_queue.kinds).
KIND_META = 1
KIND_THUMB = 2
KIND_ARTIST_BIO = 4
KIND_SEARCH = 8
KIND_ALL = KIND_META | KIND_THUMB | KIND_ARTIST_BIO | KIND_SEARCH

# enrichment.state values.
STATE_PENDING = "pending"
STATE_DONE = "done"
STATE_ERROR = "error"
STATE_NONE_CONFIRMED = "none_confirmed"

# Columns the producer may upsert (besides norm_url / updated_at, which are managed here).
_ENRICHMENT_COLUMNS = (
    "display_text",
    "cover_art_url",
    "thumbnail_path",
    "cover_path",
    "artist",
    "artist_thumb_key",
    "artist_bio_image_url",
    "search_json",
    "tralbum_source",
    "state",
    "error",
)

_SCHEMA = """
CREATE TABLE IF NOT EXISTS enrichment (
    norm_url             TEXT PRIMARY KEY,
    display_text         TEXT,
    cover_art_url        TEXT,
    thumbnail_path       TEXT,
    cover_path           TEXT,
    artist               TEXT,
    artist_thumb_key     TEXT,
    artist_bio_image_url TEXT,
    search_json          TEXT,
    tralbum_source       TEXT,
    state                TEXT,
    updated_at           INTEGER,
    error                TEXT
);
CREATE INDEX IF NOT EXISTS idx_enrichment_updated ON enrichment(updated_at);

CREATE TABLE IF NOT EXISTS work_queue (
    norm_url    TEXT PRIMARY KEY,
    url         TEXT,
    priority    INTEGER,
    kinds       INTEGER,
    enqueued_at INTEGER
);
CREATE INDEX IF NOT EXISTS idx_work_priority ON work_queue(priority, enqueued_at);

CREATE TABLE IF NOT EXISTS helper_status (
    id           INTEGER PRIMARY KEY CHECK (id = 1),
    pid          INTEGER,
    state        TEXT,
    queue_depth  INTEGER,
    heartbeat_at INTEGER
);

CREATE TABLE IF NOT EXISTS meta (
    key   TEXT PRIMARY KEY,
    value TEXT
);
"""


def now_ms() -> int:
    """Current wall-clock time in epoch milliseconds."""
    return int(time.time() * 1000)


class ResultsStore:
    """Thin SQLite wrapper for the enrichment results contract. Qt-free, WAL, single-writer.

    Open with :meth:`connect` (or use as a context manager). Producers call the writer methods;
    the GUI calls :meth:`fetch_updated_since` on a timer and :meth:`read_status` for health.
    """

    def __init__(self, db_path, *, busy_timeout_ms: int = 5000):
        self.db_path = str(db_path)
        self._busy_timeout_ms = int(busy_timeout_ms)
        self._conn: Optional[sqlite3.Connection] = None
        # Strictly-monotonic per-process write clock so updated_at never ties under a write burst.
        self._last_write_ms = 0

    # ----- lifecycle -------------------------------------------------------

    def connect(self) -> "ResultsStore":
        if self._conn is not None:
            return self
        conn = sqlite3.connect(self.db_path, timeout=self._busy_timeout_ms / 1000.0)
        conn.row_factory = sqlite3.Row
        conn.execute(f"PRAGMA busy_timeout={self._busy_timeout_ms}")
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA synchronous=NORMAL")
        conn.executescript(_SCHEMA)
        conn.execute(
            "INSERT INTO meta(key, value) VALUES('schema_version', ?) "
            "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
            (str(SCHEMA_VERSION),),
        )
        conn.commit()
        self._conn = conn
        # Resume the monotonic write clock past anything already on disk.
        row = conn.execute("SELECT MAX(updated_at) AS m FROM enrichment").fetchone()
        if row is not None and row["m"] is not None:
            self._last_write_ms = max(self._last_write_ms, int(row["m"]))
        return self

    def close(self) -> None:
        if self._conn is not None:
            try:
                self._conn.commit()
            except Exception:
                pass
            try:
                self._conn.close()
            except Exception:
                pass
            self._conn = None

    def __enter__(self) -> "ResultsStore":
        return self.connect()

    def __exit__(self, *exc) -> None:
        self.close()

    @property
    def conn(self) -> sqlite3.Connection:
        if self._conn is None:
            raise RuntimeError("ResultsStore not connected; call connect() first")
        return self._conn

    def _next_write_ms(self) -> int:
        ts = now_ms()
        if ts <= self._last_write_ms:
            ts = self._last_write_ms + 1
        self._last_write_ms = ts
        return ts

    # ----- writer (producer) ----------------------------------------------

    def upsert_enrichment(
        self,
        norm_url: str,
        *,
        state: Optional[str] = STATE_DONE,
        search: Optional[dict] = None,
        **fields: Any,
    ) -> int:
        """Insert or merge an enrichment row; returns the assigned ``updated_at`` (epoch ms).

        Only the columns you pass are written — unspecified columns keep their existing value, so a
        thumbnail resolve and a later display-text resolve for the same URL merge rather than clobber.
        Pass ``search=<dict>`` to store structured search fields (serialized to ``search_json``).
        ``state`` defaults to 'done'; pass ``state=None`` to leave the existing state untouched.
        """
        norm = (norm_url or "").strip()
        if not norm:
            raise ValueError("upsert_enrichment requires a non-empty norm_url")
        payload: dict[str, Any] = {}
        for col in _ENRICHMENT_COLUMNS:
            if col in fields and fields[col] is not None:
                payload[col] = fields[col]
        if search is not None:
            payload["search_json"] = json.dumps(search, ensure_ascii=False)
        if state is not None:
            payload["state"] = state
        ts = self._next_write_ms()
        payload["updated_at"] = ts

        cols = list(payload.keys())
        placeholders = ", ".join("?" for _ in cols)
        col_list = ", ".join(cols)
        # On conflict, update only the columns we supplied (plus updated_at), leaving the rest intact.
        update_clause = ", ".join(f"{c}=excluded.{c}" for c in cols)
        sql = (
            f"INSERT INTO enrichment (norm_url, {col_list}) VALUES (?, {placeholders}) "
            f"ON CONFLICT(norm_url) DO UPDATE SET {update_clause}"
        )
        params = [norm] + [payload[c] for c in cols]
        self.conn.execute(sql, params)
        self.conn.commit()
        return ts

    def set_state(self, norm_url: str, state: str, *, error: Optional[str] = None) -> int:
        """Set just the state (and optional error) for a URL; returns the new ``updated_at``."""
        return self.upsert_enrichment(norm_url, state=state, error=error)

    def enqueue_work(self, items: Iterable[dict]) -> int:
        """Add/merge work items. Each item: {norm_url, url, priority?, kinds?}. Returns count written.

        Re-enqueuing an existing URL keeps the highest priority (lowest number) and ORs the kinds, so
        a 'prioritize visible' message can upgrade a backlog item without losing requested work.
        """
        rows = []
        for it in items or []:
            norm = (it.get("norm_url") or "").strip()
            if not norm:
                continue
            rows.append(
                (
                    norm,
                    (it.get("url") or "").strip() or None,
                    int(it.get("priority", 2)),
                    int(it.get("kinds", KIND_ALL)),
                    now_ms(),
                )
            )
        if not rows:
            return 0
        self.conn.executemany(
            "INSERT INTO work_queue (norm_url, url, priority, kinds, enqueued_at) "
            "VALUES (?, ?, ?, ?, ?) "
            "ON CONFLICT(norm_url) DO UPDATE SET "
            "url=COALESCE(excluded.url, work_queue.url), "
            "priority=MIN(work_queue.priority, excluded.priority), "
            "kinds=(work_queue.kinds | excluded.kinds)",
            rows,
        )
        self.conn.commit()
        return len(rows)

    def bump_work_to_front(
        self, norm_urls: Iterable[str], *, priority: Optional[int] = None
    ) -> int:
        """Move queued items toward the front of their priority band (lower ``enqueued_at``).

        Re-enqueue via :meth:`enqueue_work` does not refresh ``enqueued_at`` on conflict, so a URL
        queued early in a library sweep stays behind thousands of later priority-0 rows. Job A uses
        this during an active tracked run so the last few albums of *this* run are not stuck at
        ``M-2`` while unrelated backlog drains first.
        """
        keys = [u for u in (norm_urls or []) if u]
        if not keys:
            return 0
        p_params: list = []
        p_filter = ""
        if priority is not None:
            p_filter = " WHERE priority <= ?"
            p_params = [int(priority)]
        row = self.conn.execute(
            f"SELECT MIN(enqueued_at) AS m FROM work_queue{p_filter}",
            p_params,
        ).fetchone()
        base = int(row["m"] if row and row["m"] is not None else now_ms())
        updated = 0
        for i, norm in enumerate(keys):
            # Stagger so the first URL in *keys* is frontmost among the bumped batch.
            ts = base - (len(keys) - i)
            if priority is not None:
                cur = self.conn.execute(
                    "UPDATE work_queue SET enqueued_at = ?, priority = MIN(priority, ?) "
                    "WHERE norm_url = ?",
                    (ts, int(priority), norm),
                )
            else:
                cur = self.conn.execute(
                    "UPDATE work_queue SET enqueued_at = ? WHERE norm_url = ?",
                    (ts, norm),
                )
            if cur.rowcount:
                updated += int(cur.rowcount)
        if updated:
            self.conn.commit()
        return updated

    def stale_work_norms(
        self,
        norm_urls: Iterable[str],
        *,
        priority: Optional[int] = None,
        front_window: int = 32,
    ) -> list[str]:
        """Return queued norms whose ``enqueued_at`` is behind the front of their priority band.

        Used by Job A straggler bumping so we only reorder URLs that are actually stuck behind
        fresher spread-enqueue batches, not every still-missing album on every heartbeat.
        """
        keys = [u for u in (norm_urls or []) if u]
        if not keys:
            return []
        p_params: list = []
        p_filter = ""
        if priority is not None:
            p_filter = " WHERE priority <= ?"
            p_params = [int(priority)]
        row = self.conn.execute(
            f"SELECT MIN(enqueued_at) AS m FROM work_queue{p_filter}",
            p_params,
        ).fetchone()
        if not row or row["m"] is None:
            return []
        cutoff = int(row["m"]) + max(0, int(front_window))
        stale: list[str] = []
        if priority is not None:
            for norm in keys:
                r = self.conn.execute(
                    "SELECT enqueued_at FROM work_queue WHERE norm_url = ? AND priority <= ?",
                    (norm, int(priority)),
                ).fetchone()
                if r is not None and int(r["enqueued_at"]) > cutoff:
                    stale.append(norm)
        else:
            for norm in keys:
                r = self.conn.execute(
                    "SELECT enqueued_at FROM work_queue WHERE norm_url = ?",
                    (norm,),
                ).fetchone()
                if r is not None and int(r["enqueued_at"]) > cutoff:
                    stale.append(norm)
        return stale

    def next_work(self, limit: int = 32, *, max_priority: Optional[int] = None) -> list[dict]:
        """Return up to ``limit`` highest-priority queued items (does not remove them)."""
        if max_priority is None:
            cur = self.conn.execute(
                "SELECT norm_url, url, priority, kinds, enqueued_at FROM work_queue "
                "ORDER BY priority ASC, enqueued_at ASC LIMIT ?",
                (int(limit),),
            )
        else:
            cur = self.conn.execute(
                "SELECT norm_url, url, priority, kinds, enqueued_at FROM work_queue "
                "WHERE priority <= ? ORDER BY priority ASC, enqueued_at ASC LIMIT ?",
                (int(max_priority), int(limit)),
            )
        return [dict(r) for r in cur.fetchall()]

    def delete_work(self, norm_urls: Iterable[str]) -> int:
        """Remove completed work items by normalized URL. Returns rows deleted."""
        keys = [(u,) for u in (norm_urls or []) if u]
        if not keys:
            return 0
        cur = self.conn.executemany("DELETE FROM work_queue WHERE norm_url = ?", keys)
        self.conn.commit()
        return cur.rowcount if cur.rowcount is not None else len(keys)

    def purge_satisfied_work(self, *, install_root) -> int:
        """Remove work_queue rows whose requested kinds are already satisfied on disk.

        Stale rows accumulate when enrichment completes but the row was not deleted (crash,
        restart mid-batch, or rows queued before a prior run finished). Bulk purge on helper
        startup avoids walking thousands of no-op items every session.
        """
        from pathlib import Path

        from modules.enrich_core import work_kinds_satisfied

        root = Path(install_root)
        rows = self.conn.execute("SELECT norm_url, kinds FROM work_queue").fetchall()
        to_delete: list[str] = []
        for row in rows:
            norm = (row["norm_url"] or "").strip()
            if not norm:
                continue
            kinds = int(row["kinds"] or KIND_ALL)
            try:
                existing = self.get_enrichment(norm)
            except Exception:
                existing = None
            remaining = kinds & ~work_kinds_satisfied(
                kinds, existing, install_root=root
            )
            if remaining == 0:
                to_delete.append(norm)
        if not to_delete:
            return 0
        return self.delete_work(to_delete)

    def work_depth(self) -> int:
        row = self.conn.execute("SELECT COUNT(*) AS c FROM work_queue").fetchone()
        return int(row["c"]) if row else 0

    def search_work_depth(self, *, max_priority: int = 1) -> int:
        """Queued items that include Job A search/meta work (ignores thumb-only backlog)."""
        kinds = KIND_META | KIND_SEARCH
        row = self.conn.execute(
            "SELECT COUNT(*) AS c FROM work_queue "
            "WHERE priority <= ? AND (kinds & ?) != 0",
            (int(max_priority), int(kinds)),
        ).fetchone()
        return int(row["c"]) if row else 0

    def heartbeat(
        self, *, pid: Optional[int] = None, state: str = "alive", queue_depth: Optional[int] = None
    ) -> int:
        """Write the producer heartbeat row; returns the heartbeat timestamp (epoch ms)."""
        ts = now_ms()
        depth = self.work_depth() if queue_depth is None else int(queue_depth)
        self.conn.execute(
            "INSERT INTO helper_status (id, pid, state, queue_depth, heartbeat_at) "
            "VALUES (1, ?, ?, ?, ?) "
            "ON CONFLICT(id) DO UPDATE SET pid=excluded.pid, state=excluded.state, "
            "queue_depth=excluded.queue_depth, heartbeat_at=excluded.heartbeat_at",
            (pid, state, depth, ts),
        )
        self.conn.commit()
        return ts

    # ----- reader (GUI) ----------------------------------------------------

    @staticmethod
    def _row_to_dict(row: sqlite3.Row) -> dict:
        d = dict(row)
        raw = d.pop("search_json", None)
        if raw:
            try:
                d["search"] = json.loads(raw)
            except Exception:
                d["search"] = None
        else:
            d["search"] = None
        return d

    def fetch_updated_since(self, last_seen_ms: int, *, limit: int = 256) -> tuple[list[dict], int]:
        """Return (rows, new_cursor) for enrichment rows changed after ``last_seen_ms``.

        Rows are ordered by ``updated_at`` ascending and limited to ``limit``. ``new_cursor`` is the
        max ``updated_at`` returned (or ``last_seen_ms`` when nothing changed), so the caller advances
        its cursor and the next poll resumes exactly where this one stopped. Because the writer keeps
        ``updated_at`` strictly monotonic, a ``> last_seen`` window can never split a tie.
        Each row's ``search_json`` is parsed into a ``search`` dict.
        """
        cur = self.conn.execute(
            "SELECT * FROM enrichment WHERE updated_at > ? ORDER BY updated_at ASC LIMIT ?",
            (int(last_seen_ms or 0), int(limit)),
        )
        rows = [self._row_to_dict(r) for r in cur.fetchall()]
        new_cursor = rows[-1]["updated_at"] if rows else int(last_seen_ms or 0)
        return rows, int(new_cursor)

    def get_enrichment(self, norm_url: str) -> Optional[dict]:
        norm = (norm_url or "").strip()
        if not norm:
            return None
        row = self.conn.execute(
            "SELECT * FROM enrichment WHERE norm_url = ?", (norm,)
        ).fetchone()
        return self._row_to_dict(row) if row is not None else None

    def read_status(self) -> Optional[dict]:
        row = self.conn.execute(
            "SELECT pid, state, queue_depth, heartbeat_at FROM helper_status WHERE id = 1"
        ).fetchone()
        return dict(row) if row is not None else None

    def enrichment_count(self) -> int:
        row = self.conn.execute("SELECT COUNT(*) AS c FROM enrichment").fetchone()
        return int(row["c"]) if row else 0

    def latest_cursor(self) -> int:
        """Return the current max ``updated_at`` (0 when empty).

        A fresh reader seeds its cursor with this so it streams only rows produced *after* it started,
        instead of replaying the entire persistent backlog (which the GUI already loaded from its own
        metadata store) and re-applying thousands of redundant UI updates on startup.
        """
        row = self.conn.execute("SELECT MAX(updated_at) AS m FROM enrichment").fetchone()
        return int(row["m"]) if row and row["m"] is not None else 0
