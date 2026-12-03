# Session 2026-06-26 - Rendering performance, menu polish, and progress-bar paint rewrite

Focus of this session: hunt down "customized but unoptimized" code paths - places where we
hand-rolled a visual effect in an expensive way - and convert them to cheap equivalents, plus a few
correctness fixes found along the way. Recurring theme: **per-pixel Python loops** and
**animating via `setStyleSheet`** were the two big offenders, both replaced with vectorized /
paint-based approaches.

---

## 1. Playlist "..." menu open delay (1-2s) - hidden full-library scan

**File:** `modules/playlist.py`

**Symptom:** Opening the playlist `⋮` menu stalled ~1-2s every time, even after the earlier icon
caching work. Worse for large libraries (2,000-5,000+ albums).

**Root cause:** `show_playlist_menu` calls `_playlist_search_enrichment_needed()` on every open,
which called `collect_search_enrichment_tasks(include_session=True)`. That method:
- read, parsed, and **healed every saved playlist file from disk** via `entries_for_playlist_path`
  (bypassing the mtime/size parse cache), and
- **materialized the entire task list** just to test it for emptiness (`bool(...)`).

**Fix:** Added `PlaylistManager.search_enrichment_pending(include_session=True)` - a cheap existence
check that:
- **short-circuits** on the first row needing enrichment, and
- reads saved-list files through `_read_playlist_rows_cached` (the mtime/size cache), with no file
  healing side effects, and uses the in-memory `self.playlist` for the session.

`_playlist_search_enrichment_needed()` now calls this. Steady-state (everything enriched) iterates
cached in-memory rows in milliseconds; if something needs enriching it usually exits almost
immediately.

**Scope:** Benefits the menu in regular, nano, and image-viewer modes; scales best on large
libraries (the worst-case path before).

---

## 2. Tracklist context menu - `NameError: name 'menu' is not defined`

**File:** `modules/playlist.py`

**Symptom:** Right-clicking a track and pressing Play raised `NameError` in
`show_tracklist_context_menu`.

**Root cause:** Two stray leftover lines (`menu.exec(global_pos)`) remained after the method was
refactored to delegate to `run_track_row_context_menu`; `menu`/`global_pos` no longer existed in that
scope.

**Fix:** Removed the dead lines. The method now just delegates to `run_track_row_context_menu`.

---

## 3. Menu item icon hover tint "lingering" jank

**File:** `modules/player_window.py`

**Symptom:** Hovering a menu item recolors its icon to contrast with the highlight (good), but moving
the mouse just off the item - into the menu's padding/separator gap - left the icon stuck in the
hover color until the next item was reached.

**Root cause:** The tint only updated on Qt's `hovered` signal (fires only when a *new* action
highlights) and the menu `Leave` event (fires only when the cursor exits the whole menu). Sliding
into padding/separators clears the highlight background but emits neither, so the tint lingered.

**Fix:** Added `_menu_icon_sync_to_cursor(menu)` wired to `MouseMove` in `_MenuLeaveRestoreFilter`.
On each move it finds the action under the cursor (separators/padding count as "none"), restores the
previously tinted icon (unless the cursor is inside that item's open submenu), and tints the one now
under the cursor. Early-returns when the hovered action hasn't changed, so it's cheap. Installed on
every `QMenu` (incl. submenus) via the existing show-time hook.

---

## 4. Menu icon tint - per-pixel Python loop -> composite + LRU cache

**File:** `modules/player_window.py` (`_tint_menu_icon`)

**Symptom:** Menus felt sluggish on mouse movement.

**Root cause:** `_tint_menu_icon` recolored icons with a **nested per-pixel Python loop**
(`pixelColor`/`setPixelColor` + a `QColor` allocation per pixel, ~256 iterations for a 16px icon),
with **no caching**. It runs from the menu proxy style's `drawControl` for **every menu item on every
repaint** (idle and highlighted), and QMenu repaints items as the mouse moves.

**Fix:**
- **Compositing instead of a pixel loop:** draw the pixmap once, then
  `CompositionMode_SourceIn` + `fillRect(color)` (single blit; preserves alpha, replaces RGB).
  Also preserves `devicePixelRatio` (the old loop didn't).
- **Bounded LRU cache** (`_MENU_ICON_TINT_CACHE`, `OrderedDict`, cap 512) keyed by
  `(icon.cacheKey(), color.rgba(), w, h)`. Steady-state repaints are now dict lookups.

**Note on architecture (left as-is intentionally):** there are two cooperating tint mechanisms - the
proxy style (`MenuIconTintStyle.drawControl`) and the action-icon swap (`hovered`/`MouseMove`/
`setIcon`). They are *not* redundant: the swap path is the fallback for stylesheet'd menus where
`QStyleSheetStyle` bypasses the proxy's icon drawing. Both now route through the cached/fast
`_tint_menu_icon`, so keeping both costs ~nothing. Consolidating would be pure refactor risk with no
perf upside.

---

## 5. Gaussian blur - per-pixel `QImage` -> NumPy loop (+ read-only fallback bug)

**File:** `modules/widgets.py` (`_gaussian_blur_pixmap`)

**Symptom:** Initially flagged as the twin of the menu-tint loop; after the first rewrite the blur
looked **pixelated/horrible** (it was silently using the low-quality fallback).

**Root cause (perf):** The `QImage` -> NumPy conversion used a **nested per-pixel loop**
(`pixelColor` + 4 array writes per pixel) - ~78,000 iterations at the 280px working size - on every
blur generation (album-art changes, IV backdrop, mini/micro strip).

**Root cause (pixelation regression):** The first rewrite used
`np.ascontiguousarray(buf[:, :w*4])`. When the row stride is unpadded (`bytesPerLine == w*4`), that
returned the original **read-only** `constBits()` buffer with no copy, so the in-place per-channel
blur `arr[:, :, c] = ...` raised "assignment destination is read-only" -> `except` -> the cheap
scale-down/up fallback (= pixelated).

**Fix:** Read the raw `ARGB32` buffer directly and force a writable, contiguous copy:
```python
bpl = img.bytesPerLine()
buf = np.frombuffer(img.constBits(), dtype=np.uint8, count=bpl * h).reshape((h, bpl))
arr = np.array(buf[:, : w * 4], dtype=np.uint8).reshape((h, w, 4))
```
Everything downstream (per-channel Gaussian, clip, `ARGB32` writeback) is unchanged, so the output
matches the original smooth blur - just produced via a vectorized read. The whole block remains
wrapped in `try/except` that degrades to the scale blur rather than crashing.

**Scope (shared primitive):** This one function powers three effects, all improved:
- Letterbox blur (`widgets.py`)
- IV interface/chrome blurred backdrop (`iv_chrome_backdrop.py` -> `build_iv_chrome_blur_pixmap`)
- Mini/micro player strip blur (`player_widgets.py` -> `_build_blurred_player_cover_region_pixmap`)

The read-only bug had been degrading *all three*, not just the letterbox.

---

## 6. Progress bar effect - `setStyleSheet` at ~30fps -> direct paint

**Files:** `modules/player_widgets.py` (regular/mini/micro/IV) and `modules/nano_player.py` (nano)

**Symptom:** Pulse / gradient-pulse progress-bar effects noticeably spiked CPU during playback. The
nano autohide-sliver "breathing" effect (visually similar) did not - the user correctly spotted the
asymmetry.

**Root cause:** The breathing sliver draws in a `paintEvent` and just calls `update()` on a timer
(cheap). The progress-bar effect instead **rebuilt a full CSS string and called `setStyleSheet()`
~30x/sec**, each call forcing Qt to re-parse the stylesheet and re-polish the `QSlider`
(expensive). Classic "animate via stylesheet" anti-pattern. (Default `gradient` mode is static - no
timer - so default users were unaffected; the cost was real for opt-in pulse modes.)

**Fix (both slider classes - `_PlaybackProgressSlider` and `_NanoPlaybackProgressSlider`):**
1. **`paintEvent` draws the played fill directly** - solid for off/pulse, gradient for gradient
   modes, replicating the exact alpha/pulse math and gradient stops (regular reaches solid accent at
   `0.95`, nano at `0.72`). Fill geometry comes from Qt's own `subControlRect` (groove + handle) so
   it lines up with the handle.
2. **Stylesheet is now static** - groove + flat handle + focus ring, **transparent sub-page** - and
   phase-independent, so it's set once per palette instead of every frame.
3. **The 30fps tick calls `_repaint_progress_effect_targets()`** (a plain `update()` on the relevant
   slider(s)) instead of `setStyleSheet()`. `_progress_fill_paint_spec()` feeds the painter the
   current mode/accent/phase/playing state.

`_apply_progress_bar_effect_style` is retained for theme/mode/play-state changes (now sets the static
base + triggers a repaint).

**Coverage:** Regular, mini, and micro reuse the one `_PlaybackProgressSlider`; IV uses a second
instance of it; nano uses `_NanoPlaybackProgressSlider`. All are now on the cheap paint path - every
progress bar in the app.

---

## Discussion items (no code changed)

### Blurred loading overlay (considered, declined)
- The loading overlay (`AnimatedLoadingOverlay`) covers the `QWebEngineView` during page load.
- **Blurring the cover art** as the overlay background would be cheap (reuse the already-cached
  blurred-cover pixmap + a dark scrim; one `drawPixmap` per frame).
- **Blurring the live content beneath it** (web view + Qt chrome) is the version the user wants, and
  that's the costly/fragile one: `QWebEngineView` is a native/GPU surface (`.grab()` returns blank on
  PySide6/Windows; `QGraphicsBlurEffect` is unreliable on it). Conclusion: **off the table.**
  Transparent overlay stays as-is.

---

## Audit findings that were already fine (no change needed)

- **Visualizer** - paints via `paintEvent`/`paintGL`, no restyling. Correct.
- **Title marquee** - repaint-based scroll, only minor `QFontMetrics` allocations per frame.
- **List/tracklist delegates** - allocate a few `QColor`s per row; no per-pixel work, no per-row icon
  or stylesheet rebuilds. `get_palette()`/`_get_palette_for_delegate()` return a cached palette dict.
- **`mouseMoveEvent` handlers** - no `setStyleSheet`/restyle on move (just value/position math).
- **`processEvents` / `findChildren`** - heavily used but in deliberate one-shots (bulk imports, mode
  switches, theme/dialog setup), not per-frame loops.
- **Per-pixel image loops** - after this session, the only two (menu tint, Gaussian blur) are gone.

---

## Suggestions moving forward - continuing the optimization crawl

A repeatable methodology for finding more of these, roughly in priority order.

### A. Hunt the same anti-patterns elsewhere
1. **`setStyleSheet` on a timer / frequent signal.** Grep for `setStyleSheet` near `QTimer`,
   `timeout`, `mouseMove`, `enterEvent`, `valueChanged`, `update`. Anything re-applying a stylesheet
   more than once per user action is suspect. Candidate next targets:
   - The nano *autohide sliver* already paints (fine), but double-check any other themed widgets that
     re-apply stylesheet on hover/selection instead of using `:hover`/`:checked` selectors or a
     `QProxyStyle`.
2. **Per-pixel image work.** Grep `pixelColor`, `setPixel`, `scanLine`, nested
   `for y in range(...) / for x in range(...)` over image dims. Prefer `np.frombuffer(constBits())`
   for reads and `CompositionMode_SourceIn` / `QImage` ops for tint/recolor.
3. **Work inside `paintEvent` / delegate `paint()` that could be cached.** Look for building
   `QIcon`/`QPixmap`/`QLinearGradient`/`QFont`/stylesheet strings, regex, or file I/O inside paint.
   Cache by a stable key; rebuild only on theme/size/content change.

### B. Caching opportunities (same pattern as the icon + tint caches)
- Audit other recolor/scale/compose helpers for a bounded LRU keyed on a stable cache key
  (`QIcon.cacheKey()`, pixmap `cacheKey()`, or content hash). We now have three such caches
  (`_ICON_CACHE`, `_MENU_ICON_TINT_CACHE`, the IV chrome blur cache) - the pattern is proven.
- Consider a shared, size-bounded blurred-cover cache keyed by `(cover cacheKey, radius, target
  size)` so letterbox / IV / mini/micro don't each recompute the same blur for the same art.

### C. Hot-path profiling (turn guesswork into data)
- Add a lightweight, opt-in frame/timer profiler (env var or hidden setting): wrap `paintEvent`s and
  the 30/60fps timers to log slow frames (> ~8ms) with the widget class. Run it while exercising each
  mode (regular/nano/mini/micro/IV) with effects on, on a large library.
- Cross-reference with the existing `docs/TIMER_AUDIT.md` / `docs/TIMER_BUDGET.md` - count how many
  timers fire at <= 33ms and whether any can be coalesced or paused when their target isn't visible
  (we already pause the progress effect when the target is hidden - apply that discipline broadly).

### D. Visibility gating
- Confirm every continuously-repainting widget (visualizer, marquee, progress effects, sliver,
  IV shaders) fully stops its driver timer when not visible / window minimized / different mode
  active. The progress effect and sliver do this; verify the rest (esp. IV shader effects when the
  viewer is closed but objects linger).

### E. Startup & first-interaction latency
- The playlist-menu scan fix (this session) is an example of "expensive work on a common
  interaction." Look for similar first-open costs on other menus/dialogs (settings, import/export,
  album/artist info popups) - anything that scans files or builds large structures synchronously on
  open could move to a cached/prewarmed/short-circuited path.

### F. Known larger items (tracked in other docs)
- `docs/WEBENGINE_CPU_RAM_OPTIMIZATION_OPTIONS.md`, `docs/WEBENGINE_MEMORY_ANALYSIS.md`,
  `docs/MEMORY_GOVERNANCE_STRATEGY.md` - WebEngine remains the heaviest subsystem; worth a dedicated
  pass separate from the rendering crawl.

---

## Testing checklist (this session's changes)

- **Playlist `⋮` menu:** opens snappily (regular/nano/IV); "Enrich Saved Lists..." appears only when
  something needs enriching.
- **Right-click track -> Play:** no `NameError`; menu works.
- **Menu icon hover:** tint clears immediately when sliding off an item into padding/separator;
  follows cleanly between items; submenus keep parent tinted while inside.
- **Menus during mouse movement:** smooth (no sluggishness); icons correct in dark/light/album/custom
  themes.
- **Blurred backgrounds:** smooth (not pixelated) for letterbox, IV interface backdrop, and
  mini/micro strip; verify on album change across a couple of themes.
- **Progress bar effects (off / gradient / pulse / pulse_gradient):** fill matches prior look, sits
  on the 5px groove, meets the handle cleanly; seeking (mouse + keyboard) and focus ring intact;
  validate in **regular, mini, micro, IV, and nano**; confirm CPU drop for pulse modes during
  playback.

---

## Files touched

- `modules/playlist.py` - `search_enrichment_pending` (new), `_playlist_search_enrichment_needed`
  (use it), `show_tracklist_context_menu` (remove dead lines).
- `modules/player_window.py` - `_tint_menu_icon` (composite + LRU cache, `OrderedDict` import),
  `_menu_icon_sync_to_cursor` (new) + `MouseMove` in `_MenuLeaveRestoreFilter`.
- `modules/widgets.py` - `_gaussian_blur_pixmap` (vectorized buffer read, writable copy).
- `modules/player_widgets.py` - `_PlaybackProgressSlider.paintEvent` (new),
  `_build_progress_bar_stylesheet` (static), `_progress_fill_paint_spec` +
  `_repaint_progress_effect_targets` (new), tick uses repaint; `QStyleOptionSlider`/`QLinearGradient`
  imports.
- `modules/nano_player.py` - `_NanoPlaybackProgressSlider.paintEvent` (new),
  `_build_progress_bar_stylesheet` (static), `_progress_fill_paint_spec` +
  `_repaint_progress_effect_targets` (new), tick uses repaint; `QStyleOptionSlider` import.
