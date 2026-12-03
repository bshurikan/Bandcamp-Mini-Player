# Nano Player Marquee Scrolling Implementation Plan

## Overview

Add marquee/ticker-style scrolling text to the nano player's album and track lists when text doesn't fit. Similar to Winamp's classic behavior, where long text scrolls horizontally to reveal the full content.

## Current Implementation

- **Track List**: `QListWidget` (`self._track_list`) with `NanoMenuDelegate` for custom painting
- **Album List**: `QListWidget` (`self._album_list`) with `NanoMenuDelegate` for custom painting
- **Text Display**: Currently uses `QFontMetrics.elidedText()` to truncate with "..." when text is too long
- **Context Menu**: Already exists at `contextMenuEvent()` (line 24622)

## Implementation Options

### Option 1: Custom Delegate with Animation (Recommended)

**Approach**: Extend `NanoMenuDelegate` to detect when text is too long and animate scrolling.

**Pros:**
- Works with existing `QListWidget` structure
- Minimal changes to existing code
- Can be toggled per-item or globally
- Smooth animation using `QPropertyAnimation` or `QTimer`
- Only scrolls when text actually overflows

**Cons:**
- Requires custom painting logic
- Need to track animation state per item
- More complex than CSS-based solutions

**Implementation Details:**
```python
class MarqueeNanoMenuDelegate(NanoMenuDelegate):
    """Extended delegate with marquee scrolling for long text"""
    
    def __init__(self, enable_marquee=True):
        super().__init__()
        self.enable_marquee = enable_marquee
        self._marquee_positions = {}  # Track scroll position per item
        self._marquee_timer = QTimer()
        self._marquee_timer.timeout.connect(self._update_marquee)
        self._marquee_timer.setInterval(30)  # ~30fps
        self._marquee_speed = 1  # pixels per frame
        self._marquee_pause = 60  # frames to pause at start/end
    
    def paint(self, painter, option, index):
        text = index.data(Qt.ItemDataRole.DisplayRole)
        if not text or not self.enable_marquee:
            return super().paint(painter, option, index)
        
        # Check if text fits
        metrics = QFontMetrics(option.font)
        text_width = metrics.horizontalAdvance(str(text))
        available_width = option.rect.width() - 16  # Account for padding
        
        if text_width <= available_width:
            # Text fits, no scrolling needed
            return super().paint(painter, option, index)
        
        # Text doesn't fit - enable marquee
        item_id = id(index)  # Unique identifier for item
        if item_id not in self._marquee_positions:
            self._marquee_positions[item_id] = {
                'position': 0,
                'pause_counter': self._marquee_pause,
                'direction': 1  # 1 = scrolling right, -1 = scrolling left
            }
        
        marquee_state = self._marquee_positions[item_id]
        
        # Calculate scroll position
        max_scroll = text_width - available_width + 20  # Extra padding for smooth loop
        
        # Update position
        if marquee_state['pause_counter'] > 0:
            marquee_state['pause_counter'] -= 1
        else:
            marquee_state['position'] += marquee_state['direction'] * self._marquee_speed
            
            # Check bounds
            if marquee_state['position'] >= max_scroll:
                marquee_state['direction'] = -1
                marquee_state['pause_counter'] = self._marquee_pause
            elif marquee_state['position'] <= 0:
                marquee_state['direction'] = 1
                marquee_state['pause_counter'] = self._marquee_pause
        
        # Start timer if not running
        if not self._marquee_timer.isActive():
            self._marquee_timer.start()
        
        # Paint scrolling text
        text_rect = option.rect.adjusted(8, 2, -8, -2)
        clip_rect = text_rect
        
        painter.save()
        painter.setClipRect(clip_rect)
        
        # Draw text at scroll position
        x_offset = text_rect.left() - marquee_state['position']
        text_rect_scrolled = QRect(x_offset, text_rect.top(), text_width, text_rect.height())
        
        # Use same styling as parent
        is_current = index.data(Qt.ItemDataRole.UserRole + 1)
        if is_current:
            painter.setPen(QColor(74, 144, 226))
        else:
            painter.setPen(QColor(224, 224, 224))  # Default text color
        
        painter.setFont(option.font)
        painter.drawText(text_rect_scrolled, Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, str(text))
        
        painter.restore()
        
        # Request repaint for animation
        if hasattr(option.widget, 'viewport'):
            option.widget.viewport().update()
```

**Usage:**
```python
# In nano player initialization
self.nano_marquee_enabled = parent_window.settings.get("nano_marquee_enabled", True)
delegate = MarqueeNanoMenuDelegate(enable_marquee=self.nano_marquee_enabled)
self._track_list.setItemDelegate(delegate)
self._album_list.setItemDelegate(delegate)
```

---

### Option 2: CSS-Based Marquee (Limited)

**Approach**: Use CSS `animation` and `transform` properties.

**Pros:**
- Simple CSS implementation
- Hardware-accelerated
- No Python animation code needed

**Cons:**
- **Major Limitation**: PyQt6's `QListWidget` doesn't support CSS animations on item text
- CSS can only style the widget container, not individual list items
- Would require custom widget replacement (not feasible with QListWidget)

**Verdict**: Not viable for `QListWidget` items.

---

### Option 3: Custom Widget Replacement

**Approach**: Replace `QListWidgetItem` text with a custom `QLabel` widget that has marquee capability.

**Pros:**
- Full control over text rendering
- Can use `QPropertyAnimation` on widget properties
- Clean separation of concerns

**Cons:**
- Requires significant refactoring
- `QListWidget` items can contain widgets, but it's complex
- Performance overhead (many widget instances)
- Breaks existing delegate-based highlighting

**Implementation Complexity**: High

---

### Option 4: Hybrid Approach - Custom Widget for Long Items Only

**Approach**: Detect long text, replace item with custom widget only when needed.

**Pros:**
- Best of both worlds
- Only creates widgets when necessary
- Can fall back to delegate for short text

**Cons:**
- Complex item management
- Need to handle item updates dynamically
- Mixing delegate and widget painting can be tricky

---

## Recommended Solution: Option 1 (Custom Delegate with Animation)

### Why Option 1?

1. **Minimal Code Changes**: Works with existing `NanoMenuDelegate`
2. **Performance**: No widget overhead, just painting
3. **Flexibility**: Can be toggled on/off, per-item or globally
4. **Compatibility**: Works with existing highlighting and styling
5. **Winamp-like**: Smooth, continuous scrolling

### Implementation Plan

#### Step 1: Create Marquee Delegate Class

**Location**: After `NanoMenuDelegate` class (around line 3530)

**Features:**
- Extends `NanoMenuDelegate`
- Detects text overflow automatically
- Smooth scrolling animation
- Pauses at start/end before reversing
- Configurable speed and pause duration

#### Step 2: Add Settings

**Location**: In `PlayerWindow.__init__` (around line 8083)

```python
self.nano_marquee_enabled = self.settings.get("nano_marquee_enabled", True)
self.nano_marquee_speed = self.settings.get("nano_marquee_speed", 1)  # pixels per frame
self.nano_marquee_pause = self.settings.get("nano_marquee_pause", 60)  # frames to pause
```

#### Step 3: Update Delegate Initialization

**Location 1**: Track list (around line 25487)
```python
track_delegate = MarqueeNanoMenuDelegate(enable_marquee=self.nano_marquee_enabled)
track_delegate.set_marquee_speed(self.nano_marquee_speed)
track_delegate.set_marquee_pause(self.nano_marquee_pause)
self._track_list.setItemDelegate(track_delegate)
```

**Location 2**: Album list (around line 26067)
```python
album_delegate = MarqueeNanoMenuDelegate(enable_marquee=self.nano_marquee_enabled)
album_delegate.set_marquee_speed(self.nano_marquee_speed)
album_delegate.set_marquee_pause(self.nano_marquee_pause)
self._album_list.setItemDelegate(album_delegate)
```

#### Step 4: Add Context Menu Option

**Location**: In `NanoPlayerWindow.contextMenuEvent()` (around line 24700, after autohide options)

```python
menu.addSeparator()

# Marquee Scrolling toggle
marquee_action = QAction("Marquee Scrolling", self)
marquee_action.setCheckable(True)
marquee_action.setChecked(self.nano_marquee_enabled)
def toggle_marquee():
    self.nano_marquee_enabled = not self.nano_marquee_enabled
    self.parent_window.settings['nano_marquee_enabled'] = self.nano_marquee_enabled
    self.parent_window.save_settings()
    
    # Update delegates
    track_delegate = MarqueeNanoMenuDelegate(enable_marquee=self.nano_marquee_enabled)
    track_delegate.set_marquee_speed(self.parent_window.nano_marquee_speed)
    track_delegate.set_marquee_pause(self.parent_window.nano_marquee_pause)
    self._track_list.setItemDelegate(track_delegate)
    
    album_delegate = MarqueeNanoMenuDelegate(enable_marquee=self.nano_marquee_enabled)
    album_delegate.set_marquee_speed(self.parent_window.nano_marquee_speed)
    album_delegate.set_marquee_pause(self.parent_window.nano_marquee_pause)
    self._album_list.setItemDelegate(album_delegate)
    
    # Force repaint
    self._track_list.viewport().update()
    self._album_list.viewport().update()
marquee_action.triggered.connect(toggle_marquee)
menu.addAction(marquee_action)
```

#### Step 5: Handle List Updates

**Important**: When lists are updated (track/album changes), need to:
- Clear marquee state cache
- Restart animation if needed
- Update delegates if settings changed

**Location**: In methods that populate lists (`_update_track_menu`, `_update_album_menu`)

```python
# Clear marquee state when list is repopulated
if hasattr(self._track_list.itemDelegate(), '_marquee_positions'):
    self._track_list.itemDelegate()._marquee_positions.clear()
```

## Animation Details

### Scrolling Behavior

1. **Initial State**: Text starts at position 0 (left-aligned)
2. **Pause**: Waits `marquee_pause` frames before starting
3. **Scroll Right**: Text scrolls left (revealing right side) until end is visible
4. **Pause**: Waits at end
5. **Scroll Left**: Text scrolls back to start
6. **Loop**: Repeats

### Performance Considerations

- **Frame Rate**: 30fps (33ms interval) is smooth and performant
- **Speed**: 1 pixel per frame = ~30 pixels/second (adjustable)
- **Memory**: Minimal - only stores position per visible item
- **CPU**: Low - simple arithmetic and painting

### Optimization Tips

1. **Only animate visible items**: Check `option.state` for visibility
2. **Stop timer when no items scrolling**: Check if any items need scrolling
3. **Cache text metrics**: Don't recalculate text width every frame
4. **Use QTimer.singleShot**: Instead of continuous timer, schedule next update

## Alternative: Simpler Implementation

If the full marquee is too complex, a simpler option:

### Option 1B: Simple Left-to-Right Scroll

- Text scrolls left continuously (no pause, no reverse)
- Loops seamlessly (wraps around)
- Simpler code, less "Winamp-like" but still functional

## Testing Checklist

- [ ] Long track names scroll smoothly
- [ ] Long album names scroll smoothly
- [ ] Short names don't scroll (text fits)
- [ ] Toggle works correctly
- [ ] Animation stops when disabled
- [ ] Animation resumes when enabled
- [ ] Performance is acceptable with many items
- [ ] Works with current item highlighting (blue text)
- [ ] Works with regular items (gray text)
- [ ] Scrolling pauses at start/end (if implemented)
- [ ] Scrolling reverses direction (if implemented)
- [ ] Settings persist across app restarts

## Settings to Add

- `nano_marquee_enabled` (bool, default: True)
- `nano_marquee_speed` (int, default: 1, pixels per frame)
- `nano_marquee_pause` (int, default: 60, frames to pause)

## Future Enhancements

- **Speed Control**: Add submenu with speed presets (Slow, Normal, Fast)
- **Direction Control**: Option to scroll only left-to-right (no reverse)
- **Hover to Pause**: Pause scrolling when mouse hovers over item
- **Per-List Control**: Separate toggle for track list vs album list
- **Visual Indicator**: Show "..." or scroll icon when text is scrolling

## Code Structure

```
NanoMenuDelegate (existing)
    ↓
MarqueeNanoMenuDelegate (new, extends NanoMenuDelegate)
    - Detects text overflow
    - Manages animation state
    - Paints scrolling text
    - Handles timer updates
```

## Files to Modify

1. `bandcamp_pl_gui.py`
   - Add `MarqueeNanoMenuDelegate` class
   - Update delegate initialization in nano player
   - Add context menu option
   - Add settings loading/saving
   - Update list population methods to clear marquee state

## Estimated Complexity

- **Implementation Time**: 2-3 hours
- **Code Lines**: ~150-200 lines
- **Testing Time**: 30-60 minutes
- **Difficulty**: Medium (requires understanding of Qt painting and animation)

## Notes

- Winamp's marquee was continuous (no pause), but adding pause makes it more readable
- The pause duration can be made configurable or removed entirely
- Consider adding a "scroll only on hover" option for less distraction
- Performance should be fine even with 100+ items (only visible items animate)

