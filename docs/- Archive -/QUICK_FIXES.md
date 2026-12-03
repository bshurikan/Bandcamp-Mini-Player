# Quick Fixes - Bandcamp Player

## 🚨 Immediate Fixes Needed

### 1. Remove Duplicate Debug Code
**File**: `bandcamp_pl_gui.py`  
**Lines**: 4694-4706

**Problem**: The same debug code block appears twice:
```python
# Debug: confirm check is running (but only print occasionally to avoid spam)
if not hasattr(self, '_check_counter'):
    self._check_counter = 0
self._check_counter += 1
if self._check_counter % 10 == 0:  # Print every 10 checks (every 10 seconds)
    print(f"[DEBUG] Python check running (check #{self._check_counter}, repeat_on={self.playlist_sidebar.repeat_on})...")

# Debug: confirm check is running (but only print occasionally to avoid spam)
if not hasattr(self, '_check_counter'):
    self._check_counter = 0
self._check_counter += 1
if self._check_counter % 10 == 0:  # Print every 10 checks (every 10 seconds)
    print(f"[DEBUG] Python check running (check #{self._check_counter})...")
```

**Fix**: Remove the duplicate block (lines 4701-4706)

### 2. Remove Commented-Out Code
**File**: `bandcamp_pl_gui.py`  
**Lines**: 1564-1585

**Problem**: 20+ lines of commented-out code that should be removed:
```python
# Old code (removed to prevent accumulation):
if False and self.current_item:
    try:
        # ... 20+ lines of commented code
```

**Fix**: Delete lines 1564-1585

### 3. Add Constants for Magic Numbers
**File**: `bandcamp_pl_gui.py`  
**Location**: Top of file (after imports)

**Add**:
```python
# Window constants
WINDOW_DEFAULT_WIDTH = 260
WINDOW_DEFAULT_HEIGHT = 640
WINDOW_MIN_WIDTH = 260
WINDOW_MIN_HEIGHT = 150
WINDOW_MAX_WIDTH = 260

# Playlist constants
PLAYLIST_MIN_HEIGHT = 100
PLAYLIST_MAX_HEIGHT = 600
PLAYLIST_DEFAULT_HEIGHT = 250

# Timer intervals (milliseconds)
PLAYBACK_CHECK_INTERVAL = 1000  # 1 second
ADDRESS_BAR_HIDE_DELAY = 150
ADDRESS_BAR_SHOW_DELAY = 600
```

### 4. Set Up Logging
**File**: `bandcamp_pl_gui.py`  
**Location**: After imports

**Add**:
```python
import logging

# Set up logging
logging.basicConfig(
    level=logging.DEBUG if os.environ.get('DEBUG') else logging.INFO,
    format='%(asctime)s - %(name)s - %(levelname)s - %(message)s'
)
logger = logging.getLogger(__name__)
```

**Then replace all `print("[DEBUG] ...")` with `logger.debug(...)`**

## 🔧 Code Quality Improvements

### 5. Extract JavaScript to Separate File
**File**: `bandcamp_pl_gui.py`  
**Lines**: 3501-3899

**Create**: `Bandcamp Player/js/middle_click_scroll.js`

**Move**: The large JavaScript string (lines 3557-3897) to this file

**Update**: `_get_css_injection_js()` to load from file:
```python
def _get_css_injection_js(self, css):
    """Get the JavaScript code for CSS injection"""
    js_file = Path(__file__).parent / "js" / "middle_click_scroll.js"
    if js_file.exists():
        with open(js_file, 'r') as f:
            middle_click_js = f.read()
    else:
        middle_click_js = ""  # Fallback
    
    return f"""
        (function() {{
            // CSS injection code...
            {repr(css)}
            
            // Middle-click scroll code
            {middle_click_js}
        }})();
    """
```

### 6. Improve Error Handling
**File**: `bandcamp_pl_gui.py`  
**Multiple locations**

**Replace silent failures**:
```python
# Bad
except:
    pass

# Good
except Exception as e:
    logger.error(f"Error in {function_name}: {e}", exc_info=True)
```

## 📊 Statistics

- **Total Lines**: 6,080
- **Debug Prints**: 124+
- **Classes**: 6
- **Methods**: 100+
- **Longest Method**: 400+ lines (`_get_css_injection_js`)
- **Duplicate Code Blocks**: 1 confirmed

## 🎯 Priority Order

1. ✅ Remove duplicate code (5 min)
2. ✅ Remove commented code (2 min)
3. ✅ Add constants (10 min)
4. ✅ Set up logging (15 min)
5. ⏳ Extract JavaScript (30 min)
6. ⏳ Improve error handling (1 hour)

---

**Ready to implement?** Let me know which fixes you'd like me to apply!

