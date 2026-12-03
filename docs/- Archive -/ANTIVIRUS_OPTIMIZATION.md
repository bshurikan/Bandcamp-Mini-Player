# Antivirus Optimization Guide

## Slow Startup Times

If `BandcampPlayer.exe` takes 30-50 seconds to start (especially on Windows 11), this is likely due to antivirus/EDR software (like SentinelOne) scanning the large executable file.

## Why It's Slow

- **Large File Size**: The executable is ~200MB because PyQt6-WebEngine bundles Chromium
- **First Run**: PyInstaller extracts files to a temp directory on first launch
- **Antivirus Scanning**: Security software scans large executables, especially unsigned ones
- **Windows 11**: More aggressive security scanning than Windows 10

## Solutions

### Option 1: Add Exclusion (Recommended)

Add the launcher directory to your antivirus exclusions:

**For SentinelOne:**
1. Open SentinelOne management console
2. Navigate to Exclusions
3. Add folder exclusion for: `C:\Path\To\BandcampPlayer\`
4. Or add file exclusion for: `BandcampPlayer.exe`

**For Windows Defender:**
1. Open Windows Security
2. Go to Virus & threat protection
3. Click "Manage settings" under Virus & threat protection settings
4. Scroll to Exclusions and click "Add or remove exclusions"
5. Add folder: `C:\Path\To\BandcampPlayer\`

**For Other Antivirus:**
- Check your antivirus documentation for exclusion settings
- Add the folder containing `BandcampPlayer.exe` to exclusions

### Option 2: Code Signing (Advanced)

Code signing the executable can reduce scan times:
- Requires a code signing certificate
- Significantly reduces antivirus false positives
- Professional solution but requires certificate purchase

### Option 3: Use Script Mode (Development)

For development/testing, run the script directly:
```bash
python bandcamp_pl_gui.py
```
This avoids the extraction overhead entirely.

## Performance Notes

- **First Launch**: Always slower due to file extraction
- **Subsequent Launches**: Should be faster (10-15 seconds) once files are cached
- **Windows 10**: Typically faster than Windows 11 due to less aggressive scanning
- **SSD vs HDD**: SSD significantly improves extraction speed

## Expected Times

- **Windows 10**: 10-15 seconds (normal)
- **Windows 11 (no AV)**: 10-15 seconds (normal)
- **Windows 11 (with AV)**: 30-50 seconds (needs exclusion)
- **After Exclusion**: 10-15 seconds (normal)

## Technical Details

The launcher uses PyInstaller's `onefile` mode which:
1. Extracts bundled files to `%TEMP%\_MEIxxxxx\` on each launch
2. Runs the Python script from the extracted location
3. Cleans up temp files on exit

Antivirus software scans:
- The initial .exe file
- The extracted files in temp directory
- Runtime behavior

Adding exclusions tells the antivirus to skip scanning these files, dramatically improving startup time.

