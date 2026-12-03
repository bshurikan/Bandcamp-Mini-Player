# Startup Loading Improvements

This document describes the improvements made to make app startup more reliable when the first page load stalls or fails (e.g. on Windows when Chromium’s `loadFinished` doesn’t fire). The goal is to **rescue** startup and load the first URL when possible, and to **recover** the UI and autoplay even when a retry doesn’t complete.

## Problem

Sometimes on startup:

- The loading overlay stays up, then the **failsafe timer** (8s) or the **progress-100 fallback** (1s after progress reaches 100%) hides it.
- The user then sees an **empty interface** (no album/track data) because `loadFinished` never ran, so metadata was never applied.
- A URL may load later (e.g. after a reload), but the experience is poor: empty UI first, then content later.

We want failed/stalled startup to behave **closer to a successful launch**: either load the first URL, or at least end in a usable state with overlay hidden and autoplay attempted.

---

## Improvements (in `player_window.py`)

### 1. **Startup rescue: load first URL when none was loaded**

**Where:** `_loading_overlay_failsafe()`

**When:** The 8-second failsafe fires because `loadFinished` never ran.

**Logic:**

- Treat as “startup” if `_is_startup_load` is true or `_has_url_loaded` is still false.
- Consider “no valid URL” if the web view has no URL, or URL is empty/about:blank, or not a Bandcamp URL.
- If we’re in startup **and** there’s no valid URL:
  - Call **`_get_first_url_to_load()`** to get the same URL we would use on a normal startup (last played if still in playlist, otherwise first playlist item).
  - If that returns a URL, schedule **`load_url(rescue_url, is_startup_load=True)`** after 300 ms.
- Result: the overlay shows again and a real load runs, so we still attempt to load the first URL instead of leaving the UI empty.

### 2. **Helper: `_get_first_url_to_load()`**

**Purpose:** Centralizes “which URL would we load on startup?” so both deferred_init and the failsafe can use it.

**Behaviour:**

- Ensures playlist manager is initialized.
- If we have a **last played URL** and (it’s in the playlist or playlist is empty), return it.
- Otherwise, if playlist has items, return the **first item’s URL**.
- Returns `None` if there’s no playlist or on error.

Used by the failsafe for the rescue load; can be reused for other startup/fallback logic.

### 3. **Recovery after reload: force-hide overlay if reload also stalls**

**Where:** `_loading_overlay_failsafe()`

**When:** We already have a valid Bandcamp URL (load started but `loadFinished` never fired). We schedule the existing one-time **`_failsafe_reload_page()`** (reload after 1.5 s).

**Change:**

- Also schedule **`force_hide_overlay`** 8 seconds after the failsafe.
- So: we hide the overlay now, reload in 1.5 s. If the reload completes, the normal load path hides the overlay and runs autoplay. If the reload **also** never gets `loadFinished`, at 8 s we still run `force_hide_overlay`, which:
  - Hides the overlay.
  - Runs startup autoplay (if applicable).
- Result: even when both the first load and the reload stall, the UI ends in a usable state and we attempt autoplay.

### 4. **Progress-100 fallback: same recovery as failsafe**

**Where:** `_progress100_overlay_fallback_fired()`

**When:** Load progress reaches 100% but `loadFinished` doesn’t fire within 1 second (Chromium quirk). We used to only hide the overlay.

**Change:**

- If the current URL is a Bandcamp URL and we haven’t already done the one-time reload (`_did_failsafe_reload`):
  - Schedule **`_failsafe_reload_page()`** in 1.2 s.
  - Schedule **`force_hide_overlay`** in 7 s.
- So the progress-100 path now does the same “reload once + guarantee force-hide and autoplay” as the failsafe, giving `loadFinished` a second chance and still recovering the UI.

### 5. **Avoid double load when loadFinished fires late**

**Problem:** The progress-100 fallback (1 s after 100%) or the 8 s failsafe schedules **`_failsafe_reload_page()`** in 1.2 s or 1.5 s. If `loadFinished` then fires *after* we scheduled that reload (e.g. Chromium was just slow), we cancel the timers but the already-scheduled single-shot reload is still queued. When it runs, it reloads the page — so the first URL loads, then loads again.

**Where:** `on_page_loaded()` and `_failsafe_reload_page()` in `player_window.py`.

**Fix:**

1. **`on_page_loaded(success)`**  
   When a load completes successfully, set **`self._has_url_loaded = True`**. That marks "a URL has actually finished loading" in one place (including the normal startup path).

2. **`_failsafe_reload_page()`**  
   At the start, if **`_has_url_loaded`** is true, return without calling `web_view.reload()`. So if `loadFinished` had already run (possibly after we scheduled the reload), the delayed callback no longer reloads and the double load is avoided.

**Result:** If the first URL finishes loading before or shortly after the progress-100 / failsafe logic runs, the later `_failsafe_reload_page()` call is a no-op. If the load really never completes, we still only reload once. Rescue and backup logic (15 s, no-URL rescue) continue to use `_has_url_loaded` to decide whether to trigger a load.

---

## Timing summary

| Event                         | Delay   | Action |
|------------------------------|--------|--------|
| Failsafe (no valid URL)      | 300 ms | `load_url(first_url)` (rescue load) |
| Failsafe (has valid URL)     | 1.5 s  | `_failsafe_reload_page()` |
| Failsafe (has valid URL)     | 8 s    | `force_hide_overlay()` |
| Progress-100 fallback        | 1.2 s  | `_failsafe_reload_page()` |
| Progress-100 fallback        | 7 s    | `force_hide_overlay()` |

---

## Resulting behaviour

- **Stall before any Bandcamp URL is set:**  
  Failsafe runs → we load the first playlist URL (rescue) → overlay shows again and a normal load runs. If that still fails, the 8 s force-hide is not used for this path (we returned early); a later failsafe on the rescue load would apply the normal “reload + force-hide” logic.

- **Stall after URL is set but `loadFinished` never fires:**  
  Failsafe or progress-100 hides the overlay and schedules reload + force-hide. Either the reload completes and the normal path runs, or after 7–8 s we force-hide and run startup autoplay, so the UI is usable and closer to a successful launch.

---

## Code references

- **`_get_first_url_to_load()`** – `player_window.py` (helper).
- **`_loading_overlay_failsafe()`** – startup rescue (no valid URL) + reload + 8 s `force_hide_overlay`.
- **`_progress100_overlay_fallback_fired()`** – reload + 7 s `force_hide_overlay`.
- **`_failsafe_reload_page()`** – one-time `web_view.reload()` unless `_has_url_loaded` is already true (avoids double load when `loadFinished` fires late).
- **`force_hide_overlay()`** – hides overlay, restores context menu, runs startup autoplay when appropriate.
- **`on_page_loaded()`** – sets **`_has_url_loaded = True`** on success so failsafe/backup and `_failsafe_reload_page()` know the load completed.

Failsafe timer is **8 s** on startup (`_is_startup_load`) and **12 s** otherwise; see `on_page_load_started()`.

---

## Chromium startup retry and friendly error (Qt WebEngine)

**Problem:** Sometimes Qt WebEngine / Chromium fails to start when creating the main web view (e.g. slow disk, first run, GPU/driver quirk). Previously this could throw or hang with no user-facing message.

**Where:** `PlayerWindow.__init__` (around `setup_web_view`) and `_setup_web_view_once()` in `player_window.py`.

**Behaviour:**

1. **Single-attempt helper:** The actual WebEngine setup is in **`_setup_web_view_once()`**. It creates `QWebEngineView()`, sets the page/profile, and configures drag/drop and styling. The public **`setup_web_view()`** simply calls this (for any code that invokes it outside `__init__`).

2. **Retry in `__init__`:**
   - Call **`_setup_web_view_once()`** inside a try/except.
   - On **first exception:** log a warning, run the event loop for ~2 seconds (`processEvents` + `time.sleep(0.1)` × 20) so the system can settle, then call **`_setup_web_view_once()`** again.
   - On **second exception:** log the exception, show a **QMessageBox** titled *"Browser engine failed to start"* with:
     - Short text: Chromium failed to start; suggest closing other apps and starting again, or updating Windows and graphics drivers.
     - Detailed text: the first and second exception messages.
   - Then call **`sys.exit(1)`** so the app does not continue without a working web view.

3. **Result:** Users get a clear explanation and can retry launch or fix their environment instead of a silent crash or hang.

---

## Startup backup timer (15 s)

**Problem:** If the event loop is busy or deferred_init’s 50 ms timer is delayed, the initial URL load might never run. The loading-overlay failsafe only runs **after** a load has started (when `on_page_load_started` has been called). If startup never gets that far, we need a fallback that runs later.

**Where:** End of **`deferred_init()`** and new method **`_startup_backup_check()`** in `player_window.py`.

**Behaviour:**

1. At the end of **`deferred_init()`**, before setting **`_deferred_init_done = True`**, schedule a single-shot timer: **15 seconds** → **`_startup_backup_check()`**.

2. **`_startup_backup_check()`** (runs 15 s after deferred_init):
   - If **`_has_url_loaded`** is already true, return (startup succeeded).
   - Otherwise log: *"Startup backup: no URL loaded after 15s, triggering rescue load"*.
   - Call **`_get_first_url_to_load()`** to get the same URL used for normal startup (last played or first playlist item).
   - If a URL is returned, schedule **`load_url(rescue_url, is_startup_load=True)`** in 300 ms.
   - Schedule **`force_hide_overlay`** in 8 s so the loading overlay does not stay up forever if the rescue load also stalls.

3. **Result:** If Chromium started but the first load never ran or never completed, the backup gives `loadFinished` (and the existing 8 s overlay failsafe) another chance, and the UI still recovers via `force_hide_overlay` if needed.

---

## Summary table (all startup-related timers)

| What                    | When / delay        | Action |
|-------------------------|---------------------|--------|
| Chromium startup        | On first failure    | Wait ~2 s, retry `_setup_web_view_once()` once |
| Chromium startup        | On second failure   | Show "Browser engine failed to start" message, then `sys.exit(1)` |
| Startup backup          | 15 s after deferred_init | If `_has_url_loaded` still false: rescue load + 8 s `force_hide_overlay` |
| Loading overlay failsafe| 8 s (startup) / 12 s (other) | Rescue load or reload + `force_hide_overlay` (see main doc above) |
| Progress-100 fallback   | 1 s after progress 100%   | Reload + `force_hide_overlay` (see main doc above) |
