# Playlist search — smart filter facets (spec)

Design and implementation plan for **discoverable smart filters** in the playlist search bar. Complements the album/All Lists search documented in [`2026-06-18-playlist-album-search.md`](2026-06-18-playlist-album-search.md).

**Status:** Spec / ready to implement (2026-06-18)

**Primary goal:** Help users **discover what is searchable** in their library — browse artists, years, tags, etc. from indexed playlist metadata, then apply filters with one click.

---

## Part 1 — Current search (as implemented)

### UI entry points

| Control | Behavior |
|---------|----------|
| Title-bar **search** button | Toggle search panel |
| **Ctrl+F** | Toggle search (`player_window.focus_playlist_search`) |
| **Esc** in search field | Close search |
| Search field | `QLineEdit`, placeholder *Search artist, album, track, tag, year…* |
| **×** clear action | Custom themed trailing `QAction`; visible only when query non-empty |
| **All Lists** checkbox | Also search saved `Playlists/*.json`; persisted as `playlist_search_all_lists` |

Search panel lives in `PlaylistSidebar` (`search_panel_widget` / `search_bar_widget`, `search_input`, `search_all_check`). Detached playlist, Image Viewer playlist, and nano playlist sidebars sync chrome via `_sync_playlist_search_button_chrome()`.

### Tabs

Both **Albums** and **Tracks** tabs use the same search field when search is open.

| Tab | Filter target | Method |
|-----|---------------|--------|
| **Albums** | Session queue rows + optional external All Lists rows | `_apply_playlist_search_filter()` — `setHidden()` on list items |
| **Tracks** | Replaces tracklist with cross-library hit list | `_apply_playlist_track_search_filter()` — builds synthetic track rows from `search.track_refs` |

Tracks search survives URL changes while active (`_playlist_track_search_holds_tracklist`). Album search uses row hide/show (no list rebuild for queue matches).

### Matching rules

Implemented in `playlist.py`:

- **`playlist_search_query_matches(text_blob, query)`** — case-insensitive substring; whitespace tokens are **AND**ed.
- **`playlist_entry_search_text(entry, …)`** — builds the album searchable blob from URL, `display_text`, and structured `search` fields.
- **`playlist_track_search_hit_matches(…)`** — track title + optional track URL + album artist/title context.

### Searchable structured metadata (`entry["search"]`)

Populated by `search_fields_from_tralbum_json()` in `bandcamp_tralbum_prefetch.py`:

| Field | Description |
|-------|-------------|
| `artist` | Band / artist name |
| `album` | Album or single-track title |
| `year` | Parsed from release date (`\b(19\|20)\d{2}\b`) |
| `release_date` | Raw publish/release date string |
| `tags` | Bandcamp tags/keywords (genre/style vocabulary) |
| `tracks` | Track title strings |
| `track_refs` | `[{title, url}, …]` per-track links for Tracks-tab search |

Merge/storage: `PlaylistManager.update_url_search_fields()` → saved in session / playlist JSON with the row.

### Enrichment — when `search` gets filled

| Trigger | Display text | `search` fields | Notes |
|---------|--------------|-----------------|-------|
| **Play / `load_url`** (tralbum prefetch) | Yes | Yes | `_apply_playlist_search_fields_from_prefetch` |
| **Display-text background fetch** | Yes | Yes | `_release_metadata_display_text_worker` |
| **Thumbnail API fetch** (`_apply_thumbnail_from_tralbum`) | Yes | **No** | **Gap** — tralbum already parsed |
| **Bulk “Enrich Album Lists for Search…”** | — | Yes | `_PlaylistSearchEnrichWorker` |
| **Lazy All Lists enrich** | — | Yes | `schedule_saved_playlist_search_enrich` |
| **User plays album** | Session row only for `update_url_search_fields` | | Saved JSON via lazy/bulk paths |

**Completeness check:** `PlaylistManager.entry_needs_search_enrichment(entry)` requires artist/album label, tracks, tags, and `track_refs`.

**Display-text queue criterion:** `_url_needs_playlist_display_text_fetch` only checks missing `display_text` — not incomplete `search`. Rows with a title but empty `search` may not get background enrichment until play or bulk enrich.

### All Lists index (existing cache)

- `PlaylistManager.iter_all_libraries_search_entries()` — session + all saved playlists, deduped by normalized URL.
- `PlaylistSidebar._all_libraries_search_cache` — invalidated via `_invalidate_all_libraries_search_cache()` on playlist mutations, enrichment, external-hit actions.

Used for All Lists album filter and Tracks-tab cross-library hits. **Not** a facet index today — full scan per filter pass over entries.

### Other search features (already shipped)

- Result status lines (queue vs external counts)
- Query-token highlighting in album list delegate
- **Add to Queue** context action
- External row double-click → add + load
- Lazy enrichment + thumbnail write-back to source saved JSON (`update_entry_in_named_playlist_file`)

### Performance characteristics

- Album filter: O(n) per debounced pass (180 ms), n = visible list rows + external inserts.
- All Lists: cache amortizes file reads; invalidation on structural changes.
- Enrichment: rate-limited tralbum fetch, shared `_release_metadata_memo` cache.
- No impact on playback hot path.

---

## Part 2 — Smart filter facets (planned upgrade)

### User experience

1. **Filter button** inside the search field on the right.
   - When **×** is hidden: filter sits at the trailing edge.
   - When **×** appears: filter shifts left (second trailing `QLineEdit` action, same pattern as clear).
2. Click filter → **popup menu above** the search field (albumlist menu pattern: frameless `QDialog`, bottom aligned to search bar top).
3. Menu sections — **scrollable lists** with max height (reuse albumlist scrollbar styling, ~200–300px per section or one panel with headers):
   - **Artist** — all distinct artists in scope, A→Z, optional count badge
   - **Year** — distinct years, newest first
   - **Tags / Genre** — Bandcamp tags, frequency then A→Z
   - **Album** (optional) — full titles for scanning
   - **List** (when All Lists on) — source playlist names
4. **Discoverability copy** in menu header: *“Facets from 156 / 179 albums”* + link/hint to **Enrich Lists for Search** when gap is large.
5. **Click facet value** → append token to search field (v1) and re-run debounced filter. User sees immediate results; existing AND-token logic applies.

### v1 non-goals

- Facet prefix syntax (`artist:Foo`) — v2 if AND across two artists feels wrong
- Filter chips row below search bar — v2 polish
- Fuzzy ranking / relevance scoring
- Persisting last-used facet filters across sessions

### v2 (later)

- Structured facets with AND between types (`artist:X` + `tag:Y`)
- In-section typeahead for long tag lists
- **Location** facet (requires artist-page fetch — see metadata expansion)
- Fan-state facets (purchased / wishlisted) — separate data source

---

## Part 3 — Facet index (performance)

### Problem

Building distinct artist/year/tag sets by scanning every playlist entry on **every filter menu open** is fine for ~100–300 albums but should not re-read all JSON files repeatedly when **All Lists** is enabled.

### Solution

**In-memory facet index** on `PlaylistSidebar` (or shared helper used by all sidebar instances):

```python
{
  "scope_key": ("queue",) | ("all_lists",),
  "built_at": monotonic,
  "enriched_count": 156,
  "total_count": 179,
  "facets": {
    "artists": [("RoBKTA", 8), ("Omri Lahav", 3), ...],  # (label, album_count)
    "years": [("2024", 15), ("2023", 22), ...],
    "tags": [("chiptune", 12), ("electronic", 40), ...],
    "albums": [...],   # optional
    "lists": [...],    # all_lists only
  },
}
```

### Build algorithm

1. Collect entries: session queue only, or `_collect_all_libraries_search_entries()` when All Lists checked.
2. For each entry with `search` dict:
   - Increment counters for `artist`, `year`, each `tags[]`, `album`.
   - For All Lists, count `_source_playlist`.
3. Sort facets (artist A→Z, year desc, tags by count desc then A→Z).
4. **Show all values** in scrollable UI — no artificial cap; height cap only.

### Invalidation (reuse existing hooks)

Invalidate facet index when `_invalidate_all_libraries_search_cache()` runs, plus:

- `update_url_search_fields` success
- Playlist add/remove/reorder
- All Lists toggle
- Bulk/lazy enrichment completion

Rebuild on **first filter menu open** after invalidation (defer via `QTimer.singleShot(0)` — no playback impact).

### Complexity

- Single pass O(n × avg_tags) — typically &lt;5 ms for hundreds of albums in Python.
- No disk persistence in v1.

---

## Part 4 — Metadata pipeline improvements

### 4a. Thumbnail path — write `search` when tralbum is already in hand

**File:** `modules/player_window.py` — `_apply_thumbnail_from_tralbum`

After `_apply_playlist_display_text_from_prefetch`, also call `_apply_playlist_search_fields_from_prefetch(url, tralbum=tralbum)`.

**Cost:** Zero extra network.

### 4b. Broaden background metadata queue

**File:** `modules/player_window.py`

Extend candidacy beyond `_url_needs_playlist_display_text_fetch` to include rows where `entry_needs_search_enrichment(entry)` is true (session queue). Same worker, same tralbum cache.

Optionally enqueue from thumbnail batch `metadata_deferred` when search incomplete even if display text exists.

### 4c. Expand `search_fields_from_tralbum_json`

**File:** `modules/bandcamp_tralbum_prefetch.py`

| New field | Source | Facet? |
|-----------|--------|--------|
| `release_type` | `current.type` (album/track/ep semantics) | Yes — “Albums / Singles / …” |
| `label` | band/label fields in tralbum when present | Yes — if populated |
| `track_count` | `len(trackinfo)` | Optional bucket facet |

**Location:** Not in tralbum today. Artist bio scrape (`span.location`) exists in player_window for artist pages. Defer to **deep enrich** pass: one fetch per unique artist subdomain, cache `artist_location` on entries sharing that artist. Not v1.

Update `playlist_entry_search_text()` to include new fields in the searchable blob when added.

### 4d. Re-run bulk enrich

After expanding `search_fields_from_tralbum_json`, users can run **Enrich Album Lists for Search…** again. Merge logic in `update_url_search_fields` is additive — safe.

Update enrich dialog copy to mention new fields when shipped.

---

## Part 5 — UI implementation notes

### Filter button in search field

**File:** `modules/playlist.py` — search bar setup (~line 8368)

```python
# Order: filter action first (inner), clear action second (outer/rightmost)
self._search_filter_action = QAction(...)
self.search_input.addAction(self._search_filter_action, TrailingPosition)
# existing clear action already added
```

`_sync_playlist_search_clear_action` unchanged; filter always visible.

Icon: `fa5s.filter` / themed accent when filter menu open (mirror search button checked state).

### Filter menu popup

New methods on `PlaylistSidebar`:

- `_show_playlist_search_filter_menu()`
- `_build_playlist_search_facet_index()` / `_playlist_search_facet_index` cache
- `_invalidate_playlist_search_facet_index()` → calls existing all-libraries invalidation or parallel flag

Reuse patterns from `player_widgets._show_album_menu`:

- `QDialog` + `QListWidget` per section (or one list with section headers as disabled items)
- `setMaximumHeight` + vertical scrollbar stylesheet from album menu
- Position: menu bottom = search field top − 2px, width ≥ search bar width
- Theme via `_apply_playlist_search_panel_theme` palette

### Click handler

```python
def _on_facet_item_clicked(self, facet_kind: str, value: str):
    # v1: append value to search_input (respect word boundaries)
    # trigger _schedule_playlist_search_filter()
```

Escape / outside click closes menu (album menu outside-click filter pattern).

### Multi-sidebar sync

Detached / IV / nano sidebars: facet index can be built per sidebar instance or shared via `PlaylistManager` + scope key. Prefer **manager-level cache** keyed by `(scope, playlist_revision)` so all sidebars share one index.

---

## Part 6 — Implementation phases

### Phase 1 — Facet index + filter menu (MVP)

**Goal:** Discoverability with existing metadata only.

| Task | File(s) |
|------|---------|
| Facet index builder + invalidation | `playlist.py`, optionally `PlaylistManager` |
| Filter `QAction` in search field | `playlist.py` |
| Upward popup menu with scrollable facet lists | `playlist.py` |
| Click → append query token | `playlist.py` |
| Header stats (enriched / total) | `playlist.py` |
| Theme + filter icon active state | `playlist.py` |

**Acceptance:** Open filter → see artists/years/tags from enriched queue; click artist → search field updates → album list filters.

### Phase 2 — Pipeline gaps (free metadata)

| Task | File(s) |
|------|---------|
| Thumbnail path writes `search` | `player_window.py` |
| Background queue includes incomplete `search` | `player_window.py` |
| Invalidate facet index on search field merge | `playlist.py` |

**Acceptance:** Albums that only received thumbnails now appear in facet lists after background work.

### Phase 3 — Richer `search` fields

| Task | File(s) |
|------|---------|
| `release_type`, `label` in extractor | `bandcamp_tralbum_prefetch.py` |
| Include in `playlist_entry_search_text` | `playlist.py` |
| Optional Release type facet in menu | `playlist.py` |
| Update enrich dialog / patience hint text | `playlist.py` |

**Acceptance:** Re-enrich fills new fields; facets update after invalidation.

### Phase 4 — Polish (optional)

- Tag section inline filter (type-to-narrow)
- Facet chips / structured AND (v2 query model)
- Artist location deep enrich

---

## Part 7 — Testing checklist

### Current search (regression)

- [ ] Albums tab: token AND filter, All Lists external rows, status line, highlighting
- [ ] Tracks tab: cross-library hits, click-to-load, scroll preservation on open
- [ ] Ctrl+F, Esc, detach/IV sync, theme change

### Smart filters (new)

- [ ] Filter icon visible; shifts when × appears
- [ ] Menu opens above search bar, themed, scrolls when many artists/tags
- [ ] All facet values shown (no silent truncation)
- [ ] Click artist/year/tag appends to query and filters correctly
- [ ] All Lists on → facets include saved-list entries; List facet populated
- [ ] Header shows enriched/total; reasonable when many rows un-enriched
- [ ] Index rebuild after enrich completes — new artist appears without restart
- [ ] No measurable lag opening menu with ~500 enriched albums

### Pipeline (phase 2–3)

- [ ] Thumbnail-only row gains `search` after fetch
- [ ] Background queue enriches row without play
- [ ] Bulk re-enrich adds `release_type` where available

---

## Part 8 — File reference

| File | Role |
|------|------|
| `modules/playlist.py` | Search UI, filter, facet index, menu, Tracks/Albums filter |
| `modules/player_window.py` | Enrichment workers, thumbnail pipeline, Ctrl+F, prefetch → search |
| `modules/bandcamp_tralbum_prefetch.py` | `search_fields_from_tralbum_json`, tag normalization |
| `modules/player_widgets.py` | Album menu popup pattern (reference for scroll + position) |

### Key symbols (current)

| Symbol | Location |
|--------|----------|
| `playlist_entry_search_text` | `playlist.py` |
| `playlist_search_query_matches` | `playlist.py` |
| `search_fields_from_tralbum_json` | `bandcamp_tralbum_prefetch.py` |
| `entry_needs_search_enrichment` | `playlist.py` `PlaylistManager` |
| `_collect_all_libraries_search_entries` | `playlist.py` `PlaylistSidebar` |
| `_apply_playlist_search_fields_from_prefetch` | `player_window.py` |
| `_apply_thumbnail_from_tralbum` | `player_window.py` |

---

## Related docs

- [`2026-06-18-playlist-album-search.md`](2026-06-18-playlist-album-search.md) — original album search feature (partially superseded for Tracks tab)
- [`2026-06-18-playlist-persistence-and-thumbnail-fetch.md`](2026-06-18-playlist-persistence-and-thumbnail-fetch.md) — thumbnail batch pipeline
- [`DATA_TRALBUM_PREFETCH.md`](DATA_TRALBUM_PREFETCH.md) — tralbum API / prefetch

---

*Document version: 2026-06-18 — smart filter facet spec and implementation plan.*
