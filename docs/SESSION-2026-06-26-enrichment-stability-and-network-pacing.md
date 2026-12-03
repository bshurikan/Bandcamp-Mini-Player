# Session 2026-06-26 - Auto-enrichment, anti-meltdown stability, network pacing, and blind-spot fixes

Companion to `SESSION-2026-06-26-rendering-perf-and-progress-bar.md`. That doc covers the rendering /
menu / progress-bar work; **this** doc covers the rest of the day: the auto-enrichment feature and
its utility window/badge, the UI freeze ("meltdown") fix, the shared network pacing / shutdown
machinery (incl. the artist-thumb token pool), the shared facet index, and the seven
blind-spot/optimization items. Several of these build directly on
`SESSION-2026-06-25-artist-thumbs-and-filter-menu-perf.md`.

---

## 1. The "meltdown" - UI freezing / stops painting with auto-enrich on

**Symptom:** With auto-enrich enabled (especially after importing a new list, alongside thumbnail +
artist-thumb retrieval), the UI would freeze, widgets disappear, the badge go blank, and eventually
the app stopped painting. Reproducible even on an older build, pointing at a structural issue rather
than a recent regression.

**Root cause:** The recursion guard added on 2026-06-25 (`keyboard_focus.py`,
`QApplication.notify` depth counter) used a **class/module-level counter that was not thread-safe**.
Under heavy `processEvents`-driven nesting from multiple background workers, interleaved `notify()`
calls corrupted the depth counter, so the guard either tripped spuriously (dropping essential paint/
layout events) or leaked depth - the app stopped repainting.

**Fix:** `modules/keyboard_focus.py` - the depth counter is now **thread-local**
(`_notify_tls = threading.local()`). Each thread tracks its own `notify` depth, so the guard is
correct under concurrent dispatch. Essential UI events are no longer dropped, and the guard still
prevents genuine `RecursionError` blowups.

**Status:** User confirmed stability - "no more crashing after import with enrich running."

---

## 2. Auto-enrichment feature (opt-in background metadata backfill)

Opt-in, default **off**. Keeps older saved lists' search metadata (artist, album, tags, track
titles, per-track links) backfilled slowly in the background so library search stays complete.

### Behavior
- **Continuous, not batched.** Runs like a manual enrich, proceeding through albums one at a time
  (earlier it ran in visible batches with awkward "paused between batches" gaps).
- **Concurrent with thumbnail/artist-thumb backfill.** The earlier gate that made auto-enrich wait
  for downloads to finish was removed (manual enrich already ran concurrently fine); the
  `_backfill_pacing_slow` "Queued - finishing downloads..." branch was dropped from
  `_auto_enrich_now_is_idle()`.
- **Pauses while playing**, respects rate limits, starts **earlier after startup** once the app has
  settled.
- **Triggers:** enabled state + idle conditions; picks up rows that still need enrichment (see
  `search_enrichment_pending` / `collect_search_enrichment_tasks`).

### UI
- **Playlist menu:** a checkable "Keep Lists Enriched Automatically" toggle (no icon, matches the
  other check items). Wired to `set_auto_enrich_enabled`.
- **Filter menu:** a themed checkbox (themed text color, not default grey).
- **Coffee icon + "Auto Enriching..." title** so it visually matches the manual enrich flow.

---

## 3. Enrichment utility window + minimized badge

The shared progress UI for both manual and auto enrichment is
`ThemedFanImportFetchProgressDialog` (`modules/dialog_theme.py`), which can minimize to
`_EnrichMinimizedBadge`.

### Position persistence (the main ask)
- **Persists across sessions** (not just within a session) and works on **multi-monitor** setups
  (clamps to a visible screen; falls back for legacy keys).
- **Shared between auto and manual** enrich, but **badge and window positions are stored
  separately**: the badge restores to the same spot for both auto and manual; the expanded window
  restores to the same spot for both auto and manual; badge vs window are independent.
- Implemented via the player window's shared store: `_enrich_dialog_saved_positions()` /
  `_enrich_dialog_store_position()`, with a dedicated save `QTimer` for reliability.

### Badge polish
- **Concise state text** to avoid truncation, e.g. "Album 1 of 20", "Paused between batches",
  "Loading URL", "Paused - rate limited..." (replaced long strings like "enrichment resumes
  automatic..." and "Paused between batches - res...").
- **Closes with the app.** `_shutdown_enrich_workers_and_badges()` (in `player_window.py`
  `closeEvent`) cancels auto + manual enrich workers and closes their dialogs/badges so nothing
  outlives the window.
- **"Jumble geometry flash" fixed.** When collapsing to a badge (or opening directly as a badge) the
  badge is realized at `setWindowOpacity(0.0)`, positioned, then faded in - no flicker at the old
  geometry. `_auto_enrich_ensure_dialog` calls `_show_badge()` + `_start_theme_poll()` directly
  instead of `dlg.show()`.

---

## 4. Network pacing, shutdown, and the shared token pool

All Bandcamp page/API fetches share one limiter so background workers (thumbnail backfill,
artist-thumb piggyback, enrichment, import expansion) don't collectively trip 429s.

### Global network shutdown signal
`modules/bandcamp_tralbum_prefetch.py`:
- `_network_shutdown = threading.Event()`, `bandcamp_begin_network_shutdown()`,
  `bandcamp_network_shutdown_requested()`.
- Checked at the top of `bandcamp_acquire_request_slot` and `bandcamp_rate_limit_sleep_if_needed`
  and inside their sleep loops, and before issuing HTTP in `fetch_desktop_release_html` /
  `_fetch_tralbum_api_json`. On shutdown they bail immediately so worker threads exit gracefully
  instead of blocking app close.
- `player_window._shutdown_enrich_workers_and_badges` calls `bandcamp_begin_network_shutdown()`
  first thing, so in-flight background network work unwinds promptly.

### Source-keyed slow pacing (the token pool coordination)
- `_pacing_slow_sources: set[str]` replaces the old single boolean.
- `bandcamp_set_request_pacing_slow(active, *, source="backfill")` adds/removes a source; the
  effective slow state is "any source wants slow." Logs:
  `[Bandcamp] request pacing slow=<bool> sources=[...]`.
- Large enrichment runs engage their own source (`enrich:<id>`) when `len(tasks) >= 60`; thumbnail
  backfill uses `"backfill"`. So enrichment + backfill coordinate pacing instead of fighting.

### Artist-thumb / page fetch went through the shared bucket (429 burst fix)
- `modules/utils.py` `fetch_bandcamp_page_html` previously bypassed the shared limiter, causing
  bursts of 429s on the artist-thumb path. It now (lazy-imports to avoid a cycle):
  - calls `bandcamp_rate_limit_sleep_if_needed()` + `bandcamp_acquire_request_slot()` before the
    request (draws from the global token bucket),
  - checks `bandcamp_network_shutdown_requested()` and raises `RuntimeError` on shutdown (clean
    worker exit),
  - on HTTP 429 calls `bandcamp_note_rate_limit(...)` so this path contributes to the unified
    backoff.
- Result: zero 429s observed on the artist-thumb path after the change.

---

## 5. Shared facet index across sidebars (version-stamped)

Previously each `PlaylistSidebar` (regular, nano, image-viewer) built and held its own facet index
for the filter menu - redundant work and memory for identical scopes.

`modules/playlist.py`:
- `PlaylistManager` now owns a shared, version-stamped cache: `_facet_index_shared`,
  `_facet_index_version`, `_facet_index_lock`, with `facet_index_version()`,
  `bump_facet_index_version()`, `get_shared_facet_index(scope_key)`,
  `put_shared_facet_index(...)`.
- Sidebars check the shared cache (with version check) before building, publish results back, and
  invalidation bumps the global version (clearing all shared indexes at once).
- `facet_prewarm_*` helpers carry `_built_at_version` so a stale off-thread build is discarded if the
  version moved on.

Combined with prewarming (below), nano/IV usually **adopt the already-built shared index** instead of
rebuilding.

---

## 6. Seven blind-spot / optimization items (shipping audit)

1. **Import worker shutdown** (`import-teardown`) - the bulk-import `_FanImportFetchWorker` and its
   nested `QEventLoop` are now tracked on `PlaylistManager` (`_active_import_worker`,
   `_active_import_loop`) and cancelled/quit during app close so they can't hang shutdown or linger.
2. **Icon cache LRU** (`icon-lru`) - `modules/icons.py` `_ICON_CACHE` is now a bounded `OrderedDict`
   (`_ICON_CACHE_MAX = 1024`) with LRU promotion + eviction, so dynamic accent colors can't grow it
   without bound.
3. **Bounded enrich HTTP shutdown** (`shutdown-http`) - in-flight reads can't outlast shutdown (see
   §4 network shutdown signal).
4. **Unified scan cache** (`scan-cache`) - `iter_all_libraries_search_entries` now reads via
   `_read_playlist_rows_cached` (mtime/size cache) instead of re-reading files.
5. **Shared facet index** (`shared-facet`) - see §5.
6. **Prewarm nano/IV facets on creation** (`prewarm-nano-iv`) -
   `player_window._prewarm_sidebar_facets_soon(sidebar)` is called right after the nano and
   image-viewer sidebars are created, so their first filter-menu open is warm (usually adopts the
   shared index).
7. **Enrich pacer** (`enrich-pacer`) - large enrichment runs request source-keyed slow pacing so they
   stagger against thumbnail backfill (see §4).

---

## 7. UI polish (smaller items from the day)

- **"Load Album List" submenu** shows a `Current: <list_name>` header.
- **Import Collection** flow fixes (cancel/save-first abort handling, chooser selection persistence,
  save-failure surfacing).
- **Load Album List submenu hover states:** themed accent **outline** on the playlist-name button;
  edit icon -> accent on hover, delete icon -> red on hover (`_HoverIconSwapFilter`).
- **Settings > General:** the progress-bar effect **speed slider + default button stay active** even
  for non-animated effects (no more confusing disabled controls).
- **Em-dashes removed** from user-facing text (titles/labels/links) in favor of hyphens, to avoid the
  "AI-generated" look (e.g. "Queue - finishing downloads...").
- **Benign Qt geometry warning suppressed** (`QWindowsWindow::setGeometry`) via the Qt message
  handler (`_qt_msg_is_fully_suppressed`).

---

## Files touched (this doc's scope)

| File | What |
| --- | --- |
| `modules/keyboard_focus.py` | thread-local notify-depth guard (`_notify_tls`) - the meltdown fix |
| `modules/bandcamp_tralbum_prefetch.py` | `_network_shutdown` event + begin/requested helpers; source-keyed `_pacing_slow_sources` + `bandcamp_set_request_pacing_slow(source=...)`; shutdown checks in slot/sleep/HTTP paths |
| `modules/utils.py` | `fetch_bandcamp_page_html` routed through shared bucket + shutdown-aware + 429 note |
| `modules/playlist.py` | shared version-stamped facet index; `search_enrichment_pending`; import-worker tracking; unified scan cache; enrich worker source-keyed pacing; auto-enrich task collection; UI menu items |
| `modules/player_window.py` | `_shutdown_enrich_workers_and_badges` (network shutdown + worker/badge teardown); `_prewarm_sidebar_facets_soon`; auto-enrich orchestration; enrich dialog position store |
| `modules/dialog_theme.py` | shared auto/manual enrich position persistence; badge flash fix; concise badge text; em-dash removal |
| `modules/icons.py` | bounded LRU `_ICON_CACHE` |
| `modules/dialogs.py` | progress-bar speed controls always active |
| `modules/player_widgets.py` | prewarm IV sidebar facets on creation |

---

## Cross-references
- `SESSION-2026-06-25-artist-thumbs-and-filter-menu-perf.md` - the facet-index rewrite, scandir/hash
  thumb resolution, off-thread prewarm, and the **initial** (non-thread-safe) recursion guard this
  session hardened.
- `SESSION-2026-06-26-rendering-perf-and-progress-bar.md` - the rendering/menu/progress-bar work.
- `docs/HANDOFF.md` - higher-level status.
