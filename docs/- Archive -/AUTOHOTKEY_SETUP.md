# AutoHotkey Setup Instructions

## Overview
Bandcamp Player includes support for global hotkeys via AutoHotkey v2. This allows keyboard shortcuts to work even when the app is not focused.

## Setup Steps

### 1. Download AutoHotkey v2 Portable
1. Go to https://www.autohotkey.com/download/ahk-v2.exe
2. Download the portable version (ahk-v2.exe)
3. Rename it to `AutoHotkey.exe`
4. Place it in the `autohotkey/` directory in the Bandcamp Player folder

### 2. Directory Structure
After setup, your directory should look like:
```
Bandcamp Player/
├── autohotkey/
│   └── AutoHotkey.exe  (portable v2 executable)
├── bandcamp_pl_gui.py
├── launcher.py
└── ...
```

### 3. Building the Launcher
When building the launcher with PyInstaller, the `autohotkey/` directory will be bundled automatically.

### 4. Usage
1. Open Bandcamp Player
2. Go to Settings > Keyboard Shortcuts
3. Scroll to the "Global Hotkeys (AutoHotkey)" section
4. Check "Enable Global Hotkeys via AutoHotkey"
5. Customize hotkeys if desired
6. Click OK

The AutoHotkey script will be generated automatically and the process will start.

## Features

- **Global Hotkeys**: Work even when Bandcamp Player is not focused
- **Customizable**: All hotkeys can be customized in the Keyboard Shortcuts dialog
- **Auto-Restart**: If AutoHotkey crashes, it will automatically restart (up to 3 attempts)
- **Notifications**: Optional fade-out notifications when AutoHotkey starts/stops
- **Process Monitoring**: Automatically monitors and restarts AutoHotkey if it crashes

## Troubleshooting

### AutoHotkey fails to start
- Ensure `AutoHotkey.exe` is in the `autohotkey/` directory
- Check that the file is not blocked by Windows (right-click > Properties > Unblock)
- Verify you have the v2 version (not v1)

### Hotkeys not working
- Ensure AutoHotkey is enabled in Settings > Keyboard Shortcuts
- Check that the AutoHotkey process is running (Task Manager > Processes > AutoHotkey.exe)
- Verify hotkeys are not conflicting with other applications

### Script generation errors
- Check that the `autohotkey/` directory is writable
- Ensure you have write permissions in the Bandcamp Player directory

## Notes

- AutoHotkey is Windows-only
- The script is auto-generated and should not be edited manually
- If you edit the script manually, it will be overwritten when you save settings

