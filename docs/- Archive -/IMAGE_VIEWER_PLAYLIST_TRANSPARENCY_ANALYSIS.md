# Image Viewer Playlist Transparency – Analysis and Options

## 1. How It Worked Before Theming (`bandcamp_pl_gui - prior to theming.py`)

### 1.1 Single styling path, no overwrite
- **No `apply_theme_styles()`.** PlaylistSidebar was styled once in `setup_ui()` with a fixed dark stylesheet (#2b2b2b, #3a3a3a). Nothing later reapplied a theme to playlists.
- **Image viewer:** When the image viewer dialog opened, **one place** (in `player_widgets`, image viewer setup block) did everything:
  - Set delegates with `transparent_background=True`.
  - Set a **fixed** transparent stylesheet on list/tracklist: `rgba(58,58,58,0.3)` (idle), `0.6` (selected), `0.5` (hover); tracklist selected `rgba(74,144,226,0.6)`.
  - Set list/viewport palette and attributes (transparent Window/Base, `WA_TranslucentBackground`, `setAutoFillBackground(False)`, etc.).
- **Delegates** with `transparent_background=True` used **fixed** colors only:
  - **PlaylistItemDelegate:** `QColor(58,58,58,102)` (current idle), `(58,58,58,128)` (hover/selected), `(58,58,58,76)` (idle).
  - **TracklistDelegate:** `QColor(58,58,58,76)` (idle), `(58,58,58,128)` (hover).
- So: **no theme palette** was ever applied to the image viewer playlist. Item backgrounds were always dark, semi‑transparent gray/blue.

### 1.2 Qt / style behavior (pre-theming)
- The platform style (e.g. QWindowsStyle) likely did **not** paint a separate item-row background for list items in that Qt version, or the list’s style/palette was such that it didn’t produce a solid layer. So the only visible background was what the delegate and stylesheet drew: fixed dark semi‑transparent colors.

---

## 2. What Changed After Theming (Current Code)

### 2.1 Shared theme application
- **`apply_theme_styles()`** exists and is called for **all three** sidebars whenever the main window applies theme:
  - `playlist_sidebar`, `nano_playlist_sidebar`, **`image_viewer_playlist_sidebar`** (if it exists).
- Call sites include: `_apply_theme_styles()` (e.g. after theme change, URL change for album theme, window show), and any place that refreshes theme on sidebars.
- So the image viewer playlist is now treated as a “themed” playlist and gets the same theme pipeline as the main and nano sidebars.

### 2.2 Theme palette leaking into image viewer
- In **`apply_theme_styles()`** (in `playlist.py`), when `is_image_viewer_playlist` is True, the code still uses **theme-derived** colors with alpha:
  - `bg_hover_rgba = _hex_to_rgba(bg_hover, 0.4)`
  - `accent_rgba = _hex_to_rgba(accent, 0.6)`
  - etc.
- With **album** or **light** theme, `bg_hover` / `bg_main` are light (e.g. white or light gray). So item backgrounds become semi‑transparent **white/light**, which looks **solid** on a light or blurred background.
- **Delegates** get their colors from **`_get_palette_for_delegate(option.widget)`**, which resolves to the **main window’s palette** (theme). So when `transparent_background` is True they still use:
  - `bg_hover.setAlpha(102)`, `accent.setAlpha(128)`, etc.
  - Again, with a light theme that’s semi‑transparent **white/light** → solid look.

So the main cause of “solid” item backgrounds after theming is: **theme palette (including light/album colors) is used for image viewer list/tracklist stylesheet and for delegate painting**, whereas before theming only fixed dark semi‑transparent colors were used.

### 2.3 Possible extra layer (Qt 6.5+)
- In newer Qt (e.g. 6.5+), the platform style may draw **PE_PanelItemViewRow** / **PE_PanelItemViewItem** (and possibly **CE_ItemViewItem**) for list items, using the widget’s or application’s palette (e.g. Base/Window). That can add a **solid** background layer even if the stylesheet and delegate use transparent colors. Pre-theming may have been on an older Qt where this didn’t happen, or the palette was dark so it was less visible.

---

## 3. Summary: Why Image Viewer Items Look Solid Now

| Factor | Pre-theming | Current (themed) |
|--------|-------------|-------------------|
| Who styles image viewer playlist? | Only the image viewer setup block in `player_widgets` (once). | Same block **plus** `apply_theme_styles()` for image viewer sidebar (whenever theme is applied). |
| Stylesheet item colors | Fixed `rgba(58,58,58,…)` and blue. | Theme-based `_hex_to_rgba(bg_hover, …)`, `_hex_to_rgba(accent, …)` → light when theme is album/light. |
| Delegate colors | Fixed `QColor(58,58,58,76/102/128)`. | From `_get_palette_for_delegate` → main window theme (e.g. white) + alpha. |
| Style drawing item background? | Likely not or dark. | Possibly yes (Qt 6.5+), with theme palette → solid. |

So:
1. **Theme palette is applied to the image viewer playlist** (stylesheet + delegate), so light themes produce light, “solid-looking” item backgrounds.
2. **Delegates use theme palette** instead of fixed dark grays when `transparent_background` is True.
3. **Platform style** may draw an extra item background from the palette in Qt 6.5+.

---

## 4. Should Image Viewer Styling Be Separated?

**Yes.** Reasons:

- **Predictable look:** Image viewer overlay should stay “dark semi‑transparent on top of art” regardless of light/dark/album theme. That’s a single, well-defined look.
- **No accidental overwrite:** If image viewer has its own styling path, theme changes won’t overwrite transparency or reintroduce solid backgrounds.
- **Clearer code:** “Image viewer playlist = this fixed transparent styling” is easier to maintain than special cases inside the shared theme branch.
- **Sync unchanged:** Playlist sync (load_playlist, current item, tracklist updates) is data/model only. It does not depend on stylesheets or theme. So separating styling does not affect sync.

Recommendation: treat image viewer playlist styling as a **separate path** from the main/nano themed playlists: either a dedicated function that only runs when the image viewer is set up (and optionally when theme changes, but always applying the same fixed transparent look), or by ensuring the shared `apply_theme_styles()` branch for image viewer uses **only fixed colors**, never theme palette, for list/tracklist item backgrounds.

---

## 5. Proposed Solutions (in order of scope)

### Option A – Minimal fix (no structural change)
- **In `apply_theme_styles()`**, when `is_image_viewer_playlist`:
  - For list/tracklist **item** stylesheet, use **fixed** rgba only (e.g. `rgba(58,58,58,0.3)`, `0.6`, `0.5`; tracklist selected `rgba(74,144,226,0.6)`). Do **not** use `_hex_to_rgba(bg_hover, …)` or `_hex_to_rgba(accent, …)` for item backgrounds.
- **In PlaylistItemDelegate and TracklistDelegate**, when `transparent_background` is True:
  - Use **fixed** `QColor(58,58,58,76)`, `(58,58,58,102)`, `(58,58,58,128)` and blue `(74,144,226,…)` for fills instead of palette-based colors.
- **Result:** Theme no longer affects image viewer item backgrounds; they stay dark semi‑transparent. No new APIs, minimal code surface.

### Option B – Separate styling path for image viewer
- **Do not** call `apply_theme_styles()` on `image_viewer_playlist_sidebar` from the main window’s `_apply_theme_styles()` (or any global “apply theme to all sidebars” loop).
- Add a dedicated **`apply_image_viewer_playlist_styles()`** (or equivalent) that:
  - Sets only what image viewer needs: transparent container/list/viewport, **fixed** dark semi‑transparent item colors (stylesheet + palette/attributes), no theme palette for item backgrounds.
  - Is called when the image viewer is **opened** (from the same place that currently sets delegates and transparent styles in `player_widgets`), and optionally on theme change if you want to refresh non-item parts (e.g. tab/button colors) while keeping item backgrounds fixed.
- **Result:** Image viewer playlist is never “themed” like main/nano; it always gets the same transparent look. Clear separation; sync unchanged.

### Option C – Style-level fix (if A/B aren’t enough)
- If, after A or B, the platform style still draws a solid item/row background (e.g. Qt 6.5+):
  - Use a **QProxyStyle** that skips **drawPrimitive(PE_PanelItemViewRow, PE_PanelItemViewItem)** and **drawControl(CE_ItemViewItem)** when the widget is the image viewer list or tracklist (e.g. identified by a dynamic property on the list widget).
  - Set this proxy as the **list/tracklist style** (so it’s the style that actually runs for those widgets). Then the style no longer draws the solid layer; only delegate/stylesheet draw.
- **Result:** Removes the platform solid layer; delegate + stylesheet control the only visible background.

---

## 6. Recommendation

1. **Do Option A** so that theme palette is never used for image viewer **item** backgrounds (stylesheet + delegate use fixed dark semi‑transparent colors only). That alone may restore the previous look.
2. **If you want a cleaner design**, additionally do **Option B**: stop applying the global theme to the image viewer sidebar and use a dedicated image-viewer-only styling function. That gives full control and avoids future “theme leak” bugs.
3. **If items are still solid** after A (and B if applied), add **Option C** (proxy style that skips item/row drawing for the image viewer list/tracklist) so any platform-drawn solid layer is removed.

Playlist sync (data, current item, tracklist) can stay as-is in all options; only styling and, if needed, style drawing are changed.
