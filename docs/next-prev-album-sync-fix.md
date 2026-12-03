# Next / Previous Album Sync Fix

This document describes the fix for the playlist sometimes **skipping albums** (e.g. skipping a single or the next album in order) when using **Next album** or **Previous album**.

---

## 1. Problem

When pressing **Next album** or **Previous album**, the player could jump over an album instead of moving to the adjacent row. For example:

- Playlist order: *Victory Heat Rally* → *Inertia* (Mitch Murder) → *Leather Temple* (Carpenter Brut)
- User is playing *Victory Heat Rally* and presses **Next album**
- Expected: load *Inertia*
- Actual: *Inertia* was skipped and *Leather Temple* loaded

This was **not** caused by “singles” or track count; it was caused by the playlist’s **current item** being out of sync with the URL actually playing.

---

## 2. Cause

Next/previous album logic works by:

1. Taking the playlist’s **current item** (the row the app thinks is “now playing”)
2. Computing the next or previous row among **valid** items (items with a URL)
3. Loading that row’s URL

Previously, we only **synced** the current item from the player’s URL when it was **missing** (`if not self.current_item`). So:

- If the user had previously selected or loaded another row (e.g. *Inertia*), or if `update_current_item` had not been called for the current page (e.g. URL variants, timing), the playlist could still have *Inertia* as `current_item` while the player was actually on *Victory Heat Rally*.
- On **Next album**, the code used that **stale** current item (e.g. *Inertia* at valid index 6), so “next” became valid index 7 (*Leather Temple*) and *Inertia* was skipped.

So the skip happened because “current” was wrong, not because of any special handling of singles or short albums.

---

## 3. Fix

**Always** sync the current item from the player’s URL at the start of **Next album** and **Previous album**, instead of only when `current_item` is `None`.

- **`load_next_album`**  
  Before computing the next index, get the player’s current URL (from `parent.web_view.url().toString()`). If it’s a Bandcamp URL, call `update_current_item(current_url)`. Then compute the next row from the (now correct) current item.

- **`load_previous_album`**  
  Same idea: sync from the player URL first with `update_current_item(current_url)`, then compute the previous row from the updated current item.

So whenever the user presses Next album or Previous album, the playlist first aligns its current item with the page that is actually loaded, then moves one row forward or backward. That prevents skipping when the playlist was out of sync.

---

## 4. Files Changed

- **`modules/playlist.py`**
  - **`load_next_album`:** Removed the `if not self.current_item` guard around the “sync from player URL” block. We now always get the player URL and call `update_current_item(current_url)` when it’s a Bandcamp URL, then require `current_item` to be set before proceeding.
  - **`load_previous_album`:** Added the same “sync from player URL” block at the start (get URL, call `update_current_item`, then require `current_item`). Previously there was no sync here; we now mirror the next-album behavior.

---

## 5. Result

- Next album and Previous album are computed from the **actually playing** URL, so adjacent albums (including singles or short EPs) are no longer skipped when the playlist’s idea of “current” was stale.
- Sync runs only when the player has a Bandcamp URL; otherwise we still require an existing `current_item` and bail with “No current item set” if none.
