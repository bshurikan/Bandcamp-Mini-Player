# Image Viewer Playlist – Transparent, Theme-Aware Styling

## Overview

The image viewer (cover-art click) shows a floating dialog with the album art, player controls, and a **playlist panel** (toggle with 📋). The playlist **panel** uses the theme (themed background from settings). **List item backgrounds** are **fully transparent** so the panel shows through; **hover and selected** states use **theme colors with alpha** (accent, bg_hover) so the playlist stays theme-aware while keeping transparency.

---

## Why Theme Was Winning

1. **Parent stylesheet cascade**  
   The image viewer dialog is created with `QDialog(self.parent_window)`, so the **main window** is the dialog’s parent. The main window’s theme stylesheet applies to all descendants, including every `QListWidget` and `QListWidget::item` inside the dialog. So theme rules (e.g. solid `background-color: #2b2b2b`) were overriding our per-widget styles.

2. **Delegates**  
   List and tracklist items are painted by `PlaylistItemDelegate` and `TracklistDelegate`. If those delegates don’t have `transparent_background=True`, they use the theme palette and paint solid item backgrounds. Any code path that replaced the delegates (e.g. after theme apply) could drop the transparent flag.

3. **Panel vs items**  
   The **panel** (rounded container behind the playlist) is drawn by a custom `paintEvent` on `image_viewer_playlist_widget`. That panel is kept theme-aware (semi-transparent or opaque from settings). Only the **list/tracklist** and their **items** use the legacy transparent look.

---

## What We Did (Final Solution)

### 1. Dialog stylesheet (player_widgets.py)

After building the playlist sidebar and calling `apply_image_viewer_playlist_styles_legacy()`, we set a stylesheet on the **dialog** so all list/item backgrounds are **fully transparent** (`rgba(0,0,0,0)`). That way the theme-aware styles (from the legacy method and delegates) control hover/selected; the dialog only forces transparency so the main-window theme can’t paint solid item backgrounds.

### 2. Re-apply delegates in legacy style (playlist.py)

In `apply_image_viewer_playlist_styles_legacy()` we **re-apply** the list and tracklist delegates with `transparent_background=True`:

- `list_widget.setItemDelegate(PlaylistItemDelegate(..., transparent_background=True))`
- `tracklist_widget.setItemDelegate(TracklistDelegate(transparent_background=True))`

When `transparent_background=True`, delegates paint **no background** for default items (panel shows through) and use **theme colors with alpha** (from `_get_palette_for_delegate`) for hover/selected/current so the playlist stays theme-aware.

### 3. Legacy method and theme skip (playlist.py, player_window.py)

- **`apply_image_viewer_playlist_styles_legacy()`**  
  Applies theme-aware transparent styling when `_is_image_viewer_playlist` is True: gets palette from parent window; list/tracklist **item** background `rgba(0,0,0,0)` (fully transparent); **item:hover** and **item:selected** use theme `bg_hover`/`accent` with alpha; text colors from theme (`text_primary`, `text_secondary`, `text_on_accent`). ID selectors keep these rules winning over parent stylesheets.

- **Theme never applied to image viewer playlist**  
  - In `player_window._apply_theme_styles()`, the block that themes the playlist sidebar (title bar, tabs, list/tracklist styles) runs only when `ps` is not the image viewer (`if getattr(ps, "_is_image_viewer_playlist", False): ps = None`).  
  - For the image viewer we call `apply_image_viewer_playlist_styles_legacy()` instead of `apply_theme_styles()`.  
  - In `playlist.apply_theme_styles()` we return immediately if `_is_image_viewer_playlist` is True.

- **Flag**  
  `_is_image_viewer_playlist` is set to `True` on the image viewer sidebar right after creation in `player_widgets.py`.

### 4. ID selectors (playlist.py)

The legacy stylesheet uses **object names** and **ID selectors** so our rules override any generic `QListWidget` rules from a parent:

- `list_widget.setObjectName("imageViewerPlaylistList")`
- `tracklist_widget.setObjectName("imageViewerPlaylistTracklist")`
- Stylesheet uses `#imageViewerPlaylistList` and `#imageViewerPlaylistTracklist` (and `::viewport`, `::item`, etc.) instead of plain `QListWidget`.

---

## Cleanup / Redundancy

- **player_widgets.py**  
  The long block that sets `transparent_albums_style` / `transparent_tracklist_style` on the list and tracklist widgets (and viewport palettes) runs **before** `apply_image_viewer_playlist_styles_legacy()` and the dialog stylesheet. It is partially redundant but harmless: it sets an initial transparent look; the legacy method and dialog stylesheet then ensure the final look and that it wins over theme. No change required; keeping it does not conflict with the solution.

- **playlist.py**  
  `apply_theme_styles()` early-return for image viewer and the theme block in `player_window.py` that skips when `ps` is the image viewer are both required. No cleanup needed.

---

## File Summary

| File | What |
|------|------|
| **player_widgets.py** | Image viewer dialog creation; sets `_is_image_viewer_playlist = True`; sets delegates with `transparent_background=True` on create; calls `apply_image_viewer_playlist_styles_legacy()`; **sets dialog stylesheet** with legacy list/item rules (key fix). |
| **playlist.py** | `apply_image_viewer_playlist_styles_legacy()`: re-applies transparent delegates, sets objectNames, applies ID-selector stylesheets and transparent palettes; `apply_theme_styles()` returns early for image viewer. |
| **player_window.py** | `_apply_theme_styles()`: skips theme for image viewer sidebar (`ps = None` when `_is_image_viewer_playlist`); calls `apply_image_viewer_playlist_styles_legacy()` for image viewer. |
| **playlist.py** (delegates) | `PlaylistItemDelegate` and `TracklistDelegate`: when `transparent_background=True`, default item = no fill (transparent); hover/selected/current = theme `accent` (or `bg_hover`) with alpha via `QColor(accent_hex); c.setAlpha(102)`. |
