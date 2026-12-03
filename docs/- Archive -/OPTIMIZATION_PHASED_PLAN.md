# Bandcamp Player – Phased Optimization Plan

This document outlines a **phased approach** for the remaining optimizations. Each phase is small enough to test before moving on. No code changes until you say to apply a phase.

---

## Pre‑phase: Analyses (no code changes)

Two analyses are documented in this folder:

1. **WASAPI usage** – Confirms WASAPI only runs in image viewer mode and is paused when the loading overlay is visible during URL load. No change needed; see `WASAPI_ANALYSIS.md`.
2. **JS track tracking dependencies** – Clarifies what depends on track data from JS (shuffle, repeat, last-track memory) and what we can safely batch/debounce. See `JS_TRACK_TRACKING_ANALYSIS.md`.

---

## Phase 1: Hot-path INFO → DEBUG (low risk)

**Goal:** Reduce log noise and minor I/O in production by moving hot-path INFO logs to DEBUG.

**Scope:**
- `[Fan] get_state` and related fan-state INFO lines.
- `[Album theme] _compute_palette`, `Applying theme (main thread)`, `_apply_theme_styles`, `After apply_theme` (when theme is album).
- Any other INFO logs that fire on every URL load, theme apply, or fan state fetch.

**What to do:** Change `logger.info(...)` to `logger.debug(...)` for those lines only. Leave startup, version check, and real user-facing events as INFO.

**Test:** Run app, load an album, open account menu, change theme; confirm behavior unchanged. With default log level, console should be quieter. With `DEBUG=1`, those messages should appear.

**Rollback:** Revert the logger level changes if anything breaks.

---

## Phase 2: Version check defer / rate-limit (low risk)

**Goal:** Avoid running the version check immediately on first load; optionally run it less often.

**Scope:**
- Defer the first version check: e.g. call `_check_for_updates_background()` from a `QTimer.singleShot(5000, ...)` (or similar) after first `on_page_loaded`, instead of directly in the load path.
- Optional: rate-limit to once per day (store last check timestamp in settings; skip if &lt; 24h).

**Test:** Start app, load a page; version check should run after a short delay (or not until 24h if rate-limit added). Manual “Check for updates” should still work.

**Rollback:** Remove the timer and/or rate-limit and restore original call site.

---

## Phase 3: More timer coalescing (medium risk)

**Goal:** Replace remaining “call now + 10 + 50 + 100 + 200 (+ 300) ms” patterns with a single debounced call to avoid layout thrashing.

**Scope (examples – to be confirmed in code):**
- `resize_with_actual_visibility` and similar callbacks that schedule multiple `QTimer.singleShot(10, 50, 100, 200, 300)` for resize/visibility.
- Any other places that schedule several delayed calls to the same handler in quick succession.

**What to do:** Reuse the same pattern as `_update_player_section_position`: introduce a small debounce timer (e.g. 50–100 ms) and a “schedule” function that stops and restarts it. Replace the multiple singleShots with one call to the scheduler. Prefer one debounced run per burst.

**Test:** Toggle playlist, resize window, switch mini/micro/regular, detach/reattach playlist; confirm layout and visibility look correct and no regressions.

**Rollback:** Restore the original multiple singleShot calls.

---

## Phase 4: Theme trigger coalescing (low–medium risk)

**Goal:** Avoid recomputing palette multiple times in a short window when several signals fire (URL change, loadFinished, etc.).

**Scope:**
- Triggers that lead to `apply_theme` or `_sample_album_colors` / `_on_url_changed_for_album_theme` (e.g. urlChanged, loadFinished, or other theme refresh paths).
- Add a short debounce (e.g. 100–150 ms): when a trigger fires, schedule a single “apply theme” (or “sample colors then apply”) run; if another trigger fires before it runs, reset the timer. So we only run once per “burst” of URL/load events.

**Test:** Load album, switch URLs, change theme in settings; album theme and menu colors should still update correctly and not feel delayed.

**Rollback:** Remove debounce and call theme logic directly from each trigger again.

---

## Phase 5: Tracklist update batching / debounce (medium risk)

**Goal:** Reduce redundant Python work when the page (or our JS) fires track updates many times; only update the list when content actually changes or after a short idle.

**Scope (see JS track tracking analysis):**
- **Only** the Python-side handlers that receive the track list from JS in `_update_tracklist` (RegularPlayerWidget) and `_update_playlist_tracklist` (PlaylistSidebar). Shuffle, repeat, and last-track memory do **not** depend on this widget data; they use separate JS paths.
- Options (pick one or combine):
  - **Debounce:** When we receive a “get tracklist” result, schedule applying it to the QListWidget with a short delay (e.g. 100 ms); if another result arrives first, replace the pending data and reset the timer. Final application runs once per burst.
  - **Content check:** Before replacing the list, compare new track count (and optionally titles or a hash) to current; skip widget update if identical.
- Do **not** change: `_create_shuffled_track_list` JS, `_update_current_track_number` JS, or repeat/shuffle mode sync.

**Test:** Load album with many tracks; shuffle, repeat, next/prev, remember last track, switch URL and come back. Confirm tracklist display, shuffle order, repeat behavior, and last-track resume all unchanged.

**Rollback:** Remove debounce/content-check and apply every JS result to the widget again.

---

## Phase 6: Startup rescue optimization (medium risk)

**Goal:** Make startup more reliable when loadFinished occasionally doesn’t fire (Chromium quirk); reduce how often we need the 12s failsafe.

**Current behavior:**
- 12s overlay failsafe: if loadFinished never fires, overlay is hidden and (optionally) one reload is triggered.
- Progress-100 fallback: at 100% progress, a 1.5s timer hides overlay if loadFinished still hasn’t fired.

**Possible improvements (to be validated in code):**
- Slightly shorten the 12s failsafe (e.g. 10s) so recovery is faster when it does happen, and/or make the progress-100 fallback more robust (e.g. trigger on progress 100 with a single 1.5s grace once per load).
- Ensure we don’t cancel the progress-100 fallback too early; ensure loadFinished cancellation of both timers is correct.
- Consider one extra lightweight “page ready” check (e.g. runJavaScript that checks for #tracklist or similar) after progress 100 to hide overlay if loadFinished never fires but DOM is ready.
- Avoid any new blocking or heavy work on the main thread during load.

**Test:** Cold start multiple times; also simulate “loadFinished never fires” if possible (e.g. by temporarily disconnecting the signal). Confirm overlay eventually disappears and player is usable, and that normal loads still cancel failsafe correctly.

**Rollback:** Revert to current 12s + progress-100 logic.

---

## Implementation order and testing

| Phase | Description                    | Risk   | Test focus                          |
|-------|--------------------------------|--------|-------------------------------------|
| 1     | INFO → DEBUG (hot paths)      | Low    | Log level, no behavior change       |
| 2     | Version check defer/rate-limit | Low    | Update check timing / frequency     |
| 3     | More timer coalescing          | Medium | Layout, resize, playlist toggle     |
| 4     | Theme coalescing               | Low–Med| Album theme, URL change, menu       |
| 5     | Tracklist batching/debounce    | Medium | Display, shuffle, repeat, last track|
| 6     | Startup rescue                 | Medium | Cold start, overlay, recovery       |

**Recommendation:** Implement in order 1 → 2 → 3 → 4 → 5 → 6. After each phase: run the app, do the tests above, then commit (or note) before starting the next phase. If something breaks, roll back that phase and adjust the plan before continuing.

---

## Summary

- **Phases 1 and 2** are quick wins with minimal risk.
- **Phases 3 and 4** smooth out layout and theme work without changing feature behavior.
- **Phase 5** reduces duplicate tracklist updates while keeping shuffle/repeat/last-track behavior unchanged (per analysis).
- **Phase 6** improves startup reliability when loadFinished fails.

No code changes are made until you ask to apply a specific phase (or phases). When you’re ready, we can implement phase-by-phase and re-test after each step.
