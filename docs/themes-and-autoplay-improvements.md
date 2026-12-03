# Themes and Autoplay Improvements

This document describes the theme-related improvements (faster, single-pass album theme; instant cover art from cache; saved theme first pass) and the autoplay retry fix (no restart after user pauses).

---

## 1. Theme: Faster and Single-Pass

### 1.1 Cache-first in `load_url`

When the Album theme is selected and we load a Bandcamp URL, we now set `_album_colors` from the **in-memory album theme cache** (if available) **synchronously** in `load_url`, before the 250 ms apply timer runs.

- **Before:** Theme was applied at 250 ms with whatever palette we had (often previous URL or default); when `_sample_album_colors` finished (cache hit or fetch), we applied again.
- **After:** If the URL is in `_album_colors_cache`, we set `_album_colors` and `_album_colors_url` immediately. The 250 ms apply then uses the correct palette in one pass; the later run from `_sample_album_colors` often does nothing because `apply_theme()` skips when the palette is unchanged.

**Files:** `modules/player_window.py` — in `load_url`, after `_try_set_album_colors_from_saved(url)`, we look up `_normalize_album_cache_url(url)` in `_album_colors_cache` and, on hit, set `_album_colors` and `_album_colors_url` so the 250 ms apply has the correct palette (no cover-art call here).

### 1.2 Skip apply when palette unchanged

`apply_theme()` already compared the newly computed palette to the current one and returned without calling `_apply_theme_styles()` when they were equal. No code change was made; this is why the “second pass” from `_sample_album_colors` often becomes a no-op after cache-first.

### 1.3 Single place that schedules sampling

Album theme color sampling (`_sample_album_colors`) is now scheduled from **one** place per load: **`on_page_loaded`** at 200 ms. The 400 ms schedule that was in `load_url` was removed to avoid duplicate timers and redundant apply paths.

---

## 2. Cover Art: Instant Display from Disk

### 2.1 Disk-first in `load_url`

When we load a Bandcamp URL, we immediately check the **cover art disk cache** (same key as elsewhere: `_album_url_hash(url)` → `cover_art/{hash}.png` or `.jpg`). If a file exists, we load it into a `QPixmap`, store it in `_cover_art_cache[url]` (using the page URL as the key for this path), set `_current_cover_art_url = url`, and call **`_update_all_modes_cover_art()`**. Regular, mini, micro, and nano all get the saved cover art right away without waiting for the page or JavaScript.

### 2.2 Cache key migration when JS returns

When `_preload_cover_art`’s JavaScript later returns the real **image** URL (Bandcamp CDN), we no longer clear the cache. If the current cache entry is keyed by the page URL (our disk-first key), we **migrate** that pixmap to the new key `cover_art_url` and set `_current_cover_art_url = cover_art_url`. If we already have a pixmap for `cover_art_url` (e.g. after migration), we call `_update_all_modes_cover_art()` and return. So the same saved art is used for all modes, and we avoid a second visual update when the key changes.

---

## 3. Saved Album Theme in One Pass (First Pass)

### 3.1 Problem

With “Prefer saved” album theme on, the UI could show the **retrieved** (web/cache) palette first and then the **saved** palette — two passes. Causes included:

- **URL mismatch:** The loaded URL often had a query string (e.g. `?from=fanwshdgst`) while the saved theme was stored for the path only. `find_album_stem_by_url` and the cache key did not normalize query strings, so the saved theme was not found in `load_url`, and we fell back to cache (retrieved).
- **Cache overwriting:** When “Prefer saved” was on we still ran cache-first; if saved wasn’t found (e.g. due to URL mismatch), we overwrote with retrieved.

### 3.2 URL normalization (strip query)

- **`_normalize_url_for_album_match`** (in `modules/themes.py`): Now strips the **query string** as well as fragment and trailing slash. So `https://artist.bandcamp.com/album/name?from=home` and `https://artist.bandcamp.com/album/name` both normalize to the same value and match the same saved theme.
- **`_normalize_album_cache_url`** (in `modules/player_window.py`): Now also strips the **query string**, so the album theme cache key and the saved-theme lookup use the same normalized URL.

With this, `_try_set_album_colors_from_saved(url)` in `load_url` finds the saved theme even when the request URL has query parameters, so the 250 ms apply uses the saved palette in one pass.

### 3.3 Cache-first only when we didn’t set saved

We only set `_album_colors` from the in-memory cache in `load_url` when **`_album_colors_url != cache_key`**. So:

- If we **did** set from saved in `load_url`, `_album_colors_url` is already equal to `cache_key` → we do **not** overwrite with cache → one pass with saved.
- If we **did not** set from saved (no saved theme for this URL or Prefer saved off), we use the cache as before for a fast first apply.

### 3.4 Replace cache with saved when we apply saved

Whenever we apply a **saved** album theme for a URL (in `_try_set_album_colors_from_saved` or in `_sample_album_colors` when using a saved theme), we now **write that palette into the album theme cache** for that URL (in-memory and to `album_theme_cache.json`). So:

- **First visit** to a URL with a saved theme: we may still get two passes if the URL didn’t match in `load_url` (e.g. redirect). As soon as we apply the saved theme, we overwrite the cache entry for that URL with the saved palette.
- **Next visit** (same session or after restart): The cache returns the saved theme, so we either get it from `_try_set_album_colors_from_saved` or from cache in `load_url` — in both cases we show the saved theme in one pass.

**Files:** `modules/player_window.py` (cache update in `_try_set_album_colors_from_saved` and in both “Prefer saved” and “over cache” blocks in `_sample_album_colors`), `modules/themes.py` (query stripping in `_normalize_url_for_album_match`).

---

## 4. Autoplay Retry: Don’t Restart After User Pauses

### 4.1 Problem

Autoplay runs, then a **retry** is scheduled (e.g. 2.5 s later) in case playback didn’t start. If playback **did** start and the user **paused** (via our shortcut/widget or via the **Bandcamp page** play/pause button), the retry still ran, saw “not playing,” and called `auto_play_first_track` again, starting playback and frustrating the user.

### 4.2 Approach 1: Flag when user pauses via our UI

When the user triggers play/pause through our app (`_trigger_play_pause` — keyboard shortcut or Qt play button), we run a small JavaScript check to see if the **audio element is currently playing**. If it is, we set **`_user_paused_after_autoplay_this_load = True`** before running the actual play/pause toggle. In **`_maybe_retry_autoplay`**, we skip the retry if this flag is set and clear the play-button spinner. The flag is reset on each new URL load in `load_url`.

This only covers pauses that go through our code; it does **not** cover the user clicking the play/pause button on the Bandcamp page.

### 4.3 Approach 2: “Had playback” check (covers page button too)

We cannot know “user clicked pause” when they use the page’s button. We can know: **“playback had started and then stopped.”**

The retry check in **`_maybe_retry_autoplay`** now asks the page for:

- **`playing`** — `!audio.paused && audio.readyState >= 2 && audio.currentTime >= 0` (same as before).
- **`had_playback`** — `audio.readyState >= 2 && audio.currentTime > 0` (audio had data and has advanced, so it played at least a bit).

In the callback:

- If **`playing`** → do not retry, clear spinner.
- Else if **`had_playback`** → **do not retry**, clear spinner. Treat as “playback started then stopped” (e.g. user paused on the page or in the app).
- Else → retry as before (playback really never started).

So:

- **Pause via our app** — still covered by `_user_paused_after_autoplay_this_load` when we detect “was playing” in `_trigger_play_pause`.
- **Pause via the Bandcamp page** — now covered by “not playing but `had_playback`” in the retry check, so we skip retry and do not start playback again.

**Files:** `modules/player_window.py` — `load_url` (reset `_user_paused_after_autoplay_this_load`), `_trigger_play_pause` / `_run_play_pause_js` (optional playing check and flag), `_maybe_retry_autoplay` (skip when `_user_paused_after_autoplay_this_load` or when `had_playback` is true and `playing` is false; JS returns `{ playing, had_playback }`).

---

## Summary Table

| Area | Change | Outcome |
|------|--------|--------|
| Album theme | Cache-first in `load_url` | 250 ms apply often has correct palette; one pass on cache hit. |
| Album theme | Sampling only from `on_page_loaded` | One timer per load; single source for sampling. |
| Album theme | Skip apply when palette unchanged | Second pass often no-op. |
| Cover art | Disk-first in `load_url` + key migration | Saved cover shows immediately in all modes. |
| Saved theme | Normalize URL (strip query) | Same logical album matches saved theme in `load_url`. |
| Saved theme | Update cache when applying saved | Next load gets saved from cache in one pass. |
| Autoplay retry | Flag when user pauses via app + “had_playback” | Retry does not restart playback after user pauses (app or page). |
