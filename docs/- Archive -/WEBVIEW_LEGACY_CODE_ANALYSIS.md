# Webview Legacy Code Analysis

## Overview
This document identifies remaining references to webview code that may be used for visual purposes, even though the app has been fully converted to Qt painted interface. The webview should now **only** be used for:
1. **Data extraction** (title, metadata, tracklist, cover art URLs)
2. **Playback control** (play, pause, seek, volume)

The webview should **NOT** be used for:
- Visual display of cover art, player controls, or layout
- CSS styling for visual elements
- Window sizing calculations based on webview DOM

## Analysis Date
2024-12-19

## Findings

### 1. CSS Injection Still Active (Even When Webview Hidden)

**Location**: Multiple places call `inject_css()` and `inject_css_with_callback()`

**Issues**:
- CSS is still being injected into the webview even when using Qt widgets
- CSS injection happens in `on_page_loaded()` (line ~17452) regardless of `use_qt_widgets` flag
- CSS injection happens in `on_page_load_progress()` (line ~17290) regardless of `use_qt_widgets` flag
- CSS classes and styles are being applied to webview DOM elements that are no longer visible

**Code Locations**:
- `inject_css()` - Line ~20494
- `inject_css_with_callback()` - Line ~18006
- `on_page_loaded()` - Line ~17452 (calls `inject_css_with_callback()`)
- `on_page_load_progress()` - Line ~17290 (calls `inject_css_with_callback()`)
- `_inject_css_with_log()` - Line ~22420 (calls `inject_css()`)

**Recommendation**: 
- Add `use_qt_widgets` checks before calling CSS injection methods
- CSS injection should only happen if `use_qt_widgets == False` (legacy mode)

---

### 2. Webview Show/Hide Logic (Mostly Fixed, But Some Issues Remain)

**Location**: Multiple places show/hide webview

**Status**: **Mostly Protected** - Most show/hide calls are gated by `use_qt_widgets` checks

**Remaining Issues**:

#### A. `on_page_load_progress()` - Line ~17280
- Shows webview at 30% load progress
- **Protected**: Has `use_qt` check (line ~17274), but still calls `inject_css_with_callback()` which may be unnecessary

#### B. `on_page_loaded()` - Line ~17730
- Shows webview after page loads
- **Protected**: Has `use_qt` check (line ~17728)

#### C. `force_hide_overlay()` - Line ~17759
- Shows webview after hiding overlay
- **Protected**: Has `use_qt` check (line ~17757)

#### D. `resize_to_regular_mode()` - Line ~21983
- Shows webview when switching to regular mode
- **Issue**: This is in the "Legacy CSS-based implementation" section (line ~21980)
- **Status**: This appears to be legacy code path that shouldn't execute when `use_qt_widgets == True`

**Recommendation**:
- Verify that `resize_to_regular_mode()` is never called when `use_qt_widgets == True`
- If it is called, add a guard to skip webview show/hide operations

---

### 3. CSS Classes and JavaScript Still Being Injected

**Location**: `_get_css_injection_js()` - Line ~19876

**Issues**:
- JavaScript for cover art modal is still being injected (line ~19880)
- JavaScript for mini mode classes is still being injected (line ~19878)
- JavaScript for bandcamp mode hiding is still being injected (line ~19879)
- These are all visual manipulation features that shouldn't be needed with Qt widgets

**Code Being Injected**:
- `_get_mini_mode_class_js()` - Adds CSS classes to body for mini mode styling
- `_get_bandcamp_mode_hide_js()` - Hides unwanted Bandcamp elements
- `_get_cover_art_modal_js()` - Sets up cover art click handlers and modal

**Recommendation**:
- These JavaScript injections should be skipped when `use_qt_widgets == True`
- The cover art modal functionality should be handled by Qt widgets, not webview JavaScript

---

### 4. Window Resize Calculations Using Webview DOM

**Location**: `resize_to_mini_mode()` - Line ~22425

**Status**: **FIXED** - Now has early return when `use_qt_widgets == True` (line ~22430)

**Remaining Legacy Code**:
- Lines ~22438-22500+ still contain JavaScript code that queries webview DOM for cover art dimensions
- This code should never execute when `use_qt_widgets == True` (protected by early return)
- **Recommendation**: Consider removing or clearly marking as legacy-only code

---

### 5. CSS Injector Class Still Generating CSS

**Location**: `CSSInjector` class - Line ~326

**Status**: **Legacy Code Still Active**

**Issues**:
- `CSSInjector.get_css()` is still being called even when using Qt widgets
- CSS is generated for:
  - Base CSS (line ~348)
  - Compact mode CSS (line ~350)
  - Bandcamp mode CSS (line ~352)
  - Mini mode CSS (line ~354)
- All of this CSS is for styling webview content, which isn't visible when using Qt widgets

**Code Locations**:
- `inject_css()` - Line ~20511 (calls `css_injector.get_css()`)
- `inject_css_with_callback()` - Line ~18016 (calls `css_injector.get_css()`)

**Recommendation**:
- Add early return in `inject_css()` and `inject_css_with_callback()` if `use_qt_widgets == True`
- This will prevent unnecessary CSS generation and injection

---

### 6. Webview Opacity and Visibility Manipulation

**Location**: Multiple places

**Issues**:
- `web_view.setWindowOpacity()` is still being called in several places
- `web_view.raise_()` is still being called
- These operations are unnecessary when webview is hidden

**Code Locations**:
- `load_url()` - Line ~17139 (sets opacity to 0.0, hides webview)
- `on_page_load_progress()` - Line ~17283 (sets opacity to 0.3, shows webview)
- `on_page_loaded()` - Line ~17731 (sets opacity to 1.0, shows webview)
- `force_hide_overlay()` - Line ~17760 (sets opacity to 1.0, shows webview)

**Status**: **Mostly Protected** - Most are gated by `use_qt_widgets` checks

**Recommendation**:
- Verify all opacity/visibility operations are properly gated
- Consider removing these operations entirely when `use_qt_widgets == True`

---

### 7. Webview Scrollbar Styling

**Location**: `setup_ui()` - Line ~14870

**Issues**:
- Scrollbar styling is still being applied to webview
- `web_view.resizeEvent` is being overridden to hide scrollbars
- This is visual styling that shouldn't be needed if webview is hidden

**Code**:
```python
# Override resizeEvent to hide scrollbars when webview is resized
original_resize_event = self.web_view.resizeEvent
def web_view_resize_event(event):
    # ... scrollbar hiding logic ...
self.web_view.resizeEvent = web_view_resize_event
```

**Recommendation**:
- This code should be skipped when `use_qt_widgets == True`
- Or, verify that webview is never resized when using Qt widgets

---

### 8. Webview Context Menu Policy

**Location**: Multiple places

**Issues**:
- Context menu policy is being manipulated during loading
- `_original_context_menu_policy` is stored and restored
- This is for visual interaction, which shouldn't be needed if webview is hidden

**Code Locations**:
- `load_url()` - Line ~17133-17138 (stores policy)
- `on_page_loaded()` - Line ~17740 (restores policy)
- `force_hide_overlay()` - Line ~17740 (restores policy)

**Status**: **Protected** - These operations happen regardless of `use_qt_widgets`, but webview should be hidden anyway

**Recommendation**:
- These operations are probably fine (context menu might still be needed for right-click data extraction)
- But verify if context menu is actually needed when webview is hidden

---

## Summary of Recommendations

### High Priority (Visual Impact)
1. **Add `use_qt_widgets` guards to CSS injection methods**
   - `inject_css()` should return early if `use_qt_widgets == True`
   - `inject_css_with_callback()` should return early if `use_qt_widgets == True`
   - This will prevent unnecessary CSS generation and DOM manipulation

2. **Verify `resize_to_regular_mode()` is never called with Qt widgets**
   - This method shows webview for visual display
   - Should only execute in legacy mode

### Medium Priority (Performance/Cleanliness)
3. **Skip JavaScript injection when using Qt widgets**
   - Cover art modal JS, mini mode class JS, bandcamp hide JS
   - These are all for visual manipulation that Qt widgets handle

4. **Remove or clearly mark legacy resize code**
   - The JavaScript DOM query code in `resize_to_mini_mode()` (lines ~22438+)
   - Should never execute with Qt widgets, but could be cleaned up

### Low Priority (Code Organization)
5. **Review webview opacity/visibility operations**
   - Most are already protected, but could be more explicit
   - Consider consolidating show/hide logic

6. **Review scrollbar styling code**
   - Should be skipped when `use_qt_widgets == True`
   - Or verify webview is never resized in Qt widget mode

---

## Testing Checklist

After implementing fixes, verify:

1. ✅ CSS injection doesn't happen when `use_qt_widgets == True`
2. ✅ JavaScript for visual features doesn't execute with Qt widgets
3. ✅ Webview is never shown for visual display when using Qt widgets
4. ✅ Window resizing uses Qt widget dimensions, not webview DOM
5. ✅ No visual glitches or styling issues in regular/mini/micro modes
6. ✅ Playback still works (webview is still used for audio playback)
7. ✅ Data extraction still works (title, metadata, tracklist, cover art)

---

## Notes

- The webview is **still needed** for:
  - Audio playback (QWebEngineView handles the Bandcamp player)
  - Data extraction (JavaScript to get title, metadata, tracklist)
  - Cover art URL extraction

- The webview should **always be loaded** (for playback), but should be **hidden** when using Qt widgets

- All visual elements (cover art, player controls, layout) are now handled by Qt widgets

