# HQ art & image viewer — optimization plan

**Status (2026):** Major performance work is **implemented** in `modules/player_window.py` (and small call sites in `player_widgets.py`, `widgets.py`, `dialogs.py`). Remaining items below are **optional**—revisit only if profiling or a specific scenario still shows pain.

---

## Implemented (summary)

### Album HQ (viewer + lightbox)

- **Decode / scale / persist off GUI thread:** `_HqCoverDecodeRunnable` + `_HqCoverDecodeBridge`; main thread applies via `_on_hq_cover_decode_finished` → `_apply_hq_cover_to_viewer_surfaces()`.
- **Long-edge cap:** `_HQ_ALBUM_CACHE_MAX_PIXEL_DIM = 3000` applied in the worker after decode (lowers RAM, `QPixmap.fromImage`, and `setPixmap` cost).
- **Disk cache:** `hq_album_{md5}.jpg` at **`_HQ_ALBUM_CACHE_JPEG_QUALITY` (92)**; legacy **`hq_album_{md5}.png`** is still read and removed after a successful JPEG write when migrating.
- **Navigation / startup jank:** **`_maybe_refresh_hq_album_art`** is **deferred** (~900 ms, coalesced) and gated by **`_hq_album_session_ready_monotonic`** (~4 s after `PlayerWindow` init). **`_flush_hq_album_refresh_for_viewer()`** runs the pipeline **immediately** when the **image viewer** opens (new or reused) or the **album-cover lightbox** opens; **Advanced** re-enable of HQ uses **`immediate=True`**. **`_clear_hq_cover_art_cache`** stops the defer timer and clears artist-HQ inflight bookkeeping.

### Full-size “mobile” cover on disk (not HQ)

- **`_save_cover_art_to_disk`** writes **`{album_hash}.jpg`** (**`_COVER_ART_DISK_JPEG_QUALITY` = 92**), deletes legacy **`{album_hash}.png`** if present.
- Load paths try **`.jpg` then `.png`** (preload + `load_url` warm-up).

### Artist bio — standard `{md5}.jpg`

- **Off-thread decode / cap / save:** `_ArtistBioThumbDecodeRunnable` + `_ArtistBioThumbDecodeBridge`; same long-edge cap constant as artist HQ side (**1200**), **`_ARTIST_BIO_STANDARD_JPEG_QUALITY` = 90**.
- **Coalescing:** while a fetch+decode for a cache **key** is in flight, extra **`get_or_download_artist_bio_pic`** callers append to **`_artist_bio_thumb_waiters`** (single network GET, all callbacks notified). **`_maybe_schedule_artist_bio_hq_download`** runs once after success.

### Artist bio — `{md5}_hq.jpg`

- **Off-thread decode / cap / save:** `_ArtistBioHqDecodeRunnable` + `_ArtistBioHqDecodeBridge` (**`_ARTIST_BIO_HQ_MAX_PIXEL_DIM` = 1200**, **`_ARTIST_BIO_HQ_JPEG_QUALITY` = 92**).
- **Coalescing:** **`_artist_bio_hq_fetch_inflight`** keyed by **destination path** for `*_hq.jpg` (avoids duplicate schedules for the same output file; different artists can still download in parallel).

### Mobile cover preload (network → memory cache)

- **`_on_cover_art_preloaded`** only **`readAll()`** on the reply path; decode is **`_CoverPreloadDecodeRunnable`** + **`_CoverPreloadDecodeBridge`**. Main thread applies cache + **`_update_all_modes_cover_art`** + **`_save_cover_art_to_disk`** + **`_maybe_refresh_hq_album_art`** when guards still match.
- **`_cover_art_download_inflight`** is released when decode **finishes or fails**, or when the reply path does **not** hand off to a worker (avoids stuck inflight).

### Settings / UI hooks

- **Gate:** `bandcamp_hq_art_in_viewer_and_lightboxes` (Settings → Advanced).
- **Dialogs:** turning HQ back on calls **`_maybe_refresh_hq_album_art(immediate=True)`**.

---

## Current design (accurate mental model)

- **Chrome (regular / mini / micro / nano):** **`_cover_art_cache[mobile_url]`** — mobile-tier pixmaps; HQ is **not** swapped in globally.
- **Image viewer + album lightbox:** optional HQ album pixmap + disk/IV paths as above; **`cover_pixmap_for_image_viewer()`** chooses HQ when valid for the current page + mobile URL.
- **Artist images:** standard **`artist_bio/{md5}.jpg`** + optional **`{md5}_hq.jpg`**; UI refresh via **`_notify_artist_bio_hq_ready`** / popup **`apply_artist_bio_hq_from_disk`** where applicable.

---

## Notes & tradeoffs

- **Caps (3000 / 1200)** reduce decode, memory, and GPU cost; they do **not** reduce **download bytes** unless the fetched URL tier changes.
- **JPEG** on disk trades strict losslessness for size and read speed; quality constants are grouped near the HQ decode runnables in `player_window.py`.
- **Defer vs prefetch:** current behavior **defers** album HQ work after navigation to protect startup and URL churn; **prefetch** (warm HQ before opening IV) is a **product** decision if you ever want “always warm” vs “minimal background cost.”
- **Legacy files:** old **`hq_album_*.png`** and **`{hash}.png`** full-size covers are still **read** where noted; new writes prefer **JPEG**.

---

## Optional next steps (revisit later)

Priority is **only** if you measure or feel a specific remaining hitch.

| Area | Idea |
|------|------|
| **Display-aware cap** | Replace fixed **3000 / 1200** with `f(screen, IV geometry, DPR)` (and optional Advanced numeric max). |
| **User avatars** | **`get_or_download_user_thumbnail`** still decodes/scales on the GUI thread; same worker pattern as artist thumb if needed. |
| **Playlist / background thumbnails** | Move decode/save off-thread or cap concurrency if huge playlists still spike the main thread. |
| **`processEvents` audit** | Many **`QApplication.processEvents`** call sites in `player_window.py`; trim or defer where safe—often high leverage for “mystery” stutter. |
| **Prefetch policy** | Explicit “warm HQ when idle / on Wi‑Fi” vs today’s defer-first behavior. |
| **WebP / lossless WebP** | Only with Qt plugin verification and dual-read migration (see older plan bullets). |
| **WebEngine-heavy pages** | Deferral and scheduling, not more image threading—profile separately. |

---

## Code references (starting points)

| Topic | Location |
|-------|----------|
| Album HQ worker / cap / JPEG | `_HqCoverDecodeRunnable`, `_enqueue_hq_cover_decode_worker`, `_hq_album_disk_path`, `_hq_album_disk_path_for_load`, `_maybe_refresh_hq_album_art`, `_flush_hq_album_refresh_for_viewer` |
| Cover preload async decode | `_CoverPreloadDecodeRunnable`, `_on_cover_art_preloaded`, `_on_cover_preload_decode_finished` |
| Artist standard async | `_ArtistBioThumbDecodeRunnable`, `get_or_download_artist_bio_pic`, `_on_artist_bio_thumb_decode_finished` |
| Artist HQ async | `_ArtistBioHqDecodeRunnable`, `_maybe_schedule_artist_bio_hq_download`, `_notify_artist_bio_hq_ready` |
| Full-size cover JPEG on disk | `_save_cover_art_to_disk` |
| Popup HQ apply | `AlbumArtistSupportPopup.apply_artist_bio_hq_from_disk` (`widgets.py`) |
| IV / lightbox flush | `player_widgets.py` (viewer show / reuse), `widgets.py` (`_show_album_cover_overlay`), `dialogs.py` (Advanced HQ on) |

---

## Non-goals (unless requirements change)

- Replacing **mobile** `_cover_art_cache` with HQ for all chrome (would change bandwidth/UX for thumbnails by design).
- Mandating **WebP** without verifying **PyQt6 / Qt** image plugin availability on all shipped platforms.
