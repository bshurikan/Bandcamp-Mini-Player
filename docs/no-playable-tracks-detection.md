# No Playable Tracks: Detection and Probe Logic

This document describes **how the app decides** that a Bandcamp page has nothing to play, and how that decision avoids false positives on playable singles while still catching real unplayable content (pre-orders, purchase-only, etc.).

For what happens **after** the dialog is shown (play-button block when the user clicks **No**), see [`no-playable-tracks-play-block.md`](no-playable-tracks-play-block.md).

For autoplay retry timing and reload failsafe, see [`autoplay-reload-failsafe-micro-chrome-entry.md`](autoplay-reload-failsafe-micro-chrome-entry.md).

---

## Problem (2026-07)

The app probes the loaded Bandcamp page ~4.5 s after autoplay to decide whether to show **"Nothing to Play Yet"**. For a long time this logic oscillated:

| Symptom | Cause |
|--------|--------|
| **False dialog** on playable `/track/` singles at startup | DOM probe reported `playable === 0` even though `TralbumData` had a real stream |
| **Missed dialog** on pre-order albums | Over-correcting by trusting Tralbum metadata when the DOM tracklist already showed disabled rows |

The root issue: **one signal (`getPlayableTracks()` DOM count) was used for both album and single pages**, but Bandcamp’s Vue `/track/` layout often has **no classic `#tracklist` `.play_status` rows** while the inline player + Tralbum still stream fine.

---

## Definitive rule: page-type-specific evidence

### Album pages (`/album/`)

**DOM tracklist is authoritative when populated.**

Show the dialog when:

- `#tracklist` has rows and **none** are playable (`total > 0 && playable === 0`), e.g. pre-order rows with `.play_status.disabled`
- `window.__bandcampNoPlayableTracks` is set
- Tralbum loaded, tracks listed, but **`tralbum_stream_count === 0`** (no `file` / `streaming` on any `trackinfo` entry)
- Purchase-only / placeholder duration (`00:01`), stream errors, etc.

Do **not** trust Tralbum stream count over a populated DOM that says every row is disabled. Pre-order albums may list tracks in `TralbumData` with metadata durations while streams are not yet available.

**Example (works):** [Tsuzumi pre-order](https://shamanictales.bandcamp.com/album/tsuzumi) — log shows:

```
No playable tracks: showing dialog (track_page=False track_unplayable=False tralbum_loaded=True streams=2 ...)
```

`no_album_playable` from DOM; `track_unplayable=False`.

### Single / track pages (`/track/`)

**Tralbum stream metadata is authoritative when present.**

Treat as **playable** when:

- `tralbum_loaded` and `tralbum_stream_count > 0` (`bpTralbumTrackHasStream()` true on any `trackinfo` row)

Treat as **unplayable** only with **positive** evidence:

- `tralbum_stream_count === 0` (with Tralbum loaded)
- `.play_status.disabled` on the track page
- `00:01` purchase-only duration, `stream_error`, `__bandcampNoPlayableTracks`
- Tracklist extract marks placeholder / purchase-only duration (Python-side sticky flags)

Do **not** mark unplayable from **`total > 0 && playable === 0` alone** when Tralbum reports streams — the DOM probe is unreliable on `/track/` pages.

**Example (works):** playable single at startup — autoplay runs, deferred play fires, **no** `No playable tracks` log line.

---

## JavaScript probe (`_get_autoplay_probe_js`)

Location: `modules/player_window.py` (built on `_get_playable_tracks_helper_js()`).

Returns a dict including:

| Field | Meaning |
|-------|---------|
| `is_track_page` | URL contains `/track/` |
| `total_tracks` | DOM tracklist row count (or Tralbum `trackinfo.length` fallback) |
| `playable_album_tracks` | `getPlayableTracks().length` |
| `tralbum_stream_count` | Tracks in `TralbumData.trackinfo` with `file` or `streaming` |
| `track_unplayable` / `track_unplayable_confirmed` | Single-page unplayable (strict rules above) |
| `no_album_playable` | Album-level unplayable (includes `total > 0 && playable === 0`) |
| `page_data_pending` | Page not ready to judge (blank load, missing Tralbum + UI) |
| `playing` / `had_playback` | Autoplay actually started |

### Tralbum fallback (fixed 2026-07-09)

When `playable === 0` but `tralbumStreamCount > 0`:

- **`/track/`:** set `playable = tralbumStreamCount` (DOM ignored for playability count).
- **`/album/`:** only apply when the DOM tracklist is **empty** (`!#tracklist` or zero row roots). If rows exist, DOM disabled state wins (pre-order).

Previous bug: code set `total` from Tralbum first, then required `total === 0` for the fallback — so singles with `total === 1` and `playable === 0` never got the boost and were falsely marked unplayable.

### Track-page unplayable guard

```javascript
} else if (total > 0 && playable === 0) {
    if (!(tralbumLoaded && tralbumStreamCount > 0)) {
        trackUnplayableConfirmed = true;
    }
}
```

---

## Python gating (`modules/player_window.py`)

Helpers added/refined 2026-07-09:

| Symbol | Role |
|--------|------|
| `_probe_tralbum_stream_count(r)` | Safe int from probe dict |
| `_probe_dom_says_no_playable(r)` | `total_tracks > 0 && playable_album_tracks === 0` |
| `_track_page_tralbum_streams_override_dom_unplayable(r)` | `/track/` + Tralbum loaded + streams > 0 |
| `_no_playable_probe_strong_signal(r)` | Signals safe to show dialog without extra age grace |
| `_no_playable_probe_indicates_dialog(r, ...)` | Final `(should_show, is_track_page)` |
| `_try_show_no_playable_tracks_dialog_from_probe(r, ...)` | Shows dialog once per load |

**Strong signal rules:**

- DOM “no playable” → strong for **albums**; **not** strong for `/track/` when Tralbum has streams.
- Bare `track_unplayable` → **not** strong when `/track/` + Tralbum streams (unless purchase-only, stream error, etc.).

**Autoplay retry (`_maybe_retry_autoplay`, ~4.5 s after autoplay):**

- If `/track/` has Tralbum streams and no stream error → **skip** early no-playable dialog; fall through to one autoplay retry and later stuck-spinner / reload failsafe path.
- Log: `Autoplay retry probe: /track/ has N Tralbum stream(s); deferring no-playable dialog to autoplay retry`

**Dialog suppression when playback confirmed:**

- `_autoplay_probe_result_indicates_playing` / `_autoplay_playback_confirmed_this_load` block the dialog if audio actually started (including after deferred play).

---

## Timing

| Timer | Delay | Handler |
|-------|-------|---------|
| `_autoplay_retry_check_timer` | 4500 ms | `_maybe_retry_autoplay` — probe + optional retry |
| `_autoplay_stuck_clear_timer` | 5500 ms after retry | `_clear_autoplay_spinner_if_still_not_playing` |
| `_NO_PLAYABLE_MIN_PAGE_AGE_SEC` | 2.5 s | Minimum page age before showing dialog (unless strong signal) |
| `_NO_PLAYABLE_SINGLE_PROBE_DEFER_MS` | 2500 ms | Defer tracklist-extract unplayable confirmation |

Bandcamp often defers `HTML5Player` play 2–3 s after our click (`Play event was deferred; simulating it now...`). The `/track/` + Tralbum defer avoids deciding “unplayable” during that window.

---

## Tracklist extract path (Python)

`_on_tracklist_extract_unplayable(tracks)` in `player_window.py` is called from `player_widgets.py` after the Qt tracklist is built.

- Singles with valid duration / `isPlayable` → early return (no probe scheduled).
- Singles with placeholder duration → sticky `_tracklist_duration_placeholder_this_load` → dialog after confirm probe.
- Albums with all rows unplayable → `_tracklist_indicates_unplayable_this_load` → dialog.

This path is **orthogonal** to the autoplay probe; both must agree with the page-type rules above.

---

## Debugging from logs

**False positive (old bug):**

```
No playable tracks: showing dialog (track_page=True track_unplayable=True tralbum_loaded=True streams=1 ...)
```

**Playable single (fixed):** no such line; look for `phase=playing`, `auto_play_first_track`, optional deferred play Qt line.

**Pre-order album (correct):**

```
No playable tracks: showing dialog (track_page=False track_unplayable=False tralbum_loaded=True streams=N ...)
```

**Deferred single (fixed):**

```
Autoplay retry probe: /track/ has N Tralbum stream(s); deferring no-playable dialog to autoplay retry
```

```
No playable probe: track_unplayable ignored — Tralbum reports N stream(s)
```

---

## Regression checklist

1. **Startup single with stream** (e.g. Pizza Hotline `/track/…`) — plays, no dialog.
2. **Navigate to another single** — same; URL canonicalization (`/track/foo-bar` → `/track/foo`) must not false-trigger.
3. **Pre-order album** (e.g. [Tsuzumi](https://shamanictales.bandcamp.com/album/tsuzumi)) — dialog after autoplay cannot start; `track_page=False`.
4. **Normal album** — plays first track; no dialog.
5. **Purchase-only / 00:01 single** — dialog when appropriate (Tralbum streams = 0 or placeholder flags).

---

## Related code

- `modules/player_window.py` — `_get_autoplay_probe_js`, `_no_playable_probe_*`, `_maybe_retry_autoplay`, `_on_tracklist_extract_unplayable`
- `modules/player_widgets.py` — tracklist `isPlayable` / duration placeholder handling; calls `_on_tracklist_extract_unplayable`
- `docs/DESKTOP_BANDCAMP_WIRING.md` — DOM selectors for playable rows (album-oriented)

---

*Last updated: 2026-07-09 (dual-evidence probe fix for `/track/` vs `/album/` pages).*
