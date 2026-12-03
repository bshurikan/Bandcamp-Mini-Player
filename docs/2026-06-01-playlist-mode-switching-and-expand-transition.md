# Playlist: Mode Switching, Geometry Sync, and Expand Transitions

Session work (June 2026) on the **attached** playlist sidebar across **regular**, **mini**, and **micro** modes. Complements [playlist-sidebar-detach-reattach-and-player-sync.md](./playlist-sidebar-detach-reattach-and-player-sync.md), which covers detach/reattach and floating-player sync.

---

## Goals

- Attached playlist geometry stays correct when switching regular ↔ mini ↔ micro.
- Minimize ↔ expand in mini/micro is seamless (no overlap flash, black flash, or stuck heights).
- User-resized regular-mode height is preserved across mode cycles.
- Regular-mode reattach and detached playlist open/close remain smooth.
- State (minimized vs expanded) is preserved where the user expects it—not forced on URL load or startup.

---

## Constants (`modules/app_constants.py`)

| Symbol | Value | Role |
|--------|-------|------|
| `PLAYLIST_DEFAULT_HEIGHT` | 227 | Default attached expanded height (regular) |
| `PLAYLIST_MINIMIZED_STRIP_HEIGHT` | 37 | Minimized title-bar strip (all attached modes) |
| Mini/micro expanded | **230px** | Fixed attached expanded height |
| Mini player chrome | **300px** | Legacy mini-only layout height (mode marker) |
| ~~Micro `_restore_height` marker~~ | ~~135px~~ | **Removed** — was polluting regular restore |

Mode-fixed heights `{135, 230, 300}` must **never** be written to `playlist_attached_height`, `playlist_height_regular`, or used as regular restore targets.

---

## 1. Regular mode reattach (bounce / settle)

**Symptom:** Expanded regular reattach showed the playlist, then it shifted up slightly.

**Cause:** During reattach, `playlist_detached` stayed `True` until after reveal, so container/handle sync was skipped. Post-reveal enforcement cleared container pins instead of re-syncing.

**Fix (`player_window.py`):**

- `_reattaching_playlist` flag allows geometry sync during reattach.
- `_enforce_attached_height_after_reveal` → `_sync_regular_expanded_playlist_container_height` (not blind pin clear).
- `_prepare_regular_expanded_reattach_geometry` / `_reveal_attached_expanded_playlist_regular` — opacity-0 paint warm-up on container, then reveal.
- `_release_regular_expanded_playlist_container_pins` — gentle container pin release after layout settles.

---

## 2. Detached playlist speed and black flash

**Symptom:** Detached window felt slow; black flash on show.

**Fix (`player_window.py`):**

- Removed deferred 0/12/28ms chain before show.
- `_prepare_detached_playlist_content_before_reveal()` + `_present_detached_playlist_window()`.
- **Window** `setWindowOpacity(0.0)` before `show()` — not `QGraphicsOpacityEffect` on the dialog (causes black flash on Windows).
- Hidden layout nudge, sync resize before reveal; defer `refresh_all_items` to post-reveal timer.

---

## 3. Preserve playlist state (startup, URL load, micro reopen)

**Changes:**

- **`load_url`:** Removed auto-minimize of attached expanded playlist on URL load in mini/micro.
- **`_restore_playlist_state` (micro startup):** No longer force-minimize when expanded; applies strip or expanded geometry from settings.
- **Micro first-entry reopen:** Records minimized/expanded preference and restores it (not always minimized).

---

## 4. Regular height after leaving mini/micro

**Symptom:** After micro → regular, attached sidebar was too short (e.g. 135px instead of saved 227px).

**Cause:** Micro mode set `playlist_sidebar._restore_height = 135`. Qt-widgets path restoration sometimes read that instead of settings / `_playlist_height_before_micro`.

**Fix (`player_window.py`):**

- `_regular_attached_playlist_restore_height()` — resolves height from snapshots and settings; rejects mode-fixed heights and strip height.
- `_restore_attached_playlist_after_leaving_mini_micro()` — clears mini/micro container pins, restores expanded height, syncs handle + container, updates settings.
- Called from `_apply_mini_mode_qt_widgets` regular branch.
- Removed `_restore_height = 135` in `player_window.py` (micro entry) and `playlist.py` (minimize in micro).

---

## 5. Mini/micro minimize ↔ expand — stuck / overlapping height

**Symptom:** Rapid toggling left playlist ~145px overlapping the player.

**Cause:** Post-expand cleared container height pins; debounced resize ran with stale flags; duplicate resize timers.

**Fix:**

- **`player_window.py`:** `_sync_playlist_container_expanded_mini_micro()` pins container + sidebar at 230px.
- **`player_window.py`:** `_sync_playlist_container_minimized_mini_micro()` pins at 37px including `setFixedHeight` on container (critical—min/max alone left 230px fixed).
- **`player_window.py`:** `_cancel_debounced_resize_mini_mode()` cancels stale debounced resizes.
- **`playlist.py`:** Expand path uses `_sync_playlist_container_expanded_mini_micro` via main window instead of clearing pins.
- Single debounced resize path; expand skips debounce and resizes synchronously where needed.

---

## 6. Mini/micro expand transition (final approach)

**Symptoms addressed over iteration:**

| Attempt | Issue |
|---------|--------|
| Opacity on whole `playlist_container` | Title bar transparent; player visible through strip |
| Opacity + dark sidebar backdrop | Black flash on light themes |
| Hide entire container + `setUpdatesEnabled(False)` | Playlist failed to appear ~90% of the time |
| **Final: content-only hide + window-first resize** | Reliable and smooth |

**Final flow (`playlist.py` — `_toggle_minimize_state` when `expanding_mini_micro`):**

1. `_cancel_debounced_resize_mini_mode()` on main window.
2. `_begin_mini_micro_expand_geometry_warmup()` — theme title bar; hide **`content_container` only**; set `mw._mini_micro_playlist_expand_warmup = True`.
3. Skip early sidebar `setFixedHeight(230)` bump (deferred to sync pass).
4. `_apply_mini_micro_expanded_geometry_sync()`:
   - `_resize_mini_mode_for_playlist(True)` **first** (window grows while strip still visible).
   - Sidebar → 230px, `clear_minimized_strip_geometry`, `_force_attached_expanded_layout_geometry`.
   - `_sync_playlist_container_expanded_mini_micro()`, resize again.
5. `_reveal_mini_micro_expanded_after_warmup(content_container)` — show list, repaint, `_cancel_mini_micro_expand_warmup(ensure_visible=True)`.
6. `QTimer.singleShot(0, …)` fallback ensures container/content visible if something else hid them.
7. Skip `_update_playlist_position_in_mini_mode` timers during expand (they repositioned mid-transition).

**Warm-up flag (`player_window.py`):** While `_mini_micro_playlist_expand_warmup` is set, `_resize_mini_mode_for_playlist` uses logical height (230 expanded / 37 minimized) without force-showing hidden chrome. `_update_playlist_position_in_mini_mode` returns early.

**Minimize path:** Immediate `_resize_mini_mode_for_playlist` (not debounced); `_sync_playlist_container_minimized_mini_micro()`.

**Supporting helpers (`playlist.py`):**

- `_apply_mini_micro_expanded_geometry_sync()`
- `_apply_mini_micro_expanded_geometry_sync` / `_force_attached_expanded_layout_geometry` / `_finalize_expanded_attached_layout` — layout reset after leaving 37px strip (avoids tall title-bar cell + gap before list).

---

## Key symbols (quick reference)

### `modules/player_window.py`

| Symbol | Purpose |
|--------|---------|
| `_regular_attached_playlist_restore_height()` | Safe regular attached height (never 135/230/300) |
| `_restore_attached_playlist_after_leaving_mini_micro()` | Regular restore after mini/micro |
| `_sync_regular_expanded_playlist_container_height(h)` | Container = sidebar + 4px handle (regular) |
| `_prepare_regular_expanded_reattach_geometry` / `_reveal_attached_expanded_playlist_regular` | Regular reattach warm-up |
| `_present_detached_playlist_window` | Detached show with window opacity warm-up |
| `_sync_playlist_container_expanded_mini_micro()` | Pin at 230px |
| `_sync_playlist_container_minimized_mini_micro()` | Pin at 37px |
| `_cancel_debounced_resize_mini_mode()` | Cancel stale debounced mini resize |
| `_debounced_resize_mini_mode` / `_resize_mini_mode_for_playlist` | Window height for playlist visibility |
| `_mini_micro_playlist_expand_warmup` | Flag: hidden sync in progress |

### `modules/playlist.py`

| Symbol | Purpose |
|--------|---------|
| `_toggle_minimize_state()` | Minimize/expand; orchestrates mini/micro warm-up |
| `_begin_mini_micro_expand_geometry_warmup()` | Hide content, theme title bar |
| `_reveal_mini_micro_expanded_after_warmup()` | Show content + ensure visible |
| `_cancel_mini_micro_expand_warmup(ensure_visible=…)` | Clear flag; optional visibility recovery |
| `_apply_mini_micro_expanded_geometry_sync()` | Window-first resize + sidebar layout |
| `apply_minimized_strip_geometry` / `clear_minimized_strip_geometry` | 37px strip ↔ expanded layout |
| `_force_attached_expanded_layout_geometry()` | Hard reset after strip (mini/micro/regular) |

---

## Lessons learned (do not regress)

1. **Avoid `QGraphicsOpacityEffect` on playlist chrome on Windows** — use hide/show or **window** opacity for top-level dialogs.
2. **Do not set `_restore_height = 135`** for micro — it breaks regular restore.
3. **Always `setFixedHeight` on `playlist_container` when minimizing** — min/max alone leaves expanded fixed height.
4. **Do not hide the whole `playlist_container` + freeze updates** for expand warm-up — unreliable show/paint.
5. **Resize window before growing sidebar** for expand — reduces “playlist too high” flash.
6. **Cancel debounced mini resize on expand** — prevents stale 150ms timer from applying wrong geometry.

---

## Suggested regression test matrix

1. **Regular:** Custom attached height → mini → micro → regular (expanded) — height matches saved value.
2. **Mini/micro:** Rapid minimize ↔ expand ×10 — no stuck 145px, no white gap, no black border.
3. **Mini/micro:** Expand transition — brief flash acceptable; playlist always appears; title bar solid.
4. **URL load:** Mini/micro expanded playlist stays expanded on navigation.
5. **Startup:** Micro with saved expanded state — opens expanded at 230px.
6. **Detach/reattach:** Regular expanded — no bounce; detached open — no black flash.
7. **Light + dark theme:** Expand/collapse — no black flash on strip.

Use **Debug launcher** for `logger.debug` lines (e.g. `_resize_mini_mode_for_playlist`, `[PLAYLIST LAYOUT]`).

---

## Optional follow-ups (not required to ship)

- Consolidate `_sync_playlist_container_expanded_mini_micro` and `_sync_playlist_container_minimized_mini_micro` into one parameterized helper.
- Legacy CSS `apply_mini_mode` path still has older restoration blocks; Qt-widgets path uses the new helpers. Safe to leave until CSS path is removed.
- Remove stale workspace copies under `modules - *` and `dist/` if no longer needed for reference.
- Add a focused pytest/Qt off-screen test for `_regular_attached_playlist_restore_height` height resolution if automated regression is desired.
