# Idea: Theme Generated from Cover Art Image

**Status:** Pinned for later. Not yet implemented.

## Summary

A theme option that, for each URL, **generates a palette from that album’s cover art image** (e.g. dominant colors) and maps them to the app’s semantic theme keys (`bg_main`, `accent`, `text_primary`, etc.), then applies that theme app-wide—same “theme per URL” idea as Album theme, but with the cover image as the source instead of Bandcamp’s page colors.

---

## Concept

- When the player loads an album (URL), we have or can obtain the **cover art image** (already shown in the player / cache).
- Run **color extraction** on that image (e.g. dominant colors via clustering, quantization, or histogram).
- **Map** the extracted colors to theme keys (e.g. darkest → `bg_main`, most saturated → `accent`, mid tone → `text_primary`), with rules for contrast and readability.
- **Apply** the resulting palette app-wide, using the same apply path as the current Album theme.
- Run extraction when the URL/cover changes, ideally off the UI thread, then apply on the main thread.

---

## Feasibility

- **Yes, it’s possible:** we already have cover art and theme application; the new piece is “image → palette” and mapping.
- **Getting the image:** Cover art is already loaded for display; we can use the same source (e.g. from cache or the current cover art widget).
- **Color extraction:** Use an image library (e.g. Pillow or a small color-extraction library) to get a small set of representative colors.
- **Mapping:** Reuse existing contrast/readability logic (e.g. derive text color from `bg_main` luminance, ensure accent is usable).
- **When to run:** Same triggers as Album theme (e.g. on URL/cover change); run extraction in background, apply palette on main thread.

---

## Design Considerations

- **Quality:** Naive extraction can be noisy (e.g. too much white/black, or one dominant color). Heuristics help: ignore very light/dark, prefer saturated for accent, enforce minimum contrast for text.
- **Relationship to current “Album” theme:** Current Album uses Bandcamp’s page/HTML colors. This would be a different source (our image analysis). Options:
  - Add a separate option, e.g. **“Album (from cover art)”**, or
  - A setting like “Album theme source: page colors | cover art”.
- **Dependencies:** Need pixel access and optionally clustering (e.g. Pillow or a dedicated color-extraction library). Keep it lightweight.
- **Performance:** Run extraction in a background thread when cover is available; apply on main thread—same pattern as existing album color sampling.

---

## Implementation Notes (when building)

- **Theme key:** e.g. `album_cover_art` or extend Album with a source option.
- **Image source:** Reuse cover art from player/cache (e.g. QPixmap or image path/bytes).
- **Extraction:** Implement or use a small “dominant colors from image” step; output 3–5 colors.
- **Mapping:** Map to `bg_main`, `accent`, `text_primary`, etc., with fallbacks for contrast (reuse patterns from current Album/theme code).
- **Apply path:** Reuse same pipeline as Album theme (e.g. set palette, then `apply_theme()` / `_apply_theme_styles()`).
- **Theme Picker:** Add a Built-in row (e.g. “Album (from cover art)”) and show a placeholder or live preview swatch strip.

---

## Where to Hook (when implementing)

- **Cover art availability:** Where cover art is set for the current URL (e.g. when track/album changes or cover is loaded); trigger extraction there (or on URL change once cover is ready).
- **Palette / theme loading:** `modules/themes.py` (or equivalent) — handle the new theme key by using the extracted palette instead of page-sampled or fixed palette.
- **Theme Picker UI:** `modules/dialogs.py` — ThemePickerDialog Built-in section; add the new row and wire to the new theme key.
- **Background work:** Reuse the same async pattern as current album color sampling (e.g. thread or QTimer + callback) so UI stays responsive.

---

*Last updated: 2025 (pinned idea).*
