# v4.2.0 — Native Playback

## Updating to v4.2.0

In-app updating is temporarily unavailable for this release.

Please download the latest **Setup** from this page and reinstall (or apply the update manually by extracting the **Portable** / **Update** zip to the app root). Your settings, playlists, and library will be preserved.

This is a one-time manual update (new launcher + native playback packaging). Smaller follow-ups can use the in-app updater again.

Sorry for the inconvenience, and thanks for your patience!

## Changelog

This release moves everyday listening to a **native playback engine** (no embedded Bandcamp page player), keeps WebEngine for **sign-in only**, refreshes the UI, and adds a **silky off-process loading spinner** so overlays stay smooth while the app is busy.

### Added

**1. Native Playback:** Albums play without embedding Bandcamp’s page player — faster startup, less RAM, and a smoother desktop feel.

**2. Sign-In Only Browser:** WebEngine opens for Bandcamp login; wishlist, follow, and account state use lightweight HTTP with a secure Windows session file.

**3. Silky Loading Spinner:** Startup, URL loads, shutdown, and Settings theme Applying use a dedicated spinner process so the animation stays smooth while the main UI hitches.

**4. Album Theme from Cover Art:** Because Bandcamp often blocks the old page-palette crawl, Album Theme now builds colors from the cover art itself — with **Dark** and **Light** adaptation options so the chrome still feels on-brand for each release.

**5. Design Refresh:** Softer controls, clearer now-playing rows, refined progress knob, and album-theme chrome that follows your cover.

### Changed

**1. Default path is native playback** — no main-window WebEngine page for everyday listening.

**2. Settings → Advanced** hides legacy webview-only options in native mode (Helper, rate limit, and Safe Mode remain).

**3. Smoother startup / load / shutdown** timing — deferred heavy work and shorter helper waits so the UI feels more continuous.

### Fixed

**1. Login / logout session edge cases** — less “Finishing up” linger; logout clears stale logged-in state more reliably.

**2. Album theme reliability** — cover-art Dark/Light theming stays solid when page palette retrieval is blocked; fewer stuck/flash cases.

**3. Loading overlay hitching / flicker** — especially Settings Applying and dual-spinner flashes.

## Downloading the App

Download the _Setup_, _Portable_, or _Update_ version below.
