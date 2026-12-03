# Why Micro → Regular Mode Broke After the Rounded-Corner Fix

## Causal chain

**Before the rounded-corner fix**

- `is_programmatic` did **not** include `_mini_mode_playlist_resizing`.
- When `_resize_mini_mode_for_playlist` ran in micro mode, it called:
  - `setMinimumSize(260, total_height)`
  - `setMaximumSize(260, total_height)`  ← **micro height, e.g. 400**
  - `resize(260, total_height)`
- That triggered `resizeEvent`. `is_programmatic` was False (no `_mini_mode_playlist_resizing`), so the handler **reverted** the resize: `setGeometry(current_size)` and `return`.
- So the **resize** was undone, but `setMinimumSize` / `setMaximumSize` had already been called. Depending on timing and Qt behavior, the window could end up not actually applying the micro height, or the max could still be in effect. In practice the micro→regular transition still worked for you, so the effective max when leaving micro was not clamping 650.

**After the rounded-corner fix**

- We added `_mini_mode_playlist_resizing` to `is_programmatic`.
- When `_resize_mini_mode_for_playlist` runs, `resizeEvent` now treats it as programmatic and **does not** revert.
- So the micro resize **takes effect**: window goes to 260×400 (or whatever micro height), and **`setMaximumSize(260, 400)` stays in force**.
- When you switch to regular mode we call `resize(260, 650)` (and Option A/B), but the window’s **maximum height is still 400** from micro mode.
- Qt clamps the requested height to the current max, so the window stays at 400. **Micro → regular “breaks”** because the micro max was never cleared before asking for 650.

So: **the rounded-corner fix is what allows the micro resize to apply; that same change leaves `setMaximumSize(260, small_height)` in place when we switch to regular, which then blocks the regular-mode resize to 650.**

## What we need

- **Keep** the rounded-corner fix (so mini/micro resizes and corners work).
- **When switching to regular mode**, ensure we **clear the micro max height** and then **resize to 650** in a way that actually wins (e.g. clear max, then do the resize in a deferred step so it runs after any pending micro-mode logic).

Option A (clear max at start + resize at end) and Option B (deferred `_apply_regular_mode_window_size` at 0 ms) didn’t fix it; next step is to try a **short delay** (e.g. 50 ms) on the deferred regular-mode resize so it runs after all micro-mode timers (10 ms, 50 ms, etc.) and reliably applies 650.
