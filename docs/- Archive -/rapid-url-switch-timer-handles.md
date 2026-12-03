# Rapid URL Switching and Timer Handle Exhaustion

## The error

When switching URLs very rapidly (e.g. clicking Next Album or playlist items in quick succession), you can hit:

```text
QEventDispatcherWin32::registerTimer: Failed to create a timer (The current process has used all of its system allowance of handles for Window Manager objects.)
```

Automatic advance (e.g. when an album finishes) usually leaves enough time between loads, so the problem shows up mainly when the user manually triggers many URL changes in a short time.

---

## 1. How does the event dispatcher work, and can we clear it?

### What’s going on

- **Qt’s event loop** is driven by `QEventDispatcherWin32` on Windows. When you call `QTimer.singleShot(ms, callback)` or `QTimer.start(ms)`, Qt registers a **Windows timer** via `SetTimer()` (WM_TIMER).
- Windows has a **per-process limit** on the number of these timer IDs (often on the order of a few thousand to ~10,000, and can be lower under load). Each `QTimer.singleShot` that is **created** consumes a handle until it fires (or the timer is stopped).
- We **cannot** “clear” or “flush” the event dispatcher to free timer handles. Handles are released only when:
  - The timer fires and the one-shot is removed, or
  - Code explicitly stops the timer (e.g. `timer.stop()`), or
  - The process exits.

So we have **no direct control** over the dispatcher itself; we can only control **how many timers we create** and **how long they live**.

### What we can do

- **Create fewer timers**  
  - Reuse a single `QTimer` and reschedule it (e.g. chains like “50 ms → theme → 400 ms → sample_album_colors”) instead of many `QTimer.singleShot` calls.  
  - Skip scheduling deferred work when we’re in a “burst” (e.g. a new load started before the previous one’s timers had time to fire).  
  - See `docs/STARTUP_AND_TIMERS.md` for existing strategies (load-id checks, deferred chains, debounce).

- **Stop timers when they’re obsolete**  
  - When starting a new `load_url`, stop any previous load’s deferred timers (e.g. `_load_url_deferred_timer`, `_page_loaded_tracklist_timer`) so they don’t keep running and we don’t add more on top.

- **Avoid creating new timers during a burst**  
  - If the last load started very recently (e.g. &lt; 350–400 ms ago), skip scheduling non-essential deferred work for the new load; the “winning” load’s `on_page_loaded` can handle UI later.  
  - This is described in STARTUP_AND_TIMERS; ensuring it’s consistently applied in `load_url` and in `_on_url_changed_for_album_theme` helps.

So: we **don’t** clear the dispatcher; we **reduce and shorten** timer usage so we stay under the handle limit.

---

## 2. Should we throttle manual URL changes (e.g. “load cool-down”)?

### Would it help?

**Yes.** If the user cannot start a new load until the previous one has had a short “cool-down” (e.g. 400–600 ms), then:

- Fewer loads are started per second.
- Each load creates a batch of timers (in `load_url`, `on_page_loaded` deferred, theme, tracklist, etc.); with a short cooldown, many of those timers will fire and be removed before the next batch is created.
- So the total number of **active** timers at any time stays lower, and we’re less likely to hit the Windows limit.

So a **user-facing throttle** (e.g. “ignore Next/Previous/click for 400–500 ms after the last load started”) would directly reduce timer creation and help avoid the error.

### Trade-offs

- **Pros**  
  - Prevents handle exhaustion from rapid clicking.  
  - Simple to reason about: “one load per N ms” cap.  
  - No change to how the event dispatcher works.

- **Cons**  
  - User might feel a slight “lag” when mashing Next/Previous or clicking through the playlist very fast.  
  - Need to decide: throttle only “manual” navigation (Next/Previous, playlist click) vs also things like “Open URL” or programmatic loads. Usually throttling **user-initiated** load is enough.

### Possible implementation

- **Where:** In the code that initiates a load in response to the user (e.g. `PlaylistSidebar.load_next_album` / `load_previous_album`, and the double-click / “load this URL” path). Alternatively, at the start of `load_url(url, is_user_initiated=True)` when `is_user_initiated` is True.
- **How:**  
  - Record `_last_load_started_time` at the start of `load_url`.  
  - When the user triggers a load (Next, Previous, or click on playlist item), call a wrapper that:  
    - If `time.time() - _last_load_started_time < COOLDOWN_MS / 1000.0`: **return without calling `load_url`** (and optionally show a brief tooltip like “Please wait…” or do nothing).  
    - Else: call `load_url` as usual.  
  - `COOLDOWN_MS` could be 400–600 ms so that timers from the previous load have time to fire.

- **What not to throttle**  
  - Startup load, rescue/retry loads, and other programmatic loads can stay unthrottled so we don’t block recovery or automation.

### Relation to existing safeguards

- **Load-id and deferred loadFinished**  
  These prevent **logic** bugs (e.g. overlay flash, applying theme to the wrong URL). They don’t reduce the number of timers created; they only make sure that when timers fire, we ignore obsolete work. So they don’t replace a throttle; they complement it.

- **“Skip scheduling in load_url when in a burst”**  
  If we skip creating timers when the previous load started within 350 ms, we already reduce timers **per load** during rapid switching. But the user can still start a **new** load every 50 ms; each of those loads still does work (overlay, `setUrl`, loadStarted, etc.) and can create some timers (e.g. the 280 ms deferred loadFinished, failsafe timers). So a **cooldown** on starting the next load is still the most direct way to cap how often we create a new batch of timers.

---

## Summary

| Question | Short answer |
|----------|----------------|
| **How does the event dispatcher work, and can we clear it?** | Qt registers Windows timers (`SetTimer`) for each `QTimer.singleShot` / `QTimer.start`. We cannot “clear” the dispatcher; handles are freed only when timers fire or are stopped. We can only **create fewer timers** and **stop obsolete ones** (reuse timers, skip scheduling in bursts, stop previous load’s timers when starting a new load). |
| **Should we throttle manual URL changes?** | **Yes, it would help.** A short cooldown (e.g. 400–600 ms) before allowing another user-initiated load prevents starting many loads per second and keeps the number of active timers lower. Implement at the “user clicked Next/Previous or playlist item” layer (or at the start of `load_url` when `is_user_initiated=True`), and leave startup/programmatic loads unthrottled. |

For existing timer-reduction strategies (chains, debounce, load-id checks), see **`docs/STARTUP_AND_TIMERS.md`**.

---

## Implemented: state-based cooldown (block while loading)

A **state-based cooldown** is implemented: user-initiated loads (Next, Previous, playlist click, etc.) are **blocked** while a load is already in progress.

- **Where:** At the start of `load_url()` in `modules/player_window.py`.
- **Logic:** If `is_user_initiated` is True and either `is_loading` or `_url_we_are_loading` is set, `load_url` returns immediately without starting a new load. The user can try again once the current load has finished (e.g. when the fan account button loading animation has completed).
- **Effect:** Matches the observed stable behaviour: allowing the current URL load (and related work like the fan account refresh) to finish before changing URLs avoids timer handle exhaustion. No new load is started until the previous one has settled.
- **Not throttled:** Startup loads, rescue/retry loads, and other programmatic loads (`is_user_initiated=False`) are unchanged and can run whenever needed.

---

## Timers from play-pending, late-recovery, and autoplay-retry (reusable, stopped on new load)

The following features add timers that could otherwise pile up on rapid URL switch:

| Feature | Timer | Delay | Risk if not reusable |
|--------|--------|-------|----------------------|
| **Play/pause during load** (AbortError fix) | Run play when load completes | 400 ms | One extra singleShot per “play pressed while loading” |
| **Failed startup** (late recovery) | Delay autoplay after failsafe/progress-100 | 2.5 s | One 2.5 s singleShot per load when overlay was hidden by failsafe |
| **Failed startup** (autoplay retry) | Retry autoplay if playback didn’t start | 2.5 s | One 2.5 s singleShot per load after autoplay |

**Implemented:** All three use **reusable** `QTimer` instances (created once, `setSingleShot(True)`, `.stop()` then `.start(ms)` when needed):

- `_play_pending_after_load_timer` → 400 ms → `_trigger_play_pause`
- `_late_recovery_autoplay_timer` → 2500 ms → `_on_late_recovery_autoplay_timeout` → `_run_autoplay_then_schedule_retry`
- `_autoplay_retry_check_timer` → 2500 ms → `_maybe_retry_autoplay`

At the start of **`load_url()`**, we **stop** these timers if they are active (same block that stops `_on_page_loaded_deferred_timer`, `_fan_purchased_recheck_timer`, etc.). So a new load cancels any pending play-pending, late-recovery, or retry-check timer from the previous load, and we only ever have at most one of each type registered. This avoids adding extra handles when the user rapidly switches URLs.

**Purchased bypass:** The play-limit bypass for purchased items uses one `QTimer.singleShot(100, _maybe_apply_purchased_bypass)` per page load (from `_on_page_loaded_deferred`). That is one short-lived 100 ms timer per load and is not cancelled on new load; the fan recheck uses a reusable `_fan_purchased_recheck_timer` which is already stopped in `load_url`.
