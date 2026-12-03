# Global Hotkeys Options Discussion

## Current Situation

**When running .py file directly:**
- AutoHotkey was needed because PyQt6 doesn't have built-in global hotkey support
- Windows global hotkeys require low-level system hooks
- AutoHotkey provides an easy, reliable solution

**When running from .exe launcher:**
- The .exe is still a PyInstaller bundle running Python/PyQt6
- The underlying technology is the same (still Python, still PyQt6)
- However, we now have more options since we're bundling dependencies anyway

## Available Options

### 1. **Keep AutoHotkey** (Current Implementation) ✅

**Pros:**
- ✅ **Already implemented and working**
- ✅ **Battle-tested and reliable** (AutoHotkey is mature software)
- ✅ **No admin privileges required**
- ✅ **Self-contained** (bundled with app)
- ✅ **Well-documented** (your existing script works perfectly)
- ✅ **No Python dependencies** (doesn't add to PyInstaller bundle size for Python packages)
- ✅ **Process isolation** (if AutoHotkey crashes, app continues working)
- ✅ **Easy to debug** (can test script independently)

**Cons:**
- ❌ **External process** (another process to manage)
- ❌ **~2-3MB bundle size** (AutoHotkey.exe)
- ❌ **Windows-only** (but app is Windows-only anyway)
- ❌ **Separate process monitoring** needed

**Best for:** Current implementation, proven reliability

---

### 2. **Python `keyboard` Library**

**Pros:**
- ✅ **Pure Python** (no external process)
- ✅ **Cross-platform** (though app is Windows-only)
- ✅ **Simple API**
- ✅ **Can be bundled** with PyInstaller

**Cons:**
- ❌ **May require admin privileges** on some Windows systems
- ❌ **Adds Python dependency** (increases bundle size)
- ❌ **Less reliable** than AutoHotkey (reports of issues on some systems)
- ❌ **No process isolation** (if it crashes, app crashes)
- ❌ **Potential antivirus false positives** (keyboard hooks can trigger security software)

**Example:**
```python
import keyboard

keyboard.add_hotkey('ctrl+alt+right', lambda: self._trigger_next_track())
keyboard.add_hotkey('ctrl+alt+left', lambda: self._trigger_previous_track())
```

**Best for:** Simple use cases, if admin privileges are acceptable

---

### 3. **Python `pynput` Library**

**Pros:**
- ✅ **Pure Python** (no external process)
- ✅ **Cross-platform**
- ✅ **More control** than `keyboard` library
- ✅ **Can be bundled** with PyInstaller

**Cons:**
- ❌ **May require admin privileges**
- ❌ **More complex API**
- ❌ **Adds Python dependency**
- ❌ **Less reliable** than AutoHotkey
- ❌ **No process isolation**
- ❌ **Potential antivirus issues**

**Example:**
```python
from pynput import keyboard

def on_activate():
    self._trigger_next_track()

hotkey = keyboard.HotKey(
    keyboard.HotKey.parse('<ctrl>+<alt>+right'),
    on_activate
)
```

**Best for:** More complex hotkey scenarios, if admin privileges are acceptable

---

### 4. **Windows API via ctypes (RegisterHotKey)**

**Pros:**
- ✅ **Native Windows API** (no external dependencies)
- ✅ **No admin privileges** required (for most hotkeys)
- ✅ **Direct integration** (no separate process)
- ✅ **Lightweight** (just ctypes, already in Python stdlib)

**Cons:**
- ❌ **Complex implementation** (low-level Windows API)
- ❌ **Limited hotkey combinations** (RegisterHotKey has restrictions)
- ❌ **Windows-only** (but app is Windows-only anyway)
- ❌ **No process isolation** (if hook fails, app affected)
- ❌ **Requires careful error handling**
- ❌ **More code to maintain**

**Example:**
```python
import ctypes
from ctypes import wintypes

user32 = ctypes.windll.user32
MOD_ALT = 0x0001
MOD_CONTROL = 0x0002
VK_RIGHT = 0x27

# Register hotkey
user32.RegisterHotKey(None, 1, MOD_CONTROL | MOD_ALT, VK_RIGHT)

# Check for hotkey messages in message loop
# (requires integrating with Qt's event loop)
```

**Best for:** Minimal dependencies, if you're comfortable with Windows API

---

### 5. **PyQt6 Native Event Filter (Current for Media Keys)**

**What it does:**
- You already use `QAbstractNativeEventFilter` for media keys (WM_APPCOMMAND)
- This works for **media keys only** (hardware media keys)
- **Does NOT work for custom hotkeys** (Ctrl+Alt+Right, etc.)

**Why it won't work for custom hotkeys:**
- WM_APPCOMMAND only handles system media keys
- Custom hotkeys require RegisterHotKey or low-level hooks
- Qt doesn't provide a built-in way to register arbitrary global hotkeys

**Best for:** Media keys only (already implemented)

---

## Recommendation

### **Keep AutoHotkey** (Current Implementation)

**Reasons:**

1. **Already Working**: The implementation is complete and tested
2. **Reliability**: AutoHotkey is battle-tested software used by millions
3. **No Admin Required**: Unlike some Python libraries, AutoHotkey doesn't need admin privileges
4. **Process Isolation**: If AutoHotkey crashes, your app continues working
5. **Easy to Debug**: Can test scripts independently
6. **Proven Solution**: Your existing script works perfectly
7. **No Python Dependencies**: Doesn't add to PyInstaller's Python package bundle

**The .exe launcher doesn't change the fundamental need:**
- Still Python/PyQt6 underneath
- Still need global hotkey support
- AutoHotkey is still the most reliable option

### **Alternative: Add Windows API Option**

If you want to reduce dependencies, you could:

1. **Keep AutoHotkey as default** (most reliable)
2. **Add Windows API option** as an alternative (for users who prefer no external process)
3. **Let users choose** in settings

This would require:
- Implementing `RegisterHotKey` via ctypes
- Integrating with Qt's event loop
- Handling hotkey conflicts
- More complex code

**Is it worth it?** Probably not, unless:
- Bundle size is a major concern
- Users specifically request it
- You want to eliminate the external process

## Comparison Table

| Option | Admin Required | Reliability | Complexity | Bundle Size | Process Isolation |
|--------|---------------|-------------|------------|-------------|-------------------|
| **AutoHotkey** | ❌ No | ⭐⭐⭐⭐⭐ Excellent | ⭐⭐ Low | +2-3MB | ✅ Yes |
| `keyboard` lib | ⚠️ Sometimes | ⭐⭐⭐ Good | ⭐⭐ Low | +Python dep | ❌ No |
| `pynput` lib | ⚠️ Sometimes | ⭐⭐⭐ Good | ⭐⭐⭐ Medium | +Python dep | ❌ No |
| Windows API | ❌ No | ⭐⭐⭐⭐ Very Good | ⭐⭐⭐⭐ High | None | ❌ No |

## Conclusion

**AutoHotkey is still the best choice** even with the .exe launcher because:
- The .exe is still Python/PyQt6 (same limitations)
- AutoHotkey is more reliable than Python libraries
- No admin privileges needed
- Already implemented and working
- Process isolation provides safety

**The only reason to switch** would be if:
- Bundle size is critical (saving 2-3MB)
- Users specifically don't want an external process
- You're willing to trade reliability for integration

**Recommendation: Keep AutoHotkey** - it's the right tool for the job, regardless of how the app is packaged.

