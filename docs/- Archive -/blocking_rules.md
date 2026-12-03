# Bandcamp Player — blocking rules and WebEngine policy

This document describes the **URL request interception**, **first-party “player only” RAM mode**, **login/logout exceptions**, and related **WebEngine settings** used in the Bandcamp Player. It reflects the implementation in `modules/interceptor.py` and the WebView setup in `modules/player_window.py` (session work: memory-first blocking, auth, DevTools, and `AutoLoadImages` sync).

For older high-level notes, see also [`RESOURCE_BLOCKING.md`](RESOURCE_BLOCKING.md); **this file is the accurate policy reference** for current behavior.

---

## Goals

1. **Reduce RAM and CPU** by not loading telemetry, ads, payment SDKs, and unnecessary third-party assets on album/track pages.
2. **Keep login working** (wishlist, follow, avatar): allow **reCAPTCHA**, **Sentry**, **GTM/GA**, **googleapis/gstatic** as needed on **`bandcamp.com/login`** and **`/logout`**, while **Stripe** stays blocked (purchases are out of app).
3. **Optional aggressive first-party stripping** (“player only” test): block many **first-party** images/fonts on **album pages**, but **not** on login/logout so captcha and auth UI can load.
4. **Optional sales-feed block**: reduce long-session churn from Bandcamp’s live sales polling.

---

## Where it lives

| Piece | Location |
|--------|-----------|
| Interceptor class | `modules/interceptor.py` — `BandcampResourceInterceptor` |
| Install on profile | `modules/player_window.py` — `setup_webengine_storage()` — `profile.setUrlRequestInterceptor(interceptor)` |
| Python reference | `self._bandcamp_resource_interceptor = interceptor` (avoids GC edge cases with Qt ownership) |
| Settings keys | `interceptor_player_only_test`, `interceptor_block_sales_feed` (Settings → Advanced; restart required for full effect) |

The main player uses a **named persistent profile** (`BandcampPlayerProfile`). Login uses the **same** profile as the main web view (single profile; cookies/session shared).

---

## Request flow (order of decisions)

`interceptRequest` runs roughly **top to bottom**. The first matching rule wins (allow = `return` without `block`, or block = `info.block(True)`).

1. **Chromium DevTools** — URLs with schemes `devtools://`, `chrome-devtools://`, `chrome://`, `edge://` are **always allowed**. Without this, the embedded inspector UI stays blank (scripts/styles blocked as “third party”).
2. **Main document** (`ResourceTypeMainFrame`) — **always allowed** (never block navigation document).
3. **Login/logout third-party stack (auth context)** — If the request is tied to a **login or logout page** (see below), allow **first-party**; allow a **narrow list** of third parties (Sentry, GTM, GA, reCAPTCHA, googleapis, gstatic, etc.); **Stripe** is still **blocked** on auth pages.
4. **Player-only first-party stripping** — If enabled, block many first-party images/fonts/prefetch/favicon/ping **except** on auth surfaces (see **player-only exemption**).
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

2. **`_player_only_auth_surface_exempt(info)`** — Used **only** to skip **player-only image/font blocking** on auth pages.  
   - **Primary signal:** **`firstPartyUrl()`** must be login/logout (the actual **document**).  
   - **Why:** Initiator/Referer alone can still say “login” on **album** subresources (stale referrers), which would **disable** image blocking on album pages.  
   - **Fallback:** If `firstPartyUrl` is empty, initiator/referer matching login/logout is used (edge cases).

### What is allowed on login/logout (third party)

When auth context applies, third-party URLs matching **`_login_logout_third_party_allowed`** are allowed (Sentry, GTM, GA, `recaptcha.net`, `googleapis.com`, `google.com/.../recaptcha...`, broad **`gstatic.com`** for Google static assets, etc.). **Stripe** URLs are explicitly **blocked** even on auth pages.

### reCAPTCHA off album pages

For **non-login** pages, reCAPTCHA-related URLs are only allowed if **`_recaptcha_chain_allows`** — using **`firstPartyUrl`** and initiator so empty initiator does not break captcha when the document is still login.

---

## “Player only” mode (`interceptor_player_only_test`)

**Intent:** Extra RAM savings by blocking many **first-party** resources that are not needed for audio playback: images (including heuristic URL shapes), fonts, prefetch, favicon, ping — plus matching **resource types** where Chromium mis-tags requests.

**WebEngine:** When this setting is on, **`AutoLoadImages`** is normally **`False`** so Blink does not auto-load images.

**Login/logout exception:**

- **`AutoLoadImages`** is turned **`True`** only when the main frame URL is an **auth surface** (`is_bandcamp_auth_page_url()` in `interceptor.py`, used from `player_window.py`).
- It is turned **`False`** again on album/track URLs.

**Sync points for `AutoLoadImages`** (reload of the **same** URL does **not** emit `urlChanged`, so multiple hooks are required):

1. **`loadStarted`** — **Earliest**; ensures images are not allowed before subresources load (fixes reload-after-login).
2. **`urlChanged`** — When the path/host changes.
3. **`loadFinished` / `on_page_loaded`** — Backup after navigation completes.
4. **Initial** call after web view setup.

**Interceptor:** First-party player-only blocks are **skipped** when **`_player_only_auth_surface_exempt(info)`** is true (document is login/logout, not stale referer-only).

**UX:** With player-only on, a script can **`display:none`** broken `<img>` elements on error (`HIDE_BROKEN_IMG_PLACEHOLDERS_SCRIPT` in `player_window.py`) so blocked images do not show Chromium’s broken-image icon (only when player-only is enabled).

---

## Sales feed (`interceptor_block_sales_feed`)

When enabled, **first-party** requests that look like **recent/live sales feed** polling (XHR/fetch/WebSocket + URL heuristics like `salesfeed`, `/api/sales`, etc.) are **blocked** to reduce long-session memory growth. This is independent of the generic third-party list.

**Default:** **On** for new installs / missing settings key (existing `settings.json` values are unchanged). Toggle off only if you need the live “recent purchases” widget and accept extra long-session churn.

---

## Qt 6 `ResourceType` names

Qt 6 exposes enum members like **`ResourceTypeMainFrame`**, not **`MainFrame`**. The interceptor resolves both naming styles at import time so PyQt6 does not raise **`AttributeError`** on album loads.

---

## Developer Tools

Inspector UI loads from **`devtools://`** / **`chrome-devtools://`** / **`chrome://`**. Those requests must be **allowed** before third-party blocking, or DevTools appears **empty/black**.

---

## Debugging

- Interceptor decisions log at **`DEBUG`** (e.g. `interceptor block (telemetry/payment): ...`).  
- Sales-feed blocks can log at **`INFO`** for a limited number of unique URLs.

---

## Summary table

| Area | Album / track (default) | Login / logout |
|------|-------------------------|----------------|
| Third-party telemetry (Sentry, GTM, …) | Blocked | Allowed (narrow list) |
| Stripe | Blocked | Blocked |
| reCAPTCHA | Blocked unless chain allows | Allowed via auth + gating |
| First-party Bandcamp API | Allowed | Allowed |
| Player-only images/fonts | Blocked (if enabled) | Exempt (document URL) |
| `AutoLoadImages` (player-only on) | Off | On for auth URL only |

---

## Changing behavior safely

- **Add a third-party host for all pages:** edit `_ALWAYS_BLOCK_SUBSTRINGS` or the post–first-party block logic (careful not to reopen ads).
- **Add a host only for login:** extend **`_login_logout_third_party_allowed`** and keep Stripe blocked.
- **Tune sales feed:** adjust **`_is_sales_feed_request`** heuristics (mobile vs desktop URLs differ).

Restart the app after changing Advanced settings that affect the interceptor or `AutoLoadImages` defaults.
