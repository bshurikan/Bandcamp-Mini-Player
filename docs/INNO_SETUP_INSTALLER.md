# Inno Setup installer (Windows distributable)

This project ships as a **PyInstaller onedir** folder (`dist\Beni's Bandcamp Player\`). **Inno Setup** wraps that folder into a single `Setup.exe` for testers and releases.

You need:

1. **Inno Setup 6.x** (you have 6.7.2) — [jrsoftware.org/isinfo.php](https://jrsoftware.org/isinfo.php)
2. A fresh **PyInstaller build** (`Build_Pyinstaller_EXE.bat`)

---

## Quick start

```text
1. Build_Pyinstaller_EXE.bat     ← creates dist\Beni's Bandcamp Player\
2. Build_Inno_Installer.bat        ← creates dist\installer\BenisBandcampPlayer-Setup-4.0.exe
```

If the `.bat` window **flashes and closes** (common when the project path contains `(Python)` or `Beni's`), use the PowerShell script instead:

```powershell
Right-click Build_Inno_Installer.ps1 → Run with PowerShell
```

Or from PowerShell in the project folder:

```powershell
.\Build_Inno_Installer.ps1
```

Or open `installer\BeniBandcampPlayer.iss` in the **Inno Setup Compiler** GUI and press **Compile**.

---

## Yes — you need a script

Inno does not auto-detect your app. The script (`*.iss`) defines:

| Section | Purpose |
|---------|---------|
| `[Setup]` | App name, version, install dir, compression, icons |
| `[Files]` | What to copy (your entire PyInstaller `dist` folder) |
| `[Icons]` | Start menu / optional desktop shortcut |
| `[Run]` | Optional “launch after install” |
| `[Files]` | Also fails compile if `dist\` is missing (no `[Code]` needed) |

Project script: **`installer/BeniBandcampPlayer.iss`**

---

## Build pipeline (order matters)

```mermaid
flowchart LR
  A[Source + modules] --> B[Build_Pyinstaller_EXE.bat]
  B --> C["dist/Beni's Bandcamp Player/"]
  C --> D[Build_Inno_Installer.bat]
  D --> E["dist/installer/*-Setup.exe"]
```

**PyInstaller output layout** (what Inno packages):

```text
dist/Beni's Bandcamp Player/
  Beni's Bandcamp Player.exe    ← main launcher
  update_helper.exe             ← in-app updates
  _internal/                    ← Python + Qt WebEngine + deps
  bandcamp_pl_gui.py
  modules/
  Logo/
  Themes/
  bandcamp_player_hotkeys.exe
  ...
```

Inno copies **everything** under that folder into `{app}` (default: `%LOCALAPPDATA%\Beni's Bandcamp Player\` — per-user, no UAC).

See [Install location: why not Program Files?](#install-location-why-not-program-files) below.

---

## Install location: why not Program Files?

**Program Files is a poor fit for this app.** Use **per-user LocalAppData** instead (Discord-style).

| Concern | Program Files (`{autopf}`) | LocalAppData (`{localappdata}`) |
|---------|---------------------------|----------------------------------|
| **UAC on install** | Usually requires admin | No elevation (`PrivilegesRequired=lowest`) |
| **Runtime writes** | Blocked or virtualized — `settings.json`, `Playlists\`, `Logs\`, `webengine_storage\`, `album_theme_cache.json` live next to the exe | Fully writable by the user |
| **Helper exes** | `update_helper.exe`, `bandcamp_player_hotkeys.exe`, `QtWebEngineProcess.exe` must spawn from install dir — works, but updates/helpers fail if they need to write nearby | Same spawn model, directory stays writable |
| **In-app updates** | Delta/replace files under `{app}` may fail without admin | Matches how Discord/Spotify user installs behave |

**Default install path (current script):**

```text
C:\Users\<You>\AppData\Local\Beni's Bandcamp Player\
```

The installer uses **`DisableDirPage=yes`** — there is no “choose install folder” step (Discord-style). The path above is always used for new installs. Upgrades keep the same `{app}` via stable `AppId`. Advanced override: `Setup.exe /DIR="C:\custom\path"` (not recommended; breaks the documented uninstall data wipe paths).

**Separate from Qt AppData** (cookies / fan profile cache):

```text
C:\Users\<You>\AppData\Local\Bandcamp Tools\Beni's Bandcamp Player\
```

That second path is created by the app via `QStandardPaths.AppDataLocation` — the installer does not need to manage it.

**Future hardening (optional, not required for testers):** move all user-writable files out of `{app}` into `%AppData%` only. That would be an app-code change; until then, LocalAppData install is the correct installer choice.

---

## License file in the installer

**Should you add one?** Recommended for a public distributable, but not strictly required for friends-and-family testers.

| Approach | When to use |
|----------|-------------|
| **No license page** | Quick internal testers; open GitHub repo with implicit “use at your own risk” |
| **Short EULA** (`EULA.txt` + `LicenseFile=` in `.iss`) | Public releases; clarifies no warranty, Bandcamp is third-party, not affiliated |
| **Open-source license (MIT, etc.)** | If you want others to fork/redistribute the *player code* — separate from Bandcamp’s content/terms |

**What to include in a simple EULA (not legal advice — have a lawyer review for commercial release):**

- Software provided “as is” without warranty  
- You are not Bandcamp; users must comply with Bandcamp’s terms when streaming/buying music  
- You are not liable for data loss, playback issues, or third-party service changes  
- Optional: donation/support links (Ko-fi, GitHub)

**Enabled in this project:** `EULA.txt` at repo root, in `.iss`:

```iss
LicenseFile=..\EULA.txt
```

Users must click “I agree” before install proceeds.

---

## Code signing (overview)

Code signing tells Windows **who published** the binary. Unsigned installers trigger **SmartScreen** (“Windows protected your PC”) until enough users run it and reputation builds.

### What gets signed

Typically **both**:

1. **`BenisBandcampPlayer-*-Setup.exe`** (the installer)  
2. **`Beni's Bandcamp Player.exe`** and optionally `update_helper.exe` inside the dist (best practice)

Inno can sign the setup exe at compile time; dist exes are signed before packaging or in a post-build step.

### What you need

| Item | Details |
|------|---------|
| **Certificate** | **Authenticode** code-signing cert (not the same as HTTPS/TLS) |
| **Type** | **Standard OV** (~$200–400/yr) or **EV** (~$400–700/yr; instant SmartScreen trust for many publishers) |
| **Providers** | DigiCert, Sectigo, SSL.com, etc. |
| **Identity verification** | Business or individual verification (EV stricter) |
| **Hardware (EV)** | USB token or cloud HSM for private key |

### Tools

- **`signtool.exe`** — from Windows SDK (`SignTool sign /fd SHA256 /tr http://timestamp.digicert.com ...`)  
- **Inno Setup** — `[Setup] SignTool=...` or `/S` hooks in `Build_Inno_Installer.bat` after compile  
- **Timestamp server** — required so signatures stay valid after cert expiry  

### Rough workflow (when you have a cert)

```text
1. PyInstaller build → dist\
2. signtool sign main exe + update_helper.exe + hotkeys exe
3. ISCC compiles installer (with SignTool configured to sign Setup.exe)
4. Upload signed Setup.exe to GitHub Releases
```

### Without signing (fine for early testers)

- Share via GitHub Releases + README: “Click More info → Run anyway”  
- Reputation improves over time for **unsigned** builds too, but slowly  
- Testers you know can bypass SmartScreen once; strangers may bounce  

### Cost / effort summary

| Stage | Effort |
|-------|--------|
| **Testers you trust** | Skip signing |
| **Public beta** | Consider OV cert + sign Setup.exe only |
| **Wide public release** | EV cert + sign installer and all shipped exes |

---

## Version and metadata

Keep these in sync when releasing:

| File | Field |
|------|--------|
| `installer/BeniBandcampPlayer.iss` | `#define MyAppVersion` |
| `launcher_version_info.txt` | `FileVersion` / `ProductVersion` |
| `Build_Pyinstaller_EXE.bat` → `brand_qtwebengine_process.py` | `--version` |

The installer output filename is `{#MyAppSetupFileBase}.exe` in `BeniBandcampPlayer.iss` (currently **Beni's Bandcamp Player 4 Setup.exe**). Change `MyAppSetupFileBase` when you want a new name on rebuild — manual renames are fine but the next compile will use the script again.

**Important:** Do **not** change `AppId` in the `.iss` file after release — Windows uses it to upgrade in place instead of side-by-side installs.

---

## User data and upgrades

| Location | Contents | Installer behavior |
|----------|----------|-------------------|
| `{app}\settings.json` | Main settings | Created at first run; **not** in dist build → preserved on upgrade |
| `{app}\Playlists\`, `Logs\`, `Backups\`, etc. | User content | Kept on uninstall unless user checks **Remove my saved data** |
| `%LOCALAPPDATA%\Bandcamp Tools\` | Qt cookies / fan state (`QStandardPaths`, Local) | Kept by default; removed with **Remove my saved data** |
| `%APPDATA%\Bandcamp Tools\` | Qt / org data (Roaming) | Kept by default; removed with **Remove my saved data** |

Upgrades overwrite packaged files (`exe`, `_internal`, `modules`, …) with `ignoreversion`.

### Uninstall — optional data removal

At uninstall, a **single custom dialog** asks to remove the app (same text as the standard Inno confirm) with an optional checkbox:

**Also remove my saved data** (unchecked by default).

The built-in second confirmation is suppressed by appending `/SILENT /BBPUNINSTALLUI` to the registry `UninstallString` on install (and relaunching `unins000.exe` with those flags if started manually).

If the checkbox is checked, after program files are removed the uninstaller deletes these folders entirely:

- `%LOCALAPPDATA%\Beni's Bandcamp Player\` (install dir + settings, playlists, caches, logs)
- `%LOCALAPPDATA%\Bandcamp Tools\` (Qt WebEngine profile / fan account data, Local)
- `%APPDATA%\Bandcamp Tools\` (Roaming org data)

If the checkbox is unchecked, only files tracked by the installer are removed; runtime files such as `settings.json` and `Playlists\` remain for a later reinstall.

(Inno Setup cannot add a checkbox to the stock uninstall confirm dialog; `CreateCustomPage` is install-only. The combined `CreateCustomForm` + `/SILENT` pattern is the usual workaround. The uninstall confirm uses `CreateCustomForm(0,0,...)` then assigns `ClientWidth` / `ClientHeight` so the dialog frame matches the laid-out content.)

**Silent uninstall with data wipe:** `unins000.exe /SILENT /REMOVEDATA=1` (custom `REMOVEDATA` param read in `[Code]`).

**Uninstall complete message:** The registry `UninstallString` uses `/SILENT` to hide Inno’s duplicate confirm dialog, which also suppresses the stock “removed successfully” box. When uninstall is started with `/BBPUNINSTALLUI` (normal Settings uninstall), a custom **Uninstall complete** `MsgBox` is shown at the end (`CurUninstallStepChanged`, `usDone`).

**Note:** `%APPDATA%\Beni's Bandcamp Player\` (single-instance lock, update handoff marker) is **not** removed by this option — delete manually if needed.

---

## Customization checklist

Before shipping to testers, review in `BeniBandcampPlayer.iss`:

- [ ] **`MyAppVersion`** matches release
- [ ] **`LicenseFile`** — `EULA.txt` at repo root (see [License file](#license-file-in-the-installer))
- [ ] **`DefaultDirName`** — `{localappdata}\...` (current; do not switch to `{autopf}` without app refactors)
- [ ] **`DisableDirPage=yes`** — no destination picker (current)
- [ ] **`PrivilegesRequired=lowest`** — no UAC (current)
- [ ] **Start menu + desktop** — tasks `startmenu` and `desktopicon` are **checked** by default; no separate Start Menu folder page
- [ ] **`OutputBaseFilename`** — naming for GitHub Releases
- [ ] **Code signing** — optional; see [Code signing](#code-signing-overview)

---

## GUI workflow (Inno Setup Compiler)

1. **File → Open** → `installer\BeniBandcampPlayer.iss`
2. **Build → Compile** (or Ctrl+F9)
3. Output: `dist\installer\`

Optional: **Tools → Configure Sign Tools** if you add a code-signing certificate later.

---

## Troubleshooting

| Problem | Fix |
|---------|-----|
| “Build output not found” / Source file does not exist | Run `Build_Pyinstaller_EXE.bat` first |
| Compiler error `comma expected` in `[Code]` | Apostrophe in `Beni's` inside Pascal strings — script no longer uses `[Code]` for dist checks |
| `Build_Inno_Installer.bat` flashes and closes | Project path has `(Python)` and/or `Beni's` — CMD chokes on `( )` inside `if (...)` blocks. Use **`Build_Inno_Installer.ps1`** or compile the `.iss` in Inno GUI. Batch file rewritten to use `goto` instead of blocks. |
| ISCC not found | Install Inno Setup; or add `ISCC.exe` to PATH |
| Install fails “file in use” | Close the player; script uses `CloseApplications=force` |
| Huge installer size | Expected (~300MB+ with Qt WebEngine); `lzma2/max` helps |
| Apostrophe in paths | Script uses quoted `{#DistDir}`; build .bat runs from project root |

---

## Optional next steps

- **Code signing** — see [Code signing](#code-signing-overview)
- **`EULA.txt`** / **`THIRD_PARTY_NOTICES.txt`** — shipped with installer and portable zip; see `docs/LEGAL_AND_DISTRIBUTION.md`
- **GitHub Actions** — run PyInstaller + ISCC on tag push
- **Separate “portable” zip** — zip `dist\Beni's Bandcamp Player\` without installer for power users
- **Long-term:** migrate runtime writes from `{app}` to `%AppData%` only (app code change; then Program Files *could* work, but LocalAppData remains fine)

---

## Related files

| File | Role |
|------|------|
| `Build_Pyinstaller_EXE.bat` | Full PyInstaller + copy_app_to_dist pipeline |
| `launcher.spec` / `update_helper.spec` | PyInstaller specs |
| `copy_app_to_dist.py` | Copies app assets into dist root |
| `installer/BeniBandcampPlayer.iss` | Inno Setup script |
| `Build_Inno_Installer.bat` / `.ps1` | Command-line compile helper |
