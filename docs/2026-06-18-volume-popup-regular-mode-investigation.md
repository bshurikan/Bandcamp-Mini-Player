# Volume popup — regular mode investigation notes

**Date:** 2026-06-18  
**Status:** Under observation (not reproducible locally)  
**Reporter symptom:** In regular mode, clicking volume turns the button blue but the slider popup does not appear. Nano mode works. May have started after a volume keyboard-shortcut crash; persisted across relaunch for the reporter (unconfirmed).

---

## Fixes already shipped (this session)

| Issue | Fix |
|-------|-----|
| Crash when volume shortcut remapped (`QShortcut` had no `hasFocus`) | `show_volume_control()` only treats `sender()` as anchor when it is a `QWidget`; focus clear guarded with `hasattr(..., "hasFocus")` |
| Volume popup wrong anchor for shortcuts (always top nav / regular) | `_volume_anchor_button_for_current_ui()` picks player-bar / nano / IV button by active mode |
| IV shortcut revealed autohidden chrome | Later changed to anchor using **hidden** IV geometry (`mapToGlobal` on layout) without revealing the player bar |
| IV autohide hid chrome while volume popup open | `hide_both` / `hide_controls` skip while `is_volume_popup_open()` |

---

## Legacy top nav (`self.volume_btn`) — current state

The old **controls bar / top nav** (volume, paste, playlist, menu) is **not shown in the UI** but is **not fully removed from code**.

### What the code does today

1. **Created** during `setup_ui()` — `controls_bar_widget` + `self.volume_btn` (+ paste, playlist, menu buttons).
2. **Removed from layout and hidden** at end of setup:

   ```text
   # Legacy autohide address bar/top nav is disabled.
   # Remove controls bar from the main layout so it doesn't affect geometry ...
   layout.removeWidget(self.controls_bar_widget)
   self.controls_bar_widget.hide()
   self.controls_bar_in_layout = False
   ```

3. **`autohide_address_bar` defaults to `False`** — legacy autohide path is effectively off.
4. Widgets **still exist** as children of the main window; they are hidden, not deleted.

### Where the hidden top-nav volume button is still referenced

| Location | Behavior |
|----------|----------|
| `_set_volume_buttons_active()` | Still sets **checked** + icon on `self.volume_btn` whenever the volume popup opens/closes (alongside player-bar buttons). |
| `_update_volume_button_icon()` | Still updates hidden top-nav icon. |
| `_volume_anchor_button_for_current_ui()` | **Fallback** if the visible player-bar `volume_btn` fails visibility checks — can anchor keyboard shortcuts to the **hidden** top-nav button. |
| `eventFilter()` — click-outside-popup | Only **`obj != self.volume_btn`** is treated as “not the volume toggle”. Clicks on **player-bar** volume are **not** exempt. |
| `show_volume_control(source_btn=self.volume_btn)` | Click handler still connected, but button is not visible/clickable in normal use. |

### User-facing volume buttons (by mode)

| Mode | Volume control used in UI |
|------|---------------------------|
| Regular | `regular_player_widget.volume_btn` (player bar) |
| Mini | `mini_player_widget.volume_btn` |
| Micro | `micro_player_widget.volume_btn` |
| Nano | `nano_player_window.volume_btn` |
| Image viewer | `_image_viewer_controls['volume_btn']` |

Top nav `self.volume_btn` is **not** part of the intended UI in regular / mini / micro.

---

## Could the hidden top nav cause issues?

**Yes — indirectly**, even though users cannot click it.

### 1. Event filter only recognizes top-nav volume (high suspicion)

When the volume popup is open, a **mouse press outside the popup** closes it — **unless** the press target is exactly `self.volume_btn` (hidden top nav).

Clicks on the **player-bar** volume button are **not** exempt. That can cause:

1. **Mouse press** on player-bar volume → treated as outside click → `_hide_volume_popup()`
2. **Release / clicked** → `show_volume_control(source_btn=player_volume_btn)` sees popup still visible → **toggle-close** branch → returns without opening

**User perception:** button flashes blue (checkable state) but no slider; may need a second click, or feel “broken” if popup state is stuck.

Nano has a **single** volume button and the same filter quirk exists there, but nano users may hit fewer race conditions (different window / z-order / workflow).

### 2. Fallback anchor for keyboard shortcuts

If `_visible_volume_anchor_button(regular_player_widget.volume_btn)` fails, shortcuts fall back to **hidden** `self.volume_btn`. Popup may open at an **off-screen or stale** position (old top-nav coordinates), which can look like “nothing happened” while buttons still turn blue.

### 3. Duplicate “active” state sync

Opening the popup checks **both** hidden top-nav and player-bar volume buttons. Unlikely to block the popup alone, but adds confusion when debugging checked state.

### 4. Not disabled — only hidden

The hidden button still has signal connections and participates in logic. It is **not** `setEnabled(False)` or destroyed. Safer long-term: stop using `self.volume_btn` in runtime paths that affect the player-bar UX, or remove the legacy widget entirely.

---

## Other plausible causes (lower confidence)

- **Stuck popup state:** `volume_popup.isVisible()` true but `windowOpacity()` ≈ 0 (interrupted fade). Clicks only hit toggle-close; slider never appears until state resets.
- **Session-only corruption** after the pre-fix shortcut crash (unlikely to survive a **full** process quit; worth confirming reporter fully exited the app / tray).
- **`mini_player_widget.volume_btn`** omitted from `_set_volume_buttons_active()` — mini-only inconsistency, not regular mode.

---

## Suggested hardening (future PR)

1. **Unify volume anchor detection in `eventFilter()`**  
   Exempt **all** real volume buttons (regular / mini / micro / nano / IV + top nav if kept) from “click outside closes popup” on press.

2. **Treat “invisible open” as closed in `show_volume_control()`**  
   If `not isVisible()` or `windowOpacity() < 0.05`, do not take the toggle-close early return; proceed to open.

3. **Remove top-nav fallback for anchoring**  
   In regular / mini / micro, never fall back to hidden `self.volume_btn` for shortcut positioning; use player-bar button or explicit geometry helper.

4. **Legacy cleanup (optional, larger change)**  
   Remove or fully detach `controls_bar_widget` / `self.volume_btn` if no longer needed; keep paste/playlist/menu elsewhere if those features moved.

5. **Optional:** `blockSignals(True)` on checkable volume buttons while applying `_set_volume_buttons_active()` to avoid Qt toggle fighting programmatic state.

---

## Questions to ask the reporter

Please copy/adapt when following up:

1. **Which volume control do you click?** Player bar (under cover art / transport row) — not an old top strip.
2. **Does it fail on the first click every time, or only after using volume keyboard shortcuts / mute shortcut?**
3. **If you click twice in a row**, does the slider appear on the second click?
4. **Does Esc or clicking elsewhere change anything** before you try again?
5. **After the issue appears**, does **Nano mode volume** still work on the first click?
6. **After “normal relaunch”**, did you fully quit (including system tray if enabled) or only close the window?
7. **App version / build** and whether volume shortcuts are remapped from defaults.
8. **Optional:** short screen recording or log snippet from Debug Runner while reproducing (click volume once in regular mode).

---

## Local repro status

Could **not** reproduce “blue button, no slider” in regular mode after the shortcut crash fixes. Treat reporter issue as **intermittent / environment-specific** until more detail is available.

---

## Related code references

| Topic | File | Approx. lines |
|-------|------|----------------|
| Legacy top nav removed from layout | `modules/player_window.py` | ~4856–4862 |
| Top nav `volume_btn` created | `modules/player_window.py` | ~4481–4494 |
| `show_volume_control` toggle-close | `modules/player_window.py` | ~11227–11230 |
| Click-outside-popup filter | `modules/player_window.py` | ~19997–20010 |
| Player-bar volume click | `modules/player_widgets.py` | ~5165–5169 |
| `_set_volume_buttons_active` | `modules/player_window.py` | ~10870–10894 |
