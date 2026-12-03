# Mini Mode Window Height Issue - Fix Documentation

## Problem
Mini mode window was displaying at an incorrect height (~770px instead of the expected ~260px + title bar). This caused the window to be much taller than it should be, making it look broken and not matching the intended compact design.

### Symptoms
- Mini mode window was approximately 770px tall (not including title bar)
- Window should have been ~260px (cover art) + title bar height (~30-40px) = ~290-300px total
- The extra ~508px was being added incorrectly
- Album art was displaying correctly at 260px, but the window container was too tall

## Root Cause
The issue was caused by **two conflicting height calculation methods** running simultaneously:

1. **`_resize_mini_mode_for_playlist()`** - The correct method for Qt widgets
   - Uses fixed 260px for cover art height
   - Correctly calculates: `base_height = 260 + title_bar_height`
   - Designed for the current Qt widget implementation

2. **`resize_to_mini_mode()`** - Legacy method from webview implementation
   - Dynamically calculates cover art height from webview DOM using JavaScript
   - Could return variable heights (400px, 508px, or other values)
   - Was designed for the old webview-based approach where cover art size varied
   - Was still being called even when using Qt widgets

### Why It Happened
When the app was migrated from webview to Qt widgets:
- The cover art widget was set to a fixed 260px height
- The new `_resize_mini_mode_for_playlist()` method correctly used this fixed height
- However, `resize_to_mini_mode()` was still being called (from `toggle_playlist()` and other places)
- This legacy method would calculate a much larger height from the webview DOM
- The larger height would override the correct 260px calculation, causing the window to be too tall

## Solution
Modified `resize_to_mini_mode()` to detect when Qt widgets are being used and delegate to the correct method:

```python
def resize_to_mini_mode(self, retry_count=0):
    """Resize window to cover art height only (maintain width, player overlays via CSS)"""
    # CRITICAL: If using Qt widgets, use fixed 260px height instead of calculating from webview
    # The Qt widget approach uses a fixed 260px cover art, so we should use that
    use_qt = getattr(self, 'use_qt_widgets', True)
    if use_qt:
        # Use the fixed height calculation from _resize_mini_mode_for_playlist
        # This ensures consistent 260px height for Qt widgets
        playlist_visible = hasattr(self, 'playlist_sidebar') and self.playlist_sidebar and self.playlist_sidebar.isVisible() and not self.playlist_detached
        if hasattr(self, '_resize_mini_mode_for_playlist'):
            self._resize_mini_mode_for_playlist(playlist_visible)
        return
    
    # ... rest of legacy webview code ...
```

### Key Changes
1. **Early detection**: Check if Qt widgets are enabled before doing any calculations
2. **Delegation**: If Qt widgets are used, delegate to `_resize_mini_mode_for_playlist()` which uses the correct fixed 260px height
3. **Backward compatibility**: Legacy webview code remains intact for any edge cases

## Technical Details

### Correct Height Calculation (Qt Widgets)
- **Cover art**: Fixed 260px (square, matches width)
- **Title bar**: ~30-40px (varies by system)
- **Base height**: 260px + title_bar_height
- **With playlist**: base_height + playlist_height (230px expanded, ~34px minimized)
- **Without playlist**: base_height only

### Legacy Height Calculation (Webview)
- **Cover art**: Dynamically calculated from DOM (could be 400px, 508px, or other values)
- **Window padding**: Title bar + controls bar
- **Playlist title bar**: 35px if visible
- **Total**: `cover_art_height + window_padding + playlist_title_bar - 88px`
- This calculation was causing the extra height

## Files Modified
- `Bandcamp Player/bandcamp_pl_gui.py`
  - `resize_to_mini_mode()` method (line ~22425)
  - Added Qt widget detection and delegation logic

## Result
- Mini mode window now correctly displays at ~260px + title bar height
- Window height is consistent and matches the cover art size
- Playlist visibility correctly adds/removes height as expected
- No more extra ~508px being added to the window height

## Related Issues
This fix also resolved:
- Playlist toggle breaking in mini mode (the incorrect height was causing layout issues)
- Window being too tall when playlist was hidden
- Inconsistent window sizing when switching between modes

## Testing
To verify the fix:
1. Switch to mini mode - window should be ~290-300px tall (260px cover art + title bar)
2. Toggle playlist on - window should grow by 230px (expanded) or ~34px (minimized)
3. Toggle playlist off - window should return to ~290-300px
4. Switch between modes - height should be consistent and correct

