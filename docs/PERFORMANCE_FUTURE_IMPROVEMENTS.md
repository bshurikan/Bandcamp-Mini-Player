# Performance — Future Improvements & Notes

This document captures **optional** performance and smoothness work discussed in May 2026. It is a planning reference, not a commitment to implement. Overall app performance is already in good shape for testers; the highest **perceived** friction for many users remains the **loading overlay** during URL changes, which has had many targeted fixes (see [Loading overlay](#loading-overlay-smoothness) below).

**Related docs**

- [STARTUP_OVERHAUL.md](STARTUP_OVERHAUL.md) — **cold launch plan** (shell-first, visible-surface theme, silky overlay; implementation ready)  
- [TIMER_BUDGET.md](TIMER_BUDGET.md) — timer ownership and coalescing rules  
- [Logs/session-2026-05-17-super-shuffle-and-boundary-navigation.md](../Logs/session-2026-05-17-super-shuffle-and-boundary-navigation.md) — §6 polling budget; §4–6 playback navigation future work  
- [continuous-playback-last-track-debug.md](continuous-playback-last-track-debug.md) — end-of-album heuristics and poll interval  
- [playlist-sidebar-detach-reattach-and-player-sync.md](playlist-sidebar-detach-reattach-and-player-sync.md) — linked detached playlist drag sync (implemented May 2026)

---

## Current assessment (May 2026)

| Area | Status |
|------|--------|
| **General runtime** | Good — phased startup, timer coalescing, pressure safe mode, HQ decode off GUI thread, IV particle governor |
| **Linked detached playlist drag** | Fixed — synchronous edge-relative follow, frozen offset during drag, screen-edge vs player-edge separation |
| **Loading overlay** | Still the main smoothness concern; many prior fixes; diminishing returns on small tweaks |
| **Playback polling** | Works reliably; consolidation is an optimization, not a blocker |

---

## Playback poll consolidation / gating

### What runs today (regular mode, page loaded)

| Timer | Interval | Role |
|-------|----------|------|
| `BasePlayerWidget._update_timer` | **200 ms** | Large JS poll: progress, play/pause, buffering, artist/album/track, track number, credits, supporters, etc. |
| `_playback_check_timer` | **1 s** | Small JS poll: `bandcampTrackFinished`, `bandcampAlbumFinished`, session-back flags, idle-reclaim pause state |
| `_track_number_check_timer` | **1 s** | Separate JS poll: current track index (shuffle sync, notifications) |
| `_progress_effect_timer` | **33 ms** | UI only when progress bar effect is on and playing |

There is already partial gating:

- **Image viewer open:** track-number polling stops; finish polling stays active (continuous playback must still advance albums).
- **Pressure / backpressure mode:** both 1 s timers pause; retry via coalesced `setup_playback_monitoring`.
- **First playback:** separate 200 ms `_first_playback_check_timer` until playback starts.

### Overlap / waste

1. **Track number is read twice** — inside the 200 ms script (`info.trackNumber`) and again in `_update_current_track_number` at 1 s.
2. **Regular 200 ms poll may run while nano is active** — nano has its own 500 ms `update_timer`; regular widget timer starts at init and is not obviously stopped in nano mode.
3. **Finish-flag poll at 1 s** is cheap per tick but adds timer + callback churn during album switches when the heavy 200 ms poll is already running.

### Expected benefit

- **Noticeable** during rapid album switching and long sessions on slower machines.
- **Subtle** during simple playback with regular UI visible.
- **Not** as impactful as major UX fixes (e.g. linked playlist drag, overlay flash fixes).

### Reliability

Consolidation **can** stay reliable if:

- Flag handling stays **read → clear → handle** in one callback (no split across two timers firing the same handler).
- Shuffle index sync and autoplay notification suppression keep existing code paths (`_should_suppress_autoplay_track_ui`, `_shuffled_track_index`, etc.).
- A **slow fallback path** remains when regular chrome is hidden (nano, minimized, IV, pressure mode, `is_loading`).

The 1 s interval was chosen for **timer budget**, not because faster polling breaks correctness. Merging finish flags into the 200 ms path when visible can **improve** end-of-track responsiveness (up to ~800 ms sooner). Risk is **double-firing** or **semantic drift**, not “polling too fast.”

### Recommended phases (implement in order; revert per phase if needed)

#### Phase 1 — Gating only (low risk, do first)

- Stop regular `_update_timer` when nano mode is active (nano already polls at 500 ms).
- Stop `_track_number_check_timer` when regular player is visible and 200 ms poll is running.
- Optionally slow or stop `_playback_check_timer` when **paused** and continuous playback is off (needs careful definition of “continuous”).

**Performance:** good. **Reliability:** very high — mostly turning timers off.

#### Phase 2 — Merge track index (medium-low risk)

- When `trackNumber` changes in the 200 ms poll result, call the same logic as `_update_current_track_number` (shuffle index, Super Shuffle visit tracking, notifications).
- Retire the dedicated 1 s track-number timer in regular mode.

**Performance:** moderate+. **Reliability:** high if handlers are shared, not duplicated.

#### Phase 3 — Merge finish flags (medium risk, test heavily)

- When regular player is visible and playing: read finish flags from the same tick (extend 200 ms JS tail **or** invoke `check_playback_finished` from the 200 ms callback when appropriate).
- Keep **1 s fallback** when regular UI is hidden, IV open (optional — today IV keeps 1 s finish poll), pressure mode, or during load.

**Performance:** moderate. **Reliability:** good if existing `_handle_track_finished` / `_handle_album_finished` paths are unchanged.

### What not to do in the same pass

- Remove the 1 s timer globally without a fallback.
- Merge polling together with **playback boundary / navigation refactor** (session log §5 — separate correctness project).
- Ship Phase 3 without a regression matrix (see below).

### Suggested test matrix (playback poll changes)

- [ ] Continuous playback — album auto-advance at last track (repeat off)
- [ ] Repeat album / repeat track / repeat off at boundaries
- [ ] Shuffle tracks + Super Shuffle — index sync, session back, boundary next/prev
- [ ] Rapid album switching (10–20 URLs) — no timer exhaustion, no double advance
- [ ] Image viewer open during album end — still advances if continuous
- [ ] Nano mode — playback and track info still update; no duplicate heavy polls
- [ ] Autoplay + track-change notifications — no double toast after artist-default track
- [ ] Idle pause memory reclaim — still triggers after configured pause duration
- [ ] Pressure safe mode — timers recover after burst

---

## Other optional optimizations (lower priority)

These were noted in a full-app review; none block testers.

| Item | Impact | Effort | Notes |
|------|--------|--------|-------|
| IV viz default 30 FPS | IV CPU | Low | Software paint path; governor already helps |
| Progress effect timer (33 ms) | Low–medium | Low | Verify fully stops when effect off or paused |
| Mini autohide timer reuse | Low | Low | Align with IV/nano single-timer pattern |
| Linked playlist move timer (8 ms) | Low | Low | Was 125 Hz during drag; drag sync now synchronous |
| Theme apply batching | Medium on palette churn | Medium | Full `_apply_theme_styles` on every sample |
| Mini blur (`QGraphicsBlurEffect`) | Variable by GPU | Medium | Cached downscaled blur like letterbox path |
| Playback state machine refactor | Correctness + eventual perf | High | Session log §5–6 |

---

## Linked detached playlist (completed May 2026)

Problems addressed:

1. **Drift / overlap during drag** — throttle-only follow lagged main window; fixed with synchronous edge-relative follow during drag.
2. **Vertical bobbing / accidental unlink** — playlist moved before main corrupted frozen offset; fixed with main-first move, frozen `_frozen_playlist_link_offset`, ignore detached Move handler during main drag.
3. **Jump off screen at monitor top/bottom** — `_windows_docked_edge` (screen snap) conflated with player attachment side; fixed by inferring attachment side from offset only during link positioning.

Post-drag realign (0 ms + 30 ms) retained as cheap insurance.

---

## Loading overlay smoothness

### Why it’s hard

The overlay sits on top of **Qt WebEngine**, which has non-deterministic signal order (`loadStarted` / `loadFinished` / progress), intermediate documents on redirect, and “document loaded ≠ player ready.” Many fixes target **correctness** (no flash, no early hide) rather than **feel** (silky fade, zero perceived jank).

### What’s already been tried (see linked docs)

| Doc | Focus |
|-----|--------|
| [loading-overlay-flash-fix.md](loading-overlay-flash-fix.md) | Flash off/on when switching URLs; defer + load-started count |
| [STARTUP_OVERLAY_IMPROVEMENT.md](STARTUP_OVERLAY_IMPROVEMENT.md) | Minimum 1.2 s startup overlay; wait for progress 100% or 2 s |
| [startup-load-reliability.md](startup-load-reliability.md) | Late recovery, failsafe reload, autoplay delay after recovery |
| [STABILIZATION_AND_STAGED_PIPELINE_SUMMARY.md](STABILIZATION_AND_STAGED_PIPELINE_SUMMARY.md) | Staged pipeline, fan refresh after playback commit |
| [autoplay-reload-failsafe-micro-chrome-entry.md](autoplay-reload-failsafe-micro-chrome-entry.md) | Failsafe reload overlay suppression |

Implementation hotspots: `load_url`, `on_page_load_started`, `on_page_loaded`, `_on_page_loaded_deferred`, `fade_in_page`, `force_hide_overlay`, `_progress100_*` timers, `_loading_overlay_failsafe_timer`.

### Realistic expectations

Further overlay “smoothness” may require **product tradeoffs**, not just timer tweaks:

- **Longer minimum overlay** — smoother mentally, slower perceived navigation.
- **Fade-only hide without early chrome paint** — less flash, longer blank or partial UI underneath.
- **Defer all post-load work** (theme sample, tracklist, fan menu) until after fade completes — less stutter during fade, later feature availability.
- **Static overlay asset / GPU layer** — reduce repaints during WebEngine load spikes (platform-specific).

### Ideas if revisiting overlay feel (unverified)

1. **Single overlay animation curve** — one eased opacity animation tied to “ready” gate, no intermediate show/hide toggles from competing timers.
2. **Coalesce all overlay state changes** — one “overlay controller” state machine (`hidden | showing | visible | hiding`) instead of multiple code paths calling show/hide.
3. **Profile before/after** — log timestamps: `setUrl` → last `loadStarted` → progress 100 → `force_hide_overlay` → first tracklist paint; find which gap users feel.
4. **Optional “Cinematic load” setting** — longer minimum overlay + slower fade for users who prefer smooth over snappy.

These are exploratory; prior attempts suggest **diminishing returns** without a larger overlay architecture pass.

---

## Playback navigation (separate from polling)

Session log §4–6 describes a larger **correctness and architecture** effort (boundary navigation, single navigate API, reduced competing JS paths). That improves reliability and may reduce duplicate work eventually, but is **not** the same as poll consolidation and should stay a separate project with its own test plan.

---

## Suggested priority order

1. **Tester feedback** — prioritize what users actually report.
2. **Loading overlay** — only if pursuing a dedicated overlay state-machine / profiling pass; otherwise accept current behavior as stable.
3. **Playback poll Phase 1** — if album-switch stutter appears in profiles or reports.
4. **Playback poll Phases 2–3** — after Phase 1 proves stable.
5. **IV / theme / blur polish** — as optional quality passes.

---

## Change log

| Date | Note |
|------|------|
| 2026-05-18 | Initial doc: playback poll phases, linked playlist fixes, loading overlay notes, priority order |
