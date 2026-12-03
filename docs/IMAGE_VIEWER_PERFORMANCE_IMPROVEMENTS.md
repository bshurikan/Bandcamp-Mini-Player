# Image Viewer Performance Improvements

Status: **Implemented (May 2026)** — particle smoothness, scaling policy, and related defaults. Complements [PLAN_image-viewer-effects-smoothness.md](PLAN_image-viewer-effects-smoothness.md) and [PERFORMANCE_FUTURE_IMPROVEMENTS.md](PERFORMANCE_FUTURE_IMPROVEMENTS.md).

---

## Summary

Image Viewer (IV) viz and particles run on the **Qt GUI thread** using **software rendering** (`QWidget` + `QPainter`). The main user-facing goal for this work was **smoothness** (fewer micro-stutters and hitches), not necessarily a higher average FPS number.

We focused on **reducing per-frame allocation and GC pressure** in the particle system, **fixing resolution scaling** so windowed mode stays at full size, and **tuning defaults** so performance helpers are opt-in rather than on by default. Experimental render-path optimizations (half-res buffers, sprite atlases) were tried and **reverted** — they hurt quality without measurable smoothness gains on test hardware.

---

## What we optimized

### Primary symptom

- Particles and viz could feel **choppy** during spawn-heavy modes (rain, confetti, bubbles), especially when combined with progress ring viz and IV UI interaction.
- Average FPS could look fine while individual frames still **hitched** due to Python allocating and garbage-collecting particle lists and dicts every tick.

### What we did *not* change

- **OpenGL / GPU overlay path** — remains disabled; software rendering is the supported path (see [Rendering path](#rendering-path-software-only)).
- **Bandcamp WebEngine GPU** — Settings → Advanced → **Disable GPU** is separate (`--disable-gpu` for Chromium); it does not control IV particles.
- **Procedural viz audio** — IV viz still uses simulated/procedural motion (see [WHY_SIMULATED_VISUALIZATION.md](WHY_SIMULATED_VISUALIZATION.md)).

---

## Implemented changes

### 1. In-place particle removal

**Problem:** Every cull pass rebuilt the particle list:

```python
viz_particles = [p for i, p in enumerate(viz_particles) if i not in remove_set]
```

That allocated a new list (and a `set`) on many frames across all particle modes.

**Solution:** `remove_particles_at_indices()` in `modules/image_viewer_particles.py` deletes by index in place (highest index first).

**Result:** Invisible to users; reported improvement in **smoothness** (less stutter), often with unchanged average FPS.

**Files:** `modules/image_viewer_particles.py`, `modules/player_widgets.py` (all particle modes).

---

### 2. Particle object pool

**Problem:** Each spawn did `viz_particles.append({...})`, allocating a new dict. Spawn-heavy modes created recurring GC spikes.

**Solution:** `ParticlePool` in `modules/image_viewer_particles.py`:

- **`acquire(**fields)`** — pop from free list or create dict
- **`release(p)`** — clear and return to pool on cull/trim
- **`release_all(particles)`** — on mode switch or geometry reset

Spawn sites use `_spawn_particle({...})`; trim helpers release culled particles to the pool.

**Result:** Complements in-place removal; targets **spawn bursts** and mode switches.

**Files:** `modules/image_viewer_particles.py`, `modules/player_widgets.py`.

---

### 3. Resolution scale policy (size / count / spawn)

**Problem (original):** `resolution_scale()` compared canvas area to **1080p** and clamped with a **0.85× floor**. Windowed IV (~635–900 px) always showed ~**0.85×** in the status overlay — particles looked **too small** and caps/spawn were reduced unnecessarily.

**Problem (first fix):** Fullscreen scale used `canvas_side / 635`, hitting ~**1.7×** at 1080p and **2.0×** cap — too aggressive for performance and visual balance.

**Current policy** (`resolution_scale(..., fullscreen=...)`):

| Context | Scale |
|---------|--------|
| **Windowed** | **1.0×** always |
| **Fullscreen** ≤635 px side | 1.0× |
| **Fullscreen** ~1080p | **~1.2×** (interpolated) |
| **Fullscreen** ~1440p (QHD) | **~1.5×** |
| **Fullscreen** larger (4K+) | **1.5× cap** (no further growth) |

Linear interpolation between anchors; hard ceiling **`RES_SCALE_MAX = 1.5`**.

Fullscreen is detected via `dialog.windowState() & WindowFullScreen` when updating viz.

**Note:** Fall/rise **speed** normalization still uses 1080p reference (`vertical_fall_scale` / `horizontal_motion_scale`) — only **size**, **spawn count**, and **on-screen caps** use `resolution_scale`.

**Status overlay:** `Res 1.00×` is hidden when scale ≈ 1.0; shows when guard or fullscreen scale differs.

**Files:** `modules/image_viewer_particles.py`, `modules/player_widgets.py`.

---

### 4. Auto particle guard — default **off**

**Setting:** `image_viewer_auto_particle_guard` (Performance options → “Auto reduce particles when FPS drops”).

**Behavior when enabled:** Measures FPS vs target (25/30/50); temporarily scales spawn/count by **`viz_particle_guard_factor`** down to **0.45×** when struggling, recovers slowly when FPS is healthy.

**Change:** Default is now **`false`** for new/missing keys in `load_settings()`. Treat as a **budget / troubleshooting** option, not default richness.

**Files:** `modules/player_window.py`, `modules/player_widgets.py`.

---

### 5. Themed viz color — grey before black/white

**Problem:** On achromatic themes (only grey/black/white), `palette_hued_accent_for_glow_hex()` could pick harsh pure black or white for progress ring / themed viz.

**Solution:** After chromatic tiers fail, prefer **mid grey** (luminance between ~12% and ~88%) via `_best_neutral_grey_hex()`, then other achromatic fallbacks.

**Files:** `modules/utils.py` (also affects nano autohide sliver glow picker).

---

## Rendering path: software only

IV viz overlay is a transparent **`QWidget`** painted with **`QPainter`** each frame (`viz_paint_function` in `modules/player_widgets.py`).

An experimental **`QOpenGLWidget`** path exists but is **hard-disabled** (`use_hw_accel = False`, `if False and use_hw_accel`). Reasons documented in code and review:

- Same `QPainter` workload, not a shader pipeline
- Transparency/compositing fragility on Windows
- No meaningful win in prior testing

**Settings → Advanced → Disable GPU** applies **`--disable-gpu`** to **Qt WebEngine (Bandcamp page)** at startup, not IV particles.

Setting `image_viewer_hardware_accel` exists but is not wired to the live overlay path.

---

## Architecture reference

| Piece | Location |
|-------|----------|
| Particle scaling, pool, cull | `modules/image_viewer_particles.py` |
| IV dialog, viz timer, paint, modes | `modules/player_widgets.py` (`_on_cover_art_clicked` / IV build) |
| Defaults / settings migration | `modules/player_window.py` (`load_settings`) |
| Themed viz accent pick | `modules/utils.py` (`palette_hued_accent_for_glow_hex`) |

**Update loop:** `QTimer` → `update_visualization()` (sim + spawn + cull) → `viz_overlay.update()` → `paintEvent` → `QPainter`.

**Timer interval:** 20 ms (50 FPS), 33 ms (30), 40 ms (25) from `image_viewer_viz_fps`.

**Existing helpers (unchanged by this pass):** coalesced overlay updates, pause during loading overlay, smart trim when over cap, bubble mid-rise pop recycling, user sliders (speed/count/size/max), optional status display.

---

## Experiments tried and reverted

### Tier A (render-path optimizations)

Tested with experimental toggles (later removed):

- Half-resolution particle buffer
- Cached bubble sprite atlas
- Paint LOD / paint decouple / batched points

**Outcome:** Visible **quality degradation**, **no meaningful smoothness or FPS gain** on test machines. Suggests the bottleneck was **not** full-resolution vector rasterization alone (likely frame pacing / Python churn / combined overlay + UI work).

### NumPy / struct-of-arrays

Discussed and **deferred**. At current particle counts (~80–300 per mode), dict simulation cost is small relative to paint and Qt overhead; NumPy setup and heterogeneous per-mode fields would not pay off without profiling showing sim-bound frames.

---

## User-facing controls (Performance menu)

| Control | Setting key | Notes |
|---------|-------------|--------|
| Status display | `image_viewer_status_display` | Audio Simulated, FPS, optional Guard/Res |
| Transparent interface | `image_viewer_transparent_ui` | Chrome opacity |
| **Auto reduce particles when FPS drops** | `image_viewer_auto_particle_guard` | **Default off** |
| Viz FPS | `image_viewer_viz_fps` | 50 / 30 / 25 |
| Particle sliders | `image_viewer_particle_*` | Speed, count, size, max |

---

## Testing tips

1. Enable **Status display** in Performance options.
2. Stress **rain**, **confetti**, or **bubbles** with progress ring on.
3. Compare **feel** (stutter on spawn/cull) more than average FPS.
4. Windowed: expect **no `Res` line** (1.0×). Fullscreen 1080p: ~**1.20×**; 1440p: ~**1.50×**.
5. Toggle **Auto reduce particles** only when diagnosing weak hardware.

---

## Future work (not implemented)

Documented for a follow-up pass; see also [PLAN_image-viewer-effects-smoothness.md](PLAN_image-viewer-effects-smoothness.md).

### Unfocused IV on a second monitor

**Symptom:** IV feels laggy when another app has focus, but mouse/hover on IV still works.

**Likely cause:** Windows **background timer throttling** (irregular `viz_update_timer`) combined with **full-rate mouse/autohide** work (opacity animations, hotspot checks).

**Candidate fixes:**

- **Delta-time** particle/viz updates when timer fires irregularly
- **Instant autohide** (skip 500 ms fades) when `!dialog.isActiveWindow()`
- Throttle mouse-move autohide checks when unfocused
- Optional setting: reduce or pause viz in background

### Other ideas (lower priority)

- Menu-open temporary viz throttle (Phase 1 in smoothness plan)
- Built-in **`sim ms | paint ms`** in status overlay for profiling
- `dataclass(slots=True)` for particles if pool + in-place cull are insufficient

---

## Changelog-style checklist (for release notes)

- Improved IV particle smoothness via in-place cull and object pooling (no visual change).
- Windowed IV particles always render at **100%** scale; fullscreen uses gentle upscale (~1.2× @ 1080p, ~1.5× @ 1440p, capped).
- **Auto reduce particles when FPS drops** is **off by default** (opt-in performance helper).
- Themed viz on grey/monochrome palettes prefers **grey** over pure black/white.

---

*Last updated: May 2026.*
