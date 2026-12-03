"""Qt-free background enrichment helper process (Phase 2 of the helper-process plan).

Launched as a child of the GUI via ``enrich_helper.exe`` (frozen) or ``python enrich_helper.py`` /
``python -m modules.helper_main`` (dev). It owns all enrichment **network fetch + parse** — the GIL-bound work
that used to stutter the GUI — and is the **sole writer** of ``results.sqlite``. It imports no Qt.

Transport (plan §6): commands arrive as JSON-lines on **stdin**; results are delivered out-of-band
through the SQLite results store, which the GUI polls (the Phase-1 reader). Closing the GUI's end of
the pipe (or the GUI dying) yields EOF on stdin, which shuts the helper down — so there are no orphan
helpers.

Commands::

    {"cmd": "enqueue", "items": [{"url": "...", "priority": 1, "kinds": 15}]}
    {"cmd": "prioritize", "urls": ["..."], "priority": 0}
    {"cmd": "pause"}                 # foreground busy (load / autoplay / search)
    {"cmd": "resume"}
    {"cmd": "auth", "cookie_header": "..."}
    {"cmd": "shutdown"}

Run with ``python enrich_helper.py --db <path>``, ``python -m modules.helper_main --db <path>``,
or ``enrich_helper.exe --db <path>`` (see ``enrich_helper.spec``).
"""

from __future__ import annotations

import argparse
import json
import logging
import os
import queue
import sys
import threading
import time
from pathlib import Path
from typing import Any, Callable, Optional

logger = logging.getLogger("bandcamp.helper")


def helper_install_root(db_path: Optional[str] = None) -> Path:
    """App folder for thumbnails/Logs (must match the main player exe root in frozen builds)."""
    env = (os.environ.get("BANDCAMP_PLAYER_APP_ROOT") or "").strip()
    if env:
        return Path(env).resolve()
    if db_path:
        try:
            return Path(db_path).resolve().parent
        except Exception:
            pass
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent.parent


def _default_enrich_fn(url: str, *, cached_ids=None, should_stop=None) -> dict:
    from modules.enrich_core import enrich_release

    return enrich_release(url, cached_ids=cached_ids, should_stop=should_stop)


def _default_bio_fn(url: str) -> tuple[str, bool]:
    from modules.enrich_core import resolve_artist_bio_image

    return resolve_artist_bio_image(url)


class EnrichHelper:
    """The helper's runtime: a stdin command reader + a work-queue drain loop sharing one store.

    ``enrich_fn`` / ``bio_fn`` are injectable so the loop can be unit-tested without network. They
    default to the Qt-free :mod:`modules.enrich_core` functions used in production.
    """

    def __init__(
        self,
        db_path,
        *,
        enrich_fn: Optional[Callable[..., dict]] = None,
        bio_fn: Optional[Callable[[str], tuple]] = None,
        heartbeat_interval: float = 2.0,
        batch: int = 4,
        idle_sleep: float = 0.25,
    ):
        self.db_path = str(db_path)
        self._enrich_fn = enrich_fn or _default_enrich_fn
        self._bio_fn = bio_fn or _default_bio_fn
        # Shared tiny-thumbnail cache dir (app_root/thumbnails) — identical to PlayerWindow's, so the
        # GUI reads exactly what the helper writes (same md5(normalized_url).jpg key).
        self._thumb_dir = str(helper_install_root(self.db_path) / "thumbnails")
        self._heartbeat_interval = float(heartbeat_interval)
        self._batch = max(1, int(batch))
        self._idle_sleep = float(idle_sleep)

        self._store = None
        self._stop = threading.Event()
        self._paused = threading.Event()
        self._wake = threading.Event()  # nudge the loop when new work/commands arrive
        self._cookie_header = ""
        self._stdin_thread: Optional[threading.Thread] = None
        self._last_heartbeat = 0.0
        # The stdin reader parses commands and pushes them here; the main loop applies them. This keeps
        # ALL SQLite access on the main thread (sqlite3 connections are not shareable across threads),
        # which is why the stdin thread must never touch self._store directly.
        self._cmd_queue: "queue.Queue[dict]" = queue.Queue()

    # ----- command handling ------------------------------------------------

    def _drain_commands(self) -> None:
        """Apply all queued commands on the main thread (where the store lives)."""
        while True:
            try:
                msg = self._cmd_queue.get_nowait()
            except queue.Empty:
                return
            try:
                self.handle_command(msg)
            except Exception:
                logger.exception("[Helper] command handling failed")

    def handle_command(self, msg: dict) -> None:
        """Apply one parsed command message. MUST run on the main thread (touches the store)."""
        if not isinstance(msg, dict):
            return
        cmd = (msg.get("cmd") or "").strip().lower()
        if cmd == "enqueue":
            items = msg.get("items") or []
            norm_items = []
            from modules.enrich_core import match_key

            for it in items:
                if not isinstance(it, dict):
                    continue
                url = (it.get("url") or "").strip()
                norm = (it.get("norm_url") or "").strip() or match_key(url)
                if not norm:
                    continue
                entry = {"norm_url": norm, "url": url or norm}
                if "priority" in it:
                    entry["priority"] = it["priority"]
                if "kinds" in it:
                    entry["kinds"] = it["kinds"]
                norm_items.append(entry)
            if norm_items:
                self._store.enqueue_work(norm_items)
                self._wake.set()
        elif cmd == "prioritize":
            from modules.enrich_core import match_key

            urls = msg.get("urls") or []
            priority = int(msg.get("priority", 0))
            items = []
            for u in urls:
                norm = match_key(u)
                if norm:
                    items.append({"norm_url": norm, "url": u, "priority": priority})
            if items:
                self._store.enqueue_work(items)
                self._wake.set()
        elif cmd == "pause":
            self._paused.set()
        elif cmd == "resume":
            self._paused.clear()
            self._wake.set()
        elif cmd == "auth":
            self._cookie_header = (msg.get("cookie_header") or "").strip()
            logger.info("[Helper] auth cookie header updated (%d chars)", len(self._cookie_header))
        elif cmd == "shutdown":
            logger.info("[Helper] shutdown command received")
            self._stop.set()
            self._wake.set()
        else:
            logger.debug("[Helper] unknown command: %r", cmd)

    def _read_stdin(self) -> None:
        """Read JSON-lines commands from stdin until EOF (parent closed) or shutdown."""
        try:
            stream = sys.stdin
            if stream is None:
                return
            for line in stream:
                if self._stop.is_set():
                    break
                line = line.strip()
                if not line:
                    continue
                try:
                    msg = json.loads(line)
                except Exception:
                    logger.debug("[Helper] bad command line: %r", line[:200])
                    continue
                # Hand off to the main loop — never touch the store from this thread.
                self._cmd_queue.put(msg)
                self._wake.set()
        except Exception:
            logger.exception("[Helper] stdin reader crashed")
        finally:
            # EOF means the GUI's pipe end closed (or it died): exit cleanly, no orphan.
            logger.info("[Helper] stdin closed; shutting down")
            self._stop.set()
            self._wake.set()

    # ----- work processing -------------------------------------------------

    def _kinds_already_satisfied(self, kinds: int, existing: Optional[dict], url: str) -> int:
        """Return kind bits already satisfied in enrichment or on disk (skip redundant work)."""
        from modules.enrich_core import work_kinds_satisfied

        return work_kinds_satisfied(
            kinds,
            existing,
            install_root=helper_install_root(self.db_path),
            thumb_dir=self._thumb_dir,
        )

    def process_item(self, item: dict) -> None:
        """Enrich one queued release and upsert results; always removes it from the queue."""
        from modules.results_store import STATE_DONE, STATE_ERROR
        from modules.results_store import (
            KIND_ARTIST_BIO,
            KIND_META,
            KIND_SEARCH,
            KIND_THUMB,
            KIND_ALL,
        )

        norm = (item.get("norm_url") or "").strip()
        if not norm:
            return
        url = (item.get("url") or "").strip() or norm
        kinds = int(item.get("kinds", KIND_ALL) or KIND_ALL)
        existing = None
        try:
            existing = self._store.get_enrichment(norm)
        except Exception:
            existing = None
        kinds &= ~self._kinds_already_satisfied(kinds, existing, url)
        if kinds == 0:
            try:
                self._store.delete_work([norm])
            except Exception:
                pass
            return
        cover_art_url = None
        # Bio-only work (the GUI's artist-thumb backfill) doesn't need the tralbum page: _resolve_bio
        # fetches the artist page independently. Skipping the full enrich here avoids re-fetching
        # thousands of already-enriched releases and keeps the shared rate-limit budget for new wins.
        needs_enrich = bool(kinds & (KIND_META | KIND_SEARCH | KIND_THUMB))
        if needs_enrich:
            stop_hb = threading.Event()

            def _heartbeat_pulse() -> None:
                while not stop_hb.wait(self._heartbeat_interval):
                    try:
                        self._maybe_heartbeat(force=True)
                    except Exception:
                        pass

            hb_thread = threading.Thread(
                target=_heartbeat_pulse, name="helper-enrich-hb", daemon=True
            )
            hb_thread.start()
            try:
                result = self._enrich_fn(url, should_stop=self._stop.is_set)
                if isinstance(result, dict) and result.get("ok"):
                    nav = result.get("nav") or {}
                    cover_art_url = result.get("cover_art_url")
                    self._store.upsert_enrichment(
                        norm,
                        state=STATE_DONE,
                        display_text=result.get("display_text"),
                        cover_art_url=cover_art_url,
                        artist=(nav.get("artist") or None),
                        tralbum_source=(result.get("source") or None),
                        search=(result.get("search_fields") or None),
                    )
                else:
                    self._store.set_state(norm, STATE_ERROR, error="enrich produced no tralbum")
            except Exception as exc:
                logger.debug("[Helper] enrich failed for %s: %s", url[:80], exc)
                try:
                    self._store.set_state(norm, STATE_ERROR, error=str(exc)[:300])
                except Exception:
                    pass
            finally:
                stop_hb.set()

        if kinds & KIND_THUMB:
            try:
                self._resolve_thumb(norm, url, cover_art_url)
            except Exception as exc:
                logger.debug("[Helper] thumbnail failed for %s: %s", url[:80], exc)

        if kinds & KIND_ARTIST_BIO:
            try:
                self._resolve_bio(norm, url)
            except Exception as exc:
                logger.debug("[Helper] artist bio failed for %s: %s", url[:80], exc)

        try:
            self._store.delete_work([norm])
        except Exception:
            pass

    def _resolve_thumb(self, norm: str, url: str, cover_art_url) -> None:
        """Download + scale the tiny playlist thumbnail (GIL-heavy decode moved off the GUI process)."""
        from modules.enrich_core import resolve_thumbnail

        # If the producer didn't carry a cover URL this pass, reuse one already stored from a prior run.
        if not cover_art_url:
            existing = self._store.get_enrichment(norm)
            if existing:
                cover_art_url = existing.get("cover_art_url")
        if not cover_art_url:
            return
        path = resolve_thumbnail(url, cover_art_url, self._thumb_dir)
        if path:
            self._store.upsert_enrichment(norm, state=None, thumbnail_path=path)

    def _resolve_bio(self, norm: str, url: str) -> None:
        from modules.results_store import STATE_NONE_CONFIRMED
        from modules.enrich_core import artist_thumb_cache_key

        img_url, definitive = self._bio_fn(url)
        img_url = (img_url or "").strip()
        if img_url:
            self._store.upsert_enrichment(
                norm,
                state=None,
                artist_thumb_key=artist_thumb_cache_key(img_url),
                artist_bio_image_url=img_url,
            )
        elif definitive:
            # Genuine "no bio image" confirmed by a successful fetch — safe permanent placeholder.
            from modules.bandcamp_tralbum_prefetch import ARTIST_THUMB_NONE_KEY

            self._store.upsert_enrichment(
                norm,
                state=STATE_NONE_CONFIRMED,
                artist_thumb_key=ARTIST_THUMB_NONE_KEY,
            )
        # Inconclusive (fetch errored): leave unresolved for a future retry.

    def _maybe_heartbeat(self, *, force: bool = False) -> None:
        now = time.monotonic()
        if not force and (now - self._last_heartbeat) < self._heartbeat_interval:
            return
        self._last_heartbeat = now
        state = "paused" if self._paused.is_set() else "alive"
        try:
            self._store.heartbeat(pid=os.getpid(), state=state)
        except Exception:
            pass

    # ----- lifecycle -------------------------------------------------------

    def run(self) -> int:
        from modules.results_store import ResultsStore

        self._store = ResultsStore(self.db_path).connect()
        logger.info("[Helper] started pid=%s db=%s", os.getpid(), self.db_path)
        try:
            root = helper_install_root(self.db_path)
            purged = self._store.purge_satisfied_work(install_root=root)
            if purged:
                logger.info(
                    "[Helper] Purged %s satisfied work_queue row(s) on startup", purged
                )
        except Exception:
            logger.exception("[Helper] purge_satisfied_work failed")
        self._maybe_heartbeat(force=True)

        self._stdin_thread = threading.Thread(target=self._read_stdin, name="helper-stdin", daemon=True)
        self._stdin_thread.start()

        try:
            while not self._stop.is_set():
                self._drain_commands()  # apply enqueue/pause/resume/auth/shutdown on this thread
                self._maybe_heartbeat()
                if self._stop.is_set():
                    break
                if self._paused.is_set():
                    self._wake.wait(timeout=self._idle_sleep)
                    self._wake.clear()
                    continue
                items = []
                try:
                    items = self._store.next_work(limit=self._batch)
                except Exception:
                    logger.exception("[Helper] next_work failed")
                if not items:
                    self._wake.wait(timeout=self._idle_sleep)
                    self._wake.clear()
                    continue
                for item in items:
                    # Re-check controls between items so pause/shutdown take effect mid-batch.
                    self._drain_commands()
                    if self._stop.is_set() or self._paused.is_set():
                        break
                    self.process_item(item)
                    self._maybe_heartbeat()
        finally:
            self._maybe_heartbeat(force=True)
            try:
                self._store.heartbeat(pid=os.getpid(), state="stopped")
            except Exception:
                pass
            try:
                self._store.close()
            except Exception:
                pass
            logger.info("[Helper] stopped pid=%s", os.getpid())
        return 0


def _configure_logging(install_root: Optional[Path] = None) -> None:
    """Log to Logs/helper.log next to the app (best effort) plus stderr for the parent to capture."""
    handlers: list[logging.Handler] = []
    try:
        base = install_root or helper_install_root()
        logs_dir = base / "Logs"
        logs_dir.mkdir(exist_ok=True)
        fh = logging.FileHandler(logs_dir / "helper.log", encoding="utf-8")
        fh.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s %(message)s"))
        handlers.append(fh)
    except Exception:
        pass
    try:
        sh = logging.StreamHandler(sys.stderr)
        sh.setFormatter(logging.Formatter("[helper] %(levelname)s %(message)s"))
        handlers.append(sh)
    except Exception:
        pass
    level = logging.DEBUG if (os.environ.get("DEBUG", "").strip().lower() in ("1", "true", "yes", "on")) else logging.INFO
    root = logging.getLogger("bandcamp.helper")
    root.setLevel(level)
    for h in handlers:
        root.addHandler(h)
    # Quiet noisy third-party request logs.
    for noisy in ("urllib3", "charset_normalizer", "PIL"):
        logging.getLogger(noisy).setLevel(logging.WARNING)


try:
    from modules.app_constants import APP_HELPER_PROCESS_TITLE as PROCESS_TITLE
except Exception:
    PROCESS_TITLE = "Bandcamp Mini Player Helper"


def _set_process_title(title: str = PROCESS_TITLE) -> None:
    """Best-effort: make the helper easy to spot in task/process viewers.

    - ``setproctitle`` (if installed) renames the process as seen by Process Explorer,
      Task Manager's "command line", ``ps``/``wmic`` etc.
    - On Windows we additionally set the console window title via the Win32 API, which
      is cheap and harmless when no console is attached.
    Neither call changes the *image name* column (always ``python.exe`` until the EXE is
    frozen with its own name), but both make the helper unmistakable when searching.
    """
    try:
        import setproctitle  # type: ignore

        setproctitle.setproctitle(title)
    except Exception:
        pass
    if sys.platform == "win32":
        try:
            import ctypes

            ctypes.windll.kernel32.SetConsoleTitleW(title)
        except Exception:
            pass


def run(argv: Optional[list[str]] = None) -> int:
    """CLI entry: parse ``--db`` and run the helper loop. Returns a process exit code."""
    parser = argparse.ArgumentParser(prog="bandcamp-helper", add_help=True)
    parser.add_argument("--helper", action="store_true", help="(accepted; selects helper mode)")
    parser.add_argument("--db", required=True, help="Path to results.sqlite")
    parser.add_argument(
        "--no-shared-budget",
        action="store_true",
        help="Use per-process in-memory Bandcamp rate limiting instead of the shared sqlite budget",
    )
    parser.add_argument("--heartbeat", type=float, default=2.0)
    args, _unknown = parser.parse_known_args(argv)

    install_root = helper_install_root(args.db)
    _set_process_title()
    _configure_logging(install_root)
    try:
        from modules.bandcamp_shared_budget import set_db_path, set_user_enabled

        set_db_path(args.db)
        set_user_enabled(not bool(args.no_shared_budget))
    except Exception:
        pass
    logger.info(
        "[Helper] started: title=%r pid=%s db=%s root=%s",
        PROCESS_TITLE,
        os.getpid(),
        args.db,
        install_root,
    )
    try:
        helper = EnrichHelper(args.db, heartbeat_interval=args.heartbeat)
        return helper.run()
    except Exception:
        logger.exception("[Helper] fatal error")
        return 1


if __name__ == "__main__":
    sys.exit(run())
