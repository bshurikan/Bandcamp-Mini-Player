# Accessibility — future considerations (not scheduled)

**Status:** Deferred unless users request it. Current keyboard/focus work (tab order, focus rings, playlist/tracklist behavior, popup focus return) is considered sufficient for now.

This document records options discussed for **keyboard-only** and **multi-window** workflows so they are not lost.

---

## 1. Shift+F10 and Application (Menu) key — open context menus

**Goal:** Match Windows expectations: open the same `QMenu` built for `customContextMenuRequested` without using the mouse.

**Shortcuts to handle:**

- **Shift+F10** — conventional “context menu” chord on Windows.
- **Application key** / **Menu key** — same role on many keyboards (`Qt.Key.Key_Menu` or platform-specific mapping).

**Implementation notes:**

- Anchor the menu from the **widget that should own the context** (cover, player chrome, web view wrapper, etc.). If focus is on the wrong child, behavior can feel random; define a **host per mode** where possible.
- Avoid **duplicate firing**: one `QShortcut` per top-level window (or on a single root widget), not stacked on every child.
- **Web view:** When `QWebEngineView` (or page) has focus, decide explicitly whether to show **app** context menu, **delegate to the page**, or **only enable** when focus is on Qt chrome—avoid fighting the site’s own keyboard handling.
- **Mini / micro / nano:** Same pattern; attach to the window or root that should own “player context” and compute `global_pos` from the focused widget or a sensible default (e.g. center of player strip).

**Risk:** Low if reusing existing menu builders and scoping hosts clearly.

---

## 2. F6 / Ctrl+F6 — cycle app windows and dialogs

**Goal:** Optional in-app switching between top-level windows without relying only on Alt+Tab (which already works for separate windows).

**Convention note:**

- **F6** is often used to cycle **panes** inside one window (browser-style).
- **Ctrl+F6** sometimes cycles **MDI children** or **secondary** top-level windows; exact pattern varies by app.

**Suggested approaches:**

1. **Explicit ordered list (recommended):** e.g. main `PlayerWindow`, detached playlist, settings dialog, image viewer when visible. On shortcut: `raise_()`, `activateWindow()`, then focus a known first focusable child (or widget already used in tab order). Skip hidden/minimized entries.

2. **Reverse cycle:** **Ctrl+F6** walks the list backward, or only cycles “secondary” windows (playlist, settings, image viewer) and leaves main as home—can reduce disorientation.

3. **Avoid** auto-discovering every `QApplication.topLevelWidgets()` entry: tooltips, transient popups, and unexpected dialogs can appear in the cycle. Prefer a **curated list**.

**Other details:**

- Document shortcuts in Settings or Help if implemented.
- Test for conflicts with `QWebEngineView` (often minimal for F6).

---

## 3. Track info popups and Alt+Tab

**Observation:** `TrackInfoPopup`-style windows use `Qt.Tool`, `WindowStaysOnTopHint`, frameless chrome, etc. On Windows, **tool windows are often omitted from the normal Alt+Tab list** by design (transient helpers, not full “tasks”).

**Recommendation:** **Do not require** these popups in Alt+Tab for accessibility. Prefer:

- **Esc** to close (already in use).
- **Tab** / focus chain inside the popup.
- **Sensible focus return** to the opener (e.g. playlist tracklist, regular tracklist)—already improved for detached playlist.

If a future requirement demands “first-class window” behavior, switching toward a normal `Qt.Window` would trade **taskbar / Alt+Tab visibility** for a heavier window model—usually **not** desired for small info panels.

---

## 4. Related platform affordances (no app code)

Users without a mouse often rely on the OS:

- **Alt+Tab / Win+Tab** — switch between top-level windows (including detached playlist and settings when they are separate windows).
- **Alt+Space, then M** — move window with arrow keys (Windows).
- **Screen readers and other AT** — provide additional navigation; in-app shortcuts complement but do not replace them.

---

## 5. Prior work worth preserving when extending

When adding the above, align with existing patterns:

- `KeyboardFocusApplication` / `keyboardFocus` dynamic property for **keyboard-only** focus rings (`modules/keyboard_focus.py`).
- `global_keyboard_focus_ring_qss` for consistent 2px rings.
- Focus return from **TrackInfoPopup** via `focus_return_widget` where the popup parent is not the same window as the interaction surface (`modules/widgets.py`, playlist callers).

---

*Last updated: 2026-04-02 — recorded from design discussion; implementation intentionally deferred.*
