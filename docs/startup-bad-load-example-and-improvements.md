# Bad Startup Example: URL Repeatedly Failed to Load

This document analyses a **real bad startup** where the initial URL failed to load reliably; the same URL worked fine on the next session. It ties the behaviour to existing startup/load logic, explains **why it happened**, and discusses **what we can do about it**. It also points to existing docs for improving startup.

---

## Existing documentation (startup and load)

We already have detailed docs for startup and load reliability:

| Doc | Purpose |
|-----|--------|
| **`startup-load-reliability.md`** | Two-phase startup (300 ms delay before first load); why first load was failing; optional tweaks (delay, prewarm, etc.). |
| **`startup-improvements.md`** | Rescue and recovery: failsafe (8 s), reload retry, force_hide_overlay, 15 s backup, progress-100 fallback, avoiding double load. |
| **`STARTUP_OVERLAY_IMPROVEMENT.md`** | Minimum overlay time (1.2 s), waiting for progress 100% (or 2 s) before fade-in, so overlay doesn’t hide before the page is ready. |
| **`fix-play-pause-during-load-abort-error.md`** | Not running play/pause while the page is loading; queuing play when load completes. |

The bad startup below is a **concrete example** of the Chromium/loadFinished quirks those docs describe, and why “reload or switch URL” can be needed.

---

## Example: bad startup log (summary)

- **11:38:46** – Load started for initial URL (gojii track). Overlay shown, **8 s failsafe** started (startup).
- **11:38:54** – **Loading overlay failsafe fired:** “hid overlay after timeout (loadFinished may not have fired)”. So the **first load did not get `loadFinished` within 8 seconds** (Chromium/WebEngine quirk, more common on Windows).
- **11:38:59** – **`loadFinished` fired late** (~13 s after load start). So the main frame did eventually finish, but after the failsafe had already run.
- **11:38:59** – `on_page_loaded` and `fade_in_page` ran (from that late `loadFinished` or from the failsafe-triggered reload). Normal post-load timers ran (e.g. 1.8 s `force_hide_overlay`).
- **11:39:00–11:39:04** – Tracklist kept reporting “page is still loading, will retry”. So from the app’s point of view the **DOM/player was not ready** for several more seconds.
- **11:39:00** – **`force_hide_overlay` autoplay** ran (from the 1.8 s backup timer). So we **attempted autoplay while the page was still “loading”** in our own checks.
- **11:39:07** – User switched to next album; later **11:39:12 / 11:39:15** previous album (back to gojii); **11:39:18–11:39:20** – that **fresh load** of the same URL completed and autoplay ran successfully.

So in practice: **first load (and any reload) left the player in a bad or inconsistent state; a manual “switch away and back” (or reload) gave a clean load and fixed it.**

---

## Why it happened

1. **`loadFinished` was very late (13 s)**  
   Chromium sometimes fires `loadFinished` long after the load started (or not at all). This is the same quirk described in `startup-load-reliability.md` and `startup-improvements.md`. The **8 s overlay failsafe** correctly fired and hid the overlay, and we scheduled the **one-time reload** and **8 s `force_hide_overlay`**.

2. **Late `loadFinished` + reload timing**  
   When `loadFinished` finally fired (or when the failsafe-triggered reload completed), we ran the normal “load complete” path: `on_page_loaded` → deferred processing → fade-in and **1.8 s `force_hide_overlay`**. So we treated the page as “loaded” and ran autoplay on the 1.8 s timer.

3. **“Loaded” ≠ “player ready”**  
   Our own tracklist logic kept seeing “page is still loading, will retry” for several seconds after that. So **document load** had completed (so `loadFinished` and our post-load logic ran), but **Bandcamp’s player/tracklist** were not fully ready. Autoplay ran **too early** and likely failed or left the player in an inconsistent state (no sound, wrong state, etc.).

4. **Why switching/reloading fixed it**  
   Navigating to another album and back (or reloading the same URL) did a **new** `load_url()`. That second load completed in a normal time window, `loadFinished` fired when expected, and the “progress 100% / minimum overlay time” logic in `STARTUP_OVERLAY_IMPROVEMENT.md` gave the page time to settle. So autoplay ran when the player was actually ready.

So the failure mode is: **failsafe + late (or reload) loadFinished → we run autoplay on a page that is not yet ready → broken state until the user forces a fresh load.**

---

## What we already do (from existing docs)

- **Two-phase startup** (300 ms delay before first load) to avoid overloading the event loop and Chromium.
- **8 s overlay failsafe** (startup) so we don’t hang forever if `loadFinished` never fires.
- **One-time reload** after failsafe (and progress-100 fallback) to give `loadFinished` a second chance.
- **`force_hide_overlay`** after 7–8 s so the UI recovers and we attempt autoplay even if the reload also stalls.
- **Minimum overlay time (1.2 s)** and **wait for progress 100% (or 2 s)** before fade-in so we don’t hide the overlay too early on a *normal* load.
- **`_has_url_loaded`** and **`_failsafe_reload_page`** so we don’t double-reload when `loadFinished` fires late.

So the “bad startup” isn’t from missing rescue logic; it’s from **running autoplay when the page is still not ready** after a late or recovered load.

---

## What we can do about it

### 1. **User workaround (document)**

- If startup shows the overlay then a blank or stuck player: **reload the page** (e.g. next album then previous, or a reload control if we add one). The same URL usually loads correctly on that second load.  
- We can mention this in a “Troubleshooting” or “Startup” section in the user-facing docs or in-app help.

### 2. **Delay autoplay when load completed “late”**

- If we hid the overlay via **failsafe** (or progress-100 fallback) and **then** got `loadFinished` (or the reload’s `loadFinished`), we could treat this as a “late recovery” and **delay autoplay** (e.g. 2–3 s) after we run the normal post-load path, so Bandcamp’s player has time to initialise.  
- Implementation idea: set a flag when the failsafe (or progress-100) runs; in `force_hide_overlay` / the path that runs autoplay, if that flag is set, schedule `auto_play_first_track` with an extra 2–3 s delay instead of immediately (or in addition to the existing 1.8 s backup).

### 3. **Retry autoplay if “page still loading”**

- The tracklist already detects “page is still loading, will retry”. We could, after we call `auto_play_first_track`, **check shortly after** (e.g. 2 s) whether playback actually started (e.g. via existing playback/track-number checks). If not, and we’re still on the same URL, **retry** `auto_play_first_track` once or twice with a short delay.  
- This would help when the first autoplay runs too early; we’d automatically try again when the page is ready.

### 4. **Stronger “player ready” check before autoplay**

- Before calling `auto_play_first_track`, run a small JS check (e.g. presence of `#tracklist` or the play button, or a simple “player ready” from our injected script). If not ready, schedule a single retry (e.g. 1.5 s later) instead of running autoplay immediately.  
- Reduces the chance we run autoplay when the DOM/player isn’t ready, at the cost of a bit more logic and possibly a short delay on slow loads.

### 5. **Keep existing behaviour and only document**

- Rely on current rescues and the “reload or switch URL” workaround; add this doc and a short user-facing note. No code change, but future bad starts are understood and users have a clear recovery path.

---

## Recommendation (implemented)

- **Short term:** Add this document and a brief **user-facing note** — **Done:** `README.md` Troubleshooting now includes "Startup shows blank or stuck player" with the reload workaround.
- **Medium term (implemented):** **(2)** and **(3)** are implemented in `player_window.py`: **Late-recovery delay:** when the overlay was hidden by failsafe or progress-100, we set `_late_recovery_this_load`; autoplay then runs via `_run_autoplay_with_late_recovery_delay()`, which delays autoplay by 2.5 s so the player can settle. **Retry if playback did not start:** after autoplay we schedule `_maybe_retry_autoplay` in 2.5 s; it checks via JS if audio is playing and, if not, calls `auto_play_first_track` once more. **(4)** remains a possible follow-up.
- **Original short term (superseded):** Add this document and a brief **user-facing note** that if startup shows a blank or stuck player, **reloading the URL** (e.g. next album then previous) usually fixes it. Optionally add the same to any existing “Startup” or “Troubleshooting” section.
- **Medium term:** Consider **(2)** (delay autoplay after late recovery) and/or **(3)** (retry autoplay if playback didn’t start), as they target this exact failure mode with minimal UX impact. **(4)** is a possible follow-up if we want to be more conservative about when we consider the page “ready”.

---

## Related code and docs

- **Failsafe and reload:** `_loading_overlay_failsafe()`, `_failsafe_reload_page()`, `_progress100_overlay_fallback_fired()` in `player_window.py`.
- **Autoplay on load:** `force_hide_overlay()`, `hide_overlay()` (fade callback), and the 1.8 s timer in `_on_page_loaded_deferred()`. **Late recovery and retry:** `_run_autoplay_with_late_recovery_delay()`, `_run_autoplay_then_schedule_retry()`, `_maybe_retry_autoplay()`.
- **“Page still loading”:** Tracklist / playback checks that log “page is still loading, will retry”.
- **Docs:** `startup-load-reliability.md`, `startup-improvements.md`, `STARTUP_OVERLAY_IMPROVEMENT.md`, `fix-play-pause-during-load-abort-error.md`.
