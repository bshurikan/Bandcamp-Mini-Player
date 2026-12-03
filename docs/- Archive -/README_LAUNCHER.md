# Bandcamp Player - Running the Application

## Quick Start

**To run the Bandcamp Player, use one of these methods:**

1. **Recommended: Use the launcher** (works on all Windows versions)
   - Double-click `launcher.py`
   - Or run from command line: `python launcher.py`

2. **Alternative: Use the batch file** (Windows only)
   - Double-click `run_player.bat` or `run_player_debug.bat`
   - `run_player_debug.bat` keeps the console open to show any errors

3. **For development/testing:**
   - Use `launcher.py` or the `.bat` files
   - Direct execution of `bandcamp_pl_gui.py` may not work reliably on Windows 10

## Why Use the Launcher?

The launcher (`launcher.py`) is recommended because it:

- ✅ **Works reliably on all Windows versions** (Windows 10 and Windows 11)
- ✅ **Handles errors gracefully** - Shows error dialogs if something goes wrong
- ✅ **Checks dependencies** - Automatically detects and can install missing packages
- ✅ **Verifies Python version** - Ensures you're using the correct Python version
- ✅ **Sets up the environment correctly** - Ensures the script runs from the correct directory

## System Requirements

- **Python**: 3.11.6 (exact version required)
- **Operating System**: Windows 10 or Windows 11
- **Dependencies**: 
  - PyQt6
  - PyQt6-WebEngine
  - qtawesome (optional, for icons)

## Installation

1. **Install Python 3.11.6**
   - Download from [python.org](https://www.python.org/downloads/)
   - Make sure to check "Add Python to PATH" during installation

2. **Install dependencies**
   - The launcher will automatically check and can install dependencies
   - Or manually run: `pip install -r requirements.txt`

3. **Run the application**
   - Use `launcher.py` (recommended)
   - Or use `run_player.bat` / `run_player_debug.bat`

## Troubleshooting

### Application won't start

1. **Check Python version:**
   ```bash
   python --version
   ```
   Should show: `Python 3.11.6`

2. **Check dependencies:**
   ```bash
   pip list | findstr PyQt6
   ```
   Should show PyQt6 and PyQt6-WebEngine

3. **Use the debug batch file:**
   - Run `run_player_debug.bat` to see error messages
   - Check `Logs/crash_log.txt` for detailed error information

4. **Try the launcher:**
   - The launcher provides better error messages and can help diagnose issues

### Direct execution issues on Windows 10

If you try to run `bandcamp_pl_gui.py` directly by double-clicking and it doesn't work:

- **This is expected behavior** - The script is designed to be run via the launcher
- **Solution**: Use `launcher.py` or one of the `.bat` files instead
- **Why**: Windows 10 handles Python file execution differently than Windows 11, and the launcher ensures consistent behavior across both versions

### Error messages

- **Import errors**: Usually means dependencies are missing. Run `pip install -r requirements.txt`
- **Python version errors**: Make sure you have Python 3.11.6 installed
- **Console errors**: Normal warnings (network, graphics) can be ignored - they don't affect functionality

## Distribution

When distributing the application as a compiled `.exe`:

- The launcher/executable will handle everything automatically
- End users won't need Python installed
- No need to worry about file associations or execution methods
- The launcher's error handling and dependency checking will be built into the executable

## Development Notes

For developers working on the code:

- Use `launcher.py` for normal development
- Use `run_player_debug.bat` when you need to see console output
- The direct execution limitations only affect the raw `.py` file - compiled executables will work fine

## Files

- **`launcher.py`** - Main launcher (recommended way to run)
- **`bandcamp_pl_gui.py`** - Main application code
- **`run_player.bat`** - Windows batch file runner
- **`run_player_debug.bat`** - Windows batch file runner with console output
- **`requirements.txt`** - Python dependencies

---

**Note**: This README will be incorporated into the main README when the application is ready for distribution.

