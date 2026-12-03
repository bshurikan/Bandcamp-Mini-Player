# Startup performance: deferred WebEngine, album cache, and theme work

This document describes a set of **cold-start optimizations** added to reduce work on the critical path before the main window is usable, and to avoid redundant theme application during the first seconds after launch.

**Primary code:** `modules/player_window.py`, `bandcamp_pl_gui.py`  
**Related:** [STARTUP_AND_TIMERS.md](STARTUP_AND_TIMERS.md) (timer budget), [startup-improvements.md](startup-improvements.md) (load reliability / rescue), [MEMORY.md](MEMORY.md) (WebEngine memory).

---

## Goals

1. **Decouple `PlayerWindow.__init__` from Chromium startup** so construction finishes before Qt WebEngine creates the browser process and view.
2. **Load album theme disk cache only when the album theme is active** (or when the user switches to it later).
3. **Avoid duplicating** `apply_theme()` / full stylesheet passes in the startup scheduler when `deferred_init` already applied the theme before first paint.
4. **Move optional dependency probing off the logging/startup path** (scipy used for image-viewer blur fallback).
5. **Drop unused imports** in the main entry script so Python does not load unused modules at launch.

---

## 1. Deferred WebEngine (`_ensure_web_view_ready`)

### Behaviour

- **`setup_webengine_storage()`** and **`_setup_web_view_once()`** are no longer invoked synchronously from `PlayerWindow.__init__`.
- A single entry point, **`_ensure_web_view_ready()`**, runs when the app first needs a real web surface:
  - At the **start of `deferred_init()`** (after the idempotency guard), so **`apply_mini_mode()`** and other code see a valid `web_view` instead of bailing with “web_view not available”.
  - From **`load_url()`** before navigation logic that requires the view, so any code path that loads a URL before or outside the normal deferred sequence still creates the engine once.

### Failure handling

The deferred path keeps the same **retry**, **critical message box**, and **`sys.exit(1)`** behaviour as the original synchronous startup block if WebEngine cannot be created after retry.

### What you might notice

- The window may appear **slightly sooner** or feel **less “stuck”** during launch, especially on slower disks or under load, because heavy WebEngine work is not stacked entirely inside the constructor.
- Exact gains vary by machine; the main architectural win is **clearer ordering**: window construction vs. browser process creation.

---

## 2. Album theme cache (`album_theme_cache.json`)

### Behaviour

- On startup, **`album_theme_cache.json`** is loaded **only when** the saved theme is **`album`**.
- If the user uses another theme, the cache stays unloaded until needed.
- **`apply_theme()`** (and helpers such as **`_ensure_album_colors_cache_loaded()`**) ensures the file is loaded when switching **to** the album theme later.

### What you might notice

- Less disk read and JSON parsing on cold start when not using the album theme.

---

## 3. Trimmed duplicate theme work (startup scheduler)

### Behaviour

- **`deferred_init`** already runs **`apply_theme()`** and **`_apply_theme_styles()`** before the window is shown.
- The **startup scheduler** step (previously around 400 ms) that re-ran full theme application for every theme was reduced so it **only** runs **`_apply_theme_styles()`** when the theme is **`album`** (where a late stylesheet pass can still matter).
- The same **album-only** rule applies to the **`_apply_theme_startup`** helper inside **`_fade_in_window()`** when it uses the legacy path with **`schedule_deferred_steps=True`**.

### What you might notice

- Fewer redundant palette/CSS passes in the first second after launch for non-album themes.

---

## 4. Deferred scipy probe (`_deferred_scipy_ndimage_probe`)

### Behaviour

- The main script **`bandcamp_pl_gui.py`** no longer imports **`scipy.ndimage`** during **logging setup**.
- **`PlayerWindow`** schedules **`_deferred_scipy_ndimage_probe`** with **`QTimer.singleShot(2500, ...)`** from **`deferred_init()`** (after media key setup).
- If scipy is missing or fails to import, the **same error is logged** as before (Gaussian blur in the image viewer falls back), but **not** on the logging initialization critical path.

### What you might notice

- Faster, more predictable **logging and first UI phases**; scipy errors appear in the log **a few seconds later** if applicable.

---

## 5. Entry script cleanup (`bandcamp_pl_gui.py`)

- Removed **`from modules.nano_player import NanoPlayerWindow`** (unused in that file), avoiding an unnecessary module import at startup.

---

## Quick reference: when is WebEngine created?

| Trigger | Method |
|--------|--------|
| First paint / deferred UI | `deferred_init()` → `_ensure_web_view_ready()` |
| Any navigation | `load_url()` → `_ensure_web_view_ready()` (idempotent) |

Both paths are safe to call multiple times: **`_ensure_web_view_ready()`** returns immediately if **`web_view`** already exists.

---

## Maintenance notes

- If you add new code that calls **`self.web_view`** during early startup, ensure it runs **after** **`_ensure_web_view_ready()`** or guard on **`web_view`** as today.
- If you add another **optional** heavy import for diagnostics, consider the same pattern: **defer** with **`QTimer.singleShot`** from the main window rather than the logging block in **`bandcamp_pl_gui.py`**.
