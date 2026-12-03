# Session notes — 2026-05-28

Reference for work on **startup smoothness**, **volume popup theming**, and **track notification buttons** in Beni's Bandcamp Player.

---

## 1. Startup coalescing (first pass)

**Goal:** Remove duplicate work in the first second after show without changing the flow (regular mode still loads first, then saved mini/micro/nano after page load).

**File:** `modules/player_window.py`

### Theme — skip duplicate player QSS

- When startup will run the heavy theme path (`_startup_full_theme_pass_pending` or `_startup_skip_heavy_regular_theme`), the **100 ms** `_startup_regular_player_theme_timer` → `regular_player_widget.apply_theme_styles` is **not** scheduled.
- Full player styling still runs once via `_finish_startup_heavy_regular_theme` (~400 ms light pass + 220 ms defer ≈ 620 ms).
- If that deferred path is not active (e.g. pre-show theme failed), the 100 ms timer remains as fallback.

**Helpers added:**

- `_startup_will_defer_regular_player_theme_to_heavy_pass()`
- `_schedule_player_widget_keyboard_nav_focus()` — coalesced 0 ms pass; flag `_player_widget_keyboard_nav_focus_applied`

### Window size — fewer resize passes on startup

- During `_mm_startup`: no `QApplication.processEvents()` after initial `resize(650)`; no `QTimer.singleShot(0, _apply_regular_mode_window_size)`.
- **80 ms** geometry callback calls `_apply_regular_mode_window_size(startup=True)` — single pass without `processEvents` / 20 ms phase-2 timer.
- `_ensure_window_on_screen()` deferred to that 80 ms pass.

### Keyboard focus

- No immediate `_set_pushbutton_keyboard_nav_focus(regular_player_widget)` after widget creation; uses coalesced scheduler instead (main window `showEvent` still handles shell controls).

**Result:** No reported regressions; user noted smoother startup.

---

## 2. Startup coalescing (second pass — Tier A)

**Goal:** Merge overlapping timers at ~70–80 ms and skip one redundant shuffle sync.

**File:** `modules/player_window.py`

### Single 80 ms layout pass

Replaced:

- **70 ms** `_startup_finalize_initial_mode_ui` (buttons + overlay geometry)
- **80 ms** `_startup_overlay_geometry_sync_timer`

With one callback:

- `_schedule_startup_post_mode_layout_pass()` → `_startup_post_mode_layout_pass()` @ **80 ms**
  1. `update_mini_mode_button()` / `update_mini_mode_menu_text()`
  2. `_startup_refresh_loading_overlay_geometry()`
  3. Registered regular-mode geometry + `_apply_regular_mode_window_size(startup=True)` via `_startup_regular_mode_geometry_fn`

### Regular mode geometry

- Startup no longer schedules its own `_startup_regular_mode_geometry_timer`; sets `_startup_regular_mode_geometry_fn` for the unified pass.
- Skips immediate `_schedule_update_player_section_position()` during startup (80 ms pass schedules it).

### Shuffle/repeat

- Skips **100 ms** `_sync_shuffle_repeat_buttons` during startup when heavy theme will sync them (~620 ms).

**Init flag:** `_startup_regular_mode_geometry_fn = None`

---

## 3. Remaining startup hitch (known, accepted)

After geometry stabilizes with the loading overlay, there can still be a brief stick/freeze in the **first second** (likely WebEngine + overlay/CSS), then smooth playback. User is OK with this; further wins would need structural changes (e.g. deferring `RegularPlayerWidget` construction), which previously regressed.

### Further startup ideas (not implemented)

| Tier | Idea | Risk |
|------|------|------|
| B | Gate 100 ms / 500 ms cover+tracklist timers on `_mm_startup` (page load handles them) | Timing on fast cache loads |
| B | Coalesce floating-chrome refreshes after saved-mode switch post-load | Z-order / WebEngine |
| C | Defer / lazy `RegularPlayerWidget` | Previously regressed |

**Pattern that worked:** one canonical pass, delete the earlier duplicate — not broad deferrals.

---

## 4. Volume popup — pink accent (`#D8505B`) on Leather Temple

**Symptom:** Outline and slider fill looked pink (`#D8505B`) instead of accent `#c90d1c` on `Themes/Album/Leather_Temple_Carpenterbrut.css`.

**Cause:** `volume_popup_surface_colors()` and `VolumeSlider.paintEvent` used a **luminance contrast guard** that called `_lighten_hex(accent, 0.28)` when fill and track were too similar — which turns `#C90D1C` into ~`#D8505B`.

**Files:** `modules/utils.py`, `modules/widgets.py`, `modules/player_window.py` (`_apply_volume_popup_theme`)

### Fix evolution

1. **Do not mutate accent** for slider fill; adjust track only.
2. **Dual contrast:** track must separate from both popup bg and fill (not only fill).
3. **Tinted track:** build track via `popup_bg` → `accent` **linear mix** (no `_lighten_hex` toward white / grey `progress_bar_groove_background` for volume).
4. **Border:** always `accent` (removed `_themed_panel_outline` fallback that muted borders on dark red).
5. **Bright light album shells** (e.g. Demon Tides `#EED021`): popup bg was forced to `#f5f5f5` when `bg_main` luminance &lt; 0.82 — fixed by using `bg_main` when luminance ≥ **0.62**.
6. **Accent ≈ popup** (yellow on yellow): track tints toward `text_primary` (e.g. black) via `text_hex` in `ensure_volume_slider_track_contrast()`.

### Key functions (`modules/utils.py`)

- `_volume_slider_track_readable()` — checks contrast vs fill and popup
- `_volume_slider_track_tint()` — mix popup + accent
- `ensure_volume_slider_track_contrast()` — scans mix ratios; never changes fill
- `volume_popup_surface_colors()` — popup shell, text, track, fill, border

**VolumeSlider:** uses pre-set `_track_bg` / `_fill_color` from theme apply; fallback calls `ensure_volume_slider_track_contrast` with `text_hex`.

---

## 5. Track notification — grey buttons on bright albums

**Symptom:** On native/light album themes (e.g. [Demon Tides](https://2mellomakes.bandcamp.com/album/demon-tides-original-soundtrack)), notification panel was yellow but link/settings/close buttons used fixed **`#e8e8e8`**.

**Cause:** `_apply_notification_theme_styles()` in `TrackChangeNotification` — any light theme (`bg_main` luminance &gt; 0.5) forced grey button faces.

**File:** `modules/widgets.py` (`TrackChangeNotification._apply_notification_theme_styles`)

### Fix

Same **0.62 luminance** threshold as volume popup:

- **Bright shells** (≥ 0.62): themed button — mix `bg_main` toward `text_primary` (e.g. yellow + black → gold), or `_darken_hex(bg_main)` if text isn’t contrasting enough.
- **Pale grey light themes:** still `#e8e8e8` / `#d0d0d0`.
- **Dark themes:** unchanged (`_lighten_hex` on `bg_main`).

Close button hover remains red (`#ff4444`).

---

## 6. Files touched (summary)

| File | Changes |
|------|---------|
| `modules/player_window.py` | Startup coalescing, `_apply_regular_mode_window_size(startup=)`, keyboard focus deferral, theme skip on startup |
| `modules/utils.py` | `volume_popup_surface_colors`, `ensure_volume_slider_track_contrast`, bright-light popup bg rule |
| `modules/widgets.py` | `VolumeSlider` paint path; notification button theming; imports `_mix_hex_linear` |

---

## 7. Testing checklist

### Startup

- [ ] Regular startup: window ~650px, no resize hitch
- [ ] Player themed by ~600–700 ms
- [ ] Tab/focus on transport after load
- [ ] Regular ↔ mini/micro after startup still normal

### Volume popup

- [ ] Leather Temple: fill + border `#c90d1c`, tinted maroon track (not pink/grey)
- [ ] Demon Tides / bright yellow: **yellow popup**, themed track, black or yellow fill per palette
- [ ] Light grey built-in theme: still readable (pale popup path if lum &lt; 0.62)
- [ ] Cyan/teal album themes: tinted track, not neutral grey

### Track notification

- [ ] Demon Tides: yellow panel, **gold/dark-yellow buttons** (not `#e8e8e8`)
- [ ] Dark album themes: buttons still slightly lifted from bg
- [ ] Close hover still red

---

## 8. Thresholds to tune (if needed)

| Constant | Location | Purpose |
|----------|----------|---------|
| `0.62` | `volume_popup_surface_colors`, notification buttons | Bright light shell → use `bg_main`, not white/grey |
| `0.82` / `#f5f5f5` | `volume_popup_surface_colors` | Only for **pale** light greys (lum &lt; 0.62) |
| `min_vs_fill` 0.16, `min_vs_popup` 0.09 | `ensure_volume_slider_track_contrast` | Slider track readability |
| Mix steps 0.10–0.42 (dark) / 0.18–0.50 (light) | `ensure_volume_slider_track_contrast` | Track tint strength |

---

## 9. Related theme file (example)

`Themes/Album/Leather_Temple_Carpenterbrut.css`:

```css
--bg-main: #360000;
--accent: #C90D1C;
--icon-default: #fa4408;
--text-primary: #fa4408;
```

Demon Tides-style native album: yellow `bg_main` (~`#EED021`), black text/icons, accent may match bg or black for controls depending on Bandcamp sampling.

---

*Generated for cross-machine reference. Branch/state: local edits on `modules/` as of 2026-05-28.*
