# Session 2026-06-28 - Startup, shutdown, and large-playlist responsiveness

Focus of this session: eliminate GUI-thread stalls across three areas - scrolling/searching very large
playlists (5,000+ items), application **startup** ("rocky" loading overlay), and application
**shutdown** (a stall the moment the shutdown overlay appeared). Recurring theme: **move blocking work
off the GUI thread** (image decode, network HEAD, process enumeration) and **stop doing O(N) or
redundant work** on the hot path.

A temporary main-thread **stall watchdog** was used throughout to capture the exact blocking
main-thread stack for each freeze, then disarmed once the work was done.

---

## 1. Async thumbnail loading (scroll stutter)

**File:** `modules/playlist.py`

**Symptom:** Scrolling large lists (and especially scrolling search results) hitched repeatedly. The
blocking stack pointed at synchronous `QPixmap` load + scale inside the item delegates' `paint()`.

**Fix:** Added a shared `_AsyncThumbnailLoader` (singleton via `get_async_thumbnail_loader()`):
- A daemon worker thread loads/decodes/scales images to `QImage` off the GUI thread.
- Results are marshalled back via a `_decoded` signal (`QueuedConnection`), converted to `QPixmap` on
  the GUI thread, and cached.
- Tracks pending requests (dedupe), failed loads with a short TTL, and weak refs to viewports so it can
  request a repaint only for the affected view.

`PlaylistItemDelegate._get_thumb_pixmap` and `NanoMenuDelegate._get_thumb_pixmap` now delegate to the
loader (passing the `view` for repaint registration) instead of decoding inline. Cache-invalidation
call sites (`clear()` / `pop()`) were redirected to `clear_all()` / `clear_path()` on the shared loader.

**Result:** Cover-art thumbnails stream in asynchronously; painting no longer blocks on disk/scale.

---

## 2. O(dirty) sidebar row refresh

**File:** `modules/player_window.py`

**Symptom:** Micro-stutters during enrichment of large lists - each update scanned all rows.

**Fix:** `_flush_dirty_playlist_rows()` was rewritten to use a cached reverse index built by
`_get_sidebar_norm_item_index(lw, pm)` (`norm_url -> [QListWidgetItem]`). Only the changed
("dirty") URLs are updated, turning the per-flush cost from **O(N)** (all 5,000+ rows) into
**O(dirty)**. On exception the cached index (`lw._norm_item_index` / `lw._norm_item_index_fp`) is
invalidated so it rebuilds cleanly next time.

---

## 3. Main-thread stall watchdog (diagnostics)

**File:** `modules/player_window.py`

To diagnose the freezes, the watchdog was made **opt-in** and given a startup-scoped mode:
- `_start_main_thread_stall_watchdog(threshold_s, *, force=False) -> bool` - only arms when
  `BANDCAMP_STALL_WATCHDOG_MS` is set (or `force=True`); uses a `threading.Event` so it can be stopped
  cleanly; logs the blocking main-thread stack when the GUI thread is unresponsive past the threshold.
- `_stop_main_thread_stall_watchdog()` - stops the watch thread + heartbeat timer.
- `_arm_startup_stall_watchdog()` / `_disarm_startup_stall_watchdog()` - a low-threshold
  (`BANDCAMP_STARTUP_WATCHDOG_MS`, e.g. 400ms) watchdog armed during launch and auto-disarmed when the
  loading overlay hides (with a 45s safety timeout). Armed from `deferred_init`, disarmed from
  `_hide_loading_overlay_immediate`.

This is **off in normal runs**. See the launcher `.bat` note in section 7.

---

## 4. Startup: removed avoidable GUI-thread blocks

**File:** `modules/player_window.py`

Each of these was caught as a discrete `[StallWatchdog] GUI thread blocked` dump and moved off the
launch critical path:

1. **Synchronous redirect `HEAD` (~0.45s, worst case multi-second on a slow network).**
   `load_url(...)` skips `resolve_bandcamp_page_redirect` when `is_startup_load=True` and instead calls
   `_schedule_startup_slug_migration_check(url)`, which runs the redirect resolution on a daemon thread
   and, only if a redirect is found, marshals `_migrate_stale_bandcamp_playlist_url` back to the GUI
   thread via `_ui_invoke`.

2. **IV shader GL probe (~0.5s `QOpenGLContext.create()`).**
   Removed the fixed `3000ms` startup-scheduler entry. The probe now warms **once the first load goes
   idle** (overlay hide) via `_warm_iv_shader_probe_once(...)`, with a `15000ms` scheduler backstop in
   case the idle signal is missed. The image viewer isn't open at launch, so nothing needs it sooner.

3. **Global hotkey-helper stray scan (~0.47s).**
   `_sync_global_hotkeys_helper()` now runs the expensive
   `terminate_all_bandcamp_hotkey_helpers` scan (`psutil.process_iter` + per-process `Path.resolve`)
   on a daemon thread. The **new** helper is launched only **after** the scan completes (marshalled back
   to the GUI thread) so the scan can't kill the freshly spawned helper. A pending-flag guard
   (`_global_hotkeys_sync_inflight` / `_global_hotkeys_sync_pending`) coalesces rapid re-syncs (e.g.
   toggling the setting), and there's a synchronous fallback if the thread can't start.

**What remains at launch (intentionally not touched - core Qt/WebEngine floor):**
- `QWebEngineProfile(...)` creation (~0.8-1.0s)
- the app-wide tooltip/focus-ring QSS repolish (~0.4s) - see section 5
- the first `playlist_sidebar.setVisible(...)` layout pass (~0.4s, intermittent)

---

## 5. App-wide tooltip QSS - attempted defer, then reverted

**File:** `modules/player_window.py`

**Attempt:** The first `QApplication.setStyleSheet(...)` (tooltip + focus-ring QSS) is a whole-app
repolish (~0.4s). We tried deferring it from its 350ms startup delay to fire only after the loading
overlay hides.

**Why reverted:** The frameless **title-bar buttons are hoverable the instant the chrome is visible**,
so their tooltips would render unstyled if the QSS hadn't committed yet. Restored the original behavior
(`_STARTUP_DEFER_APP_QSS_MS = 350`). This repolish is therefore a **required** startup cost, not a
deferrable one.

> Note for future work: if this ever needs optimizing, the safe direction is reducing the *cost* of the
> repolish (e.g. narrower selectors / palette-only tooltip theming) rather than delaying *when* it runs.

---

## 6. Shutdown: removed the initial overlay stall

**File:** `modules/player_window.py`

**Symptom:** The shutdown overlay appeared, **stalled briefly**, then animated smoothly. Phase timing
(`[Shutdown] ... phase_ms=`) showed the first phase, `inputs_hotkeys_devtools`, taking ~593ms - the
freeze happening right as the overlay painted its first frame.

**Root cause:** `_stop_global_hotkeys_helper()` ran the same expensive stray-process scan
(`terminate_all_bandcamp_hotkey_helpers` -> `psutil.process_iter` + `Path.resolve`, ~0.5s) as the
startup path. At a clean exit this is wasted work - we already own the single helper we launched.

**Fix:** `_stop_global_hotkeys_helper()` now only calls `terminate_helper_process(self._global_hotkeys_popen)`
(near-instant) and skips the stray scan. Strays left by a prior crash are still reaped by the scan on
the next **startup**. Its only caller is `closeEvent`, so this is shutdown-only.

**Result:** First shutdown phase drops from ~593ms to single digits; the overlay animates immediately.

**Remaining shutdown cost (left as-is by choice):** `webengine_auth_backup` (~1.5s) copies the cookie
DB + JSON snapshot so login survives a restart, and is deliberately ordered after WebEngine pages are
released (fresh-cookie flush). It also runs again at `atexit` (invisibly, after the window is gone).
This is session-critical I/O; not changed to avoid risking login persistence.

---

## 7. Debug launcher env var

**File:** `App_Launch_Helper_Debug (Full Debug Logging).bat`

- Added `BANDCAMP_STARTUP_WATCHDOG_MS` (set to `400` during profiling), then **set to `0` (off)** for
  normal use. Console banner reflects on/off state with a re-enable hint.
- To profile launch stalls again, set it back to `400`. Shutdown `[Shutdown] ... phase_ms=` lines are
  logged regardless of this setting.

---

## Net effect

- ~1.4s of avoidable main-thread blocking removed from **startup** (redirect HEAD + shader probe +
  hotkey scan).
- ~0.5s removed from the **shutdown** initial stall (hotkey scan).
- Large-playlist scrolling/search no longer blocks on image decode or O(N) row refreshes.
- Remaining startup/shutdown blocks are core Qt/WebEngine costs (profile creation, required QSS
  repolish, session backup) intentionally left in place.

---

## Files touched

- `modules/playlist.py` - `_AsyncThumbnailLoader` + delegate `_get_thumb_pixmap` rewiring.
- `modules/player_window.py` - O(dirty) sidebar refresh, stall watchdog (opt-in + startup-scoped),
  startup off-thread/deferred work, tooltip-QSS revert, shutdown fast hotkey teardown.
- `App_Launch_Helper_Debug (Full Debug Logging).bat` - startup watchdog env var (now off).

(`modules/global_hotkeys_launcher.py` - no change this session; we now call its existing
`terminate_helper_process` fast path at shutdown.)
