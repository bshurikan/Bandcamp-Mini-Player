# Bandcamp Player Handoff - 2026-03-20

This document summarizes all stability work completed in this session, current behavior, and concrete next steps for the next agent.

## Scope

Primary focus today:
- Recurring `QEventDispatcherWin32::registerTimer` failures
- Win32 UI object exhaustion under rapid album switching
- Queue soft-lock states (`Please wait...` + next/prev no-op)
- Stronger backpressure/degraded-mode behavior

Primary file changed:
- `modules/player_window.py`

## Key Findings From Logs

1. Root bottleneck is **USER object exhaustion**, not generic process handles.
   - `num_handles` stayed around ~2.3k-2.5k.
   - `user_objs` spiked to `10000` at failure.
   - `gdi_objs` stayed low (~34-36).

2. A recurring failure pattern:
   - load starts normally
   - pressure rises quickly (sometimes from low hundreds to thousands)
   - timer registration fails (`registerTimer`)
   - app recovers partially, then can degrade/re-fail in rapid-switch scenarios

3. Queue soft-lock was observed in separate runs:
   - title shows `Please wait...`
   - playlist selection updates but navigation does not start
   - next/prev and double-click appeared unresponsive

4. Multi-monitor/DPI transition appears correlated in at least one run:
   - Qt warning around `QWindowsWindow::setGeometry` on button class window
   - user reported more frequent failures after moving window to second monitor

## What Was Implemented Today

### A) Telemetry and diagnostics improvements

- Fixed Win32 USER/GDI telemetry probe reliability in `_log_handle_count`.
- Added/validated logging contexts:
  - `startup_after_*`
  - `load_started`
  - `before_recover_timer_exhaustion`
  - `after_recover_timer_exhaustion`
- Added navigation queue diagnostics:
  - `[NavQueue] queued reason=...`
  - `[NavQueue] waiting on fan gate age=...`
  - `[NavQueue] global rate-limit wait ...`

### B) Timer/backpressure hardening

- Replaced one remaining hot-path `QTimer.singleShot(100, self.fade_in_page)` with coalesced scheduling.
- Increased use of coalesced timers and hold-window suppression (continuing prior session strategy).

### C) USER-object pressure gating

- Added helpers:
  - `_get_user_object_count_windows()`
  - `_is_user_object_pressure_high()`
  - `_is_user_object_pressure_elevated()`
- Pressure thresholds evolved during testing:
  - High-pressure gate reduced from very high to aggressive levels.
  - Elevated threshold introduced for skipping non-critical work early.

### D) Global navigation rate-limit

- Added `_next_navigation_not_before` gate.
- `load_url` now queues/retries when global nav cooldown is active.
- Queued URL replay (`_process_queued_url_if_ready`) now also respects nav cooldown.
- Recovery path extends navigation hold to prevent immediate re-entry.

### E) Queue soft-lock mitigations

- Added stale `_load_url_entry_lock` watchdog force-release.
- Added queued URL watchdog for stale fan-loading gate release.
- Added better lock timestamp management (`_load_url_entry_lock_since`).

### F) Preemptive recovery under pressure

- Added `_maybe_preemptive_pressure_recovery(context)`.
- Triggered from:
  - `load_url` high-pressure path
  - queued URL high-pressure path
  - `on_page_load_started` elevated pressure path
- Includes short cooldown to avoid recovery thrash.

### G) Pressure-safe mode (skip non-critical work)

When USER pressure is elevated:
- Skip progress100 deferred UI work (`_progress100_deferred_work_step`).
- Skip on-loaded deferred work (`_on_loaded_deferred_work_step`).
- Skip fan refresh scheduling / deferred fan updates.
- Force-clear fan loading indicator if fan work is skipped.
- Skip autoplay paths:
  - `force_hide_overlay`
  - `auto_play_first_track`
  - `_auto_play_first_track_deferred_impl`

## Current Status (End of Session)

- Significant improvement vs earlier hard-fail behavior.
- In later runs, pressure was intercepted around ~4.9k USER objects with preemptive recovery (instead of always reaching 10k first).
- However, at least one `registerTimer` warning can still occur after pressure spikes.
- Crash/instability still possible under aggressive stress conditions.

## Known Remaining Risks

1. **In-flight work can still race recovery**
   - Even with queue throttling, active load/deferred callbacks may execute before full pressure relief.

2. **Monitor change / DPI transitions**
   - Potentially increase native window object churn.
   - No explicit screen-change cooldown is implemented yet.

3. **Some fan/autoplay/listen-limit paths still active in borderline pressure windows**
   - More aggressive temporary suppression may still be required.

## Recommended Next Steps (Priority Order)

1. Add explicit **screen-change cooldown** (multi-monitor hardening)
   - Hook window screen/DPI change events.
   - For 1-2s after change: skip/suppress non-critical UI + fan/autoplay/listen-limit work.
   - Log as `screen_change_cooldown`.

2. Add a stricter **safe mode state** while elevated pressure persists
   - Single central guard (`_is_pressure_safe_mode_active`) controlling:
     - autoplay
     - fan refresh/get_state fallback
     - tracklist rebuild
     - popup/listen-limit logic
   - Exit safe mode only after N consecutive low-pressure checks.

3. Add explicit **in-flight cancellation markers** per load id
   - Ensure stale callbacks return immediately if recovery/load-id changed.
   - Prioritize this around fan deferred run and overlay fallback paths.

4. Add user-visible feedback during heavy throttling
   - Optional status text: "Cooling down..." to prevent perceived no-op clicks.

5. Optional developer toggle (requested by user)
   - Setting: "Show underlying WebView (debug)" live toggle without URL reload.
   - Useful to inspect actual WebEngine page state when Qt-painted UI and page state diverge.

## Representative Log Signatures To Watch

Healthy pressure interception:
- `Navigation throttled: high USER object pressure (...)`
- `Preemptive recovery: elevated USER objects (context=...)`
- `Recovered from timer/handle exhaustion: ...`

Queue behavior:
- `[NavQueue] queued reason=...`
- `[NavQueue] waiting on fan gate age=...`
- `[NavQueue] global rate-limit wait ...`

Failure warning:
- `QEventDispatcherWin32::registerTimer: Failed to create a timer ...`

## Notes for Next Agent

- Do not assume generic handle count is the main limit; USER object count is the deciding metric.
- Keep changes in `modules/player_window.py` focused on:
  - pressure detection
  - staged suppression of non-essential work
  - deterministic gate release behavior
- If adding new timers, use coalesced scheduling and avoid starting timers during hold/recovery windows.
