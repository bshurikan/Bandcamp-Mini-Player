# Playlist album search (Albums tab)

Feature reference and status assessment for the **Album List search** added in Beni's Bandcamp Player v4.x (2026).

---

## Overview

Search adds a filter bar below the playlist title bar on the **Albums** tab. It filters the current session queue in place and, optionally, surfaces matching albums from **saved playlists** that are not already in the queue.

The feature is designed to stay lightweight: row visibility uses `QListWidgetItem.setHidden()` rather than rebuilding the list, and filter passes are debounced so rapid typing does not thrash the UI.

---

## User-facing behavior

### Opening and closing search

| Action | Result |
|--------|--------|
| Click **search** button in playlist title bar | Opens search bar; focuses input; selects existing text |
| **Ctrl+F** | Toggles search open/closed (same as button) |
| **Esc** while focus is in search field | Closes search |
| Click search button again while open | Closes search |

Opening search on a **minimized** attached playlist expands it first (Image Viewer playlist is exempt from auto-expand).

Paste is **not** removed: URLs can still be added via top navigation paste, **Ctrl+V**, drag-and-drop, and context menu. The title-bar control that previously pasted URLs is now the search toggle.

### Search field

- Placeholder: *Search artist, album, track, tag, year…*
- **Clear (×)** action on the right — custom themed icon (accent × on theme background; Qt’s built-in clear button is not themeable)
- Typed text, field border, and clear control use the active theme **accent**
- Filter runs **180 ms** after the last keystroke (debounced)

### All Lists

- Checkbox: **All Lists** (right side of search bar, ~25% width; field ~75%)
- Tooltip: *Also search saved playlists for albums not in the current queue*
- Styled like Settings → General checkboxes (`progress_bar_groove_background` border, `bg_btn` fill)
- Preference persisted in settings as `playlist_search_all_lists` (default **false**)
- Closing search does **not** reset this checkbox; it restores from settings on next open

When **All Lists** is enabled and the query is non-empty:

1. Matching rows in the **current queue** stay in the list (hidden/shown like normal filter).
2. Additional hits from saved playlist JSON files appear as **temporary rows** inserted above blank spacer rows.
3. External rows display as: **`Album by Artist · PlaylistName`**
4. External rows use a distinct foreground color (`#a8c8ff`) and a tooltip with display text, URL, and source playlist.
5. **Double-click** an external hit: adds the URL to the session queue (if not already present), loads it, and invalidates the All Lists cache so the row can disappear from “external” results on the next filter pass.

### Tracks tab

Search applies only to the **Albums** tab. On Tracks, the search bar is disabled with tooltip *Search applies to the Albums tab*. Switching to Albums re-runs the filter if search is open.

### Detached playlist & Image Viewer

- **Detached playlist window** has a synced search button (checked state, outline, accent icon via `_sync_playlist_search_button_chrome()`).
- **Image Viewer** playlist sidebar supports search; Ctrl+F resolves the active IV sidebar via `_active_playlist_sidebar_for_search()`. IV search panel uses transparent styling in `_apply_playlist_search_panel_theme()`.

---

## Matching logic

### Query rules

- Case-insensitive **substring** match.
- Whitespace-separated tokens are **AND**ed: `"zircon arrange"` matches only if both `zircon` and `arrange` appear somewhere in the searchable blob.
- Empty query: all queue rows visible; external rows removed; row filter cleared.

### Searchable text (`playlist_entry_search_text`)

Built from, in order of contribution:

| Source | Fields |
|--------|--------|
| URL | Full Bandcamp URL string |
| Display text | Row label / `display_text` from JSON |
| Structured `search` object (when present) | `artist`, `album`, `year`, `release_date`, `tags[]`, `tracks[]` |

The `search` object is populated lazily for **session queue** URLs when tralbum metadata is prefetched (`search_fields_from_tralbum_json` → `PlaylistManager.update_url_search_fields`). Saved playlist files may already contain a `search` block if the entry was saved with enriched metadata; older saves rely on display text and URL until enriched.

### All Lists index

`PlaylistManager.iter_all_libraries_search_entries()` yields unique albums from:

1. Live session (`_Session.json` queue), tagged `_in_queue: true`
2. Every named file under `Playlists/*.json`, tagged with `_source_playlist`

Duplicates across files are deduplicated by normalized URL. Queue matches take precedence; external results skip URLs already matched in the current queue filter.

---

## Thumbnails

### Current queue rows

Unchanged from existing playlist behavior: `UserRole + 4` holds a local thumbnail path; delegate paints cover art when enabled.

### External (All Lists) rows

On insert, `PlaylistManager.resolve_thumbnail_path_for_url(url, entry)` checks:

1. Saved entry `thumbnail_path`
2. Session queue metadata
3. Shared disk cache `thumbnails/<url-hash>.jpg`

If no art is found, the URL is queued for the **same background thumbnail pipeline** used by the main playlist (`enqueue_thumbnail_fetches(..., require_in_playlist=False)`).

When a fetch completes:

- Thumbnail is written to the shared `thumbnails/` cache.
- UI rows matching that URL (including visible external hits) update via `_refresh_playlist_thumbnail_ui_for_url`.
- Session queue metadata is updated **only** if the URL is in the live queue (external-only fetches do not mutate `_Session.json`).

### Thumbnail fetch lifecycle & search

| Event | Behavior |
|-------|------------|
| Filter pass finds missing external thumbs | Local resolve first, then enqueue network fetch |
| Query changes (debounced) | `reconcile_search_external_thumbnail_fetches(keep_urls=…)` drops queued fetches for URLs no longer shown |
| Search closed or query cleared | `cancel_all` — drops all pending **search-only** fetches |
| All Lists unchecked | Same as cancel for external queue entries |
| URL changes while search open | `refresh_all_items()` **skips** external rows (no label/thumbnail clobbering) |
| In-flight fetch when search closes | Allowed to finish one request; result stays in disk cache for later |

Session playlist thumbnail fetches are never cancelled by search reconciliation.

---

## Architecture reference

### Primary modules

| File | Responsibility |
|------|----------------|
| `modules/playlist.py` | UI, filter, external rows, theming, sidebar hooks |
| `modules/player_window.py` | Ctrl+F, IV sidebar resolution, external thumbnail queue, prefetch → search fields |
| `modules/bandcamp_tralbum_prefetch.py` | `search_fields_from_tralbum_json()` |

### Item data roles

| Role | Purpose |
|------|---------|
| `UserRole` | Bandcamp URL |
| `UserRole + 4` | Local thumbnail file path |
| `UserRole + 10` (`PLAYLIST_SEARCH_EXTERNAL_RESULT_ROLE`) | `True` for temporary All Lists rows |
| `UserRole + 11` (`PLAYLIST_SEARCH_SOURCE_PLAYLIST_ROLE`) | Source playlist display name |

### Key methods (playlist sidebar)

- `open_playlist_search()` / `close_playlist_search()` / `toggle_playlist_search()`
- `_schedule_playlist_search_filter()` / `_apply_playlist_search_filter()`
- `_collect_all_libraries_search_entries()` (cached on sidebar)
- `_enqueue_search_result_thumbnails()` / `_cancel_search_external_thumbnail_fetches()`

### Key methods (player window)

- `focus_playlist_search()` — Ctrl+F toggle
- `enqueue_thumbnail_fetches(urls, require_in_playlist=True)`
- `reconcile_search_external_thumbnail_fetches(keep_urls=…, cancel_all=…)`
- `_apply_playlist_search_fields_from_prefetch()` — enriches session entries after tralbum fetch

### Settings

| Key | Default | Meaning |
|-----|---------|---------|
| `playlist_search_all_lists` | `false` | Restore **All Lists** checkbox on search open |

---

## Where we stand (assessment)

### Strengths

The feature is **production-ready for daily use**:

- **Fast filtering** — hide/show rows, debounced, no list rebuild for queue matches.
- **Cross-library discovery** — All Lists makes saved playlists searchable without loading them into the queue.
- **Consistent UX** — theme-aware chrome, detach/reattach sync, IV support, Esc/Ctrl+F ergonomics.
- **Sensible double-click** — external hit → add to queue + play in one action.
- **Thumbnail parity** — external hits participate in the shared cache and background fetch queue, with reconciliation so abandoned searches do not pile up work.
- **Navigation-safe** — URL/metadata refresh no longer strips external row labels or thumbnails.
- **Structured search metadata** — session entries gain artist/album/tags/tracks/year from tralbum prefetch with no extra network.
- **Search polish (2026-06)** — result count status line, query-token highlighting, **Add to Queue** context action, bulk **Enrich Album Lists for Search…** menu tool, lazy enrichment + thumbnail write-back to source saved JSON.

### Implemented enhancements (2026-06)

| Feature | Location |
|---------|----------|
| Result count status | Below search bar: `N in queue · M from other lists` |
| Match highlighting | `PlaylistItemDelegate` + active query on list widget |
| Add to Queue | Album context menu (above **Add to Album List…**) |
| Enrich all lists | Playlist ⋮ menu → **Enrich Album Lists for Search…** (progress dialog, optional session) |
| Lazy enrichment | All Lists external hits → debounced tralbum fetch → merge into source JSON |
| Thumbnail write-back | External fetch → `thumbnail_path` in source saved playlist file |
| `update_entry_in_named_playlist_file` | `PlaylistManager` — merge `search` / `thumbnail_path` into any list JSON |

### Known limitations (by design or scope)

1. **Albums tab only** — Tracks list is not searchable.
2. **Search metadata backfill is session-biased** — `update_url_search_fields` only updates URLs in the live queue; saved playlist JSON files are not bulk-enriched in the background.
3. **All Lists reads JSON on demand** — large libraries of saved playlists re-read files when the cache is invalidated (add/remove, double-click external hit, search field merge). Acceptable for typical use; very large `Playlists/` folders may notice a brief pause on first All Lists query after invalidation.
4. **No match highlighting** — matching substring is not bolded/colored in row text.
5. **External rows are ephemeral** — they disappear when search closes or query changes; they are not a second playlist.
6. **Thumbnail path not written back to source saved playlist** — disk cache is shared, but the originating `.json` file’s `thumbnail_path` is not updated when art is fetched for an external-only URL.

---

## Outstanding features (not yet implemented)

Priority is subjective; ordered by likely user impact.

| Item | Description | Effort (rough) |
|------|-------------|----------------|
| **Match highlighting** | Bold or accent-highlight query tokens in row text (queue + external) | Medium |
| **Context menu on external hits** | e.g. *Add to queue*, *Add without loading*, *Open source playlist*, *Copy URL* | Low–medium |
| **Saved playlist search index backfill** | Background job: walk `Playlists/*.json`, enrich `search` (+ optionally thumbs) without requiring each album to be played | Medium–high |
| **Persist thumb to source playlist JSON** | When external fetch completes, optionally update the saved file’s `thumbnail_path` for that entry | Medium |
| **Tracks tab search** | Filter track rows (different data model; likely separate query path) | High |
| **Search result count** | Small label: *“12 albums · 3 from other lists”* | Low |
| **Keyboard navigation in filtered list** | Ensure Up/Down / Enter behavior is obvious when many rows are hidden | Low (audit) |
| **Nano player search** | If nano playlist should expose search (currently main / IV / detached focus) | Medium |

---

## Recommendations

### Short term (polish)

1. **Result count label** — Low cost, helps users understand All Lists vs queue matches, especially with empty-looking filters.
2. **External hit context menu** — *Add to queue* without loading is a common expectation next to double-click-to-play.
3. **Highlight matched text** — Improves scannability when many similar titles appear (e.g. multiple “Remix” albums).

### Medium term (data quality)

4. **Lazy search enrichment for saved playlists** — When an All Lists hit is displayed or fetched, merge `search_fields_from_tralbum` into that entry in the **source JSON** (debounced save). Over time, saved libraries become fully searchable by tag/track/year without a one-time bulk migration.
5. **Optional settings toggle** — *“Enrich saved playlists when searching All Lists”* default on, with clear tooltip about disk writes.

### Longer term (scope)

6. **Tracks tab search** — Only if users routinely need to find a track across a long generated tracklist; albums-first matches how Bandcamp libraries are organized.
7. **Unified search index file** — For very large `Playlists/` directories, a cached index (SQLite or JSON manifest) updated on playlist save could remove repeated full-file scans. Not urgent until libraries reach hundreds of files or thousands of rows.

### Non-goals (for now)

- **Full-text fuzzy ranking** — Current AND-token substring match is predictable and fast; relevance scoring adds complexity with limited payoff for personal libraries.
- **Cancel in-flight thumbnail HTTP mid-request** — Letting one active fetch finish is simpler and still populates the shared cache; reconciliation handles queue bloat.

---

## Testing checklist

Manual verification scenarios worth repeating after related changes:

- [ ] Ctrl+F open/close in regular, detached, and Image Viewer modes
- [ ] Filter queue only (All Lists off) — hide/show, clear query, Esc close
- [ ] All Lists — external rows appear, correct `· playlist` suffix, double-click adds + loads
- [ ] External thumbnails — missing art fills in; changing URL while search open does not strip external thumbs
- [ ] Rapid query changes — no unbounded thumbnail queue growth (check debug log for reconcile drops)
- [ ] Close search — external rows gone; pending search-only fetches dropped
- [ ] Theme change / detach / reattach — search button outline + accent icon stay in sync
- [ ] Minimized playlist — search opens expanded
- [ ] Tracks tab — search bar disabled; switch to Albums restores filter

---

## Related documentation

- `docs/2026-06-18-playlist-persistence-and-thumbnail-fetch.md` — thumbnail queue, batch resolve, persistence batching
- `docs/DATA_TRALBUM_PREFETCH.md` — tralbum API prefetch (feeds search field enrichment)
- `docs/playlist-sidebar-detach-reattach-and-player-sync.md` — detached playlist theming patterns

---

*Document version: 2026-06-18 — reflects playlist search as implemented through external thumbnail fetch reconciliation.*
