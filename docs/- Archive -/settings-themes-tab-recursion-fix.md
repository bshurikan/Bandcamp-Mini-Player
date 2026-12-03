# Settings dialog: Themes tab `RecursionError` / freeze

## Symptoms

- Switching Settings from **Nano** (or another page) to **Themes** caused a long hang, UI unresponsiveness, or crash.
- Log showed `RecursionError: maximum recursion depth exceeded`, often while calling `event.type()` on a `QEvent`, with stack frames in **unrelated** modules, for example:
  - `modules/player_window.py` (`_MiniAutohideGlobalMouseFilter`, menu `eventFilter`, etc.)
  - `modules/playlist.py` (`eventFilter`)
  - `modules/dialogs.py` (when a `QApplication` event filter was still used)
- Python’s traceback / `enum` machinery could also fail while formatting the exception, producing secondary `RecursionError` lines in `sys.excepthook`.

The **top frame** of the traceback was misleading: the bug was not primarily “`QEvent.Type` is broken,” but **stack exhaustion** while Qt was deep inside nested event delivery.

## Background: what changed before the regression

An earlier fix (“Themes page no longer breaks tab order on other pages”) made tab order **correct** by rebuilding the **full** focus chain for the active Settings page, including **every** focusable widget on the Themes page (`theme_focus_chain()` can return 100+ items).

A **previous** “themes tab order fixed” build did less work in one shot (or did not repeatedly combine that work with global focus callbacks), so the process stack stayed shallow enough that the issue did not surface.

## Root causes (two compounding factors)

### 1. Massive synchronous `setTabOrder` on the Themes chain

`_settings_dialog_link_tab_chain` called `setTabOrder(a, b)` for **each consecutive pair** in the Themes list. Each call can synchronously drive Qt’s event pipeline. The app also installs **several** `QApplication` event filters (mini autohide, playlist, keyboard focus, menus, etc.). Many filters run `event.type()` early.

With **hundreds** of `setTabOrder` calls in one go, nesting became deep enough that the next `event.type()` / enum work hit **`RecursionError`**.

**Mitigation (partial):** For Themes only, when the chain length exceeds a small threshold, wire tab order in **chunks** (e.g. 18 pairs per `QTimer.singleShot(0)` tick), then connect category list → first, last → OK, OK → Cancel at the end. See `_schedule_settings_themes_tab_order_deferred` / `_apply_settings_tab_order_chunk` in `modules/dialogs.py`.

### 2. `focusObjectChanged` + full `theme_focus_chain()` on every focus change

While Settings was open, the dialog connected to **`QApplication.focusObjectChanged`** to refresh Left/Right/Enter **shortcuts**.

The handler called `_settings_focus_matches_page_first`, which originally called `_settings_page_focus_chain_widgets(row)`. On the Themes tab that ultimately called **`theme_focus_chain()`** and walked the **entire** theme UI.

`focusObjectChanged` fires for **global** focus changes (and in bursts during widget creation, polish, WebEngine, etc.). That meant **hundreds of full-chain rebuilds** nested inside Qt’s `notify` path, again blowing the stack in the same global `eventFilter`s.

**This was the decisive fix:** stop doing O(n) theme chain work inside that callback.

## Resolution summary

| Issue | Approach |
|--------|----------|
| Hundreds of `setTabOrder` in one stack frame | Chunked deferred wiring for Themes (`row == 2`, chain length > 12). |
| Full `theme_focus_chain()` on every `focusObjectChanged` | Cache **first focusable per row** in `_settings_focus_chain_head_by_row` when tab order is wired; `_settings_focus_matches_page_first` reads the cache only. |
| Shortcut updates re-entering the same notify stack | Debounce shortcut refresh with a **0 ms** single-shot `QTimer` (`_on_settings_focus_shortcut_update` → `_apply_settings_focus_shortcut_update_impl`). |
| `_maybe_rewire_settings_themes_tab_order` during ThemePicker populate | **Coalesce** to one wire per event-loop tick via `_schedule_coalesced_themes_tab_rewire` / `_run_coalesced_themes_tab_rewire`. |

### Related changes (earlier in the same effort)

- Removed **`QApplication.installEventFilter`** on the Settings dialog for keyboard/hover; keyboard navigation uses **`QShortcut`** (`PyQt6.QtGui.QShortcut`) with `WindowShortcut` and focus-aware enabling instead.
- Category list **hover** (icon tint) uses a **`QObject`** filter **only** on the category `QListWidget` viewport, not on the whole application.

## Where to look in code

- `modules/dialogs.py` — `SettingsDialog`, `ThemePickerWidget`, `_SettingsDialogEventFilter`, `_wire_settings_tab_order_for_page`, `_schedule_settings_themes_tab_order_deferred`, `_apply_settings_themes_tab_order_chunk`, `_settings_focus_chain_head_by_row`, `_on_settings_focus_shortcut_update`, `_apply_settings_focus_shortcut_update_impl`, `_schedule_coalesced_themes_tab_rewire`, `_maybe_rewire_settings_themes_tab_order`.

## Verification

- Open Settings → **Nano** → **Themes**: dialog stays responsive; no `RecursionError`.
- Tab order on Themes and other pages should remain consistent with the intended “full chain per active page” behavior, without doing that work inside global focus callbacks.

## Relation to the rest of the app (regular / mini / micro / nano, playlists, popups)

### What was special about Settings/Themes

The failure mode was **stack depth** during Qt event delivery, not “accessibility logic is incorrect.” It took **both**:

1. **Hundreds of synchronous `setTabOrder` calls** in one stack (full Themes chain), and  
2. **`focusObjectChanged` doing O(n) work** (rebuilding that chain) on **every** global focus change while Settings was open.

Other areas—regular / mini / micro / nano, playlist sidebars, detached playlist, volume popup, album-artist / track info popups—typically use **shorter, bounded tab chains** and **do not** rebuild a 100+ widget chain on every focus move. They are **much less likely** to hit the same `RecursionError`. No broad refactor of those flows is required **for this recursion class of bug** specifically.

### Patterns that already match the fix elsewhere

- **Mini autohide + keyboard:** `PlayerWindow._on_app_focus_changed_mini_autohide_keyboard` connects to `focusObjectChanged` but only **restarts a 0 ms single-shot `QTimer`**; real work runs in `_deferred_mini_autohide_kb_focus_check`. Same idea as Settings: avoid heavy or re-entrant work inside Qt’s focus notify path.
- **Application-level event filters** used for mini autohide (mouse, playlist backtab, etc.) generally **return quickly** after a cheap `event.type()` check, which limits how much they amplify nesting when many filters are installed.

### Guidelines for future accessibility / tab-order work

1. **`QApplication.focusObjectChanged`** — Treat as **high-frequency and global**. Prefer **debounce or coalesce** (e.g. 0 ms single-shot timer), **cache** small facts (first/last focusable, “is focus on this page?”), and **never** walk a huge widget tree or rebuild a full focus chain from this signal.
2. **Large `setTabOrder` batches** — If a dialog or popup ever approaches **dozens to hundreds** of consecutive `setTabOrder` pairs in one synchronous call (especially from `showEvent` or inside `notify`), use the Themes pattern: **chunk + defer** with `QTimer.singleShot(0)`, and cancel/replace wiring when the page closes or changes.
3. **New `QApplication.installEventFilter`** — Prefer **scoped** filters (single widget or viewport). Any app-wide filter should **bail out immediately** on unrelated event types.
4. **`KeyboardFocusApplication.notify`** — It observes **all** events; keep the path **cheap** (tight type checks; avoid per-event `findChildren` or other heavy work). If profiling shows cost, reducing unnecessary `unpolish`/`polish` is a valid lever.
5. **Popups with dynamic tab chains** (e.g. `AlbumArtistSupportPopup._album_artist_update_tab_focus_chain`) use the same **`setTabOrder` loop** pattern but with **smaller N** today; revisit chunking only if the chain grows large or wiring runs from handlers that fire in bursts.
6. **WebEngine** — Focus churn from the web view is normal; anything tied to focus should stay **debounced**, as with mini autohide and Settings shortcuts.

### Bottom line

The Themes fix is a **design discipline** reminder: no **huge synchronous tab wiring** plus no **expensive `focusObjectChanged` handlers**. Following that for new Settings-like pages, generated UIs, or large popups prevents the same stack-exhaustion failure mode without rewriting existing mini/micro/nano/playlist accessibility.

## Date / context

Documented from the fix validated in-session (user log ~21:01, Python 3.11.6, PyQt6, Windows).
