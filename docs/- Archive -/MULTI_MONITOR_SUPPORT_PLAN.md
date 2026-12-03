# Multi-Monitor Support Implementation Plan

## Problem Statement

Currently, when windows (main player, detached playlist, or nano player) are closed on a secondary monitor, they restore/launch on the primary monitor instead of remembering which monitor they were on. This happens because:

1. `saveGeometry()`/`restoreGeometry()` save absolute screen coordinates
2. When a monitor is disconnected or screen layout changes, Qt can't place the window at the saved coordinates
3. Qt falls back to primary screen without validation

## Solution Overview

Implement a **hybrid approach** that:
- Saves screen identification along with geometry
- Validates saved positions against available screens on restore
- Falls back gracefully when monitors are disconnected
- Works for all windows: main player, detached playlist, and nano player

## Implementation Steps

### Step 1: Create Helper Functions for Screen Management

**Location:** Add to `PlayerWindow` class (around line 8000-8500, near other initialization code)

**Functions to create:**

```python
def _get_screen_info(self, window):
    """Get screen information for a window
    
    Returns:
        dict: {'screen_name': str, 'screen_index': int, 'screen_geometry': QRect}
    """
    try:
        screen = window.screen() if window else self.screen()
        if screen:
            screens = QApplication.screens()
            return {
                'screen_name': screen.name(),
                'screen_index': screens.index(screen) if screen in screens else 0,
                'screen_geometry': screen.geometry()
            }
    except Exception as e:
        logger.debug(f"Error getting screen info: {e}")
    return None

def _find_screen_by_name(self, screen_name):
    """Find a screen by its name
    
    Args:
        screen_name: Name of the screen to find
        
    Returns:
        QScreen or None
    """
    if not screen_name:
        return None
    screens = QApplication.screens()
    return next((s for s in screens if s.name() == screen_name), None)

def _find_closest_screen(self, point):
    """Find the screen closest to a given point
    
    Args:
        point: QPoint with absolute coordinates
        
    Returns:
        QScreen or primary screen
    """
    screens = QApplication.screens()
    if not screens:
        return QApplication.primaryScreen()
    
    if len(screens) == 1:
        return screens[0]
    
    # Find screen with closest center point
    closest_screen = min(screens, 
        key=lambda s: ((s.geometry().center().x() - point.x())**2 + 
                      (s.geometry().center().y() - point.y())**2)**0.5)
    return closest_screen

def _validate_and_adjust_position(self, window, saved_pos, saved_size=None):
    """Validate a saved position is on a valid screen and adjust if needed
    
    Args:
        window: The window widget to position
        saved_pos: QPoint with saved position
        saved_size: Optional QSize with saved size
        
    Returns:
        tuple: (validated_pos, target_screen)
    """
    # Check if position is on any valid screen
    screen = QApplication.screenAt(saved_pos)
    
    if screen:
        # Position is valid, use it
        return saved_pos, screen
    
    # Position is off-screen, find closest screen
    target_screen = self._find_closest_screen(saved_pos)
    if not target_screen:
        target_screen = QApplication.primaryScreen()
    
    # Calculate new position: center on target screen or use saved position if it fits
    screen_geom = target_screen.availableGeometry()
    size = saved_size if saved_size else (window.size() if window else QSize(800, 600))
    
    # Try to keep relative position within screen if possible
    new_x = max(screen_geom.left(), 
                min(saved_pos.x(), screen_geom.right() - size.width()))
    new_y = max(screen_geom.top(), 
                min(saved_pos.y(), screen_geom.bottom() - size.height()))
    
    # If saved position is way off, center on screen instead
    if (abs(new_x - saved_pos.x()) > screen_geom.width() or 
        abs(new_y - saved_pos.y()) > screen_geom.height()):
        new_x = screen_geom.center().x() - size.width() // 2
        new_y = screen_geom.center().y() - size.height() // 2
    
    return QPoint(new_x, new_y), target_screen
```

### Step 2: Update Main Window Geometry Save/Restore

**Location 1: Save geometry (around line 22895-22900)**

**Current code:**
```python
geometry = self.saveGeometry()
self.settings["window_geometry"] = geometry.toHex().data().decode()
```

**New code:**
```python
geometry = self.saveGeometry()
self.settings["window_geometry"] = geometry.toHex().data().decode()

# Also save screen information
screen_info = self._get_screen_info(self)
if screen_info:
    self.settings["window_screen_name"] = screen_info['screen_name']
    self.settings["window_screen_index"] = screen_info['screen_index']
```

**Location 2: Restore geometry (around line 8167-8183)**

**Current code:**
```python
geometry = self.settings.get("window_geometry")
if geometry:
    try:
        geometry_bytes = QByteArray.fromHex(geometry.encode())
        self.restoreGeometry(geometry_bytes)
        # Always use default height for regular mode
        self.resize(self.width(), WINDOW_DEFAULT_HEIGHT)
    except Exception as e:
        logger.warning(f"Could not restore window geometry: {e}")
        self.resize(WINDOW_DEFAULT_WIDTH, WINDOW_DEFAULT_HEIGHT)
```

**New code:**
```python
geometry = self.settings.get("window_geometry")
if geometry:
    try:
        geometry_bytes = QByteArray.fromHex(geometry.encode())
        self.restoreGeometry(geometry_bytes)
        
        # Validate position is on a valid screen
        saved_pos = self.pos()
        validated_pos, target_screen = self._validate_and_adjust_position(
            self, saved_pos, self.size())
        
        # If position was adjusted, move window
        if validated_pos != saved_pos:
            logger.info(f"Adjusted window position from {saved_pos} to {validated_pos} "
                       f"(screen: {target_screen.name() if target_screen else 'primary'})")
            self.move(validated_pos)
        
        # Set screen if different from current
        if target_screen and target_screen != self.screen():
            self.setScreen(target_screen)
        
        # Always use default height for regular mode
        self.resize(self.width(), WINDOW_DEFAULT_HEIGHT)
    except Exception as e:
        logger.warning(f"Could not restore window geometry: {e}")
        self.resize(WINDOW_DEFAULT_WIDTH, WINDOW_DEFAULT_HEIGHT)
else:
    self.resize(WINDOW_DEFAULT_WIDTH, WINDOW_DEFAULT_HEIGHT)
```

### Step 3: Update Detached Playlist Position Save/Restore

**Location 1: Save position (around line 19793-19804)**

**Current code:**
```python
pos = self.detached_playlist_window.pos()
size = self.detached_playlist_window.size()
# Save absolute position
self.playlist_detached_position = (pos.x(), pos.y())
```

**New code:**
```python
pos = self.detached_playlist_window.pos()
size = self.detached_playlist_window.size()
# Save absolute position
self.playlist_detached_position = (pos.x(), pos.y())

# Also save screen information
screen_info = self._get_screen_info(self.detached_playlist_window)
if screen_info:
    self.settings["playlist_detached_screen_name"] = screen_info['screen_name']
    self.settings["playlist_detached_screen_index"] = screen_info['screen_index']
```

**Location 2: Restore position (find where detached playlist is created/shown)**

**Search for:** `playlist_detached_position` or where detached window is positioned

**Add validation:**
```python
saved_pos_tuple = self.settings.get("playlist_detached_position")
if saved_pos_tuple:
    saved_pos = QPoint(saved_pos_tuple[0], saved_pos_tuple[1])
    saved_size = self._parse_size_string(self.settings.get("playlist_detached_size", "260x638"))
    
    # Validate position
    validated_pos, target_screen = self._validate_and_adjust_position(
        self.detached_playlist_window, saved_pos, saved_size)
    
    # Move window
    self.detached_playlist_window.move(validated_pos)
    if saved_size:
        self.detached_playlist_window.resize(saved_size)
    
    # Set screen if different
    if target_screen and target_screen != self.detached_playlist_window.screen():
        self.detached_playlist_window.setScreen(target_screen)
    
    if validated_pos != saved_pos:
        logger.info(f"Adjusted detached playlist position from {saved_pos} to {validated_pos}")
```

### Step 4: Update Nano Player Position Save/Restore

**Location 1: Save position (around line 27273-27281)**

**Current code in `_save_nano_position()`:**
```python
pos = self.pos()
self.parent_window.settings['nano_player_position'] = [pos.x(), pos.y()]
```

**New code:**
```python
pos = self.pos()
self.parent_window.settings['nano_player_position'] = [pos.x(), pos.y()]

# Also save screen information
screen_info = self.parent_window._get_screen_info(self)
if screen_info:
    self.parent_window.settings['nano_player_screen_name'] = screen_info['screen_name']
    self.parent_window.settings['nano_player_screen_index'] = screen_info['screen_index']
```

**Location 2: Restore position (around line 23265-23266 and 27213)**

**Find where nano player position is restored and add validation:**
```python
saved_pos = parent_window.settings.get("nano_player_position", None)
if saved_pos:
    pos = QPoint(saved_pos[0], saved_pos[1])
    size = self._parse_nano_size_string(parent_window.settings.get("nano_player_size", "510x50"))
    
    # Validate position
    validated_pos, target_screen = parent_window._validate_and_adjust_position(
        self, pos, size)
    
    # Move window
    self.move(validated_pos)
    if size:
        self.resize(size)
    
    # Set screen if different
    if target_screen and target_screen != self.screen():
        self.setScreen(target_screen)
    
    if validated_pos != pos:
        logger.info(f"Adjusted nano player position from {pos} to {validated_pos}")
```

### Step 5: Add Helper Method for Parsing Size Strings

**Location:** Add to `PlayerWindow` class

```python
def _parse_size_string(self, size_str):
    """Parse size string like '510x50' into QSize
    
    Args:
        size_str: String in format 'WIDTHxHEIGHT'
        
    Returns:
        QSize or None
    """
    if not size_str:
        return None
    try:
        parts = size_str.split('x')
        if len(parts) == 2:
            return QSize(int(parts[0]), int(parts[1]))
    except (ValueError, AttributeError):
        pass
    return None
```

## Testing Checklist

### Setup Requirements
- [ ] Two monitors connected
- [ ] Monitors arranged in different configurations (side-by-side, stacked, etc.)
- [ ] Test with different primary monitor settings

### Test Cases

#### Main Window
- [ ] Move main window to secondary monitor, close app, reopen → should restore on secondary monitor
- [ ] Move main window to secondary monitor, disconnect secondary monitor, reopen app → should restore on primary monitor (graceful fallback)
- [ ] Move main window to secondary monitor, rearrange monitors, reopen app → should restore on correct monitor or closest valid screen
- [ ] Test with window in different modes (regular, mini, micro)

#### Detached Playlist
- [ ] Detach playlist, move to secondary monitor, close app, reopen → should restore on secondary monitor
- [ ] Detach playlist, move to secondary monitor, disconnect monitor, reopen app → should restore on primary monitor
- [ ] Detach playlist, move to secondary monitor, close playlist, reopen → should restore on secondary monitor

#### Nano Player
- [ ] Enter nano mode, move to secondary monitor, close app, reopen → should restore on secondary monitor
- [ ] Enter nano mode, move to secondary monitor, disconnect monitor, reopen app → should restore on primary monitor
- [ ] Enter nano mode, move to secondary monitor, exit nano mode, re-enter → should restore on secondary monitor

#### Edge Cases
- [ ] Test with only one monitor (should work normally)
- [ ] Test with monitors disconnected during app runtime
- [ ] Test with monitors reconnected during app runtime
- [ ] Test with monitor arrangement changed (e.g., swapped left/right)
- [ ] Test with different DPI/scaling on different monitors
- [ ] Test with window partially off-screen (should be adjusted to on-screen)

## Implementation Order

1. **Phase 1:** Add helper functions (`_get_screen_info`, `_find_screen_by_name`, `_find_closest_screen`, `_validate_and_adjust_position`, `_parse_size_string`)
2. **Phase 2:** Update main window save/restore
3. **Phase 3:** Update detached playlist save/restore
4. **Phase 4:** Update nano player save/restore
5. **Phase 5:** Testing and refinement

## Notes

- Screen names can change between sessions (especially on Windows), so we save both name and index as fallback
- The validation function should be conservative: if a position is even slightly off-screen, adjust it
- Consider adding a user preference to disable multi-monitor support if it causes issues
- Log all position adjustments for debugging
- The `setScreen()` method may not work on all platforms - test thoroughly

## Future Enhancements

- Add UI option to "Reset window positions" if user gets windows stuck off-screen
- Add preference to remember monitor per window type (e.g., always open nano player on secondary monitor)
- Add visual indicator when window position is adjusted (optional, for debugging)

## Files to Modify

1. `bandcamp_pl_gui.py` - Main implementation file
   - Add helper functions
   - Update geometry save/restore for main window
   - Update position save/restore for detached playlist
   - Update position save/restore for nano player

## Settings Keys to Add

- `window_screen_name` - Screen name for main window
- `window_screen_index` - Screen index for main window (backup)
- `playlist_detached_screen_name` - Screen name for detached playlist
- `playlist_detached_screen_index` - Screen index for detached playlist (backup)
- `nano_player_screen_name` - Screen name for nano player
- `nano_player_screen_index` - Screen index for nano player (backup)

These are additive - existing settings will continue to work, new settings provide additional information for better multi-monitor support.

