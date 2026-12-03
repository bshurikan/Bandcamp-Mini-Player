# Playlist Sidebar: Detach/Reattach + Floating Player Sync

This document captures the current behavior and rationale for:

1. Restoring the attached playlist sidebar when a detached playlist window is closed.
2. Keeping the regular-mode floating player section visually seamless while resizing the playlist sidebar.
3. Keeping a linked detached playlist window edge-aligned (no seam / no overlap) while dragging the main window.

---

## Goals

- Preserve user-configured attached playlist height across detach/reattach.
- Avoid stale geometry flashes during reattach (especially regular mode).
- Keep mini/micro behavior unchanged.
- Prevent visible seam between playlist top edge and floating player section while drag-resizing.
- Prevent linked detached playlist drift (seam or overlap) while/after dragging the main window.
- Keep timer usage cheap (coalesced or stepped where possible).

---

## Key Entry Points

- `modules/player_window.py`
  - `_detach_playlist()`
  - `_reattach_playlist()`
  - `_reattach_deferred_run_next()`
  - `_schedule_update_player_section_position(fast=False)`
  - `_update_player_section_position()`
  - `_sync_player_section_during_playlist_drag(new_playlist_height, drag_direction=None)`
  - `title_bar_mouse_move(event)` (linked detached push-first guard)
  - `_handle_main_window_movement_for_linking(event)` (throttled linked follow + immediate away-from-side push)
  - `_realign_linked_detached_playlist_after_drag()` (post-drag edge/no-overlap correction)
- `modules/playlist.py`
  - `PlaylistSidebar._toggle_minimize_state()`
  - `PlaylistSidebar.close_playlist()`

---

## Detached -> Reattached Restore Flow (Regular Mode)

### Height source and restore strategy

On reattach, regular mode computes a preferred attached height from persisted settings:

1. `playlist_attached_height`
2. `playlist_height_regular`
3. `playlist_height`
4. fallback `PLAYLIST_DEFAULT_HEIGHT`

Values are coercively parsed and clamped (`PLAYLIST_MIN_HEIGHT..PLAYLIST_MAX_HEIGHT`) to avoid silent type failures.

### Visual trim and logical height preservation

- Regular mode can apply a visual trim (`_reattach_regular_visual_trim_px`; currently `0`).
- The widget height may be visually adjusted while persisted "logical" height remains stable.
- Compensation is tracked in `_reattach_sidebar_height_compensation_px` and added back when snapshotting/saving.

### Deferred reveal to avoid flash

Regular mode can defer sidebar reveal until the target applied height is set:

- hide during early reparent/layout settle
- apply target height
- reveal in deferred chain (`reveal_regular_mode_sidebar_after_settle`)
- finalize after reveal

This avoids "show tall then shrink" first paint artifacts.

### Deferred chain

Reattach uses a stepped single timer (`_reattach_deferred_timer`) with mode-specific steps:

- regular: button sync -> settle passes -> reveal -> finalize
- mini: debounced mini resize + finalize
- micro: repeated resize settles + finalize + tab order

At chain completion:

- `_reattach_layout_settling = False`
- player section update is scheduled (`fast=True` in regular mode)
- regular reattach height enforcement is re-applied once immediately and once later (250 ms) for late layout stabilization.

---

## Why Mini/Micro Felt Seamless Earlier

Mini/micro reattach logic is more deterministic:

- fixed-height patterns (`230` expanded, computed minimized height)
- repeated settle resizes
- no custom regular attached-height reconciliation path

Regular mode intentionally preserves user custom heights, so it needs extra settle/reveal ordering.

---

## Floating Player vs Playlist Resize (Regular Mode)

### Baseline overlap logic

`_update_player_section_position()` decides whether player section is:

- anchored in regular widget layout (default), or
- floating (parented to central widget and attached to playlist top).

When floating, it uses playlist container top and applies a `+1px` overlap to avoid a visible gap.

### Fast scheduling

`_schedule_update_player_section_position(fast=False)`:

- `fast=False`: 50 ms debounce (default cheap path)
- `fast=True`: 16 ms debounce (near-frame follow-up)

Used during detach/reattach and drag where responsiveness matters.

### Drag-time proactive sync

`_sync_player_section_during_playlist_drag(...)` adds a drag-time fast path for seam prevention:

- regular mode only
- attached + visible + not minimized
- only while player section is already floating

Directional behavior:

- `down` drag: proactive "push" of floating player section with playlist top edge.
- `up` drag: skip proactive push and let normal overlap logic handle (historically smoother upward).

Boundary clamp:

- never allow drag-time push below default anchored position (`top_offset + 260`).
- if target crosses that boundary, immediately call `_update_player_section_position()` and exit push path.

This prevents "drift below default then snap back."

---

## Linked Detached Playlist: Edge Tracking (Regular Mode)

### Problem shape

When detached playlist is linked to the main window, rapid shake/micro-jitter moves can cause:

- temporary seam (small gap), or
- drift into overlap.

This is directional and depends on which side the detached window is docked to.

### During-drag push-first logic

To avoid trailing behavior, linked movement now applies a side-aware "move away" guard:

- compute drag delta (`dx`, `dy`) and link offset (`offset_x`, `offset_y`)
- treat movement as "away from detached side" when:
  - horizontal: `(dx * offset_x) < 0`
  - vertical: `(dy * offset_y) < 0`
- if moving away, detached window is moved immediately first (push), then main window move continues.

This is applied both in:

- `title_bar_mouse_move(...)` (direct drag path), and
- `_handle_main_window_movement_for_linking(...)` (linked follow path with coalesced timer).

The throttled timer path remains as the low-cost steady-state backstop.

### Post-drag realignment (drift correction)

On drag release, a two-pass realign (`0 ms` and `30 ms`) runs:

- `_realign_linked_detached_playlist_after_drag()`

It enforces:

1. **Exact edge contact** (no seam), using dock edge when known.
2. **No overlap** guard: if target still intersects main rect, push detached outward.
3. **Edge inference fallback** from link offset when dock-edge metadata is missing/stale:
   - dominant `offset_x` => left/right docking
   - dominant `offset_y` => top/bottom docking
4. recompute `_playlist_window_link_offset` from final geometry to remove cumulative rounding drift.

### Practical result

For linked detached playlists docked on any side (left/right/top/bottom), the system now targets:

- seamless touching edge while moving,
- no drifted overlap after shake,
- and stable link offset for subsequent drags.

---

## Timer/Performance Notes

- Reattach uses one stepped reusable timer (`_reattach_deferred_timer`) instead of many independent `singleShot` chains.
- Player-section updates are coalesced through `_schedule_update_player_section_position(...)`.
- Linked detached follow remains coalesced (`_linked_move_timer`) but adds immediate push in away-from-side moves.
- Post-drag realign uses two small one-shots (0/30 ms) to catch late geometry updates.
- Drag-time path avoids heavy operations:
  - early exits for non-eligible states
  - geometry update only when changed
  - cheap coalesced correction (`fast=True`) instead of repeated expensive full passes.

Potential optional cleanup (not required):

- Replace detach's one-off 16 ms follow-up `QTimer.singleShot` with `_schedule_coalesced_single_shot` for strict timer consistency.

---

## Troubleshooting Checklist

If seam/lag regressions reappear:

1. Confirm mode (`mini_mode_state == 0`) and attached playlist state.
2. Verify drag direction branch (`down` uses proactive push, `up` uses standard overlap path).
3. Verify default boundary clamp is active (no downward drift below anchored position).
4. Check `_reattach_layout_settling` is cleared after deferred chain.
5. Confirm fast player-section scheduling is used in reattach/detach hotspots.
6. Validate persisted heights are numeric/coercible and within min/max.
7. For linked detached windows, verify away-from-side push trigger (`dx/dy` vs `offset_x/offset_y` sign logic).
8. Verify post-drag realign executes and restores exact edge contact with no `QRect` intersection.

---

## Detach / Reattach Behavior Matrix (attached vs floating)

Settings key: **`playlist_attached_minimized`** — what the main-window strip should be after reattach.  
The floating window is **always expanded** when detach starts (list + title bar), even if the attached strip was minimized.

| Mode | Attached before detach | Floating window on detach | After close / reattach |
|------|------------------------|---------------------------|-------------------------|
| **Regular** | Expanded | Expanded (user-sized) | Expanded; height from `playlist_attached_height` / `playlist_height_regular` |
| **Regular** | Minimized (37px strip) | Expanded (list visible) | **Minimized** strip; `playlist_attached_minimized=True` |
| **Mini** | Expanded (230px) | Expanded | Expanded 230px |
| **Mini** | Minimized (37px strip) | Expanded | **Minimized** 37px + mini window resize |
| **Micro** | Expanded (230px) | Expanded | Expanded 230px |
| **Micro** | Minimized (37px strip) | Expanded | **Minimized** 37px + micro window resize |

Implementation notes:

- **Detach from minimized:** `expand_for_detach()` on `PlaylistSidebar` (not `_toggle_minimize_state()`, which used to overwrite `playlist_attached_minimized` with `False`).
- **Reattach minimized:** regular mode uses `_apply_reattach_minimized_state_while_hidden()` + deferred reveal; mini/micro use `_restore_attached_minimize_state_after_reattach(True)` + `_resize_mini_mode_for_playlist(reattach_visible)` (must not hide the sidebar before resize — `isVisible()==False` shrinks the window and drops the strip).
- **Toggles while detached:** still update `playlist_attached_minimized` so reattach can match the floating window if the user minimized there.

---

## Change Intent Summary

The current implementation favors:

- predictable first paint on reattach,
- preserving user-selected attached height,
- and seamless visual coupling between playlist edge and floating player during drag,
- plus robust linked detached edge tracking (no seam/no overlap) under rapid movement,

while keeping runtime cost low via coalescing and stepped timers.

