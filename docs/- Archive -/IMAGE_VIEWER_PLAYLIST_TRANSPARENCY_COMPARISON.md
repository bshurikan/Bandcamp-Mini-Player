# Image Viewer Playlist Transparency – Old vs Current

## Old version (prior to theming) – what made it work

### 1. No theme overwrite
- There was **no `apply_theme_styles()`** on `PlaylistSidebar`. So once the image viewer playlist was created and styled in the image viewer setup block, **nothing later replaced** the list/tracklist stylesheets with solid colors.

### 2. Delegate – semi-transparent fill (not fully transparent)
- **PlaylistItemDelegate** with `transparent_background=True`:
  - Current item: `painter.fillRect(option.rect, QColor(58, 58, 58, 102))`  (alpha 102 ≈ 0.4)
  - Selected/hover: `QColor(58, 58, 58, 128)` (alpha 128 ≈ 0.5)
  - Normal item: `QColor(58, 58, 58, 76)` (alpha 76 ≈ 0.3)
- **TracklistDelegate** with `transparent_background=True`:
  - Hover: `QColor(58, 58, 58, 128)`
  - Normal: `QColor(58, 58, 58, 76)`
So the old version used **semi-transparent gray**, not fully transparent (no fill).

### 3. Initial setup (single block in the old file, ~23040–23265)
- Sidebar: `setStyleSheet("QWidget { background-color: transparent; }")`
- Title bar: transparent stylesheet
- **content_container**: `setAutoFillBackground(False)`, `WA_TranslucentBackground`, `WA_OpaquePaintEvent(False)`, palette Window=rgba(0,0,0,0), stylesheet `rgba(0,0,0,0)`
- **list_widget**: `setAutoFillBackground(False)`, `WA_TranslucentBackground`, `WA_OpaquePaintEvent(False)`, palette Window/Base=rgba(0,0,0,0)
- **Stylesheet for list**: `QListWidget { background-color: rgba(0,0,0,0); }`, `QListWidget::viewport { background-color: rgba(0,0,0,0); }`, **items**: `rgba(58,58,58,0.3)`, selected `0.6`, hover `0.5`
- **Viewport**: same attributes + palette Window/Base transparent
- Same pattern for **tracklist_widget**
- Delegates: `PlaylistItemDelegate(..., transparent_background=True)`, `TracklistDelegate(transparent_background=True)`

### 4. Qt version
- Old version may have run on a Qt where the **style did not** draw `PE_PanelItemViewRow` / `PE_PanelItemViewItem` by default (e.g. pre–Qt 6.5). So the delegate + stylesheet were enough.

## Current version – why it breaks

1. **apply_theme_styles()** runs (on theme load/change and when we call it on open). It builds a stylesheet for **all** sidebars; if the **image viewer** branch is missing or wrong, it applies **solid** `bg_main` to list/tracklist and items, overwriting the transparent setup.
2. **Qt 6.5+** can draw item row backgrounds via the style (`PE_PanelItemViewRow` / `PE_PanelItemViewItem`), so even with transparent stylesheet and delegate, the **style** can paint a solid panel per row (often white).
3. Initial setup in `player_widgets` can be overwritten by the next `apply_theme_styles()` if the image viewer branch doesn’t preserve the same transparent list/item styling as the old file.

## What to do in the current code

1. **apply_theme_styles (playlist.py)**  
   When `is_image_viewer_playlist` is true, apply the **same** transparent setup as the old version:
   - List/tracklist: transparent background, transparent viewport, palette Window/Base = transparent.
   - Items: **semi-transparent** like the old version, e.g. `rgba(58,58,58,0.3)` normal, `0.6` selected, `0.5` hover (or theme-based rgba with similar alphas).
   - Do **not** set solid `bg_main` for list or items for the image viewer.

2. **Call apply_theme_styles when opening image viewer**  
   So the image viewer playlist gets the correct (transparent) branch as soon as it exists.

3. **Proxy style (player_window.py)**  
   Keep (or add) the `MenuIconTintStyle` `drawPrimitive` that skips `PE_PanelItemViewRow` / `PE_PanelItemViewItem` when the widget is the image viewer playlist list/tracklist (e.g. via property `BandcampPlayer_image_viewer_playlist_list`). This prevents Qt 6.5+ from drawing solid row backgrounds on top.

4. **Delegates**  
   For image viewer, keep `transparent_background=True` and use the **same** semi-transparent fills as the old version (e.g. 76, 102, 128 alpha) so the look matches and the list background shows through.

5. **Initial setup in player_widgets**  
   Should match the old block (sidebar, title, content_container, list_widget, tracklist_widget, viewport, palette, stylesheet with rgba items). Then one call to `apply_theme_styles()` at the end so the image viewer branch runs and never replaces this with solid theme colors.
