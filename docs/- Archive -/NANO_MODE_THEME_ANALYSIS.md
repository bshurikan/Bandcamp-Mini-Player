# Nano Mode vs Regular Mode – Theme Analysis

## Overview

Nano mode is a compact floating player window that appears when the main window is minimized (or when starting with "Start in nano mode"). This document compares nano mode with regular mode and describes how nano mode was made theme-aware to match regular mode.

---

## Architecture Comparison

| Aspect | Regular Mode | Nano Mode |
|--------|--------------|-----------|
| **Widget** | `RegularPlayerWidget` (in main window central widget) | `NanoPlayerWindow` (standalone `QDialog`, no parent) |
| **Location** | `player_window.py` creates it; UI in `player_widgets.py` | `nano_player.py` (single module for window + UI) |
| **Theme source** | `parent_window.get_palette()` | `parent_window.get_palette()` (main window is `parent_window`) |
| **Theme application** | `regular_player_widget.apply_theme_styles()` called from main `_apply_theme_styles()` | `nano_player_window.apply_theme_styles()` called from main `_apply_theme_styles()` |

---

## How Regular Mode Gets Themed

1. **Main window** `_apply_theme_styles()` (in `player_window.py`) gets `p = self.get_palette()` and then:
   - Applies tooltips, loading overlay, central widget, title bar, circular overlay buttons, **controls bar** (top nav), menu, playlist container, **playlist sidebar** (and its `apply_theme_styles()`), **regular_player_widget.apply_theme_styles()**, micro player, track notification, and tooltips again.

2. **Regular player widget** `apply_theme_styles()` (in `player_widgets.py`) uses the same palette to style:
   - Cover art area (`bg_raised`)
   - Player section background (`bg_main`, or semi-transparent in mini mode)
   - Tracklist (list + scrollbar with `accent`)
   - All control buttons (transparent, accent border on hover/checked)
   - Progress bar (groove from `_lighten_hex(bg_main)` or `#e8e8e8` for light; handle/sub-page `accent`)
   - Time labels, autohide toggle, and refreshes all icons with `icon_default` / `accent` when checked
   - Album/track menu theme via `_apply_album_track_menu_theme()`

---

## How Nano Mode Is Now Themed

### Palette

Nano uses the **same semantic palette** as the rest of the app: `bg_main`, `bg_raised`, `bg_hover`, `text_primary`, `text_secondary`, `text_disabled`, `accent`, `accent_hover`, `icon_default`, `border`. It reads it from `parent_window.get_palette()`.

### apply_theme_styles() in NanoPlayerWindow

Implemented in `nano_player.py`. It:

1. **Cover art** – `cover_art_label` uses `bg_raised`.
2. **Window background** – `QDialog` uses `bg_main` and `border`.
3. **Containers** – `right_buttons_container` and `track_info_container` use `bg_main` (so they match the window and cover overlapping text).
4. **Buttons** – Shared style: transparent background, `text_primary`, accent border on hover/checked (same idea as regular mode). Applied to:
   - prev_album_btn, prev_track_btn, play_pause_btn, next_track_btn, next_album_btn  
   - nano_playlist_btn, shuffle_btn, repeat_btn, volume_btn, nano_settings_btn  
   - album_info_btn, track_info_btn, pin_btn, minimize_btn, restore_btn  
   - close_btn keeps red hover (`#e81123`) like regular mode.
5. **Album / track menu buttons** – Same button style plus left-align; `_original_album_btn_style` is stored for drag-override restore.
6. **Progress bar** – Groove: `#e8e8e8` for light themes, `_lighten_hex(bg_main, 0.12)` for dark; handle and sub-page use `accent`.
7. **Time labels** – `text_primary` and accent-based hover border (rgba).
8. **Icons** – Refreshed with `icon_default`; for `nano_playlist_btn`, `shuffle_btn`, `repeat_btn` use `accent` when checked; pin_btn uses `accent` when "pin to top" is on (`nano_always_on_top`).

### Theme Caching for Custom Paint

Album and track dropdown buttons use **custom paint** (clipping + in-button info icon). They need theme colors at paint time. We cache:

- `_theme_text_primary`
- `_theme_bg_hover`
- `_theme_accent`

in `apply_theme_styles()`. The custom paint handlers use `getattr(self, '_theme_text_primary', '#e0e0e0')` etc., so they stay in sync with the current theme.

### Drag Highlight (Album Button)

When dragging over the album button, the overlay highlight uses the theme accent with alpha (`rgba` from `_theme_accent`) instead of hardcoded blue, so it matches the selected theme.

### Menus

- **Right-click context menu** and **Settings (cog) menu** – Use `theme_menu_stylesheet(p)` from `modules.themes` when available, with the same palette; otherwise fallback to a dark-theme stylesheet. Menu icons use palette `icon_default` where applicable (e.g. album context menu already used `palette.get('icon_default', ...)`).
- **Theme submenu** – Comes from main window `_build_theme_submenu()`, so it stays consistent with the rest of the app.

### When Theme Is Applied

- From **main window**: when `_apply_theme_styles()` runs (theme change, album load, etc.), it calls `nano_player_window.apply_theme_styles()` if the nano window exists.
- **On first layout**: at the end of `setup_ui()`, `QTimer.singleShot(0, self.apply_theme_styles)` runs so nano is themed even when starting in nano mode.
- **On show**: in `showEvent()`, nano calls `apply_theme_styles()` again so it picks up theme changes that happened while the window was hidden.

---

## Elements Aligned With Regular Mode

- Cover: `bg_raised` (same as regular cover area).
- Window and containers: `bg_main` (same as main/playlist chrome).
- Buttons: transparent + accent border on hover/checked (same as controls bar / playlist title bar).
- Progress bar: same groove/handle logic as regular mode.
- Time labels: same text + hover border idea.
- Icons: same `icon_default` / `accent` when checked.
- Menus: same `theme_menu_stylesheet(p)` and palette.
- Close button: same red hover.
- Pin button: accent when “always on top” is on (like main window pin).

---

## Optional / Future

- **Nano playlist sidebar** – Already has its own `apply_theme_styles()` and is called from main `_apply_theme_styles()` like the regular playlist sidebar.
- **Dialogs** opened from nano (e.g. album list, track list, autohide sensitivity) – Some still set hardcoded dark colors when built. They could be themed by getting `parent_window.get_palette()` when the dialog is created/shown and applying the same menu/dialog styles used elsewhere.

---

## File Reference

- **Main window theme entry point**: `player_window.py` → `_apply_theme_styles()` (calls nano `apply_theme_styles()`).
- **Nano window and theme**: `nano_player.py` → `NanoPlayerWindow`, `setup_ui()`, `apply_theme_styles()`, `showEvent()`, custom paint and drag highlight.
- **Palette and menu style**: `themes.py` → `get_current_palette()`, `menu_stylesheet` (as `theme_menu_stylesheet` in nano).
- **Regular mode reference**: `player_widgets.py` → `RegularPlayerWidget.apply_theme_styles()`.
