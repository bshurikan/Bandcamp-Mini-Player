# Cover Art vs Playlist Thumbnails: Analysis and Recommendations

## Current behavior

### Player cover art (main display)

- **When:** On every album page load, `_preload_cover_art()` runs (from `on_page_loaded` in `player_window.py`).
- **How:** JS in the page returns the cover image URL from the DOM (`#tralbum-art-carousel`). The app then downloads that image via `QNetworkAccessManager.get()`, and in `_on_cover_art_preloaded()` stores the **full-size** pixmap in **`_cover_art_cache`** (in-memory, keyed by cover art URL).
- **Display:** `_update_all_modes_cover_art()` pushes that cached pixmap to regular, mini, micro, and nano modes.
- **Persistence:** None. When the URL changes, `_cover_art_cache.clear()` is called. So **every time you load the same album again** (same session or after restart), the full-size cover art is **re-downloaded**.

### Playlist thumbnails (small icons in the album list)

- **When:** When metadata is extracted from the page (after load), in `on_metadata_extracted` in `player_window.py`.
- **How:** `_save_tiny_thumbnail(cover_art_url, current_url, display_text)` runs: it **downloads the same cover image again**, scales to 18×18, saves as JPG under `thumbnails/{md5(normalized_playlist_url)}.jpg`, and calls `playlist_manager.update_url_metadata(..., thumbnail_path=...)`.
- **Display:** Playlist delegates use `get_url_thumbnail_path(url)` and load the pixmap from that path (with an in-memory `_thumb_cache` per delegate). So once a thumbnail file exists, **no new download** is needed for the list.
- **Persistence:** Thumbnail path is stored in playlist metadata and on disk; reopening a playlist reuses the file.

### Other use of cover art

- **Track change notification** (`widgets.py`): Prefers `_current_cover_art_url`, then `playlist_manager.get_url_cover_art(current_url)`. It then calls `_load_cover_art_from_url(cover_art_url)`, which **downloads the image again** for the popup (no use of playlist thumbnail path for this notification, and no use of any saved full-size cache).

---

## Gaps and redundancies

1. **Full-size cover art is never written to disk**  
   So revisiting an album or restarting the app always triggers a new download for the main player.

2. **Two downloads per first load of an album**  
   - One for the player (`_preload_cover_art` → `_on_cover_art_preloaded`).  
   - One for the tiny playlist thumb (`_save_tiny_thumbnail`).  
   Same image URL, two network requests.

3. **No reuse of existing files for the player**  
   We already have a tiny thumb on disk for the URL, but the player never checks for a saved full-size (or larger) image before downloading.

---

## Recommendations (discussion only; no code changes yet)

### 1. Save full-size cover art when we download it (high value)

- **Where:** In `_on_cover_art_preloaded()`, after putting the pixmap in `_cover_art_cache`, also save it to disk.
- **Keying:** Use the same scheme as playlist thumbnails: normalized **page/playlist URL** (e.g. `_thumb_path_for_url(current_page_url)`) so one file per album. Current page URL is available as `self.web_view.url().toString()` when preload runs (you can pass it through from the JS callback or capture it when starting the preload).
- **Location:** e.g. a subdir like `thumbnails/cover_art` or a top-level `cover_art` next to `thumbnails`, with filenames `{hash}.jpg` (or `.png` if you prefer quality over size). Reusing the same hash as the tiny thumb keeps one canonical “album id” per URL.
- **Benefit:** Next time the user opens that album (same or later session), we can load from file instead of re-downloading.

### 2. Reuse saved cover art when loading a page (high value)

- **Where:** At the start of `_preload_cover_art()`, once you have the cover art URL from JS (and the current page URL), check for an existing saved file for that page URL (same hash + `cover_art/{hash}.jpg`).
- **If file exists:** Load pixmap from file, put it in `_cover_art_cache` under the same key you use for the network path (e.g. the resolved cover art URL), set `_current_cover_art_url`, call `_update_all_modes_cover_art()`, and **skip** the network request.
- **If not:** Keep current behavior: download, then (with recommendation 1) save to disk.
- **Benefit:** No duplicate downloads for albums you’ve already opened; faster and more offline-friendly.

### 3. Avoid double download on first load (medium value)

- **Option A:** When saving the full-size in `_on_cover_art_preloaded`, also generate the 18×18 thumb from that pixmap and write it to the existing tiny-thumb path. Then in `on_metadata_extracted`, **skip** calling `_save_tiny_thumbnail` if a file already exists at `thumbnails/{hash}.jpg` (or if you always generate it from the full-size, you can remove the separate `_save_tiny_thumbnail` download for that URL).
- **Option B:** Keep `_save_tiny_thumbnail` as-is but have it check for an existing full-size file under `cover_art/{hash}.jpg`; if present, load and scale from file instead of downloading.  
- **Benefit:** One download per album on first load instead of two.

### 4. Optional: Preload next album’s cover (lower priority)

- When the current track is set, determine the “next” album URL (e.g. next item in playlist). In the background, ensure that album’s cover is in memory or on disk (e.g. trigger the same “load from file or download” logic without switching the UI). When the user advances, the art is already cached.
- More involved (playlist order, “next” semantics, not blocking UI), so reasonable to do after 1–3.

### 5. Optional: Use saved cover in track-change notification

- For the track change notification, if we have a saved full-size path for the current URL, load from file instead of calling `_load_cover_art_from_url` (which downloads again). Small UX improvement and one fewer request when revisiting albums.

---

## Summary

- **Today:** Player cover art is in-memory only and re-downloaded every time; playlist thumbnails are saved and reused. We do two downloads per album on first load.
- **Recommended next steps:**  
  1) **Save** full-size cover art to disk when we download it (keyed by page URL).  
  2) **Reuse** that file in `_preload_cover_art` when present (load from disk, skip network).  
  3) **Unify** first-load so we only download once (e.g. generate tiny thumb from full-size, or have tiny-thumb path read from full-size file when present).

No code changes have been made; this document is for discussion before implementation.
