# Beni's Bandcamp Player — Update System

This document describes how application updates are detected, presented to users, and applied for **frozen** (PyInstaller one-folder) installs. Development workflows that run `bandcamp_pl_gui.py` directly do not need the helper executable.

## Overview

1. **Version source of truth** — `launcher_manifest.json` on the GitHub repository **default branch** (`main`), fetched over HTTPS as raw content from `raw.githubusercontent.com`. When **`use_dev_update_manifest`: true** is set in that install’s **`settings.json`** (no UI toggle; default off), the app fetches **`launcher_manifest_dev.json`** instead (pre-release testing only).
2. **Local version** — The running app compares the manifest’s **`version`** field to **`bandcamp_pl_gui.py`’s `__version__`** (resolved via `_get_version()` / `__main__`).
3. **When an update exists** — The main window shows a themed Qt **Update Available** dialog. Behavior depends on whether the install is frozen, whether **`update_package_url`** is set, and whether **`update_helper.exe`** is present next to the main executable.
4. **Applying patches** — **`update_helper.exe`** is a small one-file PyInstaller build. It runs **after** the main app exits, downloads a ZIP from the manifest URL, optionally verifies SHA-256, extracts files into the install root, then offers to restart **`Beni's Bandcamp Player.exe`**.

The legacy launcher (`launcher.py`) **no longer** shows its own Tkinter “launcher update” dialog or performs a separate delayed manifest check. All user-visible update UX lives in **`PlayerWindow`** so there is a single, consistent flow.

---

## `launcher_manifest.json`

Hosted at repository root on **`main`** (example pattern):

`https://raw.githubusercontent.com/<owner>/<repo>/main/launcher_manifest.json`

### Required fields

| Field | Purpose |
|-------|---------|
| **`version`** | Latest app version string (compared to local `__version__` using dotted numeric segments). |
| **`release_url`** | GitHub release page (or tag URL). Required even when delta updates are configured; used for **Open Release Page** and fallbacks. |

### Optional fields

| Field | Purpose |
|-------|---------|
| **`release_date`** | Informational (not used by the updater logic in code reviewed here). |
| **`notes`** | Shown as a short preview in the update dialog (first lines). |
| **`update_package_url`** | Direct HTTPS URL to a **ZIP** of changed files (see [Delta packages](#delta-packages)). Must not be a GitHub `blob` HTML page — use **`raw.githubusercontent.com`** or **`releases/download/...`** URLs. |
| **`update_package_sha256`** | Lowercase hex SHA-256 of the ZIP file. If empty, the helper skips checksum verification. |

If **`update_package_url`** is empty or missing, frozen users only get the browser-oriented flow (open **`release_url`**). Script-mode users always use that simpler path.

---

## Delta packages (ZIP layout)

- Entries must be **paths relative to the install root** (same folder as **`Beni's Bandcamp Player.exe`**).
- Typical contents: updated **`modules\*.py`**, occasionally **`bandcamp_pl_gui.py`** or a new main exe asset.
- **Do not include** **`update_helper.exe`** (or legacy **`Update Helper.exe`**) in in-app delta ZIPs. The helper is the process doing the extract; Windows locks the running exe and the update appears stuck on “Extracting…”. Ship a new helper only via the **full installer** or **portable zip**, not the delta package.
- Same caution for **`bandcamp_player_hotkeys.exe`** if that helper is running during an update (usually skip it in deltas too).
- The helper waits for player shutdown, then until install-folder children (e.g. **`QtWebEngineProcess.exe`**) release **`_internal`** locks before extracting. Extraction retries briefly if a single file is still locked.

---

## Main application (`modules/player_window.py`)

### Check implementation

- **`check_for_updates()`** — Uses **`requests`** to GET the manifest JSON.
- **`_compare_versions()`** — Numeric dotted comparison (non-numeric segments treated as `0`).
- **`_check_for_updates_background()`** — Calls **`check_for_updates(show_if_no_update=False)`** so “already up to date” does not spam dialogs.

### Automatic check timing

- A short **startup timer** (~1.5s) runs an auto-check when **`auto_check_updates`** is enabled in settings.
- A second **fallback timer** (~8s) covers rare cases where the WebEngine-deferred path never fires.
- After a successful Bandcamp page load, a **coalesced timer** (short delay) can also trigger the first successful check. **`_update_check_done`** ensures only **one** automatic check per session.

Manual **Check for updates** from the menu always uses **`show_if_no_update=True`** (shows errors or “up to date” when relevant).

### Frozen + delta path (`can_in_app`)

When **`sys.frozen`**, **`update_package_url`** is non-empty, and **`update_helper.exe`** exists (or legacy **`Update Helper.exe`** — see below):

- **Yes** — Writes a temporary JSON **job file**, starts **`update_helper.exe`** detached, then quits the Qt app after a brief delay.
- **No** — Dismiss (no browser).
- **Open Release Page** — Opens **`release_url`** in the default browser (no extra confirmation dialog on success).

Buttons use **`polish_themed_message_box_buttons`** where applicable (centered row, default/focus on **Yes**, sensible Tab order).

### Job file (handoff to helper)

Written to a temp path; passed as the sole CLI argument to **`update_helper.exe`**. Typical keys:

- **`install_root`** — Install directory (exe root).
- **`wait_pid`** — Parent OS PID; helper waits until shutdown is complete before overwriting files.
- **`shutdown_event`** — Windows named event; the main app signals this in `aboutToQuit` when closing for an update.
- **`shutdown_ready`** — Path to a small ready marker file (under `%APPDATA%\Beni's Bandcamp Player\`) written at the same time.
- **`download_url`** — Same as manifest **`update_package_url`**.
- **`restart_exe`** — Absolute path to **`Beni's Bandcamp Player.exe`**.
- **`release_url`**, **`expected_version`**, optional **`zip_sha256`**.
- **`anchor_x` / `anchor_y`** — Global coordinates of the main window center so the helper UI can open on the correct monitor without a visible jump.

Legacy **`Update Helper.exe`** is still detected if **`update_helper.exe`** is missing, so older folders remain usable until users replace the helper.

---

## Update helper (`update_helper.py` → `update_helper.exe`)

- **Build:** `update_helper.spec` — **one-file** PyInstaller, console hidden, icon **`Logo/update.ico`**.
- **Output name:** **`update_helper.exe`** (alongside **`bandcamp_player_hotkeys.exe`**, etc.).
- **Runtime icon:** Prefers **`Logo/update.ico`**, then **`Logo/icon.ico`**, then legacy root **`update.ico` / `icon.ico`**.
- **Window title:** “Beni's Bandcamp Player Updater”.
- **UI:** Tkinter progress + status; the window appears **as soon as the helper starts**. While the main player is shutting down, status shows **“Waiting for Beni's Bandcamp Player to finish closing…”** with an indeterminate progress pulse. The helper continues when the player **signals shutdown** (named event + ready file), or when the waited PID is gone and is no longer the player executable (guards Windows PID reuse). **Download and install** run only after that handoff. Completion dialog asks whether to restart the player (custom dialog shares icon/placement behavior).
- **Logging:** Append-only **`Logs/update_helper_log.txt`** under **`install_root`** (the **`Logs`** folder is created if needed).

Build pipeline integration:

- **`Build_Pyinstaller_EXE.bat`** builds the main one-folder app, then **`update_helper.spec`** with **`--distpath`** pointing at **`dist\Beni's Bandcamp Player`** so the helper lands next to the main exe without a stray duplicate under **`dist\`** only.
- **`copy_app_to_dist.py`** copies app payload; if **`update_helper.exe`** was built only under **`dist\`**, it copies into the app folder.

---

## Icons and assets under `Logo/`

ICO files live under **`Logo/`** (not the repo root) for a cleaner tree:

| File | Role |
|------|------|
| **`Logo/icon.ico`** | Main window icon, launcher exe metadata, Qt WebEngine branding helper default. |
| **`Logo/update.ico`** | **`update_helper.exe`** embedded + runtime window icon. |
| **`Logo/icon-hotkeys.ico`** | Fallback source when **`Logo/hotkeys.ico`** is absent after copy. |
| **`Logo/hotkeys.ico`** | Tray icon for **`bandcamp_player_hotkeys.ahk`** (path: **`A_ScriptDir "\Logo\hotkeys.ico"`**). |

**`modules/player_window.py`** loads **`Logo/icon.ico`** first, then falls back to root **`icon.ico`** for older layouts.

---

## Other launcher notes

- **`launcher.py`** still sets environment variables (e.g. **`BANDCAMP_PLAYER_LAUNCHER`**, app root) and runs **`bandcamp_pl_gui.py`** in-process for the one-folder bundle.
- The removed background thread previously showed a Tk **“Launcher Update Available”** dialog comparing **`launcher.py` `__version__`** to the manifest — that duplicated and confused the GUI flow; removal centralized checks in **`PlayerWindow`**.

---

## Release checklist (maintainer)

1. Bump **`__version__`** in **`bandcamp_pl_gui.py`** when the shipped GUI changes.
2. Update **`launcher_manifest.json`** on **`main`**: **`version`**, **`release_url`**, and optional **`notes`**.
3. For delta updates: build ZIP with correct relative paths; upload to the GitHub release; set **`update_package_url`** to the **direct** asset URL; set **`update_package_sha256`** (recommended).
4. Rebuild **`Beni's Bandcamp Player`** and **`update_helper.exe`**; run **`copy_app_to_dist.py`** (or full **`Build_Pyinstaller_EXE.bat`**).
5. Publish the full portable folder or instruct users to replace files per your distribution model.

---

## Developer / pre-release testing

Use a second manifest so public users keep reading **`launcher_manifest.json`** while you exercise the in-app updater.

1. Upload a test delta ZIP to a clearly tagged or draft release (prefer a separate `-dev` asset, not the public zip if you want isolation).
2. Push **`launcher_manifest_dev.json`** on **`main`** with that URL, optional SHA-256, and a **`version`** newer than the test install’s **`__version__`**.
3. On a **dedicated test install** (not your daily folder), set **`"use_dev_update_manifest": true`** in that install’s **`settings.json`** (there is no Settings UI for this).
4. Run **Check for Updates** (or rely on auto-check). The dialog title shows **Update Available (Dev Channel)**; accepting Yes still launches **`update_helper.exe`** with the URL from the dev manifest.
5. Leave public **`launcher_manifest.json`** unchanged until you are ready to ship.

Default is off; only installs that flip the setting fetch the dev channel.

---

## Dependencies

- **`requests`** — Required for update checks in the main app (already part of the bundled environment).

---

## Related files (quick reference)

| Area | Files |
|------|--------|
| GUI check & dialogs | `modules/player_window.py`, `modules/dialog_theme.py` |
| Helper | `update_helper.py`, `update_helper.spec`, `update_helper_version_info.txt` |
| Manifest | `launcher_manifest.json` (public), `launcher_manifest_dev.json` (dev channel; settings-gated) |
| Build | `Build_Pyinstaller_EXE.bat`, `launcher.spec`, `copy_app_to_dist.py` |
| Hotkeys tray | `bandcamp_player_hotkeys.ahk` |
| WebEngine icon branding | `tools/brand_qtwebengine_process.py` |

For historical packaging notes, see **`docs/- Archive -/BUILD-AND-RELEASE.md`** (may predate this update system).
