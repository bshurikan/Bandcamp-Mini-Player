# Session notes — 2026-06-08

Reference for work on **startup loading overlay**, **frame border visibility**, **startup performance polish**, and **debug vs release launcher behavior** in Beni's Bandcamp Player.

Related docs: [STARTUP_AND_TIMERS.md](STARTUP_AND_TIMERS.md), [STARTUP_OVERLAY_IMPROVEMENT.md](STARTUP_OVERLAY_IMPROVEMENT.md), [loading-overlay-flash-fix.md](loading-overlay-flash-fix.md).

---

## Goals

1. Fix startup **border blink** synchronized with loading tips / fade-in.
2. Keep the **1px frame stroke visible** during opaque startup load (border in front of overlay).
3. Preserve correct z-order after startup: **transparent overlay → border behind**; **opaque overlay → border in front**.
4. Reduce redundant startup work and lighten overlay repaint load without drastic architectural changes.
5. Restore **startup tip toasts** after overlay animation changes.

---

## Loading overlay + border rules (product)

| Scenario | Overlay | Border stroke |
|----------|---------|---------------|
| Startup load | Fully opaque (hides unset UI) | **In front** of overlay |
| Normal URL load (default) | Transparent (`transparent_overlay` setting) | **Behind** overlay (visible through fill) |
| URL load with transparency off | Opaque | **In front** of overlay |

Implementation: `_raise_player_frame_outline_overlay()` in `modules/player_window.py`.

- Transparent effective overlay: `overlay.raise_()` then `ol.stackUnder(overlay)`.
- Opaque (or no overlay): `ol.raise_()` above overlay when overlay is visible.

After overlay hides, `_raise_player_frame_outline_overlay()` runs so the border returns to normal stacking.

---

## Border blink — root cause and fix

### Symptoms

- Border appeared at first paint, then **blinked or disappeared** for the rest of startup load.
- Blink often aligned with **fade-in @ 50ms** or **first URL load @ 300ms**.

### Causes found

1. **Redundant z-order / geometry at 50ms** — `apply_frameless_mode()` scheduled `apply_rounded_corners` at 50ms while startup already applied the window mask synchronously at **25ms** (geometry pin). Duplicate sync repainted the frame on the fade tick.
2. **Unnecessary `QGraphicsOpacityEffect` at opacity 1.0** on opaque overlay — extra compositing layer on first visible frame.
3. **`loading_overlay.raise_()` without a matching frame restack** — e.g. at `load_url` @ 300ms, overlay moved above frame; a later attempted fix using `_startup_frame_zorder_settled` **skipped** frame re-raise and left the border **hidden under opaque overlay** (regression).
4. **650px geometry pin @ 25ms** — window grew from 640→650; overlay and frame had to pin after `apply_mini_mode` (this part is required; blink was from re-stack/repaint, not from pin itself).

### Fixes applied (`modules/player_window.py`)

| Change | Purpose |
|--------|---------|
| `_sync_player_frame_outline_geometry()` geometry dedup | Skip `setGeometry` when rect unchanged |
| `apply_overlay_transparency(force_opaque=True)` removes graphics effect instead of opacity-1.0 effect | Fewer compositing flashes |
| `apply_rounded_corners()` early return during startup when mask key unchanged | Skip redundant 50ms sync |
| `_defer_apply_rounded_corners_until_startup_pin` | Do not schedule 50ms corners from `apply_frameless_mode` when startup will pin @ 25ms |
| Centralized `_raise_player_frame_outline_overlay()` after any overlay stack change | Opaque = frame on top; transparent = frame under |
| Re-raise frame in `_hide_loading_overlay_immediate()` and Qt `fade_in_page()` when overlay hides | Border correct after load |
| Removed `_startup_frame_zorder_settled` skip | Was causing border to stay hidden after `load_url` |

---

## Startup overlay geometry (bottom gap + title bar)

Earlier in the same effort (see conversation / prior commits):

- **Bottom gap:** Regular mode final height is **650px** (`REGULAR_MODE_WINDOW_HEIGHT`); window started at 640px. Fix: run `_startup_regular_mode_geometry_fn` synchronously at **25ms** and refresh overlay after `show()`.
- **Title bar:** Overlay geometry uses central-widget inset + `_title_bar_height_for_mode_layout()` so the overlay does not cover the custom title bar; title bar is raised above overlay in `update_loading_overlay_geometry()`.

Key helpers:

- `_startup_refresh_loading_overlay_geometry()`
- `_startup_chrome_layout_pinned` — set `True` at 25ms after mode apply; skips redundant 80ms overlay pass when already pinned.

---

## Phase 1 — Startup cleanup

**Files:** `modules/player_window.py`

### Album palette hydrate deduped

- `__init__` hydrates album colors for pending URL and sets `_startup_album_palette_hydrated = True`.
- `deferred_init` skips duplicate `_maybe_hydrate_album_colors_from_cache_for_startup_url` unless that flag is missing (fallback).

### Collapsed pre-show overlay setup

Pre-show (`deferred_init`) now:

- Sets loading state, tips, startup animation profile, shows overlay, applies opaque transparency, raises frame.
- Does **not** call `update_loading_overlay_geometry()` or `processEvents()` before main window `show()`.

Post-show: one `_startup_refresh_loading_overlay_geometry()`; full pin again at **25ms**.

### Startup `load_url` fast path

When `_startup_load_overlay_already_prepared()` (startup load + overlay visible + chrome pinned):

- `_restack_startup_load_overlay_lightweight()` — geometry + z-order + hide floating chrome only.
- Skips re-show, tip reset, `processEvents`, playlist repaint storm, transparency re-apply.

### Deferred corners

- `_defer_apply_rounded_corners_until_startup_pin = True` in `__init__`.
- Cleared in `_startup_apply_initial_mode_and_buttons` after synchronous `apply_rounded_corners` at 25ms.
- Non-Qt startup path also calls `apply_rounded_corners()` once when clearing the flag.

### 80ms post-mode timer (Qt path)

When chrome is pinned at 25ms, mini-mode button updates run **inline**; the extra **80ms** `_startup_post_mode_layout_pass` timer is not scheduled for that path.

---

## Phase 2 — Lighter overlay animation during startup

**Files:** `modules/widgets.py` (`AnimatedLoadingOverlay`), `modules/player_window.py`

### New overlay API

| Method | Role |
|--------|------|
| `set_startup_animation_profile(enabled, defer_repaint=False)` | **30fps** (`33ms`) + `CoarseTimer` during startup; restores **60fps** + `PreciseTimer` when disabled |
| `begin_startup_visible_animation()` | Starts repaint driver at **window fade-in (50ms)** instead of pre-show `showEvent` while window opacity is still 0 |

### Wiring

- `deferred_init`: `set_startup_animation_profile(True, defer_repaint=True)` before overlay `show()`.
- `_fade_in_window`: calls `begin_startup_visible_animation()`.
- `_restore_loading_overlay_animation_profile()` @ startup scheduler **~500ms** (`_startup_complete`).

Spinner animation remains **wall-clock driven** (`_advance_anim_from_clock`) so angle stays correct when the main thread stalls; Phase 2 reduces timer pressure and avoids invisible repaints before fade.

---

## Startup tips (toasts) regression + fix

### Regression

Phase 2 deferred repaint + `hideEvent` on `AnimatedLoadingOverlay` cleared tip state (`_show_tips`, `_loading_tip_message`) on **transient hide** during layout @ 25ms, before `begin_startup_visible_animation()` @ 50ms. Tips never repainted.

Also: re-seed logic initially gated on `_is_startup_load`, which is only set when `load_url` runs @ **300ms** (too late for 50ms fade).

### Fix (`modules/widgets.py` + `modules/player_window.py`)

- **`hideEvent`:** If `is_loading` and tips were enabled, preserve tip session; only stop repaint timer.
- **`begin_startup_visible_animation()`:** Re-seed tips when loading during startup scheduler (not only `_is_startup_load`).
- **`_startup_refresh_loading_overlay_geometry()` @ 25ms** and **`_restack_startup_load_overlay_lightweight()`:** call `set_show_tips(True)` again.

Tips source: `LOADING_OVERLAY_TIPS` in `modules/widgets.py` (see `modules/~Where to Find Defaults and Startup Toasts.txt`).

---

## Hitch reduction (post Phase 1+2)

| Change | Rationale |
|--------|-----------|
| Removed `QApplication.processEvents()` after `apply_mini_mode` @ 25ms | Forced extra sync repaints mid-hitch |
| Playlist creation timer **600ms → 850ms** (`_schedule_startup_playlist_creation`) | Lands after **400ms** full theme pass instead of overlapping it |

### Startup scheduler timeline (unchanged structure)

| ms | Step |
|----|------|
| 25 | `_startup_apply_initial_mode_and_buttons` (mode, 650px pin, overlay refresh) |
| 50 | `_fade_in_window` + overlay visible animation |
| 100 | Detached playlist if needed |
| 150 | Present detached window |
| 300 | `load_url` (startup) |
| 400 | Full `_apply_theme_styles` |
| 500 | `update_playlist_display`; `_startup_complete` |
| ~850 from fade | `_startup_create_playlist_if_needed` (via `_fade_in_window` defer path) |

---

## Debug vs `App_Launch.bat` — why hitch count differs

| Launcher | `DEBUG` | `LIGHT_DEBUG` | Console |
|----------|---------|---------------|---------|
| `App_Launch.bat` | 0 | 0 | INFO |
| `App_Launch_Debug (Full Debug Logging).bat` | 1 | 0 | DEBUG (all modules) |
| `~App_Launch_Debug (Light).bat` | 1 | 1 | DEBUG with noisy modules capped at INFO |

Full DEBUG adds **main-thread log formatting** on the same startup phases (theme perf, playlist viewport setup, per-track lines, interceptor, Qt warnings). Console uses a queue listener, but building messages still costs CPU on the UI thread.

**Typical perceived hitches (INFO):** ~2 — WebEngine init + bundled theme/layout/load work.

**Typical perceived hitches (full DEBUG):** ~4 — same phases, plus logging tax; not separate functional work.

For day-to-day dev profiling, prefer **`~App_Launch_Debug (Light).bat`**. Use **`App_Launch.bat`** to judge real user feel.

---

## Key symbols (quick reference)

| Symbol | File |
|--------|------|
| `_raise_player_frame_outline_overlay` | `player_window.py` |
| `_PlayerFrameOutlineOverlay` | `player_window.py` |
| `_startup_refresh_loading_overlay_geometry` | `player_window.py` |
| `_startup_load_overlay_already_prepared` / `_restack_startup_load_overlay_lightweight` | `player_window.py` |
| `_defer_apply_rounded_corners_until_startup_pin` | `player_window.py` |
| `apply_overlay_transparency` | `player_window.py` |
| `AnimatedLoadingOverlay.set_startup_animation_profile` | `widgets.py` |
| `AnimatedLoadingOverlay.begin_startup_visible_animation` | `widgets.py` |
| `LOADING_OVERLAY_TIPS` | `widgets.py` |

---

## Possible follow-ups (not implemented)

| Idea | Notes |
|------|-------|
| Defer playlist build until overlay hides | User cannot see sidebar under opaque startup load; would remove a startup hitch |
| Shift full theme from 400ms to after overlay hide | Theming vs perceived load time trade-off |
| `LIGHT_DEBUG` as default for full debug bat | Already available via `~App_Launch_Debug (Light).bat` |
| Structural: defer `RegularPlayerWidget` / WebEngine | High risk; previously caused regressions |

---

## Manual test checklist

- [ ] Startup with pending URL: opaque overlay, **tips visible**, **border visible** for entire load, no blink at fade-in.
- [ ] After load: border still correct; UI themed.
- [ ] Normal URL change (transparent overlay default): border visible through overlay.
- [ ] Settings: transparent overlay off → opaque load with border in front.
- [ ] `App_Launch.bat` vs full debug launcher: debug feels heavier but tips/border behavior identical.
