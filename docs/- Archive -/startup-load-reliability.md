# Startup Load Reliability (Two-Phase Startup)

This document describes the fix for startup load failures (first URL load sometimes not completing, especially on Windows) and records other options in case we need to revisit the behaviour.

---

## Problem

When the app had a URL to load on startup (last played or first in playlist), the first load could **fail or stall** a significant portion of the time:

- **Chromium/WebEngine** sometimes never fires `loadFinished` for the first navigation (documented in code as a quirk, more common on Windows).
- We were scheduling the first `load_url(initial_url)` only **50 ms** after the window was shown. That put the first real Bandcamp load in the same burst as: window show, overlay show, fade-in, playlist setup, and other one-off timers.
- The app then relied on **failsafes** (8 s overlay timeout, progress-100 fallback, 15 s backup) to hide the overlay and optionally retry the load. That worked but felt like “startup failed half the time.”

**First startup with no URL** was already safe: when there is no playlist / no last-played URL, we show the welcome screen and never call `load_url`, so no change was needed there.

---

## What We Did (Current Solution)

### Two-phase startup with safe delay

We treat “app is ready” as a real phase before starting the first load.

- **Phase 1 (unchanged):** Window is shown, loading overlay is shown when a URL is pending, fade-in and playlist logic run. All of this still happens as before.
- **Phase 2 (change):** The **first URL load** is no longer scheduled 50 ms after `deferred_init`. It is now scheduled **300 ms** after `deferred_init`.

**Where:** `player_window.py` → `deferred_init()` → block that handles `_initial_url_pending`.

**Change:**  
`QTimer.singleShot(50, start_initial_load)` → `QTimer.singleShot(300, start_initial_load)`  
plus comments explaining that we wait for a safe startup position (window shown, event loop settled) before the first load.

**Why it helps:**  
The first load no longer runs in the same tight burst as window show and initial paint. The event loop and Chromium get time to process; the window and overlay are visibly ready before we trigger the first navigation. In practice this made startup **load consistently** instead of failing roughly half the time.

---

## Other Possible Solutions (If We Revisit)

If 300 ms is ever too slow, or if failures reappear on some machines, these are alternatives we discussed but did not implement.

### 1. Tweak the delay only

- **Faster:** Try **200 ms** instead of 300 ms.
- **More reliable:** Try **400 ms** if 300 ms still flakes occasionally.

No other code change; just the single `QTimer.singleShot` delay in `deferred_init`.

### 2. Prewarm the main web view before first URL

- **Idea:** In deferred_init, when we have `_initial_url_pending`, load **about:blank** on the **main** `web_view` (not just the temp page used in `setup_webengine_storage`). Then, after 300 ms (or after a “load finished” for about:blank), call `load_url(initial_url)`.
- **Benefit:** The first Bandcamp load is no longer Chromium’s very first load on the main view; the engine has already done one navigation.
- **Cost:** More code (handle about:blank load, then switch to real URL); possible extra flash or signal handling.

### 3. Call WebEngine setup earlier (already the case)

- **Idea:** Run `setup_webengine_storage()` (profile, cache, prewarm) **before** we show the window, so prewarm runs earlier.
- **Current behaviour:** This already runs in `__init__` (before the window is shown). The prewarm there uses a **temporary** page (about:blank), not the main web view. So we didn’t need to change this for the two-phase fix.

### 4. Two-phase deferred_init (explicit phases)

- **Idea:** Split deferred_init into Phase 1 and Phase 2 explicitly: Phase 1 = show window, apply mode/settings, show overlay, run theme/playlist; Phase 2 = “ready” step (e.g. after a delay or after a “first paint”/ready callback) that runs `start_initial_load`.
- **Current behaviour:** We effectively did a lightweight version of this by **only** delaying the first load (300 ms). A more explicit two-phase function could make the “safe startup position” even clearer and make it easier to add a “ready” signal later (e.g. if Qt/WebEngine ever expose one).

### 5. Keep existing failsafes

- **Overlay failsafe (8 s at startup), progress-100 fallback, 15 s backup:** These remain in place. They rescue the UI and optionally retry the load when the first load still doesn’t complete. The 300 ms delay reduces how often we hit them; it doesn’t remove them.

---

## Related docs

- **`docs/startup-improvements.md`** – Rescue and recovery when the first load stalls (failsafe behaviour, `_get_first_url_to_load`, reload retry).
- **`docs/STARTUP_AND_TIMERS.md`** – Startup sequence and timer usage (if present).
- **`docs/rapid-url-switch-timer-handles.md`** – Reusable timers and handle exhaustion; relevant if we add more startup timers later.

---

## Summary

| What | Where | Effect |
|------|--------|--------|
| Delay first URL load 50 ms → **300 ms** | `deferred_init()` in `player_window.py` | First load runs after window/event loop are ready; startup loads consistently. |
| Comments | Same block | Explain two-phase startup and safe startup position. |
| No URL on first launch | Unchanged | Welcome screen only; no load, no change. |
| Failsafes (8 s, progress-100, 15 s) | Unchanged | Still rescue when the first load doesn’t complete. |

If startup load failures reappear, try increasing the delay (e.g. 400 ms) or consider prewarming the main web view (option 2) or an explicit two-phase init (option 4).
