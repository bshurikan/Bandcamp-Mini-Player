# PLAN: Background Helper Process Architecture

Status: **Design / proposal** (no code yet)
Date: 2026-06-28
Author: perf work follow-up (large-library GUI responsiveness)

---

## 1. Problem statement

On large sessions (~5,700 queue entries, ~7,200 across all lists) the GUI stutters
while background work runs at startup and during browsing. After a round of in-process
optimizations (see §11) the worst case dropped from **multi-minute hard freezes** to a
**~27s "choppy" window** (`WebEnginePoll` ~`2.17/s` vs the healthy `~5–9/s`) that recovers
once autoplay settles. Representative log:

```
12:18:56  [Thumbnails] Starting batch resolve for 5746 playlist URLs
12:19:17  [WebEnginePoll] 26.7s window: total=2.17/s        ← choppy (sweep + autoplay + enrich overlap)
12:19:27  [WebEnginePoll] 10.0s window: total=8.60/s        ← recovered
12:19:31  [Thumbnails] Batch local resolve done: local=1962 network_queued=3784
12:19:39  [WebEnginePoll] 12.0s window: total=3.35/s        ← network-fetch trickle dip
```

The remaining stutter is **not a bug** — it is the structural ceiling of doing
fetch + parse + image work in the **same process** as the Qt GUI.

### Why in-process has a ceiling

- **One GIL.** Background thread pools hide network *latency* (socket waits release the
  GIL), but the CPU-bound parts — JSON parsing of tralbum responses, HTML parsing for
  artist bio images, and `QPixmap` decode/scale for thumbnails — **hold the GIL** and
  steal cycles from the GUI's event loop.
- **One main thread.** All Qt UI mutation must occur on it. So even with perfect
  threading, result-application competes with painting, playback polling, and input.

We have squeezed most of the constant out (O(1) lookups, memoized normalization, coalesced
repaints, bounded pools, throttled disk writes). To go further we must **remove the
GIL-bound fetch/parse/decode work from the GUI process entirely.**

---

## 2. Goals / non-goals

### Goals
- Move all **fetching, parsing, and image decode/scale** off the GUI process.
- Keep the GUI process responsive (target: `WebEnginePoll` stays `>4/s` during bulk backfill).
- Centralize Bandcamp **rate limiting** in one place.
- **Crash isolation**: a parser/network failure cannot disrupt playback.
- No regression to existing data (session JSON, saved lists, thumbnail cache) and no new
  corruption risk.

### Non-goals
- Moving UI mutation off the main thread (impossible with Qt; not attempted).
- Replacing the WebEngine playback path.
- Changing the user-visible enrichment behaviour/opt-in semantics.

---

## 3. Architecture overview

```
┌────────────────────────────┐         ┌──────────────────────────────────┐
│  GUI process (PySide6)      │         │  Helper process (no Qt)           │
│                             │         │                                   │
│  • WebEngine playback       │         │  • Work queue (SQLite-backed)     │
│  • Playlist / sidebars      │         │  • Tralbum/metadata fetch         │
│  • Reads results store      │ cmds    │  • Thumbnail download/decode/scale│
│  • Coalesced UI flush       │────────▶│  • Artist bio fetch + HTML parse  │
│  • Owns session/list JSON   │ (pipe)  │  • Search-field derivation        │
│                             │         │  • Bandcamp rate limiter          │
│  • Polls results store ◀────┼─────────┤  • Writes results store + JPGs    │
└────────────────────────────┘ results └──────────────────────────────────┘
            │  (WAL)                                  │  (WAL)
            └───────────────  results.sqlite  ────────┘
                              thumbnails/*.jpg
                              cover_art/*.jpg
```

Two communication channels:
1. **Command channel** (GUI → helper): small control messages — "enrich these URLs",
   "prioritize this visible set", "pause" (foreground active), "auth cookies refreshed",
   "shutdown". A `multiprocessing` pipe/queue or a tiny stdin JSON-lines protocol.
2. **Results store** (helper → GUI): a **SQLite DB in WAL mode** the helper writes and the
   GUI polls. This decouples the two; the GUI never blocks on the helper.

---

## 4. Process responsibility split

| Concern | Owner | Notes |
|---|---|---|
| WebEngine page / playback | GUI | unchanged |
| Playlist data model, session + saved-list JSON | **GUI (sole writer)** | helper never writes these |
| Applying display text / thumbnails / search fields to rows | GUI main thread | via existing coalesced flush |
| Tralbum/release metadata fetch (`fetch_release_tralbum`) | **Helper** | |
| Thumbnail resolve: download + decode + scale → `thumbnails/*.jpg` | **Helper** | bcbits 160px tier (`fmt=7`) as today |
| Cover-art download → `cover_art/*.jpg` | **Helper** | |
| Artist bio image fetch + HTML parse (`fetch_bandcamp_page_html`, `artist_bio_image_lookup_from_bandcamp_html`) | **Helper** | |
| Search-field derivation (`search_fields_from_tralbum_json`) | **Helper** | |
| Nav/display text derivation (`nav_metadata_from_tralbum_json`) | **Helper** | |
| Bandcamp request pacing / rate limiting | **Helper** | one limiter for all helper work |
| Results store (`results.sqlite`) | **Helper (sole writer)**, GUI reader | WAL mode |

The split's golden rule: **each file/DB has exactly one writer process.** Session and
saved-list JSON → GUI only. Results DB + image caches → helper only. The GUI *merges*
helper results into its JSON on its own schedule (e.g. on save/close), reading the DB.

---

## 5. Results store schema (SQLite, WAL)

```sql
CREATE TABLE IF NOT EXISTS enrichment (
    norm_url        TEXT PRIMARY KEY,   -- normalized URL (matches GUI's get_normalized_url_for_match)
    display_text    TEXT,
    cover_art_url   TEXT,
    thumbnail_path  TEXT,               -- absolute path to thumbnails/<hash>.jpg
    cover_path      TEXT,
    artist          TEXT,
    artist_thumb_key TEXT,
    artist_bio_image_url TEXT,
    search_json     TEXT,               -- serialized search fields blob
    tralbum_source  TEXT,               -- 'api' | 'html'
    state           TEXT,               -- 'pending' | 'done' | 'error' | 'none_confirmed'
    updated_at      INTEGER,            -- epoch ms; GUI polls "WHERE updated_at > :last_seen"
    error           TEXT
);
CREATE INDEX IF NOT EXISTS idx_enrichment_updated ON enrichment(updated_at);

CREATE TABLE IF NOT EXISTS work_queue (
    norm_url   TEXT PRIMARY KEY,
    url        TEXT,                    -- canonical fetch URL
    priority   INTEGER,                 -- 0 = visible/now-playing, 1 = queue, 2 = backfill
    kinds      INTEGER,                 -- bitmask: 1=meta 2=thumb 4=artist_bio 8=search
    enqueued_at INTEGER
);
```

- GUI applies updates with one indexed query per poll:
  `SELECT * FROM enrichment WHERE updated_at > ? ORDER BY updated_at LIMIT N`, then feeds
  each row to the **coalesced** `_flush_dirty_playlist_rows` path.
- `norm_url` is the join key, identical to the GUI's normalization (must share the exact
  normalization function — see §9).

---

## 6. Command channel protocol

JSON-lines over a `multiprocessing.connection`/pipe (or `QProcess` stdin). Small, rare,
non-blocking. Example messages:

```jsonc
{"cmd": "enqueue", "items": [{"url": "...", "priority": 1, "kinds": 15}]}
{"cmd": "prioritize", "urls": ["..."], "priority": 0}     // visible rows / now playing
{"cmd": "pause"}                                          // foreground busy (load/autoplay/search)
{"cmd": "resume"}
{"cmd": "auth", "cookie_header": "..."}                   // Bandcamp session cookies
{"cmd": "shutdown"}
```

The helper acks via a `helper_status` row in the DB (heartbeat + queue depth), so the GUI
can show progress and detect a dead helper without a synchronous round-trip.

---

## 7. Auth / cookie handoff

Enrichment needs the logged-in Bandcamp session for `fan`/`tralbum_details` calls. The GUI
already derives a cookie header from the WebEngine profile
(`_fan_bandcamp_cookie_header_from_profile` / `_fan_cookie_header_from_qnetwork_cookies`).

- On helper launch and whenever cookies are refreshed/backed up, the GUI sends
  `{"cmd": "auth", "cookie_header": ...}`.
- The helper uses a plain `requests`/`urllib3` session with that header — it does **not**
  need a WebEngine instance (today's enrichment already uses `tralbum_details` over HTTP).
- Cookies are passed in-memory over the pipe, **not** written to disk by the helper.

---

## 8. Rate limiting

Today pacing lives in `bandcamp_tralbum_prefetch` (`request pacing slow=True ...`). Moving
all network egress into the helper means **one limiter governs everything** (meta + thumb +
bio), which is strictly better than today's shared-bucket hysteresis split across GUI
threads. The foreground page-load path stays in the GUI process and is unaffected; the
helper simply backs off (via `pause`) while the GUI signals foreground activity.

---

## 9. GUI-side integration

Minimal, because the lean GUI contract already exists from prior work:

- **Reader timer**: a `QTimer` (e.g. 500ms, paused during page load/autoplay/search like
  `enrichment_should_yield()`) runs `SELECT ... WHERE updated_at > last_seen`, then routes
  each row through `_refresh_playlist_display_text_for_url` / `_refresh_playlist_thumbnail_ui_for_url`,
  which already **mark dirty** and coalesce into one `_flush_dirty_playlist_rows` pass.
- **Normalization parity**: the helper must produce `norm_url` with the **exact** same
  logic as `PlaylistManager.get_normalized_url_for_match` → `normalize_bandcamp_page_url`.
  Extract that into a shared, Qt-free `modules/url_norm.py` imported by both. The GUI's
  memo (`_norm_url_memo`) and O(1) index (`_ensure_url_index`) keep the join cheap.
- **Visible-first priority**: on scroll / current-track change, send `prioritize` for the
  on-screen URLs so they resolve first (helper reorders its queue).
- **Merge to JSON**: on session save/close, the GUI reads `enrichment` and folds resolved
  fields into session/saved-list entries using the existing O(1) writers
  (`update_url_metadata`, `update_url_search_fields`, `persist_url_search_fields_batch`).

---

## 10. Lifecycle & robustness

- **Spawn**: GUI starts the helper after startup settles (mirror the existing
  `_startup_schedule_auto_enrich` ~8s delay), only when auto-enrich/thumbnails are enabled.
- **Single instance**: helper keyed to the app data dir; refuse a second instance (the app
  already has an IPC single-instance guard to model this on).
- **Health**: heartbeat row in DB; if stale > N seconds, GUI relaunches the helper. Work is
  durable in `work_queue`, so a restart resumes cleanly.
- **Shutdown**: GUI sends `shutdown`, waits briefly, then terminates. The helper flushes any
  in-flight DB writes first (SQLite transactions are atomic, so a hard kill is also safe).
- **Crash isolation**: a helper crash never touches playback or the GUI event loop; the GUI
  just relaunches it.
- **Backpressure**: `work_queue` is the buffer; the GUI enqueues and forgets.

---

## 11. Relationship to work already done (prerequisites — all complete)

These in-process fixes are **not throwaway**; they are exactly the lean GUI-side contract
the helper depends on:

- O(1) normalized-URL index for `has_url` / metadata writes (`_ensure_url_index`).
- O(1) rewrites: `update_url_metadata`, `update_url_search_fields`, `_session_entry_has_artist_thumb`.
- Memoized `get_normalized_url_for_match` (`_norm_url_memo`) — to be extracted to shared module.
- Coalesced `_flush_dirty_playlist_rows` (debounced single-pass row updates).
- Bounded artist-thumb piggyback pool + foreground-yield.
- Throttled, idle-aware artist-thumb persistence.
- Sweep does cheap-only hydrate + one bulk `_flush_all_playlist_thumbnail_ui`.

---

## 12. Phased migration plan (incremental, each phase shippable)

**Phase 0 — Extract shared, Qt-free core (no behaviour change).**
- New `modules/url_norm.py`: the canonical normalizer (used by GUI + helper).
- New `modules/enrich_core.py`: pure functions wrapping `fetch_release_tralbum`,
  `fetch_bandcamp_page_html`, artist-bio lookup, search-field/nav derivation, and
  thumbnail download+decode+scale. **No Qt imports.** Inputs: URL + cookie header + cache
  dirs. Outputs: a plain dict + written JPG paths.
- Refactor the current in-process pipelines to call this core. (Pure refactor; verifies the
  seam is clean before adding a process boundary.)

**Phase 1 — Results store, still in-process.**
- Add `results.sqlite` (WAL) + the schema in §5.
- In-process enrich writes to the DB; GUI reader timer applies via the coalesced flush.
- Proves the DB contract and the read/apply path with zero IPC risk.

**Phase 2 — Flip to subprocess.**
- Launch `enrich_core` under a `helper_main.py` entry point as a child process.
- Wire the command channel (§6) and auth handoff (§7).
- Remove the in-process enrichment/thumbnail/artist-bio threads from the GUI.
- Keep a feature flag (`helper_process_enabled`) to fall back to in-process for one release.

**Phase 3 — Cleanup & packaging.**
- PyInstaller: add the helper entry point (one-folder bundle: a second EXE, or the same EXE
  re-invoked with a `--helper` flag — preferred, avoids duplicate Qt/Chromium bundling).
- Remove the legacy in-process path and the feature flag once stable.

---

## 13. Risks & mitigations

| Risk | Mitigation |
|---|---|
| Two writers corrupt session JSON | Strict ownership: GUI writes JSON; helper writes only DB + JPGs. |
| Normalization drift (join key mismatch) | Single shared `url_norm.py`; unit test parity. |
| SQLite reader/writer contention | WAL mode; GUI reads are short indexed `SELECT`s; helper batches writes in transactions. |
| Packaging complexity (PyInstaller) | Re-invoke same EXE with `--helper` flag (no second Qt bundle). |
| Helper dies silently | Heartbeat row + GUI relaunch; durable `work_queue`. |
| Cookie/auth staleness in helper | GUI pushes fresh cookies on every backup/refresh event. |
| Extra RAM for a second interpreter | Helper is Qt-free/Chromium-free → modest (tens of MB), far below the WebEngine footprint. |
| More moving parts to debug | Helper logs to its own file; `helper_status` surfaces state in the GUI. |

---

## 14. Testing strategy

- **Unit**: `url_norm` parity (GUI vs helper) on a URL corpus; `enrich_core` functions with
  recorded fixtures (no network).
- **Integration**: spin the helper against a temp DB + temp cache dir; assert rows land and
  JPGs are written; kill it mid-run and assert clean resume.
- **Perf/acceptance**: replay the 5,746-entry session; assert `WebEnginePoll` stays `>4/s`
  through the full backfill (the metric we've been using); compare thumbnail-complete wall
  time vs in-process baseline.
- **Soak**: 30-min run; assert no DB growth pathology, no orphaned helper on GUI exit.

---

## 15. Alternatives considered

- **`ProcessPoolExecutor` for CPU-heavy bits only** (image decode/scale + JSON/HTML parse),
  keeping orchestration in the GUI process. ~80% of the benefit for ~20% of the effort; no
  IPC protocol, no second entry point. **Recommended as a fast interim** if the full helper
  is deferred. Downside: orchestration + result-apply still in-GUI; pickling overhead for
  images; less crash isolation.
- **More in-process threads.** Rejected — GIL-bound, already at the ceiling.
- **`QtConcurrent`/Qt thread pool.** Same GIL limitation for Python CPU work.
- **External service/daemon (always-on).** Overkill for a desktop app; lifecycle worse.

---

## 16. Recommendation

Pursue the **helper process** as the end-state for smooth 10k+ libraries, executed via the
**phased plan** so each step is shippable and low-risk. Phase 0 (the Qt-free `enrich_core`
extraction) is worth doing regardless — it cleans up the codebase and is the gate for both
the full helper *and* the `ProcessPoolExecutor` interim. If a quick win is needed before
committing to the full build-out, ship the `ProcessPoolExecutor` interim (§15) on top of
Phase 0.
