# JS Track Tracking – Dependencies and Safe Optimizations (Discussion Only – No Changes)

## What you asked

You wanted to understand what depends on JS track tracking (shuffle, repeat, last track before URL switch) and what we can safely do (e.g. batching/debouncing) without breaking those features.

---

## Two different “track” data flows

There are two separate flows that both use the Bandcamp page’s DOM/JS:

1. **Tracklist for display** – “What are the track titles and numbers for the current album?”
2. **Current track number and shuffle/repeat** – “Which track is playing now?” and “What is the list of track numbers for shuffle?”

They use different JS and different Python handlers. Only (1) is a good candidate for batching/debouncing on the Python side.

---

## 1. Tracklist for display (safe to batch/debounce)

**JS:**  
`_update_tracklist` (RegularPlayerWidget) and `_update_playlist_tracklist` (PlaylistSidebar) run JavaScript that reads `#tracklist` (and similar) and returns a list of objects: title, `dataNum`, duration, etc.

**Python:**  
The callback receives this list and **fills the tracklist widget** (the QListWidget in the sidebar/player): clear, then add one item per track. This is **purely for display**.

**Used by:**
- Showing the list of tracks next to the player and in the playlist sidebar.
- **Not** used by shuffle, repeat, or last-track memory (those use the other flow below).

**Safe optimizations:**
- **Debounce:** When a “track list” result arrives, schedule applying it to the widget (e.g. 100 ms). If another result arrives before that, replace the pending data and reset the timer. Apply once per burst. This cuts redundant “clear + add 40 items” when Bandcamp’s page fires multiple times.
- **Content check:** Before replacing the list, compare new track count (and optionally a simple hash of titles or first/last title) to what’s currently in the widget; if identical, skip the clear/add. This avoids redundant UI updates when the data hasn’t changed.

**Do not:**  
Change when or how often we **run** the JS that gets the track list (e.g. on load, on timer). We can only change how we **handle the result** in Python (debounce + optional content check).

---

## 2. Current track number and shuffle (do not debounce this path)

**Current track number (for “last track” memory and shuffle index):**
- **JS:** `_update_current_track_number()` runs JS that reads `.current-track` or `li.track.playing` (and similar) and returns the **current playing track number**.
- **Python:** The callback updates `_current_track_number` and saves it as `last_played_track_number` in settings. Used for:
  - Resuming “last played track” on startup or when returning to an album.
  - Shuffle: keeping `_shuffled_track_index` in sync with the current track.

**Shuffle track list:**
- **JS:** `_create_shuffled_track_list(album_url)` runs **its own** JS: reads `#tracklist` and `li.track` to get **track numbers** only, returns a list of integers.
- **Python:** The callback builds the shuffled order, stores it, and injects it into the page as `window.bandcampShuffledTrackList` (and index). It does **not** use the Python tracklist widget.

**Repeat:**
- Stored in Python (`repeat_mode`) and synced to JS (`window.bandcampRepeatMode`). No dependency on track list or current-track JS.

So:
- **Shuffle** depends on: DOM `#tracklist` and `li.track` (via its own JS), and on `_current_track_number` for “where we are” in the shuffled list. It does **not** depend on the **display** tracklist widget.
- **Repeat** does not depend on any track list.
- **Last track memory** depends on: the **current track number** JS (`_update_current_track_number`), not on the display tracklist.

**Do not:**  
Debounce or batch the **current track number** callback or the **shuffle** JS/callback. Those must stay responsive so shuffle index and last-track state are correct. Only the **display** tracklist update (flow 1) is safe to debounce/content-check.

---

## Summary table

| Data / feature        | Source (JS)                    | Python consumer              | Safe to batch/debounce?     |
|-----------------------|--------------------------------|------------------------------|-----------------------------|
| Track list (titles, etc.) | _update_tracklist / _update_playlist_tracklist | Tracklist widget (display)   | **Yes** – debounce and/or content check |
| Current track number  | _update_current_track_number   | _current_track_number, last_played_track_number, shuffle index | **No** – keep as-is         |
| Shuffle track numbers | _create_shuffled_track_list    | _shuffled_track_list, injected into JS | **No** – keep as-is         |
| Repeat mode           | N/A (Python → JS sync only)    | repeat_mode                  | N/A                         |

---

## Recommendation

When we implement **Phase 5** (tracklist update batching/debounce), we will:

- Apply debounce and/or content check **only** in the **on_tracks_received** (or equivalent) callbacks that **populate the tracklist widget** in:
  - `RegularPlayerWidget._update_tracklist`
  - `PlaylistSidebar._update_playlist_tracklist` (and any nano/image-viewer equivalents that use the same pattern).
- Leave unchanged:
  - `_update_current_track_number` and its callback.
  - `_create_shuffled_track_list` and its callback.
  - Repeat and shuffle mode sync.

That way shuffle, repeat, and “remember last track” keep their current behavior while we reduce redundant display updates from repeated JS track-list results.
