# Idea: Random Custom Dark / Random Custom Light Theme Options

**Status:** Pinned for later. Not yet implemented.

## Summary

Add two new built-in theme options that pick a random custom theme (from Custom Dark or Custom Light) instead of sampling album colors. Gives an “Album-style” behavior but using the existing custom theme palette set.

---

## Proposed Options

1. **Random Custom Dark Theme**  
   For each URL (or each load), apply a randomly chosen theme from the **Custom Dark** list. Alternative to the “Album” option that uses custom dark themes instead of page-sampled colors.

2. **Random Custom Light Theme**  
   Same idea using the **Custom Light** theme list.

---

## Behavior Choices

### When to pick the random theme

- **Option A – Per URL (recommended)**  
  When the player URL changes, pick a theme (e.g. hash URL → index into the theme list). Same album URL ⇒ same theme until you navigate away. No re-roll on refresh.

- **Option B – New random on every load**  
  Every time the page loads or theme is applied, pick a new random theme. Same URL can get a different theme on refresh (“shuffle” feel).

### Fallback

- If there are no Custom Dark / Custom Light CSS files, fall back to the built-in **Dark** or **Light** palette so the app never breaks.

---

## Implementation Notes

- **Theme keys:** e.g. `random_custom_dark` and `random_custom_light` in settings.
- **Apply path:** Reuse the same flow as `custom_dark` / `custom_light`: get list via `get_custom_dark_themes()` / `get_custom_light_themes()`, pick one (by URL hash or `random.choice`), load that theme’s CSS palette, apply app-wide.
- **When to run:** Same triggers as Album theme (e.g. on URL change and when `apply_theme()` runs).
- **Theme Picker:** Add two rows under Built-in: “Random Custom Dark” and “Random Custom Light”. Swatch strip can be a placeholder or a live random preview when the dialog opens.

---

## Where to Hook (when implementing)

- **Palette / theme loading:** `modules/themes.py` – `get_current_palette()` (or equivalent) needs to handle `random_custom_dark` / `random_custom_light` by choosing a random stem and loading that theme.
- **Theme Picker UI:** `modules/dialogs.py` – `ThemePickerDialog._populate_themes()` Built-in section; add the two new rows and ensure they apply the new theme keys.
- **Apply on URL change:** Same places that today re-apply “Album” theme on URL change should also re-apply random custom theme so a new URL gets a new random pick (if using per-URL behavior, the “new pick” is driven by the new URL hash).

---

*Last updated: 2025 (pinned idea).*
