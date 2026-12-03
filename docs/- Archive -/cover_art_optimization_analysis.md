# Cover Art: Further Optimization and Performance (Analysis)

Analysis of cover art retrieval and reuse in **nano**, **regular**, **image viewer**, and **playlist** after the existing disk cache and PNG changes. No code changes yet—discussion only.

---

## Current Flow Summary

1. **Main window (page load)**  
   `_preload_cover_art()` runs: gets cover URL via JS, loads from disk (PNG/JPG) or downloads, fills `_cover_art_cache[url]`, calls `_update_all_modes_cover_art()` so regular, mini, micro, nano, and image viewer (if open) all get the same pixmap.

2. **Delayed widget updates**  
   After page load, timers fire: 300 ms → `regular_player_widget._update_cover_art()` (or micro); 500 ms / 1000 ms → nano `_update_cover_art()`. Each of these runs **the same JS** to get the cover art URL, then either uses `parent_window._cover_art_cache` if the URL is there, or calls `_load_cover_art_image(url)` and does **another network request**.

3. **Image viewer**  
   Uses `_cover_art_cache[url]` when opening and when `_update_all_modes_cover_art()` runs. No extra network.

4. **Playlist list thumbnails**  
   Each sidebar has a `PlaylistItemDelegate` (or `NanoMenuDelegate`) with its own `_thumb_cache` (path → QPixmap). Thumbnail path comes from `playlist_manager.get_url_thumbnail_path(url)`. Same file can be loaded in multiple delegates (main, nano, image viewer, nano menu).

5. **Track-change notification**  
   Uses `_current_cover_art_url` or `get_url_cover_art(current_url)`, then **always** calls `_load_cover_art_from_url(cover_art_url)` → **new download** every time, even when that URL is already in `_cover_art_cache`.

---

## Optimization Opportunities

### 1. **Avoid duplicate JS and possible second download (regular / mini / micro / nano)** — **High impact**

**What happens today**  
- Main `_preload_cover_art()` runs on load and populates (or will populate) `_cover_art_cache`.  
- 300 ms / 500 ms / 1000 ms later, widget/nano `_update_cover_art()` runs, executes the **same JS** again, then checks the cache.  
- If the main preload has already finished (or loaded from disk), the cache is hit and no second request.  
- If it hasn’t (slow network or nano-only load), the widget/nano starts **another** download via `_load_cover_art_image(url)`.

**Idea**  
At the **start** of `_update_cover_art()` (before running any JS), in both `player_widgets` and `nano_player`:

- If `parent_window._current_cover_art_url` is set and that URL is in `parent_window._cover_art_cache`,  
  → take that pixmap, scale/set it for the current mode (regular/mini/micro/nano), update the label, and **return** (no JS, no network).

**Effect**  
- When the main preload has already run (common case), we skip duplicate JS and never start a second request.  
- Fewer JS runs, fewer network requests, faster and more consistent cover art in all modes.

**Caveat**  
When the user is in nano (or micro) only and the main window’s preload hasn’t run yet, we still need a path to get the URL. So we only short-circuit when the cache already has the current URL; otherwise we keep the existing behavior (run JS, then use cache or `_load_cover_art_image`).

---

### 2. **Track-change notification: use cache before downloading** — **Medium impact**

**What happens today**  
`TrackChangeNotification` always calls `_load_cover_art_from_url(cover_art_url)`, which creates a new `QNetworkRequest` for the cover art URL. For the **current** album, that URL is almost always the same as `_current_cover_art_url` and already in `_cover_art_cache`.

**Idea**  
Before calling `_load_cover_art_from_url(cover_art_url)`:

- If `parent_window` exists and `cover_art_url` is in `parent_window._cover_art_cache`,  
  → scale the cached pixmap to 75×75, set it on the notification’s `cover_art_label`, and **do not** call `_load_cover_art_from_url`.

**Effect**  
- No extra download for track changes on the same album.  
- Notification appears immediately when art is cached.

---

### 3. **Save to disk when widget/nano loads cover art** — **Medium impact (correctness)**

**What happens today**  
Only the main window’s `_on_cover_art_preloaded()` saves the full-size image to disk (and writes the tiny thumb + metadata). If the **first** completion happens in nano or in a player widget (e.g. user in nano mode, or main preload slow), `_on_cover_art_loaded()` in nano/player_widgets puts the pixmap in `_cover_art_cache` and calls `_update_all_modes_cover_art()`, but **does not** write to `cover_art/` or update playlist thumbnail/metadata.

**Idea**  
When nano or a player widget’s `_on_cover_art_loaded()` successfully loads a pixmap and stores it in `parent_window._cover_art_cache`, also trigger the same “save to disk + tiny thumb + metadata” logic that the main window uses, keyed by the **current page URL** (e.g. `parent_window.web_view.url().toString()`). That could be a shared method on the main window, e.g. `_save_cover_art_to_disk_if_needed(pixmap, cover_art_url)` that uses the current page URL for the hash and writes PNG + tiny JPG + `update_url_metadata`.

**Effect**  
- No matter which code path fills the cache first (main preload vs nano/widget load), we always persist cover art and playlist thumb for that album.  
- Revisiting the album later always benefits from disk cache.

---

### 4. **Shared thumbnail cache for playlist delegates** — **Lower impact**

**What happens today**  
Each `PlaylistItemDelegate` and `NanoMenuDelegate` has its own `_thumb_cache` (thumbnail_path → QPixmap). The same thumbnail file can be opened and held in memory by the main playlist, nano playlist, image viewer playlist, and nano album list.

**Idea**  
Use a **single** cache (e.g. on `PlaylistManager` or main window) keyed by `thumbnail_path`, and pass it into every delegate (or have delegates use a shared object). All delegates read/write the same cache.

**Effect**  
- Each thumbnail file loaded at most once per process.  
- Less memory and fewer repeated file reads when switching between playlists or opening the image viewer list.

**Caveat**  
Requires threading the shared cache through delegate creation (multiple call sites). Cache invalidation (e.g. when a thumbnail file is replaced or removed) would need to be consistent.

---

### 5. **Caching scaled pixmaps per mode** — **Low priority**

**What happens today**  
`_update_all_modes_cover_art()` takes the full-size pixmap and scales it for micro (scale/crop to label size) and nano (e.g. 50×50). Every time we call it we recompute those scaled pixmaps.

**Idea**  
Cache scaled versions keyed by e.g. (url, mode, size) so we don’t rescale on every call. Sizes can change (window resize), so either we limit to “current size” or we accept some invalidation.

**Verdict**  
Scaling a single pixmap a few times is cheap. Only consider if profiling shows this as a hotspot (e.g. frequent resize or many rapid updates).

---

## Suggested order of implementation

1. **Cache-first in `_update_cover_art()` (regular/mini/micro/nano)**  
   Reduces duplicate JS and duplicate downloads with minimal risk.

2. **Track-change notification: use `_cover_art_cache` before downloading**  
   Simple and removes unnecessary requests for the common “same album” case.

3. **Save to disk when nano/widget loads cover art**  
   Keeps disk cache and playlist thumbs correct regardless of which path fills the cache first.

4. **Shared playlist thumb cache (optional)**  
   Nice for memory and I/O if you’re willing to thread a shared cache through delegate creation.

5. **Scaled pixmap cache**  
   Only if profiling shows a need.

---

## Summary

| Area            | Issue                                      | Optimization                                      | Impact   |
|-----------------|--------------------------------------------|---------------------------------------------------|----------|
| Regular / nano  | Duplicate JS + possible 2nd download       | Early exit in `_update_cover_art()` using cache   | High     |
| Notification    | Always downloads for current album         | Use `_cover_art_cache` when URL matches           | Medium   |
| Nano/widget load| First load via widget doesn’t save to disk| Call shared “save to disk” from their completion | Medium   |
| Playlist        | Same thumb loaded in multiple delegates    | Shared thumb cache across delegates               | Low–med  |
| All modes       | Rescale on every update                    | Cache scaled pixmaps (only if needed)             | Low      |

No code has been changed; this is for discussion before implementing.
