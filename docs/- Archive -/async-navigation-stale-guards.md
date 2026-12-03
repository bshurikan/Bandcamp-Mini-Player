# Async navigation stale guards

This note describes why late async results (JavaScript callbacks, `QNetworkReply`, etc.) can show the **wrong album cover, title, or playlist metadata** after a quick navigation, and what the player does about it. It also records **optional follow-ups** if you still see edge cases.

## The problem

Several features chain work asynchronously:

1. User loads album **A** → WebEngine runs JS or starts a network fetch.
2. User loads album **B** before step 1 finishes.
3. The callback for **A** still runs and may update **global** state (window title, in-memory cover cache keyed by “current” expectations, playlist row text tied to “current page” assumptions).

Without guards, **B** is on screen but **A**’s data “wins” the last write. That is a classic **stale async** bug, not necessarily duplicate playlist rows or a broken cache on disk.

## What we implemented

All of this lives in `modules/player_window.py` on `PlayerWindow`.

### Helpers

- **`_norm_bandcamp_page_url_for_guard(url)`**  
  Normalizes a Bandcamp page URL for comparison: strip query and fragment, trim, optional `http` → `https`, lowercase. Two URLs that refer to the same “page” for guard purposes should compare equal.

- **`_async_nav_matches(expected_load_id, expected_page_norm)`**  
  Returns true only if:

  - `_current_load_id` still equals `expected_load_id` (each navigation bumps this counter), and  
  - If `expected_page_norm` is non-empty, the **current** `web_view` URL (normalized the same way) still equals it.

So every async callback can capture `(load_id, page_norm)` when work is **scheduled** and ignore results when the user has moved on.

### Cover art preload

- **`_preload_cover_art`**  
  When JS returns a cover URL (or schedules retries), the handler first checks `_async_nav_matches`. Network replies store **`load_id`** and **`page_url_norm`** on the `QNetworkReply`.

- **`_on_cover_art_preloaded`**  
  Before applying downloaded bytes to the cache, UI, and disk, it verifies those properties against the current navigation (and still requires the reply URL to match `_current_cover_art_url` where that applies). `deleteLater()` on the reply always runs so replies are not leaked.

- **`_cover_art_preload_retry_tick`**  
  Uses the same URL normalization helper so retry ticks stay consistent with the JS callback guards.

### Metadata and title

- **`extract_metadata_from_page`**  
  Captures load id + normalized URL when `runJavaScript` is queued. **`on_metadata_extracted`** returns immediately if navigation no longer matches, so playlist display text and cover URL metadata are not updated from a stale DOM.

- **`update_title_from_page`**  
  Captures `sync_load_id` and `sync_page_norm` per invocation (including for `titleChanged` and `document.title` callbacks) so a late title from a previous page does not overwrite the window title or header label.

Together, this targets the “rare wrong cover/title after next album” class of bugs without changing normal single-album behavior.

## What we deliberately did *not* guard (and why)

### Tiny thumbnail download (`_save_tiny_thumbnail` → reply `finished`)

A strict guard of the form “current `web_view` URL must still equal `playlist_url`” would **block legitimate work**: metadata for album **A** can correctly start a thumbnail fetch, the user can navigate to **B**, and the image bytes are still for **A** and should still be written to **A**’s thumbnail path (keyed by `playlist_url` / hash). The metadata callback is already stale-guarded, so this path is only entered for a DOM result that was still current when it ran.

If you ever need extra safety here, use a **narrower** rule (see below), not the full page+load guard.

## Optional follow-ups if something still slips through

1. **Thumbnail / sidebar: “same URL, newer load” token**  
   Store a small monotonic integer (or copy of `_current_load_id`) per `playlist_url` when starting a thumbnail fetch. On `finished`, apply only if that token still matches **or** the playlist row was not superseded by a newer explicit refresh. This avoids conflating “stale navigation” with “late but correct file for album A.”

2. **Instrument logging (debug builds)**  
   When a stale guard drops a callback, log at debug level: expected vs current load id and normalized URLs. That makes it obvious in the field whether races remain or something else is wrong.

3. **Normalize once at `load_url`**  
   If `_current_load_id` and normalized URL were updated in one place with a single “navigation epoch” object, callbacks could hold a reference to that object and compare identity or version—slightly less duplication than capturing two scalars everywhere.

4. **Other async surfaces**  
   Any new `runJavaScript`, delayed `QTimer`, or `QNetworkReply` that mutates “current album” UI or global cache should use the same two-part guard (or the epoch object in item 3).

## Expectations

These guards are **cheap** (integer compare + string normalize on the current URL) and should eliminate most wrong-cover/wrong-title flashes when switching albums quickly. If anything odd remains, note whether it involves **playlist-only** updates (sidebar thumbs) vs **main player** chrome; that narrows which path to extend next.
