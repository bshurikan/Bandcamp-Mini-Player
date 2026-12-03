# Memory and performance — next gains to explore

This note lists follow-ups worth revisiting later. It complements [`MEMORY.md`](MEMORY.md) (why WebEngine grows, reload, cache caps). The app now uses a **single** `QWebEngineProfile` for player + login/fan flows.

---

## High value / lower risk

### Re-test optional JS heap cap
- **In-app:** Settings → Advanced → **Cap JS heap (V8) at:** … **MB** (512–8192 spinbox; default when enabled 3072). Appends `--js-flags=--max-old-space-size=<N>` at process start; **restart required**. If you already pass `--js-flags=...` on the command line, the app skips appending to avoid conflicting flags.
- **Env (alternative):** e.g. `QTWEBENGINE_CHROMIUM_FLAGS=--js-flags=--max-old-space-size=2048` (or 3072).
- Exercise nano mode, shuffle/repeat, autohide, and playlist navigation.
- Previously skipped by default because hitting the cap could cause odd behavior; the codebase is more stable now—worth a structured retest.

### Policy after idle pause
- Optional reload or “clear HTTP cache + reload” when playback has been **paused** for N minutes (user setting).
- Trades UX (stops playback unless you restore state) for RAM; good as an **opt-in** advanced option.

### Keep Qt WebEngine up to date
- Bump PyQt6 / PyQt6-WebEngine on a sensible cadence; Chromium fixes and pressure handling improve over time.
- See Qt’s [Chromium version mapping](https://wiki.qt.io/QtWebEngine/ChromiumVersions).

### Qt-side handle / tooltip pressure (Windows)
- If theme application or tooltips ever spike USER/GDI handles again: debounce full-theme passes, avoid recreating widgets on theme change, and reduce redundant `setToolTip` churn during bulk styling.
- This targets **native** Win32 limits, not renderer RSS—still worth listing if crashes return.

---

## Medium value / needs design or testing

### QWebEngineSettings audit (both directions)
- Review current toggles in `setup_webengine_storage` / web view setup (WebGL off, accelerated 2D canvas off, bfcache off, image animation policy, etc.).
- Check Qt release notes for **new** `WebAttribute` flags.
- Occasionally **re-enabling** something (e.g. accelerated canvas) might help *if* it shifts work in a favorable way—only worth A/B testing with memory profiling.

### Tighter first-party image allowlist (interceptor)
- Today third-party images are blocked; first-party `bandcamp.com` / `bcbits.com` images are allowed.
- **Possible next step:** allow only URL/path patterns needed for **cover art, artist image, user avatar**, and block other first-party images that are pure UI chrome—**high test cost** (breakage on layout or player).

### Chromium flags experiments (one at a time)
- **`--disable-gpu`** is appended to `sys.argv` at startup in `bandcamp_pl_gui.py` (before any `QtWebEngine*` import). Removes GPU process usage for compositing; may reduce RAM at the cost of rendering performance. Remove the flag there if it causes issues.
- Try other flags such as `--process-per-site`, memory-pressure related options, or GPU/compositing toggles **in isolation**, behind a dev or advanced setting.
- Avoid deprecated or unstable flags (e.g. `--single-process` is not viable on modern Chromium).

### User-visible “high memory” nudge
- When RSS or a cheap proxy crosses a threshold, suggest **Free memory (reload page)** or restart—UX only, no magic.

---

## Larger architectural moves (if caps matter for release)

### Dedicated WebEngine helper process
- Host only the browser in a child process; **restart** it on schedule or when memory crosses a threshold to return RAM to the OS reliably.
- Significant engineering; only if softer caps + reload are not enough.

### OS-level process limits (Windows)
- Job objects or similar can cap RSS; risk **hard kills** and bad UX—last resort.

---

## Usually *not* worth prioritizing

### `window.gc()` / `--expose-gc`
- Full GC is not exposed to pages unless Chromium is started with `--expose-gc`; even then it mostly affects **JS heap**, not native/media memory, and can hurt performance. Low priority.

### Off-the-record profile
- Conflicts with persistent login and fan features—not applicable for this app.

### “Block all images”
- Breaks Bandcamp; any blocking must be **targeted** (see interceptor section above).

---

## Measurement reminders

- **Task Manager:** one `QtWebEngineProcess` line aggregates a lot; compare fairly to **total Chrome** (all processes) for the same album and session length.
- **DevTools Memory:** good for **JS heap** trends; large RSS often lives **outside** that number (media, compositor, allocator retention)—see `MEMORY.md`.

---

## Related docs

- [`MEMORY.md`](MEMORY.md) — cache, reload, allocator retention, optional JS heap env var.
- Interceptor: `modules/interceptor.py` — third-party blocking; first-party allowlist for essentials.
