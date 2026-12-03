# Helper ↔ main app performance overhaul — plan

**Status:** Phase 1–2 core **landed**; follow-up polish **landed** 2026-06-30 (same session arc). Phase 3 remains optional polish.  
**Created:** 2026-06-30  
**Last updated:** 2026-06-30  
**Goal:** Make the helper relationship feel *lighter* than in-process enrichment — fast, responsive main app, smooth background backfill.

---

## 1. Context — what we have today

The enrichment **helper** (`modules/helper_main.py`, launched via `--helper`) owns network fetch + HTML/tralbum parse and is the **sole writer** of `results.sqlite`. The GUI polls the store and coordinates background work in **three pipelines** (only two are named “Job A/B” in code):

| Pipeline | Code / kinds | Purpose | Badge / UI |
|----------|--------------|---------|------------|
| **Job A** | `KIND_META \| KIND_SEARCH`, priority **0** | Tracked **search-facet** enrichment (artist, album, tracks, tags) | `Albums N of M` badge; cancellable per session |
| **Job B** | `KIND_META \| KIND_THUMB`, priority **1** | Continuous **album thumb + display title** backfill | Untracked; whole library; backs off when fully covered |
| **Artist thumbs** | `KIND_ARTIST_BIO` (separate enqueue path) | **Artist bio / facet images** for filter menus | Untracked; session backfill + deferred library repair |

**Job A** stops when search metadata is complete (or user excludes unresolvable URLs). **Job B** walks the full library but reschedules every **5 minutes** when a pass finds nothing to enqueue. **Artist thumbs** converge over time via session backfill, piggyback on play/enrich, and a deferred library repair pass.

When the helper queue is empty, the child process **stays alive** (heartbeat ~2s, idle sleep ~250ms) so work can resume without a cold start. The main app still polls `results.sqlite` but at a **lower rate when idle** (see §4.1).

### Work-kind bitmask (`results_store.py`)

```
KIND_META = 1    KIND_THUMB = 2    KIND_ARTIST_BIO = 4    KIND_SEARCH = 8
```

Kinds-aware IPC dedup (`_helper_enqueued_kinds`) lets Job A and Job B request different work for the same URL without one swallowing the other.

---

## 2. What landed (2026-06-30)

### Phase 1 — quick wins

| # | Task | Status | Notes |
|---|------|--------|-------|
| 1.1 | Adaptive results reader | **Done** | 500ms active / **2s when helper queue empty** / 2.5s during Job A monitor |
| 1.2 | Fingerprint-gated enrich scan | **Done** | `_AutoEnrichScanRunnable` reuses `LibraryIndex` when fingerprint unchanged |
| 1.3 | Startup serialization | **Partial** | Library index arms auto-enrich from `_on_library_index_ready`; artist-thumb full scan **deferred to 90s** |
| 1.4 | Lists facet disk cache | **Existing** | `.facet_index_all_lists.json` / `.library_index_cache.json` patterns |
| 1.5 | Throttle thumb prewarm repaints | **Open** | Visible-row prioritization exists; full prewarm repaint throttle not done |

### Phase 2 — `LibraryIndex`

| # | Task | Status | Notes |
|---|------|--------|-------|
| 2.1 | `modules/library_index.py` + shared slot | **Done** | `LibraryIndex` frozen dataclass; `peek_library_index` / `publish_library_index` |
| 2.2 | `build_library_index_readonly()` | **Done** | Single walk: lists facet, entries, `search_missing_urls`, fingerprints |
| 2.3 | Startup pipeline | **Done** | Facet prewarm chains from `_on_library_index_ready`; early auto-enrich arm |
| 2.4 | Lists filter menu | **Done** | `get_browse_list_facet_source` prefers index |
| 2.5 | Job A metric + scan | **Done** | `search_missing_tasks()`; `search_work_depth()` for stall detection |
| 2.6 | Job B feed snapshot | **Done** | `_HelperFeedScanRunnable` uses `peek_library_index().all_release_urls` when available |
| 2.7 | Facet prewarm inputs | **Partial** | Index feeds lists facet; full facet build still walks entries separately |
| 2.8 | Batched persist | **Done** | `search_only=True` default on Job A heartbeats; 30s interval; finalize forces full persist |
| 2.9 | Disk cache | **Done** | `.library_index_cache.json` via `schedule_library_index_disk_save` |

### Job A / helper coordination fixes (same session)

- **Job A priority 0** vs Job B priority 1 — search work preempts thumb backlog
- **Stall detection** uses `search_work_depth()` (not full queue depth) so thumb-only backlog doesn’t block completion
- **Progress / cancel math** counts `search_newly_completed` only (not raw persist row counts)
- **Auto-enrich completion popup** matches manual enrich summary
- **Unresolved enrich dialog** — clickable URLs, exclude from future runs
- **`skip_search_enrichment` parse fix** — `_parse_playlist_data` now preserves the flag (exclude actually worked on disk but scan ignored it)
- **Exclude UX** — no redundant confirmation popup; exclude runs off UI thread; candidate-file substring prefilter
- **Helper heartbeat thread** during long enrich (`helper_main.py`)

### Performance polish (follow-up, same day)

| Item | Status | Files |
|------|--------|-------|
| **Visible / now-playing helper priority** | **Done** | `_helper_prioritize_urls`, scroll hook, `load_url` debounce → `prioritize` IPC |
| **Adaptive idle sqlite poll** | **Done** | `_results_store_reader_interval_ms`; supervisor syncs interval |
| **Lightweight index refresh on persist** | **Partial** | `schedule_library_index_rebuild()` after search completions; full facet refresh still at finalize |
| **Startup artist-thumb repair** | **Done** | Session-only at **20s**; full library at **90s**; `_read_playlist_rows_cached` in repair plan |
| **Debug launcher** | **Done** | `App_Launch_Helper_Debug (Light).bat` |

---

## 3. Problem statement (original — mostly addressed)

### Symptoms (before)

- App felt **heavier at idle** with helper + auto-enrich enabled
- Brief hitches when enrich badge **started** or **cancelled**
- Filter menus fast after warm, but **facet rebuild churn** after enrich persist
- Multiple subsystems each **re-read every saved-list JSON**

### Root causes — current status

| Cause | Status |
|-------|--------|
| Job A heartbeat full-library walk × 2 | **Mitigated** — `LibraryIndex` reuse + `search_only` persist |
| Results reader 500ms always | **Mitigated** — 2s when helper queue empty |
| Job B rebuilds snapshot every pass | **Mitigated** — index-backed snapshot; 5 min backoff when idle |
| Duplicate full-library views | **Mitigated** — shared `LibraryIndex` |
| Aggressive facet invalidation | **Partial** — suppressed during Job A; incremental patch still open |
| Startup pile-up | **Mitigated** — deferred artist-thumb library scan; index-gated auto-enrich |
| Eager thumb prewarm repaints | **Open** |

### Non-goals (unchanged)

- Do **not** move enrichment back in-process
- Do **not** disable Job B to “feel faster”
- Do **not** remove stale-while-revalidate (menus would regress)
- Do **not** increase helper concurrency against Bandcamp rate limits

---

## 4. Architecture — `LibraryIndex`

### 4.1 Concept

A single **shared, versioned library snapshot** owned by `PlaylistManager`, built off-thread, read by all consumers on the GUI thread via cheap pointer swap.

```
┌─────────────────────────────────────────────────────────────┐
│                     PlaylistManager                          │
│  ┌─────────────────────────────────────────────────────┐    │
│  │ LibraryIndex (immutable snapshot per version)        │    │
│  │  • library_fingerprint (mtimes/sizes)                │    │
│  │  • paths_fingerprint (list file set)                 │    │
│  │  • lists_facet[]: { name, count }                    │    │
│  │  • search_missing_urls (Job A metric)                │    │
│  │  • entries[] + all_release_urls (Job B / search)     │    │
│  └─────────────────────────────────────────────────────┘    │
│         ▲ build off-thread    │ readers (GUI, cheap)       │
│         │ invalidate on       ▼                              │
│    playlist save / enrich persist / exclude                  │
└─────────────────────────────────────────────────────────────┘
```

### 4.2 API (implemented)

- `modules/library_index.py` — `LibraryIndex`, `build_library_index_readonly()`
- `PlaylistManager.peek_library_index()` / `get_library_index_for_fingerprint()` / `schedule_library_index_rebuild()`
- On-disk: `.library_index_cache.json`

### 4.3 Consumers migrated

| Consumer | Source |
|----------|--------|
| Lists filter submenu | `index.lists_facet` |
| Job A scan / badge | `index.search_missing_urls` |
| Job B feed snapshot | `index.all_release_urls` |
| Enrich gate warm | `search_enrichment_pending` + cached gate |
| Exclude / persist | `schedule_library_index_rebuild()` after writes |

---

## 5. Helper ↔ main protocol

### 5.1 Adaptive results reader (implemented)

| Mode | Interval | When |
|------|----------|------|
| Active work | **500ms** | Helper queue has items |
| Idle | **2000ms** | `queue_depth == 0`, helper not paused |
| Job A monitor | **2500ms** | `_helper_enrich_monitor_active` |

Reader applies rows to **session queue** entries on screen; saved-list persist is batched separately.

### 5.2 Batched sqlite → JSON persist (implemented)

- Job A heartbeats: `apply_results_store_enrichment_to_saved_lists(..., search_only=True)` at most every **30s** (or every heartbeat while monitor active via `_persist_every_scan`)
- Finalize / cancel: `search_only=False` forced persist off-thread
- Files with no `entry_needs_search_enrichment` rows are **skipped** during `search_only` passes

### 5.3 Priority lane (implemented — Phase 3.3)

- `_helper_prioritize_urls()` → `{"cmd":"prioritize","urls":[...],"priority":0}`
- Triggered on: playlist scroll (visible rows), `load_url` (debounced 400ms)
- **Perceived** responsiveness win; does not reduce total network work

### 5.4 IPC evolution (still open)

- Helper stdout `batch_done` event → single sqlite poll (Phase 3.2)
- Cursor-based feed chunks instead of re-sending URL lists

---

## 6. Idle / completion behaviour

| State | Main app | Helper process |
|-------|----------|----------------|
| Job A complete | Badge closes; slow auto-recheck if auto-enrich on | Drains Job B / artist-bio queue |
| Job B full pass, nothing to enqueue | Feeder backs off **5 min** | Idle loop, heartbeat |
| User navigating / playing | `enrichment_should_yield()` → helper **paused** | Waits on `_paused` |
| App close | Flush persist to saved lists; `shutdown` IPC | Exits cleanly |

---

## 7. Phase 3 — future optimization options

Ranked by expected impact vs effort:

| Priority | Task | Impact | Effort | Notes |
|----------|------|--------|--------|-------|
| **High** | **3.1 Incremental facet patch** | High — fewer 400–600ms GIL rebuilds | Medium | Patch artist/year/tag counts per changed URL; full rebuild only on list membership change |
| **High** | **3.2 Helper push events** | Medium — less ambient sqlite polling | Low–medium | `{"event":"batch_done"}` on stdout; reader wakes once per batch |
| **Medium** | **1.5 Throttle thumb prewarm repaints** | Medium on 1k+ lists | Low | Repaint visible rows ±margin only in `_AsyncThumbnailLoader._do_repaint` |
| **Medium** | **2.7 Complete facet prewarm migration** | Medium | Medium | `facet_prewarm_build_offthread` reads `index.entries` only — no second file walk |
| **Medium** | **3.4 Pre-create enrich badge widget** | Low–medium perceived | Low | Remove first-badge construction hitch on first auto-enrich |
| **Low** | **3.5 Lighter enrich scan** | Low (mostly done) | Low | Entry dicts only when persisting; URL/norm scan already via index |
| **Low** | **Startup status line (debug)** | Diagnostic only | Low | Log Job A/B state + helper queue depth in light debug launcher |
| **Low** | **Central exclude registry** | Correctness edge case | Medium | `.search_enrich_excluded.json` if duplicate URLs across lists cause drift |
| **Optional** | **Manage excluded releases UI** | UX | Medium | Review / undo `skip_search_enrichment` rows |

**Not recommended:** disabling helper or Job B for “performance” — falls back to in-process GIL contention.

---

## 8. Testing & metrics

### Manual acceptance

- [x] Auto-enrich badge start / cancel: no perceptible GUI freeze (large library) — *much improved; report if regression*
- [x] Filter menus (Lists) open instantly after warm
- [x] Enrich badge `N of M` accurate; stall / cancel math fixed
- [x] Exclude unresolvable URLs → future runs skip them
- [x] Cancel → summary instant; Job B continues
- [ ] Drag-drop scroll preserved — unrelated to helper plan
- [ ] URL load + Albums tab scroll to now-playing — unrelated
- [ ] Phase 3 incremental facet — not yet implemented

### Debug logging (useful during further work)

- `[Helper enrich] Run settled` — Job A completion diagnostics
- `[Helper] Job B fed N thumb/text URL(s)` — Job B activity
- `[Artist thumb] Placeholder heal (session)` vs `(session+lists)` — startup defer working
- `[ResultsStore] reader interval=…` — add temporarily if tuning idle poll

### Profiler targets (large library, ~5k+ albums)

| Metric | Before | After Phase 2 + polish (approx.) |
|--------|--------|----------------------------------|
| Job A heartbeat (unchanged fingerprint) | 400ms–2s | &lt;100ms typical (index reuse) |
| Full library walks per minute (idle enrich) | 15–30+ | 1–2 |
| Startup artist-thumb scan at 14s | Full library parse | **Session only**; library at 90s |
| Results reader polls/min (idle) | ~120 | ~30 |

---

## 9. File map

| Area | Path |
|------|------|
| Helper process | `modules/helper_main.py` |
| Library index | `modules/library_index.py` |
| Job A / B / artist-bio orchestration | `modules/player_window.py` (~28800–29900, ~3750–3860, ~14200–14320) |
| Enrich scan runnable | `modules/player_window.py` `_AutoEnrichScanRunnable` |
| Job B feed runnable | `modules/player_window.py` `_HelperFeedScanRunnable` |
| Results store reader | `modules/player_window.py` `_results_store_reader_tick` |
| Exclude / persist / parse cache | `modules/playlist.py` (`exclude_urls_from_search_enrichment`, `_parse_playlist_data`, `apply_results_store_enrichment_to_saved_lists`) |
| Artist thumb repair plan | `modules/playlist.py` `compute_artist_thumb_repair_plan` |
| Work queue / kinds | `modules/results_store.py` |
| Debug launcher | `App_Launch_Helper_Debug (Light).bat` |

---

## 10. Related docs

- `docs/SESSION-2026-06-26-enrichment-stability-and-network-pacing.md` — auto-enrich, rate limits, meltdown fixes
- `docs/SESSION-2026-06-25-artist-thumbs-and-filter-menu-perf.md` — facet menu perf history
- `docs/HANDOFF.md` — enrichment + rate-limit context
- `docs/TIMER_BUDGET.md` — GUI timer discipline

---

## 11. Summary

The helper now owns fetch/parse off-process; the main app’s remaining cost is **coordination** (sqlite polls, index rebuilds, facet refresh, startup warmers). Phase 1–2 plus the 2026-06-30 polish addressed the worst of that: shared `LibraryIndex`, fingerprint-gated scans, batched search-only persist, idle reader backoff, deferred artist-thumb library scan, and visible/now-playing helper priority.

**Next high-value work:** incremental facet patch (3.1) and helper push events (3.2) if further idle lightness is needed.
