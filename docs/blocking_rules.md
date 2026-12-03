# Bandcamp Player — blocking rules and WebEngine policy

This document describes **URL request interception**, **first-party RAM savings**, **login/logout exceptions**, and related **WebEngine settings** used in the Bandcamp Player. It reflects the implementation in `modules/interceptor.py` and the WebView setup in `modules/player_window.py`.

For older high-level notes, see also [`RESOURCE_BLOCKING.md`](RESOURCE_BLOCKING.md); **this file is the accurate policy reference** for current behavior.

---

## Goals

1. **Reduce RAM and CPU** by not loading telemetry, ads, payment SDKs, and unnecessary third-party assets on album/track pages.
2. **Keep login working** (wishlist, follow, avatar): allow **reCAPTCHA**, **Sentry**, **GTM/GA**, **googleapis/gstatic** as needed on **`bandcamp.com/login`** and **`/logout`**, while **Stripe** stays blocked (purchases are out of app).
3. **Optional first-party RAM savings** on album pages: block non-essential first-party fonts, prefetch, favicon/ping, and **static CDN image URLs** — without breaking Bandcamp’s player scripts, metadata (`tralbum` blob), or playback.
4. **Optional sales-feed block**: reduce long-session churn from Bandcamp’s live sales polling.

---

## Where it lives

| Piece | Location |
|--------|-----------|
| Interceptor class | `modules/interceptor.py` — `BandcampResourceInterceptor` |
| Granular flags + safe preset | `modules/interceptor.py` — `PLAYER_ONLY_FP_*`, `PLAYER_ONLY_FP_BANDCAMP_SAFE` |
| Install on profile | `modules/player_window.py` — `setup_webengine_storage()` — `profile.setUrlRequestInterceptor(interceptor)` |
| Python reference | `self._bandcamp_resource_interceptor = interceptor` (avoids GC edge cases with Qt ownership) |
| Settings UI | `modules/dialogs.py` — Settings → Advanced |

### Settings keys

| Key | UI | Notes |
|-----|-----|--------|
| `interceptor_fp_disable_auto_load_images` | Hidden (granular) | Sets `AutoLoadImages=False` in WebEngine. **Must stay off** for Bandcamp-safe playback (see findings below). |
| `interceptor_fp_block_image_urls` | Hidden | Blocks first-party URLs that look like static images (e.g. `f1.bcbits.com`, `/img/`, `.jpg` on bcbits). Safe when other image breakers are off. |
| `interceptor_fp_block_image_resource_type` | Hidden | Blocks `ResourceType.Image` for all first-party requests. **Must stay off** for Bandcamp-safe playback. |
| `interceptor_fp_block_fonts` | Hidden | Blocks first-party font URLs and `FontResource` type. Safe. |
| `interceptor_fp_block_prefetch` | Hidden | Blocks `ResourceType.Prefetch`. Safe. |
| `interceptor_fp_block_favicon_ping` | Hidden | Blocks `Favicon` and `Ping` resource types. Safe. |
| `interceptor_player_only_test` | Synced legacy master | Deprecated mirror: `true` when **any** granular flag is on. Used for logging and older builds. |
| `interceptor_block_sales_feed` | Visible checkbox | Independent of first-party RAM mode. Default **on** for new installs. |

**Visible Advanced checkbox (single control):**  
`Block first-party (fonts, prefetch, favicon, static CDN, etc. in webview) [Restart Required]`

- **Checked** → writes `PLAYER_ONLY_FP_BANDCAMP_SAFE` to all granular keys.
- **Unchecked** → all granular keys `false`.
- Granular checkboxes still exist in code (`_fp_debug_group` in `dialogs.py`) but are hidden and not wired to the UI — kept for future bisection/tuning.

**Defaults for new installs:** `apply_player_only_fp_setting_defaults()` applies the **Bandcamp-safe preset** when granular keys are missing. Legacy `interceptor_player_only_test: true` without granular keys **migrates to the safe preset** (not the old aggressive all-on bundle).

Restart the app after changing these Advanced settings.

---

## Request flow (order of decisions)

`interceptRequest` runs roughly **top to bottom**. The first matching rule wins (allow = `return` without `block`, or block = `info.block(True)`).

1. **Chromium DevTools** — URLs with schemes `devtools://`, `chrome-devtools://`, `chrome://`, `edge://` are **always allowed**. Without this, the embedded inspector UI stays blank (scripts/styles blocked as “third party”).
2. **Main document** (`ResourceTypeMainFrame`) — **always allowed** (never block navigation document).
3. **Login/logout third-party stack (auth context)** — If the request is tied to a **login or logout page** (see below), allow **first-party**; allow a **narrow list** of third parties (Sentry, GTM, GA, reCAPTCHA, googleapis, gstatic, etc.); **Stripe** is still **blocked** on auth pages.
4. **First-party RAM savings** — If any granular interceptor flag is on, block matching first-party resources **except** on auth surfaces (see **auth exemption**). **Never** blocks Script, Stylesheet, XHR, Fetch, or Media (playback and `tralbum` metadata depend on these).
5. **Sales-feed block** — If enabled, block first-party **XHR/fetch/WebSocket** that match **sales-feed heuristics** (not general `/api/tracker` for login).
6. **First-party default** — Any remaining **`*.bandcamp.com` / `bandcamp.com` / `*.bcbits.com` / `bcbits.com`** request: **allow**.
7. **Third-party** — Block telemetry substrings, apply reCAPTCHA policy off-login, block `googleapis.com` (except where auth flow allows), then domain/path heuristics, then **by resource type** (script, image, font, XHR, …).

---

## First-party detection (critical fix)

**First-party** is determined from the **request URL’s host only** (`urllib.parse.urlparse`), not from substrings anywhere in the full URL.

**Why:** Analytics URLs often embed `bandcamp.com` inside **query parameters** (e.g. `dl=https%3A%2F%2Fartist.bandcamp.com%2F...`). Treating that as “first party” skipped the telemetry block list entirely.

**Hosts treated as first party:**

- `bandcamp.com` or any `*.bandcamp.com` (including `m.bandcamp.com`)
- `bcbits.com` or any `*.bcbits.com`

---

## Always-block substrings (third party)

These are blocked **on non-auth album-style traffic** when they appear in the request URL (lowercased), before generic third-party rules. Includes (non-exhaustive; see `_ALWAYS_BLOCK_SUBSTRINGS` in code):

- **Telemetry:** `sentry.io`, `ingest.sentry`, `sentry-cdn.com`
- **Payments:** `stripe.com`, `stripe.network`, `stripecdn.com`, `js.stripe`
- **Ads/analytics:** Google Analytics, GTM, DoubleClick, Facebook, Taboola, Reddit, TikTok, etc.

**reCAPTCHA hosts** are **not** in this list; they are handled by dedicated rules (allowed only from login/logout context or nested reCAPTCHA chain off-login).

---

## Login and logout (`bandcamp.com`)

### Surfaces

Paths **`/login`**, **`/logout`**, and prefixes **`/login/`**, **`/logout/`** on any `*.bandcamp.com` host count as **auth surfaces** (desktop login in the main web view uses `https://bandcamp.com/login`).

### Two different “auth” checks

1. **`_auth_page_chain_allows(info)`** — Uses **`firstPartyUrl()`** plus **initiator / Referer** (`_auth_context_page_urls`). Used to **allow third parties needed for login** (Sentry CDN, GTM, `google.com/recaptcha/...`, etc.) and first-party auth APIs.

2. **`_player_only_auth_surface_exempt(info)`** — Used **only** to skip **first-party RAM blocking** on auth pages.  
   - **Primary signal:** **`firstPartyUrl()`** must be login/logout (the actual **document**).  
   - **Why:** Initiator/Referer alone can still say “login” on **album** subresources (stale referrers), which would **disable** blocking on album pages.  
   - **Fallback:** If `firstPartyUrl` is empty, initiator/referer matching login/logout is used (edge cases).

### What is allowed on login/logout (third party)

When auth context applies, third-party URLs matching **`_login_logout_third_party_allowed`** are allowed (Sentry, GTM, GA, `recaptcha.net`, `googleapis.com`, `google.com/.../recaptcha...`, broad **`gstatic.com`** for Google static assets, etc.). **Stripe** URLs are explicitly **blocked** even on auth pages.

### reCAPTCHA off album pages

For **non-login** pages, reCAPTCHA-related URLs are only allowed if **`_recaptcha_chain_allows`** — using **`firstPartyUrl`** and initiator so empty initiator does not break captcha when the document is still login.

---

## First-party RAM savings (Bandcamp-safe preset)

### Intent

Extra RAM savings by blocking **non-essential** first-party subresources on album/track pages while keeping Bandcamp’s mobile player, `tralbum` metadata, and audio streams working. Cover art in the **Qt UI** is unaffected (loaded outside the webview).

The player webview uses Bandcamp’s **mobile** site (`m.bandcamp.com`).

### Bandcamp-safe preset (`PLAYER_ONLY_FP_BANDCAMP_SAFE`)

Tested on current Bandcamp mobile pages (cold `webengine_storage`, 2026):

| Granular key | Safe value | Effect |
|--------------|------------|--------|
| `interceptor_fp_disable_auto_load_images` | **False** | Keeps `AutoLoadImages` on so in-page image loads needed by Bandcamp scripts are not suppressed. |
| `interceptor_fp_block_image_urls` | **True** | Blocks **static CDN image URLs** (`fN.bcbits.com`, `img.bcbits.com`, `/img/`, common image extensions on bandcamp/bcbits, art/thumbnail paths). Does **not** disable in-page image loading. Audio/stream URLs are never matched. |
| `interceptor_fp_block_image_resource_type` | **False** | Do not block all `ResourceType.Image` first-party requests — breaks metadata/playback on cold cache. |
| `interceptor_fp_block_fonts` | **True** | Block first-party `.woff`/`.woff2`/… URLs and `FontResource` type. |
| `interceptor_fp_block_prefetch` | **True** | Block `ResourceType.Prefetch`. |
| `interceptor_fp_block_favicon_ping` | **True** | Block `Favicon` and `Ping`. |

**Always allowed in first-party RAM mode (never blocked):** Script, Stylesheet, XHR, Fetch, Media — required for player logic, `tralbum` blob, and streams.

### What the visible checkbox actually blocks

With the checkbox **on** (safe preset):

- **Fonts** (URL heuristics + `FontResource`)
- **Prefetch**
- **Favicon** and **ping** beacons
- **Static image CDN URLs** on bcbits/bandcamp (network-level block by URL shape)

With the checkbox **on**, the app does **not**:

- Turn off `AutoLoadImages` (in-page images still load)
- Block all first-party `ResourceType.Image` requests

Album cover art in the player chrome still comes from Qt-side loading, not the blocked CDN URLs in the webview.

### Auth exemption

First-party RAM blocks are **skipped** when **`_player_only_auth_surface_exempt(info)`** is true (document URL is login/logout, not stale referer-only).

### `AutoLoadImages` (only when `interceptor_fp_disable_auto_load_images` is on)

This granular flag is **off** in the safe preset. If enabled manually (hidden debug toggles / `settings.json`):

- **`AutoLoadImages`** is **`False`** on album/track URLs.
- **`AutoLoadImages`** is **`True`** only when the main frame URL is an **auth surface** (`is_bandcamp_auth_page_url()`).

Sync hooks: `loadStarted`, `urlChanged`, `loadFinished` / `on_page_loaded`, and initial setup after web view creation (reload of the same URL does not emit `urlChanged`).

### Legacy aggressive mode (do not use)

Before granular flags, `interceptor_player_only_test: true` enabled **all** first-party blocks including `AutoLoadImages=False` and `ResourceType.Image` blocking. That bundle reliably broke cold-cache album loads:

- `tralbum_blob: False`, 0 tracks, autoplay retry loops
- JavaScript errors such as `SyntaxError: Unexpected token 'if'` on album URLs
- Warm cache could mask the failure until `webengine_storage` was deleted

**Migration:** Existing settings with only the legacy master key migrate to **Bandcamp-safe**, not aggressive all-on. Code still supports the old aggressive bundle if every granular flag is set manually in `settings.json`.

### UX: broken image placeholders

When **any** first-party interceptor block is active, a script can **`display:none`** broken `<img>` elements on error (`HIDE_BROKEN_IMG_PLACEHOLDERS_SCRIPT` in `player_window.py`) so blocked CDN images do not show Chromium’s broken-image icon.

---

## 2026 cold-cache findings (bisection summary)

Reliable repro: delete **`webengine_storage`**, change **one** setting, **restart**, load an album URL.

| Setting | Verdict |
|---------|---------|
| `interceptor_fp_disable_auto_load_images` | **Breaks** playback/metadata on cold cache — keep **off**. |
| `interceptor_fp_block_image_resource_type` | **Breaks** playback/metadata on cold cache — keep **off**. |
| `interceptor_fp_block_image_urls` | **Safe** (with the two image breakers above off). |
| `interceptor_fp_block_fonts` | **Safe**. |
| `interceptor_fp_block_prefetch` | **Safe**. |
| `interceptor_fp_block_favicon_ping` | **Safe**. |
| `interceptor_block_sales_feed` | **Safe** alone (independent toggle). |

**Good run log signature** (startup):

```
fp_auto_load_images_off=False fp_img_urls=True fp_img_type=False fp_fonts=True fp_prefetch=True fp_favicon_ping=True
```

**Good load signature:** `tralbum_blob: True`, expected track count, playback works.

**Failure signature:** `tralbum_blob: False`, 0 tracks, repeated autoplay attempts. Disabling first-party RAM blocking (or only the two image breakers) + restart fixes on cold cache.

---

## Sales feed (`interceptor_block_sales_feed`)

When enabled, **first-party** requests that look like **recent/live sales feed** polling (XHR/fetch/WebSocket + URL heuristics like `salesfeed`, `/api/sales`, etc.) are **blocked** to reduce long-session memory growth. This is independent of the generic third-party list and independent of first-party RAM savings.

**Default:** **On** for new installs / missing settings key (existing `settings.json` values are unchanged). Toggle off only if you need the live “recent purchases” widget and accept extra long-session churn.

---

## Qt 6 `ResourceType` names

Qt 6 exposes enum members like **`ResourceTypeMainFrame`**, not **`MainFrame`**. The interceptor resolves both naming styles at import time so PyQt6 does not raise **`AttributeError`** on album loads.

---

## Developer Tools

Inspector UI loads from **`devtools://`** / **`chrome-devtools://`** / **`chrome://`**. Those requests must be **allowed** before third-party blocking, or DevTools appears **empty/black**.

---

## Debugging

- Interceptor install logs resolved flags at **INFO** (see good run signature above).
- Interceptor decisions log at **`DEBUG`** (e.g. `interceptor block (telemetry/payment): ...`).  
- Sales-feed blocks can log at **`INFO`** for a limited number of unique URLs.
- Check `Logs/error_log.txt` for page JS errors when bisecting blocking issues.

### Safe bisection workflow

1. Quit the app.
2. Delete or rename the **`webengine_storage`** directory (cold WebEngine profile cache).
3. Change **one** Advanced blocking setting (or edit one `interceptor_fp_*` key in `settings.json`).
4. Restart fully (blocking flags require restart).
5. Load a known album URL; confirm `tralbum_blob`, track count, and playback.

To tune hidden granular flags: set keys directly in `settings.json` or temporarily re-enable `_fp_debug_group` in `dialogs.py`.

---

## Summary table

| Area | Album / track (default) | Login / logout |
|------|-------------------------|----------------|
| Third-party telemetry (Sentry, GTM, …) | Blocked | Allowed (narrow list) |
| Stripe | Blocked | Blocked |
| reCAPTCHA | Blocked unless chain allows | Allowed via auth + gating |
| First-party Bandcamp API / scripts / XHR | Allowed | Allowed |
| First-party RAM (safe preset on) | Fonts, prefetch, favicon/ping, static CDN image **URLs** blocked; Script/Stylesheet/XHR/Fetch/Media allowed | Exempt (document URL) |
| In-page images (`AutoLoadImages`) | **On** (safe preset) | On |
| `interceptor_block_sales_feed` | Sales-feed XHR/fetch/WS blocked if enabled | Same (not auth-exempt) |

---

## Changing behavior safely

- **Add a third-party host for all pages:** edit `_ALWAYS_BLOCK_SUBSTRINGS` or the post–first-party block logic (careful not to reopen ads).
- **Add a host only for login:** extend **`_login_logout_third_party_allowed`** and keep Stripe blocked.
- **Tune sales feed:** adjust **`_is_sales_feed_request`** heuristics (mobile vs desktop URLs differ).
- **Tune first-party image URL heuristics:** edit **`_player_only_first_party_url_should_block_image`** in `interceptor.py` (test with cold `webengine_storage`).
- **Change safe preset defaults:** edit **`PLAYER_ONLY_FP_BANDCAMP_SAFE`** and the Advanced checkbox save path in `dialogs.py`.

Restart the app after changing Advanced settings that affect the interceptor or `AutoLoadImages`.
