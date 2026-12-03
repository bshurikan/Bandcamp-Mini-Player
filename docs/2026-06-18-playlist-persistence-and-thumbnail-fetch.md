# Playlist persistence batching & thumbnail fetch hardening

Session reference for fixes applied **2026-06-18** after large-playlist delete/import performance issues and startup thumbnail batch failures.

## Summary

Two related problems were addressed:

1. **Playlist freeze on bulk delete** — Each removed URL called `save_playlist()`, which copies the session JSON to a timestamped backup and runs backup pruning on the **main thread**. Hundreds of deletes meant hundreds of `shutil.copy2` + prune passes.
2. **Stale / failed thumbnail fetches** — The background queue was not reconciled when the playlist changed; Bandcamp page GETs without a desktop User-Agent were rate-limited after ~120 rapid requests, producing permanent “No cover art in page HTML” skips.

Follow-up audit: several **add** paths on the main player surface still saved once per expanded album (artist `/music` drop). Those were batched the same way as sidebar import.

---

## Playlist persistence

### Root cause

`PlaylistManager.add_url(..., persist=True)` (default) and `remove_url()` each call `save_playlist()` immediately. Bulk UI actions that looped per URL therefore triggered an **N-save storm** (backup copy + prune each time).

### API changes (`modules/playlist.py`)

| Method | Behavior |
|--------|----------|
| `add_url(url, display_text=None, *, persist=True)` | When `persist=False`, append in memory only; caller saves once after batch. |
| `remove_url(url, *, persist=True)` | Delegates to `remove_urls`. |
| `remove_urls(urls, *, persist=True)` | Remove all matches with **at most one** `save_playlist()` when anything was removed. |

### Paths already batched (before follow-up)

| User action | Mechanism |
|-------------|-----------|
| Sidebar paste (multi-URL) | `PlaylistSidebar.add_url()` — `persist=False` loop + one `save_playlist()` |
| Sidebar drag/drop | `process_urls()` — same |
| Discography / similar artists / collection / wishlist | `_process_import_urls_as_single_undo_step()` → `process_urls()` |
| Context menu “Add to current session” | `_append_entries_to_current_session()` |
| Nano drop/paste | `persist=False` + one save |
| Centralized drop helper | `PlayerWindow.add_urls_to_playlist()` → sidebar `process_urls()` |

### Paths fixed in follow-up audit

| User action | File | Fix |
|-------------|------|-----|
| Bulk delete (sidebar) | `playlist.py` | `delete_selected_items()` → `remove_urls()` + `_sync_thumbnail_fetch_with_playlist()` |
| Single delete (sidebar) | `playlist.py` | Removed redundant second `save_playlist()` after `remove_url()` |
| Main-window paste with artist expand | `player_window.py` | `_add_expanded_urls_to_playlist_batch()` |
| Global drop / window drop / cover-art-only drop | `player_window.py` | Same helper |
| Nano multi-delete | `nano_player.py` | `remove_urls()` + `sync_playlist_thumbnail_fetch_scope()` |

### Helper: `_add_expanded_urls_to_playlist_batch()` (`player_window.py`)

Used when a single dropped/pasted URL expands to many releases (e.g. artist `/music` page):

1. Loop with `add_url(u, persist=False)`
2. One `save_playlist()` if anything added
3. `update_playlist_display()`

### Thumbnail sync hook from playlist UI

`PlaylistSidebar._sync_thumbnail_fetch_with_playlist(cleared=False)` calls `PlayerWindow.sync_playlist_thumbnail_fetch_scope()`:

- **`cleared=True`** (clear playlist / replace import): cancel entire fetch queue
- **`cleared=False`** (bulk delete): reconcile queue — drop URLs no longer in playlist

Called from: bulk delete, clear playlist, replace import, single delete.

---

## Thumbnail background fetch

### Root cause (startup batch failures)

- Bare `QNetworkRequest` without desktop User-Agent → Bandcamp returned empty/minimal HTML after ~120 rapid page GETs
- Failures were treated as permanent skips (no retry)
- Watchdog logged “resuming” every 15s even during normal progress
- Playlist edits did not trim the queue → fetches continued for removed URLs (log showed e.g. `564 remaining`)

### Key methods (`modules/player_window.py`)

| Method | Role |
|--------|------|
| `_make_bandcamp_network_request(url)` | Desktop User-Agent on page + image GETs (matches urllib prefetch helpers) |
| `_requeue_thumbnail_fetch_with_retry(url, reason=...)` | Up to 3 retries with exponential backoff (1.5s, 3s, 6s cap 30s) |
| `_thumbnail_fetch_inter_request_delay_ms()` | Adaptive pacing: 500ms default; 750ms / 1000ms when queue > 40 / > 100; backs off on fail streak |
| `_cancel_thumbnail_fetch_work()` | Clear queue, in-flight state, timers |
| `_reconcile_thumbnail_fetch_queue_with_playlist()` | Rebuild queue keeping only URLs still in playlist |
| `sync_playlist_thumbnail_fetch_scope(cleared=...)` | Public entry from playlist UI |
| `enqueue_missing_playlist_thumbnails()` | Reconcile before enqueue; skip URLs already in playlist check at resolve/enqueue/dequeue/handler |

### Safety checks during fetch

`playlist_manager.has_url(url)` is checked when:

- Batch resolve enqueues work
- Page fetch completes (`_on_background_thumbnail_page_fetched`)
- Retry requeue
- Dequeue next item

Removed URLs are not fetched; stale in-flight replies are dropped.

### Watchdog behavior

`_on_thumbnail_fetch_watchdog` (15s interval):

- **In-flight stall**: only force-continue if idle **> 45s**
- **Idle queue with work**: nudge only if idle **> 8s** (avoids false “resuming” spam during normal paced progress)

### HTML read cap

Page HTML is capped at **768 KiB** before cover-art parsing (og:image / embedded metadata).

---

## Related docs

| Doc | Topic |
|-----|--------|
| `docs/track-change-notification-autoplay-suppression.md` | Toast suppression during autoplay (separate from persistence) |
| `docs/DATA_TRALBUM_PREFETCH.md` | Prefetch-enriched notification metadata |

---

## Maintenance notes

- Any new **bulk add** loop should use `add_url(..., persist=False)` + one `save_playlist()` (mirror `process_urls` / `_append_entries_to_current_session`).
- Any new **bulk remove** loop should use `remove_urls()` and call `_sync_thumbnail_fetch_with_playlist()` (or `sync_playlist_thumbnail_fetch_scope()` from non-sidebar code).
- If adding a new background queue that keys off playlist URLs, reconcile on edit the same way as thumbnail fetch.
- Single-URL adds (one album paste in player URL bar) intentionally keep default `persist=True` — one save is correct.
