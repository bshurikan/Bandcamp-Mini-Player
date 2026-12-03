# Startup Overlay & Load Readiness Improvement

This document describes the improvements made to reduce “blank player” and failed URL loads when the loading overlay disappears at startup.

## The Problem

After the app was warmed up (window shown, overlay visible, then first URL load after a short delay), the overlay could disappear before the page was actually ready. That led to:

- **Moderate fail:** Overlay hides but the player area is blank or empty; then the page catches up and content appears (or sometimes the URL never loads).
- **Ideal:** The player should always appear set up and ready when the overlay is hidden.

Root causes:

1. **`loadFinished` is “document loaded,” not “player ready.”** Chromium can fire it before first paint or before Bandcamp’s JS has built the player/tracklist. Hiding the overlay on loadFinished alone could show an empty UI.
2. **Redirects / multiple loads.** Bandcamp can do a redirect (e.g. add `?from=...`). The first loadFinished might be for an intermediate document; we were still hiding the overlay and running post-load logic too early.
3. **No minimum time.** There was no guarantee the overlay stayed up long enough for the page to settle before we hid it.

## The Solution

Two changes work together:

### 1. Minimum Overlay Time (1.2 seconds)

- On the **first** `loadStarted` for the startup URL, we record `_startup_load_started_time`.
- Before hiding the overlay in **`fade_in_page`** (Qt path) or **`force_hide_overlay`**, we check: if this is a startup load and less than **1.2 seconds** have passed since that time, we **reschedule** the same hide for the remaining time and return.
- So the overlay **never** hides before 1.2 s from the first load start, even if loadFinished (or progress 100%) fires earlier.

Effect: Redirects or early loadFinished no longer cause the overlay to disappear too soon; the user always sees the overlay for at least 1.2 s on startup while the page settles.

### 2. Wait for Progress 100% (or 2 s) Before Fade-In

- Each new load clears **`_startup_saw_progress_100`**.
- In **`on_page_load_progress`**, when `progress >= 100` and we’re in a startup load, we set **`_startup_saw_progress_100 = True`**.
- In **`_on_page_loaded_deferred`** (startup path), we no longer schedule the fade-in at a fixed 400 ms after loadFinished. Instead we:
  - Schedule a helper **`_startup_fade_in_when_ready`** to run first at 400 ms.
  - The helper runs every **200 ms** until either:
    - **`_startup_saw_progress_100`** is True (engine has reported 100% load), or  
    - **2 seconds** have passed since we started waiting.
  - When either condition is met, we call the existing **`_deferred_startup_fade_in()`** (which leads to `inject_css_with_callback` → `fade_in_page`).

Effect: We only start the fade-in after the load has reached 100% (or we give up after 2 s), so we avoid reacting to an early or intermediate loadFinished before the document is fully loaded.

## Flow After the Change

1. **deferred_init** → window shown, overlay visible → **300 ms** → `load_url(startup_url)`.
2. **loadStarted** → overlay shown, **8 s** failsafe started, **`_startup_load_started_time`** set (once).
3. **loadFinished** → **280 ms** deferred → **`_on_page_loaded_deferred`**.
4. **Startup:** Wait for **progress 100% or 2 s** (poll every 200 ms via **`_startup_fade_in_when_ready`**).
5. When ready → **`_deferred_startup_fade_in`** → **`inject_css_with_callback`** → **`fade_in_page`**.
6. In **`fade_in_page`:** If less than **1.2 s** since **`_startup_load_started_time`**, reschedule **`fade_in_page`** for the remainder; otherwise hide overlay and clear **`_startup_load_started_time`**.
7. The **1.8 s** **`force_hide_overlay`** backup also enforces the same 1.2 s minimum before actually hiding.

## Constants (for tuning)

- **Minimum overlay time:** 1.2 s (in `fade_in_page` and `force_hide_overlay`).
- **Max wait for progress 100%:** 2.0 s (in `_startup_fade_in_when_ready`).
- **Poll interval while waiting for progress 100%:** 200 ms.
- **Initial delay before first “ready” check:** 400 ms (unchanged from previous startup fade-in delay).

## Files Touched

- **`modules/player_window.py`**
  - **`load_url`:** Reset **`_startup_saw_progress_100 = False`** at start of each load.
  - **`on_page_load_started`:** Set **`_startup_load_started_time`** once when **`_is_startup_load`** and not already set.
  - **`on_page_load_progress`:** Set **`_startup_saw_progress_100 = True`** when **`progress >= 100`** and startup load.
  - **`_on_page_loaded_deferred`:** Startup path now uses **`_startup_fade_in_when_ready`** (wait for progress 100% or 2 s) before **`_deferred_startup_fade_in`**.
  - **`fade_in_page`:** Enforce 1.2 s minimum overlay time on startup; reschedule self for remainder if needed.
  - **`force_hide_overlay`:** Same 1.2 s minimum on startup; reschedule self for remainder if needed.

## Result

Startup should now show the loading overlay until:

1. The load has reached **100%** (or 2 s have passed), and  
2. At least **1.2 s** have passed since the first load started.

That reduces blank player and “URL didn’t load” cases while keeping the existing 8 s failsafe and 1.8 s force-hide backup.
