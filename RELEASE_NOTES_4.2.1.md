# v4.2.1 — Following Digest, Performance & Bandcamp Mini Player

Since **v4.2.0 (Native Playback)** this build adds Following Digest, a large performance pass on album navigation / theming / idle work, Client Challenge reliability fixes, playlist nest polish, and the open-source **Bandcamp Mini Player** rebrand.

## Updating

- **Recommended:** run Setup (`BandcampMiniPlayer-Setup-4.2.1.exe`), or extract the Update ZIP over your existing app folder.
- Settings, playlists, and library are preserved.
- If you already have **4.2.0**, the in-app updater can apply the Update ZIP once this release is published.

## Highlights

### 1. Following Digest
Browse new releases from artists and labels you follow in a modeless popup (Preview / Add / Wishlist), with a refreshable dig playlist, **show-on-startup on by default** (untick to opt out), and a temporary **Previewing** section in the playlist while you sample a release.

### 2. Performance (album nav, theme, idle)
Focused pass after 4.2.0 so navigating albums and using Digest Preview feel snappier:
- Two-phase album theme (chrome + player mid-load; playlist QSS after autoplay)
- Less duplicate stylesheet polish; only the visible player surface is themed
- Cover-wait / facet rebuilds no longer block loads the way they used to
- Digest paint freeze + deferred playlist mirroring while Preview loads
- Leaner idle when playlist search is off (no enrich helper / fat LibraryIndex warm)
- Off-process spinner stays glued while dragging; IV GL probe yields during loads

### 3. Client Challenge reliability
Native HTTP (metadata, streams, fan / wishlist) uses pinned Chrome TLS profiles so Bandcamp challenge pages no longer break playback or make login look expired ~1h after sign-in.

### 4. Open source — Bandcamp Mini Player
MIT license on GitHub. AppData migrates from the previous product-name folders automatically. The UI says **Bandcamp Mini Player**; the packaged exe name is unchanged this release for seamless upgrades.

### 5. Playlist nest & house chrome
Nested playing-album tracks on the Albums tab, Sort Album List, soft-fill hover/checked chrome, and a pile of nest / Preview / scroll fixes (wrong-album nests, Digest-close collapsing the real nest, pin-to-top jumps, `/track/` ↔ `/album/` flash). Digest **Previewing** survives app restart when that release was last played, without the header flash on reapply.

## Changelog (vs 4.2.0)

### Added
- Following Digest popup + New from Following dig playlist
- Digest Preview mini tracklist + temporary Previewing playlist section
- Open source (MIT), AppData migration, Bandcamp Mini Player rebrand
- Sort Album List; Show Playing Album Tracks in List; Open Application Folder

### Performance
- Two-phase album theme + QSS coalesce (fewer roots, skip unchanged sheets, visible-mode only)
- Cover-wait URL normalize; deferred facet prewarm; suppress all-lists facet while Digest is open
- Search-off idle trim (enrich helper / LibraryIndex / search corpus)
- Digest Preview paint-first load path; freeze Digest during theme; shared metadata memo
- Native idle no longer waits on ghost Chromium loading; IV GL probe yields during URL loads
- Off-process spinner HWND glue while dragging; startup Digest waits for autoplay

### Changed
- Soft-fill house chrome (hover/checked) instead of accent outline rings
- Digest cache / As-of status / cover sizing / wishlist heart persistence
- Playlist scroll stays put when Preview / nest inserts above the viewport
- Nano minimum width 580px; soft nano track-title overlays
- Help / update links → `Bandcamp-Mini-Player` on GitHub

### Fixed
- Client Challenge for metadata/streams **and** fan HTTP (false “logged out”)
- Wrong nest under earlier `/track/` singles; Digest-close collapsing real nest
- Preview pin-to-top jump; `/track/` ↔ `/album/` nest flash / mid-list scroll
- Digest covers staying black; purchase-only tracks clickable; autoplay needing WebEngine
- Native INFO/`.exe` autoplay race (albums buffered but stayed silent; Debug logging had been masking it)
- Rate-limited native resolve: retry once + clear toast (not “No playable data”)
- Digest spinner geometry; album numbering with nested tracks open
- Digest Preview restore across restart + stable Previewing header (no appear/disappear flash)

Full details: see `CHANGELOG.md`.
