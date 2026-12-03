# Rapid Mode Switch — Tracklist Crash Fix

Session work (June 2026) to stop **native crashes** when hammering **regular → mini → micro** mode hotkeys, especially on albums with large tracklists (~40 tracks).

This builds on earlier mode-hardening in [2026-06-06-regular-mini-micro-mode-hardening.md](./2026-06-06-regular-mini-micro-mode-hardening.md) and playlist geometry notes in [2026-06-01-playlist-mode-switching-and-expand-transition.md](./2026-06-01-playlist-mode-switching-and-expand-transition.md).

---

## Symptoms

- App exits with no Python traceback (native/Qt crash).
- Debug log often ends immediately after:

  `modules.player_widgets - DEBUG - _update_tracklist: Received 40 tracks`

- Crash was reproducible by rapidly cycling app modes (Ctrl+Alt+M / `cycle_app_mode`).
- Sometimes survived longer after partial fixes, but still died once layout + tracklist work overlapped.

---

## Root cause

The crash was not in JavaScript track extraction — it happened during **heavy `QListWidget` mutation** in regular mode:

1. `clear()` on the album tracklist
2. Re-adding dozens of `QListWidgetItem` rows
3. Optional highlight / scroll sync

That work was still scheduled while the UI was unstable:

| Race | Why it hurt |
|------|-------------|
| Mode apply still running | Widgets reparent between regular / mini / micro shells |
| Post-apply geometry timers | `REGULAR MODE: Updated geometry` still firing |
| Deferred 500 ms tracklist refresh | Scheduled on every regular-mode entry; could run while layout was mid-reflow |
| Cache-hit tracklist callbacks | Skipped during settle, then a later unsafe apply could still run |
| Short settle window (270 ms) | Faster than a burst of mode toggles (~70–170 ms per apply) |

The tracklist is **hidden** in mini/micro, but callbacks could still mutate the regular tracklist `QListWidget` while its parent chain was in flux — a common pattern for hard native crashes in Qt on Windows.

---

## Fix strategy (layers)

We used defense in depth: absorb input, block unsafe work, defer instead of drop, then make bulk updates gentler.

```
Rapid hotkey
    → coalesce toggles (90 ms)
    → drain queued steps (200 ms when blocked)
    → single apply_mini_mode pass
    → cancel in-flight tracklist fetch + deferred timers
    → 600 ms UI settle window after apply
    → tracklist work only if _is_regular_tracklist_mutation_safe()
    → else stash raw rows + coalesced retry
    → bulk QListWidget update with signals/updates disabled
```

---

## Changes by file

### `modules/player_window.py`

#### Timing constants

| Constant | Before | After | Role |
|----------|--------|-------|------|
| `QUEUED_MODE_SWITCH_DRAIN_DELAY_MS` | 120 | **200** | Wait before draining coalesced mode-toggle queue when blocked or not settled |
| `MODE_UI_SETTLE_EXTRA_MS` | 150 | **400** | Extra buffer after each mode apply completes |
| **Total settle window** | 270 ms | **600 ms** | `QUEUED_MODE_SWITCH_DRAIN_DELAY_MS + MODE_UI_SETTLE_EXTRA_MS` via `_mode_ui_settle_until_mono` |

#### `_is_mode_ui_settling()` (existing, still central)

Returns `True` when:

- `_mode_apply_in_progress`
- `_queued_mode_switch_steps > 0`
- `time.monotonic() < _mode_ui_settle_until_mono`

Used to defer playlist mutations, block tracklist fetch starts (unless `force=True`), and gate other heavy UI.

#### `_is_regular_tracklist_mutation_safe()` (new)

Stricter than “settling” alone. Returns `True` only when:

- Not `_is_mode_ui_settling()`
- `mini_mode_state == 0` (regular mode)
- `regular_player_widget.tracklist_widget` exists
- Tracklist widget has a non-`None` parent (attached to layout)

#### `_schedule_deferred_regular_tracklist_apply()` (new)

Coalesced single-shot retry (generation-guarded via `_tracklist_defer_generation`):

1. Re-check `_is_regular_tracklist_mutation_safe()`
2. If still unsafe → reschedule (+200 ms)
3. If `regular_player_widget._pending_tracklist_raw_result` exists → `apply_tracklist_from_raw_tracks(...)`
4. Else → `_update_tracklist()`

Timer name: `_deferred_regular_tracklist_apply_timer` — stopped in `_cancel_mode_switch_deferred_work()`.

#### Mode toggle coalescing (existing)

`toggle_mini_mode()` increments `_queued_mode_switch_steps` and schedules `_drain_queued_mode_switch_steps` after `MODE_SWITCH_TOGGLE_COALESCE_MS` (90 ms) instead of applying immediately on every keypress.

#### Tracklist fetch lifecycle (existing + adjusted)

- `_cancel_mode_switch_tracklist_fetch()` — bumps `_tracklist_fetch_nonce`, clears inflight/pending JS callbacks, stops tracklist retry timer, clears `_pending_tracklist_raw_result`, bumps defer generation.
- `fetch_bandcamp_tracklist_from_page()` — still skips starting a new fetch while settling (unless `force=True`). **Cache-hit and JS-complete callbacks now always invoke `on_done`** so regular tracklist code can defer safely; playlist sidebar mirror still waits until not settling.

#### Deferred regular-mode tracklist refresh (adjusted)

When entering regular mode, the 500 ms `_update_tracklist` callback now calls `_deferred_regular_tracklist_refresh()`, which re-checks `_is_regular_tracklist_mutation_safe()` before running.

#### Surface sync (adjusted)

`_sync_main_player_surface_while_hidden()` only calls `_update_tracklist()` immediately when mutation-safe; otherwise schedules deferred apply.

---

### `modules/player_widgets.py`

#### `apply_tracklist_from_raw_tracks()`

- Before populating rows, checks `_is_regular_tracklist_mutation_safe()`.
- If unsafe: stores `(result, show_when_done)` on `_pending_tracklist_raw_result` and calls `_schedule_deferred_regular_tracklist_apply()` — **no silent drop**.

#### `_apply_tracklist_rows_from_raw()` (refactored)

Wrapper around the real work:

1. Safety re-check + defer (belt-and-suspenders)
2. `tracklist_widget.blockSignals(True)`
3. `tracklist_widget.setUpdatesEnabled(False)`
4. `_apply_tracklist_rows_from_raw_inner(...)` — original clear/add/highlight logic
5. Restore signals/updates in `finally` (with `RuntimeError` guard if widget was destroyed)

#### `_update_tracklist()`

Uses `_is_regular_tracklist_mutation_safe()` at entry; schedules deferred apply instead of proceeding during mode/layout transitions.

---

### `modules/playlist.py` (existing guard, unchanged this session)

`_mode_transition_blocks_playlist_mutations()` already consults `_is_mode_ui_settling()` for playlist sidebar mutations during mode changes.

---

## Related mechanisms (prior sessions, still required)

These were already in place and remain part of the overall fix:

| Mechanism | File | Purpose |
|-----------|------|---------|
| `_mode_apply_generation` + `_schedule_mode_apply_if_state` | `player_window.py` | Drop stale deferred callbacks after a newer mode apply |
| `_cancel_mode_switch_deferred_work()` | `player_window.py` | Stop layout/cover/playlist timers at each apply start |
| `_mode_apply_in_progress` | `player_window.py` | Ignore overlapping applies |
| `try/except RuntimeError` around tracklist apply | `player_widgets.py` | Catch C++ object already deleted (Python-visible cases only) |

---

## How to regression-test

1. Load a large album (~30–40 tracks).
2. Rapidly press **Ctrl+Alt+M** (cycle regular → mini → micro) for 30–60 seconds.
3. Optionally expand/collapse the playlist while switching.
4. Confirm:
   - No silent exit / native crash
   - Log may show `_update_tracklist: Received N tracks` but should **not** be the last line before death
   - Returning to regular mode shows a correct tracklist after settle (may lag briefly — that is intentional)

---

## Tuning notes

If tracklist feels sluggish after stopping on regular mode, the defer retry (+200 ms) or 600 ms settle window may be conservative — **prefer stability over shaving latency** unless profiling shows user-visible delay.

If crashes return on very slow machines, consider:

- Increasing `MODE_UI_SETTLE_EXTRA_MS` further
- Adding the same `blockSignals` / `setUpdatesEnabled` pattern to playlist sidebar `apply_tracklist_from_raw_tracks()` in `playlist.py`

---

## Files touched (this fix)

- `modules/player_window.py` — constants, `_is_regular_tracklist_mutation_safe`, `_schedule_deferred_regular_tracklist_apply`, fetch callback behavior, deferred regular refresh
- `modules/player_widgets.py` — defer-on-unsafe, bulk update wrapper, `_apply_tracklist_rows_from_raw_inner` split
