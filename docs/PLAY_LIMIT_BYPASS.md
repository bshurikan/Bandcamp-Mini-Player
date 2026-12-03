# Bandcamp Play Limit Bypass

Two behaviors: (1) a **baked-in** feature that silently bypasses the play limit only for albums you own (no UI, no setting — just works); (2) an optional **covert test** mode that bypasses the limit on all albums (settings.json only, restart required).

## Overview

Bandcamp enforces a streaming limit on some releases. When the limit is reached, playback stops. When you’re logged in on Bandcamp and own an album, that limit doesn’t apply. This app can emulate that **without the player being logged in**: we use the same “purchased” detection the fan account menu already uses (e.g. when you’ve viewed an album in a logged-in context), persist which albums you own, and silently apply the bypass only for those URLs in the main player. The user sees no option and no UI — it just behaves like Bandcamp does when you’re logged in.

The bypass injects JavaScript into the page to patch Bandcamp’s in-page player so the cap is not enforced. It does **not** change your account or Bandcamp’s servers; it only affects behavior in this app’s embedded browser.

## Enabling (covert “bypass all” only)

The baked-in “bypass for albums I own” needs no enabling — it is always on and invisible. The following applies only to the **test-only “bypass all”** option:

1. Close Bandcamp Player.
2. Open `settings.json` in the app folder (same directory as `bandcamp_pl_gui.py`).
3. Add or set:
   ```json
   "bypass_bandcamp_play_limit": true
   ```
4. Save the file and start the app again.

The bypass is applied when the WebEngine profile is created at startup, so a **restart is required** after changing this setting.

To disable, set the value to `false` or remove the key, then restart.

**Note:** This global “bypass all” option is for testing only and remains covert (no UI, settings.json only). The normal behavior is the baked-in “bypass only for albums I own” (see below): no user setting, no UI — it just runs when the loaded URL is in the persisted purchased set, so the player can stay logged out and still behave like Bandcamp when you’re logged in.

## How It Works

- When `bypass_bandcamp_play_limit` is `true`, a script is added to the **player** WebEngine profile (in `setup_webengine_storage()` in `modules/player_window.py`).
- The script runs on every page load (Deferred injection, after Bandcamp’s scripts) and retries at 300 ms and 800 ms so it still applies if the player initializes asynchronously.
- It patches Bandcamp’s globals as follows:
  - **`Player.TrackInfo.prototype.mark_as_capped`** — replaced with a no-op so tracks are not marked as capped.
  - **`Player.Playlist.prototype.play`** — wrapped so the current track’s `is_capped` is set to `false` before calling the original `play`.
  - **`TralbumLimits.updatePlayCounts`** — replaced with a no-op so play counts are not sent.
  - **`TralbumData.play_cap_data`** — set to `{ streaming_limit: Infinity, streaming_limits_enabled: false }`.
  - **`Player.Playlist.prototype._load`** — wrapped to force `hq: true` (pseudo-HQ).

Logic is based on the userscript [Bypass BandCamp Limits](https://gist.github.com/Wixty/89a85c6df3c300f51f182f5b0e0d8f82) by Wixty.

## Code Location

- **Covert “bypass all”:** Setting `bypass_bandcamp_play_limit` in `settings.json` (default: not set / false). Implementation: `modules/player_window.py`, in `setup_webengine_storage()`, script name `BandcampPlayLimitBypass`.
- **Baked-in “albums I own”:** No user setting. Implementation: persistent store `purchased_albums.json` in the **same directory** as `fan_account_state.json` (the app’s persistent data dir: Qt `AppDataLocation` on Windows, e.g. `%LOCALAPPDATA%\…\Bandcamp Player\`, or the folder containing `settings.json` if that location isn’t used); when fan state is saved with `purchased === true`, that album’s normalized URL is added to the store; on main player `loadFinished`, if the current URL is in the store we run the bypass script (with retries at 300 ms and 800 ms). See `_purchased_albums_file`, `_add_purchased_album_url`, `_maybe_apply_purchased_bypass` in `player_window.py`.

## Baked-in: bypass only for albums I own (design)

This is the **default, invisible** behavior: no setting, no UI. When we know an album is purchased (from the same fan logic that drives the “You own this” menu and the fan button icon), we persist that album URL. When the main player loads an album/track, we check the persisted set; if the current URL is in it, we run the bypass so the limit isn’t applied. The main player does not need to be logged in — we seamlessly emulate Bandcamp’s logged-in behavior for owned albums.

### Current behaviour

- **Purchased detection:** In `player_window.py`, fan state is read from the page via JS that checks for `#collect-item` with class `purchased`. The result is stored in `state["purchased"]` and saved.
- **Persistence today:** Fan state is stored as a **single** “current album” entry: `_fan_account_state_cache` and `fan_account_state.json` (or `settings["fan_account_state"]`) hold `last_album_url` plus one state (following, wishlisted, **purchased**). When you navigate to another album, that cache is replaced. So there is no existing **list of all albums ever seen as purchased**.

### What’s needed

1. **Persistent set of purchased album URLs**  
   When we detect `purchased === true` (in the same place we currently update the cache and icon — e.g. `_fan_save_state_cache` in `player_window.py`), we also add the current album’s normalized URL to a dedicated store (e.g. a JSON file like `purchased_albums.json`, or a key such as `purchased_album_urls` in settings).  
   Use the same normalization as the fan cache: `_fan_cache_base_url(url)` (scheme+host+path, no query/fragment, lowercase) so that different query strings for the same album still match.

2. **Apply bypass only when the loaded URL is in that set**  
   When the main player page has finished loading an album/track URL, check whether that URL (normalized) is in the persistent purchased set. If yes, run the bypass script; if no, do not. No restart required: the decision is made on each load.

### Applying the bypass per load (no restart)

- **Recommended: run bypass from Python on load**  
  Do **not** rely on the profile script for the “purchased only” path. When the main player’s page fires `loadFinished` (or your equivalent “URL load complete” hook), check: is the current main-window URL in the persistent purchased set? If yes, run the bypass script once via `page.runJavaScript(bypass_script_source)`. You can retry after short delays (e.g. 300 ms, 800 ms) if `Player` / `TralbumData` are not yet defined, similar to the current Deferred retries.  
  This gives per-URL bypass with no restart and no change to when the profile script runs.

- **Alternative: profile script + per-load flag**  
  Keep a single profile script that always runs, but make it conditional on a flag (e.g. `window.__bandcampPlayerBypassLimit`) set before or at load. You’d need to set that flag from Python when **starting** a load to a URL that is in the purchased set (e.g. via an early DocumentCreation script that reads from a cookie or other storage written by Python before load). This is more involved; the “run on loadFinished when URL in set” approach is simpler.

### Summary

- **Persistent “purchased” list:** Add a store (file or settings key) that accumulates normalized album URLs whenever the existing fan logic saves state with `purchased === true`.  
- **Baked-in per-URL bypass:** On main player loadFinished, if the current URL is in that store, call `runJavaScript` with the bypass script. No user setting, no UI — always on. No restart needed.  
- **Covert test mode:** Keep the global `bypass_bandcamp_play_limit` setting as a hidden test-only option (bypass all albums, restart required, no UI). The baked-in behavior is the only one visible in practice: it just emulates Bandcamp’s logged-in experience for owned albums without the player being logged in.
