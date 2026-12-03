# Tooltips: theme styling and Qt style-sheet cascade

This document explains how native Qt tooltips are themed in Beni's Bandcamp Player, why transport controls (e.g. play/pause) once showed a black tooltip background on Windows while title-bar tooltips looked correct, and what we changed to fix it.

## Desired look

Tooltips should match the active palette:

- **Background:** `bg_main` from the current theme (including album-derived themes).
- **Text:** High contrast vs. background — `#ffffff` on dark `bg_main`, `#1e1e1e` on light `bg_main` (same luminance rule as elsewhere).
- **Border:** `1px solid` theme `accent`, padding and font size consistent app-wide.

## Where tooltips are configured in this codebase

### Application level

In `modules/player_window.py`, inside `_apply_theme_styles_deferred`, after most widget theming:

- `QApplication.setStyleSheet(...)` includes:
  - `global_keyboard_focus_ring_qss(accent)` (keyboard focus rings).
  - A block for `QToolTip, QTipLabel { background-color, color, border, padding, font-size }` using `bg_main` and derived text color.

This is the **default** for tooltips that are not “overridden” by a more specific widget-level merge (see below).

- **`QPalette`:** The same deferred block copies `app.palette()`, sets `ToolTipBase` and `ToolTipText` for Active, Inactive, and Disabled groups from `bg_main` and the contrasting text color, then `app.setPalette(pal)`.

On **Windows**, the style often paints tooltip **fill** from `QPalette::ToolTipBase` even when Qt Style Sheets are in play. Keeping palette and QSS aligned avoids a pure black fill when QSS is partially ignored.

### Regular / micro player (transport + tracklist)

In `modules/player_widgets.py`, `RegularPlayerWidget.apply_theme_styles` and `MicroPlayerWidget.apply_theme_styles`:

- A shared fragment `tooltip_qss` (same colors/border as the app rule) is **appended** to:
  - **`button_ss`** — every transport-style `QPushButton` (play/pause, prev/next, volume, fan button, etc.).
  - **`tracklist_ss`** — `QListWidget` for tracklist tooltips (e.g. truncated titles).

So any tooltip whose “owner” widget carries one of these sheets gets explicit `QToolTip, QTipLabel` rules in **that** stylesheet.

### Title bar and top nav

Title bar and controls bar use styles applied from `player_window` (`_apply_theme_styles_chrome`): `ChromeBackdropWidget` + `QPushButton` rules. Many bar buttons use **empty** per-button stylesheets so the bar’s QSS applies. Tooltips from those widgets primarily pick up the **application** `QToolTip` rule above.

### Programmatic tooltips

Some features call `QToolTip.showText(...)` with an explicit parent widget (e.g. clipboard feedback, playlist messages). They still use the global tooltip appearance as long as app QSS + palette are set.

### Special cases

- **Image viewer** may use custom tooltip windows or overlays; not covered by the same native `QToolTip` path.
- **Nano player** has its own modules; if nano controls gain heavy per-button QSS, the same “embed `QToolTip` on the widget that shows the tooltip” rule applies if black-tooltip regressions appear.

## Why play/pause looked wrong but the pin looked fine

Qt resolves styling for the tooltip label using a **merge** that includes the widget **under the cursor** (and its stylesheet), not only `QApplication`.

Roughly:

1. Application stylesheet (`QToolTip`, `QTipLabel`).
2. Ancestor widgets’ stylesheets.
3. **The triggering widget’s own** `setStyleSheet(...)`.

Transport buttons in regular mode each had a full `QPushButton { ... }` sheet (transparent background, `color: text_primary`, hover borders, etc.). For tooltips opened from those buttons, that per-widget sheet **took precedence** over the app-level `QToolTip` background rule. Qt could still apply pieces of the global rule (e.g. border) and mix in **text `color`** from the button rules, while the **background** fell through to the **Windows native** tooltip surface — often **`#000000`**. With a light album theme, **dark text on black** was unreadable.

Title-bar / pin buttons did **not** have the same heavy per-button override, so the app-level `QToolTip` styling won and looked correct.

**Takeaway:** Putting `QToolTip, QTipLabel { ... }` only on a **parent** `RegularPlayerWidget` is **not** enough; Qt does not treat that as the stylesheet source for tooltips owned by a child `QPushButton` in the same way. The tooltip rules must be on the **same stylesheet document as the widget that triggers the tooltip** (or the app must win without stronger per-widget rules).

## The fix (summary)

1. **Embed** the same `QToolTip, QTipLabel` block at the end of **`button_ss`** and **`tracklist_ss`** in `player_widgets.py` (regular + micro players).
2. **Set** `QPalette::ToolTipBase` and `QPalette::ToolTipText` on `QApplication` whenever theme tooltips are applied in `player_window.py`.

Together, this matches pin/title-bar tooltips and keeps Windows’ native fill aligned with the theme.

## Files to touch when changing tooltip appearance

| Area | File | What to update |
|------|------|----------------|
| Global default + palette | `modules/player_window.py` | `_apply_theme_styles_deferred`: `QToolTip` / `QTipLabel` string and `ToolTipBase` / `ToolTipText` |
| Transport + tracklist | `modules/player_widgets.py` | `tooltip_qss` and its append to `button_ss` / `tracklist_ss` in `RegularPlayerWidget` and `MicroPlayerWidget` `apply_theme_styles` |

Keep the **three** places logically in sync (same `bg_main`, contrast text, `accent` border), or extract a small shared helper later if duplication becomes painful.

## References

- Qt Style Sheets: [The Style Sheet Syntax](https://doc.qt.io/qt-6/stylesheet-syntax.html) (cascade and specificity).
- `QPalette::ToolTipBase` / `ToolTipText`: used by many styles for tooltip rendering.

---

*Added after fixing black tooltip backgrounds on regular-mode transport buttons (Windows + per-widget QSS cascade).*
