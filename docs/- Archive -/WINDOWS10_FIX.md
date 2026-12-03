# Windows 10 Standalone Launch Fix

## Problem
The `bandcamp_pl_gui.py` script fails to launch when double-clicked on Windows 10, but works fine when launched via `launcher.py`.

## Root Causes Identified

### 1. **Console Window Hiding Timing**
- **Issue**: On Windows 10, the console window hiding code was executing at the wrong time, potentially before Qt was fully initialized
- **Fix**: Moved console hiding to AFTER Qt initialization and added a small delay (100ms) to ensure Qt is ready

### 2. **Directory Change Robustness**
- **Issue**: On Windows 10, `Path(__file__).resolve()` might behave differently when double-clicking vs running from command line
- **Fix**: Added robust error handling and fallback logic for directory detection and changes

### 3. **Error Handling**
- **Issue**: Errors were being silently swallowed, making debugging impossible
- **Fix**: Added comprehensive error handling at the top level with proper error dialogs

### 4. **TTY Detection**
- **Issue**: On Windows 10, `isatty()` might behave differently, causing incorrect console hiding behavior
- **Fix**: Added multiple checks and fallback logic for TTY detection

## Changes Made

### 1. Improved Directory Handling (`main()` function)
```python
# Before: Simple path resolution
script_dir = Path(__file__).resolve().parent
if os.getcwd() != str(script_dir):
    os.chdir(script_dir)

# After: Robust with error handling
try:
    if hasattr(sys, 'frozen'):
        script_dir = Path(sys.executable).resolve().parent
    elif __file__:
        script_dir = Path(__file__).resolve().parent
    else:
        script_dir = Path(os.getcwd())
    
    if os.getcwd() != str(script_dir):
        os.chdir(str(script_dir))
except Exception as e:
    logger.warning(f"Error setting up script directory: {e}")
```

### 2. Improved Console Hiding (Windows 10 compatibility)
```python
# Before: Immediate console hiding
if not is_tty:
    user32.ShowWindow(hwnd, 0)

# After: Deferred console hiding with delay
if not is_tty:
    def hide_console():
        try:
            user32.ShowWindow(hwnd, 0)
        except:
            pass
    QTimer.singleShot(100, hide_console)  # Delay for Windows 10
```

### 3. Better Error Handling
- Added top-level exception handler in `if __name__ == "__main__"` block
- Ensures errors are shown even if Qt isn't initialized
- Falls back to console output if Qt dialogs fail

### 4. Qt Initialization Before Console Hiding
- Moved QApplication creation BEFORE console hiding attempts
- Ensures Qt is ready before trying to hide console
- Better error messages if Qt initialization fails

## Why Launcher Works But Standalone Doesn't

The launcher works because it:
1. **Uses `runpy.run_path()`** - More reliable script execution
2. **Changes directory first** - Before executing the script
3. **Hides console early** - Before running the script
4. **Catches all errors** - Shows them in dialogs

The standalone script now mimics this behavior as much as possible while still being executable directly.

## Testing

To test the fix:
1. Double-click `bandcamp_pl_gui.py` on Windows 10
2. The script should now launch successfully
3. If errors occur, they should be shown in error dialogs instead of failing silently

## Additional Notes

- The script will still work with the launcher (no breaking changes)
- Console window will be hidden when double-clicked (Windows 10 compatible)
- Errors are now visible instead of silent failures
- Directory handling is more robust across different Windows versions

## If Issues Persist

If the script still fails on Windows 10:
1. Check the error dialog that should now appear
2. Check `bandcamp_player.log` for detailed error messages
3. Try running from command line: `python bandcamp_pl_gui.py` (to see console output)
4. Compare behavior with launcher to identify remaining differences

