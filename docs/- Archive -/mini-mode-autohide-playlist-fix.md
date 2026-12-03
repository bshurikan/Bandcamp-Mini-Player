# Mini mode: autohide player + playlist layout fix

This document describes the **mini mode** bug where the autohidden player strip and floating chrome (cover / settings) behaved incorrectly after **playlist expand/collapse** or rapid layout changes, and how it was fixed (2026).

## Symptoms

1. **Wrong hide / reveal** — After toggling the playlist, the first hover on the player area sometimes **hid** the bar instead of showing it; a second hover was needed to show it again.

2. **Floating chrome** — In some builds, the artist image and settings buttons also stacked or hid incorrectly until the cursor moved again (later fixed separately via deferred geometry flush).

3. **False “hover” after playlist toggle** — After tightening focus/timer logic, expanding or minimizing the playlist caused the player bar to **flash visible** briefly even when the pointer was **not** on the autohide hotspot.

4. **Logs** — Debug lines tagged `[MINI_CHROME]` often showed `cursor_over=False` while the global cursor sat a few pixels **below** the strict hotzone rect, or `hz_g` stable while the user still felt “on” the strip (hit-test vs perception).

## Root causes (summary)

### A. Stale hotzone vs cursor hit-test

`_update_mini_mode_layout` (and playlist toggle paths) sometimes tested `_is_cursor_over_player_area()` **before** the autohide hotzone geometry was updated for the new window height after playlist resize. That produced **false “cursor away”** results and hid the bar while the user was still aiming at the strip.

**Mitigation:** Call `_update_autohide_hotzone_position()` immediately before any cursor hit-test in those code paths, and add deferred flushes (`_flush_mini_autohide_geometry_and_chrome` at 0 / 55 / 120 ms) after playlist layout so `mapToGlobal` and floating chrome catch up.

### B. Autohide sync ran before playlist geometry settled

Autohide show/hide ran **inside** `_update_mini_mode_layout` **before** `_update_playlist_position_in_mini_mode()`, which runs `QApplication.processEvents()`. Hit-tests could disagree with the layout the user actually saw.

**Mitigation:** Introduced **`_sync_mini_mode_autohide_after_playlist_layout()`**, invoked **after** playlist positioning, containing the autohide decision, blur updates, and `[MINI_CHROME]` debug logging.

### C. `_hide_player_section` vs focus after playlist click

`_hide_player_section` only skipped hiding when the cursor was over the player area **and** keyboard focus was still **inside** the player section. After clicking the playlist (minimize/expand), focus often stayed on the **playlist**. The autohide timer could still fire and **hide** the bar even though the mouse was over the strip/hotzone — matching “first hover hides, second shows.”

**Mitigation:** If the pointer is over the player/hotzone area, **do not hide** from timer/layout **unless** `_autohide_keyboard_navigation` is active (Tab-from-cog flow), where focus may leave the bar while the mouse stays put and hiding is still desired.

### D. Mini hit-test fudge vs “force show”

`_is_cursor_over_player_area()` gained a small **bottom extension** of the hotzone in mini mode (~28px) so pointers slightly below the strict rect still count as “over” for **spurious Leave** handling.

That same **fuzzy** test was used with **`_cancel_autohide_timer()`**, which always calls **`_show_player_section()`**. Clicks on the playlist header/minimize sat inside the fudge region → **spurious brief show** on every expand/collapse.

**Mitigation:**

- Added **`mini_bottom_fudge`** (default `True`) to `_is_cursor_over_player_area(*, mini_bottom_fudge=True)`.
- **Strict** test (`mini_bottom_fudge=False`) drives any path that **reveals** the bar from layout or deferred flush (`_cancel_autohide_timer`).
- **Fuzzy** test remains default for Leave handling, `_hide_player_section` guards, and debug “cursor over” semantics.
- Added **`_stop_autohide_timer_only()`** — stops the pending hide timer **without** showing the bar — for **fuzzy-only** overlap during playlist sync (pointer in fudge but not on strict strip).

### E. Playlist sidebar toggle (`playlist.py`)

The same “cancel timer = show” pattern existed on mini-mode playlist sidebar toggle. It was aligned with the strict/fuzzy split above.

## Key files and symbols

| Area | File | Notes |
|------|------|--------|
| Mini layout order, sync helper, geometry flush | `modules/player_window.py` | `_update_mini_mode_layout`, `_sync_mini_mode_autohide_after_playlist_layout`, `_flush_mini_autohide_geometry_and_chrome`, `_schedule_mini_autohide_geometry_flush`, `_debug_log_mini_floating_chrome_state` |
| Hit-test, hide/show, timer | `modules/player_widgets.py` | `_is_cursor_over_player_area`, `_hide_player_section`, `_stop_autohide_timer_only`, `_cancel_autohide_timer`, `eventFilter` (Enter/Leave on hotzone / player section) |
| Sidebar toggle + cursor | `modules/playlist.py` | Mini-mode branch around `_update_autohide_hotzone_position` / `_is_cursor_over_player_area` |

## Design rules (for future changes)

1. **Anything that calls `_cancel_autohide_timer()`** can flash the bar — only use it when the user is **strictly** over the strip/hotzone, not when relying on the mini fudge band.

2. **Use `_stop_autohide_timer_only()`** when you only need to cancel a pending hide (e.g. fuzzy overlap after layout) without revealing the bar.

3. **Keep hotzone + hit-test order:** update hotzone position, then run playlist/layout settles if needed, then hit-test, then show/hide.

4. **`[MINI_CHROME]`** logs are optional DEBUG aids; they use fuzzy `cursor_over` where appropriate to match generous hover tolerance in logs.

## Verification

Re-test mini mode with autohide on:

- Rapid playlist expand/collapse while the pointer stays on the playlist (not the strip) — **no** player flash.
- Collapse/expand then hover the real strip — bar shows reliably without requiring a second hover.
- Hover near the bottom edge of the strip (within the fudge) — Leave/spurious hide behavior remains tolerable without breaking playlist clicks.
