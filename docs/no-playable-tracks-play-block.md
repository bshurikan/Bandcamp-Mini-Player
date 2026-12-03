# No Playable Tracks: Play Button Block + Hidden Override

This document describes the safeguard for pre-order / not-yet-released pages where Bandcamp has no playable tracks.

**Detection logic** (when the dialog is shown, `/track/` vs `/album/` evidence, JS probe): see [`no-playable-tracks-detection.md`](no-playable-tracks-detection.md).

---

## Problem

When the app detects an album/track page with no playable audio, it shows:

- **"Nothing to Play Yet"** dialog
- Offers to load the next URL in playlist

Previously, if the user clicked **No**, pressing app-level Play could still trigger playback attempts (an app-only path not always available from Bandcamp's own page UI).

---

## Feature Behavior

### Trigger rule (intent-based)

Play blocking only activates when all of the following are true:

1. The **"Nothing to Play Yet"** dialog is shown.
2. User clicks **No** (declines to move to next playlist URL).
3. Hidden setting `disable_play_when_no_tracks_available` is enabled (default: `true`).

If user clicks **Yes**, normal flow continues to next album and play is not blocked.

### Scope

The block is **load-scoped** (current page/load only):

- Cleared on any new navigation (`load_url` reset path).
- Does not persist across page changes.

---

## Hidden Settings Override (for testing)

This feature is intentionally not exposed in app UI.

Use `settings.json`:

```json
"disable_play_when_no_tracks_available": false
```

- `true` (default): block play after dialog shown + user clicks No.
- `false`: disable this safeguard for testing/QA.

---

## Implementation Notes

### Main state + helpers

In `modules/player_window.py`:

- `_no_playable_tracks_play_blocked_this_load`  
  Load-scoped flag indicating whether play is currently blocked.
- `_is_no_playable_tracks_play_block_enabled()`  
  Reads hidden setting, default `true`.
- `_set_no_playable_tracks_play_blocked(blocked)`  
  Sets state and applies control enable/disable.
- `_apply_no_playable_tracks_play_block_ui()`  
  Disables/enables play buttons across player surfaces.

### Dialog integration

In `_show_no_playable_tracks_dialog(...)`:

- On **Reject / No**: sets play block if hidden setting is enabled.
- On **Accept / Yes**: explicitly clears play block.

### Playback guard points

Play attempts are guarded in:

- `_trigger_play_pause(...)`
- `_run_play_pause_js(...)`
- `auto_play_first_track(...)`

If blocked, playback attempt exits early.

### Reset points

`load_url(...)` resets both:

- `_no_playable_tracks_dialog_shown_this_load`
- `_no_playable_tracks_play_blocked_this_load`

This prevents stale blocking across navigations.

---

## Why this design

- Reduces false positives by requiring **actual dialog + user decision**.
- Matches expected UX: "No" means stay on page without allowing hidden play-path bypass.
- Keeps a testing escape hatch via `settings.json`.

