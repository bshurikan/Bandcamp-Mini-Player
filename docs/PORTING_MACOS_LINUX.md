# macOS / Linux Porting Notes

**Status:** Not planned for the near term. Beni's Bandcamp Player is developed and tested on **Windows 10/11 only**.

This document captures what a future port would involve, why Windows remains the primary target for a solo freeware project, and sensible paths if we revisit cross-platform support later.

Related docs:

- [SYSTEM_REQUIREMENTS.md](SYSTEM_REQUIREMENTS.md) — current official platform support
- [PYSIDE6_MIGRATION.md](PYSIDE6_MIGRATION.md) — Qt stack (cross-platform underneath)
- [INNO_SETUP_INSTALLER.md](INNO_SETUP_INSTALLER.md) — Windows packaging pipeline
- [UPDATE-SYSTEM.md](UPDATE-SYSTEM.md) — Windows frozen-update flow

---

## Executive summary

| Question | Answer |
|----------|--------|
| Is the app fundamentally Windows-only? | **No** — core UI and Bandcamp embedding use **PySide6 + Qt WebEngine**, which are cross-platform. |
| Why ship Windows only? | **Integration, packaging, and testing** — global hotkeys, media keys, installers, updates, and years of Windows-specific polish. |
| Easiest second platform? | **macOS** (more homogeneous desktop than Linux). |
| Lowest-effort option today? | Honest messaging + optional **run-from-source** for advanced users, no official support. |
| Full official macOS + Linux releases? | **High effort** for one developer; ongoing support cost scales with each OS. |

---

## What is already portable

The core architecture does not depend on Windows:

- **PySide6** — window management, widgets, signals, styling
- **Qt WebEngine** — embedded Chromium loading Bandcamp pages (playback, login, wishlist, etc.)
- **Python dependencies** — `numpy`, `scipy`, `requests`, `qtawesome` (see `requirements.txt`)
- **Application logic** — playlists, themes, player modes, image viewer, settings, most dialogs

Some code already branches for non-Windows behavior:

| Area | Location | Notes |
|------|----------|-------|
| Single-instance lock directory | `player_window.py` — `_single_instance_lock_dir()` | Uses `APPDATA` on Windows, `~` elsewhere |
| Process alive check | `player_window.py` — `_is_process_running()` | `OpenProcess` on Windows; `os.kill(pid, 0)` elsewhere |
| Login / captcha UA hints | `login_captcha_hardening.py` | `win32` / `darwin` branches |
| Platform guards | Many modules | `if sys.platform == "win32"` — features skip cleanly when not Windows |

The README “Technology & Approach” section correctly describes PySide6 and QtAwesome as cross-platform; the gap is **platform integration and release engineering**, not the GUI framework.

---

## Windows-specific surface area

### Tier 1 — Must replace or defer for a real port

| Feature | Module(s) | Port strategy |
|---------|-----------|---------------|
| **Global hotkeys** | `global_hotkeys_launcher.py`, `bandcamp_player_hotkeys.ahk` / `.exe` | Windows-only (AutoHotkey + helper). macOS: Carbon/Cocoa APIs or a small helper; Linux: X11/Wayland varies — often **ship without global hotkeys** in v1. |
| **Media keys (next/prev)** | `media_keys.py` | `WM_APPCOMMAND` via `user32`. Use platform media-key APIs or Qt multimedia hooks; or defer. |
| **Real audio loopback (viz)** | `audio_loopback.py` | WASAPI via `pyaudiowpatch` — **Windows only**. IV viz already has simulated/software paths; loopback can stay Windows-only. |
| **Installer** | `installer/BeniBandcampPlayer.iss`, Inno Setup | macOS: `.app` + DMG; Linux: AppImage / Flatpak / source-only. |
| **In-app updates** | `update_helper.py`, `update_handoff.py`, `UPDATE-SYSTEM.md` | Entire frozen-update path is Windows-oriented (helper exe, Win32 events). Other platforms: manual download or platform store later. |
| **PyInstaller release build** | `launcher.spec`, `Build_Pyinstaller_EXE.bat` | **Must build on each target OS** — Qt WebEngine bundles are not practical to cross-compile from Windows. |

### Tier 2 — Polish that can be skipped initially

| Feature | Module(s) | Notes |
|---------|-----------|-------|
| Frameless IV corners (DWM) | `player_widgets.py` — `_iv_sync_windows_frameless_dialog_corners()` | Cosmetic; no-op on other platforms. |
| Taskbar minimize for frameless dialogs | `player_widgets.py` — `_windows_frameless_enable_taskbar_minimize()` | Windows 11 quirk; skip elsewhere. |
| Win10/11 layout & icon profiles | `player_widgets.py`, `nano_player.py` | Button metrics, emoji vs ASCII fallback icons. Add `darwin` / `linux` profiles when needed. |
| DPI / GUI handle diagnostics | `player_window.py` | Dev tooling; guard with `win32`. |
| Dialog HWND focus tricks | `dialog_theme.py` | Windows-only native handles. |

### Tier 3 — Works but needs per-platform QA

| Feature | Risk |
|---------|------|
| **Qt WebEngine** | Linux: codec packages, sandbox flags, GPU process crashes. macOS: usually smoother. |
| **OpenGL / IV shaders** | `theme_opengl.py`, IV shader presets — driver and compositor differences (especially Linux Wayland). |
| **System tray** | `QSystemTrayIcon` — behavior differs; some Linux DEs lack tray. |
| **Nano snap-to-edge** | `nano_player.py` — needs screen/work-area APIs per platform. |
| **Frameless / always-on-top windows** | Different WM behavior on macOS and Linux. |
| **Cookies / login / fan account** | Usually fine via WebEngine; test Bandcamp login flows on each OS. |
| **Notifications** | Track-change toasts — platform notification APIs vary. |

---

## Suggested porting phases (if revisited)

### Phase 0 — No port (current)

- Official support: **Windows 10/11 only**
- README / issues: clear “not supported on macOS/Linux”
- Optional: short “advanced users may try from source” note with **no support commitment**

### Phase 1 — Source-only experiment

**Goal:** App launches and plays music on macOS or Linux from a git checkout.

1. Install Python 3.11+ and `pip install -r requirements.txt` on target machine.
2. Run `bandcamp_pl_gui.py` (or project entry point).
3. Guard or stub Windows-only startup paths (hotkeys helper, media keys listener).
4. Fix crash-on-launch issues only; accept missing features.
5. Document known gaps in this file.

**Effort (rough):** days to 1–2 weeks per platform, depending on WebEngine/system libs.

### Phase 2 — macOS beta

**Goal:** A distributable `.app` with core player features; no parity promise.

1. Complete Phase 1 on real Mac hardware (Apple Silicon + one Intel if possible).
2. PyInstaller (or `pyside6-deploy`) macOS bundle.
3. Code signing + notarization for reasonable install experience (~Apple Developer Program).
4. Explicit beta scope: e.g. no global hotkeys, no in-app updater, IV shaders “best effort”.
5. Release as **unsupported beta** on GitHub Releases.

**Effort (rough):** several weeks initial + ongoing macOS-only bugfix time.

### Phase 3 — Linux (optional, lower priority)

**Goal:** AppImage or Flatpak, or documented source-only.

1. WebEngine dependencies on target distros (often `libnss3`, `libxcb`, etc.).
2. Test GNOME + KDE; note Wayland vs X11 in README.
3. Expect higher support burden per user than macOS.

**Effort (rough):** longer than macOS for equivalent quality; consider community maintainer for packaging.

### Phase 4 — Feature parity (ambitious)

Global hotkeys, media keys, nano snap, IV performance parity, installers, updates — only if there is hardware, time, and demand to justify it.

---

## Release engineering checklist (future)

When building official non-Windows releases:

- [ ] CI or manual build **on each target OS** (no cross-compile for WebEngine)
- [ ] Pin PySide6 version to match Windows (`requirements.txt`)
- [ ] Bundle `THIRD_PARTY_NOTICES.txt` / LGPL compliance per platform
- [ ] Platform-appropriate signing (macOS notarization; Linux less critical)
- [ ] Separate update story (no `update_helper.exe` on Mac/Linux)
- [ ] Smoke test: login, play album, playlist, shuffle, themes, mini/micro/nano, IV open/close
- [ ] Regression pass after any `sys.platform == "win32"` change in shared code

---

## Files to audit first in a port

High-signal `sys.platform` / Windows API usage:

| File | Purpose |
|------|---------|
| `modules/player_window.py` | Single instance, DPI, hotkeys sync, many Win32 paths |
| `modules/player_widgets.py` | DWM, IV chrome, Win11 UI tweaks |
| `modules/media_keys.py` | Media key interception |
| `modules/global_hotkeys_launcher.py` | AutoHotkey helper |
| `modules/update_handoff.py` | Win32 events for updater |
| `modules/audio_loopback.py` | WASAPI loopback |
| `modules/dialog_theme.py` | HWND focus |
| `modules/nano_player.py` | Nano mode platform tweaks |
| `modules/login_captcha_hardening.py` | UA / platform strings |

Search command for future audits:

```bash
rg "sys\.platform|windll|ctypes\.|win32|darwin" modules --glob "*.py"
```

---

## Is it worth it? (solo freeware perspective)

### Reasons to stay Windows-first

- **Support load** — each OS multiplies “won’t start” and “IV stutters” reports without paid QA.
- **Depth of polish** — years of Windows edge cases (frameless, nano, hotkeys, updater) do not port for free.
- **No revenue model** — Ko-fi does not fund a part-time cross-platform maintainer.
- **Opportunity cost** — Windows feature work and stability benefit 100% of current users.

### Reasons a limited port might make sense later

- **User demand** — sustained interest (not just two GitHub comments) for macOS.
- **Hardware access** — borrow or buy a Mac for real testing.
- **Narrow scope** — “macOS beta, local hotkeys only, manual updates” is achievable; “full parity” is not.
- **Community help** — a contributor owning Linux AppImage/Flatpak reduces owner burden.

### Recommended public messaging (template)

> Thanks for the interest! Beni's Bandcamp Player is developed and tested on **Windows 10/11** only. The app uses Qt/Python, which are cross-platform, but features like global hotkeys, media keys, the Windows installer, and in-app updates are Windows-specific. I don't have macOS or Linux environments to test in, so official ports aren't planned for the near term. Advanced users may experiment with running from source at their own risk — those setups are unsupported. If that changes, **macOS would likely come before Linux**. See [docs/PORTING_MACOS_LINUX.md](PORTING_MACOS_LINUX.md) for technical notes.

---

## Decision log

| Date | Decision |
|------|----------|
| 2026-06 | Document created after release feedback asking for macOS/Linux. **No port started.** Windows remains sole officially supported platform. Revisit when there is Mac hardware, time, and clear demand — start with Phase 1 (source) or Phase 2 (macOS beta), not full Linux parity. |

---

## Open questions (for future revisit)

1. Does the app already launch on macOS from source with only hotkeys/media keys disabled? (Needs verification on real hardware.)
2. Which IV shader tier is acceptable to disable on problematic Linux GPUs?
3. Would a **macOS-only** beta satisfy most non-Windows requests?
4. Is a community-maintained Linux package (unsupported) enough without owner involvement?

Update this section as experiments are run.
