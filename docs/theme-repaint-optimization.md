# Theme Repaint: Only What the User Sees

This document summarizes the discussion and recommendations for optimizing theme application by repainting only what the user currently sees, and deferring work for hidden modes and pages until the user switches to them.

---

## 1. Current Behavior: Where Does Theme Get Applied?

When a theme is applied (`apply_theme()` → `_apply_theme_styles()` → `_apply_theme_styles_deferred()`), the app restyles **all** themed UI the main window knows about, **whether or not it is visible**.

| Area | When restyled |
|------|----------------|
| **Main window** | Always: app tooltips, loading overlay, central widget, welcome widget, frameless title bar, controls bar + buttons, volume popup, overlay buttons, menu + icons |
| **Playlist** | Always: playlist container, playlist sidebar; when detached, the detached playlist window too |
| **Nano** | Always (if the objects exist): nano player window, nano playlist sidebar, nano detached playlist window |
| **Players** | Always: regular player widget, micro player widget |
| **Image viewer** | Always: image viewer controls (player bar, playlist, etc.) — even when the image viewer dialog is closed |
| **Track notification** | Only when **not** visible (intentionally skipped while the popup is shown) |
| **Settings dialog** | Only when it is **already open** and theme changes; not part of the main apply flow |

So today there is **no** “only apply to visible windows” optimization: every existing widget/window in the apply path is restyled on each theme change, regardless of visibility.

---

## 2. Performance Impact and Staged Apply

### Does it affect performance?

**Yes.** Each `setStyleSheet()` in Qt parses the stylesheet and can trigger style resolution, layout, and repaint. Doing many in one event-loop tick can cause a single long tick and a brief freeze or lag.

### Current two-phase design

- **Phase 1 (sync):** Main chrome — app tooltips, loading overlay, central widget, welcome, title bar, controls bar, volume popup, overlay buttons. This is what the user sees first.
- **Phase 2 (deferred, one tick later):** Everything else in a **single** `_apply_theme_styles_deferred()` run: nano, image viewer theme, menu + icons, playlist container + full playlist sidebar, detached playlist, nano playlist, regular player, micro player, track notification, shuffle/repeat sync, tooltips again.

The risk: phase 2 is one large batch. If that deferred tick is heavy, it can delay the next paint and make the UI feel slightly laggy after a theme change.

### Recommendations (main window)

1. **Prioritize “what the user sees” in the deferred phase (staged apply)**  
   - **Stage A (first deferred tick):** Only what’s on the current screen — e.g. playlist container + playlist sidebar (when not detached), regular player, overlay buttons; optionally menu.  
   - **Stage B (next tick(s)):** Everything else — nano, image viewer, detached playlist, nano playlist, micro player, track notification, sync, tooltips; set `_last_applied_palette` at the end.

2. **Batch repaints with `setUpdatesEnabled`**  
   For each stage, call `setUpdatesEnabled(False)` on the main window (or the root of the subtree being restyled), apply all stylesheet/icon updates, then `setUpdatesEnabled(True)` so each stage triggers fewer repaints.

3. **Skip or delay invisible windows**  
   In stage B, only run nano / detached playlist / image viewer styling when those windows exist and (optionally) are relevant; or always run them in stage B so they don’t slow stage A.

4. **Keep existing optimizations**  
   Early exit when palette unchanged, controls bar button list cache, and setting `_last_applied_palette` only after all stages complete.

---

## 3. Defer Repaint for Modes the User Won’t See

### Idea

On theme change, only restyle what the user is **currently** looking at. Do **not** restyle nano, image viewer, micro, or detached playlist until the user actually switches to that mode (or opens that window). When they do switch or open, apply the theme **then** so the UI is up to date.

### Why it makes sense

- Theme change does minimal work: only the active view is restyled.
- Fewer `setStyleSheet` calls per theme change.
- User never sees an outdated theme, because each mode is themed when it becomes visible.

### What “current mode” means

- **Regular mode:** Main window with regular player + playlist (attached or detached).
- **Nano mode:** Nano window (+ nano playlist when shown).
- **Image viewer:** The image viewer dialog (only when open).

On theme change, apply only to main window chrome (if still relevant) plus the **current mode’s** content. Do not touch other modes until the user switches.

### Hooks needed (“apply when user sees it”)

So that a mode is always themed when the user sees it, run “apply theme to this mode” when entering or showing that mode:

| Mode / UI | When to apply |
|-----------|----------------|
| **Nano** | When showing/entering nano (e.g. when the nano window is shown or becomes the active UI). |
| **Image viewer** | When opening/showing the image viewer dialog. |
| **Micro player** | When switching to micro/mini mode. |
| **Detached playlist** | When detaching the playlist (create/show detached window); optionally when the detached window is shown again if it was hidden. |
| **Menu** | Already covered by `_refresh_menu_theme()` on aboutToShow; can stay lazy. |
| **Return to regular** | When the user returns from nano (or another mode) to the main window, apply theme to regular so it’s up to date. |

### Edge cases

- **Theme changed while in nano:** Only repaint nano (and chrome if visible). When they return to regular, run “apply theme to regular” so the main window isn’t stale.
- **Detached playlist:** If in regular mode with playlist detached, the user sees the detached window — so it must be included in “current mode” and themed on theme change. When the playlist is attached, don’t theme the detached window until they detach again; on detach, apply theme to the detached playlist window.

---

## 4. Settings Dialog: Only Repaint the Visible Page

### Current behavior

- **One stylesheet on the whole dialog:** `SettingsDialog._apply_theme_styles()` calls `self.setStyleSheet(...)` once with a large block. That applies to the **entire** dialog and all five stack pages (General, Themes, Notifications, Keyboard Shortcuts, Advanced).
- **Extra work only for Themes:** After that, the same method does page-specific work **only for the Themes page** (index 1): viewport/content styling and `theme_page.apply_theme_row_colors(p)`.

So all pages are affected by the single dialog stylesheet; only Themes gets additional explicit styling in the Settings dialog.

### Recommendation 1: Defer the Themes-page-specific block (small change)

- In `SettingsDialog._apply_theme_styles()`, run the **Themes-only** block (viewport, scroll content, `apply_theme_row_colors`) **only when the user is already on the Themes tab** (`stack.currentIndex() == 1`).
- When the user **switches** to the Themes tab (e.g. `category_list.currentRowChanged` or `stack.currentChanged` to index 1), run that same block then so the Themes page is correct when they see it.
- The single dialog `setStyleSheet` and category list icons still run every time; only the extra Themes work is deferred until that tab is visible.

**Result:** Opening Settings on General (or any non-Themes tab) avoids Themes-specific work; switching to Themes applies theme to that page once.

### Recommendation 2: Only style the visible page (larger refactor)

- Use a **minimal** stylesheet on the dialog for chrome only (window background, category list, OK/Cancel).
- For the **stack**, set the full content stylesheet **only on the current page widget** when that page becomes current (e.g. in `stack.currentChanged`). When the user is on General, only the General page gets the content stylesheet; when they switch to Themes, apply to the Themes page, etc.
- Other pages are never given the content stylesheet until they’re shown.

**Result:** Style resolution and repaint are limited to the visible page (and chrome); cost is paid per page only when the user opens that tab. This requires splitting chrome vs content styles and applying content per page on tab change.

---

## 5. Summary

| Scope | Recommendation |
|-------|----------------|
| **Main window** | Staged deferred apply (visible first, then rest); batch repaints with `setUpdatesEnabled`; skip or delay invisible windows. |
| **Modes (nano, image viewer, micro, detached)** | On theme change, only repaint current mode; when user switches to a mode (or opens a dialog), apply theme to that mode so it’s never stale. |
| **Settings dialog** | Defer Themes-page-specific work until the user is on the Themes tab; on tab switch to Themes, run that block. Optionally, move to per-page content styling so only the visible page is styled. |

Overall: **only repaint what the user sees** on theme change, and **apply theme when they switch** so hidden modes and pages are updated the moment they become visible.
