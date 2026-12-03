# Fix: Play/Pause Unresponsive After Auto-Progression (AbortError)

## Issue

After the player auto-progressed to the next album, playback could appear to stall: pressing Play (or using AutoHotkey play/pause) had no effect until the new page eventually finished loading and the UI “recovered.”

The browser console showed:

```text
js: Uncaught (in promise) AbortError: The play() request was interrupted by a call to pause(). https://goo.gl/LdLk22
```

## Cause

1. **Next album load** – When “Repeat Off + continuous playback” loads the next album, the app starts a new page load and shows the loading overlay (with a 12s failsafe if `loadFinished` never fires).
2. **Slow load** – On slow networks or heavy pages, `loadFinished` can fire many seconds later (e.g. 30+ seconds). Until then the Bandcamp player page is still loading.
3. **Play during load** – If the user (or AutoHotkey) triggers play/pause while the page is still loading, the app immediately ran the play/pause JavaScript. That called Bandcamp’s `player.play()` (or clicked the play button) before the page was ready.
4. **AbortError** – `HTMLMediaElement.play()` returns a Promise. Bandcamp’s own logic (or navigation) can call `pause()` during load, which interrupts the in-flight `play()` and causes the browser to reject the promise with `AbortError: The play() request was interrupted by a call to pause()`.
5. **Stuck UX** – The failed play left the player in an inconsistent state so that further play attempts seemed to do nothing until the load completed and normal logic took over.

So the root cause was a **race**: we were sending play/pause to the page before it was ready, leading to an aborted play and the appearance of an unresponsive player.

## Fix (in `modules/player_window.py`)

1. **Guard in `_trigger_play_pause`**  
   If the page is still loading (`is_loading` or `_url_we_are_loading`), we no longer run the play/pause JavaScript. We set `_play_pending_after_load = True` and return, avoiding `play()` during load and thus the AbortError.

2. **Run pending play when load finishes**  
   In both:
   - `force_hide_overlay()` (failsafe / 1800 ms path), and  
   - the fade animation’s `hide_overlay()` (normal completion path),  
   we check `_play_pending_after_load`. If set, we clear it and run `_trigger_play_pause()` once after a 400 ms delay so the page is ready. A play press (or AHK) during load is therefore executed once the new page is ready.

3. **Clear on new load**  
   In `load_url()`, when starting a new load we set `_play_pending_after_load = False` so a pending play from a previous load is not applied to the new one.

## Result

- Play/pause (including AutoHotkey) during a slow or long load no longer triggers the interrupted `play()` or leaves the player stuck.
- Any play request made while the page is loading is deferred and run once the new album page has finished loading.
