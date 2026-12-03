# WASAPI Usage Analysis (Discussion Only – No Changes)

## Your understanding

You said WASAPI only runs in image viewer mode and gets paused when loading a URL. This analysis confirms that.

---

## Where WASAPI is used

1. **Definition**
   - `WasapiLoopbackAnalyzer` lives in `modules/audio_loopback.py` (Windows-only, optional deps: numpy, pyaudiowpatch).
   - The main window creates/holds `_wasapi_analyzer` and only starts it when needed via `_ensure_wasapi_analyzer()`.

2. **Call chain**
   - **Only caller of the analyzer:** `_get_wasapi_snapshot()` in `player_window.py`.
   - **Only caller of that:** `_get_image_viewer_audio_snapshot()` in `player_window.py`.
   - **Only caller of that:** the image viewer visualization code in `player_widgets.py`, inside `update_visualization()`, which runs on a timer to drive the viz (spectrum, waveform, etc.).

3. **Conclusion**
   - WASAPI is used **only** for the image viewer’s audio-reactive visualization. It is not used in the main player UI, playlist, or nano player.

---

## Pausing when loading a URL

In `player_widgets.py`, inside `update_visualization()`:

```text
# Pause viz and particles while loading overlay is visible to reduce lag during URL change
if image_viewer_loading_overlay.isVisible():
    return
```

So whenever the image viewer’s loading overlay is visible (e.g. when loading a new URL in the image viewer), the entire visualization update is skipped. That includes the block that calls `_get_image_viewer_audio_snapshot()` (and thus WASAPI). So:

- **WASAPI is not polled** while the image viewer loading overlay is visible.
- When the overlay is hidden again, polling resumes.

No code changes are required for this behavior; it already matches what you described.

---

## Optional note

The analyzer is created **lazily** the first time a snapshot is requested (when the user has the image viewer open and the viz is actually running). If the image viewer is never opened, or the viz is off, WASAPI is never started. So impact is limited to “image viewer + viz on” usage.
