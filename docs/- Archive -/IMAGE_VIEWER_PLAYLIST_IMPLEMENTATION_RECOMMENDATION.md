# Image Viewer Playlist: Theme-Aware Transparent Styling – Implementation Recommendation

## Goal

Style the image viewer playlist **separately** from the rest of the app, make it **theme-aware**, and keep it **transparent** in the same way mini/micro player is: theme colors (accent, bg, text) but with **alpha** so the cover art shows through.

---

## How Mini/Micro and Image Viewer Controls Already Do It

- **Image viewer player controls bar:** Uses `get_palette()` → `bg_main` → draw with **alpha 0.85** (transparent) or solid (opaque). Theme-colored and see-through.
- **Image viewer playlist container** (`image_viewer_playlist_widget`): Same pattern – `get_palette()`, `bg_main`, paint with alpha 0.85. Already theme-aware and transparent.
- **Micro player overlay:** `_apply_micro_player_overlay_theme()` uses palette `bg_main` as `rgba(..., 0.70)`; then `apply_theme_styles()` uses the same palette for buttons, progress, labels. So: **container = theme + alpha**, **content = theme colors**.

So the pattern we want for the **list/tracklist** is: use **theme palette everywhere**, but for **any background fill** use theme color **with alpha** (e.g. 0.35–0.6), never solid.

---

## Why the Current Setup Fails

1. **Shared `apply_theme_styles()`** runs for all three sidebars. For the image viewer it uses theme colors with alpha in the stylesheet (`bg_hover_rgba`, `accent_rgba`), but:
   - With **light/album** theme, `bg_hover` is light → semi-transparent light looks almost solid.
   - The **delegate** uses palette with alpha (e.g. `bg_hover.setAlpha(102)`), again theme-based → light theme gives light transparent = solid look.
2. So “theme with alpha” only looks good when the theme is dark. For a **consistent** “transparent like mini/micro” we need the **same pattern** as the controls bar: one dedicated styling path that always applies **theme + alpha** in a way that stays clearly transparent (e.g. cap alpha so items never look opaque, and/or use a consistent alpha range).

---

## Recommended Path: Dedicated Styling + Theme-Aware Transparency

### 1. Single entry point for image viewer playlist styling

- Add a **dedicated method** that is the **only** place that styles the image viewer playlist, e.g. **`apply_image_viewer_playlist_styles()`** on `PlaylistSidebar` (in `playlist.py`).
- It should:
  - Get palette from the main window (e.g. via existing `_get_parent_window_for_playlist()` + `get_palette()`).
  - Apply **theme-aware transparent** styling: list/tracklist container and viewport transparent; **item** backgrounds and scrollbars use **theme colors with alpha** (e.g. `_hex_to_rgba(bg_hover, 0.35)`, `_hex_to_rgba(accent, 0.5)`).
  - Set list/tracklist palette and attributes for transparency (e.g. `WA_TranslucentBackground`, transparent Window/Base), and any tab/button/title styles you want to keep theme-consistent (can reuse same palette, no alpha for those if they’re already transparent).

So: one method, one place, “image viewer playlist = theme + transparency.”

### 2. When to call it

- **When the image viewer is opened:** From `player_widgets` (where the image viewer dialog and playlist are created), after creating the sidebar and setting delegates, call `apply_image_viewer_playlist_styles()` so the playlist gets its look immediately.
- **When theme changes:** In the main window’s `_apply_theme_styles()` (or wherever you iterate over sidebars and call `apply_theme_styles()`), **do not** call `apply_theme_styles()` for `image_viewer_playlist_sidebar`. Instead, if the image viewer sidebar exists, call **`apply_image_viewer_playlist_styles()`** on it. That way the image viewer playlist is **never** run through the normal “solid theme” branch and always gets the dedicated theme-with-alpha styling.

Result: image viewer playlist is styled **only** by this path; it stays theme-aware and transparent like mini/micro.

### 3. What the dedicated method should set (theme + alpha)

- **Title bar / tabs / buttons:** Already transparent in your current image viewer setup; keep using theme colors for text/border (e.g. accent, text_primary) so they match the rest of the app. No change to “transparent background” behavior.
- **List / tracklist (stylesheet):**
  - Container/viewport: `rgba(0,0,0,0)` or theme `bg_main` with very low alpha if you want a slight tint.
  - **Items:** Use theme with alpha, e.g.:
    - Idle: `_hex_to_rgba(bg_hover, 0.35)` (or similar so it’s clearly see-through).
    - Selected / hover: `_hex_to_rgba(accent, 0.5)` (or 0.45–0.6 so it’s visible but not solid).
  - Scrollbars: theme with alpha (e.g. accent or neutral gray with alpha) so they match but stay transparent.
- **Delegates:** When `transparent_background` is True (image viewer), they already get palette from `_get_palette_for_delegate`. Keep using that palette but **always** use alpha for background fills, e.g.:
  - Idle: `QColor(bg_hover); c.setAlpha(90)` (or similar).
  - Hover/selected: `QColor(accent); c.setAlpha(128)`.
  So the delegate is theme-aware (accent, bg_hover) and consistently semi-transparent; no solid fills.

That way both stylesheet and delegate follow the same rule: “theme colors, but with alpha for any background.”

### 4. Optional: Cap alpha for very light themes

If with album/light theme the items still look too solid, you can **cap the alpha** for item backgrounds (e.g. max 0.5) so that even with white/light palette the overlay never becomes opaque. This can be done only in the dedicated method (and in the delegate when `transparent_background`), so it doesn’t affect other playlists.

### 5. Where to implement

- **In `playlist.py`:**
  - Add **`apply_image_viewer_playlist_styles(self)`** that:
    - Resolves parent window and gets `get_palette()`.
    - Applies list/tracklist stylesheets using **only** theme-with-alpha (no solid theme).
    - Sets list/tracklist (and viewport) transparency attributes and palette as today.
  - In **`apply_theme_styles()`**: Do **not** apply any styling when `is_image_viewer_playlist` is True (or only apply non-list, non-tracklist parts if you want tabs/buttons to still get theme from there). Prefer moving all image viewer logic into the dedicated method so there is a single path.
- **In `player_window.py`:**
  - Where you currently call `sidebar.apply_theme_styles()` for each sidebar, branch: if `sidebar is image_viewer_playlist_sidebar`, call **`sidebar.apply_image_viewer_playlist_styles()`** instead of **`apply_theme_styles()`**.
- **In `player_widgets.py`:**
  - After creating the image viewer sidebar and setting delegates, call **`apply_image_viewer_playlist_styles()`** once so the playlist is correct on first open.

Delegates already have `transparent_background` and palette; just ensure they use **alpha on every fill** when `transparent_background` is True (no solid `bg_main`/accent). That keeps them theme-aware and transparent.

### 6. Qt 6.5+ style-drawn row background (if needed)

If after the above the **platform style** still draws a solid row (PE_PanelItemViewRow / CE_ItemViewItem), add a **small QProxyStyle** that skips those primitives for the image viewer list/tracklist only (e.g. identified by a dynamic property), and set that proxy on the list/tracklist in the dedicated method. That way the only background comes from your stylesheet and delegate (both theme + alpha). This can be a second step if testing shows a remaining solid layer.

---

## Summary

| Aspect | Recommendation |
|--------|----------------|
| **Entry point** | One method: `apply_image_viewer_playlist_styles()` on PlaylistSidebar. |
| **Theme** | Use main window palette everywhere (accent, bg_hover, text_primary, etc.). |
| **Transparency** | All list/tracklist **backgrounds** use theme color **with alpha** (e.g. 0.35–0.6); no solid fills. Same in delegates when `transparent_background`. |
| **When to call** | On image viewer open (from player_widgets); on theme apply, call this method instead of `apply_theme_styles()` for the image viewer sidebar. |
| **Separation** | Image viewer playlist is never styled by the generic `apply_theme_styles()` path; only by this dedicated path. |
| **Sync** | Unchanged; only styling is separated. |

This gives you: **separate** styling for the image viewer playlist, **theme-aware** colors (like mini/micro), and **transparent** behavior (theme with alpha so the cover art shows through), with a clear, single path to maintain.
