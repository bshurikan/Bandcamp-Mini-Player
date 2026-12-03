# IV Canvas Subprocess — Agent Handoff

**Last updated:** 2026-07-04  
**Context:** Split the Image Viewer (IV) into two processes for performance: main process = UI chrome; subprocess = cover art + visual effects (shaders, particles). Both must behave as one synchronized window.

**Prior chat transcript:** `agent-transcripts/cd9b7320-d52a-4b4c-8527-95a02eb684d3/cd9b7320-d52a-4b4c-8527-95a02eb684d3.jsonl`

---

## Goal

Move heavy IV rendering (cover + viz) off the main Qt event loop into a dedicated subprocess while keeping:

- Chrome always above canvas (z-order)
- Shared geometry (move, resize, fullscreen)
- Always-on-top when pinned
- Autohide (player bar, modal window controls, playlist)
- Canvas drag hides **chrome only**; canvas stays visible
- Fullscreen enter/exit: **both** hidden until geometry settles (no flash)

---

## Architecture

```
┌─────────────────────────────────────────────────────────────┐
│  MAIN PROCESS                                               │
│  player_window.py  — host lifecycle, geometry, autohide     │
│  player_widgets.py — IV dialog, chrome panels, hotspots     │
│  iv_canvas_offload.py — transparent “hole”, IPC mirroring   │
│  iv_canvas_host.py — spawn subprocess, sync geometry, IPC    │
└───────────────────────────┬─────────────────────────────────┘
                            │ QLocalSocket JSON-line IPC
                            │ (modules/iv_canvas_ipc.py)
┌───────────────────────────▼─────────────────────────────────┐
│  SUBPROCESS (iv_canvas_main.py)                             │
│  iv_canvas_surface.py — cover + viz window                  │
│  iv_canvas_viz_engine.py — particles/shaders render loop      │
└─────────────────────────────────────────────────────────────┘
```

### Key files

| File | Role |
|------|------|
| `modules/iv_canvas_ipc.py` | Message types: `geometry`, `geometry_report`, `canvas_drag_begin/end`, `pointer_move`, `cover`, `playback`, `settings`, `palette`, `loading`, `close`, `ready` |
| `modules/iv_canvas_host.py` | `IvCanvasSubprocessHost`: spawn, connect, `sync_geometry`, handle subprocess messages |
| `modules/iv_canvas_main.py` | Subprocess entry point |
| `modules/iv_canvas_surface.py` | Subprocess window: `apply_geometry`, cover widget, pointer relay |
| `modules/iv_canvas_viz_engine.py` | Viz/particle rendering in subprocess |
| `modules/iv_canvas_offload.py` | Main-process: open transparent center hole, mirror pixmap/settings/playback to host |
| `modules/player_window.py` | `_start/_stop_iv_canvas_subprocess`, geometry transitions, autohide layer raising, canvas-drag chrome suppress |
| `modules/player_widgets.py` | IV dialog build, autohide hotspots, fullscreen toggle, pointer relay filter |
| `modules/widgets.py` | `ZoomableImageViewer` canvas drag → IPC callbacks |
| `tests/test_iv_canvas_ipc.py` | IPC encode/decode + message shape tests (5 tests, all passing) |

---

## Settings

```json
{
  "image_viewer_canvas_subprocess": true,
  "image_viewer_canvas_subprocess_debug": "off"
}
```

**Debug modes** (`image_viewer_canvas_subprocess_debug`):

| Value | Behavior |
|-------|----------|
| `"off"` | Normal split: chrome in main, canvas in subprocess |
| `"canvas_only"` | Subprocess canvas only; main dialog hidden (debug canvas window) |
| `"chrome_only"` | Main chrome only; no subprocess canvas (debug chrome UI) |

Temp session data: `%TEMP%/beni_iv_canvas/<session_id>/` (cover pixmap path, etc.)

---

## IPC flow (critical paths)

### Main → subprocess

- **`geometry`** — position, size, fullscreen, pinned, **`visible`**
  - `visible=False` during fullscreen transition (`_subprocess_transition_active`)
  - `visible=True` during canvas user drag (`_canvas_user_drag_active`) even if chrome suppressed
  - Otherwise `visible=dialog.isVisible()`
- **`cover`**, **`cover_transform`**, **`settings`**, **`palette`**, **`playback`**, **`loading`**

### Subprocess → main

- **`ready`** — subprocess connected; host calls `sync_geometry` + `_on_iv_canvas_host_ready`
- **`geometry_report`** — user moved/resized canvas window; mirrors onto main dialog
- **`canvas_drag_begin` / `canvas_drag_end`** — hide/show chrome only (see below)
- **`pointer_move`** — global cursor for autohide hit-testing when canvas has focus

---

## Canvas drag (chrome-only hide)

**Problem (user-reported):** Hiding the whole dialog on drag also hid the subprocess canvas because `sync_geometry` used `visible=dlg.isVisible()`.

**Current fix (2026-07-04):**

1. **`iv_canvas_host._on_subprocess_canvas_drag_begin`**
   - Sets `_canvas_user_drag_active = True`
   - Calls `player_window._suppress_iv_chrome_for_canvas_drag(dlg)` — does **not** `dlg.hide()`
   - `sync_geometry(..., skip_chrome_raise=True)` with `visible=True`

2. **`player_window._suppress_iv_chrome_for_canvas_drag`**
   - Sets dialog `windowOpacity(0)` + `WA_TransparentForMouseEvents`
   - Hides chrome widgets (controls, modal, playlist, hotspots)
   - Saves per-widget visibility in `dlg._iv_chrome_drag_saved_visibility`

3. **`player_window._restore_iv_chrome_after_canvas_drag`**
   - Restores opacity + mouse events
   - Re-shows widgets that were visible before drag
   - Calls `_raise_iv_autohide_layers(dlg)`

4. **`sync_geometry` visibility logic** (`iv_canvas_host.py` ~408–413):
   ```python
   if _subprocess_transition_active: visible = False
   elif _canvas_user_drag_active: visible = True
   else: visible = dlg.isVisible()
   ```

**Reverted approach:** IPC `window_drag` to move chrome from subprocess — did not improve lag; canvas moves natively again.

---

## Fullscreen transition (hide until settled)

**Problem:** Chrome flashed before canvas settled on enter/exit fullscreen.

**Current fix:**

- **`player_window._iv_begin_subprocess_geometry_transition`**
  - Sets `host._subprocess_transition_active = True`
  - Hides dialog, syncs geometry (`visible=False` for both)

- **`player_window._iv_finish_subprocess_geometry_transition(delay_ms=130)`**
  - Syncs while still hidden
  - After delay: clears transition flag, `dlg.show()`, sync again, `_raise_iv_autohide_layers`

- **`player_widgets.toggle_fullscreen`**
  - Calls begin transition before `setWindowState`
  - Skips redundant `dialog.hide()` when `_iv_canvas_offload_active` (begin already hid)
  - Finish uses `delay_ms=130` (was 90)

**User feedback:** Flash may still occur — verify with subprocess enabled; may need longer delay or defer `_finish_enter_fullscreen` layout work until after finish.

---

## Autohide + hotspots

Autohide must work in split mode because the canvas subprocess relays `pointer_move` and an event filter in `player_widgets.py` (`_IvAutohidePointerRelayFilter`) hit-tests chrome regions.

### Hotspot style (all three)

```python
_IV_AUTOHIDE_HOTSPOT_STYLE = "background-color: rgba(0, 0, 0, 0.004); border: none;"
```

Nearly invisible but still hit-testable on Windows.

### Sync helpers (registered on `_image_viewer_controls`)

| Key | Purpose |
|-----|---------|
| `_sync_player_autohide_hotspot` | Hide hotspot when player controls visible or autohide off |
| `_sync_modal_autohide_hotspot` | Hide hotspot when modal controls visible or autohide off |
| `_sync_playlist_hotspot_interactivity` | Hide hotspot when playlist visible, closed, or autohide off |

**Rule:** Hotspots must **never** sit on top of visible controls — they were blocking modal window buttons (close, fullscreen, pin, etc.) when opaque/black.

### `_raise_iv_autohide_layers` (`player_window.py`)

- Raises dialog + chrome above canvas
- Updates hotspot positions via `_update_*_hotspot_position`
- Calls all three `_sync_*` helpers (does **not** blindly `show()` all hotspots anymore)

### User-verified status (last feedback round)

| Feature | Status |
|---------|--------|
| Always-on-top (pinned) | ✅ Works |
| Player autohide | ✅ Works |
| Playlist autohide hotspot | ✅ Works |
| Modal autohide / window controls visible | ⚠️ Was broken (hotspot covering controls); fix applied, **needs re-test** |
| Canvas drag hides canvas too | ⚠️ Fix applied (chrome suppress, not dialog hide); **needs re-test** |
| Fullscreen flash | ⚠️ Partial fix (130ms transition); **needs re-test** |

---

## Activation lifecycle

1. IV opens → `player_window._start_iv_canvas_subprocess(dialog)` if setting enabled
2. `iv_canvas_offload.activate_iv_canvas_offload(...)` — opens transparent hole, marks `dialog._iv_canvas_offload_active = True`
3. Host spawns `iv_canvas_main.py`, connects via `QLocalSocket`
4. On `ready`: mirror cover pixmap, settings, playback; `sync_geometry`
5. IV closes → `_stop_iv_canvas_subprocess`, `deactivate_iv_canvas_offload`

Connect failure → falls back to in-process rendering (`deactivate_iv_canvas_offload`).

---

## Debugging tips for next agent

1. **Isolate chrome vs canvas:** Set debug to `"chrome_only"` or `"canvas_only"`.
2. **Log channel:** `bandcamp.iv_canvas` logger in offload/host modules.
3. **Geometry sync:** Watch debug lines `IV canvas geometry ... vis=...` in host.
4. **Autohide in split mode:** Requires fullscreen **or** `_iv_canvas_offload_active` for pointer relay filter to run (`player_widgets.py` ~383–388).
5. **Modal controls parent:** `modal_controls_container` is child of `image_label`; `modal_hotspot_widget` is child of `dialog` — position via `mapTo(dialog, ...)`.

---

## Known issues / remaining work

1. **Re-test all user-reported items** after latest fixes (canvas drag, modal controls, fullscreen flash).
2. **Modal autohide with autohide OFF** — controls should always show; hotspot must stay hidden. Confirm `_sync_modal_autohide_hotspot` runs on startup (`initial_modal_setup`).
3. **Fullscreen exit** — `_relayout_after_exit_fullscreen` at 150ms then finish at 130ms; timing interaction may need tuning.
4. **Tests** — only IPC unit tests exist; no integration tests for host/subprocess or autohide.
5. **Performance** — user reported agent/session performance degraded; no code change implied, but profile subprocess viz FPS guards if stutter persists.

---

## Do NOT (user preferences)

- Do not create git commits unless explicitly asked
- Do not re-introduce IPC `window_drag` for canvas move (tried, reverted)
- Keep chrome visible while dragging **chrome**; only canvas drag hides chrome
- Hotspots should stay invisible (not debug black blocks)

---

## Quick test checklist

- [ ] Open IV with `image_viewer_canvas_subprocess: true`
- [ ] Pin window — both layers stay on top; chrome above canvas
- [ ] Drag canvas by cover — canvas stays visible, chrome hidden until release
- [ ] Player autohide — hover bottom reveals bar; hotspot invisible
- [ ] Open playlist + autohide — playlist hotspot works, invisible
- [ ] Modal autohide ON — hover top-right reveals close/fullscreen/pin
- [ ] Modal autohide OFF — window controls always visible, not blocked
- [ ] Enter/exit fullscreen — no flash of misplaced chrome or canvas
- [ ] `python -m pytest tests/test_iv_canvas_ipc.py -q`

---

## Related symbols (grep anchors)

```
_iv_canvas_host
_iv_canvas_offload_active
IvCanvasSubprocessHost
_suppress_iv_chrome_for_canvas_drag
_restore_iv_chrome_after_canvas_drag
_iv_begin_subprocess_geometry_transition
_iv_finish_subprocess_geometry_transition
_raise_iv_autohide_layers
_on_iv_canvas_pointer_move
_IvAutohidePointerRelayFilter
_canvas_user_drag_active
_subprocess_transition_active
```
