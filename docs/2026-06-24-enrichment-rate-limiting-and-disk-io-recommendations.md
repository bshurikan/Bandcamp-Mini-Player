# Enrichment: rate-limiting & disk-I/O recommendations

Analysis + recommendations written **2026-06-24** after a user shared a log from a large
session: a ~**651-album** import (metadata + cover fetch) followed by a manual
**"Enrich lists for more"** run that was eventually cancelled. Nothing catastrophic
happened (no permanent rate-limit lockout, no crash), but the log surfaces two
real concerns worth addressing before the next release.

> **Status: analysis only — no code changes made yet.** This document is the basis
> for deciding what (if anything) to change next.

---

## TL;DR

| # | Concern | Severity | Root cause | Recommended fix |
|---|---------|----------|------------|-----------------|
| 1 | **Backup storm** — `Pruned old backup` every 1–2s during enrichment | High (disk I/O, wear, contention) | Artist-thumbnail persistence calls full `save_playlist()` **per item**, untouched by the earlier worker batching | Route thumb persistence through the batched file updater; drop per-item full saves |
| 2 | **Bandcamp 429s** on artist-thumbnail GETs → 45s hard pauses | Medium (slows enrichment, can stall thumbs) | No global limiter across the two independent fetch pipelines; thumbs + tralbum prefetch both hit Bandcamp at ~1 req/s each | Shared token-bucket limiter + honor `Retry-After`; pause thumb queue on 429 |
| 3 | **Session undo writes** add to write pressure during bulk ops | Low–Medium | `persist_session_undo_to_disk()` rewrites the full undo/redo snapshot per change | Debounce/coalesce undo persistence during batch operations |

---

## What the log showed

Session shape: 651-album import → background cover/metadata fetch → user manually
started enrichment on top → user cancelled. Key signals:

- **Network cadence:** individual album page GETs at roughly **~1-second intervals**
  (expected — this is the deliberate pacing/jitter).
- **Rate limiting:** occasional `HTTP Error 429: Unknown Error` on **artist thumbnail**
  fetches, each followed by `[Bandcamp] rate limit — pausing 45s` and some
  `Background thumbnail fetch timed out`. Enrichment recovered each time; no lockout.
- **Backup storm:** `Pruned old backup` messages **every 1–2 seconds**, for both the
  active playlist file (`reckneya_…`) *and* the session snapshot (`_Session_…`).

The backup storm is the most actionable issue: it is pure local overhead that scales
with collection size, independent of Bandcamp.

---

## Concern 1 — Per-item `save_playlist()` during thumbnail persistence

### Why this still happens (despite the earlier batching work)

The previous optimization batched the **enrichment worker's metadata writes** via
`update_entries_in_named_playlist_file()` and `_merge_entry_fields_inplace()`, with
periodic/boundary/end flushes. That path no longer calls `save_playlist()` per item.

But **artist-thumbnail persistence is a separate path** and was *not* covered:

```
_PlaylistSearchEnrichWorker (per album)
  └─ artist thumb resolved
       └─ PlayerWindow._persist_artist_thumb_search_fields(album_url, thumb_key, …)
            └─ PlaylistManager.persist_url_search_fields(url, {artist_thumb_key, …})
                 └─ self.save_playlist()        ← modules/playlist.py:4028
                      └─ shutil.copy2(...) backup + _prune_backups(keep=5)
```

`persist_url_search_fields()` writes to **two kinds of destination per call**, and
**both create a timestamped backup + prune on every write**. This is why the log shows
backups for *both* the named playlist (`reckneya_…`) and the session (`_Session_…`):

1. **Named playlist files** — `update_entry_in_named_playlist_file()` →
   `_write_playlist_payload_to_disk()`, which **always** does `shutil.copy2()` +
   `_prune_backups()` (lines 3364–3372). It has no `skip_backup` option. So every
   thumbnail persisted = one backup per named file that contains the URL
   (the `reckneya_…` backups).
2. **Live session / in-memory `self.playlist`** — the **tail block** at lines
   4018–4031: when anything changed, if the URL is in `self.playlist` it triggers a
   **full `save_playlist()`**, which also backs up + prunes (the `_Session_…` backups).

During a 651-album enrichment, that's hundreds of full-file copies + prune passes on
the main thread, which is exactly the 1–2s `Pruned old backup` cadence in the log.

> Note: the earlier enrichment-metadata batching uses
> `update_entries_in_named_playlist_file()` (one read+write for *many* rows) and only
> writes at flush boundaries — so it still produces backups, but a *bounded* number.
> The thumbnail path uses the **single-row** `update_entry_in_named_playlist_file()`
> *plus* a full `save_playlist()` **per item**, which is the unbounded storm.

### Relevant code (`modules/playlist.py`)

```4018:4032:modules/playlist.py
        if changed:
            norm = self.get_normalized_url_for_match(url)
            for item in self.playlist:
                item_url = (
                    _coerce_bandcamp_url_string(item.get("url"))
                    if isinstance(item, dict)
                    else _coerce_bandcamp_url_string(item)
                )
                if item_url and self.get_normalized_url_for_match(item_url) == norm:
                    try:
                        self.save_playlist()
                    except Exception:
                        pass
                    break
        return changed
```

```3284:3293:modules/playlist.py
            if file_path.exists() and not skip_backup:
                backups_dir = self._backups_dir()
                timestamp = datetime.now().strftime("%Y-%m-%d_%H-%M-%S")
                backup_path = backups_dir / f"{stem}_{timestamp}.json"
                try:
                    shutil.copy2(file_path, backup_path)
                    self._prune_backups(stem, keep=5)
                except Exception as e:
                    logger.warning(f"Failed to create playlist backup: {e}")
                    backup_path = None
```

### Options (pick one; not implementing yet)

| Option | Idea | Pros | Cons |
|--------|------|------|------|
| **A (recommended)** | Add a "batch / quiet persist" mode to `persist_url_search_fields()`: when a worker is running, skip the per-item full `save_playlist()` and instead mark the live session dirty + flush once on a periodic/boundary/end timer (same pattern as the worker metadata batching). | Eliminates the storm; reuses the proven batching pattern; keeps disk + UI safe. | Need a flush on cancel/finish so a cancelled run still persists the live `self.playlist`. |
| **B** | Pass `skip_backup=True` for these mid-enrichment saves and keep the write, but coalesce/debounce the actual `save_playlist()` to at most once per N seconds. | Smaller change; still durable. | Still N writes (just no backups); debounce adds state to manage. |
| **C** | Have the thumb-persist path use the same per-file `update_entries_in_named_playlist_file()` batch as metadata, so the in-memory session is updated without a full save, flushed by the worker's existing flush points. | Unifies both persistence paths; cleanest long-term. | Requires the thumb path to be aware of the worker's batch buffer. |

Option **A** or **C** is preferred because the underlying batching infrastructure
already exists from the prior session — this would extend it to the one path that
slipped through.

> **Important guard rail:** whatever option we choose, the live `self.playlist` must
> still be persisted at least once at **worker finish AND on cancel**, so a cancelled
> enrichment doesn't lose the thumbnail keys already resolved (the user explicitly
> cancels these runs, so cancel-flush is not an edge case here).

---

## Concern 2 — Bandcamp 429s on artist-thumbnail fetches

### What's happening

There are effectively **two independent Bandcamp request pipelines** running during a
big session:

1. **Tralbum / search prefetch** (`modules/bandcamp_tralbum_prefetch.py`) — paced with
   `_pace_sleep` + jitter, with backoff via `bandcamp_rate_limited` /
   `bandcamp_note_rate_limit` / `bandcamp_rate_limit_sleep_if_needed`
   (45s → ×1.5 → cap 300s).
2. **Background thumbnail fetch** (`modules/player_window.py`,
   `_make_bandcamp_network_request` + adaptive `_thumbnail_fetch_inter_request_delay_ms`).

Each paces itself, but they **don't share a budget**. From Bandcamp's perspective it's
one IP making ~2 req/s combined, which is what trips the artist-thumbnail 429s in the
log. The system recovers (45s pause), but it slows the run and occasionally times out
a thumbnail.

### Options (not implementing yet)

| Option | Idea | Notes |
|--------|------|-------|
| **Shared token bucket** | One process-wide limiter (e.g. ~1 req/s, small burst) that *both* pipelines must acquire from before any Bandcamp GET. | Best fix for IP-level throttling; makes total request rate predictable regardless of how many pipelines run. |
| **Honor `Retry-After`** | On 429, read the `Retry-After` header (if present) instead of always using the fixed 45s ramp. | More accurate pauses; avoids over- or under-waiting. |
| **Pause thumbs on prefetch 429 (and vice-versa)** | When either pipeline sees a 429, signal the other to back off too. | Cheap coordination without a full token bucket; prevents the second pipeline from "using up" the cooldown. |
| **Lower combined concurrency during enrichment** | While the worker runs, drop thumbnail fetch to a slower tier (it already has adaptive tiers at queue >40 / >100). | Reduces collisions; thumbs are non-urgent during bulk enrichment. |

The **shared token bucket** is the durable answer; **honor `Retry-After`** + **cross-pipeline
pause** are smaller, complementary wins.

---

## Concern 3 — Session undo persistence writes

`persist_session_undo_to_disk()` (`modules/playlist.py`, ~2942) writes the full
undo/redo snapshot to disk (on a daemon thread). During bulk import/enrichment this
also fires repeatedly and contributes to the `_Session_…` backup churn seen in the log.

```2942:2961:modules/playlist.py
    def persist_session_undo_to_disk(self):
        """Write undo stacks on a worker thread (large session snapshots must not block Ctrl+Z)."""
        with self._undo_persist_lock:
            undo_snap = self._session_undo_stack
            redo_snap = self._session_redo_stack
            path = self.undo_persist_path

        def _write():
            try:
                with open(path, "w", encoding="utf-8") as f:
                    json.dump(
                        {"undo": undo_snap, "redo": redo_snap},
                        f,
                        separators=(",", ":"),
                        ensure_ascii=False,
                    )
            except Exception as e:
                logger.warning(f"Failed to persist session undo: {e}")

        threading.Thread(target=_write, daemon=True).start()
```

**Recommendation:** debounce/coalesce undo persistence during batch operations (e.g.
mark dirty + write at most once per few seconds, or once at batch end). It's already
off the main thread, so severity is lower than Concern 1, but it's part of the same
"too many full-file writes during bulk work" pattern.

---

## Suggested order of work (when we proceed)

1. **Concern 1 (Option A or C)** — kills the per-item backup storm. Biggest, safest win;
   reuses existing batching infrastructure. *Must* include finish + cancel flush.
2. **Concern 2 (Retry-After + cross-pipeline pause)** — small, high-value resilience
   improvements; consider the shared token bucket as a follow-up.
3. **Concern 3 (debounce undo persistence)** — finishes the "no full-file writes in a
   tight loop" cleanup.

## Validation plan (for whichever changes we make)

- Re-run a large import (or simulate) and confirm `Pruned old backup` drops from
  "every 1–2s" to "a handful per run" (only at flush boundaries).
- Confirm that **cancelling** mid-enrichment still leaves resolved thumbnail keys
  persisted (reload app, verify artist thumbs present).
- Watch the log for 429 frequency before/after the rate-limit changes; confirm pauses
  match `Retry-After` when present.
- Sanity-check no regression in normal (non-bulk) single-album persistence.

---

## Cross-references

- `docs/2026-06-18-playlist-persistence-and-thumbnail-fetch.md` — prior batching of
  add/delete `save_playlist()` storms and thumbnail fetch hardening (same family of
  problem; this doc is the enrichment-path continuation).
- `modules/playlist.py` — `persist_url_search_fields` (4028 full-save tail),
  `save_playlist` (backup + `_prune_backups`), `persist_session_undo_to_disk`.
- `modules/player_window.py` — `_persist_artist_thumb_search_fields`, thumbnail fetch
  pipeline.
- `modules/bandcamp_tralbum_prefetch.py` — rate-limit/backoff helpers.
