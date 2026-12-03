# Button focus policy (global NoFocus)

## Summary

All `QPushButton` instances in the main player window and the nano player window have **`Qt.FocusPolicy.NoFocus`** applied globally. This is done in one place per window so hover styles work consistently without setting focus policy on each button.

## Why

- When a button has keyboard focus, Qt applies `:focus` stylesheet rules. In this app, `:focus` often removes outline/border for a clean look.
- That can override or conflict with `:hover` rules, so a focused button may not show the intended hover appearance.
- Setting **NoFocus** on buttons means they never take focus from the normal tab cycle, so only `:hover` is drawn and the UI looks correct.

## How it’s applied

- **Helper:** `_set_all_buttons_no_focus(root)` in `modules/player_window.py`. It uses `root.findChildren(QPushButton)` and sets `setFocusPolicy(Qt.FocusPolicy.NoFocus)` on each.
- **Main window:** Called once from `PlayerWindow.showEvent`, guarded by `_buttons_no_focus_applied`, so all buttons in the main window get NoFocus on first show.
- **Nano window:** Called from `_create_nano_player_window` right after the nano window is created and the event filter is installed, so all nano buttons get NoFocus.

## For developers

- **New buttons:** You do **not** need to call `setFocusPolicy(Qt.FocusPolicy.NoFocus)` on new buttons in the main or nano UI; they are included in the global pass.
- **Legacy per-button calls:** Some buttons in `nano_player.py` still have explicit `setFocusPolicy(NoFocus)`; these are redundant but harmless and can be removed for consistency if desired.
- **Dialogs / other windows:** Only the main window and nano window use this helper. If you add another top-level window with styled buttons that should not take focus, call `_set_all_buttons_no_focus(that_window)` after the UI is built (or add it to this doc and the helper’s docstring).
