# Qt WebEngine: Additional CPU and RAM Optimization Options

This document analyzes **further options** to lower Qt WebEngine CPU and RAM use, beyond what we already did (BFCache off, Clear Cache including fan profile). **Analysis and research only—no code changes.** When you want to act, pick options that fit your trade-offs.

---

## 1. What We Already Do

- **BFCache disabled** – Main and fan pages no longer keep previous pages in RAM.
- **Clear Cache** – Clears HTTP cache for both profiles (fan login preserved).
- **HTTP cache caps** – 200 MB main, 50 MB fan (disk).
- **Resource interceptor** – Blocks analytics, tracking, third-party fonts, many third-party scripts/images/stylesheets; allows Bandcamp/bcbits and cover art.
- **Favicon/icon loading off** – `AutoLoadIconsForPage = False`.
- **Image animation** – `ImageAnimationPolicy.AnimateOnce` (GIFs animate once, then stop; saves some CPU).
- **Plugins disabled** – `PluginsEnabled = False`.
- **Single main view, single fan page** – No view churn.

---

## 2. Additional QWebEngineSettings (CPU/RAM)

These are **per-page or per-profile** settings we could set. All are optional; some may have minor UX impact.

| Setting | Default (Qt 6) | Effect if disabled | Risk / note |
|--------|-----------------|---------------------|-------------|
| **DnsPrefetchEnabled** | Disabled | Saves a bit of network/CPU from prefetching DNS for links. | Low; we don’t rely on prefetch. |
| **WebGLEnabled** | Enabled | Disables WebGL. Saves GPU/CPU and some RAM if the page doesn’t use WebGL. | **Medium** – Bandcamp might use WebGL for visuals; only disable if you confirm player still works. |
| **Accelerated2dCanvasEnabled** | Enabled | Uses software 2D canvas instead of GPU. Can reduce GPU memory; may increase CPU a bit. | Low–medium; test scrolling/animations. |
| **ScreenCaptureEnabled** | Disabled | No change. | Already off. |
| **PdfViewerEnabled** | Enabled | Disables in-app PDF viewer; PDFs would download. | Low for Bandcamp (no PDFs in player). |
| **ScrollAnimatorEnabled** | Disabled | No change. | Already off. |
| **ImageAnimationPolicy** | We use AnimateOnce | **Disallow** – no GIF animation at all. | Saves more CPU; some pages might look static. |
| **FullScreenSupportEnabled** | Disabled | No change. | Already off. |
| **ReadingFromCanvasEnabled** | Enabled | Disable to block canvas readback (e.g. fingerprinting). Minor CPU/memory. | Low. |
| **TouchIconsEnabled** | Disabled | No change. | Already off. |

**Recommendation:**  
- **Safe to add:** `DnsPrefetchEnabled = False` (explicit), `PdfViewerEnabled = False`, `ReadingFromCanvasEnabled = False`.  
- **Test first:** `WebGLEnabled = False`, `Accelerated2dCanvasEnabled = False`, `ImageAnimationPolicy = Disallow`.

---

## 3. Chromium Command-Line Flags

Qt WebEngine passes through Chromium flags via **command line** or **`QTWEBENGINE_CHROMIUM_FLAGS`**. These affect **all** WebEngine usage in the process.

| Flag | Effect | Trade-off |
|------|--------|-----------|
| **--disable-gpu** | No GPU process; software rendering (Skia). Lowers GPU RAM and can reduce total process count. | Can reduce scroll/animations performance; may increase CPU. |
| **--disable-accelerated-2d-canvas** | 2D canvas in software. | Similar to disabling Accelerated2dCanvasEnabled. |
| **--disable-gpu-compositing** | Compositing in software. | Less GPU use; possible tearing or lower smoothness. |
| **--disable-software-rasterizer** | Not recommended with --disable-gpu (opposite effect). | — |
| **--disable-dev-shm-usage** | Avoids /dev/shm (Linux). | Mainly for Docker/Linux. |
| **--no-sandbox** | **Not recommended** – weakens security. | Avoid. |
| **--single-process** | One process for browser+renderer. | **Not recommended** – can be unstable. |
| **--js-flags="--max_old_space_size=256"** | Lower V8 heap cap (MB). | May cause JS OOM on heavy pages; use only if needed. |

**Recommendation:**  
- Try **`--disable-gpu`** in a test build first; verify Bandcamp playback, scrolling, and fan login. If all good, it can reduce RAM and one GPU process.  
- Avoid `--single-process` and `--no-sandbox`.  
- Only add `--js-flags` if you have evidence of V8 heap bloat and are willing to risk OOM on complex pages.

---

## 4. Prewarm Page at Startup

**Current:** We create a **temporary** `QWebEnginePage`, load `about:blank`, then drop the reference (`QTimer.singleShot(0, prewarm_webengine)`). That initializes the renderer/network stack for faster first real load.

**Cost:** One extra page (and thus renderer) is created briefly; some extra RAM/CPU at startup.

**Option:** Skip prewarm. First URL load may be a bit slower; we save one page creation and a small amount of startup RAM/CPU.

**Recommendation:** Low impact; optional. Only skip if you measure startup memory and want to trim it.

---

## 5. HTTP Cache Caps (Already in place)

We already cap **disk** HTTP cache (200 MB main, 50 MB fan). Reducing further (e.g. 100 MB / 25 MB) would:

- **Pro:** Slightly less disk and possibly less in-memory cache.
- **Con:** More repeated network when revisiting albums.

**Recommendation:** Keep current caps unless you need to squeeze more; then try 100/25 and test.

---

## 6. Fan Profile

- **Login:** Must never clear cookies or persistent storage; only HTTP cache is safe to clear (already done in “Clear Cache”).
- **Settings:** Same **safe** QWebEngineSettings as above (DnsPrefetch, PdfViewer, ReadingFromCanvas, etc.) can be applied to the fan runner page. Do **not** disable JavaScript or LocalStorage for fan (login and menu need them).
- **Chromium flags** apply to the whole process (main + fan); no way to set flags per profile.

---

## 7. Summary: Suggested Order to Try (No Changes Yet)

1. **QWebEngineSettings (low risk)**  
   Explicitly set: **DnsPrefetchEnabled = False**, **PdfViewerEnabled = False**, **ReadingFromCanvasEnabled = False** on main page (and fan page where applicable). No expected downside for Bandcamp.

2. **QWebEngineSettings (test needed)**  
   If you want more savings: try **WebGLEnabled = False** and/or **Accelerated2dCanvasEnabled = False** on the main page; confirm player and UI still work. Optionally **ImageAnimationPolicy = Disallow** for maximum GIF CPU savings.

3. **Chromium flag (test needed)**  
   In a test build, run with **`QTWEBENGINE_CHROMIUM_FLAGS="--disable-gpu"`** (or equivalent). Check playback, scrolling, and fan login; if stable and acceptable, consider documenting or shipping as an optional “low resource” mode (e.g. env var or setting).

4. **Optional**  
   Skip WebEngine prewarm at startup to save one temporary page; accept a possible slightly slower first load.

5. **Optional**  
   Lower HTTP cache caps (e.g. 100 MB / 25 MB) if you want to trade a bit of network for a bit less cache.

---

## 9. Implemented (Prewarm and cache caps unchanged)

The following were applied; **prewarm** and **HTTP cache caps** were left as-is per your preference.

**Main player page**
- **DnsPrefetchEnabled = False** – No DNS prefetch for links.
- **PdfViewerEnabled = False** – No in-app PDF viewer.
- **ReadingFromCanvasEnabled = False** – No canvas readback (fingerprinting).
- **WebGLEnabled = False** – WebGL off to save GPU/CPU/RAM (if Bandcamp breaks, we can revert).
- **Accelerated2dCanvasEnabled = False** – 2D canvas in software.
- **ImageAnimationPolicy = Disallow** – No GIF/image animation (was AnimateOnce).

**Fan runner page** (login-safe only)
- **DnsPrefetchEnabled = False**, **PdfViewerEnabled = False**, **ReadingFromCanvasEnabled = False**.  
- WebGL/Accelerated2dCanvas/ImageAnimation were not changed on fan so login and account pages stay reliable.

**Not done**
- Prewarm: kept for startup reliability.
- Cache caps: kept at 200 MB / 50 MB.
- `--disable-gpu`: still optional (env `QTWEBENGINE_CHROMIUM_FLAGS="--disable-gpu"` or equivalent); test manually if you want to try.

---

## 8. References

- Qt 6 [QWebEngineSettings](https://doc.qt.io/qt-6/qwebenginesettings.html) (WebAttribute enum).
- Qt [Qt WebEngine Features](https://doc.qt.io/qt-6/qtwebengine-features.html).
- Chromium: [Memory Usage Backgrounder](https://www.chromium.org/developers/memory-usage-backgrounder/); GPU/memory flags (Stack Overflow, Qt Forum).
- App: `setup_webengine_storage()`, `_setup_web_view_once()`, `interceptor.py`, `WEBENGINE_MEMORY_ANALYSIS.md`.
