# Bandcamp Player – Optimization Notes

Notes from session work on timer exhaustion, loading overlay, and possible next steps. Use this to continue in a new agent session.

---

## Already Done

### Timer / handle exhaustion (rapid album switching)

- **`on_page_loaded`**: When `success` is `False` (aborted/failed load), we return immediately after minimal cleanup (stop failsafe/progress timers). We do **not** run the heavy path (`_preload_cover_art()`, all the `QTimer.singleShot` calls). So aborted loads no longer create dozens of timers.
- **Recovery**: Qt message handler in `~bandcamp_pl_gui.py` detects repeated `"registerTimer: Failed to create a timer"` / `"handles for Window Manager"` messages. After 5 occurrences it calls `window._recover_from_timer_exhaustion()` (stops loading overlay animations, hides overlay, restores web view). Suppresses log spam for 60s and resets count so a later burst can trigger recovery again.
- **`_recover_from_timer_exhaustion()`** in `player_window.py`: Stops overlay animations, hides overlay, restores context menu and web view; no new timers. `on_page_loaded` (success path) clears `_timer_exhaustion_recovered` so recovery can run again on a future burst.

### Loading overlay

- Overlay uses fixed default colors (not theme-aware); original PNG with no mask/tint.
- Transparency level is controlled by **`LOADING_OVERLAY_TRANSPARENT_OPACITY`** in `player_window.py` (e.g. `0.75`); used in `apply_overlay_transparency` and in the overlay show/fade-out code so one constant controls behavior.

---

## Further Optimizations (discussed, not implemented)

### 1. Debounce `load_url` (recommended next step)

**Problem**: Rapid album switching still triggers one `load_url` (and one `setUrl`) per click. Each load can emit `loadFinished` and create timers. Even with the success=False early return, the **last** load and any in-flight loads still schedule many timers.

**Idea**: Debounce so that only the **last** requested URL is loaded per burst.

- In `load_url`, instead of calling `setUrl(url)` immediately:
  - Store the requested `url` (and any flags like `is_startup_load`, `is_user_initiated`).
  - Start or reset a short timer (e.g. 150–200 ms).
  - When the timer fires, call the actual load logic (e.g. `web_view.stop()`, `setUrl(_pending_url)`, etc.) for the **last** stored URL only.
- Effect: Rapid clicks (e.g. 10 albums in 0.5 s) result in one `setUrl` for the 10th URL and one batch of timers instead of 10.

**Where**: `Bandcamp Player/modules/player_window.py`, in `load_url`. You’ll need a single-shot timer and instance attributes like `_load_url_pending_url`, `_load_url_debounce_timer`, and to move the “real” load (stop, setUrl, etc.) into a method called from the timer.

**Caveat**: First load (e.g. startup) should not be debounced, or should use a 0 ms delay so it runs immediately.

### 2. Optional hardening

- If timer exhaustion still appears after debounce: keep the current recovery + success-check behavior; they’re complementary.
- Consider capping or throttling other heavy uses of `QTimer.singleShot` in `on_page_loaded` (e.g. multiple delays for tracklist/cover art) if profiling shows they’re a problem, but debounce alone should help a lot.

---

## File reference

| Topic              | File(s) |
|--------------------|--------|
| Load / timers      | `modules/player_window.py`: `load_url`, `on_page_loaded`, `_recover_from_timer_exhaustion` |
| Qt message handler | `~bandcamp_pl_gui.py`: after `window = PlayerWindow()`, `_qt_message_handler` |
| Overlay opacity    | `modules/player_window.py`: `LOADING_OVERLAY_TRANSPARENT_OPACITY`, `apply_overlay_transparency`, overlay show/fade code (~8628, ~8641) |
| Overlay widget     | `modules/widgets.py`: `AnimatedLoadingOverlay` |

---

## Starting a new session

You can say something like: “Implement the debounce for `load_url` described in OPTIMIZATIONS.md so rapid album switching only loads the last requested URL.”
