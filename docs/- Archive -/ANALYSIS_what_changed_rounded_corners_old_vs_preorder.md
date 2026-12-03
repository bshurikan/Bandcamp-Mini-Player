# Analysis: What Changed Between “Album Selection Blue to Grey” and “Fixed Preorder” That Affected Rounded Corners?

## Summary

**The `resizeEvent` and `apply_rounded_corners` logic are the same in both versions.** There is no difference in that code between the older file and the Fixed Preorder file. So nothing “changed” in that logic to make rounded corners disappear; the same limitation was already there.

The limitation is: **`is_programmatic` does not include `_mini_mode_playlist_resizing` in either version.** So when the window is resized by `_resize_mini_mode_for_playlist` (the main path for mini/micro sizing in the Qt flow), `resizeEvent` treats it as a user resize, restores the old size, and returns early. That means **`apply_rounded_corners` is never called** for those resizes, so the mask is never updated for the actual mini/micro size.

So the “fix” we added (including `_mini_mode_playlist_resizing` in `is_programmatic` and calling `apply_rounded_corners` on early returns and from `_resize_mini_mode_for_playlist`) is addressing a bug that existed in both versions, not reverting a change.

---

## 1. Comparison: `resizeEvent` (PlayerWindow)

### Old: `bandcamp_pl_gui - ablum selection changed from blue to grey.py` (lines 30295–30412)

- `is_programmatic` = `_micro_mode_resizing` or `_mini_mode_resizing` (no `_mini_mode_playlist_resizing`).
- If not programmatic: restore size with `setGeometry`, `event.ignore()`, `return` (no `apply_rounded_corners` before return).
- Mini height enforcement: if mismatch, `setGeometry(260, expected_height)`, `return` (no `apply_rounded_corners` before return).
- At the end: `if self.frameless_mode: QTimer.singleShot(10, self.apply_rounded_corners)`.

### Fixed Preorder: `bandcamp_pl_gui - Fixed Preorder albums text displaying incorrectly.py` (lines 40210–40335)

- Same: `is_programmatic` = `_micro_mode_resizing` or `_mini_mode_resizing` (no `_mini_mode_playlist_resizing`).
- Same: restore size and return without calling `apply_rounded_corners`.
- Same: mini height enforce then `return` without calling `apply_rounded_corners`.
- Same: at the end `if self.frameless_mode: QTimer.singleShot(10, self.apply_rounded_corners)`.

So the two `resizeEvent` implementations are the same for rounded corners and programmatic-resize handling.

---

## 2. Comparison: `apply_rounded_corners`

Both versions use the same implementation:

- Use `self.size()` and a 10px radius.
- Build `QPainterPath` → `toFillPolygon()` → `QRegion` → `setMask(rounded_region)`.

No change here.

---

## 3. Comparison: `_resize_mini_mode_for_playlist`

- Both set `_mini_mode_playlist_resizing = True`, then `setMinimumSize` / `setMaximumSize` / `resize`, then clear the flag with `QTimer.singleShot(50, ...)`.
- Neither version calls `apply_rounded_corners` after that resize.

So again, no difference that would explain rounded corners “disappearing” only in the newer version.

---

## 4. Why the mask doesn’t get updated in mini/micro (in both versions)

When using the Qt path (e.g. toggle mini/micro → `apply_mini_mode` → `_apply_mini_mode_qt_widgets`):

1. Entering micro does **not** set `_micro_mode_resizing` in that path; that flag is only set in other places (e.g. `close_playlist` when resizing in micro).
2. So when `_resize_mini_mode_for_playlist` runs (e.g. at 10 / 50 / 100 / 200 ms) and calls `resize()`, `resizeEvent` runs with:
   - `_mini_mode_playlist_resizing` = True (but not used in `is_programmatic`),
   - `_micro_mode_resizing` and `_mini_mode_resizing` = False in this path.
3. So `is_programmatic` is False → code restores the previous size and returns **before** the final `apply_rounded_corners`.
4. So the mask is never updated for the size that `_resize_mini_mode_for_playlist` set.

So in **both** the old and Fixed Preorder versions, the rounded-corner mask is not updated when the mini/micro size is applied via `_resize_mini_mode_for_playlist`. The behavior is the same; there’s no new “change” in this logic between the two files.

---

## 5. What could explain “rounded corners worked in the old version”?

If the old version seemed to have correct rounded corners in mini/micro, possible explanations:

1. **Different code path**  
   Maybe the path that was used earlier set `_mini_mode_resizing` / `_micro_mode_resizing` so that the resize was treated as programmatic and the code reached `apply_rounded_corners` at the end of `resizeEvent`.

2. **Lucky timing**  
   Sometimes a resize that *does* go through (e.g. from another code path) might update the mask to a size that looked acceptable, even though `_resize_mini_mode_for_playlist` resizes were being reverted.

3. **Usage difference**  
   Different use (e.g. toggling playlist less, or not using micro) might have avoided the “revert + no apply_rounded_corners” path.

4. **No behavioral change in this code**  
   Since the logic is identical, “rounded corners disappeared” might be due to environment, OS/theme, or other changes, not a diff between these two file versions.

---

## 6. Conclusion

- **Nothing changed** between the two versions in:
  - `resizeEvent` (including `is_programmatic` and when `apply_rounded_corners` is called),
  - `apply_rounded_corners`,
  - `_resize_mini_mode_for_playlist` (and that it doesn’t call `apply_rounded_corners`).

- The **same bug** exists in both: `_mini_mode_playlist_resizing` is not part of `is_programmatic`, so resizes from `_resize_mini_mode_for_playlist` are reverted and the mask is never updated.

- The fix we added (treat `_mini_mode_playlist_resizing` as programmatic and call `apply_rounded_corners` on early returns and from `_resize_mini_mode_for_playlist`) is the right fix for rounded corners in mini/micro and was needed in both versions. The regression you saw (regular mode height not restoring after micro) is a separate issue in the regular-mode resize path, not caused by reverting a “rounded corners” change between these two files.
