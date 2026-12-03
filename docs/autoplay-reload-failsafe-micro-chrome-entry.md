# Autoplay reload failsafe and Micro floating-chrome entry

This note describes two related improvements in `modules/player_window.py`: recovery when autoplay never starts after a navigation, and a short UX cue when entering Micro mode.

---

## 1. Autoplay: retry + same-URL reload failsafe

### Problem

Occasionally the page reports a successful load and the UI updates, but HTML5 playback does not start until the user manually reloads the same URL (Chromium / Bandcamp edge cases). The app already retried `auto_play_first_track` once after a delay; that was not always enough.

### Behavior (end-to-end)

1. **Autoplay** runs (existing pipeline: `_run_autoplay_then_schedule_retry` / `_run_autoplay_with_late_recovery_delay`).
2. After **2.5 s**, `_maybe_retry_autoplay` runs a **JavaScript probe** (`_get_autoplay_probe_js`). If nothing is playing, it runs **`auto_play_first_track` once more** and schedules a follow-up.
3. After **3.5 s** more, `_clear_autoplay_spinner_if_still_not_playing` runs the probe again:
   - If **playing** or **had_playback** → clear the autoplay-pending spinner; clear `_autoplay_reload_failsafe_used_for_url`.
   - If **no playable album / track** → show the existing themed dialogs; clear spinner.
   - Otherwise → **one** recovery navigation: reload the **current** Bandcamp URL via **`load_url(..., from_autoplay_stuck_reload=True)`**, using the same overlay-suppression pattern as other failsafe reloads (`_suppress_loading_overlay_for_failsafe_retry`, `_is_failsafe_retry_load`, `_late_recovery_this_load`).
4. If the probe still shows no playback **after** that reload for the **same normalized URL**, the code **does not** reload again (avoids infinite loops). It logs and clears the spinner.

### URL normalization and state

- **`_normalized_bandcamp_url_for_autoplay_failsafe`** strips query/fragment and normalizes scheme (aligned with `load_url` cooldown logic) so `?entry_type=…` and the canonical path match the same “album identity.”
- **`_autoplay_reload_failsafe_used_for_url`** stores that normalized string after arming the reload. It is cleared on successful playback and on normal navigations. It is **not** cleared when `load_url(..., from_autoplay_stuck_reload=True)` runs, so the second stuck pass after a failsafe reload does not trigger another automatic reload.

### `load_url(..., from_autoplay_stuck_reload=True)`

Same-URL reloads would otherwise hit cooldowns, global nav rate limits, timer-exhaustion queuing, USER-object pressure gating, or “wait for fan account” queuing. The new flag bypasses those blocks so recovery can run immediately, similar in spirit to `from_login_restore`.

### Scope

Logic lives on **`PlayerWindow`** and applies to any mode that uses the main **`QWebEngineView`** (regular, mini, micro, nano). **No** nano-specific toast was added.

### Key symbols

| Piece | Role |
|--------|------|
| `_reload_webview_for_autoplay_stuck` | Performs the failsafe `load_url` with flags above. |
| `_clear_autoplay_spinner_if_still_not_playing` | Post–retry probe; triggers reload or clears spinner. |
| `_maybe_retry_autoplay` | Existing single autoplay retry; schedules `_autoplay_stuck_clear_timer` (3.5 s). |
| `_reset_webview_reload_autoplay_state` | Also clears `_autoplay_reload_failsafe_used_for_url` when `reload()` bypasses `load_url`. |

---

## 2. Micro mode: floating chrome “entry hold” then tuck

### Problem

In Micro mode, the image viewer, cover/artist toggle, and settings cog **tuck** under the title bar when idle and **ease** to the full row on hover/focus. Switching into Micro could make those controls appear already tucked, so it was less obvious they still existed.

### Behavior

**`apply_mini_mode()`** arms **`_micro_floating_entry_hold_until_mono`** as soon as the mode **transitions into** Micro (`_cur_mode == 2` and `_prev_mode != 2`), **before** **`_apply_micro_mode_nav_button_opacity()`**. That prevents the first layout pass from using tucked Y (opacity refresh used to run first and caused a tucked → full → tucked flash).

Then **`QTimer.singleShot(0, self._run_micro_mode_entry_floating_chrome_tuck)`** (micro branch of `_apply_mini_mode_qt_widgets`) runs:

1. **`_run_micro_mode_entry_floating_chrome_tuck`** only sets the hold deadline if it was not already armed; it computes **`remain_ms`** until that deadline so the tuck animation is not delayed past the intended window when `apply_mini_mode` ran a few ms earlier.
2. It calls **`_refresh_micro_floating_chrome_positions(animated=False)`** so buttons paint in the **full (active) row** immediately (idempotent if opacity already laid them out).
3. While `time.monotonic() < hold_deadline`, **`_micro_floating_chrome_btn_wants_active_row_y`** returns **`True`** for all three buttons (unless not in Micro), so row Y stays **active**.
4. After the scheduled delay (**`remain_ms`**, aligned with the hold deadline), the hold deadline is cleared and **`_refresh_micro_floating_chrome_positions(animated=True)`** runs so the existing **tuck animation** (`MICRO_FLOATING_CHROME_TUCK_ANIM_MS`, `InOutCubic`) moves them to the idle tucked row.

The post-hold step is scheduled with **`_schedule_coalesced_single_shot("_micro_entry_floating_chrome_tuck_timer", …)`** (reused `QTimer`, stop/restart) rather than a raw `QTimer.singleShot`, consistent with the project’s timer-handle discipline (`docs/TIMER_BUDGET.md`, `docs/rapid-url-switch-timer-handles.md`).

### Tuning

Adjust **`MICRO_FLOATING_CHROME_ENTRY_HOLD_MS`** (module-level constant near other Micro chrome constants) to change how long the full row stays visible before tucking.

### Affected controls

- Image viewer button  
- Cover / artist photo source button  
- Floating settings (cog) button  

---

## Related docs

- Loading overlay / `loadFinished` failsafes: `docs/startup-load-reliability.md`, `docs/loading-overlay-flash-fix.md`  
- Timer / handle pressure: `docs/rapid-url-switch-timer-handles.md`, `docs/TIMER_BUDGET.md`  
