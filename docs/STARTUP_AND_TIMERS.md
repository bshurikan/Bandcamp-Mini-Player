# Startup and Timer Handling

This document describes how we keep startup stable and avoid exhausting Windows timer/handle limits (e.g. "Failed to create a timer (The current process has used all of its system allowance of handles for Window Manager objects)").

## Problem

On Windows, each `QTimer.singleShot` and each repeating `QTimer` uses a Window Manager timer handle. The OS has a per-process limit (~10,000 by default; can be lower under load). If we schedule too many one-shot timers in a short burst (e.g. when the first page loads), we can hit that limit and new timers fail to register.

## Strategy

1. **Reduce timer burst on first page load** – Fewer `QTimer.singleShot` calls in `on_page_loaded` and related paths.
2. **Defer repeating timers** – Start timers that don’t need to run before the first URL load only after the first load (or after a short delay).
3. **Consolidate callbacks** – Where several timers did similar work at different delays, use one or two timers and batch the work.

## Changes Made

### One-shot timers (on first page load / load_url / deferred_init)

| Area | Before | After | Notes |
|------|--------|-------|--------|
| Tracklist / playlist updates | 4 delays × 4 targets (16) | 2 delays × 4 targets (8) | Delays 700 ms, 1500 ms; still catches late `#tracklist`. |
| `ensure_js_setup` | 4–5 per branch | 2 (+ 1 mark_fixed on first launch) | Startup: 800, 2500 ms. First launch: 1200, 3500, 4500 ms. Regular: 600, 1800 ms. |
| Light-page detection | 3 (300, 600, 1000 ms) | 1 (600 ms) | Single run after styles have time to load. |
| Mini-mode playlist repaint | 2 (600, 900 ms) | 1 (700 ms) | One run after cover art. |
| `create_list_with_retry` | 3 (500, 1000, 2000 ms) | 2 (600, 1800 ms) | Still two retries. |
| `ensure_tracklist_hidden` | 2 (100, 300 ms) | 1 (200 ms) | When activating mini after load. |
| Non-startup fan/popup refresh | 5 (100 + 4×800 ms) | 1 (800 ms) | One callback runs all four refresh steps. |
| `load_url` theme | 3 (200, 350, 400 ms) | 2 (250 ms combined, 400 ms album) | Single callback for apply_theme + image viewer theme. |
| `deferred_init` theme | 2 (250, 700 ms) | 1 (400 ms) | Single callback for apply_theme + reapply if not album. |

### Repeating timers (deferred until first page load)

| Timer | Purpose | Change |
|-------|---------|--------|
| `_play_limits_check_timer` | Listen-limit / play limits check | Created in `__init__`, started in `setup_playback_monitoring` (first page load). |
| WebEngine prewarm | Optional prewarm of WebEngine | Already deferred (singleShot 0); no change. |

Repeating timers that remain in `__init__` (needed for UI or security):

- Address bar hide/show/failsafe/mouse tracker
- Login check (if used)
- Detached/snap timers (only when features are used)
- Button interception debounce
- Volume hide
- Fan runner sync (starts when first used)

These are left as-is unless they show up in profiling as problematic.

### Loading overlay (no flash on launch)

- **Show overlay before window** – When an initial URL is pending, the loading overlay is shown (and geometry/raise set) *before* calling `show()` on the window, so the user never sees the player briefly before the overlay.
- **Defer startup overlay hide** – On first page load (`_is_startup_load`), the callback that hides the overlay (after CSS injection) is deferred by 400 ms. If a redirect or second load happens in that window, the deferred callback no-ops, avoiding the overlay flashing off then on again.
- **Floating chrome under overlay** – `playlist_quick_btn`, settings cog, and cover-source toggle stay hidden while `is_loading` or the overlay is visible; no 75ms scheduler sync during startup.
- **Failsafe idle page** – If the 12s failsafe fires but Chromium reports the page idle, complete via `fade_in_page` + deferred `on_page_loaded` work instead of hide-then-reload. Retry keeps the overlay up (`_suppress_loading_overlay_for_failsafe_retry`).

## WebEngine storage

- **No startup wipe** – We do not delete `webengine_storage` on startup (reverted to avoid extra work and handle pressure). The 200 MB HTTP cache cap remains to avoid unbounded growth.
- If the app freezes or runs out of memory, closing it and deleting the `webengine_storage` folder can help (e.g. cache corruption).

## Startup sequence review

Startup logs were checked for issues; the following were addressed:

### QWindowsWindow::setGeometry warning

- **Symptom:** `Unable to set geometry 22x22+... on QWidgetWindow/"QPushButtonClassWindow" ... Resulting geometry: 120x22 ... minimum size: 22x22 maximum size: 22x22`
- **Cause:** Title bar buttons (pin, minimize, nano, mini, close) use `setFixedSize(22, 22)` but the layout was still assigning a larger width (120px), so Qt reported the mismatch.
- **Fixes:** (1) Set `QSizePolicy.Policy.Fixed` for both horizontal and vertical on each of those buttons. (2) Add `controls_layout.addStretch(1)` at the *start* of the window-controls layout so any extra horizontal space is taken by the stretch and not given to the buttons. Together this keeps buttons at 22×22 and avoids the warning.

### Repeated [Album theme] apply_theme on startup

- **Symptom:** Six or more "Applying theme (main thread)" / "After apply_theme" log pairs within a few seconds when opening an album with album theme.
- **Cause:** Multiple code paths each scheduling theme work: `load_url` (250 ms apply_theme + 400 ms `_sample_album_colors`), `deferred_init` (400 ms apply_theme), `on_page_loaded` (0 ms and 350 ms `_sample_album_colors` → each with 100 ms `_apply_album_colors_result`). With cached colors, each `_sample_album_colors` run scheduled another apply, causing a storm.
- **Fixes:**
  - **on_page_loaded:** Use a single `_sample_album_colors` at 200 ms instead of 0 ms and 350 ms.
  - **load_url:** When `_initial_url_pending` is set (startup first load), do not schedule the 400 ms `_sample_album_colors`; `on_page_loaded` runs it once.
  - **deferred_init:** When theme is album, do not call `apply_theme()` in the 400 ms callback (only `_apply_theme_styles()` if needed); `load_url` (250 ms) and `on_page_loaded` (200 ms + 100 ms) handle album theme.

Result: fewer timers and at most ~2 full theme applies on startup instead of 6+.

- **Debounce:** In `_apply_album_colors_result()`, if we already applied theme for the same URL in the last 1.5 seconds, we skip. This avoids repeated applies from `showEvent` (100 ms `_sample_album_colors`), `urlChanged` (150 ms), Fan sync, or overlay failsafe paths. Same palette still applies; we just avoid doing it multiple times in a short window.

### Other log lines (no code change)

- **`js: Unrecognized feature: 'payment'`** – From Bandcamp/page scripts or permission requests; harmless.
- **`js: Error fetching menubar data / editorial recommendations. TypeError: Failed to fetch`** – Bandcamp’s own fetches (network/CORS); not an app bug.
- **`Play event was deferred; simulating it now`** – Expected when our player defers and then simulates play.

## Rapid URL change (e.g. Next Album)

When the user rapidly changes URLs (e.g. pressing Next Album repeatedly), each `load_url` and each `urlChanged` can schedule deferred work. **Creating** many `QTimer.singleShot` calls exhausts Windows timer handles even if callbacks later no-op; the fix is to create fewer timers in the first place.

Guards in place:

1. **Load generation (`_current_load_id`)** – Incremented at the start of `load_url`. `on_page_loaded` returns early if the load that finished is not the latest. Callbacks that do run check `_load_id` so stale work is skipped.
2. **Skip scheduling in `load_url` when in a burst** – If the previous load started within 350 ms, we do **not** schedule any deferred timers from `load_url` (theme, sample_album_colors, playlist repaint). The “winning” load’s `on_page_loaded` handles UI. This avoids creating 3+ timers per click during rapid next-album.
3. **One reusable timer for `load_url` deferred work** – When we do schedule (first load in a burst or after a pause), we use a single `QTimer` and run a chain (50 ms → theme → sample_album_colors) instead of three separate `QTimer.singleShot` calls. Only one timer handle is created.
4. **Debounce `_on_url_changed_for_album_theme`** – We only schedule the 150 ms and 350/400 ms theme timers if at least 300 ms have passed since the last time we scheduled from this handler. Rapid URL changes only add at most one set of timers per 300 ms.
5. **One reusable timer for `on_page_loaded` tracklist/playlist** – The 700 ms and 1500 ms tracklist and playlist-sidebar updates run via a single `QTimer` that fires at 700 ms, runs updates, then restarts with 800 ms (so 1500 ms total). This replaces 8 separate single-shot timers.
6. **Throttle `load_next_album`** – If the main window is still loading and the last load started within 400 ms, `load_next_album` returns without starting another load.
7. **Cover art reply** – When a cover art network reply arrives, we check that the load id for that request still matches the main window’s `_current_load_id`. If not, we skip the update and the large burst of single-shot timers that would otherwise run.
8. **Stop previous timers when starting a new load** – When `load_url` runs, we stop `_load_url_deferred_timer` and `_page_loaded_tracklist_timer` if active so the previous load’s chain does not keep firing.

## How to add new delayed work

- Prefer **one** `QTimer.singleShot(delay, callback)` and do multiple steps inside `callback` instead of several timers at different delays.
- If you need retries, use **2** delays (e.g. 600 ms and 1800 ms) unless there’s a strong reason for more.
- For repeating work, prefer a **single** `QTimer` with a reasonable interval rather than many single-shots.

## References

- Timer/handle exhaustion: Windows WM timer limit; Qt uses Win32 `SetTimer` for `QTimer`.
- Main code: `modules/player_window.py` (`deferred_init`, `load_url`, `on_page_loaded`, `_setup_web_view_once`).
