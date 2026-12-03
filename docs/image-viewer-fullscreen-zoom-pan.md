# Image Viewer: Fullscreen Zoom & Pan Centering

This document describes how the image viewer keeps cover art **centered** when zoomed in fullscreen (including portrait orientation) while still allowing **manual pan** (click-and-drag).

**Relevant code:** `modules/widgets.py` — class `ZoomableImageViewer`, method `_update_display()` (and related pan/zoom logic).

---

## Problem

In fullscreen mode, when the user zoomed in:

1. **Cover art aligned to the bottom** of the screen instead of staying vertically centered (especially noticeable in portrait).
2. A first fix (always center in fullscreen) fixed alignment but **removed the ability to pan** when zoomed — drag had no effect.

We needed: **start centered** when entering fullscreen or zooming in, but **allow panning** after that.

---

## Solution Overview

Two separate fixes work together:

1. **One-time pan reset** when entering fullscreen or zooming in, so the image starts centered.
2. **Correct pan constraint** so that when the image is **smaller** than the view (letterboxing), the centered position is valid and not clamped to the bottom.

---

## 1. One-time pan reset (so it starts centered)

- **Fullscreen at minimum zoom (fill):** Always draw at center and keep `_pan_offset = (0, 0)` — no panning at fill.
- **Fullscreen when zoomed:**
  - **First time** in that fullscreen session (or first time zooming in from fill): set `_pan_offset = (0, 0)` once so the image is drawn centered.
  - **After that:** use normal pan: `x = center_x + _pan_offset.x()`, `y = center_y + _pan_offset.y()`, then apply the constraint. This restores drag-to-pan.
- **Leaving fullscreen:** A flag (`_fullscreen_pan_reset_done`) is cleared so the next time the user enters fullscreen (and zooms), we do the one-time reset again.

So: **centered on enter/zoom**, then **panning allowed** for the rest of that fullscreen session.

---

## 2. Pan constraint (why it was sticking to the bottom)

The pan constraint keeps the image visible (no empty space beyond the image edges). It must handle two cases:

- **Overfill:** scaled image is **larger** than the label in one or both dimensions (possible black bars only “inside” the image). Valid positions close the gap to the edges.
- **Letterboxing:** scaled image is **smaller** than the label in one dimension (e.g. square art on a portrait screen). Valid positions are in the **middle** of the gap (so the image can stay centered).

### Bug

The old logic assumed overfill only. It used:

- `y = max(min(y, 0), rh)` with `rw = label_w - scaled_w`, `rh = label_h - scaled_h`.

When the image was **shorter** than the label (letterboxing), `rh > 0`. For the centered position `y = center_y` (e.g. 200):

- `min(200, 0) = 0`
- `max(0, rh) = rh` → **y was forced to rh** (bottom of the label).

So in portrait with letterboxing, the image was always clamped to the **bottom** instead of staying vertically centered.

### Fix

Constrain using the **sign** of `rw` and `rh`:

| Case | rw / rh | Valid range | Clamp |
|------|---------|-------------|--------|
| Overfill (image extends past edge) | rw ≤ 0, rh ≤ 0 | x ∈ [rw, 0], y ∈ [rh, 0] | `x = max(rw, min(x, 0))`, `y = max(rh, min(y, 0))` |
| Letterboxing (image smaller than label) | rw > 0, rh > 0 | x ∈ [0, rw], y ∈ [0, rh] | `x = max(0, min(x, rw))`, `y = max(0, min(y, rh))` |

So:

- **Overfill:** no empty space; position is clamped so the image fills toward the edges (`[rw, 0]` / `[rh, 0]`).
- **Letterboxing:** position is clamped to `[0, rw]` / `[0, rh]`, so the **centered** position (e.g. `center_y = rh/2`) remains valid and the image stays vertically (and horizontally) centered when pan is zero.

With the one-time pan reset, pan starts at zero in fullscreen, so the image starts centered. With the new constraint, that centered position is no longer forced to the bottom, and drag-to-pan still works because we only changed how the clamp is computed, not when pan is applied.

---

## Code locations

- **`modules/widgets.py`**
  - `ZoomableImageViewer._update_display()` — fullscreen detection, one-time pan reset, centered position at min zoom, and the pan constraint (overfill vs letterboxing).
  - `ZoomableImageViewer.wheelEvent()` — zoom anchor in fullscreen (`mouse_offset = (0, 0)` so zoom keeps center).
  - `ZoomableImageViewer._is_dialog_fullscreen()` — fullscreen check via dialog `windowState()`.

---

## Summary

| Goal | How it’s done |
|------|----------------|
| Start centered when entering fullscreen or zooming in | One-time reset of `_pan_offset` to `(0, 0)` when entering fullscreen or when zoomed in fullscreen for the first time; flag cleared when leaving fullscreen. |
| Allow pan when zoomed in fullscreen | After that one-time reset, use normal pan + constraint; no forced center on every paint. |
| Keep centered position valid (no bottom alignment) | Pan constraint uses sign of `rw`/`rh`: letterboxing (rw/rh > 0) → clamp to `[0, rw]` / `[0, rh]` so center is valid; overfill (rw/rh ≤ 0) → clamp to `[rw, 0]` / `[rh, 0]`. |

Result: cover art stays horizontally and vertically centered when zoomed in fullscreen (including portrait), and the user can still pan by clicking and dragging.
