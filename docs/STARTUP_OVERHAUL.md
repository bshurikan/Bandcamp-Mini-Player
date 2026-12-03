# Startup Overhaul — Plan & User-Facing Goals

**Status:** Phase 0–2 + Phase 1 implemented (2026-05-27)  
**Last updated:** 2026-05-27  
**Primary code:** `modules/player_window.py`, `modules/player_widgets.py`, `modules/widgets.py` (`AnimatedLoadingOverlay`), `bandcamp_pl_gui.py`

---

## User-facing goals (non-negotiable)

These are the product requirements for this overhaul. Every phase must be judged against them.

### 1. No blank or “half-built” window

Users must **not** see an empty frame, white flash, or chrome without the loading overlay while the app is still setting up.

| Requirement | How we satisfy it |
|-------------|-------------------|
| Window stays hidden (`opacity 0` / not shown) until the **shell is ready** | Keep initial `setWindowOpacity(0)` in `__init__`; only `show()` after chrome + overlay can paint |
| First visible frame = **themed shell + loading overlay** | Shell-first startup (Phase 2): show title bar, central background, and overlay **before** blocking on Chromium |
| Underlay never “naked” during load | `is_loading` + overlay opaque on startup; web view hidden until ready (existing Qt-only path) |
| No welcome flash over overlay when URL pending | `welcome_widget` hidden when `_initial_url_pending` (existing) |

### 2. Seamless theme — visible surfaces first, defer the rest

Users must **not** see unthemed → themed flashing on anything visible at launch (title bar, frame, overlay backdrop, any chrome on screen).

| Surface | At first paint | Deferred (OK) |
|---------|----------------|---------------|
| Title bar / frameless chrome | Themed (`_apply_theme_styles_chrome`) | — |
| Central / window background | Themed | — |
| Loading overlay backdrop | Stable color matching shell (see overlay section) | Optional album-accurate sampling |
| Floating chrome (cog, cover toggle) | Light pass / overlay buttons only (`startup_light_only`) | — |
| Regular player section, playlist, menus | Hidden or behind overlay | `_finish_startup_heavy_regular_theme` **after** overlay stable or hidden |
| App-wide tooltip QSS | — | `_STARTUP_DEFER_APP_QSS_MS` (350 ms) or post-overlay |
| Nano / IV / fan | — | Until after startup complete |

**Rule:** Anything the user can see in the first 300 ms must already match the saved theme palette. Heavy QSS passes run only when those widgets are not visible or when the overlay fully covers them.

Existing hooks (keep and extend):

- `_startup_skip_heavy_regular_theme` / `_startup_full_theme_pass_pending`
- `_STARTUP_DEFER_HEAVY_REGULAR_MS` (220)
- `_apply_theme_styles_chrome()` in `deferred_init` before show

**Phase 1.3 change:** Move scheduler **400 ms** full `_apply_theme_styles()` to **after** startup overlay hide (or playback commit), not during spinner-visible window.

### 3. Silky-smooth loading overlay (highest user-visible priority)

The loading overlay is the **main character** during startup. It must animate smoothly (~60 FPS perceived), not stutter while the rest of the app does heavy work.

**Why it feels choppy today**

1. **Overlay appears late** — `_ensure_web_view_ready()` runs **before** `show()`, so the user waits on a frozen desktop with no UI, then a burst of work (Chromium + show + theme + mode) hits at once.
2. **Main-thread contention** — While the overlay is visible, startup still runs: `apply_mini_mode` + `processEvents`, **400 ms** full theme, **220 ms** heavy regular QSS, geometry sync at **0 / 120 ms**, WebEngine `loadStarted` / progress callbacks.
3. **Repaint driver vs blocking work** — `AnimatedLoadingOverlay` uses a **16 ms PreciseTimer** (`_repaint_driver`) and wall-clock spin math so animation stays correct when events bunch up — but if the GUI thread is blocked for 50–200 ms, frames still **drop** (comment in `widgets.py` acknowledges this).
4. **Geometry churn** — `_startup_refresh_loading_overlay_geometry` scheduled multiple times during mode apply resizes the overlay and forces repaints.

**What we will do (mapped to phases)**

| Fix | Phase |
|-----|-------|
| Show overlay + themed shell **first**, Chromium **after** | 2 |
| No full/heavy theme while overlay visible and animating | 1.3, 3 |
| Reduce `processEvents` / geometry resync during `_startup_scheduler_active` | 1.4 |
| Create overlay in `setup_ui` (or early) so it exists before WebEngine | 2 |
| Defer playlist detach/create until post-500 ms if possible | 1.6 |
| Optional: align overlay `_overlay_bg` with `palette["bg_main"]` so hide transition has no color jump | 4 |
| Optional: “overlay priority mode” — skip non-critical repaints on widgets under overlay during startup | 4 |

**Overlay implementation reference:** `modules/widgets.py` — `AnimatedLoadingOverlay` (`_repaint_driver` 16 ms, `_anim_clock`, startup tips `_tip_timer` 3 s). Do not remove failsafe / minimum 1.2 s startup overlay rules (`STARTUP_OVERLAY_IMPROVEMENT.md`).

### 4. Mid-session URL loads stay smooth

Plan 1 already improved overlay behavior for **album switches**. This overhaul must **not** regress that path. Startup-specific deferrals must be gated on `_is_startup_load` / `_startup_scheduler_active`.

---

## Success metrics

| ID | Metric | Target |
|----|--------|--------|
| **T-shell** | Process start → window visible with themed chrome + overlay | Noticeably faster than today; overlay animating within one frame of show |
| **T-theme-flash** | User-visible unthemed flash | **Zero** on title bar, frame, overlay backdrop |
| **T-overlay-smooth** | Subjective spinner smoothness during startup load | No visible stutter during 1.2 s+ overlay; 60 FPS where CPU allows |
| **T-engine** | `Startup: web engine ready` | May be after T-shell (acceptable if overlay runs smoothly) |
| **T-content** | Overlay hidden, player ready | Same reliability as today (failsafes unchanged) |

Log lines to add (Phase 0): `Startup: t_shell=… t_engine=… t_overlay_hide=…` (+ existing `setup_ui` / `web engine ready` deltas).

---

## Architecture today (brief)

```
__init__  → setup_ui, menu, settings (sync; opacity 0)
deferred_init
  → _ensure_web_view_ready()     ← blocks GUI; user sees nothing
  → show + overlay + scheduler
  → 300 ms load_url
  → 400 ms full theme            ← fights overlay animation
```

**Target architecture (Phase 2):**

```
__init__  → setup_ui including early overlay widget (sync; opacity 0)
deferred_init
  → apply chrome theme
  → show + overlay animating
  → next tick: _ensure_web_view_ready()
  → load_url when engine ready
  → heavy theme only after overlay hide / startup load done
```

---

## Implementation phases

### Phase 0 — Instrumentation (first PR slice)

- [x] Startup timestamp helper + structured log line per cold start (`_log_startup_milestone`, `_log_startup_summary`)
- [ ] Baseline capture on dev machine (regular + album theme, detached playlist on/off)
- [x] This document linked from `PERFORMANCE_FUTURE_IMPROVEMENTS.md`

---

### Phase 1 — Quick wins (theme flash + overlay contention)

**Goal:** Smoother overlay **without** shell-first reorder yet.

- [x] **1.1** Lazy-load `album_theme_cache.json` only when `theme == "album"`
- [x] **1.2** Start `RegularPlayerWidget._update_timer` after `_startup_complete` (`_ensure_playback_ui_poll_started`)
- [x] **1.3** Full/heavy theme after startup overlay hide (`_run_startup_post_overlay_theme`); removed scheduler 400 ms theme step
- [x] **1.4** Trim `processEvents` during `_startup_scheduler_active` in regular `apply_mini_mode`; single overlay geometry sync at 80 ms
- [x] **1.5** Fan refresh removed from 4 s scheduler (fan still via `_schedule_fan_commit_after_playback`); media keys after 500 ms startup complete
- [x] **1.6** Defer detached playlist create/detach when URL pending (`_startup_deferred_detach_pending`)

---

### Phase 2 — Shell-first startup (largest perceived win)

**Goal:** User sees themed shell + **smooth overlay** while Chromium boots.

- [x] **2.1** `AnimatedLoadingOverlay` created in `setup_ui`; WebEngine path reuses it
- [x] **2.2** `deferred_init` shows shell before `_startup_ensure_engine_and_begin_load` (scheduler 100 ms)
- [x] **2.3** Scheduler: engine+load @ 100 ms (was 300 ms load after engine in `__init__` block)
- [ ] **2.4** Mini/micro/nano saved-mode testing (manual)

**Exit:** T-shell ≪ T-engine; user never stares at blank desktop; overlay runs during engine init.

---

### Phase 3 — Slim first `on_page_loaded` (startup only)

**Goal:** No tracklist/theme storm under the spinner.

- [ ] Tier A / B / C deferred work (see prior plan) gated on `_is_startup_load`
- [ ] Fan / update check after playback commit
- [ ] Lazy playlist until user opens or Tier B

---

### Phase 4 — Polish (optional)

- [ ] Overlay backdrop uses `bg_main` from palette (no flash on hide)
- [ ] Optional “Fast startup” setting (aggressive deferral)
- [ ] Tune overlay `_repaint_driver` interval only if profiling shows benefit (default keep 16 ms)

---

## Explicitly out of scope (v1)

- Chromium init on a background thread
- Removing 1.2 s minimum startup overlay / 8 s failsafe / rescue load
- Playback navigation / poll merge changes
- OpenGL IV / global GPU toggles

---

## Regression test matrix

Run after **each** phase.

**Visibility & theme**

- [ ] Cold start, dark / light / album theme — no unthemed flash on title bar or overlay region
- [ ] Window never appears empty (no frame without overlay when URL pending)
- [ ] Overlay spinner animates smoothly for full startup load (subjective + no multi-second freeze)

**Modes & playlist**

- [ ] Saved regular / mini / micro / nano
- [ ] Detached + linked playlist restored
- [ ] Welcome path (no URL)

**Reliability (unchanged)**

- [ ] 8 s failsafe rescue; progress-100 fallback; 15 s backup check
- [ ] `autoplay_on_startup` / auth restore
- [ ] Second album switch overlay still smooth (Plan 1)

**Stress**

- [ ] Album theme + large playlist
- [ ] `interceptor_player_only_test` on

---

## Related docs

| Doc | Topic |
|-----|--------|
| [STARTUP_AND_TIMERS.md](STARTUP_AND_TIMERS.md) | Timer coalescing, theme storm fixes |
| [STARTUP_OVERLAY_IMPROVEMENT.md](STARTUP_OVERLAY_IMPROVEMENT.md) | Minimum overlay time, progress 100% gate |
| [startup-deferred-webengine-theme-cache.md](startup-deferred-webengine-theme-cache.md) | Deferred WebEngine, cache |
| [startup-improvements.md](startup-improvements.md) | Rescue / failsafe |
| [STABILIZATION_AND_STAGED_PIPELINE_SUMMARY.md](STABILIZATION_AND_STAGED_PIPELINE_SUMMARY.md) | M4/M5 playback vs fan |
| [TIMER_BUDGET.md](TIMER_BUDGET.md) | Poll merge (mid-session; defer timer start at startup) |
| [PERFORMANCE_FUTURE_IMPROVEMENTS.md](PERFORMANCE_FUTURE_IMPROVEMENTS.md) | Plan 2 backlog |

---

## Implementation order (ready to proceed)

| Step | Deliverable | User-visible |
|------|-------------|--------------|
| **1** | Phase 0 logging + Phase 1.1–1.4 | Smoother overlay; less theme flash |
| **2** | Phase 1.5–1.6 + regression pass | Same |
| **3** | Phase 2 shell-first | Instant themed shell; overlay during Chromium |
| **4** | Phase 3 startup `on_page_loaded` tiers | Smoother hide → content |
| **5** | Phase 4 if needed | Polish |

**Recommended first implementation batch:** Phase 0 + Phase 1 (items 1.3 and 1.4 directly target overlay choppiness and theme flash).

---

## Change log

| Date | Note |
|------|------|
| 2026-05-27 | Initial plan: user goals (no blank window, visible-surface theme, silky overlay), phases 0–4, ready to implement |
| 2026-05-27 | Implemented Phase 0–2 + Phase 1 in `player_window.py`, `player_widgets.py` |
| 2026-05-27 | Fix: `apply_mini_mode` without WebEngine for Qt; `_finalize_startup_chrome_after_overlay`; startup failsafe 12s |
| 2026-05-27 | Fix: defer full regular/playlist chrome until overlay hides; failsafe keeps overlay on retry; idle-page path without reload flicker |
