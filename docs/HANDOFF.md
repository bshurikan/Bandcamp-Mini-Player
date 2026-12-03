# Beni's Bandcamp Player — Handoff Notes

_Last updated: 2026-06-25. Focus area: enrichment stability, Bandcamp rate-limiting, a pathological "Zalgo" album edge case, and bridging web-engine 429s into the shared cooldown._

This document is a handoff for the next agent / a different machine. It summarizes the current
state of the enrichment + rate-limit work, the most recent changes (the "Zalgo" byte-cap fix), and
the remaining ideas that were deliberately deferred. **No action is required** — the system is in a
good, stable state. The "Outstanding" section is optional follow-up work.

---

## 1. Quick context

The app is a PySide6 / QtWebEngine Bandcamp player. Two independent HTTP clients hit Bandcamp:

1. **The embedded player** — QtWebEngine (real Chromium). Loads full album pages for playback.
2. **Enrichment / prefetch** — plain `urllib` GETs to release HTML and the mobile/info tralbum
   APIs, in `modules/bandcamp_tralbum_prefetch.py`.

They share **nothing** except the user's public IP — which is exactly how an enrichment-triggered
HTTP 429 can poison playback (Bandcamp throttles by IP, server-side). Most of the work below exists
to keep these two clients from competing for the IP rate budget.

---

## 2. Most recent session — the "Zalgo album" edge case (DONE)

**Symptom:** One album — `https://dcellgames.bandcamp.com/album/album` (`ALBUM.` by UNBEATABLE) —
has an album description built from thousands of stacked Unicode combining marks ("Zalgo" text).
This bloats the page payload to multiple megabytes and caused four distinct failures:

1. Enrichment reported "2 failed" forever (the same URL logged twice).
2. No theme palette could be extracted ("No colors found in HTML").
3. The album-info popup was slow and showed "vertical text corruption."
4. The unusual `album/album` slug was suspected (it was a red herring — not the cause).

**Root cause:** the giant payload exceeded **three independent byte/scan caps**, truncating the data
before the useful bits (colors, tralbum JSON) could be parsed.

**Fixes implemented (all bounded, so normal pages are unaffected):**

| Area | File | Change |
|---|---|---|
| Shared bounded reader | `modules/utils.py` | New `read_http_body_capped(response, primary_cap, hard_cap)` — reads `primary_cap`, probes 1 byte for EOF (normal case returns immediately, same cost as before), and only **grows up to `hard_cap`** when the stream genuinely has more. Returns `(bytes, truncated)`. |
| Palette parse window | `modules/utils.py` `_parse_album_colors_from_html` | Scan window widened from a flat 500 KB to **up to a 4 MB ceiling, only when the page is larger** than 500 KB. Constants: `_PALETTE_SCAN_PRIMARY`, `_PALETTE_SCAN_HARD`. |
| Enrichment API JSON | `modules/bandcamp_tralbum_prefetch.py` `_fetch_tralbum_api_json` | Now uses `read_http_body_capped` (primary `_TRALBUM_API_MAX_BYTES` 512 KB → hard `_TRALBUM_API_HARD_BYTES` 8 MB). On decode failure it logs whether the body exceeded the ceiling. **This was the direct cause of the "2 failed."** |
| Release HTML fetch | `modules/bandcamp_tralbum_prefetch.py` `fetch_desktop_release_html` | Now grows 768 KB → 4 MB (`_DESKTOP_HTML_PRIMARY_BYTES` / `_DESKTOP_HTML_HARD_BYTES`). |
| Inline palette fetches | `modules/player_window.py` | Both inline `urllib` palette fetch threads now use `read_http_body_capped` (768 KB → 4 MB). The `QNetworkReply` palette path already read the full body. |
| Zalgo display guard | `modules/widgets.py` | New module-level `_sanitize_popup_text()` called inside the shared `TrackInfoPopup._extract_links_and_format_info()`. Strips combining-mark stacks beyond 2 per base char (keeps legit accents like é/ñ) and hard-caps length at 20 000 chars. Protects **all** info popups at once (album/track/artist). Added `import unicodedata`. |
| Deduped failure log | `modules/playlist.py` (enrichment worker, ~line 1686) | The "could not be enriched" warning now collapses duplicates and annotates multiplicity, e.g. `... (in 2 lists)`. The same album in multiple lists is one task per list — expected, not a bug. |

**Verified working** in the 2026-06-25 07:14 log: the album now parses a real palette
(`bg_main=#000000, accent=#CA6D8A`), enriches cleanly, and the popup renders fast. The oversized
page costs ~1067 ms to fetch+parse (vs ~700 ms normal) — a bounded, one-time, off-UI-thread cost
that only this pathological page pays.

---

## 3. The rate-limit / enrichment epic — confirmed DONE (earlier sessions)

All verified present in the current code:

- **Shared global token-bucket limiter** — `bandcamp_acquire_request_slot` / `_request_bucket` in
  `modules/bandcamp_tralbum_prefetch.py` gates every blocking Bandcamp `urllib` call, capping the
  *combined* steady-state rate (`_REQUEST_BUCKET_RATE` / `_REQUEST_BUCKET_CAPACITY`).
- **Honor `Retry-After` precisely** — `_parse_retry_after` + `bandcamp_note_rate_limit(retry_after=)`
  use the server's value (delta-seconds or HTTP-date), clamped, replacing the old fixed 45 s.
- **Slow pacing for large backfills (~1 req / 2 s)** — `_REQUEST_BUCKET_SLOW_RATE` plus
  `_BACKFILL_SLOW_THRESHOLD` (30) / `_BACKFILL_SLOW_RELEASE` (4) **with hysteresis**, counting the
  piggyback backlog so the tail never bursts. See `player_window.py` ~line 12285.
- **Startup backfill cap / de-prioritization** — slow mode auto-engages when the thumbnail queue is
  deep; pacing re-evaluated on every queue step and piggyback completion.
- **Piggyback bio de-prioritization** — `_schedule_artist_thumb_piggyback` is low-priority and
  folded into the slow-mode backlog count.
- **Cheaper per-album cost** — API-first using cached `band_id`/`tralbum_id`; `item_art_id` + title
  + artist harvested at fan import (direct CDN art, fewer `tralbum_details` calls). HTML is fallback.
- **Interruptible cooldowns** — `should_stop`-aware sleeps; cancel is instant.
- **Resumable / ambient** — persisted progress, tolerant JSON loading (`raw_decode` salvage),
  self-healing playlist files, and a proactive startup integrity sweep.
- **Playback self-heal** — `_maybe_retry_rate_limited_playback_load` re-issues a stalled album load
  once the cooldown passes (capped at 2; abandons if the user navigated away).
- **Web-engine 429s feed the shared cooldown (NEW — was outstanding item 4.1)** — the embedded
  Chromium's 429s are now observed via `BandcampOnlyWebEnginePage.javaScriptConsoleMessage`
  (`_console_message_indicates_bandcamp_429`) and forwarded to
  `bandcamp_note_webengine_rate_limit()` in `bandcamp_tralbum_prefetch.py`. The bridge is now
  **bidirectional**: a playback-triggered 429 makes urllib enrichment/prefetch stand down, not just
  the other way around. Detection is via the console because the interceptor only sees requests (not
  status) and `loadFinished` is a bool. The forward is **debounced to one note per 30 s** so a burst
  of 429 console lines can't re-enter the ×1.5 escalating backoff and over-inflate the pause; since
  the console message carries no `Retry-After`, it seeds the header-less escalating fallback.
  Ping-pong with the playback self-heal is bounded by that retry's existing cap of 2.

Other recent UX work also shipped: enrichment progress dialog (live theming, accent-colored
"Album X of Y", movable minimized badge `_EnrichMinimizedBadge`), faster cancel confirmation, and a
fix for the "Follow Artist" mailing-list popup in Nano mode (now bounded polling via
`getComputedStyle`, and correctly suppressed on *unfollow*).

---

## 4. Outstanding / deferred ideas (OPTIONAL — discuss before doing)

In rough priority. Nothing here is fixing a live problem; the system is stable.

### 4.1 Web-engine 429s don't feed the shared cooldown — ✅ DONE (2026-06-25)
Implemented; see §3 "Web-engine 429s feed the shared cooldown." The bridge is now bidirectional and
debounced. No further action.

### 4.2 Temporal separation — "never enrich while audio is actively playing"
`enrichment_should_yield()` (`player_window.py` ~line 26739) currently yields only while
`is_loading` or during a short post-load settle window (`_enrichment_yield_until`) — i.e. on
*navigation*, not during steady-state playback. So enrichment still trickles while you listen.
- This was the **big lever** before the token bucket landed; now largely moot.
- **Priority: low / conditional** — revisit only if 429s resurface.

### 4.3 "Artist-facet re-download issue" — ✅ CLOSED (2026-06-25)
Confirmed resolved by the import/metadata rework. A fresh session after the artist-bio thumbs had
finished downloading showed no redundant re-downloading: album thumbs resolved entirely from local
cache (`[Thumbnails] Batch local resolve done: local=110 network_queued=0`) and the artist-thumb
backfill skipped every entry as already-present (`[Artist thumb] Session backfill: nothing to queue
(skipped=110)`). The skip-if-cached guard is `_session_entry_has_artist_thumb` in
`_run_playlist_artist_thumb_backfill` (`player_window.py`). No further action.

---

## 5. Key files & landmarks for the next agent

- `modules/bandcamp_tralbum_prefetch.py` — all blocking Bandcamp HTTP, the token bucket, rate-limit
  state (`_rate_limit_until`, `bandcamp_note_rate_limit`, `bandcamp_rate_limited`), `Retry-After`
  parsing, and the byte-cap constants.
- `modules/utils.py` — `read_http_body_capped`, `_parse_album_colors_from_html` (palette regex),
  and a second `urllib` retry/`Retry-After` helper used by other fetchers.
- `modules/player_window.py` — backfill pacing / slow-mode (`_BACKFILL_SLOW_*`, ~line 12285),
  `enrichment_should_yield` / playback self-heal (~line 26739), inline palette fetch threads,
  album-info popup JS extraction.
- `modules/playlist.py` — `_PlaylistSearchEnrichWorker` (the enrichment worker + failed-URL log),
  `collect_search_enrichment_tasks` (one task per (list, url) — explains "duplicate" failures),
  playlist load/heal.
- `modules/widgets.py` — `TrackInfoPopup`, `_extract_links_and_format_info`, `_sanitize_popup_text`.

---

## 6. Environment notes / gotchas

- **Shell is unreliable in this workspace.** The PowerShell wrapper fails to parse its own base64
  launcher (`ParserError ... ps-script ... line 34`), so `python -m py_compile`, `git`, etc. error
  out before your command runs. **Rely on the editor's lint/diagnostics** (`ReadLints`) to validate
  edits — it parses full files and is the trustworthy signal here.
- All "grow on truncation" reads are **hard-bounded** — by design no single response can consume
  unbounded memory. If you raise a ceiling, keep that invariant.
- The `_parse_album_colors_from_html` widened scan runs multiple regexes over up to `head` bytes; for
  the rare multi-MB page that's a one-time, off-UI-thread cost. Don't make it unbounded.

---

## 7. TL;DR

Enrichment is stable, paced by a shared token bucket, honors `Retry-After`, stands down on backlogs,
is cancellable/minimizable, and now survives pathological "Zalgo" pages. The previously-outstanding
**4.1** (feed web-engine 429s into the shared cooldown) is now **done** — the 429 bridge is
bidirectional and debounced. **4.3** (artist-facet re-download) is **closed** — verified no redundant
re-downloading in a fresh session. The only remaining item is **4.2** (temporal separation during
active playback), which is low-priority/conditional and largely moot post-token-bucket. Good place to
pause.
