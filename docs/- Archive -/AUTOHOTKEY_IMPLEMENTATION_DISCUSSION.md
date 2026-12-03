# AutoHotkey Implementation Discussion

## Questions Answered & Recommendations

### 1. Default State: Disabled ✅
**Decision**: Disabled by default
- Users must explicitly enable global hotkeys
- Reduces conflicts with existing AutoHotkey scripts
- More conservative approach

### 2. Auto-Start Method: Most Reliable Approach

**Recommendation**: **Auto-start when enabled, with manual control**

**Best Approach:**
- When user enables AutoHotkey in settings → Start immediately
- When user disables AutoHotkey → Stop immediately
- On app startup → Check setting, start if enabled
- On app exit → Always stop (cleanup)

**Why this is most reliable:**
1. **Immediate feedback**: User sees it work right away when they enable it
2. **No restart required**: Changes take effect immediately
3. **Consistent state**: App state always matches setting
4. **Graceful handling**: If AutoHotkey fails to start, show error but don't crash app

**Implementation:**
```python
# When user toggles checkbox in Keyboard Shortcuts dialog:
def on_autohotkey_toggled(self, enabled):
    if enabled:
        if self.ahk_manager.start():
            if self.settings.get("autohotkey_notifications", True):
                self.show_notification("AutoHotkey: Started", "Global hotkeys enabled")
        else:
            # Failed to start - revert checkbox
            self.ahk_enabled_checkbox.setChecked(False)
            QMessageBox.warning(self, "AutoHotkey Error", 
                             "Failed to start AutoHotkey. Please check if AutoHotkey.exe is available.")
    else:
        self.ahk_manager.stop()
        if self.settings.get("autohotkey_notifications", True):
            self.show_notification("AutoHotkey: Stopped", "Global hotkeys disabled")
    
    # Save setting
    self.settings["autohotkey_enabled"] = enabled
    self.save_settings()
```

**On App Startup:**
```python
# In deferred_init() or __init__:
if self.settings.get("autohotkey_enabled", False):
    # Start in background, don't block UI
    QTimer.singleShot(1000, lambda: self.ahk_manager.start())
```

### 3. Notifications: Overlay System

**Recommendation**: **Create a PyQt6 overlay similar to your AutoHotkey script's fade-out overlay**

**Why reuse the overlay style:**
- ✅ Consistent user experience (matches your personal script)
- ✅ Non-intrusive (fades out automatically)
- ✅ Professional appearance
- ✅ Multi-monitor support (centers on active monitor)

**Implementation Plan:**

1. **Create `NotificationOverlay` class** (similar to your AutoHotkey `ShowMediaFocusChange`):
   ```python
   class NotificationOverlay(QWidget):
       """Fade-out notification overlay (similar to AutoHotkey media focus overlay)"""
       
       def __init__(self, parent=None):
           super().__init__(parent)
           # Similar to your AutoHotkey GUI:
           # - AlwaysOnTop, no caption, tool window
           # - Semi-transparent background
           # - Centered on active monitor
           # - Fade out after 2 seconds
       
       def show_notification(self, title, message=""):
           # Show text, start fade timer
           # Similar fade-out logic to your AutoHotkey script
   ```

2. **Features:**
   - Centered on active monitor (multi-monitor support)
   - Semi-transparent background (180 opacity like your script)
   - Bold text, 24px font (Segoe UI)
   - Fade out over 2 seconds
   - Auto-destroy after fade

3. **Usage:**
   ```python
   # Show notification
   self.notification_overlay.show_notification("AutoHotkey: Started", "Global hotkeys enabled")
   
   # Or with just title
   self.notification_overlay.show_notification("AutoHotkey: Stopped")
   ```

4. **Settings Toggle:**
   - Add `autohotkey_notifications` setting (default: True)
   - Checkbox in Keyboard Shortcuts dialog: "Show AutoHotkey notifications"
   - When disabled, notifications are silent (no overlay shown)

**Alternative Considered:**
- QMessageBox: Too intrusive, requires user interaction
- QToolTip: Too small, not visible enough
- Status bar: Easy to miss
- **Overlay: Best choice** - matches your script's style, non-intrusive, visible

### 4. Hotkey Customization

**Recommendation**: **Full customization in Keyboard Shortcuts dialog**

**Implementation Plan:**

1. **Add AutoHotkey Section to Keyboard Shortcuts Dialog:**
   - New section: "Global Hotkeys (AutoHotkey)"
   - Checkbox: "Enable Global Hotkeys via AutoHotkey"
   - Checkbox: "Show AutoHotkey notifications"
   - List of hotkeys (same UI as regular shortcuts):
     - Next Track (Ctrl+Alt+Right)
     - Previous Track (Ctrl+Alt+Left)
     - Play/Pause (Ctrl+Alt+Space)
     - Next Album (Ctrl+Shift+Alt+Right)
     - Previous Album (Ctrl+Shift+Alt+Left)
     - Volume Up (Ctrl+Shift+Up)
     - Volume Down (Ctrl+Shift+Down)
     - Mute (Ctrl+Shift+M)
     - Toggle Playlist (Ctrl+Alt+P)
     - Toggle Playlist Expand (Ctrl+Shift+Alt+P)
     - Cycle App Mode (Ctrl+Alt+M)
     - Media Play/Pause (hardware key)
     - Media Next (hardware key)
     - Media Prev (hardware key)

2. **Dynamic Script Generation:**
   - When user saves custom hotkeys → Regenerate .ahk script
   - Store custom hotkeys in settings: `autohotkey_shortcuts`
   - Template-based script generation:
     ```python
     def generate_ahk_script(self, shortcuts):
         template = """
     #Requires AutoHotkey v2.0
     #SingleInstance Force
     
     ; Bandcamp Player Global Hotkeys
     ; Auto-generated - do not edit manually
     
     $Media_Play_Pause::SendBandcampPlayerCommand("playpause")
     $Media_Next::SendBandcampPlayerCommand("next")
     $Media_Prev::SendBandcampPlayerCommand("prev")
     
     {next_track}::SendBandcampPlayerCommand("next")
     {prev_track}::SendBandcampPlayerCommand("prev")
     {playpause}::SendBandcampPlayerCommand("playpause")
     ...
     """
         # Replace placeholders with actual hotkeys from settings
         return template.format(**shortcuts)
     ```

3. **Hotkey Validation:**
   - Check for conflicts (same hotkey used twice)
   - Validate AutoHotkey syntax
   - Warn if hotkey is already used by regular shortcuts

4. **Script File Management:**
   - Generate script to: `LAUNCHER_DIR / "autohotkey" / "bandcamp_player_hotkeys.ahk"`
   - Regenerate on save
   - If script is invalid, show error and revert

## Implementation Summary

### New Components Needed:

1. **`NotificationOverlay` class** (new file or in `bandcamp_pl_gui.py`)
   - Fade-out overlay widget
   - Multi-monitor support
   - Similar to AutoHotkey script's overlay

2. **`AutoHotkeyManager` class** (new file or in `bandcamp_pl_gui.py`)
   - Manages AutoHotkey process
   - Script generation
   - Start/stop functionality

3. **Keyboard Shortcuts Dialog Updates:**
   - New section for AutoHotkey
   - Enable/disable checkbox
   - Notification toggle checkbox
   - Hotkey customization (reuse existing UI)

4. **Settings Integration:**
   - `autohotkey_enabled` (bool, default: False)
   - `autohotkey_notifications` (bool, default: True)
   - `autohotkey_shortcuts` (dict, default: standard shortcuts)

5. **PyInstaller Updates:**
   - Bundle `autohotkey/AutoHotkey.exe`
   - Bundle template script (or generate on first run)

## File Structure

```
Bandcamp Player/
├── bandcamp_pl_gui.py
│   ├── NotificationOverlay class
│   ├── AutoHotkeyManager class
│   └── Keyboard Shortcuts Dialog updates
├── launcher.py
├── launcher.spec (updated with autohotkey files)
└── autohotkey/
    ├── AutoHotkey.exe (portable v2)
    └── bandcamp_player_hotkeys.ahk (template, will be generated)
```

## Questions for Clarification

1. **Notification Style**: Should we match your AutoHotkey script exactly (same colors, font size, position) or adapt to Bandcamp Player's dark theme?

2. **Hotkey Conflicts**: If a user sets the same hotkey for both regular shortcuts and AutoHotkey, should we:
   - Warn and prevent?
   - Allow (regular shortcuts take precedence when app is focused)?
   - Show a conflict indicator?

3. **Script Regeneration**: When should we regenerate the script?
   - Immediately when user saves in Keyboard Shortcuts dialog?
   - On next app start?
   - Automatically restart AutoHotkey after regeneration?

4. **Error Handling**: If AutoHotkey fails to start, should we:
   - Show error dialog?
   - Just log and continue?
   - Retry automatically?

5. **Process Monitoring**: Should we monitor the AutoHotkey process and restart it if it crashes, or just show an error?

## Next Steps

1. Review and approve this approach
2. Create `NotificationOverlay` class
3. Create `AutoHotkeyManager` class
4. Update Keyboard Shortcuts dialog
5. Integrate with settings
6. Update PyInstaller spec
7. Test and refine

