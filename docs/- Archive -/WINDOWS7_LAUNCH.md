# Windows 7: Launch Errors and Workarounds

Bandcamp Player officially requires **Windows 10 or later**. On Windows 7 you may see one of two different errors. They have different causes and different fixes.

---

## 1. Python DLL / Path API error (can sometimes be fixed)

**Symptoms:** The app won’t start and you see one of:

- `api-ms-win-core-path-l1-1-0.dll` (or similar) **not found**
- **Failed to load Python DLL**

**Cause:** Python 3.9+ (including 3.11) uses Windows path APIs that don’t exist on Windows 7. The Python runtime itself fails to load before any of our code runs.

**Fix (Windows 7 only, at your own risk):** A compatibility patch can provide the missing DLL so that the Python part of the app can start. This is the same approach that can get **Bandcamp Downloader** working on Windows 7.

- **Project:** [nalexandru/api-ms-win-core-path-HACK](https://github.com/nalexandru/api-ms-win-core-path-HACK/releases)  
- **Steps:**
  1. Download the **latest release** from the link above.
  2. Copy the DLLs to the correct system folder (you may need to run Explorer as Administrator):
     - **32-bit (x86):** copy to `C:\Windows\SysWOW64`
     - **64-bit (x64):** copy to `C:\Windows\System32`
  3. Reboot or restart the app and try again.

**For Bandcamp Player specifically:** This fix only addresses the **Python** loader. If you only had the “path DLL not found” or “Failed to load Python DLL” error, the patch may let the launcher start. You can then still hit the second error below.

---

## 2. QtWidgets / “procedure not found” error (not fixed by the path patch)

**Symptoms:** You see an error like:

- **English:**  
  `DLL load failed while importing QtWidgets: The specified procedure could not be found.`
- **Polish:**  
  `DLL load failed while importing QtWidgets: Nie można odnaleźć określonej procedury.`  
  *(“Nie można odnaleźć określonej procedury” = “The specified procedure could not be found.”)*

**Cause:** Bandcamp Player uses **PyQt6** (Qt 6). Qt 6 is built for **Windows 10 and later** and calls Windows APIs that don’t exist on Windows 7. The “procedure could not be found” message is the system saying one of those APIs is missing.

**Will the path patch above fix this?** **No.** The path patch only fixes the **Python** DLL / path API issue. It does **not** add the Windows 10 APIs that Qt 6 needs. So:

- **Bandcamp Downloader** uses **tkinter**, which works on Windows 7. Once the path patch gets Python loading, the Downloader can run.
- **Bandcamp Player** uses **PyQt6**. Even with the path patch, loading `QtWidgets` will still fail on Windows 7 with the “procedure not found” error.

**What to do:**

- **Recommended:** Use Bandcamp Player on **Windows 10 or 11**.
- **Advanced (unsupported):** Some people have run Qt 6 on Windows 7 using patched Qt DLLs or compatibility layers (e.g. VxKex). We do not support or test these; use at your own risk.

---

## Summary

| Error | Cause | Path patch helps? | Bandcamp Player on Win7? |
|-------|--------|--------------------|---------------------------|
| `api-ms-win-core-path...` not found / Failed to load Python DLL | Python 3.11+ path APIs missing on Win7 | Yes (may get Python to start) | Maybe to first screen, then see Qt error below |
| DLL load failed while importing **QtWidgets**: procedure not found | Qt 6 / PyQt6 requires Windows 10+ | No | No – need Windows 10+ or unsupported hacks |

So: the same path patch that can get **Bandcamp Downloader** working on Windows 7 does **not** fix the **Bandcamp Player** “QtWidgets / procedure not found” error. For Bandcamp Player, the only officially supported fix is to run it on Windows 10 or later.
