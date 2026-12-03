# Loading Overlay Flash When Switching URLs

## The problem

When navigating to a different album/URL (e.g. choosing "Next" in the playlist), the loading overlay would:

1. Appear (correct)
2. **Briefly disappear** (flash)
3. **Reappear** and stay until the new page actually finished loading

So the overlay flickered off then on instead of staying visible from URL change until load complete.

---

## Root cause: Qt WebEngine signal order

When you call `web_view.setUrl(newUrl)` to navigate from page A to page B, Qt WebEngine does **not** guarantee a simple "one loadStarted, one loadFinished" sequence. In practice we see:

1. **`loadStarted`** may fire (for the new navigation).
2. **`loadFinished`** can then fire for the **old** page (A) — the one we’re leaving.
3. When that `loadFinished` runs, the web view’s **URL has often already been updated to B** (Qt updates the URL before or when emitting the signal).
4. **Another `loadStarted`** may fire for the real load of B.

So we get something like: `loadStarted` → `loadFinished` (actually for A) → `loadStarted` again.

Our code was treating **every** `loadFinished` as "the page we wanted has finished." We also tried to match by URL, but because the URL was already B when the old page’s `loadFinished` ran, we thought "B has finished" and:

- Hid the overlay and ran the fade-out / post-load logic (wrong — B wasn’t done yet).
- Then the real load for B triggered another `loadStarted`, so we showed the overlay again.

Result: overlay off → on = visible flash.

---

## Why URL and load-id checks weren’t enough

- **Load ID** is set in `load_url()` before `setUrl()`. So the *old* page’s `loadFinished` runs when the load id already matches the new load; we can’t tell it’s for the previous document.
- **URL check**: when `loadFinished` (for A) runs, `web_view.url()` is often already B. So we can’t use "current URL == URL we’re loading" to know that this finish is for the **new** page and not the old one.

So we needed a way to know: "did **another** load start **after** this `loadFinished`?" If yes, this `loadFinished` was for the previous page and we must ignore it (and not hide the overlay).

---

## Solution: defer + load-started count

### 1. Count how many times load has started

- In **`load_url()`**, before `setUrl()`: set `_load_started_count = 0`.
- In **`on_page_load_started`**: do `_load_started_count += 1`.

So for a single navigation we might see: count 1 (first `loadStarted`), then maybe count 2 (second `loadStarted` after the spurious `loadFinished`).

### 2. Defer handling of loadFinished

When **`on_page_loaded`** (loadFinished) runs:

- We still do the existing load-id and URL checks (and only consider successful loads).
- We **don’t** run the rest of the logic (hide overlay, fade, post-load work) immediately.
- We store **`load_started_count_when_finished = _load_started_count`** and schedule a callback **280 ms** later:  
  `_on_page_loaded_deferred(success, load_started_count_when_finished)`.

### 3. In the deferred callback: only process if no new load started

In **`_on_page_loaded_deferred`**:

- If **`_load_started_count > load_started_count_when_finished`** → another `loadStarted` happened after this `loadFinished` → this finish was for the **previous** page → **return** and do nothing (don’t hide overlay, don’t run post-load logic).
- Otherwise, re-validate load id and URL (in case the user navigated again during the 280 ms), then run the full post-load logic (cancel timers, hide overlay, fade, autoplay, etc.) as before.

So:

- **Wrong** `loadFinished` (old page): we schedule with count 1. Before 280 ms, a second `loadStarted` runs → count becomes 2. When the callback runs, `2 > 1` → we skip → overlay is never hidden by this finish → no flash.
- **Correct** `loadFinished` (new page): we schedule with count 2 (or whatever it is). No further `loadStarted`. When the callback runs, count is unchanged → we process and hide the overlay once.

The **280 ms** delay gives time for any extra `loadStarted` (from the engine’s re-load or internal navigation) to fire so we can tell "this loadFinished was followed by another load" and ignore it.

### 4. loadFinished before loadStarted (count = 0)

Under main-thread pressure (dist builds, album-theme desktop fetch, facet rebuild, thumbnail batch), Qt can emit **`loadFinished` before the first `loadStarted`** for a `setUrl()` call. Because `load_url()` resets `_load_started_count = 0`, the deferred handler used to treat that finish as valid and hide the overlay; a second `loadStarted` ~1s later then re-showed it (off → on flash).

**Fix:** `_on_page_loaded_deferred` returns without hiding when `load_started_count_when_finished < 1`.

### 5. Late loadStarted after overlay already hidden

When an early `loadFinished` passes the 280 ms window (no second `loadStarted` yet), `fade_in_page()` clears `is_loading`. A **late** `loadStarted` for the same URL/load id then ran the full overlay path again because dedup required `is_loading`.

**Fix:** `on_page_load_started` dedup also applies when `_load_id_when_load_started == _current_load_id` (same navigation), even if `is_loading` is already false.

---

## Supporting safeguards (from earlier attempts)

These are still in place and help in edge cases:

- **`_url_we_are_loading`**: set in `load_url()`. Used so we only process when the current page URL matches the one we requested (with base-URL comparison so query params don’t break it). Helps when URL *is* still correct and we’re just filtering by count.
- **Don’t hide overlay from geometry/resize while a load is pending**: `update_loading_overlay_geometry()` and the resize/show paths only hide the overlay when `not is_loading` **and** there is no `_url_we_are_loading` set. So theme/layout updates during load don’t briefly hide the overlay.
- **Clearing `_url_we_are_loading`** when we actually hide the overlay (in the fade callback, force_hide, failsafe, etc.) so the next load can set it again and the guards behave correctly.

---

## Code references

- **`load_url()`** (e.g. ~8474–8478): sets `_load_id_when_load_started`, `_url_we_are_loading`, **`_load_started_count = 0`**, then `setUrl()`.
- **`on_page_load_started()`** (~8634–8638): increments **`_load_started_count`**, sets `is_loading = True`, shows overlay.
- **`on_page_loaded()`** (~8724–8752): load-id and URL checks, then schedules **`_on_page_loaded_deferred(success, load_started_count_when_finished)`** with **280 ms** delay and returns.
- **`_on_page_loaded_deferred()`** (~8754–8781): if **`_load_started_count > load_started_count_when_finished`** → return; else re-check load id/URL and run the rest of the post-load logic (cancel timers, `_has_url_loaded`, preload, fade, hide overlay, etc.).

---

## Summary

The flash was caused by Qt WebEngine emitting **`loadFinished` for the previous page** (with the new URL already set) **before** the real load for the new page completed, so we hid the overlay too early and then showed it again on the next `loadStarted`. The fix is to **defer** handling of `loadFinished` by 280 ms and only treat it as "our" load if **no additional `loadStarted`** has run in the meantime (using a simple **load-started count**). That way we ignore the spurious finish and only hide the overlay when the intended page has actually finished loading.
