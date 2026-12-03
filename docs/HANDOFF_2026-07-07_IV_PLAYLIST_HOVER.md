# IV Chrome Hover — Playlist Handoff

_Last updated: 2026-07-07. **Player chrome: FIXED.** IV playlist hover: STILL BROKEN._

Handoff for the next agent continuing the Image Viewer (IV) hover bug in dual-HWND subprocess offload mode.

---

## 1. Symptom & repro

**Environment:** Windows, IV canvas subprocess offload ON, `BANDCAMP_IV_GEOMETRY_DEBUG=1` helpful.

**Repro:**
1. Open Image Viewer (click cover art).
2. Open any IV menu (fan, settings, album, track, viz, etc.).
3. Dismiss menu by **clicking the canvas** (not chrome).
4. Move mouse over IV chrome.

**Expected:** Hover highlights on controls under cursor.

**Actual (current):**
- **Player transport / top-row / modal buttons:** hover works (fixed 2026-07-07).
- **IV playlist sidebar** (`image_viewer_playlist_sidebar`, album list + tracks tabs): hover still broken. User may see **one** row briefly highlight when sliding from canvas, then hover appears stuck until leaving chrome entirely. Clicks still work.

**Scope:** Only after **menu open + canvas dismiss**. Normal IV use without that sequence is fine.

---

## 2. What fixed the player (do NOT revert)

Root cause for buttons: native `QPushButton:hover` and QSS dynamic properties (`setProperty` + `unpolish/polish`) **do not repaint** on IV chrome after canvas menu dismiss in dual-HWND mode. Geometry detection was already correct; painting was not.

### Solution that worked

**File:** `modules/player_widgets.py` — `_IVChromeManualHoverTracker`

1. On register: snapshot `btn._iv_hover_base_stylesheet`, accent, radius.
2. On hover enter: `btn.setStyleSheet(base + appended border rules)` via `_iv_manual_hover_active_stylesheet()`.
3. On hover leave: restore base stylesheet.
4. Pick **one** button under cursor (`widgetAt` walk, then smallest containing rect).
5. Disable controls `QGraphicsOpacityEffect` when opacity ≥ 0.999 (`_iv_ensure_controls_direct_paint`).
6. Call `repaint()` after stylesheet change.

**File:** `modules/widgets.py` — `AnimatedPlayButton.paintEvent`

- Draw accent ring when `btn._iv_manual_hover_on` (QSS border unreliable on this widget).

**File:** `modules/player_window.py` — `_apply_image_viewer_theme()`

- Calls `iv_refresh_manual_hover_button_bases(dlg, accent_hex=...)` after theme reapply.

### Supporting infra (still relevant for playlist)

| Piece | File |
|---|---|
| Post-menu pending flag + poll | `mark_iv_post_menu_hover_fixup_pending`, `_iv_poll_post_menu_hover_fixup` in `player_widgets.py` |
| Menu session end hooks | `modules/iv_canvas_menu_shield.py` |
| Canvas dismiss path | `modules/iv_canvas_host.py` |
| Offload start/stop polling | `modules/iv_canvas_offload.py` → `iv_manual_hover_offload_started/stopped` |
| Canvas pointer relay | `player_window._on_iv_canvas_pointer_move` → poll fixup + tracker `sync_at_global` |
| Chrome roots for under-cursor checks | `_iv_chrome_widget_roots()` includes `controls_widget`, `modal_controls_container`, **`playlist_widget`** |

---

## 3. Why playlist is different

Playlist rows are **not `QPushButton`s**. Hover is driven by Qt item views:

| Widget | Delegate | Hover signal |
|---|---|---|
| Album list tab | `PlaylistItemDelegate` | `option.state & QStyle.StateFlag.State_MouseOver` in `paint()` |
| Tracks tab | `TracklistDelegate` | Same pattern (`playlist.py` ~8188) |

Delegates paint hover fill/outline based on **`State_MouseOver`** supplied by Qt when the viewport dispatches mouse move / hover events. After canvas menu dismiss, that state **stops updating** for IV chrome (same class of bug as button `:hover`), even though **clicks** still reach the list.

The manual button tracker **does not register** list widgets or rows — only `QAbstractButton` instances.

**IV playlist setup** (`player_widgets.py` ~19270):
- `image_viewer_playlist_sidebar` = `PlaylistSidebar` with `_is_image_viewer_playlist = True`
- Parent panel: `IVChromePanelWidget` stored as `_image_viewer_controls['playlist_widget']`
- Delegates: `PlaylistItemDelegate(..., transparent_background=True)` on `list_widget`; `TracklistDelegate(transparent_background=True)` on `tracklist_widget`
- Styling: `apply_image_viewer_playlist_styles_legacy()` only (see `docs/IMAGE_VIEWER_PLAYLIST_STYLING.md`)

---

## 4. Recommended next steps (playlist)

Mirror the button fix at the **delegate / viewport** layer — do **not** try `setStyleSheet` on rows.

### A. Manual hover row tracker (preferred)

1. Extend `_IVChromeManualHoverTracker` **or** add `_IVPlaylistManualHoverTracker` in `player_widgets.py`.
2. Track active `QListWidget` (album `list_widget` vs tracks `tracklist_widget` depending on visible tab).
3. On `sync_at_global(g)` when cursor is over playlist chrome:
   - Map `g` → viewport local → `indexAt(local)`.
   - Store `list_widget._iv_manual_hover_row = row` (or `-1` if none).
4. On row change: `viewport.update()` (or `update(index)` if available).
5. In `PlaylistItemDelegate.paint()` and `TracklistDelegate.paint()`:
   ```python
   manual_row = getattr(vw, "_iv_manual_hover_row", None)
   is_hovered = bool(option.state & QStyle.StateFlag.State_MouseOver)
   if manual_row is not None and int(manual_row) == index.row():
       is_hovered = True
   ```
   Only enable manual override when `getattr(dlg, "_iv_canvas_offload_active", False)` and optionally post-menu pending flag is set — or always under offload for simplicity.
6. Register playlist viewports on offload start; clear `_iv_manual_hover_row` on leave / menu / offload stop.
7. Hook same post-menu path: `mark_iv_post_menu_hover_fixup_pending` already runs; ensure playlist sync runs from `_on_iv_canvas_pointer_move` and `_IVChromeManualHoverTracker.eventFilter` on `playlist_widget`.

### B. Synthetic hover events (fallback)

Send `QHoverEvent` / `QMouseEvent(MouseMove)` to the list viewport at mapped position after menu dismiss. This was **less reliable** for buttons; prefer delegate manual row if possible.

### C. Both tabs

Fix **album list** and **tracks** tab — user may use either. `PlaylistSidebar` exposes both widgets.

### D. Debug logging

Reuse `bandcamp.iv_canvas` logger with `[IV hover]` prefix:
```python
[IV hover] playlist row=4 manual=True g=(x,y) widget=list_widget
```

---

## 5. Key files

| File | Role |
|---|---|
| `modules/player_widgets.py` | `_IVChromeManualHoverTracker`, post-menu fixup, IV playlist creation |
| `modules/playlist.py` | `PlaylistItemDelegate`, `TracklistDelegate`, `PlaylistSidebar.apply_image_viewer_playlist_styles_legacy` |
| `modules/iv_canvas_menu_shield.py` | `iv_overlay_session_end` → hover refresh |
| `modules/iv_canvas_host.py` | Canvas click menu dismiss |
| `modules/iv_canvas_offload.py` | Offload active flag |
| `modules/player_window.py` | `_on_iv_canvas_pointer_move`, `_apply_image_viewer_theme` |
| `docs/IMAGE_VIEWER_PLAYLIST_STYLING.md` | Why IV playlist uses legacy transparent styling |

---

## 6. Test plan

1. Debug runner with helper + `BANDCAMP_IV_GEOMETRY_DEBUG=1`.
2. Open IV, toggle playlist panel visible (album list button).
3. Repro: menu → canvas dismiss → hover album rows (current album outline + hover fill).
4. Switch to Tracks tab; repeat hover test.
5. Confirm player buttons **still** hover after playlist fix.
6. Theme/URL change: hover still works on buttons (regression check for `iv_refresh_manual_hover_button_bases`).

---

## 7. Prior conversation

Full transcript: `agent-transcripts/04247d98-63e3-43f3-911f-dcf18cb02a4/04247d98-63e3-43f3-911f-dcf18cb02a4.jsonl`

Search keywords: `IV hover`, `_IVChromeManualHoverTracker`, `manual btn=`, `post_menu`, `State_MouseOver`, `image_viewer_playlist`.

---

## 8. Out of scope (unless user asks)

- Main window / nano playlist (only IV playlist reported broken after this fix).
- Z-order / HWND restack-only approaches (confirmed `chrome_above=True`; not root cause).
- Activation / `SetForegroundWindow` on hover (caused recursion; reverted).
