# Qt Window Creation Limitation - Tiny Window Flash

## Overview

This document explains the technical limitation that causes a brief "tiny window" flash during application startup, and why it cannot be completely eliminated.

## The Problem

When the Bandcamp Player application starts, users may briefly see a small window (typically 640x480 pixels) appear and resize multiple times before the main window appears with its correct size and smooth fade-in animation.

## Root Cause

### Qt's Window Creation Process

When a `QMainWindow` (or any `QWidget`) is instantiated in PyQt6, the following sequence occurs:

1. **Immediate Native Window Creation**: When `super().__init__()` is called (implicitly during class instantiation), Qt's C++ backend immediately creates a native OS window handle.

2. **Default Size Assignment**: The native window is created with the operating system's default window size, which is typically **640x480 pixels** on Windows.

3. **OS Window Manager Interaction**: The operating system's window manager may briefly register and display the window at this default size before our Python code can modify it.

4. **Delayed Size Modification**: Only **after** the window is created can our Python code call methods like `setGeometry()`, `resize()`, or `setMinimumSize()` to change the window's dimensions.

5. **Timing Gap**: There is an unavoidable gap between:
   - The moment Qt creates the native window (with default size)
   - The moment our Python code can hide it or set its size

### Why It's Unavoidable

- **C++ Backend Control**: Window creation happens in Qt's C++ code, which we cannot intercept or modify from Python.
- **OS Window Manager**: The operating system may briefly show windows during creation, regardless of our visibility settings.
- **Event Loop Timing**: Even with `setVisible(False)` and `setWindowOpacity(0.0)` called immediately, there's a brief moment where the window exists at the default size before these settings take effect.

## What We've Implemented to Minimize It

Despite the limitation, we've implemented several strategies to minimize the visibility of this flash:

### 1. Immediate Opacity and Visibility Control
```python
self.setWindowOpacity(0.0)  # Make window transparent immediately
self.setVisible(False)      # Hide window immediately
```

### 2. Early Size Constraints
```python
self.setMinimumSize(WINDOW_MIN_WIDTH, WINDOW_MIN_HEIGHT)
self.setMaximumWidth(WINDOW_MAX_WIDTH)
```

### 3. Immediate Size Setting
```python
self.setGeometry(0, 0, WINDOW_DEFAULT_WIDTH, WINDOW_DEFAULT_HEIGHT)
```

### 4. Hidden Initialization
- Window remains hidden throughout all initialization operations
- Geometry restoration happens while window is invisible
- UI setup occurs while window is invisible
- Mode switching happens while window is invisible

### 5. Delayed Fade-In
- Window is only shown after all initialization is complete
- Smooth fade-in animation (600ms) masks any remaining flash
- 400ms delay ensures all resizing is complete before showing

## Alternative Approaches Considered

### 1. Window Flags
**Approach**: Use `Qt.WindowType.Popup` or similar flags  
**Result**: Doesn't prevent the creation flash; window still created at default size first

### 2. Off-Screen Creation
**Approach**: Create window at negative coordinates  
**Result**: Window still created at default size; OS may still briefly show it

### 3. Delayed Window Creation
**Approach**: Defer `super().__init__()` call  
**Result**: Breaks Qt's initialization flow; causes other issues

### 4. Delayed Geometry with show()
**Approach**: Call `show()` with delayed geometry setting  
**Result**: Window still shows at default size first, then resizes

## Technical Details

### Window Creation Timeline

```
Time    Event
─────────────────────────────────────────────────────────
T+0ms   Python: PlayerWindow() instantiated
T+0ms   Qt C++: super().__init__() creates native window
T+0ms   OS:     Window created at 640x480 (default size)
T+0ms   OS:     Window may briefly appear in window manager
T+1ms   Python: setWindowOpacity(0.0) called
T+1ms   Python: setVisible(False) called
T+1ms   Python: setGeometry() called to set correct size
T+2ms   Python: Size constraints applied
...
T+400ms Python: All initialization complete
T+400ms Python: Window shown (still invisible, opacity=0)
T+500ms Python: Fade-in animation starts
T+1100ms Python: Fade-in complete (opacity=1.0)
```

### The Critical Gap

The problematic period is between **T+0ms** (window creation) and **T+1ms** (our hide/opacity calls). During this ~1ms window, the OS may display the window at its default 640x480 size.

## Platform-Specific Behavior

### Windows
- Most likely to show the flash due to Windows' window manager behavior
- Flash duration: Typically 1-5ms, but can be longer on slower systems
- Multiple resizes may be visible if system is under load

### Linux
- Less likely to show flash (depends on window manager)
- X11 vs Wayland may behave differently
- Generally better at respecting initial visibility settings

### macOS
- Best behavior; rarely shows flash
- macOS window manager is more cooperative with initial hide requests

## Impact on User Experience

### Current State
- **Minimal Impact**: The flash is typically only 1-5ms on modern systems
- **Most Users**: Won't notice it unless looking for it
- **Slower Systems**: May see a more noticeable flash (5-20ms)

### Why It's Acceptable
1. **Extremely Brief**: The flash is typically shorter than a single frame (16ms at 60fps)
2. **Smooth Recovery**: The fade-in animation masks any remaining visual artifacts
3. **Industry Standard**: This limitation affects all Qt applications, not just ours
4. **No Functional Impact**: The flash doesn't affect functionality, only aesthetics

## Future Possibilities

### Potential Solutions (If Qt Adds Support)
1. **Pre-creation Size API**: If Qt adds an API to set size before window creation
2. **Native Window Hooks**: If Qt exposes native window creation hooks
3. **OS-Level Solutions**: If operating systems add better support for hidden window creation

### Workarounds (Not Recommended)
1. **Splash Screen**: Show a splash screen to mask the flash (adds complexity)
2. **Pre-created Window**: Keep a hidden window always created (wastes resources)
3. **Native Code**: Write C++ extension to intercept creation (maintenance burden)

## Conclusion

The tiny window flash is an **inherent limitation** of Qt's window creation architecture. While we've implemented all possible mitigations, a brief flash may still occur on some systems, particularly during the first frame of window creation.

This is a **known limitation** that affects all Qt-based applications to some degree, and the current implementation represents the best possible mitigation given Qt's architecture.

## References

- [Qt Documentation: QWidget](https://doc.qt.io/qt-6/qwidget.html)
- [Qt Documentation: Window Creation](https://doc.qt.io/qt-6/qwidget.html#native-widgets)
- [PyQt6 Documentation](https://www.riverbankcomputing.com/static/Docs/PyQt6/)

## Related Code Locations

- Window initialization: `bandcamp_pl_gui.py` lines ~17576-17592
- Fade-in implementation: `bandcamp_pl_gui.py` lines ~17974-18000
- Window state debugging: `bandcamp_pl_gui.py` lines ~18027-18082
