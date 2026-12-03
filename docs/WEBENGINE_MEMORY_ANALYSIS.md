# Qt WebEngine Memory Analysis and Optimization Options

This document analyzes the **~1–1.5 GB** (and growing) memory use you see from **QtWebEngine internal processes** in Task Manager, and discusses whether there could be a leak and what can be done to manage memory. **No code changes are made** in this analysis—research and discussion only.

---

## 1. What You’re Seeing

- **Multiple “QtWebEngine internal process” entries** (often 5+), with **total RAM in the 700 MB–1.5 GB range** and **increasing over time**.
- One process often uses **~1 GB**; others use hundreds of MB or tens of MB.
- This is **process memory (RAM)**, not disk. The app already limits **disk** HTTP cache (200 MB main profile, 50 MB fan profile).

---

## 2. Why There Are So Many Processes (Normal Behavior)

**Qt WebEngine is Chromium.** Chromium uses a **multi-process architecture**:

- **Browser process** – UI, coordination, network (often the heaviest).
- **Renderer process(es)** – one or more per “site” or tab, each running V8 (JavaScript), layout, paint.
- **GPU process** – if GPU acceleration is used.
- **Utility process(es)** – e.g. network service, audio.

So **several QtWebEngine internal processes are expected**. In this app we have:

- **Main profile** – one `QWebEngineView` (one page) for the Bandcamp player; one renderer (or more if Chromium splits by site/origin).
- **Fan profile** – one `QWebEnginePage` (no visible view) for login/follow/wishlist; can get its own renderer.
- **Login dialog** – when open, a `QWebEngineView` for the login page (another page/renderer).
- **Optional** – Fan DevTools window, “Show runner” window; each can add UI or references.

So **5+ processes** is normal. The issue is **how much RAM each uses** and **why it grows over time**.

---

## 3. Is This a Memory Leak?

**Possible, but not certain.** Several things can look like a “leak”:

### 3.1 Chromium / V8 behavior (not necessarily a bug)

- **V8 (JavaScript) heap** – Grows as the page runs (DOM, JS objects, Bandcamp’s scripts). V8 does garbage collection but often **does not return memory to the OS**; the process keeps holding it for reuse. So **RSS can stay high** even after GC.
- **Back-forward cache (BFCache)** – When you navigate away (e.g. new album URL), Chromium can put the **previous page** into BFCache: full in-memory snapshot (DOM + JS heap) so “Back” would be instant. We have **BackForwardCacheEnabled** on the main page. That means **each album you leave is potentially kept in RAM**. With many URL changes, that can add up (e.g. 50–200+ MB per cached page).
- **HTTP cache** – We cap **disk** cache at 200 MB. Chromium may still keep a **in-memory** portion of the cache; that’s engine behavior and not directly configurable via Qt.
- **Compositor / decoded images** – Decoded images and compositor buffers stay in RAM; size depends on cover art, album art, and how long they’re kept.

So **growth over time** can come from:

- BFCache holding more and more previous albums.
- V8 heap growing and not being released to the OS.
- In-memory caches and image buffers.

That’s **engine behavior**, not necessarily a classic “reference leak” in our Python code. Our code **does not** create/destroy web views in a loop; we have a **long-lived** main view and a long-lived fan page.

### 3.2 Possible app-side leaks (lower likelihood)

- **References** – If we held references to old `QWebEnginePage` or dialogs that we never close, that could keep renderers alive. In this codebase the main `web_view` and `_fan_runner_page` are single instances and not replaced in a way that would leave old pages attached.
- **Clear cache** – We only clear HTTP cache on **startup** (and when the user clicks “Clear Cache”). We do **not** periodically clear it or clear the **fan profile** cache in `_clear_web_cache`; that could be extended.

So: **growth is likely a mix of BFCache, V8/heap retention, and in-memory caches**. A true “leak” (unbounded growth that never stabilizes) is possible but not proven; the same numbers can also come from normal Chromium behavior under heavy navigation.

---

## 4. What We Already Do

- **HTTP cache cap** – Main profile 200 MB, fan profile 50 MB (disk). Prevents unbounded **disk** growth.
- **Single main view, single fan page** – No creating/destroying many views; limits number of renderer processes.
- **Resource interceptor** – Blocks a lot of analytics/tracking/third-party resources; reduces work and some memory.
- **Favicon/icon loading disabled** – `AutoLoadIconsForPage = False` to save requests and a bit of memory.
- **Clear cache on startup** – `profile.clearHttpCache()` so we don’t start with stale cache; user can also “Clear Cache” from the menu (main profile only today).
- **Docs** – STARTUP_AND_TIMERS.md notes that deleting `webengine_storage` can help if the app freezes or runs out of memory (cache corruption/bloat).

---

## 5. Options to Reduce or Better Manage Memory

Below are **options only**; no changes are implemented in this analysis.

### 5.1 Disable back-forward cache (BFCache)

- **What** – Set `BackForwardCacheEnabled` to **False** for the main web page (and fan page if applicable).
- **Why** – We don’t use Back/Forward in the UI; we only load new URLs. Keeping every previous album in BFCache can add tens to hundreds of MB per page and explain a lot of growth.
- **Trade-off** – If we ever added a “Back” button that used history, that navigation would reload the page instead of restoring from BFCache. For the current “single URL at a time” usage, disabling BFCache is a strong candidate to reduce RAM and growth.

### 5.2 Clear fan profile HTTP cache when clearing cache

- **What** – In `_clear_web_cache`, also call `webengine_fan_profile.clearHttpCache()` when the fan profile exists.
- **Why** – Today we only clear the main profile. Fan profile has its own 50 MB disk cache and in-memory usage; clearing both gives a more predictable “fresh start” and may help when the user is troubleshooting.

### 5.3 Periodic or on-navigation cache trim (experimental)

- **What** – For example, every N URL loads or every M minutes, call `profile.clearHttpCache()` (and optionally fan profile). Or only clear when process memory exceeds a threshold (if we had a way to measure it from the app).
- **Why** – Could limit long-term growth from in-memory cache and encourage Chromium to drop old entries. Risk: more reloads or temporary slowness after a clear; needs testing.

### 5.4 Chromium command-line flags (use with care)

- **What** – Set `QTWEBENGINE_CHROMIUM_FLAGS` (or pass flags before `QApplication`) with flags such as:
  - `--disable-gpu` – Disables GPU process/compositing; can reduce one process and some RAM, at the cost of possible rendering/scroll performance.
  - `--single-process` – Runs renderer in the browser process (fewer processes). **Not recommended** by Qt/PyInstaller for production; can be unstable.
  - `--disable-back-forward-cache` – If Qt/Chromium honors it, same idea as 5.1.
- **Why** – Could reduce number of processes or GPU memory.
- **Trade-off** – Flags are global and can affect stability or behavior; must be tested (e.g. Bandcamp playback, login, follow/wishlist). Prefer **in-app settings** (e.g. BFCache, clear cache) over flags where possible.

### 5.5 Lower HTTP cache caps

- **What** – Reduce main profile from 200 MB to e.g. 100 MB; fan from 50 MB to 25 MB.
- **Why** – Less disk cache can mean less in-memory cache and less long-term growth.
- **Trade-off** – More repeated network for revisited albums; slightly more data and latency.

### 5.6 Don’t prewarm WebEngine with an extra page

- **What** – We currently create a minimal temporary page (about:blank) to “prewarm” WebEngine at startup. Remove or delay that.
- **Why** – One fewer page/renderer early on; marginal saving but consistent with “fewer pages, less memory.”
- **Trade-off** – First real load might be a bit slower (documented as a trade-off in startup docs).

### 5.7 “Unload windows when closed” / closing optional windows

- **What** – You already have “Unload windows when closed” for nano/image viewer so they are freed when closed. Ensure any **optional** WebEngine-backed windows (e.g. fan runner view, DevTools) are closed and their views/pages set to `None` or `deleteLater()` so Chromium can tear down renderers.
- **Why** – Avoids keeping renderers for windows the user has closed.
- **Current** – Fan runner view and DevTools are already cleaned up on close; no change needed unless we add more such windows.

---

## 6. Summary Table

| Option | Effect on memory | Risk / trade-off |
|--------|-------------------|-------------------|
| Disable BFCache | High – likely less growth and lower RAM | No Back/Forward instant restore (we don’t use it) |
| Clear fan cache in “Clear Cache” | Medium – predictable full clear | None |
| Periodic / on-navigation cache clear | Medium (experimental) | Possible reloads or hiccups |
| Chromium flags (e.g. `--disable-gpu`) | Low–medium | Stability/behavior; test carefully |
| Lower HTTP cache caps | Low–medium | More network use on revisit |
| Skip prewarm page | Low | Slightly slower first load |
| Ensure optional windows unload | Low (already done) | – |

---

## 7. Recommended Next Steps (when you want to act)

1. **Try disabling BackForwardCache** for the main (and optionally fan) page. This is the single change most likely to reduce growth and total RAM without affecting current behavior.
2. **Extend “Clear Cache”** to also clear the fan profile HTTP cache, so “Clear Cache” is a full clear.
3. **Optional** – Add a short note in Settings or Help that “Qt WebEngine uses multiple processes and can use ~1 GB+ RAM; use ‘Clear Cache’ or restart the app if usage grows too much.”
4. **If needed** – Experiment with Chromium flags (e.g. `--disable-gpu`) in a test build and verify playback and login still work.

---

## 9. Implemented (Fan login preserved)

The following were implemented; **Fan profile login is preserved** (we only clear HTTP cache, never cookies or persistent storage).

- **BackForwardCache disabled** – Main player page and fan runner page now have `BackForwardCacheEnabled = False`. Previous album/page is no longer kept in RAM when navigating; reduces growth and total usage. Login is stored in cookies/storage and is unaffected.
- **Clear Cache includes fan profile** – “Clear Cache” now calls `clearHttpCache()` on both the main profile and the fan profile. Only HTTP cache (cached resources) is cleared; cookies and persistent storage are **not** touched, so the user stays logged in. The success message states that login is preserved.

---

## 8. References

- Qt WebEngine is based on Chromium: multi-process model, V8, BFCache, HTTP cache.
- Chromium memory: [Memory Usage Backgrounder](https://www.chromium.org/developers/memory-usage-backgrounder/).
- Qt WebEngine features/settings: [Qt 6 Qt WebEngine Features](https://doc.qt.io/qt-6/qtwebengine-features.html), [QWebEngineSettings](https://doc.qt.io/qt-6/qwebenginesettings.html).
- BFCache: [Chromium BFCache](https://chromium.googlesource.com/chromium/src/+/133.0.6943.53/docs/bfcache.md); stores full page (including JS heap) in memory on navigate.
- Stack Overflow: [Multiple QWebEngineProcesses created by QWebEngineView eats up memory](https://stackoverflow.com/questions/76132910/multiple-qwebengineprocesses-created-by-qwebengineview-eats-up-memory) (proper cleanup, process model).
- App code: `setup_webengine_storage()` (cache caps, profiles), `_clear_web_cache()` (main profile only), main page settings (BackForwardCacheEnabled, etc.).
