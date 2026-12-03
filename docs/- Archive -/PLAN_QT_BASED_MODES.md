# Plan: Qt-Based Regular/Mini/Micro Modes

## Overview

Convert regular, mini, and micro modes from webview-based (CSS/JS injection) to custom Qt widget interfaces, similar to nano mode. This will eliminate timing issues, improve reliability, and provide better control over the UI.

## Current State

### Regular Mode
- **Layout**: Cover art + player + tracklist (all visible)
- **Width**: Fixed 260px
- **Implementation**: Webview with CSS/JS injection
- **Issues**: Image viewer and autohide timing problems on startup

### Mini Mode
- **Layout**: Resize to cover art height, player overlays at bottom
- **Features**: Optional autohide player on mouse leave
- **Implementation**: Webview with CSS positioning
- **Issues**: Autohide initialization timing problems

### Micro Mode
- **Layout**: Resize to player height only, cover art visible through transparent player
- **Implementation**: Webview with CSS transparency
- **Issues**: Similar timing issues as mini mode

### Nano Mode (Reference)
- **Status**: ✅ Already implemented as Qt widgets
- **Architecture**: Custom Qt interface, webview hidden in background
- **Performance**: Excellent, no timing issues
- **Pattern**: Extract data via JavaScript, display in Qt widgets, control via JavaScript

## Proposed Architecture

### 1. Base Class: `BasePlayerWidget` (Abstract)

**Purpose**: Shared functionality for all modes

**Responsibilities**:
- Data extraction from webview (cover art, metadata, tracklist, playback state)
- Playback control (play/pause, seek, volume, next/prev)
- State synchronization (update UI from webview state)
- Timer-based updates (progress bar, time display)

**Key Methods**:
```python
class BasePlayerWidget(QWidget):
    def extract_cover_art(self):
        """Extract cover art URL and load into QPixmap"""
        
    def extract_metadata(self):
        """Get artist, album, track name"""
        
    def extract_tracklist(self):
        """Get list of tracks with titles, durations"""
        
    def get_playback_state(self):
        """Get playing/paused, current time, duration"""
        
    def get_current_track(self):
        """Get current track index/number"""
        
    def control_playback(self, action):
        """Play, pause, seek, next, prev, etc."""
        
    def update_ui_from_state(self):
        """Update all UI elements from webview state"""
```

### 2. Regular Mode: `RegularPlayerWidget(QWidget)`

**Layout** (Vertical):
```
┌─────────────────────┐
│   Cover Art         │  (Fixed height, aspect ratio maintained)
│   (QLabel/Pixmap)   │
├─────────────────────┤
│   Player Controls   │  (Play, prev/next track, prev/next album)
│   (QPushButtons)    │
│   Progress Bar      │  (QSlider)
│   Time Display      │  (QLabel)
├─────────────────────┤
│   Tracklist         │  (QListWidget, scrollable)
│   (Scrollable)      │
└─────────────────────┘
```

**Features**:
- All elements visible
- Fixed 260px width (matches current)
- Scrollable tracklist
- Click track to play
- Cover art click opens image viewer (Qt dialog or keep JS modal)

**UI Components**:
- `cover_art_label`: QLabel with QPixmap (scaled to fit)
- `play_pause_btn`: QPushButton
- `prev_track_btn`: QPushButton
- `next_track_btn`: QPushButton
- `prev_album_btn`: QPushButton
- `next_album_btn`: QPushButton
- `shuffle_btn`: QPushButton (checkable)
- `repeat_btn`: QPushButton (checkable)
- `volume_btn`: QPushButton (with popup)
- `progress_bar`: QSlider (horizontal)
- `time_label`: QLabel
- `tracklist_widget`: QListWidget

### 3. Mini Mode: `MiniPlayerWidget(BasePlayerWidget)`

**Layout** (Overlay):
```
┌─────────────────────┐
│                     │
│   Cover Art         │  (Full height, window sized to this)
│   (Background)      │
│                     │
│   ┌───────────────┐ │
│   │ Player        │ │  (Overlaid at bottom, optional autohide)
│   │ (Overlay)     │ │
│   └───────────────┘ │
└─────────────────────┘
```

**Features**:
- Window height = cover art height
- Player overlays at bottom (absolute positioning)
- Autohide on mouse leave (like current implementation)
- Tracklist scrollable below visible area (user can scroll to see it)

**Differences from Regular**:
- Cover art fills entire window
- Player positioned absolutely at bottom
- Autohide logic (mouse enter/leave events)
- Window resizes to cover art dimensions

### 4. Micro Mode: `MicroPlayerWidget(BasePlayerWidget)`

**Layout** (Transparent Overlay):
```
┌─────────────────────┐
│   Cover Art         │  (Visible through transparent player)
│   (Background)      │
│   ┌───────────────┐ │
│   │ Player        │ │  (Semi-transparent, window sized to this)
│   │ (Transparent) │ │
│   └───────────────┘ │
└─────────────────────┘
```

**Features**:
- Window height = player height only
- Player has transparent/semi-transparent background
- Cover art visible behind player
- Tracklist scrollable below visible area

**Differences from Regular**:
- Cover art positioned behind player (z-order)
- Player background: `rgba(20, 20, 20, 0.75)` (semi-transparent)
- Window resizes to player dimensions only
- Cover art scaled to match player height

## Implementation Strategy

### Phase 1: Data Extraction Layer

Create reusable JavaScript functions (similar to nano mode patterns):

1. **`get_cover_art_url()`**
   - Extract cover art image URL from `#tralbum-art-carousel`
   - Return image URL string
   - Handle multiple images (carousel), return first/active

2. **`get_metadata()`**
   - Extract artist from `.tralbum-artist` (remove "by " prefix)
   - Extract album from `.tralbum-name`
   - Extract track name from current track element
   - Return `{artist, album, track}` dict

3. **`get_tracklist()`**
   - Extract all tracks from tracklist
   - Return array of `{index, title, duration, dataNum}` objects
   - Similar to nano mode's track extraction

4. **`get_playback_state()`**
   - Get `audio` element state
   - Return `{isPlaying, currentTime, duration, trackIndex}`
   - Similar to nano mode's state extraction

5. **`get_current_track()`**
   - Get currently playing track index/number
   - Return track identifier

**Reference**: Use nano mode's `_update_cover_art()`, `_update_playback_state()`, etc. as templates

### Phase 2: Base Class Implementation

**File**: Add `BasePlayerWidget` class to `bandcamp_pl_gui.py`

**Key Components**:
```python
class BasePlayerWidget(QWidget):
    def __init__(self, parent_window):
        super().__init__()
        self.parent_window = parent_window
        self._update_timer = QTimer(self)
        self._update_timer.timeout.connect(self._update_playback_state)
        self._update_timer.setInterval(200)  # Update every 200ms
        
    def extract_cover_art(self):
        """Extract and load cover art - returns QPixmap or None"""
        # JavaScript extraction
        # Load image from URL into QPixmap
        # Return pixmap
        
    def extract_metadata(self):
        """Extract artist, album, track - returns dict"""
        # JavaScript extraction
        # Return metadata dict
        
    def extract_tracklist(self):
        """Extract tracklist - returns list of track dicts"""
        # JavaScript extraction
        # Return track list
        
    def get_playback_state(self):
        """Get current playback state - returns dict"""
        # JavaScript extraction
        # Return state dict
        
    def control_playback(self, action, **kwargs):
        """Control playback: 'play', 'pause', 'seek', 'next_track', 'prev_track', etc."""
        # JavaScript execution
        # Similar to nano mode's control methods
        
    def _update_playback_state(self):
        """Timer callback - update UI from webview state"""
        # Get state
        # Update progress bar, time label, play/pause button
```

### Phase 3: Regular Mode Widget

**File**: Add `RegularPlayerWidget` class to `bandcamp_pl_gui.py`

**Inheritance**: Inherit from `BasePlayerWidget` or `QWidget` (if base class not ready)

**Layout**:
- Main layout: `QVBoxLayout`
- Cover art section: `QLabel` with `QPixmap` (fixed height or aspect ratio)
- Player section: `QHBoxLayout` with buttons, progress bar, time label
- Tracklist section: `QListWidget` (scrollable)

**Key Methods**:
```python
class RegularPlayerWidget(QWidget):
    def __init__(self, parent_window):
        super().__init__()
        self.parent_window = parent_window
        self.setup_ui()
        self.setup_data_extraction()
        self.setup_playback_control()
        
    def setup_ui(self):
        """Create all UI elements and layout"""
        
    def setup_data_extraction(self):
        """Setup timers and callbacks for data extraction"""
        
    def setup_playback_control(self):
        """Connect buttons to playback control methods"""
        
    def on_track_clicked(self, item):
        """Handle tracklist item click - play track"""
        
    def on_cover_art_clicked(self):
        """Handle cover art click - open image viewer"""
```

**Integration Points**:
- Replace webview display area with `RegularPlayerWidget` when `mini_mode_state == 0`
- Keep webview hidden but active for playback
- Switch between webview (legacy) and widget (new) based on mode

### Phase 4: Integration with Main Window

**Modifications to `PlayerWindow`**:

1. **Add widget reference**:
   ```python
   self.regular_player_widget = None  # Regular mode Qt widget
   ```

2. **Mode switching logic**:
   ```python
   def apply_mini_mode(self):
       if self.mini_mode_state == 0:
           # Regular mode - use Qt widget
           if self.web_view:
               self.web_view.hide()
           if not self.regular_player_widget:
               self.regular_player_widget = RegularPlayerWidget(self)
               # Add to layout
           self.regular_player_widget.show()
       elif self.mini_mode_state == 1:
           # Mini mode - use Qt widget
           # ...
       elif self.mini_mode_state == 2:
           # Micro mode - use Qt widget
           # ...
   ```

3. **Webview handling**:
   - Keep webview always loaded (for playback)
   - Hide webview when using Qt widgets
   - Webview still handles page loading, URL navigation

### Phase 5: Mini Mode Widget

**File**: Add `MiniPlayerWidget` class

**Inheritance**: Inherit from `BasePlayerWidget` or `RegularPlayerWidget`

**Key Differences**:
- Cover art fills entire widget (background)
- Player positioned absolutely at bottom
- Window resizes to cover art height
- Autohide logic for player

**Implementation**:
```python
class MiniPlayerWidget(RegularPlayerWidget):
    def setup_ui(self):
        super().setup_ui()  # Get base layout
        # Modify: cover art as background
        # Player as absolute positioned overlay
        
    def setup_autohide(self):
        """Setup mouse enter/leave for autohide"""
        # Similar to current mini mode autohide logic
```

### Phase 6: Micro Mode Widget

**File**: Add `MicroPlayerWidget` class

**Inheritance**: Inherit from `BasePlayerWidget` or `RegularPlayerWidget`

**Key Differences**:
- Cover art behind player (z-order)
- Player with transparent background
- Window resizes to player height only
- Cover art scaled to match player height

**Implementation**:
```python
class MicroPlayerWidget(RegularPlayerWidget):
    def setup_ui(self):
        super().setup_ui()  # Get base layout
        # Modify: cover art as background layer
        # Player with transparent background
        # Window size = player height
```

## Data Extraction Patterns (Reuse Nano Mode)

### Cover Art Extraction
```python
def extract_cover_art(self):
    js_code = """
    (function() {
        var albumArt = document.querySelector('#tralbum-art-carousel');
        if (!albumArt) return null;
        
        var activeItem = albumArt.querySelector('.carousel-item.active');
        if (activeItem) {
            var img = activeItem.querySelector('img');
            if (img) {
                // Try data-src, src, or other attributes
                return img.getAttribute('data-src') || img.src || null;
            }
        }
        return null;
    })();
    """
    # Load image from URL into QPixmap
    # Display in QLabel
```

### Playback Control
```python
def _on_play_pause(self):
    js_code = """
    (function() {
        var audio = document.querySelector('audio');
        if (audio) {
            if (audio.paused) {
                audio.play();
            } else {
                audio.pause();
            }
        }
    })();
    """
    self.parent_window.web_view.page().runJavaScript(js_code)
```

### Progress Bar Seeking
```python
def _on_progress_released(self):
    # Get duration
    # Calculate seek position from slider value
    # Seek via JavaScript
    seek_js = f"""
    (function() {{
        var audio = document.querySelector('audio');
        if (audio) {{
            audio.currentTime = {seek_seconds};
        }}
    }})();
    """
```

## Technical Details

### State Synchronization

**Update Timer**:
- Interval: 200ms (balance between responsiveness and performance)
- Updates: Progress bar, time label, play/pause button state
- Trigger: Continuous while widget is visible

**Event-Based Updates**:
- Track changes: Listen for track end events or poll
- Metadata changes: Update on page load
- Cover art changes: Update on page load

### Image Viewer

**Options**:
1. **Keep JavaScript Modal**: Reuse existing image viewer modal code
2. **Qt Dialog**: Create new Qt-based image viewer dialog

**Recommendation**: Start with JavaScript modal (less work), consider Qt dialog later for consistency

### Tracklist Interaction

**Options**:
1. **Integrated Tracklist**: Tracklist widget within player widget
2. **Keep Playlist Sidebar**: Use existing playlist sidebar, sync with player

**Recommendation**: Start with integrated tracklist in regular mode widget, keep playlist sidebar for playlist management

### Window Resizing

**Current**: Fixed 260px width

**Options**:
1. **Keep Fixed**: Maintain 260px width
2. **Allow Resizing**: Make width resizable

**Recommendation**: Keep fixed 260px for now, add resizing later if needed

## Implementation Order

1. ✅ **Create Base Class** (`BasePlayerWidget`)
   - Data extraction methods
   - Playback control methods
   - State update timer

2. ✅ **Implement Regular Mode** (`RegularPlayerWidget`)
   - Full UI layout
   - All controls and displays
   - Tracklist integration
   - Cover art image viewer

3. ✅ **Test Regular Mode**
   - Verify all features work
   - Test playback controls
   - Test tracklist interaction
   - Test image viewer

4. ✅ **Implement Mini Mode** (`MiniPlayerWidget`)
   - Overlay layout
   - Autohide functionality
   - Window resizing

5. ✅ **Implement Micro Mode** (`MicroPlayerWidget`)
   - Transparent overlay
   - Window resizing
   - Cover art background

6. ✅ **Feature Parity**
   - Image viewer
   - All playback controls
   - Settings integration
   - State persistence

7. ✅ **Cleanup**
   - Remove old CSS/JS injection code for modes
   - Remove mode-specific CSS
   - Simplify mode switching logic

## Advantages

1. **Reliability**: No timing issues, no DOM dependencies
2. **Performance**: No full page rendering, native Qt widgets
3. **Maintainability**: Clear separation, easier to debug
4. **Consistency**: All modes use same architecture
5. **Control**: Full Qt control over UI
6. **Reusability**: Base class shared across modes

## Migration Strategy

### Option 1: Gradual (Recommended)
- Add feature flag: `use_qt_widgets` setting
- Implement new widgets alongside existing code
- Allow switching between old/new implementations
- Test thoroughly, then remove old code

### Option 2: All at Once
- Implement all widgets
- Switch all at once
- Remove old code immediately

**Recommendation**: Option 1 (gradual) for safer migration

## Questions/Considerations

1. **Image Viewer**: Keep JavaScript modal or create Qt dialog?
   - **Decision**: Start with JavaScript modal, consider Qt dialog later

2. **Tracklist**: Integrated or keep playlist sidebar?
   - **Decision**: Integrated tracklist in widget, keep sidebar for management

3. **Window Resizing**: Fixed or resizable?
   - **Decision**: Keep fixed 260px for now

4. **Migration**: Gradual or all at once?
   - **Decision**: Gradual with feature flag

5. **Playlist Sidebar**: How to integrate?
   - **Decision**: Keep separate, sync state with player widget

## Reference: Nano Mode Patterns

Nano mode already implements this pattern successfully:
- `NanoPlayerWindow` class
- Data extraction via JavaScript
- Qt widgets for UI
- Playback control via JavaScript
- Timer-based state updates

**Key Files to Reference**:
- `NanoPlayerWindow.__init__()` - Widget setup
- `NanoPlayerWindow.setup_ui()` - UI layout
- `NanoPlayerWindow._update_cover_art()` - Cover art extraction
- `NanoPlayerWindow._update_playback_state()` - State updates
- `NanoPlayerWindow._on_play_pause()` - Playback control
- `NanoPlayerWindow._on_progress_released()` - Seeking

## Next Steps

When ready to implement:

1. Review nano mode implementation for patterns
2. Create `BasePlayerWidget` class
3. Implement `RegularPlayerWidget` with full UI
4. Test with regular mode
5. Implement mini and micro variants
6. Add feature flag for gradual migration
7. Test all modes thoroughly
8. Remove old CSS/JS injection code

---

**Last Updated**: 2024-12-XX
**Status**: Planning Complete - Ready for Implementation

