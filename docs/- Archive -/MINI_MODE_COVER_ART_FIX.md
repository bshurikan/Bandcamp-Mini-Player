# Mini Mode Cover Art Not Loading on URL Change - Fix Documentation

## Problem
When changing URLs in mini mode, the cover art was not updating to reflect the newly loaded album. The cover art would remain showing the previous album's artwork.

## Root Cause
The `on_page_loaded()` method had conditional logic that separated mode-specific updates from playlist sidebar updates. However, mini mode uses the same `regular_player_widget` as regular mode, and the cover art update logic was not being explicitly triggered for mini mode when URLs changed.

## Solution
The fix involved three key components:

### 1. Cover Art Preloading System
**Location:** `PlayerWindow._preload_cover_art()` (line ~15712)

- When a page loads, the cover art image URL is extracted from the DOM via JavaScript
- The image is preloaded into a shared cache (`_cover_art_cache`) before any player widget requests it
- This ensures all modes have immediate access to the cover art without individual network requests

### 2. Unified Cover Art Update
**Location:** `PlayerWindow._update_all_modes_cover_art()` (line ~15832)

- Updates all player modes (regular, mini, micro, nano) from the cached pixmap
- Ensures consistent cover art display across all modes
- Handles mode-specific scaling requirements (e.g., micro mode needs top-aligned cropping)

### 3. Explicit Mini Mode Cover Art Update
**Location:** `PlayerWindow.on_page_loaded()` (line ~17307)

The critical fix was adding explicit cover art update logic for mini mode:

```python
elif self.mini_mode_state == 1 and self.regular_player_widget:
    # Mini mode uses regular_player_widget (tracklist is hidden)
    # Update cover art in mini mode
    QTimer.singleShot(300, self.regular_player_widget._update_cover_art)
```

**Why this was necessary:**
- Mini mode shares the same `regular_player_widget` as regular mode
- The conditional logic in `on_page_loaded()` checks `mini_mode_state == 0` for regular mode updates
- Without the explicit `elif self.mini_mode_state == 1` check, mini mode cover art updates were being skipped
- The 300ms delay ensures the DOM is ready and the cover art URL is available

## Implementation Details

1. **Preloading Flow:**
   - `on_page_loaded()` calls `_preload_cover_art()` first (line 17298)
   - JavaScript extracts cover art URL from `#tralbum-art-carousel`
   - Image is fetched and cached in `_cover_art_cache`
   - When cached, `_update_all_modes_cover_art()` is called to update all widgets

2. **Mode-Specific Updates:**
   - Regular mode (`mini_mode_state == 0`): Updates cover art and tracklist
   - Mini mode (`mini_mode_state == 1`): Explicitly updates cover art (uses same widget as regular mode)
   - Micro mode (`mini_mode_state == 2`): Updates cover art with micro-specific scaling

3. **Cache Management:**
   - Cache is cleared when URL changes (`_current_cover_art_url` comparison)
   - Prevents showing stale cover art from previous albums
   - All modes share the same cache for consistency

## Result
Cover art now updates correctly in mini mode when URLs change, providing a seamless experience when switching between albums. The preloading system also ensures faster cover art loading across all modes.

