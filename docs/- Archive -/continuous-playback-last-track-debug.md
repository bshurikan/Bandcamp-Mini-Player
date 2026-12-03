# Continuous playback: rare “last track did not advance” case

## Symptom

With **repeat off** and **continuous playback** on, playback sometimes stays on the current release after the **last track** ends instead of loading the **next album** from the playlist. Observed occasionally on **single-track** (or very short) releases; the same URL can succeed on a later play.

There is no Python log line `Repeat Off + continuous playback: Loading next album` when the failure happens, because that path only runs after `window.bandcampAlbumFinished` is observed by the main window’s polling.

## Why it is hard to reproduce

End-of-album detection is intentionally **heuristic**: it combines in-page `timeupdate` rules, an `ended` handler, a **2 s** deferred check (`handleTrackEnd`), title / “is something still playing?” guards, minimum play duration checks, shuffle/repeat mode branches, and Python polling on a **~1 s** interval (`PLAYBACK_CHECK_INTERVAL` in `modules/app_constants.py`). Any one-off mismatch (Bandcamp UI flicker, odd `duration` / `currentTime` at `ended`, debounced duplicate end events, or shuffle-index edge cases) can skip arming `bandcampAlbumFinished` once without indicating a bug in the playlist itself.

Because of that, a **full behavioral patch** was deferred until failures are better characterized or become frequent. See discussion in the project chat (April 2026).

## Debug addition (implemented)

### 1. Tagged console lines → Python `DEBUG`

`BandcampOnlyWebEnginePage` in `modules/player_window.py` overrides `javaScriptConsoleMessage`. Any `console.log` message that starts with the literal prefix:

```text
__BP_DEBUG__
```

is forwarded to:

```text
logger.debug("[playback-js] …")
```

**only** when `logger.isEnabledFor(logging.DEBUG)` is true, so default **INFO** console runs are unchanged.

### 2. Extra diagnostics in `handleTrackEnd` (+2 s / +4 s)

In the same file, `_get_handle_track_end_js()` builds the `handleTrackEnd` function injected into the Bandcamp page. After the existing **+2 s** `setTimeout` logic (and inside the **+4 s** nested timeout where applicable), the script emits `__BP_DEBUG__` lines when:

- **Repeat is off** (`bandcampRepeatMode === 0`) and **shuffle is not Super Shuffle** (`bandcampShuffleMode !== 3`),
- `isLastTrack()` is true and `bandcampAlbumFinished` is still false,

with reasons such as:

- **Treated as continued playback**: `trackChanged` or `isPlaying` with title hints.
- **Short / untrusted end**: `trackActuallyPlayed === false` with `duration` / `currentTime` captured when `ended` fired.
- **+4 s nested path**: last track + played, album flag still false, with `stillNoNewTrack` / `stillSameTitle` booleans.

These lines are meant to explain *why* the deferred path did not arm `bandcampAlbumFinished` on that run.

## How to use this when investigating

1. Start the app with **DEBUG** logging (e.g. **Debug launcher** if your setup maps that to `DEBUG` on the player logger).
2. Reproduce or wait for a miss.
3. Search the log for **`[playback-js]`** (or the substring **`handleTrackEnd+2s`** / **`handleTrackEnd+4s`**).

If nothing appears, the miss may be elsewhere (e.g. flag cleared before poll, shuffle-tracks guard in Python, or `timeupdate` never firing). In that case, widen logging temporarily or add another tagged site.

## Code references

| Area | Location |
|------|-----------|
| Console → Python DEBUG bridge | `BandcampOnlyWebEnginePage.javaScriptConsoleMessage` in `modules/player_window.py` |
| Deferred end-of-track logic and `__BP_DEBUG__` emits | `_get_handle_track_end_js()` in `modules/player_window.py` |
| Poll for `bandcampAlbumFinished` / next album | `check_playback_finished` and `_handle_album_finished` in `modules/player_window.py` |
| Playback poll interval | `PLAYBACK_CHECK_INTERVAL` in `modules/app_constants.py` |

## Extending the same pattern

To log other in-page conditions at DEBUG without spamming INFO, use:

```javascript
console.log('__BP_DEBUG__[your-tag] message…');
```

Keep messages **one line** where possible so log aggregation stays readable.
