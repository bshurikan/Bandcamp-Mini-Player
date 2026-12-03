# Resource blocking (WebEngine interceptor)

The Bandcamp player uses a **URL request interceptor** on the Qt WebEngine profile to block unnecessary resources when loading Bandcamp pages. This reduces memory use, speeds up loading, and avoids running third-party analytics/tracking code while keeping the player and album experience fully functional.

> **Authoritative policy:** For login exceptions, first-party RAM savings (Bandcamp-safe preset), sales-feed blocking, and 2026 cold-cache findings, see **[`blocking_rules.md`](blocking_rules.md)**. This file is a high-level overview of third-party blocking.

## Overview

- **Implementation:** `modules/interceptor.py` — `BandcampResourceInterceptor` (PyQt6 `QWebEngineUrlRequestInterceptor`).
- **Where it runs:** Installed on both the **main player** WebEngine profile and the **fan account** profile (login/follow state), so Bandcamp is loaded with the same blocking in both contexts.
- **Principle:** Allow only **first-party** resources (Bandcamp + bcbits). Block **all third-party** resources by type, plus an explicit blocklist of known analytics/ads/tracking domains and path patterns.

## First-party vs third-party

- **First-party:** The **request host** is `bandcamp.com`, `*.bandcamp.com`, `bcbits.com`, or `*.bcbits.com` (parsed with `urlparse`, not substring matches in query strings). These are allowed by default on album pages.
- **Third-party:** Everything else. For subresources (scripts, images, XHR, etc.), we block by resource type so that only Bandcamp/bcbits scripts, styles, images, and API calls run or load.

**Optional first-party RAM savings** (Settings → Advanced) can block additional first-party fonts, prefetch, favicon/ping, and static CDN image URLs using the **Bandcamp-safe preset**. It does **not** disable in-page image loading or block Script/XHR/Media. See [`blocking_rules.md`](blocking_rules.md).

This keeps:

- Bandcamp’s own player UI and logic
- Audio streams and cover art from Bandcamp/bcbits
- Layout and assets served from Bandcamp

while blocking:

- Analytics (e.g. Google Analytics, GTM, Hotjar, Clarity, Segment)
- Social widgets and tracking (Facebook, Twitter, LinkedIn, etc.)
- Ads (DoubleClick, Criteo, Outbrain, Taboola, etc.)
- Third-party fonts, CDN scripts/styles, and any non–Bandcamp images

## What gets blocked

### 1. Explicit blocklist (domain/path patterns)

These are blocked regardless of resource type if the URL matches:

- **Analytics/tag managers:** google-analytics.com, googletagmanager.com, googleapis.com, gstatic.com, segment.io/com, mixpanel.com, fullstory.com, hotjar.com, crazyegg.com, clarity.ms, plus path patterns like `analytics`, `tracking`, `gtag`, `ga.js`, `gtm`, `fbevents`, `fbq`, `collect/v1`, etc.
- **Social:** facebook.com, facebook.net, meta.com, twitter.com, twimg.com, reddit, pinterest, tiktok, linkedin (sensor/ads).
- **Ads:** doubleclick.net, googlesyndication.com, scorecardresearch.com, quantserve.com, adservice.google, criteo.com, outbrain.com, taboola.com, adsystem.com, amazon-adsystem.com, bing.com/ads, pagead2, googleadservices.

### 2. All third-party subresources by type

| Resource type   | Action | Reason |
|-----------------|--------|--------|
| **SubFrame**    | Block  | Iframes (embeds, ads, social widgets). |
| **FontResource**| Block  | Use system fonts; saves decode and font cache memory. |
| **Image**       | Block  | Only Bandcamp/bcbits needed for cover art and UI. |
| **Stylesheet**  | Block  | Only Bandcamp/bcbits needed for layout. |
| **Script**      | Block  | Only Bandcamp/bcbits needed for the player. |
| **XHR / Fetch** | Block  | Only Bandcamp/bcbits APIs needed. |
| **Media**       | Block  | Video embeds, etc.; Bandcamp/bcbits audio allowed as first-party. |
| **Ping**        | Block  | Often used for tracking/analytics. |
| **Prefetch**    | Block  | Reduces unnecessary preloads. |
| **Favicon**     | Block  | Not needed for player UI. |
| **WebSocket**   | Block  | Often used for analytics/live tracking. |
| **Worker / SharedWorker / ServiceWorker** | Block | Limits third-party JS heap use. |
| **Object / PluginResource** | Block | Third-party embeds/plugins. |

Additional URL patterns (e.g. `/share`, `/embed`, `social`, `widget`, `facebook.com/plugins`, `twitter.com/intent`) are blocked to catch share/embed endpoints that might not be SubFrames.

## What is always allowed

- **MainFrame** — The top-level document (the Bandcamp page) is never blocked.
- **Any request to bandcamp.com or bcbits.com** — Allowed unless **first-party RAM savings** is enabled (safe preset blocks only non-essential types/URLs; Script, Stylesheet, XHR, Fetch, and Media are never blocked). Third-party rules above still apply to non–Bandcamp hosts.

## Implementation details

- The interceptor runs on **every** resource request; it does not run JavaScript or modify page content.
- Blocking is done by calling `info.block(True)` and returning; allowed requests are left untouched (no call to `block`).
- Optional Qt resource types (e.g. Ping, Prefetch, Favicon, WebSocket, Worker variants, Object, PluginResource) are checked with `getattr(..., None)` so older Qt versions that don’t define them do not raise errors.
- The same class is used for both the main player profile and the fan profile; see `player_window.py` (e.g. `setup_webengine_storage` and fan profile setup) where `BandcampResourceInterceptor()` is set via `profile.setUrlRequestInterceptor(interceptor)`.

## Benefits observed

- **Lower memory use** — Fewer scripts, fonts, and images loaded; less JS heap from third-party workers and analytics.
- **Faster page load** — Fewer network requests and less work on the main thread.
- **No dependency on third-party CDNs** for the player — Only Bandcamp/bcbits are trusted; no CDN allowlist for scripts or styles.

## Relaxing or extending blocking

- **Allow a new first-party host:** Extend `_is_first_party()` in `interceptor.py` (e.g. add another domain substring) so that host is never blocked.
- **Allow a specific third-party resource type:** Comment out or remove the corresponding `resource_type` block for that type (e.g. if Bandcamp ever required a third-party script, you could allow Script from a specific host by not blocking Script when that host is in the URL — currently we block all third-party scripts).
- **Add more blocked domains/patterns:** Append to `_BLOCK_DOMAINS` in `BandcampResourceInterceptor` (substring match on the URL).

If a future Bandcamp change relies on a third-party resource, the minimal fix is to either add that host to the first-party check or add a narrow exception for that URL pattern before the generic “block all third-party X” rule for that resource type.
