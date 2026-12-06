# Changelog

All notable changes to the Bandcamp Player will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.0.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [4.2.1] - 2026-12-05

Post-4.2.0 follow-up release: **Following Digest**, a large **album-nav / theme / idle performance** pass, **Client Challenge** hardening for native HTTP, playlist nest / Digest Preview polish, soft-fill house chrome, and open-source / **Bandcamp Mini Player** rebrand.

### Added
- **Open source (MIT)**: `LICENSE`, rewritten README / `EULA.txt` (Bandcamp disclaimer retained), `.gitignore` for user data and build artifacts. Source tree on GitHub (`Bandcamp-Mini-Player`; former `Beni-BandcampPlayer` redirects). Public tree trimmed (session docs, design working folders, local debug helpers kept local-only).
- **AppData migration** on startup: copies `%APPDATA%` / `%LOCALAPPDATA%\Bandcamp Tools\Beni's Bandcamp Player` → `...\Bandcamp Mini Player` (session, fan state, auth backups, cache) without deleting the legacy folders.
- **New from Following**: create/refresh a dig playlist from your Bandcamp following feed (new albums & tracks from artists and labels you follow) — no Interesting marks; list stays refreshable.
- **Following Digest**: modeless themed popup (account menu → Following Digest…) with cover art, Play / Add / Wishlist per release, Refresh, and Open Dig Playlist. **Show on startup is on by default** (Settings → General or account-menu **Show Digest on Startup** to opt out). Short-lived feed cache.
- Digest **Preview**: compact mini tracklist under the release art (row grows to fit — no inner scrollbar) plus a temporary **Previewing** section in the playlist (header, unnumbered album, divider above the real queue, nested tracks). Switching Preview moves the section; Add / close Digest clears it. Circulating accent-gradient border on Preview / Add + Play starts on mouse-down so the action feels live before load work. Mini tracklist selection follows the real now-playing/showcase track.
- Digest **fast open**: show the last cached list immediately, refresh in the background, stop paging once known release URLs appear (skip re-fetching titles you already have), and paint cold-start pages as they arrive.
- Settings → General → **Open Application Folder** (opens the install / app root in Explorer).
- Playlist ⋮ menu **Sort Album List**: by Artist, Album title, or Date (newest/oldest) — one-shot, undoable (same as Reverse).
- Playlist ⋮ menu **Show Playing Album Tracks in List** (on by default): nest the now-playing album’s tracks under that row on the Albums tab (regular, nano, and image-viewer playlists). Click the album row to expand/collapse; double-click still loads the album.

### Performance
Album navigation, Digest Preview, and idle/startup work got a focused pass after 4.2.0 — less theme QSS thrash, fewer GIL-heavy rebuilds during loads, and leaner idle when playlist search is off.

- **Two-phase album theme**: chrome + visible player apply mid-load; playlist list/menu QSS flushes after autoplay (~80ms) and no-ops when the palette was already applied — avoids half-themed chrome and the old ~300ms full flush stall. Startup keeps the full theme path (no Preview fast-path early overlay).
- **QSS coalesce (Phases A–C)**: drop duplicate overlay / regular-mode light polish after chrome; skip player re-touch on flush when mid-load already applied the same palette; theme only the visible player surface (nano / micro / regular). Transport + playlist title bar use one parent stylesheet root each. Shared `set_stylesheet_if_changed` skips unchanged sheets.
- **Cover-wait / late palette**: URL compare uses the same normalizer as navigation keys (disk art releases immediately instead of ~2.5s fallback); truncated playlist slugs still match full Bandcamp paths; late `cover_ready` uses two-phase chrome+player + deferred playlist flush instead of a full `apply_theme`.
- **Facet / LibraryIndex**: facet prewarm defers while a URL is loading / just after load; all-lists facet rebuild is suppressed while Following Digest is open (resumes on close); menu/playlist-container skip unchanged QSS.
- **Search-off idle trim** (`PLAYLIST_SEARCH_ENABLED` off): skip search-facet warm/prewarm/disk flush and enrich-gate startup; do not auto-start enrich helper / Job B or results store; skip search-field piggyback writes and LibraryIndex-dropping search-cache invalidates; slim `LibraryIndex` builds (no search corpus / `search_missing` scan). In-process session thumbs still hydrate; Load Album List counts still work.
- **Digest Preview load path**: expand + paint-flush the mini tracklist first, then `load_url` on the next tick (bypasses nav cooldown queue); track fetch shares the player’s release-metadata memo; freeze Digest paint during mid-load/flush/theme QSS; defer Preview playlist-sidebar mirroring until load settles; cached-cover Previews skip the 2.5s cover-wait; Following Digest keeps the palette from when it opened (no live re-theme racing Preview loads).
- **Native idle / IV**: idle-complete no longer waits on a ghost Chromium “still loading” page; IV shader GL probe yields while a URL load is in flight (was landing on Preview clicks ~12s after startup).
- **Off-process spinner**: stays glued while dragging (main / Digest / Settings) via Win32 `SetWindowPos` on the child HWND (same idea as IV canvas) instead of locking the window or lagging over stdin IPC. Digest prefers the silky shared spinner over the blank well, with in-process fallback until the child is live.
- **Startup Digest**: waits until main-player autoplay has committed (and the play-button spinner is clear) before opening, so chrome doesn’t get stuck mid-startup.

### Changed
- **Following Digest on startup** defaults to **on** for fresh installs and upgrades that never set the preference (so users discover it); untick Show on Startup / Settings → General to opt out. Explicit prior choice is preserved.
- **Rebrand:** user-facing name is **Bandcamp Mini Player** (window titles, About, tray, dialogs, helper process title). Packaged `.exe` / install folder / AppUserModelID keep the previous names this release so upgrades stay seamless. Memorial note for Beni kept in the README.
- Update-check / Help links target `github.com/bshurikan/Bandcamp-Mini-Player`.
- Nano player minimum width raised to **580px** so window controls aren’t clipped; nano track title button caps width to the window and uses soft-fill overlays so selection/hover no longer bleeds past the right edge.
- Digest cover thumbnails sized to fill the row (~96px); status shows **As of …** (fetch time). Manual open reuses cache for ~1h then refreshes quietly; startup popup may reuse up to ~3h. **Refresh** always fetches.
- Digest mini tracklists forward mouse-wheel to the digest page; loading spinner chrome is vertically centered and locked to the first stable geometry (no mid-load vertical jump).
- Digest Preview section is mirrored on nano and image-viewer playlists (including after those sidebars are created/reloaded); nested tracks hydrate from sibling/player/prefetch so nano/IV don’t stick on Loading….
- Preview→queue divider spacing matches the gap under the “Previewing” header.
- Playlist scroll stays put when Digest Preview / nested tracklist inserts or clears above the visible queue (viewport-anchor restore; no auto-scroll-to-Preview). Expanding/collapsing nested tracks under Preview prefers the Preview/now-playing row as the anchor.
- Startup Digest Preview: playlist nest stays on-screen (no longer re-pins the prior queue album after insert); visible sidebar mirrors mid-load; now-playing row match uses digest/native URLs; Digest page scroll preserved when the mini tracklist expands.
- Digest wishlist hearts remember state across reload (session + digest cache map); toggle sends an explicit add/remove target so an empty heart never uncollects a still-wishlisted release.
- House-style chrome: soft translucent fills for hover/checked (including focus/pressed stacks) instead of accent outline rings; playlist Albums/Tracks tabs use a stronger selected fill; leftover title-bar / detached / nano / IV chrome outline hovers converted. Keyboard focus ring and cover-overlay contrast buttons keep accent borders.
- Playlist header icons (menu / search / detach / minimize / refresh) use explicit soft leaf stylesheets — search-panel theme no longer restores accent outlines, and clearing leaf sheets no longer drops hover.

### Fixed
- Frozen launcher **`No module named 'modules.qt_compat'`** (and similar): launching no longer imports a partial PyInstaller-bundled `modules` package before `bandcamp_pl_gui` — app-root `modules/` always wins on `sys.path`, and any cached `modules*` entries are cleared before runpy / worker dispatch.
- Digest Preview missing on nano / empty IV Albums tab after Regular→Nano→IV around startup: `load_playlist` was wiping ephemeral Preview rows and mode switches did not always re-mirror them. Preview is restored after every list rebuild and re-asserted on nano/IV mode transitions.
- Albums-tab nested tracklist sticking under a leftover Digest **Previewing** section (last preview name) after navigating to other albums — nest now follows real playback, and leaving Preview clears that ephemeral section.
- Playing an album no longer selects an earlier `/track/` single from the same artist (e.g. Chiptronica nest attached under LunarLush) — track→artist-root URL collapse + loose `startswith` matching removed; nest prefers same-kind exact rows.
- Closing Following Digest no longer collapses the Albums-tab nested tracklist when nest is under a real queue album (only clears nest attached to the ephemeral Preview row).
- Loading a Digest-previewed album that is already in the queue no longer jumps the playlist to the top (Preview pin-to-top only applies to the ephemeral Previewing section).
- Switching between a `/track/` single and its parent `/album/` (e.g. LunarLush ↔ Chiptronica) no longer flashes the wrong nest/tracklist or scrolls mid-list — nest matches only the active load URL and the same release kind.
- **Client Challenge** breaking native metadata/stream resolve and related HTTP (frozen `.exe` and source): pin/rotate `curl_cffi` Chrome impersonation profiles instead of a generic `chrome` target that Bandcamp rejects.
- **Login looking “logged out” ~1h after sign-in**: native fan HTTP (`wishlist` / follow / account state) still used the walled generic `chrome` TLS profile. It now shares the pinned-profile Client Challenge rotation with the rest of Bandcamp HTTP. Challenge pages are no longer treated as logout, short-lived `_fs_ch_*` cookies are not persisted/sent, and nameless “held session” reads no longer wipe the last-known username snapshot.
- Following Digest cover art staying black: covers downloaded fine but UI never updated — marshal pixmap apply via Qt signal (not `QTimer` from a plain worker thread).
- Jump lists / tracklists: purchase-only and placeholder-duration tracks are treated as unplayable (greyed, not clickable), including nano jump list parity with regular.
- Native autoplay no longer requires a live WebEngine page before starting the planned track (first / resume).
- **Native startup / INFO / `.exe` autoplay race**: Qt `fade_in_page` and native idle-complete now arm overlay autoplay (instead of relying only on a late `force_hide`), and native skips the Chromium-only 2.5s late-recovery delay — albums no longer buffer silently without playing under Helper/INFO (Debug logging had been masking the race).
- Native resolve under Digest/helper load: one bounded retry when the shared Bandcamp budget is cooling down, and a clear “rate-limited” toast instead of a misleading **No playable data**.
- Digest blank-well loading spinner sitting too low / drifting as the dialog layout settled.
- Playlist album numbering shifting when nested playing-album tracks are open (numbers now skip nested track rows).
- **Digest Preview survives restart**: last-previewed release restores on launch (even when it isn’t in the saved playlist), with the **Previewing** section pinned at the top; closing Digest while that release is still loaded keeps the section; reapply no longer flashes the header.

### Distribution
- Packaging stamps **4.2.1** (app `__version__`, Inno Setup → `BandcampMiniPlayer-Setup-4.2.1`, PE version resources, `launcher_manifest.json`).
- **Installer branding:** wizard / Start Menu / desktop shortcuts / uninstall UI use **Bandcamp Mini Player**; Setup filename is `BandcampMiniPlayer-Setup-4.2.1.exe`. Packaged launcher exe basename remains `Beni's Bandcamp Player.exe` this release (matches existing installs). `AppId` unchanged; `UsePreviousAppDir=yes` so upgrades keep the prior install folder.
- **Packaging hygiene:** `copy_app_to_dist` scrubs runtime user data (`settings.json`, session, Playlists, Logs, caches, etc.) from dist before Setup/Update ZIP; Inno also excludes those names so in-place smoke tests cannot overwrite installs.
- **New launcher build required** (version stamp + update manifest URLs/SHA for in-app updates).
- In-app Update ZIP: `BandcampMiniPlayer-4.2.1-Update.zip` (full replace over the app folder; settings/playlists preserved). Public update channel stays release-page-only until publish (`update_package_url` empty on main).

## [4.2.0] - 2026-11-22

**Native playback** release. Everyday listening no longer embeds Bandcamp’s page player — audio and metadata run natively, with WebEngine reserved for sign-in. Includes the design refresh, login/session work, and a silky off-process loading spinner from the post-4.1.1 line.

**Manual install required** (new launcher + QtMultimedia packaging). Use Setup or portable/full replace; settings and playlists are preserved. Smaller follow-ups can resume in-app delta updates.

### Added
- **Native playback engine**: HTTP metadata + stream resolve, Qt Multimedia playback — no Bandcamp page player at startup.
- **Lazy sign-in WebEngine**: browser profile created on demand for the login window only.
- **Native fan/account HTTP**: wishlist, follow, mailing-list join, logout, and fan-state refresh without a live album webview.
- **DPAPI session store** in AppData (`bandcamp_session.json` v2): encrypted per Windows user; plain files migrate automatically.
- **Silky loading spinner** (dedicated `--overlay-spinner` process): logo/arc/status stay smooth while the main GUI hitches — startup, URL loads, shutdown, and Settings theme Applying.
- **Album theme from cover art**: palette is sampled from the album cover (with **Cover Dark / Light** adaptation) so chrome still matches the release when Bandcamp blocks page-palette crawls / client-challenge.
- **Design refresh**: accent play disc, soft button hover/checked fills, soft list-row fills, slim hover-widening scrollbars, round progress knob on hover/drag.

### Changed
- Default path is **native playback** (no main-window WebEngine page).
- Login UX: themed scrollbar on the sign-in page; handoff waits for identity before finishing; captcha-friendly.
- Session persistence no longer depends on WebEngine “Stay Logged In” cookie restore.
- Settings → Advanced: hide WebEngine-only leftovers in native mode; Helper + shared rate limit + Safe Mode remain.
- Jump lists center the current item; progress focus ring is keyboard-oriented.
- Enrichment helper start/stop is **non-blocking** on the UI thread.
- Smoother startup / load / shutdown: deferred IV/hotkey/theme work, shorter helper waits on close, overlay timing tuned so the spinner stays continuous.
- Album Theme no longer relies on scraping Bandcamp page design colors for everyday theming — cover-art design (Dark/Light) is the reliable path when site fetches are challenged.

### Fixed
- Post-login linger / “Finishing up” and logout spinner edge cases; stale logged-in state after logout.
- Session restore when only Syncthing-conflicted copies lived under the install dir (prefer AppData + migrate).
- Album theme stuck / flash issues; cover-art Dark/Light path remains solid when page palette retrieval is blocked.
- Loading spinner hitching / double-paint / Settings Applying flicker (off-process chrome + matched handoff).

### Distribution
- Packaging stamps **4.2.0** (app `__version__`, Inno Setup → `BenisBandcampPlayer-Setup-4.2.0`, PE version resources, manifests).
- **New launcher build required** (frozen exe must dispatch `--overlay-spinner`, same pattern as IV canvas).
- In-app delta ZIP left empty for this release — Setup or portable full replace.

## [4.1.13] - 2026-10-20

Album theme reliability and **Cover Dark/Light** chrome. Consolidates work from the 4.1.3–4.1.13 line (changelog had jumped from 4.0). Internal/dev stamp; public line after 4.1.1 ships as **4.2.0**.

### Added
- **Cover Dark / Light** on the Album theme row (Themes UI): chooses how cover-art–designed palettes are built — Dark (default) or Light — analogous to Dark Themes vs Light Themes. Setting: `album_theme_cover_mode`.
- Cover-art palette designer supports a real **light** mode (wider saturation/lightness so light backgrounds don’t look flat).

### Fixed
- **Album theme stuck on first URL**: native/retrieved colors now update per release when Prefer Saved is off (hydrate memo, no stale saved fallback).
- **Flash to default dark / all-black**: hold previous palette until a new sample applies; don’t clear `_album_colors` mid-navigation.
- **Client Challenge / urllib blocked**: fall back to WebView page sampling (`runJavaScript` → Bandcamp `data-design` / design rules) instead of relying only on desktop HTML fetch.
- **Near-white `link_color`**: prefer `secondary_text_color` for accent when the link is too light (e.g. GOJII-style pages).
- **Prefer Saved toggle**: invalidates hydrate memo and previews retrieved vs saved immediately.
- **Tracklist / control icons oversized**: `paint_icon_centered` paints at the intended logical size (not full button rect).
- **Dark/Light combo**: themed like other Settings menus (`ThemedMenuCombo`); “Light” no longer clipped; Album row keeps hover chrome while the menu is open (`forceHover`).

### Improved
- Album theme tooltip / Themes UI copy clarified for Cover Dark/Light and Prefer Saved.
- Cover-art path used when page design isn’t available yet; re-sample when Cover mode changes.


## [4.0.0 — Round 2 testing] - 2026-05-18

Second tester build on the 4.0 line: playback and **Super Shuffle** reliability, **playlist session** model, **import collection**, **image viewer** polish, **detached playlist** drag fixes, **HQ art** pipeline, installer/distribution work, and broad UI/tooltip/accessibility touch-ups. Distilled from the Round 2 commit set.

### Distribution, updates & branding

- **Inno Setup installer**: Per-user install (no UAC), `Beni's Bandcamp Player 4 Setup.exe`, PyInstaller dist packaging; build scripts (`Build_Inno_Installer.bat` / `.ps1`) with path-safe helpers.
- **Update system**: In-app update flow extended with dedicated **update helper** executable.
- **Branding**: App identity updated to **Beni**; GitHub links and About links corrected; **Settings** menu icon and version info refreshed.
- **Windows shell**: Taskbar / Volume Mixer / process names improved per mode; **QtWebEngineProcess** and app exes branded; volume control icons updated.
- **Build hygiene**: `__pycache__` excluded from dist copy; JPG used where appropriate for performance.

### Startup & first-run

- **Getting Started** and playlist placeholders updated; **Ctrl+V** paste into main window.
- **First startup layout shift** fixed; startup transitions optimized.
- **Notification on startup** (subtler border styling).
- **Title bar**: Removed misleading **“empty”** suffix when no URL is loaded.

### Settings & tooltips

- **Tooltips**: Work without app focus; delay now **customizable**; Settings tooltips revised; **Prefer saved** tooltip fixed again.
- **Scrolling defaults** updated in Settings.
- **Defaults**: Settings theme matches player theme; nano autohide **sliver** default 5px.
- **High quality image** option moved to **Advanced** with clarified copy.

### Playback, shuffle & Super Shuffle

- **Track boundaries**: Next on last track loops or advances album reliably (repeat on/off); previous on first track behaves correctly.
- **Super Shuffle**: Major reliability pass — session history, improved navigation, correct shuffle icon when returning to regular mode, stale URL handling, and suppression of **wrong track** flashes on URL load.
- **Continuous playback**: Fixed loading overlay **stuck painting** on next-album path.
- **Shuffle albums**: Browser-style **back / forward** through album visit history.
- **Non-playable albums**: Play controls disabled when no tracks are available.

### Playlist & import collection

- **Session model**: Playlist uses **current session** — no longer silently overwrites saved playlist files; load flow offers to **save session** first.
- **Import collection**: New workflow (cap **20 albums** for now), load discography, **load similar artist albums**, undo/redo, thumbnails, deduped custom domains, runaway-save fix and prune after large imports, thumbnail reimport skip when already cached.
- **Drag and drop**: URLs and tracks onto playlist (including from outside the app); URL cleanup strips **email tracking** junk from pasted links.
- **Context menus**: Tracklist right-click menu; playlist title bar right-click opens **…** menu.
- **After delete**: Focus moves to next album entry; blank rows always sink to bottom of album list.

### Album list, tracklist & nav menus

- **Title scrolling** on long album/track names; nano **album** and **track** menu buttons truncate and scroll cleanly.
- **Regular mode**: Tracklist menu button tooltip when truncated; album list menu **selected item scrolls into view**; Win10 album-list button early truncation fixed; tracklist selected outline fixed when no scrollbar; **up chevron → hollow square** for expand control; playlist sidebar resize seamless; sidebar button focus and min/expand arrow direction fixed.
- **Album list**: Context menu updates; missing thumbnails fixed; entries no longer show wrong thumb/name; stale URLs detected and refreshed for display.

### Detached playlist (regular mode)

- Reattach without shifting player; **sidebar height remembered** when closing detached window.
- **Seam / drift** while dragging main window fixed; **synchronous drag follow** and post-drag realign; screen-edge vs dock-side confusion resolved.
- Seamless resize; realignment helper on drag end.

### Image viewer

- **Always on top** toggle (player + modal); dedicated **taskbar icon**; simplified on-screen controls (**move center** / **reset** in context menu).
- **HQ cover and artist art** for viewer and lightbox (first URL load, optimized fetch paths); artist HQ on first URL fixed.
- **Particles & viz**: Resolution-aware scaling, unified **0–2×** sliders (speed/count/size/max), **FPS guard** with status display and auto-reduce when FPS drops; menu optimizations; work reduced while menus open.
- **Fullscreen**: Letterbox pan no longer triggers autohide hotspot; double **middle-click** simulates hover for fullscreen entry.
- **Info popups**: Album + track names and extra metadata; auto-scroll fixes on close; scrolling in IM; opening/closing info no longer blocks other modes; unthemed dialogs and mode-relative placement fixed; lightbox close crash fixed.
- **Theming** after taskbar icon; outline renders above opaque overlay; crash on close fixed.

### Nano & mini mode

- Cover art and **info button** styling aligned with regular mode (circle buttons); info opens album/artist popup.
- **Start in nano** → switch to regular no longer minimizes main window incorrectly.
- **Mini autohide** player improvements and glitch fix; album/track menu vertical centering in RM.

### Themes & transitions

- Palettes always **retrieved-ready** before apply; transition optimized.
- **Stale album theme flash** between modes fixed.
- **Title bar** icon alignment fixed (Win10 vs Win11).
- Album list selected style pulse toned down / hidden (was harsh); selection styling corrected.

### Thumbnails & images

- Album thumbnail retrieval more robust (edge cases); **HQ cover fetch** for image viewer and lightbox.
- HQ pipeline optimized (artist image, cover art, lightbox on first load).

### Notifications & chrome

- Subtler notification border; track notification on startup where appropriate.
- Fan / viz / particle **menu toggles** no longer close parent menus on second click.

### Dialogs & windowing

- Playlist dialogs open relative to **current mode’s window**.
- All modes: taskbar icon **minimize / restore** respects active mode window.

### Performance & stability (misc.)

- General optimization passes (transitions, IM menus, import collection, thumbnails).
- Tooltip focus issue traced to **Qt WebEngine version** (not app logic).

### Notable bug fixes (cross-cutting)

- Fixed dragging detached playlist overlap/seam; IM info/lightbox crashes; mini autohide; first-start layout; playlist save storms after import; album theme flash; reattach layout shift; paste and external drag to playlist.

---

## [4.0.0] - 2026-04-16

Large release spanning **500+ commits** since v3.0.0: startup and timer architecture, unified **Settings** (especially **Themes**), deep **accessibility** work across regular / mini / micro / **nano** / **image viewer**, fan account and **login** reliability, playlist and **album theme** tooling, and many stability fixes. Below is a consolidated changelog (commit titles were grouped by theme).

### Startup, performance & stability

- **Faster, smoother startup**: Deferred and coalesced `QTimer` usage across the app (including a staged startup scheduler), quieter logging in hot paths, sanitized/pruned `settings.json` at load, and safer playlist URL handling so transient URLs do not pollute resume data.
- **Chromium / URL load hardening**: Startup rescue for stalled loads, cooldowns and guards around URL changes (including image viewer rapid switches), “change mode during load” protection, consolidated palette-fetch timers, and deduped image/thumbnail fetches.
- **Shutdown & memory**: Improved shutdown sequencing, optional **unload windows** (Advanced), WebEngine / DevTools cleanup on exit, documented memory behavior, JS heap options, GPU toggle in Advanced, and safer recovery when storage is corrupted after a bad shutdown.
- **WebEngine & Bandcamp integration**: Request interception tightened (first‑party / sales / captcha handling, “Miracle”-style blocking paths), mobile login flow on a **single profile**, improved listen‑limit pressure handling, optional **Bandcamp listen limit** UX with purchased‑album bypass where appropriate, and safer drag‑and‑drop of URLs (including onto nano).

### Settings, themes & appearance

- **Unified Settings dialog**: Vertical tabs, theme‑aware chrome (outlines, separators, headers), lazy‑loaded **Themes** page with accordion rows, keyboard accessibility and stable tab order, **minimum width** on first open to avoid horizontal scroll, and modeless behavior so **closing Settings does not close the image viewer**.
- **Album & custom themes**: “**Prefer saved**” album theme, faster theme preview/apply/cancel, cold **desktop HTML palette** fetch aligned with navigation (including prefetch so **Album theme** can apply on first paint when a Bandcamp URL is already loaded), double‑slot theme cache (retrieved vs saved), quick edit/delete for saved album themes, **Chrome style** (flat vs shaded) for title bar/player, and many passes of **theme apply optimization** (skip if unchanged, batched repaints, nano/image viewer phases).
- **Theme editor**: In‑app color editing with preview, color picker on swatches, improved save/apply flows, and album folder tips.
- **Progress bar**: Animation options (pulse / gradient / speed), seamless thumb on gradient pulse, vertical centering across modes, and palette‑aware coloring (accent over flat grey).

### Accessibility & keyboard UX

- **Regular mode**: Full keyboard navigation for playlist sidebar, tracklist, volume and fan menus, progress bar, and album/track **nav menu** buttons (including **info** sub‑focus); Escape / dialogs; fixed stray focus outlines and menu opacity glitches.
- **Nano & micro**: Nano “fully accessible,” micro circular controls with tuck/focus behavior, mini autohide player reachable from keyboard, improved tab order between RM ↔ micro ↔ nano, and consistent fan/focus outlines.
- **Image viewer**: Keyboard navigation for modal controls and player strip, context entries in performance menu, fixes for autohide vs focus and **player hiding on click** when autohide is on.
- **Detached playlist**: Styled to match the app and made keyboard‑reachable.
- **Popups**: Logout, quit, clear cache, web/theme cache clears, listen limit, and **lightbox** behavior refined (keyboard close, focus return, universal close styling).

### Nano mode

- **Autohide**: Indicator (“sliver”) with **fade / transition options**, live settings preview, breathing/speed controls, color preference over grey, ignition/light‑saber style feedback, failsafe so nano can always show again, optional **full‑width** sliver, and visibility rules when menus, fan menu, or drag operations are active.
- **Playlist**: Snapping, autohide while docked, visibility when detached, monitor placement, spinner and loading fixes, track info popup theming, and coalesced timers.
- **Windowing**: Rounded corners, border/shading/gradient alignment with panels, always‑on‑top fixes, seamless external track info panel edge, and safer close (no spurious dialog when using close button).

### Image viewer (IM)

- **Window & layout**: Resizable window, deferred startup vs page load, consolidated timers, stability without legacy hardware/IMAPI paths, **fixed player + playlist width** for consistent layout, playlist **autohide unified** with player autohide, loading overlay behavior (hide playlist during load), and fullscreen improvements (**letterbox** / blur toggle, centered zoom/pan, border fixes when exiting fullscreen).
- **Controls**: Shuffle / continuous playback fixes, closing Web DevTools and Settings from IM, tab stuck fixes on autohide controls, menu toggles (second click closes), and performance menu hooks.
- **Artist vs album art**: Stretch/fit/crop options, aspect ratio, transitions on URL change, fullscreen centering while zoomed.

### Fan account, login & privacy

- **Login / logout**: Dedicated logout dialog, server logout + cookie wipe, **Stay logged in** and fan‑menu wiring, 24‑h trust / grace improvements, **login backup** of auth‑bearing WebEngine files for recovery, and clearing those backups on **explicit logout** so backups cannot silently restore a session.
- **Fan UI**: Reliable loading state, wishlist/follow/purchased indicators, throttled refresh, spinner fixes, special flows for fan account vs anonymous, and “force refresh” after successful login.
- **Purchases**: Purchased albums reflected in Support tab / info popups and listen‑limit bypass where intended.

### Playlist, album list & track UI

- **Model‑driven sync**: Centralized helpers for playlist paths and album/track state so UI stays in sync across sidebars, nano, and image viewer.
- **Album list & tracklist**: Shared **tracklist fetch** path across contexts, loading/clear on URL change, non‑playable / pre‑order styling, shuffle‑tracks and three‑way tracklist unification, **last played album** when switching lists, undo/redo surfaced in album list context menu, **deselect** in playlist, duplicate rejection, and “**Load first album**” behavior from album list menu with edit/delete in load menu.
- **Thumbnails**: On‑demand loading, cache reuse, safety when deleting/restoring entries, and prefetch when URLs are dropped.
- **Menus**: Album/track nav menus accessible, info button hit targets and hover contrast, **Windows 10/11** text metrics for **album** nav button (aligned with track button: fixed 260px elision band + layout refresh) to stop premature `…` truncation, RM menu positioning and toggle‑to‑close behavior.
- **Detached playlist**: Snapping in regular mode, styling, accessibility.

### Notifications & media chrome

- **Track change notifications**: First‑track accuracy, track number in toast, monitor picker (“Display on”), transitions without repaint storms, and section hide/show from settings.
- **Mini / micro**: Hotspot fixes, arrow navigation, blur for artist image, circle button masks and startup positions, tuck transitions.

### Info popups (album / artist / track)

- **Combined experience**: Album + artist + supporter content, tabbed title bar (draggable), scrollable album tab with art, styled artist tab, styled listening‑limit dialog, purchase state, fewer competing refreshes (debounced), loading overlay while fetching, link hover cursor, and zoom on artist bio image.

### Global hotkeys

- **Built‑in companion**: Global hotkeys via **AutoHotkey** executable/script next to the app, optional **global toggle**, inheritance of user‑defined shortcuts from the app into AHK, and build/copy steps so portable installs include hotkey assets (`bandcamp_player_hotkeys.ahk` / `.exe`, `hotkeys.ico`).

### Security, advanced & developer

- **Advanced settings**: Idle memory reclaim, unload windows default off, JS heap cap experiments, HTTP cache controls, “show webview” / safe mode style diagnostics, reorganized Advanced vs Debugging.
- **Blocking & limits**: First‑party / third‑party policy tuning for login, captcha, and testing; documented listen‑limit bypass.

### Notable bug fixes (cross‑cutting)

- Fixed regressions around **fullscreen** transitions (image viewer), **IM ↔ nano** theme and URL handoffs, **double autoplay** / **double load** on startup, fan runner removal and replacement flows, metadata flipping when removing current URL from playlist, infinite tracklist/menu loops, and crashes when closing IM then opening info popups.

---

## [3.0.0] - 2026-02-01

### 📋 Playlist reliability & backups

- **Atomic save**: Playlist files are now written to a temporary file and then replaced in one step (`os.replace`), so a crash during save cannot leave the file truncated or corrupt.
- **Automatic backups**: Before each save, the current playlist file is copied to `Playlists/Backups/` with a timestamp (e.g. `Default_2026-02-13_14-30-00.json`). Up to **5 backups per playlist** are kept; older ones are pruned automatically.
- **Safety check**: The app will not overwrite a non-empty playlist file with an empty one unless you explicitly use **Clear playlist** (avoids accidental loss from load failures or bugs). Manual clear still saves as before.
- **Load fallback**: If the primary playlist file is missing or corrupt, the app tries the most recent backup in `Playlists/Backups/` and loads from it when valid. A log message indicates when a backup was used.
- **Save only when needed**: Playlist is now saved only when URLs are added or removed, when the order is changed (reorder), on explicit Save/Save As, or on app close. Metadata updates (e.g. display text, cover art) no longer trigger a save on every change, so saves and backups no longer run every second.

### ⌨️ Keyboard Shortcuts dialog (theme-aware)

- **Full theme support**: The Keyboard Shortcuts modal now uses the app theme palette (background, text, accent, borders). Description text and shortcut fields use the same lightened background as buttons and progress bar (`#e8e8e8` in light theme, lighter-than-bg in dark) for consistent contrast.
- **Description text**: The top line (“Customize keyboard shortcuts…”) uses the theme’s primary text color so it stays readable on light and custom themes (e.g. sandy/khaki).
- **Buttons**: Clear, Reset to Defaults, Cancel, and OK use the same style as notification buttons (theme-aware background and hover/pressed states).

### 🎨 Theming

- **Custom/light theme text**: When using a custom or album theme with a light background, secondary text (e.g. in dialogs) is now forced to a dark shade so it remains readable instead of staying light grey.

### 🐛 Bug fixes

- **Playlist drag-and-drop**: Fixed `NameError` when dragging playlist items (e.g. to reorder or drag to another app) by adding missing `QUrl` and `QDrag` imports from PyQt6.

### 🚀 Performance & Startup Improvements

#### Startup & First Load Optimization
- **Faster startup**: WebEngine components are now pre-warmed synchronously during initialization, ensuring they're ready before the first URL load
- **Improved startup handoff**: Fixed timing issue where welcome message was shown instead of player interface on first launch; UI components are now properly initialized before URL loading begins
- **Immediate title display**: Window title now shows album name immediately when URL starts loading (extracted from URL before page fully loads)
- **Parallel initialization**: URL loading now happens in parallel with playlist restoration for faster perceived startup

### 🐛 Bug Fixes & Stability

#### Crash Fixes
- **App closure crash fix**: Fixed `RuntimeError: wrapped C/C++ object of type QListWidget has been deleted` crash on app closure by adding safety checks in timer callbacks to prevent access to deleted widgets

#### UI Fixes
- **Playlist flicker fix**: Fixed rapid open/close flicker of playlist in mini mode when URL changes (now uses direct `update()` calls instead of `hide()/show()` to prevent visible toggling)
- **Blur layer visibility fix**: Fixed brief display of player's blur layer when mini mode autohide is on and URL changes; blur layer now only visible when player section is visible, respecting autohide state

### 🎨 UI Polish & Settings

#### Loading Overlay Improvements
- **Transparent Loading Overlay**: 
  - Option now always available in regular mode settings menu (no longer hidden behind developer tools)
  - **Enabled by default** for better visibility during loading
  - **Persistent setting**: Transparent overlay preference is now saved and restored across app launches
  - **Smart behavior**: Overlay is fully opaque on initial app launch (player not ready yet), then respects user setting on subsequent URL loads

#### Mini Mode Autohide Button
- **Circular button design**: Autohide Player button (eye icon) now matches the "open image viewer" style with circular shape
- **Visual feedback**: Button turns blue when toggled on, with clear hover states
- **Refined positioning**: Removed outline/border and moved button up by 5px for better alignment
- **Enhanced hover state**: Added discernible hover effect with darker/more transparent idle state and brighter hovered state for better user feedback

### 🐛 Hotfixes & UI polish

#### Image viewer visualizations & audio (v2.0.1)
- **Device-independent audio for viz**: Image viewer visualizations now use **in-page Web Audio** (Bandcamp `<audio>` → AnalyserNode) only—no WASAPI loopback for the image viewer. Reactivity is the same regardless of output device (speakers, headphones) and when switching devices; the viz reflects the stream, not the playback device.
- **Viz constrained to cover art**: In fullscreen with letterboxing, the visualization overlay is constrained to the cover art rectangle (not the black bars). Overlay geometry updates from resize and zoom/pan only (not in the viz timer) so reactivity stays smooth.
- **Smoother, higher-framerate viz**: Default viz frame rate raised to **50 FPS** (from 30). Softer attack/decay (0.35+0.65) and reduced phase speeds so animations are smooth and pleasant, not frantic or seizure-inducing.
- **More responsive visualizations**: Spectrum bars, waveform, and VU meter now use the same fast-but-smooth response as the progress ring (RMS lift, stronger boost, peak allowance). VU meter: taller bars, stronger glow, peak caps, and better level scaling so it shows clear movement.
- **Ember particle effect**: Rise height extended to ~1/4 screen (from 1/8), with higher density and brightness.
- **Fullscreen: center & move hidden**: In fullscreen, the **center** and **move** buttons (top-right modal and player bar) are hidden and disabled so the window cannot be moved. Container reflows to 4 buttons (close, fullscreen, info, autohide). A window-state-change hook ensures this runs after Qt applies fullscreen. (Re-applied after regression.)
- **Auto-gain for low levels**: When the captured audio level is low, a gain boost is applied so the viz still reacts visibly (e.g. for weak capture or quiet sections).

#### Playlist (nano / image viewer)
- **Active item styling on load**: Active album and track now highlight correctly when the image viewer or nano playlist first loads or when the URL changes.
- **Active track sync**: Currently playing track is now correctly highlighted in nano and image viewer playlists and stays in sync when switching tracks.

#### Notifications
- **Monitor selection**: Track change notification settings now include a "Display on:" dropdown to choose which monitor notifications appear on; selection is saved across sessions.
- **Settings dialog**: Notification settings dialog height increased to prevent content (e.g. radio buttons) from being cut off.

#### Playback Controls - Previous/Next Button Improvements
- **Smart previous button behavior**: Previous button now restarts the current track if it's past 1.5 seconds, matching standard media player behavior (Spotify, iTunes, etc.)
  - First press (when past 1.5s): Restarts current track
  - Second press (within 2 seconds): Goes to previous track (double-press support)
  - Works for all tracks (singles, albums, any mode)
- **First track boundary handling**: Previous button on first track now respects repeat modes:
  - **Continuous repeat**: Goes to previous album (instead of looping to last track)
  - **Repeat album**: Loops to last track of current album
  - **Repeat off**: Loops to last track (default behavior)
- **Last track boundary handling**: Next button on last track now respects repeat modes:
  - **Continuous repeat**: Goes to next album
  - **Repeat album**: Loops back to first track
  - **Repeat off**: Goes to first track
  - **Shuffle modes**: Continues through shuffled playlist as expected
- **Single track page support**: Previous and next buttons now work on single track pages (`/track/` URLs):
  - Previous/next buttons navigate between albums based on repeat mode
  - Repeat 1 Track and Repeat Album modes restart the single track
  - Continuous and Repeat Off modes navigate to previous/next album
  - Handles all repeat modes correctly for singles

#### Resume on user URL load
- **Resume Active Track on User URL change**: When you manually load an album (double-click in playlist sidebar, "Load in Player" from playlist context menu, or album selection from albumlist in regular/nano/image viewer), the app now resumes from the **last-played track** for that album—same idea as resume on relaunch, but when switching albums during a session.
- **New setting**: **"Resume Active Track on User URL change"** in the settings menu (regular, nano, image viewer); **enabled by default**. Turn off to always start at track 1 when loading an album from the playlist/albumlist.
- **Per-URL tracking**: Last-played track is stored per album URL and used only for **user-initiated** loads; automatic URL changes (shuffle, repeat, next/previous album) still start at track 1 as before.

#### Visualizations / Effects
- **Audio-reactive visualizations (Windows / WASAPI loopback)**: Visualizations can now react to live audio captured from the default output device (system mix).
- **Status indicator**: Added an on-overlay indicator showing whether visuals are using **WASAPI** or falling back to **Procedural**, with clearer error reasons when unavailable.
- **New visualization mode**: **VU Meter (Bass/Treble)**.
- **New particle effects**: **Embers** and **Confetti**.
- **Rendering fix**: Fixed particle drawing logic so **Fireflies** renders correctly.
- **Progress ring visualization enhancements**:
  - **4x glow expansion rate**: Glow/outline now expands at 4x the rate of the main ring for more dramatic visual impact
  - **Improved dynamism**: Wider range in thickness (6px to 65px), brightness (0.3x to 1.8x), and color shifts
  - **Smooth ease-out transitions**: Added cubic ease-out smoothing for natural, decelerating animations
  - **Performance optimizations**: Pre-calculated constants, cached calculations, optimized ease-out function (replaced `pow()` with manual multiplication)
  - **Adaptive smoothing**: Larger energy changes respond faster, smaller changes are smoother
- **Visualization & particle performance**:
  - **Configurable frame rate**: New setting `image_viewer_viz_fps` (15–60, default 30); visualization timer uses it so lower FPS reduces CPU/GPU load on slower machines.
  - **Frame rate selector in menu**: Visualization menu now has a "Frame rate:" row with 20 / 25 / 30 FPS buttons; selection is saved and applied immediately; all buttons use consistent styling (no stray outline).
  - **Paint path optimizations**: Reused a single `QColor` for all particle drawing (setRgb per particle instead of allocating); ease-out and phase helpers defined once outside the update loop.
  - **Particle list updates**: Dead particle removal uses a single-pass filter with a set instead of repeated pops for better performance with many particles.

#### Singles / Tracklist
- **Single-track page support**: `/track/` pages now populate the tracklist reliably across the app (main tracklist, playlist **Tracks** tab, and the player's **Tracklist** menu button).
- **Tracklist menu fallback play**: On single-track pages with no `#tracklist`, selecting the lone track will play via the main player play button fallback.

#### Image viewer player controls
- **Win10 progress bar scrub fix**: Clicking/dragging the image viewer player progress bar now seeks smoothly without "fighting" playback updates or snapping back.
- **No accidental pan while scrubbing**: Progress bar dragging no longer pans/zooms the cover art.
- **Zoom gesture change**: Switched zoom cycling from **single click** to **double left click** to avoid accidental zoom.
- **Status display toggle**: Added toggle button to show/hide status information (Audio source, GPU status, FPS counter) for all visualizations
  - Status display setting persists across sessions
  - GPU status only shows when GPU acceleration is actually active
- **Move button & drag-to-move**: Added a move button (between fullscreen and close) to the top-right modal controls; dragging it repositions the frameless image viewer window; position is saved and restored across sessions.
- **Center & move on player bar**: The floating center player bar now has center and move buttons (matching the modal controls), with the info button removed from this bar.
- **Modal control tooltips**: Info, fullscreen, and close buttons in the image viewer modal controls now have tooltips ("View controls help", "Toggle fullscreen", "Close Image Viewer").
- **Main window visibility**: Opening the image viewer hides the main application window; closing it shows, raises, and activates the main window again.
- **Procedural audio status**: When WASAPI capture is unavailable, status now shows only "Audio: Procedural" instead of appending the technical error message, so procedural visualizations are not shown as an error.
- **Close button (autohide)**: Close button in the image viewer playlist now reacts on first click when autohide is enabled (uses `pressed` instead of `clicked` to avoid Windows activation delay).

#### Menus / Styling
- **Blue outline consistency**: Extended the blue-outline menu theme to additional menus/submenus so styling matches the main settings menu.
- **Playlist menu spacing**: Increased menu item padding so icons don't touch the edge.
- **OS-safe menu icons**: Visualization/particle menus now use Windows-aware icons (Win10 swaps the "Bubbles" emoji to a compatible symbol; Win7 uses simple fallbacks).

#### Playlist / Albumlist cover art thumbnails
- **Albumlist cover art thumbnails**: Added optional tiny cover art thumbnails in the playlist **Albums** tab and albumlist button menus for quick visual identification.
  - Thumbnails are **saved locally** on first URL load (tiny resized cache) and reused on next launch for fast startup.
  - Works across the playlist sidebar (including detached playlist) and player albumlist menus (regular/mini/micro/image viewer + nano).
- **Dynamic toggle (no restart needed)**: The playlist menu option **"Display cover art in albumlist"** now updates all album lists immediately, and the albumlist menus always re-sync the setting when opened.
- **Thumbnail cache cleanup**: Removing a playlist entry (or clearing the playlist) now deletes its cached thumbnail file when it’s no longer referenced.

#### Playlist / Tracklist UI polish
- **Bottom padding spacers**: Albums tab now adds **two** invisible spacer rows at the bottom (matching Tracks/Tracklist) so the last real items are easier to see.
- **No-hover spacer rows**: Spacer/placeholder rows no longer show a hover highlight in the Albums tab, Tracks tab, or regular mode tracklist.
- **Menu hover parity**: Player **Albumlist** menu items now use the same hover styling as the Tracklist menu for consistent feel.

#### Mini/Micro mode sizing
- **Mini mode playlist height**: Expanding the playlist in mini mode now always returns to the correct ~230px height (matching micro mode), avoiding a smaller "stuck" height after minimize/expand.

#### Info Popup Improvements
- **Content width wrapping**: Info popup content now automatically wraps to fit within the popup width, preventing text overflow and horizontal scrolling. Long URLs and text properly break and wrap within the popup boundaries.
- **Smooth fade-in animation**: Added a 200ms fade-in animation to info popup content that triggers after the popup resizes to fit its content. This elegantly hides the brief visual "jumble" that occurs during the initial layout calculation, providing a polished user experience.

#### Windows 11 UI Fixes
- **Tracklist menu button text descender fix**: Fixed text cutoff issue on Windows 11 where the lower parts of letters with descenders (g, y, p, etc.) were being clipped. Adjusted text rect calculation to allow proper space for descenders while maintaining consistent appearance across Windows 7, 10, and 11.

## [2.0.0] - 2024-12-XX (BeanbagBeni Edition)

### 🚀 Major overhaul (v2) + performance + distribution update

This is a **major v2 release** and a substantial overhaul from the v1.x line (new UI architecture, improved stability, and a significantly improved distribution experience).

**Release dedication:** Dedicated to **Beni**.

#### Launcher / Distribution
- **Much faster `.exe` startup**: Switched the launcher build to **PyInstaller onedir** (no per-run extraction).
- **Faster cold start**: Disabled **UPX** compression for the launcher build (reduces decompression + AV overhead).
- **Updated build output paths**: `build_launcher.bat` now targets `dist\\BandcampPlayer\\BandcampPlayer.exe` (onedir layout).
- **Launcher aligned to “manual EXE updates”**:
  - `.py` continues to update via the launcher-managed flow
  - `.exe` updates direct users to the release page (no auto-replace)

#### Startup
- **Faster window show**: Reduced startup delays and moved lightweight setup back into `__init__` (playlist manager, menu, shortcuts, settings).
- **Earlier page load**: Initial URL selection happens earlier and URL loading starts immediately after startup.

#### UI / Player experience
- **Qt-painted interface (more control + stability)**: The player UI is now fully rendered with Qt widgets instead of relying on displaying the embedded webview, improving control, stability, and long-term extensibility.
- **Built-in image viewer**: Added a Qt-based image viewer with fullscreen support for album art.
- **Visualizer / effects player view**: Added a Qt-rendered player view with visualizations and particle effects.
- **Controls available in every mode**: Moved the relevant playback controls into each player mode so core actions are always accessible.
- **Playlist upgrades (Albums + Tracks tabs)**: Playlist sidebar now supports separate album and track browsing via tabs.
- **Albumlist/Tracklist access from any mode**: Player UI includes Albumlist and Tracklist buttons so users can jump to albums or tracks regardless of current mode.

#### Update UX / Reliability
- **Update dialogs always visible**: Update / “up to date” / error dialogs now display above an always-on-top window.
- **No freezes on update prompts**: Fixed cross-thread Qt dialog creation by marshalling all update UI work onto the Qt UI thread.
- **Manual “Check for Updates” feedback**: When already current, the user now gets an explicit “You’re on the latest version” message.

#### Dependency / Build hygiene
- **Requirements aligned**:
  - Added `requests` (required for update checks)
  - Removed unused `keyboard` / `pynput`
- **Launcher spec tightened**: Excluded unused PyQt6 modules where safe (while keeping required QtWebEngine dependencies).

## [1.0.2] - 2024-12-XX

### 🔄 Update System Improvements

#### Launcher Update Process
- **Manual Download for .exe**: Changed launcher update system to open browser to GitHub release page instead of auto-downloading
  - The `.exe` file is large (~200MB), so manual download is now preferred
  - Users are prompted to visit the GitHub release page when a launcher update is available
  - The `.py` file continues to auto-update as before (it's small)
  - Updated `launcher_manifest.json` to include `release_url` field pointing to GitHub releases
  - Improved user experience with clear instructions about manual download process

### 🎨 UI/UX Improvements

#### Windows 10 Compatibility
- **Fixed Button Focus Outlines**: Removed white outlines that appear when buttons are pressed on Windows 10
  - Added global stylesheet rules to remove focus outlines on all buttons
  - Updated individual button stylesheets with `:focus` and `:pressed` states
  - Buttons now have consistent appearance across Windows 10 and Windows 11
  - No visual artifacts when clicking buttons

#### Nano Mode Enhancements
- **Play Button Buffering Animation**: Added animated border to play/pause button in nano mode
  - Rotating 270° arc border appears when track is buffering or seeking
  - Clockwise rotation with pulsing opacity for visual feedback
  - Uses theme color (#4a90e2) with smooth gradient effect
  - Automatically hides when buffering completes
  - Provides clear visual feedback during track loading and seeking

- **Cover Art Loading Animation**: Added loading indicator in nano mode cover art area
  - Spinning circle animation appears when URL is loading
  - Only displays during active URL loading (not continuously)
  - Automatically hides when page finishes loading or cover art is loaded
  - Matches main loading overlay style with #1da0c3 color scheme
  - Provides visual feedback that a new album is being loaded

### 📝 Technical Details

**Update System Changes:**
- Modified `check_launcher_update()` to show dialog instead of auto-downloading
- Updated `show_launcher_update_dialog()` to open browser to release page
- Added `release_url` field to `launcher_manifest.json` for GitHub release links
- Maintained backwards compatibility with existing manifest structure

**Button Styling:**
- Added global `QPushButton:focus` and `QPushButton:pressed` styles
- Added global `QToolButton:focus` and `QToolButton:pressed` styles
- Updated all individual button stylesheets to include focus/pressed states
- Used `outline: none` and `border: none` to remove focus indicators

**Nano Mode Animations:**
- Created `AnimatedPlayButton` class with custom `paintEvent()` for buffering border
- Created `CoverArtLoadingWidget` class for cover art loading indicator
- Implemented proper state management to show/hide animations based on loading state
- Added error handling to ensure animations hide even if cover art fails to load
- Integrated with existing URL loading system for seamless user experience

---

## [1.0.1] - 2024-12-XX

### 🐛 Bug Fixes & Reliability Improvements

Focused on first-launch stability and improving the `.exe` launcher experience.

### Fixed
- **First Launch Reliability**
  - Image viewer, mini mode, and autohide now initialize correctly on first use
  - Improved JavaScript injection timing with DOM readiness checks and retries
  - CSS injection delayed on first load to prevent race conditions
  - Welcome screen no longer interferes with initialization

- **Image Viewer**
  - Fixed crash caused by horizontal scrollbar interaction
  - Improved modal creation with verification and retry logic

- **`.exe` Launcher**
  - Added user-friendly crash and error dialogs with logging
  - Removed extra scrollbars in embedded web view
  - Fixed extraction of app logo and AutoHotkey hotkey files

This release significantly improves stability on first launch and ensures key features work reliably right away.

## [1.0.0] - 2024-12-XX

### 🎉 Initial Public Release

**Bandcamp Player v1.0.0** marks the first stable public release of this standalone desktop application for streaming music from Bandcamp. This release represents a complete, production-ready player with comprehensive features for playlist management, multiple viewing modes, keyboard controls, and seamless integration with Bandcamp's web interface.

### What is Bandcamp Player?

Bandcamp Player is a lightweight desktop application that embeds Bandcamp's web interface directly into a compact, always-on-top window. Instead of building a custom player from scratch, it leverages Bandcamp's native mobile interface and enhances it with JavaScript and CSS injection to provide a desktop-optimized experience.

**Key Philosophy:** By embedding Bandcamp's actual web interface, the application benefits from:
- Native Bandcamp experience with full access to artwork, metadata, and features
- Automatic compatibility with Bandcamp's UI updates
- No API dependencies or reverse engineering required
- Complete feature parity with Bandcamp's web player

### ✨ Complete Feature Set

#### 🎵 Core Playback Features
- **Bandcamp Integration**: Direct playback of albums and tracks from any Bandcamp URL
- **Mobile Interface**: Uses Bandcamp's mobile layout for optimal compact display
- **URL Management**: Load URLs via address bar, drag-and-drop, or playlist
- **URL Normalization**: Automatic URL cleaning and redirect resolution
- **Metadata Extraction**: Extracts artist, album, and track information from page DOM
- **Autoplay Support**: Bypasses browser autoplay restrictions for seamless playback
- **End-of-Track Detection**: Intelligent detection of track completion with early switching
- **Playback Monitoring**: Real-time JavaScript-based monitoring of audio element state

#### 📋 Advanced Playlist Management
- **Playlist Sidebar**: Integrated PotPlayer-style sidebar playlist widget
- **Multiple Add Methods**: Add items via button, drag-and-drop, or paste
- **Multi-Select Support**: 
  - Ctrl+click for individual selection
  - Shift+click for range selection
  - Extended selection mode
- **Keyboard Shortcuts**:
  - `Delete`: Remove selected items
  - `Ctrl+C`: Copy selected URLs to clipboard
  - `Ctrl+X`: Cut selected items (copy and delete)
  - `Ctrl+V`: Paste URLs from clipboard
  - `Ctrl+Z`: Undo last change
  - `Shift+Ctrl+Z`: Redo last undone change
- **Context Menu**: Adaptive context menu for single or multiple selections
- **Undo/Redo System**: Full undo/redo history for all playlist operations (50 state limit)
- **Playlist Persistence**: Automatic save/restore of playlist and metadata
- **Current Item Highlighting**: Visual indication of currently playing album
- **Resizable Playlist**: Drag to resize height (100-600px range)
- **Minimizable Playlist**: Collapse to title bar only
- **State Persistence**: Remembers visibility, height, and minimized state
- **Next/Previous Buttons**: Quick navigation buttons in playlist title bar
- **Custom Scrollbars**: Beautiful custom-styled scrollbars matching app theme
- **Metadata Display**: Shows "Artist - Album" format with proper capitalization
- **Text Truncation**: Long titles truncated with ellipsis to prevent overflow

#### 🎮 Playback Controls
- **Repeat Mode**: Toggle to automatically play next album when current finishes
- **Shuffle Mode**: Toggle to load random albums when switching
- **Automatic Playback**: Auto-starts first track when album loads
- **Smart Transitions**: Switches albums 2 seconds before track ends for smoother playback
- **Single Track Support**: Special handling for single track pages
- **Settings Persistence**: All playback settings saved across sessions

#### 🎨 Multiple View Modes
- **Regular Mode**: Standard compact interface with all features
- **Mini Mode**: Ultra-compact single-track view with auto-hide player
- **Micro Mode**: Smallest possible player view with dynamic resizing
- **Nano Mode**: Ultra-compact floating player that appears when minimized
- **Compact Mode**: Hides non-essential elements for minimal interface
- **Bandcamp Mode**: Hides Bandcamp-specific UI elements (sticky player, headers, etc.)
- **Dark Mode**: Beautiful dark theme throughout the application
- **Frameless Mode**: Window without system title bar (custom title bar)
- **Always On Top**: Keep window above other applications

#### ⌨️ Keyboard & Media Controls
- **Full Keyboard Support**: Complete keyboard control for all playback functions
- **Media Key Support**: Use keyboard media keys to control playback (Windows)
- **Custom Shortcuts**: Play, pause, next, previous, volume, and more
- **Global Hotkeys**: Optional AutoHotkey script for global hotkey support

#### 🖼️ UI/UX Features
- **Custom Title Bar**: Custom title bar for frameless mode with window controls
- **Loading Overlay**: Animated loading overlay during page loads
- **Fade Animations**: Smooth fade-in/fade-out transitions
- **Rounded Corners**: Rounded window corners in frameless mode
- **Auto-hide Address Bar**: Address bar fades out when not in use
- **Window Geometry Persistence**: Remembers window position and size
- **No Flash on Startup**: Window hidden until geometry is restored
- **Fixed Width**: Window width fixed at 260px (height adjustable)
- **Detachable Playlist**: Detach playlist window for flexible window management

#### 🔧 System Integration
- **System Tray**: Minimize to system tray for background operation
- **Tray Menu**: Context menu with show/hide and quit options
- **Developer Tools**: Built-in web developer tools support
- **Settings Persistence**: All settings saved to `settings.json`
- **Playlist Persistence**: Playlist saved to `playlist.json`
- **Error Handling**: Comprehensive error handling and fallbacks

#### 🚀 Distribution & Updates
- **Standalone Executable**: Available as `.exe` file - simply download and run
- **Self-Contained**: Bundles Python and all dependencies
- **Automatic Updates**: Built-in update checking with user-controlled installation
- **Launcher System**: Self-updating launcher that manages script updates
- **No Installation Required**: Portable application - runs from any directory

#### 🛠️ Technical Features
- **CSS Injection**: Dynamic CSS injection for styling and view modes
- **JavaScript Injection**: Custom JavaScript for playback monitoring and control
- **Event Interception**: Listens for page load, playback state, and track changes
- **DOM Manipulation**: Extracts metadata and manipulates page elements
- **Lazy Loading**: Playlist sidebar lazy-loaded for faster startup
- **Console Logging**: Debug logging for troubleshooting
- **Cross-Platform Ready**: Built on PyQt6 for potential cross-platform support

### 🎯 Technical Architecture

**Core Technologies:**
- **PyQt6**: Modern GUI framework for desktop application
- **PyQt6-WebEngine**: Embedded Chromium browser engine
- **qtawesome**: Icon library with FontAwesome support

**Innovation:**
Instead of building a custom player, Bandcamp Player embeds Bandcamp's mobile page and enhances it through:
1. **JavaScript Injection**: Intercepts events, monitors playback, extracts metadata
2. **CSS Injection**: Styles the page, enables view modes, customizes appearance
3. **Event Handling**: Listens for page loads, playback changes, user interactions
4. **State Management**: Tracks current track, album, playback state across modes

### 📦 Installation & Usage

**For End Users:**
1. Download `BandcampPlayer.exe` from the releases page
2. Run the executable - no installation required
3. The application will automatically check for updates (can be disabled in settings)

**For Developers:**
1. Install Python 3.11.6
2. Install dependencies: `pip install -r requirements.txt`
3. Run: `python launcher.py` or `python bandcamp_pl_gui.py`

### 🔄 What's New Since Alpha

This v1.0.0 release includes all features from the alpha version plus:
- Complete playlist management with undo/redo
- Multiple view modes (Regular, Mini, Micro, Nano)
- Full keyboard and media key support
- Automatic update system
- Standalone executable distribution
- Comprehensive error handling
- System tray integration
- Detachable playlist window
- Image viewer for cover art
- Global hotkey support via AutoHotkey
- Improved first-launch experience
- Optimized JavaScript initialization timing

### 🐛 Known Limitations

- Windows-only executable (Python version works cross-platform)
- Some edge cases may exist for certain Bandcamp page structures
- Error messages could be more user-friendly in some scenarios
- Limited documentation (improvements planned for future releases)

### 🙏 Acknowledgments

This application was built with the goal of providing a better desktop experience for Bandcamp users. Special thanks to the Bandcamp team for creating such a great platform and the PyQt6 community for excellent tooling.

---

## [0.1.0-alpha] - 2024-12-XX

### 🎉 Initial Alpha Release

This was the first alpha release of Bandcamp Player, a standalone mini player for Bandcamp built with PyQt6 and QWebEngineView.

### ✨ Recent Updates

#### Playlist Enhancements
- ✅ **Improved Metadata Display**: Playlist entries now show "Artist - Album" format with proper capitalization extracted from page DOM
- ✅ **Metadata Persistence**: Extracted metadata is automatically saved and restored on app relaunch
- ✅ **Text Truncation**: Long playlist titles are truncated with ellipsis (`...`) to prevent overflow
- ✅ **No Horizontal Scrollbar**: Horizontal scrollbar removed from playlist for cleaner appearance
- ✅ **Full Width When Minimized**: Playlist expands to full width when minimized (no black space)
- ✅ **Next/Previous Album Buttons**: Added ⏪ (previous) and ⏩ (next) album buttons in playlist title bar
- ✅ **Custom Scrollbars**: Beautiful custom-styled scrollbars matching the app theme
- ✅ **Multi-Select Support**: 
  - Ctrl+click for individual selection
  - Shift+click for range selection
  - Extended selection mode enabled
- ✅ **Keyboard Shortcuts**:
  - Delete key: Remove selected items
  - Ctrl+C: Copy selected URLs to clipboard
  - Ctrl+X: Cut selected items (copy and delete)
  - Ctrl+V: Paste URLs from clipboard
  - Ctrl+Z: Undo last change
  - Shift+Ctrl+Z: Redo last undone change
- ✅ **Adaptive Context Menu**: Context menu adapts to single or multiple selections
  - "Load in Player" disabled for multiple selections
  - "Open in Browser" opens all selected URLs
  - "Copy URL(s)" copies all selected URLs
  - "Delete" removes all selected items
  - "Paste URL(s)" option always available
- ✅ **Empty Area Context Menu**: Right-click on empty playlist area shows paste option
- ✅ **Copy Feedback**: Tooltip messages when URLs are copied ("URLs copied", "X item(s) cut")
- ✅ **Undo/Redo System**: 
  - Full undo/redo history for all playlist operations
  - Tracks add, delete, clear, and reorder operations
  - One-step undo/redo (one action at a time)
  - Preserves metadata during undo/redo
  - History limited to 50 states for performance

#### Drag & Drop Improvements
- ✅ **Multiple URL Drag & Drop**: Can drag multiple URLs to playlist (each creates separate entry)
- ✅ **URL Extraction**: Advanced regex-based URL extraction from concatenated text
- ✅ **Single URL in Player**: Main player and address bar only load first valid URL (prevents errors)
- ✅ **Smart URL Processing**: Handles newlines, spaces, and concatenated URLs

#### UI/UX Fixes
- ✅ **Fixed Player Padding**: Restored proper spacing around player elements in regular mode
- ✅ **Fixed Dark Block Issue**: Resolved dark grey block appearing above playlist after autoplay
- ✅ **Fixed Clear Playlist Modal**: Dark theme styling for readable text on Windows 10
- ✅ **Fixed Playlist Title Bar**: Title bar width constrained, buttons always visible
- ✅ **Minimize Button Icon**: Minimize button changes to maximize icon (□) when playlist is minimized
- ✅ **Fixed "Add URLs" Dialog**: Transparent background for better readability on Windows 10
- ✅ **Dark Mode Menus**: Settings menu and system tray menu styled in dark mode

#### Player Improvements
- ✅ **Carousel Fix**: Fixed broken carousel in Bandcamp mode
- ✅ **Player Positioning**: Improved CSS rules to prevent incorrect absolute positioning

---

## Features

### Core Functionality
- ✅ **Bandcamp Playback**: Play albums and tracks from Bandcamp
- ✅ **Web Engine Integration**: Uses QWebEngineView to display Bandcamp's web player
- ✅ **Mobile User Agent**: Configured to use mobile Bandcamp interface for compact display
- ✅ **URL Loading**: Load Bandcamp URLs via address bar or drag-and-drop
- ✅ **URL Normalization**: Automatic URL cleaning and redirect resolution
- ✅ **Title Extraction**: Extracts artist and album names from URLs and page content

### Playlist Management
- ✅ **Playlist Sidebar**: Integrated sidebar playlist widget (PotPlayer-style)
- ✅ **Add to Playlist**: Add albums/tracks to playlist via button or drag-and-drop
- ✅ **Clear Playlist**: Remove all items from playlist
- ✅ **Playlist Persistence**: Playlist saved to `playlist.json` and restored on startup
- ✅ **Current Item Highlighting**: 
  - Blue background with white text for currently displayed album
  - Light gray highlight for user-selected items
- ✅ **Playlist Item Selection**: Click items to select, double-click to load
- ✅ **Playlist Resizing**: Drag to resize playlist height (100-600px range)
- ✅ **Playlist Minimize**: Minimize playlist to title bar only
- ✅ **Playlist State Persistence**: Remembers visibility, height, and minimized state

### Playback Controls
- ✅ **Repeat Mode**: Toggle repeat on/off
  - When ON: Automatically plays next album when current album finishes
  - Settings persist across sessions
- ✅ **Shuffle Mode**: Toggle shuffle on/off
  - When ON: Loads random album when switching albums
  - Settings persist across sessions
- ✅ **Automatic Playback**: 
  - Automatically starts playing first track when album loads (if repeat is on)
  - Works for both albums and singles
  - Bypasses browser autoplay restrictions
- ✅ **End-of-Track Detection**: 
  - Detects when album/track finishes playing
  - Switches to next album 2 seconds before last track ends (smoother transitions)
  - Works for both albums and singles
- ✅ **Playback Monitoring**: JavaScript-based monitoring of audio element state

### Display Modes
- ✅ **Compact Mode**: Hides non-essential elements for minimal interface
- ✅ **Dark Mode**: Dark theme styling
- ✅ **Bandcamp Mode**: Hides Bandcamp-specific UI elements (sticky player, headers, etc.)
- ✅ **Mini Mode**: Ultra-compact single-track view
- ✅ **Micro Mode**: Smallest possible player view with dynamic resizing
- ✅ **Frameless Mode**: Window without system title bar (custom title bar)
- ✅ **Always On Top**: Keep window above other applications
- ✅ **Auto-hide Address Bar**: Address bar fades out when not in use

### UI/UX Features
- ✅ **Custom Title Bar**: Custom title bar for frameless mode with window controls
- ✅ **Loading Overlay**: Animated loading overlay during page loads
- ✅ **Fade Animations**: Smooth fade-in/fade-out transitions
- ✅ **Rounded Corners**: Rounded window corners in frameless mode
- ✅ **Fixed Width**: Window width fixed at 260px (height adjustable)
- ✅ **Window Geometry Persistence**: Remembers window position and size
- ✅ **No Flash on Startup**: Window hidden until geometry is restored (prevents flash)

### System Integration
- ✅ **System Tray**: Minimize to system tray
- ✅ **Tray Menu**: Context menu with show/hide and quit options
- ✅ **Developer Tools**: Built-in web developer tools support
- ✅ **Settings Persistence**: All settings saved to `settings.json`

### Technical Features
- ✅ **CSS Injection**: Dynamic CSS injection for styling modes
- ✅ **JavaScript Injection**: Custom JavaScript for playback monitoring and control
- ✅ **Autoplay Bypass**: Disabled `PlaybackRequiresUserGesture` for programmatic playback
- ✅ **Lazy Loading**: Playlist sidebar lazy-loaded for faster startup
- ✅ **Error Handling**: Basic error handling and fallbacks
- ✅ **Console Logging**: Debug logging for troubleshooting

---

## Major Milestones

### 🎯 Milestone 1: Core Playback (Foundation)
- Basic Bandcamp URL loading
- Web engine integration
- Mobile user agent configuration
- Initial UI layout

### 🎯 Milestone 2: Playlist System
- Playlist sidebar implementation
- Add/clear functionality
- Playlist persistence
- Current item highlighting

### 🎯 Milestone 3: Display Modes
- Compact mode
- Dark mode
- Bandcamp mode
- Mini/Micro modes
- Frameless mode

### 🎯 Milestone 4: Autoplay Functionality ⭐
- **Autoplay Restriction Bypass**: Disabled `PlaybackRequiresUserGesture` setting
- **Automatic Track Loading**: Auto-clicks first track when album loads
- **Direct Audio Play**: Uses `audioElement.play()` for programmatic playback
- **Loading Overlay Integration**: Triggers autoplay when overlay finishes
- **Single Track Support**: Special handling for single track pages
- **Album Transition**: Automatically loads and plays next album when current finishes

### 🎯 Milestone 5: Smart Playback Detection
- **End-of-Track Detection**: JavaScript monitoring of audio element
- **Early Album Switching**: Switches albums 2 seconds before track ends
- **Single Track Detection**: Special logic for single track pages
- **Tracklist Parsing**: Intelligent detection of last track in album
- **Fallback Detection**: Multiple methods to detect track end

### 🎯 Milestone 6: Repeat & Shuffle
- Repeat mode toggle (on/off)
- Shuffle mode toggle (on/off)
- Settings persistence
- Visual feedback (blue outline when enabled)

### 🎯 Milestone 7: UI Polish
- Custom title bar
- Loading overlay with animations
- Playlist highlighting (current + selected)
- Window flash prevention
- Smooth transitions

---

## Known Issues / Limitations

- Edge cases may still exist for certain Bandcamp page structures
- Some browser security restrictions may still apply in edge cases
- Error messages could be more user-friendly
- No update mechanism yet
- Limited documentation

---

## Future Enhancements (Planned)

- [ ] Better error handling and user feedback
- [x] Keyboard shortcuts (✅ Implemented: Delete, Ctrl+C, Ctrl+X, Ctrl+V, Ctrl+Z, Shift+Ctrl+Z)
- [x] Playlist reordering (drag-and-drop) (✅ Implemented)
- [ ] Playlist import/export
- [ ] More display customization options
- [ ] Update mechanism
- [ ] About dialog with version info
- [ ] Help/documentation
- [ ] Additional playback modes (repeat one track, repeat one album)

---

## Version History

- **0.1.0-alpha**: Initial alpha release with core features and autoplay functionality

---

## Notes

- This changelog will be updated with each new version
- Major milestones represent significant feature completions
- Features are marked as complete (✅) or planned ([ ])

