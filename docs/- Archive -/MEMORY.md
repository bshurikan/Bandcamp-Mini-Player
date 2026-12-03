# WebEngine memory growth and how to manage it

## Why the player process keeps growing (and regular browsers don’t)

- **Regular Chrome** gives each tab a **renderer process** with a **hard ~4 GB limit** (Windows Job object, security). So a single tab tends to plateau around 2–3 GB and can’t grow past that.
- **Qt WebEngine** (Chromium embedded in this app) does **not** apply that same per-process limit. The main player process (the one that runs the Bandcamp page and uses most of the CPU) can grow **past 3–4 GB** and keep going.

So “browsers get to 2–3 GB and stop” is largely because of that cap. Our embedded engine doesn’t have it, so we see unbounded growth unless we do something about it.

## Where the memory goes (what actually uses it)

Inside the main player process (the one that grows), memory is roughly used by:

1. **JavaScript heap (V8)**  
   Bandcamp’s page is very JS-heavy: scripts, DOM wrappers, event handlers, caches. This is the “JS heap” you’d see in DevTools. We do **not** set a JS heap cap by default (it caused issues when reached). You can cap it yourself if you want:  
   `set QTWEBENGINE_CHROMIUM_FLAGS=--js-flags=--max-old-space-size=3072` (3 GB).

2. **Rendering and layout (Blink)**  
   DOM tree, computed styles, layout trees, compositor layers, paint data. This is native (C++) memory, not JS.

3. **Image and media**  
   Decoded images (cover art, thumbnails, UI assets), media buffers, blob/object URLs. Often a large chunk; decoded bitmaps are much bigger than compressed files.

4. **Caches and pools**  
   Font cache, glyph cache, various Blink and Chromium caches. Some are keyed by the page and go away on reload; others are process-wide and stay.

5. **Allocator retention (why “Free memory” only drops a bit)**  
   Chromium uses custom allocators (e.g. PartitionAlloc) for security and speed. When the page is torn down on reload, lots of memory is **freed** inside the process, but:
   - The allocator often **keeps holding** whole pages (or address space) for reuse instead of giving them back to the OS.
   - On Windows in particular, returning freed memory back to the OS is limited.
   So you see a **modest drop** (e.g. 1.6 GB → 1.4 GB): that’s the document/JS/images actually being freed. The rest is **engine baseline** (V8, Blink, compositor) plus **allocator-retained** memory that the process keeps. The only way to return *all* of it to the OS is to **quit the app** (process exit).

6. **Disk HTTP cache**  
   We cap the **main** profile at 100 MB and the **fan** profile at 50 MB. That’s disk; the renderer also keeps decoded resources in RAM (see image/media above).

## Reliable way to release memory: reload the page

Chromium doesn’t fully release renderer memory (especially native caches) until the **document is torn down**. The only reliable way to do that in our app is to **reload the current page** (or load a different URL).

- **Menu → “Free memory (reload page)”**  
  Clears the HTTP cache for both player and fan profiles, then reloads the **current** Bandcamp URL.  
  - Playback will stop.  
  - You’ll usually see a **modest** drop (e.g. 1.6 GB → 1.4 GB). That’s the page’s document, JS, and images being torn down. The rest stays because the Chromium process keeps its engine and allocator memory (see “Allocator retention” above). To get a **large** drop you’d need to quit the app so the process exits and the OS reclaims everything.

Use “Free memory (reload page)” when you want to trim what we can without closing the app; use **quitting the app** when you need to actually free the full amount.

## Should we clear / reload periodically?

- **Automatic periodic reload** would free memory but would **stop playback** at a fixed interval, which is bad UX. We don’t do that.
- **Periodic “clear HTTP cache” only** (without reload) frees **disk** cache and may help a little with in-memory references, but the **big** win is reloading the page. So we don’t add a periodic clear by default; you can use **Clear Cache** manually when you want.
- **Manual “Free memory (reload page)”** when you notice high memory (or when you’ve paused and are done for a while) is the recommended way to manage growth without surprising the user.

## Summary

| What                         | Effect |
|-----------------------------|--------|
| Regular Chrome tab          | Stops growing around 2–3 GB (4 GB process limit). |
| Our player process          | Can grow past 3–4 GB (no such limit in Qt WebEngine). |
| JS heap cap (optional)       | Set `QTWEBENGINE_CHROMIUM_FLAGS=--js-flags=--max-old-space-size=3072` to cap JS heap; not set by default (cap caused nano/autohide issues). |
| **Free memory (reload page)** | Clears cache and **reloads** the page → actually releases RAM. |
| Clear Cache only            | Frees disk cache; small impact on process RAM unless you reload. |

We do **not** set a JS heap cap by default (it caused issues when reached, e.g. nano autohide). To **optionally** cap the JS heap yourself (e.g. 3 GB):

- Windows: `set QTWEBENGINE_CHROMIUM_FLAGS=--js-flags=--max-old-space-size=3072` then run the app.
- Linux/macOS: `QTWEBENGINE_CHROMIUM_FLAGS=--js-flags=--max-old-space-size=3072 python bandcamp_pl_gui.py`

Use **Free memory (reload page)** when you want to bring memory down.
