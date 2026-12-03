# Timer Audit: Guarding Against WM Timer Handle Exhaustion

This document is a **thorough audit** of all `QTimer` usage across the Bandcamp Player (all modes: regular, mini, micro, nano, image viewer, dialogs) to identify risks and opportunities for stability improvements related to:

```text
QEventDispatcherWin32::registerTimer: Failed to create a timer (The current process has used all of its system allowance of handles for Window Manager objects.)
```

**No code changes are made in this audit**—analysis, research, and recommendations only. See **References** for existing mitigations.

---

## 1. How the risk arises

- **Windows**: Each `QTimer.singleShot(ms, cb)` and each `QTimer.start(ms)` (repeating or single-shot) registers a **WM timer** via `SetTimer()`. The OS has a **per-process limit** on these timer IDs (~10,000 by default; can be lower under load).
- **One-shots**: A handle is **consumed from creation until the timer fires** (or is stopped). Creating many one-shots in a short burst (e.g. on page load, or on every cover-art reply) can exhaust handles even if callbacks later no-op.
- **Repeating timers**: Each is one handle for the lifetime of the timer. Many long-lived repeaters add up but are bounded.
- **We cannot “clear” the dispatcher**; we can only **create fewer timers**, **stop obsolete ones**, and **reuse** timers where possible (see `docs/rapid-url-switch-timer-handles.md` and `docs/STARTUP_AND_TIMERS.md`).

---

## 2. Repeating timers (inventory)

| Location | Timer name / purpose | When created | When started | When stopped | Risk |
|----------|----------------------|--------------|--------------|--------------|------|
| **player_window.py** | `address_bar_hide_timer` | __init__ | On show/hide schedule | On hide / reschedule | Low – single instance, reused. |
| **player_window.py** | `address_bar_show_timer` | __init__ | On show | – | Low. |
| **player_window.py** | `address_bar_failsafe_timer` | __init__ | On show, reset on activity | On hide / reset | Low. |
| **player_window.py** | `address_bar_mouse_tracker` | __init__ | When needed | – | Low – 100 ms interval. |
| **player_window.py** | `_play_limits_check_timer` | __init__ | First page load (`setup_playback_monitoring`) | – | Low – deferred start, 2.5 s. |
| **player_window.py** | `_button_interception_timer` | On first use | 200 ms debounce | After timeout | Low – single shot behavior, one handle while active. |
| **player_window.py** | `volume_hide_timer` | On first use | When volume popup shown | When hide delay elapses | Low. |
| **player_window.py** | `_fan_runner_sync_timer` | On first sync | 600 ms | Stopped when not needed | Low. |
| **player_window.py** | `_prefetch_artist_bio_timer` | When fan runner load done | 150 ms single-shot style | Stopped in load_url | Medium – created per “load done” path; stopped on next load. |
| **player_window.py** | `_fan_runner_load_done_timer` | When fan runner loading | 400 ms | Stopped in load_url | Same as above. |
| **player_window.py** | `_fan_login_redirect_timer` | When needed | 2000 ms | When login done | Low. |
| **player_window.py** | `_fan_purchased_recheck_timer` | When dialog shown | 1500 ms | Stopped in load_url | Low. |
| **player_window.py** | `_deferred_fan_and_popups_timer` | When needed | 2500 ms | Stopped in load_url | Low. |
| **player_window.py** | `_loading_overlay_failsafe_timer` | When overlay shown | Failsafe sec | When load succeeds / overlay hidden | Low – one per load. |
| **player_window.py** | `_progress100_overlay_fallback_timer` | When progress 100% | 1000 ms | When loadFinished / overlay hidden | Low – one per load. |
| **player_window.py** | `_on_page_loaded_deferred_timer` | First loadFinished | 280 ms single-shot | Restarted each loadFinished; **stopped in load_url** | **Good** – reusable, stopped on new load. |
| **player_window.py** | `_detached_snap_timer`, `_main_snap_timer`, `_linked_move_timer`, etc. | __init__ | When feature used | When done | Low – only when detach/snap active. |
| **player_window.py** | `_playlist_detach_save_timer` | When detach | 500 ms | Restart on change | Low. |
| **player_widgets.py** | `_update_timer` | __init__ | – | – | Low – used for debounced updates. |
| **player_window.py** (modal) | `_autohide_timer` | When modal shown | Interval | When hidden | Low – one per modal. |
| **player_window.py** (modal) | `loading_check_timer`, `controls_autohide_hide_timer` | In dialog | When shown | When hidden | Low. |
| **player_window.py** (modal) | `hover_check_timer` | Tooltip | When hover | When leave / show | Low. |
| **player_window.py** (modal) | `viz_update_timer` | Viz dialog | When shown | When closed | Low. |
| **widgets.py** | `_hover_activate_timer` (Album/Artist/Support popup) | __init__ | showEvent | hideEvent | Low – only while popup visible, 200 ms. |
| **widgets.py** | `_pan_delay_timer` (cover zoom widget) | **Created on each mouse press** when zoomed | Single-shot pan delay | Stopped on release/double-click | **Medium** – new QTimer per press; rapid click could create many. |
| **widgets.py** | `_dismiss_timer` (tooltip/notification) | __init__ | When show | When hide / timeout | Low. |
| **nano_player.py** | `_autohide_timer`, `_autohide_hide_timer` | __init__ | When needed | When hidden | Low. |
| **nano_player.py** | `update_timer` | __init__ | – | – | Low. |
| **playlist.py** | `_resize_mini_mode_timer` | When resizing | 50 ms debounce | When done | Low. |
| **playlist.py** | `_reorder_save_timer` | When reorder | Debounce | When done | Low. |
| **playlist.py** | `_load_album_style_timer` (load menu) | When menu used | – | – | Low. |

**Repeating-timer takeaway**: Most are single-instance, deferred or short-lived. The main **opportunity** is **widgets.py** `_pan_delay_timer`: it **allocates a new QTimer on every mouse press** (when zoomed in); reusing one single-shot timer would avoid handle churn during rapid click/drag.

---

## 3. One-shot timer bursts (inventory by trigger)

### 3.1 Startup / deferred_init (player_window.py)

- Multiple single-shots at 0, 50, 100, 200, 300, 400, 500, 1200, 1500, 4000, 8000, 15000 ms (fade, theme, overlay, fan refresh, backup check, rescue, force_hide).
- **Already optimized** per STARTUP_AND_TIMERS.md (consolidated from previous larger sets).
- **Risk**: Low if startup path runs once; avoid adding more branches that each schedule several new timers.

### 3.2 load_url (player_window.py)

- **Stopped on new load**: `_on_page_loaded_deferred_timer`, `_prefetch_artist_bio_timer`, `_deferred_fan_and_popups_timer`, `_fan_runner_load_done_timer`, `_fan_purchased_recheck_timer`, `_first_playback_check_timer` are all stopped at the start of `load_url`.
- **Created per load**: 250 ms (theme + image viewer), 400 ms (`_sample_album_colors` when album theme), 50 ms (update_and_repaint). No “skip scheduling when in burst” for these—instead, **user-initiated loads are blocked** while `is_loading` or `_url_we_are_loading`, and 0.5 s fallback after last load finished when not logged in. So at most one load proceeds at a time; that load creates a bounded set of one-shots.
- **Risk**: Low given state-based cooldown and timer stops.

### 3.3 on_page_loaded / _on_page_loaded_deferred (player_window.py)

- **Reusable**: `_on_page_loaded_deferred_timer` (280 ms) is a **single** timer, restarted each time; only one handle.
- **One-shots inside deferred callback**: Many `QTimer.singleShot` calls at 200, 300, 500, 600, 800/1200/1500/4500 (ensure_js_setup), 600 (light page), 1000 (dim tracks, create_list), 500 (metadata, super shuffle), 2000/3000/5000 (update check), etc. These run **once per page load** (and only for the “winning” load due to load_id / load_started_count checks).
- **Risk**: Moderate **count** of one-shots per load but **single load** at a time; no rapid re-entry. Consolidating more of these into one or two chained callbacks (e.g. “run A at 300 ms, then B at 600 ms” via one reusable timer) would further reduce handle count.

### 3.4 Cover art / playlist repaint (player_widgets.py)

- **Trigger**: When a cover art image **load completes** (`_on_cover_art_loaded`), in mini mode with visible playlist we run:
  - `force_playlist_refresh()` immediately.
  - **5 × singleShot**: 1, 10, 50, 100, 200 ms for `force_playlist_refresh`.
  - Plus 2 × singleShot(0) (list_widget show, stylesheet), 1 × singleShot(0) (update_widgets).
  - **3 × singleShot**: 10, 50, 100 ms for `force_playlist_repaint`.
- So **up to ~11 one-shots per cover art reply** in that path. If multiple widgets (regular/mini/micro) each get a cover art reply, this can multiply.
- **Load-id check**: The doc mentions checking “load id for that request” with main window’s `_current_load_id`; in code, we only check `url == self._current_cover_art_url`. Stale replies (old URL) may not enter the block if URL already changed; **but** we do not store or check `_current_load_id` on the reply, so under rapid URL change, any reply that still matches `_current_cover_art_url` will run the full burst.
- **Opportunity**: (1) **Reduce burst**: one or two delays (e.g. 0 and 100 ms) with a single callback that does refresh + repaint. (2) **Optional**: set reply property to `parent_window._current_load_id` when requesting and in `_on_cover_art_loaded` skip the whole block (and thus the burst) if that load id is no longer current.

### 3.5 Playlist / resize (playlist.py)

- **resize_with_actual_visibility**: 5 × singleShot(10, 50, 100, 200, 300).
- **resize_regular_mode_with_actual_visibility**: 4 × singleShot(10, 50, 100, 200).
- ** _update_playlist_position_in_mini_mode**: 3 × singleShot(50, 100, 200).
- These run on mode change / resize, not on every frame—bounded but a noticeable burst per transition.
- **Opportunity**: Replace with one or two timers (e.g. 0 and 100 ms) and do work in one callback, or use a single reusable timer.

### 3.6 Menus / track info / reconnect (player_widgets.py, nano_player.py)

- Track/album menu: multiple singleShot(100) for reconnect, singleShot(50) for track info popup. Per menu open.
- **Risk**: Low unless user opens menus extremely rapidly; could cap or debounce if needed.

### 3.7 Modals / image viewer / fullscreen (player_window.py)

- Many singleShot(0, 10, 50, 100, 150, 300, 400, 800, …) for overlay position, layout, hotspot, theme, viz, playlist setup, highlight retries (e.g. 50 ms × several attempts).
- **Risk**: Bounded per dialog open/close; avoid adding more retry chains without consolidating.

### 3.8 create_list_with_retry (player_window.py)

- **Shuffle list**: One path uses **3** singleShots (300, 800, 1500 ms) for `create_list_with_retry` (around line 2449). Another path (on_page_loaded) uses **1** (1000 ms). Doc had mentioned reducing to 2 delays; the 3-delay path still exists and could be aligned to 2 (e.g. 600, 1800 ms) to match STARTUP_AND_TIMERS.

### 3.9 Other (widgets, dialogs)

- **widgets.py**: TrackInfoPopup / ArtistInfoPopup / AlbumArtistSupportPopup – singleShot(0) for lightbox refocus, 50 ms for artist tab fetch; resize/fade chains (10, 50, 100 ms). Bounded per popup.
- **dialogs.py**: Theme apply, color dialog, category list – a few singleShots per dialog operation. Low.

---

## 4. Existing safeguards (summary)

- **State-based cooldown** (rapid-url-switch-timer-handles.md): User-initiated loads are **blocked** while `is_loading` or `_url_we_are_loading`; no new load until current one settles. Reduces timer creation from rapid Next/Previous/playlist click.
- **Stopping previous timers in load_url**: `_on_page_loaded_deferred_timer`, `_prefetch_artist_bio_timer`, `_deferred_fan_and_popups_timer`, `_fan_runner_load_done_timer`, `_fan_purchased_recheck_timer`, `_first_playback_check_timer` are stopped at start of each load so old load’s timers don’t pile up.
- **Reusable deferred loadFinished**: One `_on_page_loaded_deferred_timer` (280 ms), restarted each loadFinished; no new handle per event.
- **Load id / load_started_count**: `on_page_loaded` and deferred callback ignore work when load id or count is stale, so we don’t run redundant work (and avoid logical bugs); timers that do run are still a bounded set per “winning” load.
- **Deferred start of repeating timers**: e.g. `_play_limits_check_timer` started on first page load, not in __init__.

---

## 5. Gaps and opportunities (prioritized)

1. **Cover art reply burst (player_widgets.py)**  
   **High impact.** One cover art load in mini mode with visible playlist creates ~11 one-shots. Reduce to 1–2 timers (e.g. one at 0 ms, one at 100 ms) and do refresh + repaint in a single callback. Optionally add load-id check on reply to skip entirely if URL load has changed.

2. **Pan delay timer (widgets.py – cover zoom)**  
   **Medium impact.** A **new** `QTimer` is created on every mouse press when zoomed in; rapid click/drag creates many timers. Create **one** single-shot timer in __init__ and reuse it (stop, then start with same delay) so only one handle is used.

3. **Playlist resize bursts (playlist.py)**  
   **Medium impact.** 5 + 4 + 3 one-shots per resize/mode change. Consolidate to 1–2 delays and one callback (or one reusable timer) per transition.

4. **create_list_with_retry (player_window.py)**  
   **Low impact.** The 3-delay path (300, 800, 1500) could be reduced to 2 delays (e.g. 600, 1800 ms) to align with STARTUP_AND_TIMERS and slightly reduce handle count when shuffle is active.

5. **on_page_loaded one-shot count**  
   **Low–medium impact.** Many separate singleShot calls in one deferred run. Where possible, chain work in one or two timers (e.g. “at 300 ms do A; at 600 ms do B”) instead of 6+ independent singleShots.

6. **Cover art load-id check**  
   **Optional hardening.** Store `parent_window._current_load_id` on the request/reply when starting cover art load; in `_on_cover_art_loaded`, if current load id != reply’s load id, skip update and **do not** schedule the refresh/repaint burst. Reduces timers when user has already changed URL.

---

## 6. Recommendations (no code changes in this audit)

- **Do first**: Reduce the cover-art playlist refresh burst (item 1) and reuse a single pan-delay timer in the cover zoom widget (item 2). These are localized and high/medium impact.
- **Then**: Consolidate playlist resize timers (item 3) and, if desired, align create_list_with_retry to 2 delays (item 4).
- **Ongoing**: When adding new delayed work, prefer **one** singleShot and batch steps in the callback, or **one** reusable QTimer; avoid new multi-timer bursts in hot paths (load_url, on_page_loaded, cover art, resize).
- **Documentation**: Keep STARTUP_AND_TIMERS.md and rapid-url-switch-timer-handles.md as the canonical strategy; this audit can be referenced from them as a full inventory and opportunity list.

---

## 7. References

- `docs/STARTUP_AND_TIMERS.md` – Startup and first-load timer reduction, theme/overlay behavior.
- `docs/rapid-url-switch-timer-handles.md` – Why we can’t clear the dispatcher; state-based cooldown; stop previous timers; reuse timers.
- Qt: `QTimer`, `QEventDispatcherWin32`; Windows `SetTimer` / WM_TIMER.
