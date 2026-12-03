# Menu icon contrast: design and implementation

## Design rule

- **Contrasted icon** when: the item is hovered **or** its submenu is hovered (cursor is in the item rect or in the submenu rect).
- **Idle icon** when: the mouse is over **neither** the item nor the submenu — **instantly**, even if the submenu is still open.

So the parent of a submenu should behave like other items: icon reflects “is the user’s cursor in this item or its submenu?” with no delay.

---

## Two mechanisms (both used)

### 1. MenuIconTintStyle (QProxyStyle) — paint-time

- Installed once as the app style: `app.setStyle(MenuIconTintStyle(app.style()))`.
- In `drawControl(CE_MenuItem, option, painter, widget)`:
  - Reads `option.icon` (from the action’s current icon).
  - Decides “highlighted” from:
    - `State_Selected` or `State_MouseOver`, or
    - fallback: cursor in `option.rect`, or
    - for **parent of submenu**: submenu is visible **and** cursor is in the **item rect** or in the **submenu rect** (global: `sub.mapToGlobal(QPoint(0,0))` + `sub.size()`).
  - If highlighted: tint icon with contrasting color, clear `option.icon`, call base (bg + text), then draw the tinted icon.
  - If not highlighted: tint with `ButtonText` and draw.
- So the style only shows the contrasted icon when the cursor is actually over the item or its submenu. If the submenu is open but the cursor is outside both, the next paint shows idle.

### 2. Hover hook (signals + event filters) — swaps the action’s icon

- Installed per menu when a `QMenu` is shown (app event filter on `Show` → `_menu_icon_install_hover_hook(menu)`).
- **aboutToShow**: `_menu_icon_save_originals(menu)` — save each action’s icon in `_icon_original`.
- **hovered(action)**:
  - Restore **previous** action’s icon to original — **except** keep it tinted only when the cursor is **inside that action’s submenu** (`sub_rect.contains(QCursor.pos())`). If the cursor moved to another menu item or out of the menu, we restore.
  - Set **current** action’s icon to tinted.
  - Store current in `_menu_last_hovered[id(menu)]`.
- **aboutToHide** and **Leave** on the menu: `_menu_icon_restore_all(menu)` — restore all icons, but **skip** actions whose submenu is still visible (so the parent of an open submenu keeps its tint when the whole menu gets Leave).
- **Submenu Leave**: `_SubmenuLeaveRestoreFilter` on each submenu — on `Leave`, call `_menu_icon_restore_parent_if_not_hovered(parent_menu, parent_action)` so we react as soon as the mouse leaves the submenu.
- **Submenu aboutToHide**: same `_menu_icon_restore_parent_if_not_hovered` when the submenu actually closes.

The visible icon is whatever is on the **QAction** at paint time. The style can also re-tint at paint time; the two are aligned by the same rule (cursor in item or submenu).

---

## Restore when leaving submenu / closing submenu

**`_menu_icon_restore_parent_if_not_hovered(parent_menu, parent_action)`**

- Used from: submenu **Leave** and submenu **aboutToHide**.
- Gets `current = parent_menu.actionAt(parent_menu.mapFromGlobal(QCursor.pos()))`.
- Restores the parent’s icon from `_icon_original` **only if** `current is not parent_action` (so when moving from submenu back onto the parent we don’t flash idle then tinted).
- Syncs menu state to cursor: `parent_menu.setActiveAction(current)`, `_menu_last_hovered[id(parent_menu)] = current`, and if `current` is not None, sets that action’s icon to tinted.
- Then **`parent_menu.repaint()`** and **`QApplication.processEvents(ExcludeUserInputEvents)`** so the updated icon and highlight are painted immediately instead of on the next event loop — removes visible delay.

---

## Submenu hook setup

In `_menu_icon_install_hover_hook(menu)`:

- For each action with a submenu (`action.menu()`):
  - Install **`_SubmenuLeaveRestoreFilter(submenu, menu, action)`** on the submenu (once per submenu via `_menu_icon_submenu_hook_done`).
  - Connect submenu **aboutToHide** to `_menu_icon_restore_parent_if_not_hovered(menu, action)`.

So we react both when the mouse **leaves** the submenu (Leave) and when the submenu **closes** (aboutToHide).

---

## Conflict that caused delay (resolved)

The style used to treat “parent of submenu” as highlighted whenever the item was `activeAction` and had a submenu (`action.menu() is not None`), **without** requiring the submenu to be visible or the cursor to be in item/submenu. After the hover hook restored the parent’s icon (e.g. on submenu close or Leave), the next paint would still see “parent with submenu” and **re-tint** the icon, so the icon looked delayed.

**Fix:** The style now highlights the parent only when the submenu is visible **and** the cursor is in the **item rect or submenu rect**. So when the cursor is outside both, the style does not tint and the hook’s restored (idle) icon is what the user sees, with no conflict.

---

## Summary

| Situation | Result |
|-----------|--------|
| Cursor over parent item | Contrasted (hover hook or style). |
| Cursor over submenu | Parent stays contrasted (hook doesn’t restore; style tints). |
| Cursor leaves submenu to elsewhere | Submenu Leave → restore + sync + repaint + processEvents → idle immediately. |
| Cursor leaves submenu back to parent item | Restore logic sees `current is parent_action` → no restore; parent stays tinted. |
| Cursor on another menu item (submenu still open) | Hover hook: cursor not in submenu → restore parent; that item gets tinted. |
| Submenu closes (Escape / click outside) | aboutToHide → same restore/sync/repaint → idle if cursor not over parent. |
