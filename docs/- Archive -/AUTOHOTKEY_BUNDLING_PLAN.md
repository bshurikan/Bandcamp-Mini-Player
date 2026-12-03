# AutoHotkey Bundling Plan for Bandcamp Player

## Overview
This document outlines the plan to create a standalone AutoHotkey script for Bandcamp Player and bundle it with the application, allowing users to enable/disable global hotkeys via a setting in the Keyboard Shortcuts menu.

## Goals
1. Extract Bandcamp Player-specific functionality from the user's personal AutoHotkey script
2. Create a minimal, standalone AutoHotkey v2 script
3. Bundle AutoHotkey v2 executable and the script with the PyInstaller build
4. Add a setting in Settings > Keyboard Shortcuts to enable/disable the AutoHotkey script
5. Automatically launch/stop the AutoHotkey script based on user preference

## Technical Approach

### 1. AutoHotkey Script Extraction

**Required Components from Original Script:**
- Bandcamp Player window detection (lines 790-838)
- Named pipe IPC communication (`SendBandcampPlayerCommand` function, lines 1039-1061)
- Bandcamp Player-specific shortcuts (lines 139-146):
  - `^+!Right` → `next_album`
  - `^+!Left` → `prev_album`
  - `^+Up` → `volume_up`
  - `^+Down` → `volume_down`
  - `^+M` → `mute`
  - `^!P` → `toggle_playlist`
  - `^+!P` → `toggle_playlist_expand`
  - `^!M` → `cycle_app_mode`
- Media key support (Play/Pause/Next/Prev) - routes through IPC
- Safety system (modifier cleanup) - simplified version

**Components to Remove:**
- Media focus system (not needed for standalone)
- Other media apps (MusicBee, PotPlayer, browsers)
- Mouse hold system
- Dreamweaver automation
- Window transparency controls
- UofG tools
- All other non-Bandcamp Player features

### 2. Minimal AutoHotkey Script Structure

```ahk
#Requires AutoHotkey v2.0
#SingleInstance Force

; Bandcamp Player Global Hotkeys
; Minimal script for Bandcamp Player keyboard shortcuts

; Media keys (hardware media keys)
$Media_Play_Pause::SendBandcampPlayerCommand("playpause")
$Media_Next::SendBandcampPlayerCommand("next")
$Media_Prev::SendBandcampPlayerCommand("prev")

; Bandcamp Player specific shortcuts
^+!Right::SendBandcampPlayerCommand("next_album")
^+!Left::SendBandcampPlayerCommand("prev_album")
^+Up::SendBandcampPlayerCommand("volume_up")
^+Down::SendBandcampPlayerCommand("volume_down")
^+M::SendBandcampPlayerCommand("mute")
^!P::SendBandcampPlayerCommand("toggle_playlist")
^+!P::SendBandcampPlayerCommand("toggle_playlist_expand")
^!M::SendBandcampPlayerCommand("cycle_app_mode")

; Media controls (Ctrl+Alt+Left/Right/Space)
^!Left::SendBandcampPlayerCommand("prev")
^!Space::SendBandcampPlayerCommand("playpause")
^!Right::SendBandcampPlayerCommand("next")

; Functions
SendBandcampPlayerCommand(command) {
    pipeName := "\\.\pipe\BandcampPlayerIPC"
    pipe := DllCall("CreateFile", "Str", pipeName, "UInt", 0x40000000, "UInt", 0, "Ptr", 0, "UInt", 3, "UInt", 0, "Ptr", 0, "Ptr")
    INVALID_HANDLE_VALUE := -1
    if (pipe != INVALID_HANDLE_VALUE && pipe != 0) {
        commandWithNewline := command . "`n"
        commandBytes := Buffer(StrLen(commandWithNewline) + 1, 0)
        StrPut(commandWithNewline, commandBytes, "UTF-8")
        bytesWritten := 0
        DllCall("WriteFile", "Ptr", pipe, "Ptr", commandBytes.Ptr, "UInt", StrLen(commandWithNewline), "UInt*", &bytesWritten, "Ptr", 0)
        DllCall("FlushFileBuffers", "Ptr", pipe)
        DllCall("CloseHandle", "Ptr", pipe)
        return true
    }
    return false
}

; Window detection (optional - for future enhancements)
FindBandcampPlayerWindow() {
    ; Check python.exe and pythonw.exe processes
    pythonProcesses := ["python.exe", "pythonw.exe"]
    for processName in pythonProcesses {
        if (ProcessExist(processName)) {
            windows := WinGetList("ahk_exe " . processName)
            for hwnd in windows {
                title := WinGetTitle("ahk_id " . hwnd)
                if (InStr(title, "- Bandcamp Player", false) || InStr(title, "Bandcamp", false)) {
                    return hwnd
                }
            }
        }
    }
    return 0
}
```

### 3. Bundling AutoHotkey v2 with PyInstaller

**Approach:**
1. **Download AutoHotkey v2 Portable**: Get the portable version of AutoHotkey v2 (AutoHotkey.exe)
2. **Include in PyInstaller**: Add AutoHotkey.exe and the .ahk script to the PyInstaller bundle
3. **Extract at Runtime**: Extract both files to a temporary directory when the app starts
4. **Launch Script**: Use subprocess to launch AutoHotkey.exe with the .ahk script
5. **Monitor Process**: Track the AutoHotkey process to ensure it's running

**File Structure:**
```
Bandcamp Player/
├── bandcamp_pl_gui.py
├── launcher.py
├── launcher.spec
├── autohotkey/
│   ├── AutoHotkey.exe  (portable v2 executable)
│   └── bandcamp_player_hotkeys.ahk  (minimal script)
└── ...
```

**PyInstaller Configuration:**
- Add `autohotkey/` directory to `datas` in `launcher.spec`
- Extract to a known location (e.g., `LAUNCHER_DIR / "autohotkey"`)
- Launch from extracted location

### 4. Python Implementation

**New Components Needed:**

1. **AutoHotkey Manager Class**:
   ```python
   class AutoHotkeyManager:
       def __init__(self, launcher_dir):
           self.launcher_dir = launcher_dir
           self.ahk_dir = launcher_dir / "autohotkey"
           self.ahk_exe = self.ahk_dir / "AutoHotkey.exe"
           self.ahk_script = self.ahk_dir / "bandcamp_player_hotkeys.ahk"
           self.process = None
       
       def is_enabled(self):
           return self.settings.get("autohotkey_enabled", False)
       
       def start(self):
           # Extract files if needed
           # Launch AutoHotkey.exe with script
           # Store process reference
       
       def stop(self):
           # Terminate AutoHotkey process
       
       def is_running(self):
           # Check if process is still alive
   ```

2. **Settings Integration**:
   - Add `autohotkey_enabled` to settings (default: False)
   - Add checkbox in Keyboard Shortcuts dialog
   - Auto-start/stop on app launch/exit based on setting

3. **Process Management**:
   - Launch AutoHotkey on app startup if enabled
   - Stop AutoHotkey on app exit
   - Handle AutoHotkey crashes gracefully
   - Optionally restart if it dies unexpectedly

### 5. UI Integration

**Keyboard Shortcuts Dialog Enhancement:**
- Add a new section: "Global Hotkeys (AutoHotkey)"
- Add checkbox: "Enable Global Hotkeys via AutoHotkey"
- Show status: "AutoHotkey: Running" / "AutoHotkey: Stopped"
- Add note: "Global hotkeys work even when Bandcamp Player is not focused"

**Settings Menu:**
- Optionally add a quick toggle in the main settings menu
- Show current status (enabled/disabled)

## Implementation Steps

1. **Create Minimal AutoHotkey Script**
   - Extract Bandcamp Player code
   - Test standalone functionality
   - Verify IPC communication works

2. **Download AutoHotkey v2 Portable**
   - Get latest AutoHotkey v2 portable executable
   - Verify it works with the script

3. **Implement AutoHotkey Manager**
   - Create `AutoHotkeyManager` class
   - Add file extraction logic
   - Add process launch/stop methods

4. **Integrate with Settings**
   - Add setting to `bandcamp_pl_gui.py`
   - Add UI checkbox in Keyboard Shortcuts dialog
   - Connect enable/disable functionality

5. **Update PyInstaller Spec**
   - Add `autohotkey/` to `datas`
   - Test bundling and extraction

6. **Testing**
   - Test with .exe launcher
   - Verify hotkeys work when enabled
   - Verify hotkeys don't interfere when disabled
   - Test IPC communication reliability

## Considerations

### Pros
- ✅ Self-contained solution (no external dependencies)
- ✅ Works globally (even when app not focused)
- ✅ User can enable/disable as needed
- ✅ Minimal script (fast, lightweight)

### Cons
- ⚠️ Adds ~2-3MB to bundle size (AutoHotkey.exe)
- ⚠️ Another process to manage
- ⚠️ Potential conflicts with user's existing AutoHotkey scripts
- ⚠️ Requires Windows (AutoHotkey is Windows-only)

### Alternatives Considered
1. **Python Global Hotkey Libraries** (pynput, keyboard): 
   - ❌ May require admin privileges
   - ❌ Less reliable than AutoHotkey
   - ❌ More complex implementation

2. **Windows Hooks (ctypes)**:
   - ❌ Very complex
   - ❌ Requires low-level Windows API knowledge
   - ❌ Harder to maintain

3. **Keep External Script**:
   - ❌ User must manually install AutoHotkey
   - ❌ Not self-contained
   - ❌ More setup required

## Recommendations

1. **Default to Disabled**: Start with AutoHotkey disabled by default to avoid conflicts
2. **Clear Documentation**: Explain what AutoHotkey does and why it's needed
3. **Graceful Degradation**: If AutoHotkey fails to start, app should still work (just without global hotkeys)
4. **Process Monitoring**: Optionally monitor and restart AutoHotkey if it crashes
5. **User Control**: Make it easy to enable/disable without restarting the app

## Questions to Resolve

1. Should AutoHotkey start automatically on app launch if enabled, or only when user enables it?
2. Should we show a notification when AutoHotkey starts/stops?
3. Should we allow users to customize the hotkey combinations in the AutoHotkey script?
4. How should we handle conflicts with user's existing AutoHotkey scripts?

## Next Steps

1. Review and approve this plan
2. Create minimal AutoHotkey script
3. Implement AutoHotkeyManager class
4. Add UI controls
5. Test and refine

