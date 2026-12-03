# Regular, Mini, and Micro Mode Hardening

Session work (June 2026) to make **regular ↔ mini ↔ micro** mode switching and attached-playlist behavior **stable, seamless, and race-free** — especially under rapid cycling and on slower machines.

This document complements earlier playlist geometry work in [2026-06-01-playlist-mode-switching-and-expand-transition.md](./2026-06-01-playlist-mode-switching-and-expand-transition.md) and detach/reattach notes in [playlist-sidebar-detach-reattach-and-player-sync.md](./playlist-sidebar-detach-reattach-and-player-sync.md).

---

## Goals

- Rapid mode cycling (regular → mini → micro → regular) does not freeze, crash, or corrupt layout.
- Returning to regular mode restores correct window height and player geometry (no giant black gap).
- Mini mode entry does not flash a stray cover-art fragment in the top-left corner.
- Regular → mini cover transition stays visually seamless (no stale-art flash).
- Playlist minimize/expand and tab switching show the **correct tab content immediately** (no wrong-tab flash).
- Deferred layout timers from an old mode apply cannot run after a newer mode switch.

---

## Problems addressed

### 1. Rapid mode cycling — layout corruption and freezes

**Symptoms**

- Brute-force cycling regular → mini → micro → regular could freeze or leave a tall window with a huge empty black gap.
- `regular_player_widget` geometry logged ~167px tall instead of the expected ~618px fill.
- Log signatures: `Window height mismatch: expected=199, actual=650`, `Remembered collapsed playlist Y position: …` firing while already in regular mode.

**Root cause**

Stale `QTimer.singleShot` and debounced callbacks from a **previous** mode apply continued running after the user had already landed in a **new** mode. Those callbacks resized the window, synced playlist Y positions, or ran geometry against a briefly-shrunk central widget.

**Fixes (`modules/player_window.py`)**

| Mechanism | Purpose |
|-----------|---------|
| `_mode_apply_generation` | Monotonic counter bumped at the start of each `_apply_mini_mode_qt_widgets` pass. |
| `_schedule_mode_apply_callback(delay_ms, callback)` | Wraps deferred work; callback runs only if generation still matches. |
| `_cancel_mode_switch_deferred_work()` | Stops pending mini/micro/regular timers, clears scroll guard, hides cover shield, unfreezes paint state. Called at the start of every mode apply. |
| `_sync_regular_player_widget_geometry()` | Central helper to fill the central widget with `regular_player_widget` and refresh z-order. Invoked at 10 / 100 / 180 ms after regular entry, after phase-2 resize, on geometry settle, and when showing the regular player. |
| `_apply_regular_mode_window_size_phase2()` | Phase-2 regular resize now calls `_sync_regular_player_widget_geometry()` so player chrome wins the race against stale layout. |
| `_mode_apply_in_progress` | Re-entry guard on `toggle_mini_mode()` and `apply_mini_mode()` — ignores overlapping mode toggles while a apply is in flight. |
| `remember_collapsed_position()` | Only records mini playlist Y when `mini_mode_state == 1`; scheduled via generation-guarded callbacks (not raw `QTimer.singleShot`). |
| `ensure_micro_mode_layout()` | Removed nested `processEvents()`; re-checks `mini_mode_state == 2` before resizing so a regular-mode window is not accidentally resized mid-transition. |

**Fixes (`modules/player_widgets.py`, `modules/playlist.py`)**

| Mechanism | Purpose |
|-----------|---------|
| `_scroll_guard_generation` on `tracklist_widget` | Generation-stamped scroll guard so stale restore callbacks from playlist layout reflow are ignored. |
| `_begin_regular_tracklist_scroll_guard()` / `_end_regular_tracklist_scroll_guard()` | Used during regular-mode playlist minimize/expand and player-section reflow. Cleared in `_cancel_mode_switch_deferred_work()`. |

---

### 2. Regular → mini cover transition

**Symptoms**

- Brief cover-art flicker or rescale flash when entering mini from regular.

**Fixes (`modules/player_window.py`)**

| Mechanism | Purpose |
|-----------|---------|
| `_show_mode_switch_cover_shield()` | Grabs current cover pixels into a transient `QLabel` overlay during regular → mini entry (analogous to mini → micro widget handoff). |
| `_hide_mode_switch_cover_shield()` | Removed when mini entry completes or when mode apply is cancelled. |
| `_mini_mode_entry_in_progress` | Gates blur/cover updates until mini layout is settled. |
| Skip `_prime_cover_art_for_mode_switch(1)` when shield is active | Avoids in-place pixmap rescale while shield holds pixels. |
| Hide `blurred_cover_art_label` at mini entry | Prevents blur layer from painting before geometry is valid. |

---

### 3. Mini mode cover artifact (top-left fragment)

**Symptoms**

- Occasional small cover-art rectangle in the top-left when entering mini mode.

**Root cause**

`_update_blurred_cover_art_position()` returned early when the blurred label was not yet visible. A later `show()` then used QLabel’s default ~100×30 geometry at `(0, 0)` instead of the player section bounds.

**Fixes (`modules/player_widgets.py`, `modules/player_window.py`)**

- Always set blurred-label geometry from `player_section.geometry()` **before** show — even while hidden.
- Hide `blurred_cover_art_label` at the start of mini mode entry.
- Respect `_mini_mode_entry_in_progress` in blur position/pixmap updates.

**Healthy log signature:** blurred label geometry matches player section, e.g. `(0, 131, 260, 129)` when player section is `(0, 131, 260, 129)`.

---

### 4. Playlist tab flash when expanding from minimized

**Symptoms**

- With playlist minimized on **Albums**, clicking **Tracks** expanded the sidebar but briefly showed album list content before switching to tracks (and vice versa).
- More noticeable in mini/micro and on slower machines; barely visible in regular mode.

**Root cause (two ordering bugs in `modules/playlist.py`)**

1. **`_switch_tab`** called `_toggle_minimize_state()` **before** updating `active_tab`, so expand logic restored the **previous** tab’s list.
2. **`_toggle_minimize_state`** on expand always did `list_widget.setVisible(True)` and `tracklist_widget.setVisible(False)` first, then corrected visibility later based on `active_tab` — a visible flash on slower paint cycles.

**Fixes**

1. **`_switch_tab`:** Set `active_tab` and tab button states first; call `_toggle_minimize_state()` only after the target tab is known.
2. **`_toggle_minimize_state`:** When expanding, set list visibility from `active_tab` immediately (albums vs tracks), instead of defaulting to albums.

---

### 5. Playlist geometry and expand transitions (foundation)

The June 1 session established the attached-playlist geometry model that this hardening builds on. Highlights:

- Fixed mini/micro expanded height **230px**, minimized strip **37px**; never persist mode-fixed heights `{135, 230, 300}` as regular restore targets.
- `_sync_playlist_container_expanded_mini_micro()` / `_sync_playlist_container_minimized_mini_micro()` pin container + sidebar heights.
- Mini/micro expand warm-up: hide **`content_container` only** (not the whole container), resize window first, then reveal list — avoids black flash and “playlist never appears” failures.
- `_mini_micro_playlist_expand_warmup` flag suppresses conflicting resize/position timers during expand.

See [2026-06-01-playlist-mode-switching-and-expand-transition.md](./2026-06-01-playlist-mode-switching-and-expand-transition.md) for full detail, symbol tables, and lessons learned.

---

## Key files

| File | Role |
|------|------|
| `modules/player_window.py` | Mode apply orchestration, generation guards, regular geometry sync, cover shield, mini/micro window resize |
| `modules/player_widgets.py` | Regular player widget, blurred cover positioning, tracklist scroll guard filter |
| `modules/playlist.py` | Attached sidebar minimize/expand, tab switching, mini/micro expand warm-up |
| `modules/app_constants.py` | Window and playlist height constants |

---

## Key symbols (quick reference)

### `modules/player_window.py`

| Symbol | Purpose |
|--------|---------|
| `_mode_apply_generation` | Invalidates stale deferred callbacks after a new mode apply |
| `_schedule_mode_apply_callback()` | Generation-guarded `QTimer.singleShot` |
| `_cancel_mode_switch_deferred_work()` | Cancel timers and transient mode-switch state |
| `_sync_regular_player_widget_geometry()` | Fill central area with regular player; refresh z-order |
| `_apply_regular_mode_window_size_phase2()` | Regular resize phase 2 + geometry sync |
| `_mode_apply_in_progress` | Blocks re-entrant `apply_mini_mode` / `toggle_mini_mode` |
| `_show_mode_switch_cover_shield()` / `_hide_mode_switch_cover_shield()` | Cover pixel pin during regular → mini |
| `_mini_mode_entry_in_progress` | Gates blur/cover work during mini entry |
| `_begin_regular_tracklist_scroll_guard()` / `_clear_regular_tracklist_scroll_guard()` | Tracklist scroll preservation across layout reflow |
| `_sync_playlist_container_expanded_mini_micro()` | Pin expanded attached playlist at 230px |
| `_sync_playlist_container_minimized_mini_micro()` | Pin minimized attached playlist at 37px |
| `_mini_micro_playlist_expand_warmup` | Expand-in-progress flag for mini/micro |

### `modules/playlist.py`

| Symbol | Purpose |
|--------|---------|
| `_switch_tab()` | Albums/tracks switch; expands from minimized with correct tab first |
| `_toggle_minimize_state()` | Minimize/expand; active-tab-aware list visibility on expand |
| `_begin_mini_micro_expand_geometry_warmup()` | Hide content during geometry sync |
| `_reveal_mini_micro_expanded_after_warmup()` | Show content after layout settles |
| `_apply_mini_micro_expanded_geometry_sync()` | Window-first resize + sidebar layout reset |

### `modules/player_widgets.py`

| Symbol | Purpose |
|--------|---------|
| `_update_blurred_cover_art_position()` | Positions blur layer to player section (no visibility gate) |
| `_RegularTracklistScrollGuardFilter` | Restores scroll anchor when layout tries to jump |

---

## Healthy behavior (log / visual checks)

Use the **Debug launcher** for `logger.debug` output.

| Check | Healthy | Unhealthy |
|-------|---------|-----------|
| Regular player geometry after mode return | ~618px fill height, log `REGULAR MODE: Updated geometry: …` with sensible height | ~167px height, huge black gap below player |
| Window height after micro → regular | Matches saved regular height (~650 default) | `expected=199, actual=650` mismatch spam |
| Collapsed Y remember | Only in mini mode (`mini_mode_state == 1`) | `Remembered collapsed playlist Y` in regular mode |
| Cover shield | `[MINI COVER SHIELD] shown …` then `hidden` during regular → mini | Persistent shield or top-left 100×30 blur fragment |
| Tab switch from minimized | User sees selected tab content as sidebar expands | Flash of previous tab’s list |

---

## Regression test matrix

1. **Rapid mode cycle:** regular → mini → micro → regular ×20 quickly — no freeze, no black gap, correct regular height.
2. **Regular → mini → regular:** Player and playlist geometry match pre-switch; tracklist scroll stable if expanded.
3. **Mini entry cover:** Enter mini repeatedly — no top-left cover/blur artifact; cover shield appears briefly then clears.
4. **Mini/micro playlist:** Minimize ↔ expand ×10 — no stuck ~145px overlap, no missing playlist.
5. **Tab switch while minimized (mini/micro):** Albums minimized → click Tracks (and reverse) — seamless, no wrong-tab flash.
6. **Tab switch while minimized (regular):** Same as above — should also be seamless (was barely noticeable before fix).
7. **Saved regular playlist height:** Custom height → mini → micro → regular — restored height matches settings (not 135/230/300).

---

## Design principles (do not regress)

1. **Generation-guard all mode-switch deferred work** — never use bare `QTimer.singleShot` for layout that depends on `mini_mode_state`.
2. **Cancel pending work at the start of each mode apply** — `_cancel_mode_switch_deferred_work()` before bumping generation.
3. **Set semantic state before visible expand** — `active_tab` before `_toggle_minimize_state()`; list visibility from `active_tab` on first expand paint.
4. **Never default expand visibility to albums** — both `_switch_tab` and `_toggle_minimize_state` must agree on the active tab.
5. **Avoid `processEvents()` in nested micro layout settle** — it can apply regular-mode resize mid-flight.
6. **Position blur/cover overlays before show** — hidden widgets still need valid geometry.
7. **Do not hide the entire `playlist_container` for expand warm-up** — content-only hide is reliable (see June 1 doc).

---

## Related constants (`modules/app_constants.py`)

| Symbol | Typical value | Notes |
|--------|---------------|-------|
| `WINDOW_DEFAULT_WIDTH` | 260 | Shared width across modes |
| `WINDOW_DEFAULT_HEIGHT` | ~650 | Regular mode default |
| `MINI_MODE_COVER_HEIGHT` | 260 | Mini cover + player stack |
| `PLAYLIST_MINIMIZED_STRIP_HEIGHT` | 37 | Minimized title bar strip |
| Attached expanded (mini/micro) | 230px | Fixed when attached playlist expanded |

Mode-fixed heights must not be written to `playlist_attached_height` or used as regular restore targets.
