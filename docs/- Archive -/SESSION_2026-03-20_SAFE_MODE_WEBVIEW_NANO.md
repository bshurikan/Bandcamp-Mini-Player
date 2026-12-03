# Session notes: pressure safe mode, WebView inspect, nano/login (2026-03-20)

This document summarizes engineering work from a focused session on **stability under timer/USER-object pressure**, **developer “Show Underlying WebView”**, and **reliable transitions from nano mode** when opening the main **WebEngine** surface (login or inspect).

---

## 1. Pressure safe mode (`_is_pressure_safe_mode_active`)

**Goal:** One central predicate so hot paths can defer non-critical work when the process is already under stress.

**Behavior:** Returns `True` when either:

- **Degraded mode** is active (`_is_degraded_mode_active()`), or  
- **USER object pressure** is considered elevated (`_is_user_object_pressure_elevated()` — e.g. high GDI/User handle count on Windows).

**Usage:** Consolidates checks that previously duplicated “degraded OR high pressure” logic (e.g. listen-limit popup suppression, fan refresh deferrals, theme/tracklist extras, autoplay-related paths — see call sites in `player_window.py`).

**Related:** `_maybe_preemptive_pressure_recovery()` can trigger one-shot recovery when USER object counts spike (rate-limited), tying into existing timer-exhaustion recovery.

**Primary implementation:** `modules/player_window.py` — `_is_pressure_safe_mode_active()`, `_maybe_preemptive_pressure_recovery()`.

---

## 2. “Show Underlying WebView” (developer / debug)

**Goal:** Temporarily hide the normal Qt player chrome and show the **live main `QWebEngineView`** (same profile as playback), for debugging layout/login/cookies without navigating away through a separate window.

**UX:**

- Menu action: **“Show Underlying WebView”** (checkable); when enabled, player UI is hidden and the web page is visible; uncheck or use the on-screen close control to return.
- **Scrollbar styling** injected for consistency with the app theme where applicable.
- **No fade-from-zero opacity** on the WebEngine path — starting at `QGraphicsOpacityEffect` 0 caused a **blank white** first paint with WebEngine; show path uses full opacity when presenting the view.
- **Focus restoration** after Settings/theme changes (`_restore_webview_inspect_input_focus` and related helpers) so the WebView doesn’t stay “dead” after dialogs.

**Visibility:** Controlled with other developer options (e.g. `show_developer_options_in_menu`); Settings dialog applies visibility for the inspect action via `_apply_developer_menu_visibility` in `modules/dialogs.py`.

**Nano:** The nano window exposes the same inspect action (shared behavior with the main window menu).

**Primary implementation:** `modules/player_window.py` — `_enter_webview_inspect_mode`, `_exit_webview_inspect_mode`, `_on_webview_inspect_menu_toggled`, inspect close button, focus helpers.

---

## 3. Settings dialog and WebView interaction

**Change:** `SettingsDialog` uses **`Qt.NonModal`** window modality so opening Settings while WebView inspect (or similar) is active does not **steal modality** in a way that left the WebView unfocusable or broken after close.

**Developer menu:** Settings continues to sync visibility of **WebView inspect** and other dev actions through `_apply_developer_menu_visibility`.

**Primary file:** `modules/dialogs.py` — `setWindowModality(NonModal)`, `_apply_developer_menu_visibility`.

---

## 4. Nano → main WebEngine: login and WebView inspect

**Problem:** From **nano mode**, opening **login** or **Show Underlying WebView** could leave the **nano window visible** beside the regular window because:

- `_exit_nano_mode()` could return early if `_main_window_hidden_for_nano` was **out of sync** with actual nano visibility, or  
- **URL loading** could block mode switch via `_mode_switch_blocked_while_url_loading()` unless forced.

**Solution:**

1. **`_exit_nano_mode(force: bool = False)`**  
   - Relaxed early exit: if the “hidden for nano” flag is false but the **nano window is still visible**, log and **still run cleanup**.  
   - When `force=True`, **do not** return early only because a load is in progress (inspect/login must always be able to tear down nano).

2. **`_prepare_main_window_for_full_webview(context)`**  
   - Calls **`_exit_nano_mode(force=True)`** when nano is in use (flag set **or** nano window visible).  
   - **Belt-and-suspenders:** force-hide `nano_player_window` and `nano_detached_playlist_window` if still visible; set **`_main_window_hidden_for_nano = False`**.

3. **Callers:**  
   - **`_show_bandcamp_login_dialog`** → `_prepare_main_window_for_full_webview("login")`  
   - **`_enter_webview_inspect_mode`** (or equivalent entry) → `_prepare_main_window_for_full_webview("webview_inspect")`

**Default `force=False`** remains for normal paths (e.g. change-event restore, nano “restore” button) so loading guards still protect everyday mode switches.

**Primary implementation:** `modules/player_window.py` — `_prepare_main_window_for_full_webview`, `_exit_nano_mode`, `_show_bandcamp_login_dialog`, webview inspect entry.

---

## 5. Force Auth Restore (menu placement)

**Change:** **“Force Auth Restore on Startup”** was removed from the **hamburger / main** menu surface; it remains available under **Settings → Advanced** (action kept for dialog sync but not shown on the main menu).

**Primary file:** `modules/player_window.py` — `force_auth_restore_on_startup_action.setVisible(False)` while building the main menu.

---

## 6. Other fixes from the same effort

| Issue | Fix (short) |
|--------|-------------|
| Crash in thumbnail loader `_finished` (`QPixmap` has no `has_url`) | Inner pixmap variable renamed so it no longer **shadowed** the playlist manager `pm`. |
| Fan account menu stuck “loading” on first URL when `data_fan_used=False` | Completed callback path + coalesced retry (`refresh_fan_account_menu_state_if_stale`, minimal interval). |
| WebView blank/white on first open | Avoid **opacity 0** + WebEngine combo; present WebView at full opacity for that path. |

---

## 7. Files touched (reference)

| File | Role |
|------|------|
| `modules/player_window.py` | Pressure safe mode, WebView inspect, nano exit + `force`, login prep, menu/auth visibility, thumbnail/fan fixes |
| `modules/dialogs.py` | Non-modal Settings, developer menu visibility (incl. WebView inspect) |
| `modules/nano_player.py` | Shared WebView inspect action from nano |

---

## 8. How to verify quickly

1. **Nano + WebView inspect:** Enter nano → enable “Show Underlying WebView” → main WebEngine visible, **nano windows gone**, return via uncheck/close.  
2. **Nano + login:** From nano, start login flow → same **clean handoff** to main window.  
3. **Pressure safe mode:** Under degraded or elevated USER pressure, non-critical popups/deferrals back off without spamming timers (see logs / behavior for listen-limit and fan refresh).

---

---

## 9. Follow-up: single shared Bandcamp tracklist DOM extract (post-session refactor)

**Problem:** On URL load, the regular tracklist, playlist **Tracks** tab, and **Tracklist** popup menu each ran their own `runJavaScript` over `#tracklist` — redundant work during the heaviest part of navigation.

**Approach:**

- **`modules/bandcamp_tracklist_extract.py`** — canonical `TRACKLIST_EXTRACT_JS` (one IIFE returning track rows).
- **`PlayerWindow.fetch_bandcamp_tracklist_from_page()`** — coalesces calls per URL (cache + pending callbacks + nonce on navigation); invalidates on `load_url` via `_invalidate_bandcamp_tracklist_page_cache()`.
- **`PlayerWindow._refresh_all_tracklist_uis_from_shared_fetch()`** — progress-100 and on-loaded deferred steps call **one** fetch, then broadcast to `apply_tracklist_from_raw_tracks` on regular + playlist sidebars.
- **`RegularPlayerWidget.apply_tracklist_from_raw_tracks`** / **`PlaylistSidebar.apply_tracklist_from_raw_tracks`** — populate from shared result; **`_show_track_menu`** uses the same fetch (fallback `TRACKLIST_EXTRACT_JS` only if fetch missing).

*This is a session log for maintainers; behavior is defined by the code cited above.*
