# Startup Load Hang Fix

This document describes an occasional startup hang where the loading overlay stays visible for ~19–20 seconds (or ~12s after the fix) before a failsafe recovers. It is for future reference when debugging or revisiting this behavior.

## Symptoms

- At launch, logs show theme application (e.g. `[Album theme] After apply_theme`) quickly, then nothing for a long time.
- Loading overlay remains visible; the app appears hung.
- After ~19–20 seconds (before fix) or ~12 seconds (after fix), a warning appears:  
  `Loading overlay failsafe: hid overlay after timeout (loadFinished may not have fired)`.
- A one-time reload may then run, and the app finishes loading ~10–14 seconds later.

## Root Cause

The overlay is hidden only when **`loadFinished`** from Qt WebEngine (Chromium) fires:

1. **`load_url()`** calls **`web_view.setUrl(url)`** and shows the overlay.
2. **`loadStarted`** runs → **`on_page_load_started()`** → starts a **failsafe timer** (20s originally, 12s after fix).
3. Normally **`loadFinished`** runs → **`on_page_loaded()`** → **`inject_css_with_callback()`** → **`fade_in_page()`** (with Qt widgets: just hides the overlay) → overlay disappears quickly.
4. **Chromium quirk:** Sometimes on first load (or with custom profiles), the engine reaches 100% but **`loadFinished`** is never emitted (or is very delayed). The app then waits until the failsafe timer fires.

So the “hang” is not a main-thread block; it is waiting on the missing or delayed **`loadFinished`** signal.

## Solution Implemented

### 1. Progress-100 fallback

- **`loadProgress`** is still emitted and often reaches 100 even when **`loadFinished`** is not.
- In **`on_page_load_progress()`** (with **`use_qt_widgets`**):
  - When **`progress >= 100`** and the overlay is visible, a **1.5 s single-shot timer** is started (only if not already active).
  - When it fires, **`_progress100_overlay_fallback_fired()`** runs:
    - If still loading: **stops the failsafe timer**, clears loading state, hides the overlay, restores context menu, keeps webview hidden in Qt mode.
    - Does **not** trigger the failsafe reload (we treat the load as done).
- In **`on_page_loaded()`**: the progress-100 fallback timer is **cancelled** so we do not double-run when **`loadFinished`** does fire.

**Effect:** When the engine reaches 100% but **`loadFinished`** never fires, the UI recovers in ~1.5 s instead of waiting the full failsafe.

### 2. Shorter failsafe

- In **`on_page_load_started()`**, the failsafe duration was reduced from **20 s** to **12 s**.
- **Effect:** Worst case (no progress 100, no **`loadFinished`**) recovers in 12 s instead of 20 s.

## Code Locations

| Item | File | Location |
|------|------|----------|
| Progress-100 fallback timer start | `player_window.py` | `on_page_load_progress()` |
| Fallback handler | `player_window.py` | `_progress100_overlay_fallback_fired()` |
| Cancel fallback on loadFinished | `player_window.py` | `on_page_loaded()` (start of function) |
| Failsafe timer (12 s) | `player_window.py` | `on_page_load_started()` (`_failsafe_sec = 12`) |
| Failsafe handler (reload, etc.) | `player_window.py` | `_loading_overlay_failsafe()` |

## Tuning (if revisiting)

- **Progress-100 grace period:** Currently **1.5 s** in **`on_page_load_progress()`** (`_progress100_overlay_fallback_timer.start(1500)`). Increase if **`loadFinished`** often fires slightly after 100% and you see double-hide or flicker; decrease to recover faster when the quirk happens.
- **Failsafe duration:** **12 s** in **`on_page_load_started()`** (`_failsafe_sec = 12`). Increase on very slow networks to avoid unnecessary reloads; decrease to fail faster when both progress-100 and **`loadFinished`** are missing.
- **Failsafe reload:** Only **`_loading_overlay_failsafe()`** triggers the one-time reload; the progress-100 path does not, by design.

## References

- Plan: startup load hang analysis and fix (loadProgress(100) fallback + shorter failsafe).
- Qt WebEngine **`loadFinished`** can be unreliable on first load or with custom profiles; **`loadProgress(100)`** is used as a fallback signal that the main document has finished loading.
