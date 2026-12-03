# PLAN: Real Audio Analysis for Image Viewer Visualizations

**Status:** **Superseded (2026-05).** Image viewer uses **procedural visualization only**. Live Web Audio and WASAPI experiments were removed. See **`docs/WHY_SIMULATED_VISUALIZATION.md`** for the product/technical explanation.

**Goal:** Feed image viewer visualizations real audio (FFT, waveform, RMS) while **keeping normal Bandcamp playback** — no “viz works, no sound” regressions.

**Related:** `docs/WHY_SIMULATED_VISUALIZATION.md`, `docs/- Archive -/WASAPI_VISUALIZATION_RESEARCH.md`, `CHANGELOG.md` v2.0.1 (historical in-page Web Audio note).

---

## Executive summary

**Yes — real analysis and full playback can coexist.** That is the standard Web Audio pattern. The symptom from an earlier attempt (“reactive viz, no sound”) almost always indicates **incorrect audio graph routing** or **tapping the wrong `<audio>` element**, not a fundamental incompatibility between `AnalyserNode` and playback.

**Recommended primary path:** Option A — in-page Web Audio (`AnalyserNode` on Bandcamp’s real `mediaElem`).

**Fallback:** Procedural viz + **Simulated / Live** status overlay (strict: Live only when non-empty freq/time and analyser signal).

**Out of scope:** WASAPI for image viewer (desktop loopback remains in repo for other experiments only).

---

## Current state (as of 2026-05)

| Layer | State |
|-------|--------|
| **Viz consumer** | `modules/player_widgets.py` — `update_visualization()` polls parent `_get_image_viewer_audio_snapshot(64, 128)`; uses `freq`, `time`, `rms` when `ok` is true; otherwise procedural profiles + variations. |
| **Status UI** | `_viz_audio_source_status_label()` → **Live** vs **Simulated** (when performance/status overlay enabled). |
| **Snapshot API** | `modules/player_window.py` — `_get_image_viewer_audio_snapshot()` **stubbed** (`return {'ok': False}`). |
| **WASAPI** | `_get_wasapi_snapshot()` + `WasapiLoopbackAnalyzer` in `modules/audio_loopback.py` — working path, **not** wired into image viewer snapshot. |
| **Web Audio inject** | Comment in `_setup_web_view_once()` (~7462): analyser script kept for experimentation; **not installed by default**; warns that forcing CORS on `t*.bcbits.com` streams can break playback. |
| **Historical** | v2.0.1 changelog describes in-page Web Audio viz; archive notes say Web Audio was removed after breaking playback on URL load — likely mixed causes (graph, CORS, install timing). |

---

## Options

### Option A — In-page Web Audio (preferred)

Tap Bandcamp’s playback element with `createMediaElementSource` → `AnalyserNode`, expose samples on `window` (e.g. `__bpVizSnapshot`), read from Python on the existing poll (same `{ ok, freq, time, rms }` shape).

| Pros | Cons |
|------|------|
| Follows the **actual** decoded stream in the page | Requires careful one-time injection per media element |
| Works across output devices (Bluetooth, HDMI, etc.) | Must not fight autoplay / page load |
| No “wrong device” loopback issues | `createMediaElementSource` only once per element; track changes need re-bind logic |
| No extra native dependencies | Cross-origin stream + CORS experiments can break **playback** if mishandled |

### Option B — WASAPI loopback (Windows fallback)

Capture the default playback device mix post-output (`_get_wasapi_snapshot()`).

| Pros | Cons |
|------|------|
| Does not touch Bandcamp’s audio graph | Windows-only; optional deps |
| No risk of silencing in-page playback | Captures **system** mix, not isolated Bandcamp — wrong device if default output ≠ where user hears app |
| Already implemented in repo | Slight latency / device-change edge cases |

### Option C — Procedural only (current default)

Six rotating procedural profiles; status shows **Simulated**. Remains the **safe fallback** whenever live paths fail.

---

## Why “viz works, no sound” happens

`AnalyserNode` is **read-only**. Polling `getByteFrequencyData()` does not steal audio. Silence usually comes from **routing** or **wrong element**:

### 1. Missing path to speakers (most likely)

`createMediaElementSource(element)` redirects the element’s output through the Web Audio graph. After that, audio only reaches speakers if the graph reaches `AudioContext.destination`.

**Broken (silent, viz may still move):**

```text
source → analyser   (never reaches destination)
```

**Correct (sound + analysis) — fan-out:**

```text
source → analyser
source → destination
```

**Also correct — serial:**

```text
source → analyser → destination
```

### 2. `createMediaElementSource` called twice

Each `HTMLMediaElement` allows **one** `MediaElementAudioSourceNode`. Retries on every navigation without a guard (`window.__bpVizTapInstalled`) cause throws or broken graphs.

### 3. Wrong `<audio>` element

Bandcamp can expose multiple audio nodes. The **audible** one is typically:

```text
gplaylist._player._html5player._mediaElem
```

(not `document.querySelector('audio')`). Volume code in `player_window.py` (`_volume_apply_to_page_js`) already follows this pattern (see Bandcamp Volume extension / `bandcamp-volume.js`).

### 4. `AudioContext` suspended

Contexts may start `suspended` until user playback. Call `context.resume()` on a real `playing` event. Qt WebEngine already relaxes some autoplay restrictions; still resume on play.

### 5. CORS / `crossOrigin` (playback breaker, separate from routing)

Setting `crossOrigin="anonymous"` on `https://t*.bcbits.com/stream/...` without proper `Access-Control-Allow-Origin` can make tracks **error and skip**. **Do not** enable blanket CORS on stream URLs as a first step.

`MediaElementAudioSourceNode` for visualization is **not** the same as forcing CORS on fetch/decode — prefer tapping the playing element **without** changing how the stream is loaded; validate on current Bandcamp in Chromium.

### 6. Competing with Bandcamp’s internal audio stack

If Bandcamp already wrapped the element in Web Audio, `createMediaElementSource` may throw `InvalidStateError`. Detect, log, fall back to procedural or WASAPI.

---

## Target architecture (Option A)

```mermaid
flowchart LR
  subgraph page [Bandcamp page]
    M[gplaylist._html5player._mediaElem]
  end
  subgraph webAudio [Web Audio tap]
    S[MediaElementSource]
    A[AnalyserNode]
    D[AudioContext.destination]
  end
  M --> S
  S --> A
  S --> D
  A --> P[window.__bpVizSnapshot]
  P --> PY[Python poll via runJavaScript]
  PY --> V[Image viewer viz]
```

### Injected script principles

1. **One tap, once per element** — install on first confirmed `playing` (or `loadedmetadata` + play), not at `DocumentCreation` on every URL.
2. **Target** `gplaylist._player._html5player._mediaElem` when available; defer/retry if `gplaylist` not ready.
3. **Graph:** `source.connect(analyser)` and `source.connect(context.destination)` (fan-out).
4. **Lazy `AudioContext`** — create on first play; `resume()` on `playing`.
5. **Export read-only snapshot** each frame (or on rAF): `{ ok, freq, time, rms, error? }` normalized to `[0..1]` / `[-1..1]` to match existing viz code.
6. **Track change** — on new `mediaElem` or src change, reset tap flags and re-install once (never double `createMediaElementSource` on same node).
7. **No destructive `disconnect()`** on Bandcamp-owned nodes.

### Python integration

1. Implement `_get_image_viewer_audio_snapshot()` to `runJavaScript` read `window.__bpVizSnapshot` (sync or callback — match existing poll cadence in `update_visualization()`).
2. Preserve return shape: `{ 'ok': bool, 'freq': [...], 'time': [...], 'rms': float, 'error': optional str }`.
3. On `ok: false` or empty arrays → existing procedural path + **Simulated** status.
4. Optional setting (Performance or Viz menu): **Live source** = Web Audio | WASAPI | Simulated only.

### Install timing (avoid fighting load)

- **Do not** inject analyser at webview init for all pages by default.
- Inject script bundle once (userscript-style), but **call install** from:
  - `loadFinished` handler only to register listeners, **or**
  - deferred until first `playing` on the real media element.
- During loading overlay / viz pause windows, tolerate `ok: false` without retry storms.

---

## Implementation phases (suggested)

### Phase 0 — Manual proof in DevTools

On a live Bandcamp album page inside the app (or external Chromium):

1. Resolve `gplaylist._player._html5player._mediaElem`.
2. `createMediaElementSource` → `AnalyserNode` → fan-out to `destination`.
3. Confirm **audible playback** + non-zero `getByteFrequencyData` while playing.

Document any `InvalidStateError` or CORS-related failures.

### Phase 1 — Minimal injected tap + snapshot

- Small IIFE installed via existing injection channel (`runJavaScript` / page script).
- `window.__bpVizSnapshot` + install guard flags.
- Wire `_get_image_viewer_audio_snapshot()` to read snapshot.
- Feature flag default **off**; enable via dev setting first.

### Phase 2 — Track change and error handling

- Re-bind on src / element swap.
- Log `tap_ok`, `context.state`, `lastError` to session log (debug).
- Instant fallback to procedural on failure.

### Phase 3 — WASAPI as optional live source

- Setting: use WASAPI when Web Audio tap fails or user prefers system mix.
- Reuse `_get_wasapi_snapshot()` from image viewer path only when selected.

### Phase 4 — Polish

- Expose **Live / Simulated** without requiring full performance overlay (optional).
- Tune analyser `fftSize` / smoothing for viz modes (rings vs spectrum).
- Nano mode: same snapshot API if nano viz should be live (scope decision).

---

## Testing checklist

- [ ] Play album: **sound audible** + status **Live** + viz follows music (not procedural rhythm).
- [ ] Next/prev track within album: tap recovers; no silence after skip.
- [ ] Next album (URL load): playback works; viz recovers within a few seconds.
- [ ] Pause / resume: no duplicate tap; context resumes.
- [ ] Volume slider still affects heard level (same `mediaElem`).
- [ ] Image viewer load overlay: no install loop / CPU spike.
- [ ] Force tap failure (flag): **Simulated** + procedural, playback unaffected.
- [ ] WASAPI mode (if enabled): Live on Windows; device change doesn’t crash viz poll.
- [ ] No regression: `crossOrigin` not set on stream URLs unless proven necessary.

---

## Guiding principles

- **Playback is sacred** — any live viz path must fail open to procedural without breaking audio.
- **Minimal diff** — reuse existing poll, snapshot shape, and audio-reactive paint branches.
- **One element, one source node** — mirror volume code’s `gplaylist` targeting.
- **Do not conflate** CORS experiments with analyser tap wiring.
- **Measure** — compare CPU of Web Audio poll vs procedural-only on low-end machines.

---

## Code touchpoints (when implementing)

| File | What |
|------|------|
| `modules/player_window.py` | `_get_image_viewer_audio_snapshot()`, inject/install near `_setup_web_view_once()` / `on_page_loaded`, optional WASAPI routing |
| `modules/player_widgets.py` | Poll already calls snapshot; status label; no change required unless poll interval tuning |
| `modules/audio_loopback.py` | WASAPI fallback only |
| Settings / Performance menu | Toggle: live source mode, debug logging |

---

## Diagnosing failed attempts (Live + no sound + dead viz)

| Symptom | Likely cause |
|---------|----------------|
| **Live** overlay, **no sound** | `createMediaElementSource` without `source.connect(ctx.destination)` — playback hijacked. **Fix:** prefer `captureStream()` + `createMediaStreamSource` (no destination). |
| **Live** overlay, **dead viz** | `ok: true` with empty/zero FFT, or `viz_audio_active` without freq/time arrays. **Fix:** strict `ok` in JS + Python; status label already requires data. |
| **Dead viz** after delay install | Async `runJavaScript` — Python returned before callback. **Fix:** cached snapshot + async refresh (implemented). |
| Tap on wrong `<audio>` | `querySelector('audio')` vs `gplaylist…_mediaElem`. **Fix:** `getMediaElem()` matches volume extension. |

Setting `"image_viewer_web_audio_viz": false` in settings.json (default) keeps Simulated only and never touches the page audio graph.

**Never use `createMediaElementSource` on Bandcamp** — log showed `InvalidStateError: HTMLMediaElement already connected` after the first IV open; playback can loop/glitch until the album page is reloaded. Implementation is **captureStream-only** when the setting is enabled.

---

## Manual recon on Bandcamp (helpful before changing code)

Run in **the app’s** album page (or DevTools on bandcamp.com with the same desktop layout — mobile UA is different).

### 1. Find the real playback element

```javascript
window.gplaylist?._player?._html5player?._mediaElem
document.querySelectorAll('audio').length
```

Note: `src`, `paused`, `currentTime`, `duration`, `crossOrigin` (should usually be **unset** — do not set for experiments).

### 2. Can we tap without breaking audio?

```javascript
(function () {
  const el = window.gplaylist?._player?._html5player?._mediaElem
    || document.querySelector('audio');
  if (!el) return 'no-element';
  if (typeof el.captureStream === 'function') {
    try {
      const s = el.captureStream();
      return s ? 'captureStream-ok' : 'captureStream-null';
    } catch (e) { return 'captureStream-err:' + e; }
  }
  return 'no-captureStream';
})();
```

Play music while running this. If you still hear audio and get `captureStream-ok`, Option A should use that path (current implementation).

### 3. Fallback probe (only if captureStream missing)

```javascript
(function () {
  const el = window.gplaylist?._player?._html5player?._mediaElem;
  if (!el) return 'no-element';
  try {
    const ctx = new AudioContext();
    const a = ctx.createAnalyser();
    const src = ctx.createMediaElementSource(el);
    src.connect(a);
    src.connect(ctx.destination); // required for sound
    return 'mediaElement-ok ctx=' + ctx.state;
  } catch (e) { return 'mediaElement-err:' + e; }
})();
```

If this throws `InvalidStateError`, Bandcamp already owns the element graph — report that; we may need captureStream only.

### 4. In-app diagnostic (with new build)

After bootstrap on load:

```javascript
window.__bpViz.readSnapshot(64, 128)
```

While playing: expect `ok: true`, `tapMethod: "captureStream"` (or `"mediaElement"`), non-zero `freq`/`rms`. Copy full object if reporting issues.

### Mobile page player

Bandcamp **mobile** layout may not expose `gplaylist` the same way. Our app uses **desktop** WebEngine; recon on mobile site (phone UA) is optional and may not match. Prefer examining the **desktop album page** inside the app.

---

## Open questions

1. Does `captureStream()` work on `_mediaElem` in Qt WebEngine for typical streams?
2. Should performance overlay show `tapMethod` / `tapState` when status is Simulated? (debug aid)
3. Nano / regular-mode viz sharing the same tap — image viewer only for v1.

---

## References

- [MDN: `MediaElementAudioSourceNode`](https://developer.mozilla.org/en-US/docs/Web/API/MediaElementAudioSourceNode)
- [MDN: `AnalyserNode`](https://developer.mozilla.org/en-US/docs/Web/API/AnalyserNode)
- In-repo volume targeting: `player_window.py` — `_volume_apply_to_page_js` (~10314+)
- In-repo Web Audio caution: `player_window.py` — `_setup_web_view_once()` (~7462–7465)
