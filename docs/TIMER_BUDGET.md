# Timer budget (QTimer / QEventDispatcherWin32)

Windows has a per-process limit on timer handles (~10k–16k). To avoid "Failed to create a timer" exhaustion, we govern usage with:

- **One timer per responsibility** – reuse a single `QTimer` for each concern (debounce, poll, defer) instead of creating new ones or using many `QTimer.singleShot` calls.
- **Lazy init** – create timers only when the feature is first needed (e.g. play-limits check after first load, fan sync on first URL change).
- **Stop when not needed** – stop recurring or single-shot timers when the window is hidden, mode changes, or the feature is disabled.
- **Prefer one stepped timer over many singleShots** – for “run at 50 ms, 100 ms, 150 ms” patterns, use a single reusable timer that runs a step index and reschedules itself.

---

## player_window.py

| Timer / name | Type | Created | Started | Stopped | Purpose |
|-------------|------|---------|---------|---------|---------|
| `_startup_scheduler_timer` | single-shot | Lazy (first startup) | At window show | When all steps done | One timer for all startup phases (50–15000 ms) |
| `_detached_snap_timer` | single-shot | __init__ | On drag move | On fire | Debounce playlist window snapping |
| `_playlist_release_window_timer` | single-shot | __init__ | On unlink | On fire | Brief “release window” after unlinking |
| `_main_snap_timer` | single-shot | __init__ | On main window drag | On fire | Debounce main window snapping |
| `_linked_move_timer` | recurring (8 ms) | __init__ | When linked + moving | When idle | Smooth linked detached playlist move |
| `_nano_playlist_release_window_timer` | single-shot | __init__ | On nano unlink | On fire | Release window for nano playlist |
| `_play_limits_check_timer` | recurring (2.5 s) | __init__ | First load (setup_playback_monitoring) | — | Bandcamp listen-limit dialog check |
| `_listen_limit_after_autoplay_timer` | single-shot | __init__ | After autoplay | On fire | One-off listen limit check |
| `_login_check_timer` | recurring (1.2 s) | Lazy | When login dialog open | When dialog closed | Poll for login success |
| `_button_interception_timer` | single-shot | Lazy | After DOM/playlist change | On fire | Debounce next/prev button setup |
| `_thumbnail_fetch_next_timer` | single-shot | Lazy | After each fetch | On fire | Schedule next thumbnail fetch |
| `_cover_ready_fade_in_delay_timer` | single-shot | Lazy | When cover ready | On fire | Delay before cover fade-in |
| `volume_hide_timer` | single-shot | Lazy | When volume popup shown | On fire / hide | Auto-hide volume popup |
| `_fan_runner_sync_timer` | single-shot | Lazy | On URL change (after _startup_complete) | On fire | Debounce fan runner URL sync; deferred until startup to avoid handle spike |
| `_fan_runner_load_done_timer` | single-shot | Lazy | After fan runner load | On fire | Refresh fan state after load |
| `_prefetch_artist_bio_timer` | single-shot | Lazy | After fan load | On fire | Prefetch artist bio for image viewer |
| `_fan_login_redirect_timer` | recurring (2 s) | When poll started | When fan login redirect poll | When poll stopped | Poll for redirect after fan login |
| `_refresh_album_info_popup_timer` | single-shot | Lazy | On album info open/update | On fire | Refresh album info popup content |
| `_fan_purchased_recheck_timer` | single-shot | Lazy | After fan state save (wishlisted, not purchased) | On fire | Recheck purchased state |
| ~~`_play_limit_bypass_retry_timer`~~ | — | — | No longer used (purchased-album bypass removed; user logged in) | — | — |
| `_deferred_fan_and_popups_timer` | single-shot | Lazy | On load | On fire | Deferred fan + popups work |
| `_on_page_loaded_deferred_timer` | single-shot | Lazy | On loadFinished | On fire | Defer overlay-hide after load |
| `_on_loaded_deferred_work_timer` | single-shot | Lazy | On page loaded | Multi-step (300/100/200/100) | Cover/tracklist/repaint deferred work |
| `_play_pending_after_load_timer` | single-shot | Lazy | When play pending | On fire | Trigger play after load |
| `_late_recovery_autoplay_timer` | single-shot | Lazy | Recovery path | On fire | Late autoplay recovery |
| `_autoplay_retry_check_timer` | single-shot | Lazy | After load | On fire | Retry autoplay check |
| `_playlist_detach_save_timer` | single-shot | Lazy | On detached move/resize | On fire | Debounce save detached position |
| `_reattach_deferred_timer` | single-shot | Lazy | On reattach | Step chain | Single timer for reattach resize/finalize steps |
| `_loading_overlay_failsafe_timer` | single-shot | Lazy | On load start | On load success / cancel | Force-hide overlay if load stalls |
| `_progress100_overlay_fallback_timer` | single-shot | Lazy | When progress 100% | On fire / load done | Fallback hide overlay |
| (address_bar_*) | — | Removed | — | — | Autohide address bar timers removed |
| (_idle_palette_prefill_timer) | — | Disabled | — | — | Idle palette prefill disabled |

---

## Playback polling (merged vs slow)

When **regular mode** is active (`mini_mode_state == 0`, not loading, image viewer closed):

- **`regular_player_widget._update_timer`** (200 ms): progress, metadata, **track index**, and **finish flags** (finish handled every 5 ticks ≈ 1 s).
- **`_playback_check_timer`** / **`_track_number_check_timer`** (1 s): **stopped** — avoids duplicate `runJavaScript` round-trips.

When **mini/micro** or **image viewer** (or pressure-safe load):

- UI poll slows to **1000 ms** (or nano uses its own 500 ms timer).
- **1 s** `_playback_check_timer` runs finish checks; `_track_number_check_timer` runs except in image viewer (finish only).

Constants: `PLAYBACK_UI_POLL_INTERVAL_MS`, `PLAYBACK_UI_POLL_SLOW_INTERVAL_MS`, `PLAYBACK_FINISH_MERGED_POLL_TICKS` in `app_constants.py`. Sync: `PlayerWindow._sync_playback_poll_timers()`.

**DEBUG profiling:** With console/file log level `DEBUG`, grep `[WebEnginePoll]` for rolling `runJavaScript` dispatch rates (`playback_ui_poll`, `playback_finish_poll`, `track_number_poll`, `nano_ui_poll`) every ~10s. No work when DEBUG is off.

---

## player_widgets.py (RegularPlayerWidget)

| Timer | Type | Purpose |
|-------|------|---------|
| `_update_timer` | recurring (200 ms regular / 1000 ms mini) | Playback UI + merged track/finish poll when regular |
| `_tracklist_retry_timer` | single-shot (reused) | Single timer for all _update_tracklist retries (500/1000 ms); avoids one singleShot per retry → handle exhaustion and "repeats to infinity" when limit hit |

---

## nano_player.py

| Timer | Type | Created | Purpose |
|-------|------|---------|---------|
| `_glow_anim_timer` | recurring | __init__ | Sliver glow animation |
| `_event_decay_timer` | recurring (45 ms) | __init__ | Event decay for sliver |
| `_loading_anim_timer` | recurring | __init__ | Loading indicator animation |
| `_autohide_timer` | recurring (100 ms) | __init__ | Check autohide region |
| `_autohide_hide_timer` | single-shot | __init__ | Delay before hide |
| `update_timer` | recurring (500 ms) | On show | Track info / cover update |
| `_position_save_timer` | single-shot | Lazy | Debounce nano position save |

---

## playlist.py

| Timer | Type | Created | Purpose |
|-------|------|---------|---------|
| `_resize_mini_mode_timer` | single-shot | Lazy (on parent_window) | Debounce resize in mini mode |
| `_reorder_save_timer` | single-shot | Lazy | Debounce save after reorder |
| `_load_album_style_timer` | recurring (80 ms) | Lazy (per load menu) | Load menu row style update |

---

## Guidelines

1. **New timer** – Prefer reusing an existing timer (same concern) or a stepped timer with a step index. If you add a new one, add it to this doc and use lazy init.
2. **singleShot chains** – Replace patterns like `singleShot(50, a); singleShot(100, b); singleShot(150, c)` with one timer that runs steps and reschedules (see `_reattach_deferred_timer`).
3. **Debounce** – One timer per debounced action: stop, then start(delay). Never create a new QTimer per event.
4. **Recurring** – Prefer intervals ≥ 100 ms; stop when the feature is not active (e.g. window hidden, mode switched).
