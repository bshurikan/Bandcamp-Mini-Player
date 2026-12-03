# Plan / recommendation: shared mixin for keyboard-dismiss menus

**Status:** Recommendation only — **no implementation required** until triggers below apply.

**Related code (2026):**

- `modules/player_widgets.py` — `_SettingsMainMenu` (main window settings `QMenu`)
- `modules/nano_player.py` — `_NanoFullOptionsMenu` (extends `_SubmenuFriendlyMenu`)
- `modules/player_widgets.py` — `_FanAccountMenu` (fan menu; **different** behavior — username row, arrow/tab navigation)

**Broader accessibility backlog:** see `docs/ACCESSIBILITY_FUTURE_CONSIDERATIONS.md`.

---

## What is duplicated today

`_SettingsMainMenu` and `_NanoFullOptionsMenu` both implement:

1. **`showEvent`** — `QTimer.singleShot(0, …)` to clear the default highlighted row when there are multiple navigable actions (so the first **Enter / Return / Space** can dismiss like **Esc**).
2. **`keyPressEvent`** — if the active action is missing, disabled, or the optional “version” row (`_settings_version_action`), close the menu instead of activating.

The only structural difference is the base class: plain `QMenu` vs `_SubmenuFriendlyMenu` (submenu overlap / leave handling).

`_FanAccountMenu` is **not** a drop-in: it adds navigable-action filtering, username row handling, and arrow/tab behavior. Any shared abstraction should **not** force-fit the fan menu without a careful split (“highlight clear + bare dismiss” vs “full fan keyboard model”).

---

## Recommendation

**Do not introduce a mixin proactively** while there are only **two** consumers with this exact pattern.

**Reasons:**

- The duplicated block is small; keeping two copies is easy to grep and read end-to-end in each module.
- A mixin adds **MRO and indirection** for marginal gain until a third identical menu appears or dismiss rules change often.
- Timers involved are already lightweight: one **`QTimer.singleShot(0)` per menu show**, not persistent timers — no extra coalescing needed for this pattern.

---

## When to revisit (implement a mixin or shared helper)

Consider extracting a **`_MenuKeyboardDismissMixin`** (or a small free function installed on the menu) if **any** of the following becomes true:

1. A **third** menu needs the **same** “clear highlight + activation-key dismiss with no selection” behavior (e.g. another full options menu elsewhere).
2. You change that behavior **more than once** in close succession and are tired of editing two places.
3. You want **unit tests** that target the dismiss logic in isolation (a mixin/module-level helper is easier to import than duplicating tests).

**Implementation sketch (if you proceed):**

- Mixin defines `showEvent` / `keyPressEvent` and calls `super().showEvent` / `super().keyPressEvent` so it must be listed **first** in the base tuple: e.g. `class X(_MenuKeyboardDismissMixin, _SubmenuFriendlyMenu)`.
- Keep `_settings_version_action` as an optional attribute on the menu instance (nano can leave it unset).

---

## Optional follow-up (separate from mixin)

If stylesheet maintenance becomes noisy, a helper such as `keyboard_menu_anchor_qss(accent_hex, border_radius_px)` could reduce copy-paste for `keyboardMenuAnchor` overrides that repeat after `global_keyboard_focus_ring_qss()`. Low priority unless theme strings are edited frequently.
