# Volume reliability (Qt → Bandcamp WebEngine)

This document describes how the player keeps the in-page HTML5 audio gain aligned with the app’s volume control, why multiple layers are needed, and how timers are kept cheap on Windows.

**Primary implementation:** `modules/player_window.py` — `_volume_apply_to_page_js()`, `_push_volume_to_web_engine()`, `on_volume_changed`, `apply_volume`, and playback/autoplay JS that calls `window.__bcApplyPlayerVolume()` where appropriate.

---

## Problems we are solving

1. **`runJavaScript` is asynchronous**  
   Python schedules work on the Chromium side; the page may not have the `<audio>` node or Bandcamp’s internal player reference yet. A single injection can miss the element that will become audible moments later.

2. **Bandcamp’s player is not “just `document.querySelector('audio')`”**  
   The audible element is often `gplaylist._player._html5player._mediaElem` when the global `gplaylist` object exists. Generic `querySelectorAll('audio')` alone can miss or duplicate work. We mirror the approach used by the Bandcamp Volume browser extension (see comments in code referencing `bandcamp-volume.js`).

3. **Deferred play resets gain**  
   Bandcamp logs messages such as `HTML5Player-1: Play event was deferred; simulating it now...` when it synthesizes playback. That path can **reapply default volume** after our injection. We need **re-assertion** after play events and when the browser reports volume drift.

4. **Timer handle pressure on Windows**  
   Each `QTimer.singleShot` can contribute to Win32 timer handle usage. Rapid volume changes must not allocate many one-shot timers per event. See also [TIMER_BUDGET.md](TIMER_BUDGET.md).

---

## JavaScript side (`_volume_apply_to_page_js`)

Each run injects an IIFE that:

- Sets **`window.__bcPlayerVolume`** to the desired level (0.0–1.0, from `volume_level` 0–100).
- Defines **`window.__bcApplyPlayerVolume()`**, which:
  - Sets volume on **`gplaylist._player._html5player._mediaElem`** when present.
  - Sets **`volume` on every `<audio>`** in the document as a fallback.
- Installs **one-time global hooks** (guarded by `window.__bcPlayerVolumeHook`):
  - **`playing`**, **`loadedmetadata`**, **`canplay`**, **`play`** (capture) — re-apply when media elements become relevant.
  - **`volumechange`** (capture) — **`onVolumeChangeDrift`**: if any `<audio>`’s volume differs from `window.__bcPlayerVolume` by more than **~0.02**, re-call `__bcApplyPlayerVolume()` (with **`__bcVolReassertGuard`** to avoid recursion).
  - **`MutationObserver`** on `document.documentElement` — DOM changes can attach new audio nodes; re-apply on the next animation frame (throttled with `__bcVolMOScheduled`).
- Calls **`__bcApplyPlayerVolume()`** immediately and via **`requestAnimationFrame`** (including double-rAF once) so late layout still gets a pass.

Autoplay and album-play JS elsewhere in `player_window.py` also invokes **`__bcApplyPlayerVolume()`** before/after `audio.play()` where needed so deferred play does not leave the wrong gain.

---

## Python side: pushing volume (`_push_volume_to_web_engine`)

**Goal:** Run the injection **immediately** and then **a few more times** at fixed offsets so queued Chromium work and Bandcamp’s deferred play still see the correct level — **without** spawning four separate `QTimer.singleShot` calls per user action.

**Mechanism:**

- **`_run()`** calls `page.runJavaScript(_volume_apply_to_page_js())` once synchronously from the caller’s perspective (still async in the renderer).
- A **single reusable** `QTimer`, **`_volume_followup_timer`** (`setSingleShot(True)`), runs a chained **`tick`**:
  - First **`start(0)`** — next event-loop turn (replaces a dedicated `singleShot(0)`).
  - Then **`50` ms**, **`150` ms**, **`300` ms** — same **absolute** times as the earlier design: **0, 50, 200, 500 ms** from the start of the burst (0 + 50 + 150 + 300).
- **`_volume_push_generation`** increments on every push; **`tick`** and the initial `_run` closure capture the generation and **bail out** if a newer push superseded this chain (avoids stale applies when the user moves the slider quickly).

This yields **one** `QTimer` object per window for follow-ups instead of **four** ephemeral one-shots per push.

---

## Playback monitoring follow-ups

After **`setup_playback_monitoring`** installs page JS, the app calls **`_push_volume_to_web_engine()`** once, then schedules two additional pushes using **`_schedule_coalesced_single_shot`**:

- **`_volume_push_after_monitor_100_timer`** — 100 ms  
- **`_volume_push_after_monitor_400_timer`** — 400 ms  

Coalescing matches the project pattern: repeated monitoring setup does not stack duplicate handles. See `_schedule_coalesced_single_shot` in `player_window.py`.

---

## Load teardown

**`_stop_load_overlay_and_fallback_timers`** stops **`_volume_followup_timer`**, **`_volume_push_after_monitor_100_timer`**, and **`_volume_push_after_monitor_400_timer`** so volume-related single-shots do not fire after navigation teardown (consistent with other load-related timers).

---

## UI paths that trigger a push

- **Slider:** `valueChanged` → `on_volume_changed` → `_push_volume_to_web_engine()` (immediate hearing-safety path).
- **Mute / volume up / down:** call `on_volume_changed` directly; the slider is updated with **`blockSignals(True)`** so the slider does not double-fire.
- **`apply_volume()`:** pushes to the page and syncs the slider **without** writing settings again (used when reapplying saved level).

---

## What we intentionally did *not* do

- **Debouncing the slider** — would add latency to the first apply; avoided for hearing safety.
- **Silencing benign console noise** (Stripe `payment`, Bandcamp deferred-play logs, Qt DevTools Autofill CDP gaps) — left visible so logs still prove the pipeline is active; see team discussion if filtering is ever desired.

---

## Related docs

- [TIMER_BUDGET.md](TIMER_BUDGET.md) — timer reuse and Windows handle discipline  
- [rapid-url-switch-timer-handles.md](rapid-url-switch-timer-handles.md) — URL churn and timer exhaustion context  
