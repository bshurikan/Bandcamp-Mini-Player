# Bandcamp artist `/music` catalog scraping

This note describes how **Beni's Bandcamp Player** builds a complete list of same-host album and track URLs from an artist’s Bandcamp **music hub** page (`https://<artist>.bandcamp.com/music`), for example [LukHash — Music](https://lukhash.bandcamp.com/music). That flow is what powers **Load Artist Discography** and URL expansion when pasting a `/music` link.

## Goal

Given a normal HTTP fetch of the `/music` HTML (no headless browser), return **every** release URL the page advertises for that subdomain: paths under `/album/` and `/track/`, restricted to the artist’s host so “you may also like” and other off-site links do not pollute the list.

## Why a naive approach misses titles

1. **Lazy hub JSON** — Bandcamp embeds catalog rows as JSON in `data-client-items` attributes (hub / music-grid pattern). The `#music-grid` div often contains only a **first slice** of items (on the order of ~24). Other releases can still appear elsewhere in the same document: additional `data-client-items` blobs, list markup, or plain `<a href="/album/...">` / `<a href="/track/...">` links.

2. **Broken attribute parsing** — A common mistake is to extract the attribute with a regex such as `data-client-items=["']([^"']+)["']`. That **fails** for the usual HTML shape:

   `data-client-items='[{"type":"album","page_url":"https://..."}, ...]'`

   Here the attribute is delimited with **single quotes**, but the JSON contains **raw double quotes**. The pattern `[^"']+` stops at the first `"`, so the captured string is not valid JSON and most rows are never seen.

3. **Wrong joined URLs** — Concatenating a base URL that ends with `/music` to a relative `href` like `/track/foo` without proper resolution can produce invalid paths such as `…/music/track/foo` instead of `…/track/foo`. The implementation uses URL resolution and a small canonicalization step so catalog links match real Bandcamp URLs.

## Strategy (three sources, one merged list)

Implementation lives mainly in `modules/utils.py`. The public entry point is:

- **`fetch_bandcamp_music_catalog_release_urls(music_page_url)`** — Fetches the page, then merges three deduped passes in order:

  1. **`bandcamp_music_page_anchor_release_urls`** — Walks every `href` in the HTML and keeps same-host `/album/` and `/track/` links (similar in spirit to parsing the visible grid with anchors, as in [patrickkfkan/bandcamp-fetch](https://github.com/patrickkfkan/bandcamp-fetch) `DiscographyParser`).

  2. **`bandcamp_music_embedded_data_client_items_release_urls`** — Finds **all** hub-shaped `data-client-items` JSON blobs, parses them, and collects `page_url` / `pageUrl` for `type` album or track (or missing type). Falls back to targeted patterns (`#music-grid`, `<li data-item-id>…`) when useful.

  3. **`bandcamp_catalog_release_urls_from_html`** — Broader regex/heuristic pass over the HTML to catch odd embeds.

Order is intentional: anchors preserve roughly **document order**; embedded JSON and the regex pass add anything missing; a case-insensitive URL key avoids duplicates.

## Critical detail: reading `data-client-items`

**`_iter_data_client_items_attribute_json_blobs(html)`** scans for `data-client-items=` and then:

- If the value starts with **`'`**, consume characters until the next **unescaped closing `'`** (JSON may contain `"` freely).

- If the value starts with **`"`**, consume until the next raw **`"`** — Bandcamp typically encodes JSON’s inner quotes as **`&quot;`**, so the first raw `"` after the opening quote is the attribute terminator.

Each yielded substring is passed to **`_hub_data_client_items_blob_to_release_urls`**, which `html.unescape`s, `json.loads`, normalizes optional wrapper objects to a list, and requires that **some** early dict entries expose `page_url` or `pageUrl` (not only the first row), then emits canonical album/track URLs for the requested host.

## URL canonicalization and host filter

Related helpers in the same module include:

- **`canonicalize_bandcamp_release_url_from_catalog_html`** — Fixes mistaken `/music/album/` and `/music/track/` prefixes when the catalog or base URL interacted badly with relative links.

- **`_bandcamp_resolve_href_to_release_url`** — Uses proper URL joining (`urllib.parse.urljoin`) instead of string concatenation.

- **`restrict_host` / same-host checks** — Ensure only `https://<that-artist>.bandcamp.com/...` releases are kept.

## Where it is used in the app

- **`modules/playlist.py`** — `fetch_artist_discography` calls `fetch_bandcamp_music_catalog_release_urls` on the normalized `/music` URL (with sensible fallbacks documented in code).

- Paste / drop / “add URL” flows that expand a `/music` page into many releases also rely on the same utilities so behavior matches **Load Artist Discography**.

## Prior art and limitations

- **[yt-dlp `BandcampUserIE`](https://github.com/yt-dlp/yt-dlp/blob/master/yt_dlp/extractor/bandcamp.py)** — Uses `data-client-items` and related markup; community issues (e.g. [missing entries on some layouts](https://github.com/yt-dlp/yt-dlp/issues/13707)) show that Bandcamp keeps evolving.

- **[bandcamp-fetch](https://github.com/patrickkfkan/bandcamp-fetch)** — Combines embedded JSON with link scraping; our three-way merge follows the same idea.

If a future Bandcamp layout puts **part of the grid only in the live DOM** after extra JavaScript or XHR (nothing in the first HTML response), a plain `urllib` fetch will never see those rows. Mitigations would be: load `/music` in **Qt WebEngine**, wait for the hub to finish populating, then scrape the DOM; or delegate to **yt-dlp** for that URL class.

## Verification example

For [https://lukhash.bandcamp.com/music](https://lukhash.bandcamp.com/music), the visible grid is **11 × 4 = 44** tiles. After fixing `data-client-items` extraction and merging anchors with all hub blobs, `fetch_bandcamp_music_catalog_release_urls` returns **44** same-host release URLs for that page.
