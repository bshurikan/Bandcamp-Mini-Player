# PLAN: Image Viewer Effects Smoothness (Low-Risk Phased Approach)

Status: **Phase 1 (partial)** + **Phase 2 (early).** Item **3** (tooltip / repaint coalescing) is in `modules/player_widgets.py`. Items **1** / **2** were tried and **not kept**. Image viewer viz/particle/performance menus still use blocking `exec()` (a non-blocking viz pilot was reverted). Phase 2 now includes an **FPS-driven particle guard** (default ON, toggle in performance menu) that temporarily scales particle count while preserving user speed/count settings as baseline.

Goal: Reduce visualization/particle stutter when opening menus/tooltips in image viewer mode while preserving current visuals on capable PCs.

---

## What we are optimizing

Reported symptom:
- Visualizations and particle effects can hitch when opening image viewer menus/tooltips.

Current context:
- Effects are driven by a timer in image viewer (`viz_update_timer`) with configurable target FPS.
- Viz/particle/performance popups are currently opened via blocking menu dialogs in parts of the image viewer flow.
- Menu/tooltip interactions can trigger repaint/style/focus work while effects continue updating.
- Rendering path is software-first for reliability; CPU contention is expected under UI bursts.

Primary objective:
- Keep animation smooth during interactive UI moments (menus/tooltips), not just in idle playback.

---

## Guiding principles

- Favor low-risk runtime throttling over architectural rewrites.
- Keep defaults visually rich on strong machines.
- Make quality reduction temporary and state-driven (e.g., only while menus are open).
- Prefer additive controls (guards/flags) that can be disabled quickly if regressions appear.
- Measure before and after each phase.

---

## Phase 1 (Quick wins, lowest risk)

### 1) Menu-open temporary throttling

When image viewer menu state is active (`menu_open` / `modal_controls_menu_open`):
- Drop viz timer rate temporarily (example: 50 FPS -> 25 FPS; 30 FPS -> 20 FPS).
- Keep overlay visible, but reduce update pressure while popup is active.
- Restore user-selected FPS immediately when menu closes.

Expected impact:
- Noticeable reduction in stutter during popup interaction.

Risk:
- Minimal (temporary smoothness tradeoff only while menu is open).

---

### 2) Particle simulation pause/reduce while menu is open

While menu is open:
- Option A (safest): pause particle simulation updates, keep existing particles static.
- Option B (slightly richer): run particles at reduced cadence (e.g., every 2nd/3rd tick).

Recommendation:
- Start with Option A.

Expected impact:
- Significant CPU relief during UI interaction.

Risk:
- Very low; effect quality only reduced during menu display.

---

### 3) Coalesce tooltip-triggered work

For tooltip/open-close transitions near image viewer controls:
- Avoid forced repaint cascades where not required.
- Defer non-critical visual refresh by one event loop tick when a menu/tooltip is active.

Expected impact:
- Smoother transitions, fewer micro-hitches.

Risk:
- Low if limited to non-critical cosmetic refreshes.

---

## Phase 2 (Still low-risk, bigger gains)

### 4) Convert blocking popup paths to non-blocking where practical

Target image viewer option popups currently using `exec()`:
- Migrate to modeless/show-based popups where behavior parity is straightforward.
- Keep existing keyboard navigation and close-click suppression logic.

Expected impact:
- Less event loop contention while effects are animating.

Risk:
- Medium-low (popup lifecycle/focus behavior must be validated carefully).

---

### 5) Lightweight adaptive quality guard

Use existing FPS tracking to apply temporary quality scaling when frame rate dips:
- Lower particle spawn rate/cap.
- Reduce expensive visualization resolution steps.
- Recover quality automatically after stable FPS period.

Expected impact:
- Better stability on mid/low-end machines; fewer worst-case stutters.

Risk:
- Medium-low; needs hysteresis to prevent oscillation.

---

## Phase 3 (Optional quality architecture)

### 6) Performance profiles (user-visible)

Add image viewer performance presets:
- Quality: max visual richness.
- Balanced: moderate limits.
- Performance: conservative FPS/particles.

Map profile to:
- Viz FPS ceiling
- Particle cap/spawn multipliers
- Optional effect complexity toggles

Expected impact:
- Predictable behavior across hardware tiers.

Risk:
- Medium (UI/settings complexity), but very controllable.

---

## Metrics and validation

Before/after checks per phase:
- FPS (existing viewer status display) during:
  - idle playback,
  - menu open/close,
  - tooltip hover bursts,
  - fullscreen toggle.
- Subjective hitch count (manual test pass with same sequence).
- CPU trend (Task Manager) during menu stress.

Manual test matrix:
- Regular mode -> image viewer.
- Mini/micro launch paths to image viewer.
- With/without particles.
- Each visualization mode.
- Popup open/close spam (viz/particle/performance/settings/account).

Success criteria:
- Reduced visible hitching during menu/tooltip interactions.
- No regressions in menu usability, keyboard focus, or autohide behavior.

---

## Rollout strategy

- Implement Phase 1 behind simple guards first (single commit group).
- Validate for a day of normal use.
- Proceed to Phase 2 only if needed.
- Keep each phase independently reversible.

---

## Suggested implementation order

1. Menu-open temporary FPS throttle.
2. Menu-open particle pause.
3. Tooltip repaint coalescing.
4. Non-blocking popup migration for one menu (pilot), then others.
5. Adaptive quality guard.
6. Optional profile UI.

---

## Notes

- This plan intentionally avoids changing current visual design or default experience.
- It focuses on preserving your strong current feel while smoothing interactive edge cases.

### Implementation notes (as of Phase 1 item 3)

- IV album/track tooltips while `menu_open` / `modal_controls_menu_open`: debounced flush (~48 ms), forced apply avoids re-entrancy.
- IV menus: coalesced `viz_overlay.update()` (next event-loop tick) for theme-colors, status display, and FPS-button toggle paths; batched chrome `update()` for transparency toggle (controls / playlist / modal).
- IV menu hotspots: coalesced next-tick batches for menu keepalive (`playlist_autohide_cancel_hide` + `playlist_autohide_show`, including independent cancel vs show for settings-from-modal), post-close hide checks (`try_hide_player/playlist_after_menu_closed`), and control repaints (viz/particle/perf buttons, album/track list + viewport, account). Schedulers are registered on `_image_viewer_controls` and reused from album/track menus, fan account, settings, and image-dismiss paths.
- Adaptive FPS guard (particles): uses measured viewer FPS against selected viz FPS target, scales particle count via temporary factor (0.45-1.0), recovers gradually with hysteresis; optional toggle `Auto reduce particles when FPS drops` in IV performance menu.
- **Fall-mode particle travel (2026-05):** snow/rain/leaves/blizzard/confetti use `trim_particles_fall_modes` (drop off-screen; when over cap keep highest-y in-flight flakes), `vertical_fall_scale` / `horizontal_motion_scale`, blizzard `blizzard_particle_offscreen` (left-edge cull only near bottom; top spawn). Rain spawn rate tuned. Helpers in `modules/image_viewer_particles.py`.
