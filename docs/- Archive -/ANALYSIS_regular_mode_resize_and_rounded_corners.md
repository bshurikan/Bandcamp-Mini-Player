# Analysis: Regular Mode Not Resizing After Micro, and Rounded Corners Fix

## 1. Version comparison

### Working version (current `bandcamp_pl_gui.py`)
- **resizeEvent**: `is_programmatic` only checks `_micro_mode_resizing` and `_mini_mode_resizing` (no `_mini_mode_playlist_resizing`). No `apply_rounded_corners` on early returns.
- **_resize_mini_mode_for_playlist**: Sets `_mini_mode_playlist_resizing`, setMin/setMax/resize, clears flag with `QTimer.singleShot(50, ...)`. No `QTimer.singleShot(10/50, apply_rounded_corners)`.
- **Regular mode block**: No early resize. At the **end** of the block: `regular_mode_height = 650`, `setMinimumSize(260, 650)`, `setMaximumSize(260, 650)`, `resize(260, 650)`, `processEvents()`.

### Attempt version (`bandcamp_pl_gui - resize attempt but regular mode not resizing properly.py`)
- **resizeEvent**: `is_programmatic` includes `_mini_mode_playlist_resizing`. On early return (user restore or mini height enforce): `QTimer.singleShot(10, self.apply_rounded_corners)` when frameless.
- **_resize_mini_mode_for_playlist**: Same as working, plus `if self.frameless_mode: QTimer.singleShot(10, self.apply_rounded_corners); QTimer.singleShot(50, self.apply_rounded_corners)`.
- **Regular mode block**: At the **start**: `regular_mode_height = 650`, `setMaximumSize(260, 16777215)`, `processEvents()`, then `setMinimumSize(260, 650)`, `setMaximumSize(260, 650)`, `resize(260, 650)`, `processEvents()`. No duplicate resize at end.

---

## 2. Why regular mode might still not resize (hypotheses)

### A. Event ordering / re-entrancy
- When we call `resize(260, 650)` then `processEvents()`, the resize event is processed while we are still inside the regular-mode block.
- `resizeEvent` receives the **new** size per Qt docs (`event.size()` is the new size). So in theory we do not overwrite with the old size.
- If any other event or callback runs during `processEvents()` and triggers a second resize (e.g. layout, or a delayed micro-mode callback that runs before it checks `mini_mode_state`), that could still force the window back to a small height. Deferring the regular-mode resize so it runs **after** all other mode-switch and layout work reduces this risk.

### B. Pending micro-mode timers
- In micro mode we schedule: `ensure_micro_mode_layout` at 10/50/100/200 ms and `_mini_mode_playlist_resizing = False` at 50 ms.
- When switching to regular we set `mini_mode_state = 0` first; `ensure_micro_mode_layout` does `if self.mini_mode_state != 2: return`, so it should no-op. So pending timers alone are unlikely to revert the size, but they run in the same event loop; doing the regular-mode resize **later** (e.g. `QTimer.singleShot(0, ...)`) ensures our resize is the last one in the sequence.

### C. Layout / central widget fighting the resize
- In the attempt we resize at the **start**, before removing `regular_player_widget` from the layout and before other regular-mode setup. The central widget’s layout still has the micro layout (micro_player_widget, playlist_container, etc.).
- If the layout’s size hint or min/max is still tied to the old micro height, Qt might use that when applying the resize or in a subsequent layout pass and effectively keep or pull the window back to the small size. Doing the resize at the **end** (as in the working version) avoids that, because the layout has already been switched to regular mode.

### D. Constraint application order on the platform
- On some platforms, `setMaximumSize(260, 650)` might not be applied before the next `resize(260, 650)` call, so the window could still be clamped by the previous max (e.g. 400). Lifting the max and calling `processEvents()` was meant to fix that; if it still fails, doing the final resize in a deferred call (so Qt has fully applied the new min/max) is a reasonable next step.

---

## 3. Conclusion on cause

The most plausible explanations are:

1. **Layout timing**: Resizing at the **start** of the regular block (attempt) runs while the central widget still has the micro layout; a later layout pass may then “win” and set the window back to the micro height. The working version resizes at the **end**, after layout and widgets are in regular mode, so layout and window size agree.

2. **Event ordering**: A deferred regular-mode resize ensures our `resize(260, 650)` runs after all other resizes and layout updates from the mode switch, so nothing overwrites it.

So the fix for regular mode should:

- Either **keep the working order**: do the regular-mode resize at the **end** of the block (and only add a clear of the max height at the start so `resize(260, 650)` is not clamped),  
- Or **defer the resize**: e.g. `QTimer.singleShot(0, lambda: self._apply_regular_mode_size())` so it runs once the stack has unwound and layout has been updated.

---

## 4. Alternative approach: rounded corners without touching regular mode

Goal: get rounded bottom corners in mini/micro only, without changing any behavior when `mini_mode_state == 0`.

### 4.1 What we must keep (mini/micro only)

1. **`_mini_mode_playlist_resizing` in `is_programmatic`**  
   So programmatic resizes from `_resize_mini_mode_for_playlist` are not reverted by `resizeEvent`. This only affects the branch `if self.mini_mode_state == 2 or self.mini_mode_state == 1`, so regular mode is untouched.

2. **`apply_rounded_corners` after programmatic resize in mini/micro**  
   In `_resize_mini_mode_for_playlist`, after setting the window size and clearing the flag, call:
   - `if self.frameless_mode: QTimer.singleShot(10, self.apply_rounded_corners); QTimer.singleShot(50, self.apply_rounded_corners)`  
   So the mask is updated when the mini/micro window is resized. No regular-mode code path is involved.

3. **`apply_rounded_corners` on early returns in `resizeEvent` only when in mini/micro**  
   When we restore size (user tried to resize) or enforce mini height and then `return`, schedule:
   - `if self.frameless_mode: QTimer.singleShot(10, self.apply_rounded_corners)`  
   Those returns are only taken when `mini_mode_state in (1, 2)`, so again regular mode is untouched.

### 4.2 What we must not do

- Do **not** move the regular-mode resize to the start of the block; keep it at the **end** (as in the working version), or use a deferred call.
- Do **not** add any logic in `resizeEvent` that runs when `mini_mode_state == 0` (e.g. no special handling or extra `apply_rounded_corners` for regular mode unless it’s the existing one at the end of `resizeEvent`).

### 4.3 Optional: safer regular-mode resize

If we want to be extra safe when switching from micro to regular:

1. At the **start** of the regular block, only clear the max height so a later resize is not clamped:
   - `self.setMaximumSize(WINDOW_DEFAULT_WIDTH, 16777215)`
   - `QApplication.processEvents()`
2. Do **not** resize here; do all layout and widget setup as in the working version.
3. At the **end** of the block, set size exactly as now:
   - `regular_mode_height = 650`
   - `setMinimumSize(WINDOW_DEFAULT_WIDTH, regular_mode_height)`
   - `setMaximumSize(WINDOW_DEFAULT_WIDTH, regular_mode_height)`
   - `resize(WINDOW_DEFAULT_WIDTH, regular_mode_height)`
   - `processEvents()`

Optionally, also do a **deferred** resize so it wins over any late layout/events:

- `QTimer.singleShot(0, lambda: self._apply_regular_mode_window_size())`
- Implement `_apply_regular_mode_window_size()` to check `self.mini_mode_state == 0` and then set min/max and `resize(260, 650)` (and e.g. `_ensure_window_on_screen()`).

---

## 5. Recommended next steps

1. **Re-apply only the rounded-corner changes** in the current (working) `bandcamp_pl_gui.py`:
   - Add `_mini_mode_playlist_resizing` to `is_programmatic` in `resizeEvent`.
   - In `_resize_mini_mode_for_playlist`, add the two `QTimer.singleShot(10/50, self.apply_rounded_corners)` when `self.frameless_mode`.
   - On the two early returns in `resizeEvent` (user restore and mini height enforce), add `if self.frameless_mode: QTimer.singleShot(10, self.apply_rounded_corners)`.
   - Do **not** change the regular-mode block: no early resize, no moving setMin/setMax/resize to the start.

2. **If regular mode ever misbehaves again** (e.g. after adding the above):
   - Add only the “clear max at start” for regular mode: at the start of the regular block, `setMaximumSize(WINDOW_DEFAULT_WIDTH, 16777215)` and `processEvents()`, and leave the actual resize at the end as it is now.
   - If needed, add a deferred regular-mode resize (`QTimer.singleShot(0, _apply_regular_mode_window_size)`) so the final size is applied after all other updates.

This keeps mini/micro rounded corners while preserving the working regular-mode resize behavior.
