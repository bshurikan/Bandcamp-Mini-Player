# System Requirements

## Windows

- **Windows 10 or later** (64-bit recommended).

Bandcamp Player uses **PyQt6** (Qt 6), which only supports Windows 10 and newer. It does **not** support Windows 7 or Windows 8/8.1.

For **Windows 7** launch errors (including the Python path DLL fix that works for Bandcamp Downloader), see **[Windows 7: Launch Errors and Workarounds](WINDOWS7_LAUNCH.md)**.

### If you see "DLL load failed while importing QtWidgets"

This error often appears when running the app (or the `.exe`) on **Windows 7 or Windows 8**:

- **English:**  
  `DLL load failed while importing QtWidgets: The specified procedure could not be found.`
- **Polish (and similar in other languages):**  
  `DLL load failed while importing QtWidgets: Nie można odnaleźć określonej procedury.`  
  *(“Nie można odnaleźć określonej procedury” = “The specified procedure could not be found.”)*

**Cause:** Qt 6’s DLLs call Windows APIs that exist only on Windows 10 and later. On older Windows, the loader reports “procedure not found” when loading PyQt6’s QtWidgets.

**What to do:**

1. **Upgrade to Windows 10 or 11** (recommended), or  
2. Run the app on a machine that already has Windows 10 or later.

If you launch via the **BandcampPlayer.exe** launcher, it will detect Windows 7/8 and show a clear “Unsupported Windows Version” message instead of the raw DLL error. If you run the Python script directly on an older Windows version, you will still see the DLL/ImportError above; the fix is the same (use Windows 10+).

### Windows 10 and the same error

On **Windows 10**, the same DLL message can sometimes appear if:

- **Visual C++ Redistributable** is missing or damaged. Install or repair the [Microsoft Visual C++ Redistributable](https://learn.microsoft.com/en-us/cpp/windows/latest-supported-vc-redist) (latest supported x64).
- The app was built on a different OS/SDK. Rebuilding the launcher on a Windows 10 machine and redistributing can help.
- Antivirus or security software is blocking or modifying DLLs. Temporarily excluding the app folder or adding an exception may help for testing.

---

## Other platforms

- **macOS / Linux:** Not officially supported; the app is developed and tested on Windows. Running from source may work on some setups but is unsupported.

## Summary

| Requirement | Minimum |
|------------|---------|
| OS (Windows) | Windows 10 or later (64-bit) |
| GUI framework | PyQt6 (Qt 6) — implies Win10+ on Windows |
