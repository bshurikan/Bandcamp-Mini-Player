# Import Collection (fan profile)

This document describes how **Import Collection** works in the Bandcamp Player, what was implemented to pull as many album/track URLs as possible, why reaching **100% of every tab row** is usually not achievable from the outside, and ideas for the future.

## What the feature does

1. **Prompt** for a public Bandcamp fan profile URL (`https://bandcamp.com/<username>`).
2. **Ask** whether to read the **Collection** or **Wishlist** tab.
3. **Fetch** the tab HTML once (urllib) and read embedded **`pagedata`** JSON (Bandcamp’s own bootstrap payload).
4. **Continue** pagination via Bandcamp’s JSON API:
   - `POST https://bandcamp.com/api/fancollection/1/collection_items`
   - `POST https://bandcamp.com/api/fancollection/1/wishlist_items`
5. **Normalize** each row to a canonical **`https://…bandcamp.com/album/…`** or **`/track/…`** URL where possible, dedupe, and optionally merge **`redownload_urls`** hints from the API when present.
6. **Offer** a dialog: import all or first *N*, then **Add** or **Replace** on the in-app album list, with undo-friendly bulk apply and a progress dialog while URLs resolve.

The **“reported in tab”** number shown in the UI is a **hint** derived from the same `pagedata` the site uses: `item_count`, header-style counts (`collection_count` / `wishlist_count`), and the size of the embedded **`item_cache`** slice—see `_fan_pagedata_total_hint` in `modules/playlist.py`. It is the best single upper-bound we have without executing Bandcamp’s full private client.

## Why found URLs are often fewer than the reported tab size

Through repeated testing, gaps almost always fall into one or more of these buckets:

1. **Not a release row**  
   The tab lists **merch**, **bundles**, **gifts**, **pre-orders without a public page**, **subscriber-only** content, and other entries that are not a normal album/track storefront URL.

2. **No extractable link in the payload**  
   Some API rows include metadata but **no field we can map** to a public `/album/` or `/track/` URL (or only non-web listen URLs). The importer logs `no_url` counts in debug builds and samples JSON keys for diagnosis.

3. **Privacy and visibility**  
   **Private wishlists** and other visibility rules mean the HTML/API path may return **nothing or partial data** unless the session matches what Bandcamp expects. The app does not run a full logged-in browser scrape of every row.

4. **`redownload_urls` and session cookies**  
   Bandcamp sometimes attaches **`redownload_urls`** maps that help resolve purchase rows to playable pages. We experimented with **exporting WebEngine cookies** into urllib for those requests. In practice the export was often **empty or unreliable** on some setups, added **multi-second delay**, and did not fix private-tab behavior—so that path is **disabled by default** (`_FAN_IMPORT_ATTACH_WEBENGINE_COOKIES = False` in `modules/playlist.py`).

5. **Duplicates and normalization**  
   The same logical release may appear more than once across tokens; we **dedupe** by normalized URL, which lowers the unique URL count versus raw row counts.

6. **Hint vs reality**  
   Bandcamp’s **`item_count`** and related fields do not always match the number of rows that expose a **scrape-friendly** album/track link. The hint is still useful to explain “we got 138 extractable links; the tab reports ~228 rows.”

7. **Vanity / custom domains**  
   Some labels use non-``bandcamp.com`` hosts (e.g. ``halleylabs.com/album/...``) that **HTTP redirect** to ``*.bandcamp.com``. Fan import uses a **two-phase** approach so redirect lookups do not run during the JSON API walk (that pattern was tripping **HTTP 429** rate limits and could make the API fail, leaving you with only the small first-screen cache). Rows are walked in **tab order** (``index`` field within each API page, plus embedded cache sorted the same way). The importer builds an ordered stream of direct ``*.bandcamp.com`` URLs and **interleaved** “resolve later” slots for custom domains, then resolves vanity links **off the UI thread** (``QThread`` + local event loop): one HTTP at a time with pacing between real network calls (delay skipped when the same vanity URL was already resolved in this import), using the same **User-Agent** as the fan API helper, with per-link progress updates on the UI thread. That keeps **playlist order aligned with the website** while avoiding a burst of HTTP during pagination and keeping the app responsive during a long vanity pass. Users can check **Skip custom-domain links** on the Collection/Wishlist choice dialog for a faster import at the cost of fewer URLs. Paste / single-URL flows still resolve redirects immediately via ``resolve_http_url_redirects_to_bandcamp`` (same helper as ``resolve_url_redirects``).

## What we tried toward “100%”

| Approach | Outcome |
|----------|---------|
| Parse **`pagedata`** + paginated **`fancollection`** API | Reliable for **public** profiles; best source of structured rows. |
| Multiple URL extractors per row (`item_url`, `featured_track`, `merch_snapshot`, `redownload_url`, regex over blobs, etc.) | Recovered many rows that a single-field parser missed; diminishing returns afterward. |
| **`redownload_urls`** merge from `collection_data` / batch responses | Helps when maps are present; often **empty** without a matching session cookie on urllib. |
| **WebEngine → urllib Cookie header** | Intended to populate `redownload_urls` and private views; **flaky export** (`cookie_header_bytes=0` in logs) and **latency**; **off by default**. |
| HTML-only fallback | First-screen links only; not a full infinite scroll of the tab. |

## Limitations (current)

- **Not every row becomes a playlist URL**—by design we only add **album/track** pages the player can load.
- **Private** or **empty** tabs may yield **zero** URLs even when the site shows items in a logged-in browser.
- **100% row parity** with Bandcamp’s internal tab grid is **not a goal we can promise** without re-implementing their app or using unsupported internals.
- Fan **API pagination** still runs on the UI thread; **vanity HTTP** runs in a **worker thread** during import. Applying resolved URLs to the playlist remains on the UI thread. A **busy** dialog covers bulk add/replace while URLs resolve.

## Possible future work

1. **Optional authenticated import** only when a **reliable** cookie bridge exists (or official API), with clear UX when cookies are missing.
2. **Row-level diagnostics export** (CSV/JSON) for power users: `item_type`, keys present, skip reason—without spamming normal users.
3. **Background worker** for URL resolution + thumbnail prefetch so the main window stays interactive.
4. **Incremental merge** if Bandcamp’s API shape changes again (they occasionally adjust `pagedata` / field names).

## Code map

| Area | File / symbol |
|------|----------------|
| Fan URL normalize, API walk, HTML fetch | `modules/playlist.py` — `_fan_*`, `fetch_bandcamp_fan_tab_urls`, `import_bandcamp_collection`; vanity hosts queued then `_fan_resolve_vanity_queue_phase` → `modules.utils.resolve_http_url_redirects_to_bandcamp` |
| Tab total hint | `_fan_pagedata_total_hint`, `_fan_pagedata_cache_len` |
| Themed dialogs (URL input, tab choice, fetch progress, “found *n* of *m*”, add/replace) | `modules/dialog_theme.py` |
| Bulk playlist apply + busy dialog | `PlaylistSidebar._with_bulk_import_progress` (``ThemedBulkImportProgressDialog`` — **frameless** themed ``QDialog`` + inner ``QFrame``; title + status text only; work stays on UI thread), `_process_import_urls_as_single_undo_step` |

## Related

- `docs/RESOURCE_BLOCKING.md` — network / WebEngine policy context for the main window.
- Archived fan/login notes under `docs/- Archive -/` may contain older experiments superseded by this flow.
