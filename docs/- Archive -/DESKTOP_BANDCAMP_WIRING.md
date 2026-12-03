# Desktop Bandcamp wiring

The app’s Qt UI is painted on top of a hidden WebEngine view that loads Bandcamp. All controls, metadata, and tracklist logic depend on DOM selectors and JS that were originally written for **mobile** Bandcamp. When the player uses the **desktop** layout (e.g. after sharing the fan profile for login), those selectors no longer match and the player can’t find the tracklist, cover art, or control playback.

This doc summarizes the differences and how the code is wired for **desktop-first** (with mobile fallbacks).

## Layout differences

| Feature | Mobile | Desktop |
|--------|--------|---------|
| **Tracklist container** | `#tracklist` (often a list wrapper) | `table.track_list` or `.track_list` (table) |
| **Track row** | `li.track` (list item), may have `.playable`, `.info` | `tr` (table row), often with `.title-col`, `.time-col`, `.play-col` |
| **Track number** | `data-num` on `li` | Row index or `data-track-number` on `tr` |
| **Playable** | `.playable` / `.has-audio`, `.info` with `click: playTrack` | `.play_status` (no `.disabled`) in `.play-col`, or row has `a[href*="/track/"]` |
| **Cover art** | `#tralbum-art-carousel` + `.carousel-item.active img` | `#tralbumArt` or `.tralbumArt` or `a.popupImage img`; fallback `meta[property="og:image"]` |
| **Player** | `#player` (same) | `#player` (same) |
| **Current track in list** | `li.track.playing` / `li.track.current` | `tr.playing` / `tr.current` |
| **Click to load track** | Click `.info` div | Click `.title-col a`, or first `a[href*="/track/"]`, or play cell |

## What was changed

1. **Tracklist container**  
   All JS that looks for the tracklist now tries, in order:  
   `#tracklist`, then `table.track_list`, then `.track_list`.  
   If the node is a `TABLE`, track elements are taken as `tbody tr` (or `tr`).

2. **Track elements**  
   Playable-tracks and tracklist UI use a unified set of elements:  
   `li.track`, `tr.track_row_view`, and (when container is a table) all `tr` inside the table.

3. **Playable detection**  
   Existing logic (e.g. `.play_status` not `.disabled`, `.playable` / `.has-audio`) is kept.  
   For desktop rows without those, a row is treated as playable if it contains `a[href*="/track/"]`.

4. **Track number**  
   Resolve by: `data-num` (mobile), `data-track-number` (desktop), or 1-based index in the track list.

5. **Click to play**  
   Order of click targets: `.info` (mobile), then `.title-col a` or `.track-title a`, then first `a[href*="/track/"]` in the row, then the row itself.

6. **Cover art**  
   Order of sources: `#tralbum-art-carousel` (mobile), then `#tralbumArt img`, `.tralbumArt img`, `a.popupImage img`, then `meta[property="og:image"]`.

7. **Current track**  
   Selectors for “current” track include both `li.track.playing` / `li.track.current` and `tr.playing` / `tr.current`.

## Files touched

- **modules/player_window.py**  
  `_get_playable_tracks_helper_js`, cover-art JS, `_get_album_track_play_js`, first/last track checks, audio monitoring, autoplay, next/prev, and any other injected JS that uses `#tracklist` or mobile-only selectors.

- **modules/player_widgets.py**  
  `_update_tracklist` JS (and any other DOM queries for tracks/cover/duration) so the sidebar tracklist works on desktop.

- **modules/nano_player.py**  
  Any JS that assumes `#tracklist` + `li.track` or mobile-only structure; align with the same container + track row + playable rules.

- **modules/playlist.py**  
  Any injected JS that queries tracklist/tracks; use the same desktop + mobile selectors.

## Single webview

The player and fan runner can share one profile (and thus one cookie jar) so login in the fan runner logs the player into Bandcamp. When they share a profile, the player uses the **desktop** UA and layout. Wiring everything to desktop (with mobile fallbacks) keeps one webview usable for both logged-in playback and correct tracklist/art/controls on desktop Bandcamp.

## References

- [Bandcamp album page (desktop)](https://amosroddy.bandcamp.com/album/citizen-sleeper-2-starward-vector-original-soundtrack) – table track list, numbered rows, “buy track” links.
- Bandcamp’s in-page globals (e.g. `TralbumData`, `Player`) are the same on mobile and desktop; only DOM structure and class names differ.
