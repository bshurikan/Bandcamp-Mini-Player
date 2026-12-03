# Why image viewer visualizations are simulated

Beni's Bandcamp Player plays music through **Bandcamp’s in-page player** inside Qt WebEngine (Chromium). The image viewer’s spectrum, radial bars, waveform, VU meter, and progress-ring motion are driven by **procedural animation** synced to playback position and play/pause state—not by a live tap of the audio waveform.

The performance overlay may show **Audio: Simulated**. That is intentional and stable; it is not a bug.

---

## What “simulated” means here

- Motion is generated with smooth math (phases, envelopes, variation profiles) and **playback-aware timing** (interpolated `currentTime` / `duration` from the page).
- Visuals **feel** musical during play and calm down when paused; they do not mirror exact bass/treble from the MP3 stream.
- **Playback is never modified** for visualization—no extra Web Audio nodes on the `<audio>` element, no system loopback capture.

---

## Why live analysis was attempted—and dropped

We explored the same approaches many “unified library” apps use when streaming Bandcamp:

| Approach | Result on Bandcamp + WebEngine |
|----------|--------------------------------|
| **`createMediaElementSource`** | One connection per `<audio>` for the page lifetime. Re-installing throws `InvalidStateError: HTMLMediaElement already connected`. Can **break or loop playback** (e.g. stuck ~8s segment, silence). |
| **`captureStream()` + `MediaStreamSource`** | Safer in theory, but often **unavailable or silent** on embedded players in Qt WebEngine—no reliable FFT data without side effects. |
| **WASAPI loopback** (Windows system mix) | Captures **everything** on the output device, not just Bandcamp; extra dependencies; wrong product semantics for a Bandcamp-centric player. |

With `image_viewer_web_audio_viz` enabled, testing showed **no visible change** (still Simulated): the in-page tap never produced a stable live snapshot.

**Conclusion:** For Bandcamp-in-browser playback, **procedural visualization is the supported design.**

---

## Comparison: [Crates](https://crates.app/)

[Crates](https://crates.app/) is a useful reference—not a direct competitor (multi-source DJ/library crate vs. compact Bandcamp-focused player), but it faces the same platform constraints on Bandcamp.

| Topic | Crates (Bandcamp) | This app |
|-------|-------------------|----------|
| Playback | [Streams via Bandcamp’s embedded player](https://crates.app/knowledge-base/how-to-import-your-bandcamp-collection/) at [128 kbps MP3 embed quality](https://crates.app/knowledge-base/what-streaming-quality-can-i-expect-in-crates/) | Full in-page Bandcamp player in WebEngine |
| Reactive “visualizer” during Bandcamp stream | Effectively **not** on the embed path; reviewers describe **static waveforms** (“calculate waveform”), not classic reactive viz while streaming | **Simulated** reactive viz; safe and always on |
| Real audio analysis | Local files, library prep (BPM/key/waveform), other sources where they own decode | Would require **downloaded/purchased files** or a future non-embed pipeline—not the live embed |
| Product answer | Stream preview in embed; buy/download for quality and analysis | Optimize procedural motion; never risk playback |

Crates’ [release notes](https://crates.app/release-notes/) mention real-time visualizers and Bandcamp waveform calculation—the latter is **library/analysis**, not necessarily a live spectrum on the embed stream. Their architecture (backend vs. front-end player fallbacks) also suggests **per-source playback stacks**, which is why YouTube/SoundCloud may get features Bandcamp does not.

**Likely reason Crates does not offer Bandcamp live viz:** the same **black-box embed**—you do not get a clean, supported PCM tap without endangering playback or capturing the whole desktop mix.

---

## What would be required for “live” viz in the future

Only worth revisiting if requirements change:

1. **Local file playback** (purchased downloads) with an app-owned decoder—same idea as Crates “Match tunes” with local files.
2. A **documented, stable Bandcamp/JavaScript API** for analyser data (none today for third-party embeds).
3. A **verified** `captureStream()` path on the target Qt WebEngine build that does not break audio—would need automated or manual QA per release.

Until then, simulated viz avoids playback regressions and keeps CPU/GPU budget for particles, themes, and smooth UI.

---

## For README (short blurb)

> **Image viewer visualizations are simulated.** Bandcamp’s player runs inside the browser engine; Chromium does not expose a safe, reliable way to read the live audio buffer without risking playback. Motion is synced to track progress and play state instead. Apps like [Crates](https://crates.app/) take a similar approach for Bandcamp streams (embedded player + offline waveforms for local files). See [docs/WHY_SIMULATED_VISUALIZATION.md](WHY_SIMULATED_VISUALIZATION.md) for detail.

---

## Related internal notes

- Historical plan (superseded): `docs/PLAN_real-audio-analysis.md`
- Archived experiments: `docs/- Archive -/WASAPI_VISUALIZATION_RESEARCH.md` (removed runtime modules `audio_loopback.py`, `bandcamp_viz_webaudio.py`; copies may exist in backup folders or git history)
