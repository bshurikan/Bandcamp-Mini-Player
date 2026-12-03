# Track-change toast suppression during autoplay

## Summary

Some Bandcamp album pages start playback on an **artist-selected default track** (not track 1). The player then runs **autoplay JavaScript** to resume the saved track for that URL or to play track 1 / first playable. The playback poller correctly sees two track changes in quick succession, which used to produce **two track-change notifications** in a row. This document describes how we suppress the **first** (spurious) notification while keeping the **final** one.

## Problem

1. The page loads and Bandcamp may highlight and play a default track (e.g. track 9 on some albums).
2. A moment later, `auto_play_first_track` runs and selects the intended track (e.g. saved track 3 or track 1).
3. Each visible track change triggers `_show_track_change_notification` in `modules/player_widgets.py`.

Users see: toast for the default track, then toast for the real track.

## Why startup looked fine but playlist navigation did not (first fix)

Suppression was initially armed only when `_auto_play_first_track_deferred_impl` ran (right before autoplay JS). That is **late enough** in some paths (e.g. early autoplay) but **too late** when:

- **`use_qt_widgets` is True**: `fade_in_page` hides the overlay and returns **without** running autoplay. Autoplay runs later from **`force_hide_overlay`** (often ~1–2 seconds later).
- During that gap, the poller already reports the artist default track and can fire the first notification **before** deferred autoplay arms suppression.

## Solution overview

### State on the main window (`PlayerWindow`)

| Attribute | Role |
|-----------|------|
| `_autoplay_notify_target_track` | When set (1-based index), notifications are suppressed while the reported current track differs from this target (within a time window). Cleared when the current track matches the target. |
| `_autoplay_notify_started_monotonic` | `time.monotonic()` when suppression was armed; used with a **12 second** window so we do not suppress forever if autoplay fails. |
| `_skip_track_change_notifications_remaining` | When autoplay target is unknown (“first playable” / `_auto_play_next_album` with `track_number=None`), consume **one** automatic notification, then allow the next. |
| `_pending_startup_playback_notification` | Startup only: show one toast when intended track settles after `autoplay_on_startup`. |
| `_pending_url_playback_notification` | Non-startup navigations: show one toast when autoplay settles on a new URL (added 2026-06-18). |
| `_playback_notification_previous_url` | Normalized URL before `setUrl`; used with pending flags so URL hops toast once after settle. |

Per navigation, these are reset in `load_url` (with other per-load flags). `_playback_notification_previous_url` is **captured** from the current webview URL immediately before reset, not cleared until a notification fires.

### Where suppression is armed

1. **Early arm (playlist / Qt path)** — `load_url` calls `_maybe_arm_autoplay_notify_suppression_for_url(url)` immediately after `setUrl` (skipped for `for_login`). The helper **mirrors the branch order** used by `force_hide_overlay` for autoplay: special shuffle/track flags → `_auto_play_next_album` (first playable) → startup + `autoplay_on_startup` → `resume_track_on_user_load` + `last_played_track_by_url` / track 1 → plain `autoplay` track 1. Non-startup arms also call `_arm_pending_url_playback_notification()`.

2. **Refresh when JS runs** — `_auto_play_first_track_deferred_impl` calls `_set_autoplay_notify_suppression_for_track(track_number)` so the timestamp and target stay aligned when autoplay actually executes (including retries).

### Where notifications are gated

In `BasePlayerWidget._show_track_change_notification` (`modules/player_widgets.py`), after the usual trigger-mode checks and **only when not a manual transport change** (`_manual_track_change`):

- If `_autoplay_notify_target_track` is set and `_current_track_number != target` and we are within **12 seconds** of `_autoplay_notify_started_monotonic`, **return** (no toast).
- When current track **equals** the target, clear `_autoplay_notify_target_track` and show the toast as normal.
- If `_skip_track_change_notifications_remaining > 0`, decrement it and **return** once (swallows the default-track toast for “first playable” autoplay).

Manual next/previous / explicit user track choice still use `_manual_track_change` and are **not** suppressed by this logic.

### Where suppression is cleared

So we do not hide legitimate toasts after skipped autoplay:

- `load_url` resets the three fields for each new navigation.
- `_reset_webview_reload_autoplay_state` clears via `_clear_autoplay_notify_suppression`.
- `_consume_idle_reclaim_skip_autoplay_and_schedule_pause` (idle reclaim: no autoplay).
- `force_hide_overlay` when autoplay is skipped due to **pressure safe mode**.
- `auto_play_first_track` and `_auto_play_first_track_deferred_impl` when pressure safe mode aborts autoplay after an earlier arm.

## Key files

| File | Responsibility |
|------|----------------|
| `modules/player_window.py` | `_clear_autoplay_notify_suppression`, `_set_autoplay_notify_suppression_for_track`, `_maybe_arm_autoplay_notify_suppression_for_url`, `_arm_pending_url_playback_notification`, `load_url` early arm, deferred impl refresh, clears on skip/failure paths |
| `modules/player_widgets.py` | `_show_track_change_notification` suppression gate; `_update_playback_state` change detection (`_pending_url_playback_notification`, `_playback_notification_previous_url`) |

Prefetch-enriched toast metadata (`enrich_notification_poll_result`) lives in `player_window.py` — see `docs/DATA_TRALBUM_PREFETCH.md`.

## Related settings / data

- **`track_notification_trigger`** — existing user setting (`both` / `auto-only` / `manual-only`); suppression only applies when a notification would otherwise be shown for automatic changes.
- **`resume_track_on_user_load`** and **`last_played_track_by_url`** — drive which track `_maybe_arm_autoplay_notify_suppression_for_url` predicts for normal playlist navigation.
- **`autoplay`**, **`autoplay_on_startup`** — affect whether we arm for track 1 or startup behavior.

## Maintenance notes

- If autoplay branch order in `force_hide_overlay` (or the fade-in `hide_overlay` path for non-Qt mode) changes, update **`_maybe_arm_autoplay_notify_suppression_for_url`** so prediction stays in sync; otherwise the wrong notification may be suppressed or a double toast may return.
- The **12 second** window is a heuristic; adjust if real devices show very slow autoplay after cold load.
- **2026-06-18:** Clearing widget track state on URL load removed `album_changed` detection. URL-hop toasts now rely on `_pending_url_playback_notification` and `_playback_notification_previous_url` — do not remove without replacing URL-change detection. Full handoff: `docs/DATA_TRALBUM_PREFETCH.md` § Session handoff.
