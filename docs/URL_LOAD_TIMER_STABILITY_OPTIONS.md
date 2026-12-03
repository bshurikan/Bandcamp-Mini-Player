# URL load timer stability — proposed options

Tracking document for timer-handling and stability improvements identified during analysis (June 2026). **No changes implemented yet** — use this to prioritize work without losing context.

**Context:** App is mostly stable. A crash was observed when switching URLs in **mini mode** with the **attached playlist open** and the **loading overlay** visible. Likely causes: Win32 timer/USER-object exhaustion, `processEvents` reentrancy during `load_url`, overlapping “unstick” paths, or WebEngine renderer termination (logged only, no recovery).

**Related docs:** `docs/TIMER_BUDGET.md`

---

## Recommended implementation order (safest first)

| Priority | Option | Risk | Status |
|----------|--------|------|--------|
| 1 | [Add missing timers to URL teardown](#1-add-missing-timers-to-url-teardown) | Very low | Done |
| 2 | [Allow exhaustion resume during hold](#2-allow-_timer_exhaustion_resume_timer-during-hold) | Very low | Done |
| 3 | [Coalesce failsafe singleShots](#3-coalesce-failsafe-singleshots) | Low–medium | Done |
| 4 | [Revisit processEvents after overlay show](#4-revisit-processevents-after-overlay-show) | Medium | Deferred |
| 5 | [Defer/slim mini playlist repaint in load_url](#5-deferslim-mini--playlist-repaint-in-load_url) | High | Deferred |
| 6 | [Renderer crash recovery](#6-renderer-crash-recovery) | Medium–high | Deferred |

---

## 1. Add missing timers to URL teardown

**Risk: very low** — safest first step.

**What:** At the start of `load_url` (and/or in `_stop_load_overlay_and_fallback_timers`), stop timers that currently survive URL changes:

| Timer | Purpose | Why stop on new load |
|-------|---------|----------------------|
| `_cleanup_player_positioning_seq_timer` | 4-step JS cleanup chain (~5s) after autoplay/positioning | Old load’s JS must not run on new page |
| `_playback_check_timer` | ~1s poll for playback finished | Stale poll for previous page |
| `_track_number_check_timer` | Track number sync poll | Same |
| `_play_limits_check_timer` | Periodic listen-limit check | Restarted by `setup_playback_monitoring` after load |

**Why safe:** Defensive cleanup only. Playback/limit monitoring is re-armed after the new load completes. Stopping positioning cleanup prevents wrong-page JS — correct behavior.

**Regression surface:** Only if something intentionally relied on load A’s timer firing during load B (already a race).

**Files:** `modules/player_window.py` — `load_url`, `_stop_load_overlay_and_fallback_timers`

---

## 2. Allow `_timer_exhaustion_resume_timer` during hold

**Risk: very low**

**What:** In `_schedule_coalesced_single_shot`, the post-exhaustion hold window currently allows only `_queued_url_resume_timer`. Requests to schedule `_timer_exhaustion_resume_timer` during hold are **silently dropped**, so `_pending_load_url_after_timer_exhaustion` can sit orphaned until the user navigates again.

**Fix:** Add `_timer_exhaustion_resume_timer` to the hold-window allowlist (same treatment as `_queued_url_resume_timer`).

**Why safe:** Narrow policy change. Affects only the recovery path after timer exhaustion. Does not change normal loading, overlay, or playlist paint.

**Files:** `modules/player_window.py` — `_schedule_coalesced_single_shot`, `load_url` (hold branch ~18888)

---

## 3. Coalesce failsafe singleShots

**Risk: low–medium** (still relatively safe)

**What:** Replace raw `QTimer.singleShot` in failsafe paths with coalesced timers:

- ~line 20013: startup rescue `load_url` after 300ms
- ~line 20024: `_failsafe_reload_page` after 500ms

**Why:** Each retry mints new Win32 timer handles during the window when exhaustion is most likely. Coalescing reuses existing `QTimer` instances.

**Caveats:**

- Use **dedicated** coalesced attrs (e.g. `_failsafe_rescue_load_timer`, `_failsafe_retry_load_timer`).
- Ensure they are listed in `_stop_load_overlay_and_fallback_timers` so a new load cancels a pending retry (desired, not a regression).

**Why relatively safe:** Failsafe **logic** unchanged; only scheduling mechanism changes.

**Files:** `modules/player_window.py` — `_loading_overlay_failsafe`, `_stop_load_overlay_and_fallback_timers`

---

## 4. Revisit processEvents after overlay show

**Risk: medium** — test carefully; defer until needed.

**What:** `load_url` calls `QApplication.processEvents(ExcludeUserInputEvents)` immediately after `loading_overlay.show()` (~19236). This can re-enter queued URL processing, resize handlers, or another partial `load_url` while the first is mid-setup.

**Options (if pursued):**

- Narrow scope (e.g. skip pump when already inside `load_url` / re-entrant guard).
- Defer pump to next event-loop tick via coalesced 0ms timer.

**Regression risk:** Overlay may not paint for a frame; playlist/overlay z-order may glitch; mini-mode layout may settle later. The call was likely added for immediate overlay visibility.

**Files:** `modules/player_window.py` — `load_url` (~19234–19238)

---

## 5. Defer/slim mini + playlist repaint in load_url

**Risk: high** — avoid until safer items are done and crash still reproduces.

**What:** When playlist is visible in mini mode, `load_url` runs a synchronous repaint storm (stylesheet clear/reset, `repaint()` on list, sidebar, container) to fix **black playlist** when switching URLs (~19240–19318).

**Why risky:** That block was added to fix a real visual bug. Deferring until overlay hides or trimming repaints is the most likely way to bring black playlist back.

**When to consider:** Only after options 1–3, with clear repro, and before/after visual check in mini + attached playlist + URL switch.

**Files:** `modules/player_window.py` — `load_url`

---

## 6. Renderer crash recovery

**Risk: medium–high** — separate, scoped effort.

**What:** `_on_webengine_render_process_terminated` currently logs and sets a 2.5s navigation hold only. No overlay teardown, page recreation, or user-visible recovery. Rapid `stop()`/`setUrl()` during URL switching can terminate the renderer; subsequent `runJavaScript` on a dead page can hard-crash Qt WebEngine.

**Possible directions:**

- Recreate `QWebEnginePage` / reload with user message.
- Force overlay hide + safe idle state + “Reload page” action.
- Extend navigation cooldown and block JS until page is healthy.

**Why risky:** Easy to break login state, fan account flows, injected JS, or playback if done hastily.

**Files:** `modules/player_window.py` — `_on_webengine_render_process_terminated`, WebEngine setup; possibly `modules/qt_compat.py` for guarded `runJavaScript`

---

## Explicitly low priority / OK as-is

| Area | Notes |
|------|--------|
| Detach / reattach pin-focus timers | 5× short `singleShot` per detach/reattach; idempotent; rapid toggle tested fine |
| Mode switch deferred work | `_cancel_mode_switch_deferred_work`, generation guards — well governed |
| Playlist drag hover / sidebar transitions | Event-driven or coalesced; not primary crash suspects |

---

## Diagnostics for next repro

Check `Logs/error_log.txt` around crash time:

- `[Qt Warning] registerTimer: Failed to create a timer` → timer exhaustion
- `[WebEngine] renderProcessTerminated` → renderer death
- Python traceback → different class of bug

---

## Change log

| Date | Notes |
|------|--------|
| 2026-06-09 | Initial options doc from stability analysis (mini mode URL switch + playlist + overlay) |
| 2026-06-09 | Option 1 implemented: stale playback/positioning timers stopped in `_stop_load_overlay_and_fallback_timers` |
| 2026-06-09 | Option 2 implemented: `_timer_exhaustion_resume_timer` allowed during exhaustion hold window |
| 2026-06-09 | Option 3 implemented: failsafe rescue/retry use `_failsafe_rescue_load_timer` / `_failsafe_retry_load_timer` |
