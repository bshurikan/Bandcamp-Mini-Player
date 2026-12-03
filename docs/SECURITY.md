# Security

This document describes the security measures in Bandcamp Player and optional improvements.

---

## Overview

The app is designed to be **Bandcamp-only**: user-facing content is limited to Bandcamp (and bcbits for streaming). Login is handled by Bandcamp in a dedicated webview; the rest of the UI is controlled by Qt. The following controls enforce that only allowed URLs are loaded and that in-page navigation cannot leave Bandcamp in the main player.

---

## URL and Navigation Controls

### 1. Main player webview — navigation policy

- **`BandcampOnlyWebEnginePage`** (in `modules/player_window.py`) subclasses `QWebEnginePage` and overrides **`acceptNavigationRequest`**.
- **Sub-frames:** All requests are allowed (Bandcamp pages work normally).
- **Main frame:** Only URLs whose host is Bandcamp or bcbits are allowed. Any other main-frame navigation (e.g. user clicks an external link on a Bandcamp page) is **rejected** and the URL is **opened in the system default browser** instead, so the in-app webview never leaves Bandcamp/bcbits.

Allowed main-frame URLs are those for which **`_is_allowed_main_frame_url(url)`** returns true: the URL string must contain `bandcamp.com` or `bcbits.com`.

### 2. `load_url()` — single gate for programmatic loads

- All programmatic loads (playlist click, startup, paste, drop, reload, etc.) go through **`load_url()`**.
- Before loading:
  1. If the URL does **not** already contain `bandcamp.com`, it is passed through **`resolve_url_redirects()`** so that **pseudo-links** (e.g. `https://music.rozen.audio/album/...`) that redirect to Bandcamp are resolved to the final Bandcamp URL.
  2. The URL to load (original or resolved) is checked with **`_is_allowed_main_frame_url()`**. If it is not allowed, **`load_url()` returns without loading** (no WebEngine request).
- So only Bandcamp/bcbits URLs (direct or resolved) can be loaded in the main player, and playlist/settings JSON cannot be used to load arbitrary sites.

### 3. User entry points — validation and redirect resolution

- **URL bar / “Load URL”:** Input is resolved with `resolve_url_redirects()` if it doesn’t already contain `bandcamp.com`, then validated; if invalid, a warning is shown and the URL is not added or loaded.
- **Paste:** First URL is resolved then checked for `bandcamp.com`; only then is it added to the playlist and loaded.
- **Drag-and-drop:** Same as paste: resolve then validate; only Bandcamp (or resolved-to-Bandcamp) URLs are added and loaded.
- **Playlist:** Items are loaded via `load_url()`, so the same validation and redirect resolution apply.

### 4. Fan runner URL bar

- The fan runner window (login/follow/wishlist) has a URL bar. Before loading:
  1. The entered URL is optionally prefixed with `https://` if needed.
  2. If it doesn’t contain `bandcamp.com`, **`resolve_url_redirects()`** is called so pseudo-links work.
  3. The (possibly resolved) URL is checked with **`_is_allowed_main_frame_url()`**. If not allowed, a warning dialog is shown and the runner does **not** navigate.
- So the fan runner cannot be used to navigate to arbitrary non-Bandcamp sites.

### 5. Login dialog and confirmation link

- Login is shown in a **separate webview** (fan profile) that loads **`https://bandcamp.com/login`** (or a confirmation link from email).
- The **confirmation link** (pasted by the user) is validated: it must contain `bandcamp.com`; otherwise a warning is shown and the link is not loaded.
- Credentials are never read by the app; they are entered on Bandcamp’s page and stay in the WebEngine profile (cookies/localStorage).

---

## Resource interceptor

- **`BandcampResourceInterceptor`** (`modules/interceptor.py`) is installed on the main WebEngine profile.
- It **allows**:
  - Main-frame (document) requests (navigation is already constrained by `BandcampOnlyWebEnginePage`).
  - All resources from **bandcamp.com** and **bcbits.com** (player, audio, cover art, etc.).
- It **blocks**:
  - Third-party scripts, iframes, images, stylesheets, XHR/fetch, media, fonts, and other subresources from other domains.
  - Known analytics, ads, and tracking domains and path patterns (e.g. Google Analytics, Facebook, Twitter, common ad/tracking URLs).
- This reduces exposure to third-party scripts and limits the impact of any compromised or malicious third-party content on Bandcamp pages.

---

## Login and credentials

- **Bandcamp session** is stored in a **separate persistent profile** (`fan_profile` directory). The main player profile is not used for logged-in session.
- Login is only to **bandcamp.com** (validated as above). The app does not handle passwords; it only hosts the webview where Bandcamp’s login page runs.
- Session security is the same as using Bandcamp in a normal browser; the app does not add extra exposure beyond that.

---

## Storage and data

- **WebEngine storage** (cookies, cache, localStorage, etc.) is under the app’s directory (`webengine_storage`, `fan_profile`). The app does not read arbitrary local files or expose the host filesystem to the page.
- **Playlist and settings** (e.g. `settings.json`, playlist JSON) are stored locally. If these files are edited by an attacker to include non-Bandcamp URLs, **`load_url()`** will still refuse to load them (validation and redirect resolution only allow Bandcamp/bcbits).

---

## Optional play-limit bypass

- The **“bypass Bandcamp play limit”** feature is gated by a setting (`bypass_bandcamp_play_limit` in `settings.json`) and is **off by default**.
- When enabled, a script is injected into Bandcamp pages to alter playback limits. It is only intended for testing or purchased content; keeping it off by default limits risk.

---

## Further security to consider (noted for later)

The following are **not implemented**; they are noted here so you can refer back when you want to revisit security hardening.

1. **Certificate / TLS errors**  
   The app does not currently override certificate error handling. If you want to harden against MITM or invalid certs, you could override the relevant `QWebEnginePage` certificate-error API and reject (or warn and let the user decide) instead of accepting invalid certificates.

2. **Content Security Policy (CSP)**  
   Bandcamp’s own CSP applies in the webview. The app does not inject or relax CSP. If Bandcamp changes their headers, no extra CSP is enforced by the app.

3. **Dependencies and supply chain**  
   PyQt6, Qt WebEngine, and other dependencies can have vulnerabilities. For distribution:
   - Pin dependency versions and, if possible, use hashes (e.g. `pip` with hashes or a lockfile).
   - Periodically check for security advisories and updates for Qt and Python packages.

4. **Redirect resolution**  
   `resolve_url_redirects()` follows HTTP redirects to determine the final URL. It only accepts final URLs that contain `bandcamp.com`. Very slow or malicious redirect servers could theoretically be used for a limited DoS (blocking the GUI during the request); the existing timeout (e.g. 5 seconds) limits this. Optional: run resolution on a worker thread and show a “Resolving…” state so the UI does not block.

5. **Strict host check (optional)**  
   `_is_allowed_main_frame_url()` uses a simple substring check (`"bandcamp.com"` / `"bcbits.com"` in URL). For stricter validation you could parse the URL and ensure the host is exactly `*.bandcamp.com` or `*.bcbits.com` (and reject e.g. `evil-bandcamp.com`). The current check is pragmatic and sufficient for normal Bandcamp/bcbits URLs.

6. **Fan runner back/forward**  
   The fan runner allows back/forward navigation. Those navigations are not re-validated by the URL bar logic; they stay within whatever the runner has already loaded. Since the URL bar is now restricted to Bandcamp (and resolved pseudo-links), and the runner typically starts at Bandcamp login or a Bandcamp page, risk is low. If desired, you could add a navigation policy on the fan runner page as well to reject main-frame navigations outside Bandcamp/bcbits.

---

## Summary

| Area              | Measure                                                                 |
|-------------------|-------------------------------------------------------------------------|
| Main player load  | `load_url()` validates after optional redirect resolution; only Bandcamp/bcbits. |
| Main player click | `BandcampOnlyWebEnginePage` allows only Bandcamp/bcbits main-frame; others open in system browser. |
| Fan runner URL bar | Resolve redirects, then validate; warn and reject non-Bandcamp.        |
| Paste / drop / URL bar | Resolve then validate; only Bandcamp (or resolved) URLs added/loaded. |
| Login             | Bandcamp-only; confirmation link validated.                             |
| Subresources      | Interceptor allows Bandcamp/bcbits; blocks third-party and tracking.  |
| Storage           | Local app dirs; no arbitrary file access.                              |
