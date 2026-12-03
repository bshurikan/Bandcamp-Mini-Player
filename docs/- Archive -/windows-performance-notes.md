# Windows 10 vs Windows 11: Performance and Load Times

Bandcamp Player may start and load pages faster on **Windows 11** than on **Windows 10**. This document explains why and what you can do on Windows 10.

---

## Why Windows 11 Often Feels Faster

### Chromium / WebEngine

The player uses **PyQt6** with **QWebEngineView** (Chromium). Chromium and the OS interact in ways that favor newer Windows:

- **GPU and compositing** — Windows 11’s graphics stack (DirectX, DWM, drivers) is newer. Chromium’s GPU process and compositing tend to run more efficiently, so the first paint and scrolling feel quicker.
- **Process and sandbox** — Layout and sandboxing can be slightly more efficient on Windows 11, reducing overhead at startup and during page loads.
- **Optimizations** — Newer Chromium builds are tuned for current Windows APIs; the same app can legitimately run and load faster on Windows 11.

### OS Scheduling and I/O

- **Thread scheduling** and **I/O** (disk and network) have improved in Windows 11.
- **Foreground boost** and power behavior often make the active app more responsive.
- **Memory management** and caching can reduce “cold” startup cost.

On Windows 10, the same hardware can have a bit more overhead and variance, which shows up as slower startup and load times.

### Security and Antivirus

- **Windows Defender** and other antivirus software can be more aggressive on Windows 10 (e.g. scanning new processes, Python, or Chromium subprocesses).
- That can add one-time or repeated delays during startup and first load, especially on first run or after an update.

On Windows 11, defaults and behavior are often a bit lighter for typical desktop apps.

### Drivers and Hardware Support

- Windows 11 typically ships with **newer driver models** and better support for modern GPUs and storage.
- On Windows 10, older or generic drivers (especially for integrated or older GPUs) can make Chromium’s GPU path slower or cause fallbacks that hurt performance.

---

## What You Can Do on Windows 10

- **Antivirus exclusions** — If you trust the app, add the Bandcamp Player folder (or executable) to Windows Defender/antivirus exclusions to reduce scan-induced stalls during startup and load.
- **Power plan** — Use **High performance** or **Balanced** with a preference for performance; avoid **Power saver** when you care about load times.
- **Updates** — Keep Windows 10 and GPU/storage drivers up to date; newer drivers often improve Chromium’s behavior.
- **Hardware** — The same machine will usually feel faster on Windows 11; on Windows 10, an SSD and sufficient RAM help the most.

---

## Built-in Startup Rescue

If startup or the first page load hangs (e.g. Chromium’s `loadFinished` doesn’t fire, which can happen more often on Windows 10), the app has **rescue logic**:

- A **backup deferred init** runs after a few seconds if the initial startup step didn’t complete.
- A **loading overlay failsafe** hides the overlay and continues (with a shorter timeout on the first load) so the app doesn’t stay stuck.
- An optional **automatic reload** gives the page a second chance to finish loading.

These don’t remove the underlying Windows 10 overhead but help the app recover and stay usable when startup or load is slow or stuck.

---

## Summary

The performance gap is mainly due to the **operating system and Chromium** (scheduling, graphics, I/O, antivirus), not application logic. Bandcamp Player is designed to behave well on both Windows 10 and 11; the rescue and timeout behavior is tuned so that slower or hung starts on Windows 10 still result in a usable player.
