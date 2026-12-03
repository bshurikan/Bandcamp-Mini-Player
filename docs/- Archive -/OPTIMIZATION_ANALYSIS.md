# Bandcamp Player – Performance & Optimization Analysis

## Summary

The app can feel laggy and slow the whole system mainly due to:

1. **Two QtWebEngine processes loading the same Bandcamp page** (player profile + fan profile).
2. **Heavy debug logging** (many `print("[DEBUG] ...")` and per-track/timer logs) running in normal use.
3. **Layout thrashing** from `_update_player_section_position` being called many times in quick succession (including 4–5 timers per event).
4. **Repeated theme application** with the same palette (no “skip if unchanged” check).
5. **Duplicate tracklist work** (same track titles processed multiple times in JS and Python).

Below are the findings and recommended changes. Implemented fixes are noted.

---

## 1. Dual WebEngine (Player + Fan Profile)

**Observation:** Two QWebEngine profiles run at once:

- **Player profile (default):** Main album/player page.
- **Fan profile (`BandcampFanProfile`):** Hidden page kept in sync with the player URL for follow/wishlist and login.

On every player URL change, `urlChanged` triggers `_schedule_fan_runner_sync` (600 ms debounce), which loads the **same** Bandcamp URL in the fan runner. So each navigation causes:

- Two full Chromium renderer processes.
- Two full loads of the same album page (DOM, JS, network, Bandcamp scripts).

That doubles CPU, memory, and I/O and can make the whole machine feel sluggish.

**Recommendation (implemented):** Defer fan runner sync until fan state is actually needed:

- **Do not** connect `urlChanged` to `_schedule_fan_runner_sync` at startup.
- Load the fan runner URL only when:
  - The account menu is opened (follow/wishlist state), or
  - The delayed startup refresh runs (e.g. 4 s), or
  - The user uses login / follow / wishlist.

`get_state` (and related flows) already load the fan runner URL when they run, so behavior stays correct while avoiding a second full page load on every navigation.

**Result:** One WebEngine load per navigation instead of two; fan runner loads only when the app needs follow/wishlist state.

---

## 2. Debug Logging

**Observation:** Logs show a large amount of always-on debug output:

- Python: `[DEBUG]`, `[REGULAR MODE DEBUG]`, `[MODE SWITCH DEBUG]`, `[ICON DEBUG]`, `[COVER ART DEBUG]`, plus `_update_player_section_position` and tracklist “Checking separator” / “Final display_text” per track.
- This runs at normal log level (no `DEBUG=1`), so it adds string formatting, I/O, and console overhead during normal use.

**Recommendation (implemented):** Use the logging API and only emit at debug level:

- Replace all `print(f"[DEBUG] ...")` (and similar) with `logger.debug(...)`.
- Rely on the existing `DEBUG` env check for log level so that in production (no `DEBUG`) these messages are no-op.

**Result:** No debug spam in normal use; lower CPU and I/O from logging.

---

## 3. Layout Thrashing: `_update_player_section_position`

**Observation:** `_update_player_section_position` is:

- Called directly and then again via several `QTimer.singleShot(10, 50, 100, 200)` (and sometimes 300 ms) in multiple places (resize, toggle playlist, detach/reattach, etc.).
- Logs show many consecutive “_update_player_section_position called” and “Layout invalidated and geometry updated” / “Resetting player section” for a single user action (e.g. minimize).

That causes redundant layout work and can contribute to UI lag.

**Recommendation (implemented):**

- **Debounce:** Schedule a single execution (e.g. 50 ms) and cancel/reschedule on each new request so only one run happens per burst of events.
- **Reduce timer storm:** Where the code currently does “call now + 10 + 50 + 100 + 200 ms”, replace with one debounced call (e.g. 50 ms) so we only run once per “event burst”.

**Result:** Fewer layout passes and less work per user action.

---

## 4. Theme Application

**Observation:** Album theme logs show the same palette applied repeatedly:

- `[Album theme] _compute_palette` and `_apply_theme_styles` / “Applying theme (main thread)” run multiple times for the same URL and same `_album_colors` (e.g. same `bg_main`/`accent`).
- There is no “skip if palette unchanged” check, so we do full stylesheet and widget updates every time.

**Recommendation (implemented):** In `apply_theme` / before doing heavy work in `_apply_theme_styles`:

- Compare the newly computed palette to the current `_palette` (e.g. by key values that affect the UI).
- If equal, skip recomputation and style application.

**Result:** Fewer redundant theme updates and less UI work when nothing changed.

---

## 5. Tracklist / JS Duplication

**Observation:**

- In the **player** DevTools, Bandcamp’s `cleanTrackTitle` and “Tracklist Widget - Track N: Extracted title” run many times for the same 40 tracks (multiple full passes).
- Our injected script and the tracklist widget also run on each pass, and Python logs “Track N: Received title from JS”, “Checking separator”, “Final display_text” for every track, multiple times.

So the same tracklist is processed repeatedly (JS + Python), which adds cost on load and when the page re-renders.

**Recommendation:**

- **Python (implemented):** All tracklist-related debug prints should be `logger.debug(...)` so they are off in production.
- **JS (optional):** If we control the injected script, consider batching track updates or running title extraction once per tracklist change instead of on every DOM update. If the duplication comes from Bandcamp’s Vue/app, we can only avoid re-processing on our side (e.g. only run when track count or list actually changes).

**Result:** Less Python-side work and log I/O; optional JS change can reduce duplicate work further.

---

## 6. Other Notes

- **Autofill.enable / DevTools:** The “Request Autofill.enable failed” (and similar) messages come from Chromium/DevTools and are harmless; they can be ignored for app performance.
- **Stripe “Unrecognized feature: 'payment'”:** From Bandcamp’s page, not our code; no change needed.
- **Sentry 429:** Bandcamp’s own error reporting; not under our control.
- **WASAPI loopback:** If the image viewer or viz runs an analyzer continuously, consider pausing or throttling when the window is not visible to save CPU.

---

## Implementation Status

| Item                         | Status      | Notes |
|-----------------------------|------------|-------|
| Defer fan runner sync       | Implemented | urlChanged no longer triggers sync; sync on first get_state / menu / login |
| Debug prints → logger.debug | Implemented | player_window, player_widgets, playlist |
| Debounce _update_player_section_position | Implemented | Single 50 ms debounce; timer storm reduced |
| Theme skip when unchanged  | Implemented | apply_theme / _apply_theme_styles skip when palette equal |
| Tracklist debug → logger.debug | Implemented | player_widgets tracklist prints gated |

No documentation was added for end users; this file is for development reference.
