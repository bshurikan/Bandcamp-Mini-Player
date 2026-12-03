# Bandcamp Player Stabilization Summary (Windows Timer Exhaustion)

## Purpose
Stabilize the Windows build of the Bandcamp Player against Win32 “handle exhaustion” failures (commonly seen as `QEventDispatcherWin32::registerTimer: Failed to create a timer (The current process has used all of its system allowance of handles for Window Manager objects.)`).

This document consolidates what we changed and why, plus the current state of testing based on the logs you shared.

## Root Cause Pattern We’re Targeting
Across both rapid URL switching and certain startup paths, the failures correlate with **timer churn**:
- many short-lived `QTimer.singleShot(...)` registrations
- repeated deferred callbacks during load/overlay recovery sequences
- cases where Qt default behavior (native tooltip/help processing) may create additional platform windows/effects when internal data is temporarily missing

The general mitigation strategy is:
- **order work with explicit “commit markers”** so low-priority UI/fan refresh never contends with playback-critical work
- **bound retries** so ordering does not cause starvation
- **coalesce timers** so repeated calls reuse a single `QTimer` instance
- **gate staged callbacks by `load_id`** so stale load work is abandoned

## Staged Pipeline (Core Stability Mechanism)
### Key Principle: “Playback Commit is Primary; Fan/UI Waits”
We adopted the rule:
- **M4 (playback commit)** must happen before
- **M5 (fan/UI commit)** runs

This avoids sensitive state churn during critical playback initialization.

### Load-Scoped Safety: `load_id` Gating
Any staged callback scheduled for a load now checks whether it still matches the active `load_id`. If a newer load started, it abandons the staged commit.

### Implementation Hook: `_schedule_fan_commit_after_playback(...)`
The helper coordinates M5 staging:
- schedules a short delayed callback
- checks `_autoplay_done_for_this_load` (playback commit marker)
- retries a small number of times (bounded)
- abandons/advances as needed based on `load_id` and whether autoplay is enabled

## Fan/UI Staging Fixes We Applied
1. **Main URL-load fan refresh path**
   - Fan/UI refresh is scheduled from the overlay hide/fade completion path, but *after playback commit* via `_schedule_fan_commit_after_playback(delay_ms=350)`.

2. **Login-restore fan refresh path (your explicit request)**
   - Updated `_do_fan_refresh_after_login_restore()` so it no longer queries fan state immediately.
   - Instead, it schedules fan refresh through the same M4→M5 staged helper.
   - Result: restored URL fan refresh can’t run against “/login” or redirect transient pages and also can’t contend with playback initialization.

## Timer Handle Exhaustion Mitigation (Coalescing & Churn Reduction)
### Shared Helper: `_schedule_coalesced_single_shot(...)`
We introduced/reused a pattern:
- reuse one `QTimer` per purpose (stop/start)
- avoid creating a new singleShot timer for each call

### Specific churn hot-spots fixed along the way
1. **Playback deferral**
   - Previously: `auto_play_first_track()` did `QTimer.singleShot(0, ...)` each time.
   - Fix: replaced with a **coalesced deferred tick** and **load-id gating** so rapid album changes can’t queue infinite pending singleShots.

2. **Theme apply defer**
   - Previously: `_apply_theme_styles()` used `QTimer.singleShot(0, ...)` whenever theme palette updated (which can happen frequently).
   - Fix: coalesced the deferred call so rapid palette changes don’t stack queued `singleShot(0)` timers.

3. **Startup overlay minimum overlay gate**
   - Previously: `fade_in_page()` startup guard rescheduled itself using `QTimer.singleShot(...)`.
   - Fix: replaced with a coalesced, load-id gated defer timer to prevent repeated reschedule stacking during startup timing races.

4. **Overlay failsafe deferred webview cleanup**
   - In the Qt-only overlay failsafe path we replaced `QTimer.singleShot(0, ...)` with a coalesced timer.
   - Goal: keep failsafe recovery from contributing to timer churn.

## Auth Persistence / Recovery Enhancements (Stability Adjacent)
Changes you previously requested and that feed the staged pipeline:
- “force auth restore on startup” mode (with an advanced UI toggle)
- improved startup auth smoothing / grace behavior
- `_maybe_restore_auth_into_storage(force=...)` so startup can reapply auth if needed

These reduce “logged-in state flips” that can otherwise trigger extra navigation/reloads and cause more deferred work.

## Settings Persistence Hardening (Timer-Churn Adjacent)
We also tightened `~settings.json` persistence because you observed deleting `settings.json` and backups improved stability:
- increased debounce delay for settings saves
- avoid creating backups on debounced saves (only on immediate saves)
- cap per-URL history size for `last_played_track_by_url` (LRU cap)
- filter transient URLs from being recorded as “resume candidates”
- normalize URLs consistently for keys

## Tracklist Tooltip / HelpEvent Handle Pressure Fix
During your startup failure, the logs included:
- `[TRACKLIST TOOLTIP] helpEvent called ... track_data = None`
- the delegate fell back to `super().helpEvent(...)`

Qt’s default tooltip/help behavior can create additional native windows/effects when data is missing.

Fix:
- Updated `TracklistDelegate.helpEvent()` in `modules/widgets.py` to suppress the `super()` fallback for `QEvent.ToolTip` when we don’t have our own tooltip content to show.
- Intent: prevent tooltip churn from contributing to Win32 handle exhaustion during startup timing windows.

## Testing Status (Based on Logs Shared)
### 1) Rapid URL switching test
Previously you saw timer exhaustion build up with rapid next/prev switching.
- After staged M4→M5 + additional coalescing changes, your app was “running nicely now”.

### 2) Startup test (still intermittent)
You later observed:
- startup hitting handle exhaustion shortly after launch
- deleting `settings.json` and backups allowed you to pass this time

This suggests at least one remaining contributor likely involves:
- startup settings values (size, contents, or corruption triggering extra work)
- startup overlay/failsafe ordering interactions
- possibly tooltip/help processing during early UI availability gaps

### 3) A relevant clue in the newest startup log
Even without rapid switching, the `Recovered from timer/handle exhaustion` message appears early (~8–12s).
In the subsequent run, additional warnings like:
- `WindowCreationData::create: CreateWindowEx failed ...`
- `Failed to create platform window for QWidgetWindow( ... QRollEffectClassWindow)`
suggest Qt platform effects/windows are being created when handle budget is already near exhausted.

## Recommendations for Next Round
1. Continue treating the overlay/failsafe and tooltip/help paths as part of the “critical ordering” surface area.
2. Keep improving staging coverage for *recovery-triggered UI work* (anything scheduled during “overlay hidden/failsafe recovery”).
3. Investigate settings-driven variance:
   - your “delete settings/backups fixes it” result is a strong signal that settings state can change the execution path enough to trigger more churn.

## Quick Reference: Key Files Touched
- `modules/player_window.py`
  - `_schedule_fan_commit_after_playback` (M4→M5 orchestration)
  - `_do_fan_refresh_after_login_restore` (login restore now uses M4→M5)
  - coalesced autoplay/theme startup overlay/failsafe defers
  - load-id gating for staged callbacks
- `modules/widgets.py`
  - `TracklistDelegate.helpEvent()` tooltip fallback suppression to avoid Qt default help behavior when `track_data` is missing

