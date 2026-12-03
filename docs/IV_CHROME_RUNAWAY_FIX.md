# IV Chrome Runaway Fix (Win32 Dual-Window)

**Date:** 2026-07-06  
**Status:** Fixed and verified  
**Platform:** Windows (Win32 HWND offload mode)  
**App version:** 4.1.0  

---

## Summary

After opening an IV menu (fan account, playlist, canvas context menu, etc.) and dismissing it—often by clicking the canvas—the Image Viewer **chrome** (player strip, playlist sidebar, modal controls) could **run away from the mouse** on hover, become **misaligned with the canvas**, or become **unclickable**. The fix was **not** a click-shield bandaid or a per-frame “pin fight” loop. The root cause was **stale main-process cover window-drag state** moving the entire IV dialog after menu close, combined with several secondary sync gaps that made heals incomplete or invisible in logs.

---

## Symptom

**Repro (typical):**

1. Open Image Viewer (subprocess canvas offload enabled, Win32 strip drag on).
2. Optionally drag the canvas or player strip to reposition.
3. Open an IV overlay menu (fan account menu, playlist menu, etc.).
4. Dismiss the menu (canvas click or menu selection).
5. Hover or move the mouse over the player strip, playlist, or modal panel.

**Observed behavior (bug):**

- Chrome UI visually **slides toward the cursor** while the canvas cover stays put.
- A flashing “pin fight” could occur (older builds): `live` position tracked the mouse while `stable` stayed fixed.
- Chrome could become **unclickable** (hit targets desynced from visuals).
- Clicking chrome sometimes healed it (often by opening another menu → `menu:close` reconcile).

**Not affected:** Non-offload IV, non-Win32 platforms, or sessions without IV menus.

---

## Architecture (relevant pieces)

In **Win32 offload mode**, IV is two native top-level windows at the same screen anchor:

| Window | Process | Contents |
|--------|---------|----------|
| **Chrome** | Main | `QDialog` — player strip, playlist, modal controls, transparent center “hole” |
| **Canvas** | Subprocess | Cover art + shader/particle viz |

Both must share:

- The same **stable anchor** (`_stable_chrome_xy` in `iv_canvas_host.py`)
- Correct **z-order** (chrome above canvas for strip/playlist clicks; transparent center passes cover interaction to canvas)
- **Subprocess Qt geometry** mirrored via IPC after every Win32 HWND realign

Competing move paths (before fix):

1. **Strip drag** — `_IVControlsChromeFilter` on `controls_widget` → `dialog.move(global - offset)`
2. **Canvas drag** — subprocess cover → Win32 HWND sync → `reconcile_canvas_after_canvas_drag`
3. **Main cover window-drag** — `ZoomableImageViewer` on the **main-process hole label** → `dialog.move(...)` via `_dialog_ref`
4. **Menu close reconcile** — `_reconcile_win32_dual_window` → pin chrome HWND + realign canvas HWND + IPC to subprocess

The bug was path **#3** firing after menu dismiss, with paths **#1** and geometry-pause issues as red herrings / partial contributors.

---

## Root cause

### Primary: main-process cover window-drag poison

When canvas offload is active, the main process opens a **transparent center hole** (`open_main_canvas_hole` in `iv_canvas_offload.py`) so the subprocess canvas shows through. The underlying widget is still a `ZoomableImageViewer` (`modules/widgets.py`) with **window-drag** logic: on mouse press it stores `_window_drag_start_global`; on move it can call `_dialog_ref.move(...)`.

That label was **not** mouse-transparent and **was not** cleared on menu close. A canvas/menu click could leave:

```
cover_drag=False
cover_start=(948, 463)   ← stale anchor, bug session
```

On the next mouse move over the hole, the cover label could resume **moving the entire IV dialog** without logging as strip drag or canvas drag—producing the classic “chrome runs away from cursor” pattern (`live` tracks mouse, `stable` fixed).

**Fix:** In offload mode, the hole label is now `WA_TransparentForMouseEvents`, window-drag is blocked when `_iv_canvas_offload_active`, and `clear_main_cover_window_drag_state()` runs on menu close.

### Secondary issues discovered during investigation

| Issue | Effect |
|-------|--------|
| **Geometry pause blocked subprocess sync** | After menu close, `_pause_geometry_briefly(450ms)` ran before `_snap_chrome_after_menu_close`, so `_sync_subprocess_canvas_qt_to_stable` → `sync_geometry` returned early. HWNDs matched in logs but subprocess Qt still held stale coords → hit-test desync. |
| **Ghost strip-drag offset** | `_iv_player_chrome_drag_offset` could survive menu dismiss; `dialog.move(global - offset)` without `_iv_chrome_user_drag_active` produced moves with no `IV canvas win32 move` log. |
| **Pin-on-hover bandaid** | `_pin_chrome_to_stable` every pointer move caused **flashing** and masked the real mover without fixing it. Removed in favor of one-shot full reconcile. |
| **Drag ctx logging crash** | `IVChromePanelWidget` lacked exposed `hasMouseGrab`; instrumentation failed silently in `except: pass`, hiding the `cover_start` clue until logging was hardened. |

---

## Fix (what shipped)

### 1. Stop main-process cover from moving chrome (`iv_canvas_offload.py`, `widgets.py`)

- `open_main_canvas_hole`: set `WA_TransparentForMouseEvents` on the hole label; call `clear_main_cover_window_drag_state`.
- `clear_main_cover_window_drag_state`: reset `_window_drag_start_global`, `_is_window_dragging`, pan state, etc.
- `ZoomableImageViewer.mousePressEvent` / `mouseMoveEvent`: skip window-drag setup/move when `dialog._iv_canvas_offload_active`.

### 2. Harden strip drag (`player_widgets.py`)

- Win32 strip move requires `_iv_chrome_user_drag_active` **and** left button down in both event and `QApplication.mouseButtons()`.
- Clear offset/grab on menu open **and** menu close (`push_iv_menu_state`).

### 3. Complete menu-close dual-window heal (`iv_canvas_host.py`)

- Clear geometry pause before reconcile: `_menu_geometry_pause_until = 0`.
- `_sync_subprocess_canvas_qt_to_stable` uses `sync_geometry(..., ignore_geometry_pause=True)`.
- Sequence on menu close: clear drag state → drag ctx log → `menu:close` reconcile → 160ms `menu:close:settle` reconcile → post-menu chrome stack refresh (0ms + 200ms).
- Log `chrome_above=True/False` via `GetWindowRect` + `is_window_above`; re-stack if canvas won z-order.

### 4. One-shot drift heal (not pin fight)

- `_maybe_heal_chrome_drift_once`: if `frameGeometry` drifts from `_stable_chrome_xy` (>3px), log `drift:heal` and run **one** full `_reconcile_win32_dual_window` (400ms throttle).
- Replaces the old per-frame `chrome pin` loop.

### 5. Instrumentation (`iv_canvas_geometry_debug.py`, `iv_canvas_win32.py`)

- `log_chrome_drag_context` at **INFO**: strip offset, grabs, `cover_start`, grip/progress drag.
- Safe `widget_has_mouse_grab` / `widget_release_mouse` for custom chrome panels.
- `get_window_rect()` for HWND vs Qt comparison in reconcile logs.

---

## Files changed

| File | Changes |
|------|---------|
| `modules/iv_canvas_offload.py` | `clear_main_cover_window_drag_state`, hole mouse transparency |
| `modules/widgets.py` | Block cover window-drag when offload active |
| `modules/iv_canvas_host.py` | Menu-close heal, geometry-pause bypass, drift heal, z-order check, post-menu refresh |
| `modules/player_widgets.py` | Strip-drag guards (active flag + mouse buttons) |
| `modules/player_window.py` | Removed autohide drift pin |
| `modules/iv_canvas_geometry_debug.py` | Drag context logging, safe grab helpers |
| `modules/iv_canvas_win32.py` | `get_window_rect()` |
| `tests/test_iv_canvas_geometry_debug.py` | Coverage for new behavior |

---

## Debug logging

Enable with the Debug Runner or:

```bat
set BANDCAMP_IV_GEOMETRY_DEBUG=1
```

**Healthy menu close** (from verified 2026-07-06 session):

```
[IV geometry] drag ctx tag=menu:close:after_clear episode=N reason=menu:close
  strip_offset=None strip_active=False controls_grab=False
  cover_drag=False cover_start=None ...
[IV geometry] reconcile_win32 reason=menu:close xy=(1038, 254) defer_stack_ms=80
[IV geometry] reconcile hwnd qt=(1038, 254) chrome_hwnd=(1038, 254, 635, 635) canvas_hwnd=(1038, 254, 635, 635) chrome_above=True
[IV geometry] sync reason=menu:close:subprocess pos_sync=True sent=(1038, 254) ...
[IV geometry] reconcile_win32 reason=menu:close:settle ...
```

**Key success indicators:**

| Log field | Healthy | Bug (before fix) |
|-----------|---------|------------------|
| `cover_start` | `None` | `(x, y)` stale tuple |
| `strip_offset` | `None` | sometimes non-None after menu |
| `chrome_hwnd` vs `canvas_hwnd` | Same `(x, y, w, h)` | Divergent |
| `chrome_above` | `True` | `False` → strip unclickable |
| `drift:heal` | Absent during normal hover | Present if something still drifts |
| `chrome pin reason=pointer_move` loop | **Absent** | Burst of pin lines (old bandaid) |

---

## Verified session log review (2026-07-06 19:30)

User exercised **12 menu open/close cycles** (fan account × many, playlist menu × several, canvas context menu) over ~2 minutes. Highlights:

1. **Every** `menu:close:after_clear` shows clean drag context: `cover_start=None`, no strip poison.
2. **Every** reconcile reports matching HWND rects and `chrome_above=True`.
3. **Subprocess sync** runs on every close: `sync reason=menu:close:subprocess` and `menu:close:settle:subprocess`.
4. **No** `drift:heal` or `chrome pin` spam during hover — runaway did not recur.
5. **No** `[Sidebar paint]` storm tied to geometry fight (sidebar paints are normal playlist repaints, not the bug).
6. Intentional **strip drag** and **canvas drag** at session end logged normal reconciles at new stable anchors `(1038, 254)` → `(1203, 266)` without intermediate poison.

This is the expected “all green” signature going forward.

---

## Fullscreen regression (2026-07-06, fixed)

**Symptom:** Entering IV fullscreen with Win32 offload: chrome hidden behind canvas, wrong position when taskbar-focused, chrome/canvas misaligned after exit.

**Root cause:** During fullscreen enter, Qt briefly reports `live=(0, 0)` while `_stable_chrome_xy` still holds the windowed anchor (e.g. `(636, 202)`). `_maybe_heal_chrome_drift_once` treated that as drift and **pinned chrome back to the old stable** via `_reconcile_win32_dual_window`, while chrome had already resized to screen size. Geometry IPC also kept sending stale `x/y` on `event:Resize` because `position_sync=False` for event reasons.

**Log signature (bug):**

```
sync reason=event:Resize ... wh=(1920, 1080)
drift heal reason=event:Move live=(0, 0) stable=(636, 202)
reconcile hwnd qt=(636, 202) chrome_hwnd=(636, 202, 1920, 1080) canvas_hwnd=(636, 202, 635, 635)
```

**Fix (`iv_canvas_host.py`, `player_window.py`, `iv_canvas_surface.py`):**

1. Skip drift heal during `_subprocess_transition_active`, when dialog is fullscreen, or when hidden.
2. In `sync_geometry`, when fullscreen: always use live `x/y` and update `_stable_chrome_xy`.
3. `_reconcile_live_win32_geometry` — realign canvas HWND to chrome's current `frameGeometry` without stale pin.
4. Schedule live reconcile on `event:Resize` / `event:WindowStateChange`; run again at end of `_iv_finish_subprocess_geometry_transition`.
5. **Z-order:** In Win32 offload mode, subprocess canvas uses borderless `setGeometry` at screen size instead of Qt `WindowFullScreen` (which steals Z-order from chrome). Deferred `_schedule_deferred_chrome_stack` re-promotes chrome after geometry IPC settles.
6. **Pin toggle:** IV always-on-top pin calls `setWindowFlags` on chrome + subprocess canvas; canvas `show()` after flag change can land above chrome. `apply_image_viewer_always_on_top` → `_restack_iv_chrome_above_canvas`; `sync_geometry` also schedules deferred stack when `pinned` flips. Repeated toggles could leave the canvas in `HWND_TOPMOST` — stack now clears canvas topmost first and only topmost-promotes chrome when pinned.

**Healthy fullscreen signature:**

```
reconcile_live reason=transition:finish xy=(0, 0) wh=(1920, 1080)
reconcile hwnd qt=(0, 0) chrome_hwnd=(0, 0, 1920, 1080) canvas_hwnd=(0, 0, 1920, 1080) chrome_above=True
```

---

## Investigation timeline (for future agents)

1. **Initial theory:** Win32 HWND desync after menu topmost restack → partial reconcile + pin-on-hover.
2. **Pin bandaid:** Reduced flash but did not fix root cause; fighting a hidden mover.
3. **Strip-drag guard:** Blocked ghost offset moves; bug persisted in another path.
4. **Geometry pause bug:** Reconcile looked successful in logs but subprocess never received IPC.
5. **Drag ctx breakthrough:** `cover_start=(948, 463)` with `cover_drag=False` implicated main-process `ZoomableImageViewer` window-drag.
6. **Final fix:** Disable/clear cover window-drag in offload + complete menu-close heal + optional one-shot drift heal.

---

## What not to do

- **Do not** rely on click-shield synthetic clicks or artificial chrome clicks as the primary heal.
- **Do not** reintroduce per-frame `chrome pin` on `pointer_move` / `event:Move` as the main fix—it hides symptoms and causes flashing.
- **Do not** assume matching `reconcile hwnd` lines alone mean success; confirm `menu:close:subprocess` sync and `cover_start=None`.

---

## Related docs

- [IV_CANVAS_SUBPROCESS_HANDOFF.md](IV_CANVAS_SUBPROCESS_HANDOFF.md) — architecture, IPC, autohide
- [IMAGE_VIEWER_PERFORMANCE_IMPROVEMENTS.md](IMAGE_VIEWER_PERFORMANCE_IMPROVEMENTS.md) — broader IV perf context
- `tests/test_iv_canvas_geometry_debug.py` — regression tests for geometry debug and menu-close sync
