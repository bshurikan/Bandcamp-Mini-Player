# Session 2026-06-25 — Artist thumbs, 429 cooldown, filter-menu performance

_Catch-up notes for everything changed in this working session._

## TL;DR

1. **Web-engine 429s now feed the shared cooldown** (HANDOFF §4.1 closed).
2. **Artist-facet re-download issue officially closed** (HANDOFF §4.3).
3. **Fixed false grey placeholders** for artists who *do* have a bio picture — healed
   333+ existing bad entries and stopped minting new false placeholders. Ended at
   "100% success, no more mistakes."
4. **Filter menu is snappy again** (was lagging at 2023 albums). Open dropped from a
   noticeable stall to ~20ms via index-loop optimization + background pre-warm.
5. **`keyboard_focus.py` recursion** guarded so it can't blow the stack.
6. **Pre-warm moved off the GUI thread** so even the idle rebuild no longer hitches.

---

## 1. Web-engine 429s → shared cooldown (HANDOFF §4.1)

Previously, rate-limit (HTTP 429) errors that surfaced inside the embedded Chromium
console were invisible to our Python-side token-bucket limiter, so the cooldown had
less information to work with.

- `modules/bandcamp_tralbum_prefetch.py`: added `bandcamp_note_webengine_rate_limit()`
  plus debounce state (`_webengine_429_lock`, `_webengine_429_last_note_ts`,
  `_WEBENGINE_429_DEBOUNCE_SEC`) so a burst of console 429s feeds the shared cooldown
  once, not hundreds of times.
- `modules/player_window.py`: `javaScriptConsoleMessage` now detects 429 console
  messages (`_console_message_indicates_bandcamp_429`) and reports them into the
  cooldown.

Net effect: the cooldown sees both API 429s and web-engine 429s and makes better
back-off decisions.

## 2. Artist-facet re-download issue closed (HANDOFF §4.3)

Verified the earlier metadata rework stopped redundant artist-bio re-downloads on a
fresh session. Marked `✅ CLOSED` in `docs/HANDOFF.md`.

---

## 3. False grey placeholders for artists that DO have a bio image

**Symptom:** artists with real bio pictures (Cerulean State, Abdomen Burst,
acloudyskye, Ali Maya, Altus, Anile, Aphex Twin, Azymuth, Big Noble, Cat Temper, …)
were showing the grey "no bio" placeholder in the artist filter.

**Root causes (several layered bugs):**

1. **Transient fetch failures were minting `__none__`.** A failed/blocked HTML fetch
   was being recorded as "this artist has no bio image," permanently freezing them as
   grey.
2. **"First-entry-wins" aggregation.** The facet builder took whatever the first row
   said, even if a later row for the same artist had a real image.
3. **Label / subdomain mismatch.** Artists released on a label (e.g. Anile on the
   footnotes/`ftnts` subdomain) had their bio image stored under the label's
   subdomain, not the artist name.
4. **Premature global "done" flag** on the orphan re-scan, so it stopped early.

**Fixes:**

- `modules/player_window.py`
  - `_resolve_artist_bio_image_url` now returns `(img_url, definitive)` so we can tell
    "successfully found no bio" from "fetch failed / inconclusive."
  - `_complete_artist_thumb_piggyback` only mints `__none__` when the lookup was
    **definitive**; inconclusive lookups are left to retry.
  - `_persist_artist_thumb_search_fields` gained a `none_confirmed` flag stamped onto
    entries whose `__none__` is genuinely confirmed, making the orphan re-scan
    **resumable** (no global flag).
  - Startup repair consolidated into `_startup_artist_thumb_repair` +
    `_startup_artist_thumb_enqueue_orphans`.
- `modules/playlist.py`
  - `_build_playlist_search_facet_index` rewritten from first-entry-wins to
    **aggregate the best bio image across all of an artist's entries**, prefer a real
    image, and only fall back to grey when no real image exists anywhere. Known-but-
    not-yet-cached images are left **unresolved** so the backfill fetches and self-heals
    instead of freezing on grey.
  - **Subdomain-level healing**: an artist can adopt the bio image associated with its
    Bandcamp subdomain (covers label releases).
  - `compute_artist_thumb_repair_plan` does a **single disk pass** to find both
    healable and orphan `__none__` entries (replaced two separate full scans).
  - `persist_url_search_fields_batch` for efficient multi-playlist writes.

**Result:** 333 artists healed on first run, remaining stragglers fixed by subdomain
healing + resumable orphan re-scan. User confirmed **100% success**.

---

## 4. Filter-menu performance (the big one)

**Symptom:** opening the filter menu for the first time stalled noticeably now that the
library is ~2023 albums. Used to be instant.

### Diagnosis path
- First suspected per-row disk stats (`Path.is_file()` / `Path.resolve()`).
- Performance logs were **invisible** in Light-Debug because `modules.playlist` was
  pinned to `INFO` in `bandcamp_pl_gui.py`, swallowing `logger.debug`. Temporarily
  bumped `[Facet perf]` logs to `INFO` to see real numbers.
- Logs showed the **`index` loop** (~746ms) was the real bottleneck, not just disk
  stats. `_fast_album_thumb` was calling `get_url_thumbnail_path()` per album →
  ~220k URL normalizations / play-queue scans.

### Fixes (`modules/playlist.py`)
1. **Pre-list cache dirs once** with `os.scandir` → thumbnail/artist-thumb resolution
   became O(1) set-membership instead of per-row disk stats.
2. **Rewrote `_fast_album_thumb`** to resolve purely from the pre-listed set + URL-hash
   (MD5 of normalized URL), eliminating the per-album queue scan. `index` time dropped
   dramatically.

### Fixes (`modules/player_window.py`)
3. **Background pre-warm.** `_invalidate_playlist_search_caches` schedules a debounced
   `QTimer` (`_schedule_playlist_search_facet_prewarm`, 2.5s) that builds the index
   during idle, plus an early startup pre-warm step (~5000ms). So the first click hits a
   warm cache.

**Result:** `open menu total=23ms`; the ~745ms build happens during idle. User: "nice
and snappy now." Perf logs reverted to `debug` afterward to keep the console clean.

### 4b. Pre-warm moved off the GUI thread (final step)
Even the idle pre-warm caused a "slight hitch" because the file-read + build ran on the
GUI thread. Moved the heavy **all-lists** build to `QThreadPool`:

- `modules/playlist.py`
  - `PlaylistManager.collect_libraries_search_entries_readonly(queue_snapshot)` — a
    **thread-safe** file collector. Uses a caller-supplied queue snapshot (never the
    live `self.playlist`) and reads list files **without** `load_playlist`'s side
    effects (no `_last_played_url` mutation, no file healing).
  - `_build_playlist_search_facet_index(entries=, none_placeholder_path=, scope_key=)`
    can now accept GUI-resolved inputs so it runs off-thread without touching widgets or
    doing the `QImage` placeholder save. No args = old synchronous behavior.
  - Sidebar helpers: `facet_prewarm_collect_inputs()` (GUI snapshot),
    `facet_prewarm_build_offthread(inputs)` (worker), `facet_prewarm_apply(index)`
    (GUI install, only if scope still matches and nothing already warmed it).
- `modules/player_window.py`
  - `_FacetPrewarmBridge` / `_FacetPrewarmRunnable` (same QThreadPool+bridge pattern as
    the cover/art decoders).
  - `_prewarm_playlist_search_facet_index` dispatches the all-lists build to the pool;
    queue-scope stays synchronous (cheap).

**Safety:** GUI-only work is resolved before the thread starts; any off-thread failure
falls back to the synchronous build (worst case = previous behavior, never a crash);
stale results are discarded if scope changes or the menu is opened mid-build; a
mid-write list file is just skipped and re-warmed next time.

---

## 5. `keyboard_focus.py` recursion guard

A traceback showed re-entrant `QApplication.notify` recursion
(`notify → super().notify → event → super().event → notify …`).

- `modules/keyboard_focus.py`: split `notify` into a thin depth-tracking wrapper +
  `_notify_impl`. If depth exceeds `_NOTIFY_MAX_DEPTH = 64`, the event is dropped
  (prevents `RecursionError`). Added throttled `DEBUG` logging
  (`_note_notify_depth_guard_tripped`, once / 5s) so we can see if it ever trips.

---

## Files touched

| File | What |
| --- | --- |
| `modules/bandcamp_tralbum_prefetch.py` | web-engine 429 → cooldown bridge + debounce |
| `modules/player_window.py` | 429 console detection, placeholder mint fix, startup repair, facet pre-warm (sync → debounced → off-thread) |
| `modules/playlist.py` | facet index rewrite, subdomain healing, single-pass repair plan, scandir/hash thumb resolution, thread-safe read-only collector, off-thread build params |
| `modules/keyboard_focus.py` | notify recursion-depth guard + throttled logging |
| `docs/HANDOFF.md` | marked §4.1 DONE, §4.3 CLOSED, updated TL;DR + date |

## Still open / not addressed
- **`media_keys.py`** traceback (`nativeEventFilter`) seen in a log — noted, **not yet
  investigated**.
- Optional: temporarily flip `[Facet perf]` build log back to `INFO` if you want to
  *confirm* the off-thread pre-warm timing in a Light-Debug run (currently `debug`).
