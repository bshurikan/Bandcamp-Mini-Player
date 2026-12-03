# Desktop `data-tralbum` prefetch (tracklist, nav, cover art, notifications)

## Purpose

Bandcamp embeds structured release JSON in desktop album/track pages (`<script data-tralbum="…">`). The player already reads the same data live via `TralbumData` in the mobile webview after `runJavaScript`.

This feature adds a **parallel urllib fetch** of desktop HTML to:

1. **Populate tracklists sooner** while the webview is still loading or before mobile `TralbumData` is ready.
2. **Harden metadata UI** when JS extract retries or returns empty (slow connections, overlay visible, hidden webview).
3. **Reuse HTML** already fetched for album palette or playlist thumbnails when possible.
4. **Populate album/track nav button labels sooner** (regular, mini, micro, nano, image viewer) from the same `data-tralbum` parse.
5. **Resolve canonical cover art** from `og:image` / `art_id` before carousel DOM settles (avoids wrong mockup/CD images on multi-image pages).
6. **Feed track-change notifications** with the same prefetch metadata so toasts are fast *and* correct on URL load.

Playback, login, wishlist, and follow remain **webview-first**. Prefetch does not replace Chromium navigation failsafes or automatic reload when `loadFinished` never fires.

## Tralbum API path (2026-06-18)

When numeric IDs are known from a prior ``data-tralbum`` parse, background workers try Bandcamp's internal JSON APIs before downloading desktop HTML:

1. ``GET /api/mobile/24/tralbum_details?band_id=&tralbum_id=&tralbum_type=``
2. On miss: ``GET /api/tralbum/2/info`` (same query params)
3. On miss: desktop HTML (existing path)

IDs are persisted in ``tralbum_ids_cache.json`` (keyed like ``album_theme_cache.json``). First visit to any URL still uses HTML to learn IDs; revisits and bulk playlist work use the smaller API payload.

## Release metadata consolidation (2026-06-18)

Playlist thumbnails, playlist row display text, and navigation tracklist prefetch now share **one coalesced fetch per URL** via ``_release_metadata_fetch_blocking`` in ``player_window.py``:

- In-memory memo (``_release_metadata_memo``) keyed by normalized album URL
- In-flight dedupe: concurrent waiters block on the same ``threading.Event`` until the leader finishes ``fetch_release_tralbum``
- Thumbnail queue still uses QNetwork only for **cover image** download after metadata is resolved
- Album palette worker (CSS colors) stays on its own thread but **publishes** parsed tralbum into the shared memo after desktop HTML fetch (no extra GET for thumb/display/prefetch)
- Memo cleared when playlist thumbnail work is cancelled (playlist cleared/replaced)

| Consumer | Path |
|----------|------|
| Tracklist / nav / cover prefetch | ``_start_tracklist_prefetch_thread`` → coalesced fetch |
| Playlist thumbnails | ``_release_metadata_thumbnail_worker`` → coalesced fetch → image GET |
| Playlist display text | ``_release_metadata_display_text_worker`` → coalesced fetch |
| Album palette (colors only) | Separate urllib GET; memo publish from same HTML |

Shared parsers: ``tracklist_from_tralbum_json``, ``nav_metadata_from_tralbum_json``, ``cover_art_url_from_tralbum_json`` in ``modules/bandcamp_tralbum_prefetch.py``.

## Architecture

```
load_url(album/track URL)
    ├─ WebEngine: mobile Bandcamp page (playback, fan actions, authoritative playability)
    └─ Background thread: GET desktop HTML
            ├─ parse data-tralbum JSON  →  provisional tracklist cache
            ├─ nav_metadata_from_desktop_html  →  album/artist/track labels
            ├─ cover_art_url_from_desktop_html →  canonical bcbits art URL
            └─ (optional) same HTML also used for album palette / og:image thumbnails

fetch_bandcamp_tracklist_from_page(callback)
    ├─ Hit in-memory page cache (JS extract, non-placeholder)?  → callback(cache)
    ├─ Hit prefetch cache for this URL + load_id?               → callback(prefetch)  [provisional]
    └─ runJavaScript(TRACKLIST_EXTRACT_JS)                      → callback(JS)      [authoritative]
```

**Provisional vs authoritative**

- Prefetch rows may appear before the overlay hides.
- Mobile JS result **replaces** prefetch when it returns a non-empty, non-placeholder list.
- Playability flags from desktop JSON are best-effort; mobile DOM / `TralbumData` wins after load.
- Nav button labels: album/artist prefetch applies immediately; **track label on album pages** comes from autoplay intent (resume / first track), not `trackinfo[0]`. **Singles (`/track/`)** use the track title for the album nav button (`Track by Artist`, matching DOM `.tralbum-name`). Playback poll DOM updates are gated until the intended track is active (blocks featured-track / stale-DOM flashes). Album label handoff holds the prefetch text until DOM reports the **same** visible string (blocks rewording / artist-formatting flashes).

### Cover art pipeline

```
desktop HTML prefetch
    └─ cover_art_url_from_desktop_html (og:image + data-tralbum art_id)
            └─ _cover_prefetch_url / _cover_prefetch_page_key (per load_id)
                    └─ _resolve_cover_art_url() prefers canonical over carousel JS
                            └─ disk cache: {hash}.jpg + {hash}.token (bcbits art id)
```

- Carousel JS (`BANDCAMP_COVER_ART_CAROUSEL_JS`) only runs when canonical URL is missing; prefers `.carousel-item.active` / first `.carousel-item` (not loose `[class*="active"]`).
- **Token sidecar** (`.token` next to cover/thumb hash): stale wrong art self-heals on next fetch; playlist thumbs use `_thumbnail_cache_trusted_on_disk()`.

### Track-change notifications

Notifications are driven from the playback UI poll in `BasePlayerWidget._update_playback_state` → `_show_track_change_notification`. As of this session they **merge prefetch** the same way nav buttons do:

| Step | What happens |
|------|----------------|
| URL load | Clear widget track state (`_current_track_number/title/album`); capture `_playback_notification_previous_url`; arm `_pending_url_playback_notification` when autoplay suppression is set |
| Autoplay settle | Outer poll gate stays off while `suppress_autoplay_track_ui`; when it clears, pending URL flag or URL-change detection fires one toast |
| Toast build | `enrich_notification_poll_result()` merges `_nav_prefetch_metadata`, intended autoplay track (`_autoplay_notify_target_track` + tracklist/prefetch rows), playlist fallback |
| Defer | `should_defer_track_change_notification()` skips only when DOM is still settling **and** prefetch cannot correct it |
| Cover in toast | `resolve_notification_cover()` checks `_cover_art_cache` in memory before disk paths or network |

See also `docs/track-change-notification-autoplay-suppression.md` for the older double-toast suppression design (`_autoplay_notify_target_track`, startup pending flag).

## Code map

| Area | Location |
|------|----------|
| HTML parse + tralbum → track rows | `modules/bandcamp_tralbum_prefetch.py` |
| HTML parse + tralbum → nav labels | `modules/bandcamp_tralbum_prefetch.py` — `nav_metadata_from_tralbum_json`, `format_nav_*` |
| Cover URL from HTML | `modules/bandcamp_tralbum_prefetch.py` — `extract_og_image_from_html`, `cover_art_url_from_desktop_html`, `BANDCAMP_COVER_ART_CAROUSEL_JS` |
| Art token helpers | `modules/utils.py` — `bandcamp_bcbits_art_token_from_url`, `bandcamp_cover_art_urls_match` |
| Prefetch thread, ingest, cache | `modules/player_window.py` — `_start_tracklist_prefetch_thread`, `_ingest_tracklist_prefetch_from_html` |
| Cover canonical + disk token | `modules/player_window.py` — `_canonical_cover_art_url`, `_resolve_cover_art_url`, `_load_cover_pixmap_from_disk`, `_thumbnail_cache_trusted_on_disk` |
| Provisional tracklist delivery | `modules/player_window.py` — `fetch_bandcamp_tracklist_from_page` |
| Provisional nav button labels | `modules/player_window.py` — `_maybe_apply_nav_metadata_prefetch`, `_nav_prefetch_dom_*_update_allowed` |
| Notification enrich + defer | `modules/player_window.py` — `enrich_notification_poll_result`, `should_defer_track_change_notification`, `_notification_cover_art_path`, `_arm_pending_url_playback_notification` |
| Notification trigger | `modules/player_widgets.py` — `_update_playback_state` (change detection), `_show_track_change_notification` |
| Nav button width / elide | `modules/player_widgets.py` — `_update_album_button_width(force=True)`, Win10 elide fix in `_nav_menu_btn_text_rect_and_elide_width` |
| Shared HTML (no extra GET) | Palette worker `_start_album_desktop_palette_fetch_thread` (publishes memo + tracklist ingest), coalesced release-metadata fetch |
| Invalidation on navigation | `_invalidate_bandcamp_tracklist_page_cache` |

## What this improves

| Scenario | Expected effect |
|----------|-----------------|
| Slow connection, overlay still up | Tracklist / playlist Tracks tab may show titles/durations earlier |
| `TralbumData` late, “Loading tracks… (retrying)” | Fewer empty retries; prefetch may fill UI first |
| Multi-image album pages (CD mockups in carousel) | Correct main cover; token-validated disk cache |
| URL load + autoplay | Nav labels and notification use prefetch; one toast when intended track settles |
| Nav button truncation (regular/mini/micro) | Album button width updates on prefetch and when loading clears |
| Warm album palette cache (HTML not re-fetched) | Dedicated prefetch thread still runs when page tracklist cache is cold |
| Steady-state after page loaded | Little change (JS cache already fast) |
| Broken webview navigation / no audio | **No fix** — failsafe reload still applies |

## What this does not fix

- `loadFinished` never firing (overlay failsafe reload unchanged)
- Stream / player stuck
- Fan login, wishlist, follow (DOM / session in webview)
- Custom-domain hosts without `bandcamp.com` in URL (same scope as existing palette prefetch)
- Nano mode does not have a separate track-change toast path (regular `BasePlayerWidget` only)

## Testing checklist

### Speed (first load, cold cache)

1. Throttle network (slow 3G or hotspot).
2. Load an album with 10+ tracks.
3. Open tracklist menu or playlist **Tracks** tab while overlay is visible.
4. Note whether real titles appear before overlay hides vs before this feature.

### Reliability

1. Albums that previously showed “Loading tracks… (retrying)” or “Page didn’t finish loading”.
2. Single-track `/track/` pages (placeholder “Track 1” should be replaced by prefetch or JS).
3. Rapid album switching — prefetch must not show previous album’s tracks (load_id + URL key).
4. After failsafe reload — prefetch refreshes for new load_id; JS still authoritative.
5. Multi-image pages (e.g. Castle Rat *The Bestiary*, Scandroid) — main cover, not package mockup.
6. **URL change notification** — load album A, then album B (playlist / URL bar / next album): one toast when B’s track settles; in-album next/prev still toasts.
7. **Startup** — first album still toasts via `_pending_startup_playback_notification`.

### Regression

1. Playability greying on purchase-only / unplayable tracks (after page settles).
2. Track order matches Bandcamp.
3. Shuffle Tracks mode still rebuilds from JS extract.
4. Album theme palette fetch still works (shared HTML path on cold palette cache).
5. Nav album/track buttons: no early truncation on singles; even spacing vs ℹ icon.

### Optional comparison

- Same album twice: second load should be instant from JS page cache; prefetch is invisible.
- Log lines: `[Tracklist prefetch] stored N tracks for …`, `[Nav prefetch] stored album/track labels for …`, `[Cover prefetch] stored canonical art for …`

## Related docs

- `docs/track-change-notification-autoplay-suppression.md` — autoplay double-toast suppression (`_autoplay_notify_*`)
- `docs/IMPORT_COLLECTION.md` — fancollection API import (separate from per-page prefetch)
- `docs/RESOURCE_BLOCKING.md` — WebEngine interceptor policy
- `docs/cover_art_caching_analysis.md` — older cover/notification cache notes
- External reference: [Bandcamp Deck](https://github.com/tobias-d/bandcamp-player-extension) `rules/metadata-rules.md` (tralbum API + HTML fallback; we use HTML `data-tralbum` only)

## Future options (not implemented)

- ~~Merge desktop GET with palette worker only (single sidecar thread always).~~ **Partial (2026-06-18):** coalesced release-metadata fetch + palette memo publish; palette CSS parse still separate.
- ~~`/api/tralbum/2/info` when IDs known from parsed JSON.~~ **Implemented (2026-06-18):** `tralbum_ids_cache.json` + API-first path inside `fetch_release_tralbum` (shared by all consumers).
- ~~Playlist row “Album by Artist” from prefetch `artist` / `album_title` fields.~~ Done via display-text prefetch (#2).
- Custom-domain desktop fetch (vanity hosts).
- ~~Notification cover: load from in-memory `_cover_art_cache` before any disk read (see `docs/cover_art_optimization_analysis.md`).~~ **Implemented (2026-06-18):** `_notification_cover_pixmap_from_memory` + memory-first `resolve_notification_cover`; async notification fetch also checks cache before network.

---

## Session handoff — 2026-06-18

Use this section to resume on another machine or in a new chat.

### Workspace

- **Path:** `Documents\- Scripts -\Bandcamp (Python)\Beni's Bandcamp Player`
- **PowerShell:** apostrophe in `Beni's` breaks some commands — use `cmd /c` for `py -m py_compile`, or run from `C:\Users\cedmunds\` wrapper scripts.
- **Edit:** `modules/` tree only — ignore `*(conflicted)*` duplicate files.
- **Git:** User did not request commits this session; verify `git status` before assuming anything is committed.

### What was completed this session

1. **Nav button layout** — Album/track menu truncation and spacing (regular/mini/micro); `force=True` on album width; Win10 elide double-subtraction fix; both buttons resize when loading clears.
2. **Cover art hardening** — Canonical URL from desktop HTML; carousel JS tightened; disk `.token` sidecar; no pixmap alias of wrong art across URLs.
3. **Thumbnail self-heal** — Same token validation for playlist thumb enqueue (`_thumbnail_cache_trusted_on_disk`).
4. **Notification + prefetch** — `enrich_notification_poll_result`, defer guards, canonical cover path for toast.
5. **URL-change notification regression fix** — Clearing track state on load had removed `album_changed` detection; restored via `_pending_url_playback_notification`, `_playback_notification_previous_url`, and `_arm_pending_url_playback_notification()` in `_maybe_arm_autoplay_notify_suppression_for_url`.

### Key state variables (notifications)

| Variable | Set where | Purpose |
|----------|-----------|---------|
| `_nav_prefetch_metadata` | `_ingest_tracklist_prefetch_from_html` | Album/artist/track from desktop JSON |
| `_cover_prefetch_url` | same ingest | Canonical bcbits art URL |
| `_pending_startup_playback_notification` | startup arm in `_maybe_arm_autoplay_notify_suppression_for_url` | One toast after first launch autoplay |
| `_pending_url_playback_notification` | `_arm_pending_url_playback_notification` on non-startup navigations | One toast after URL-load autoplay settles |
| `_playback_notification_previous_url` | `load_url` before `setUrl` | Detect album URL change when playback metadata arrives |
| `_autoplay_notify_target_track` | autoplay arm | Suppress intermediate toasts until intended track (see other doc) |

### Files touched (primary)

- `modules/bandcamp_tralbum_prefetch.py`
- `modules/utils.py`
- `modules/player_window.py` (largest surface: prefetch ingest, cover, notifications, nav handoff)
- `modules/player_widgets.py` (nav widths, notification trigger, loading state clear)
- `modules/playlist.py` (thumb trust check)
- `modules/nano_player.py` (cover delegate paths)
- `docs/DATA_TRALBUM_PREFETCH.md` (this file)

### Changelog-style bullets (for release notes)

- Desktop HTML prefetch now drives canonical cover art and validates cached thumbs by art id.
- Nav album/track buttons populate faster from `data-tralbum` with improved truncation on singles and small layouts.
- Track-change notifications use the same prefetch metadata as nav buttons; URL-load toasts restored after autoplay settles.

### If something breaks next

| Symptom | Likely cause | Where to look |
|---------|----------------|---------------|
| No toast on URL change | Pending flag not armed or suppress never cleared | `_maybe_arm_autoplay_notify_suppression_for_url`, `_pending_url_playback_notification`, poll gate `suppress_autoplay_track_ui` |
| Wrong toast on URL load | Defer too weak or enrich not applied | `should_defer_track_change_notification`, `enrich_notification_poll_result` |
| Double toast on load | Suppression arm order out of sync with `force_hide_overlay` | `docs/track-change-notification-autoplay-suppression.md` |
| Wrong cover / thumb | Stale disk without token | Delete cache file + `.token`, or `_thumbnail_cache_trusted_on_disk` |
| Nav truncates early | Width not forced on prefetch path | `_update_album_button_width(force=True)`, `set_album_track_buttons_loading` |

### Suggested verify pass on new computer

1. Cold start → one notification for resumed/first track.
2. Playlist hop A → B → C: one notification per album when playback starts.
3. In-album next track: notification with correct `NN. Title`.
4. Album with multiple carousel images: correct cover in player + toast.
5. Clear image cache once, reload problem album — should self-heal.

### Agent / chat resume prompt

> Continuing Beni's Bandcamp Player prefetch work. Read `docs/DATA_TRALBUM_PREFETCH.md` (session handoff 2026-06-18). Desktop `data-tralbum` prefetch covers tracklist, nav labels, canonical cover art with disk tokens, and track-change notifications. URL-change toasts use `_pending_url_playback_notification` + `_playback_notification_previous_url`. Do not edit `*(conflicted)*` files.
