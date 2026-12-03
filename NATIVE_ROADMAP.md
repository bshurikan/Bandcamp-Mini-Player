# Native (browser-free) refactor - status & roadmap

Checkpoint: 2026-11-16. Backup at `Backups\2026-11-16 checkpoint (native phase 1 done)\`
(includes a copy of `Beni Native Prototype\` test scripts).

## Done (verified in the dev app)

- **Native playback engine** (`modules/native/`): metadata + stream fetch over HTTP, QMediaPlayer
  playback, no WebEngine at startup (~0.07 s startup, ~3 s to first audio). All modes work.
- **Sign-in**: the browser opens only for the Bandcamp sign-in form (`login_window.py`), and the
  WebEngine profile is created on demand. Everything else (wishlist, follow, mailing list, logout,
  fan state) is plain HTTP in `fan.py`.
- **Instant wishlist/follow**: the UI updates right away, and requests are queued per album. Rapid
  taps collapse to the final value, and a failure re-syncs from the server.
  - Headless test: `Beni Native Prototype\outbox_check.py`.
  - Not yet clicked on the real account.
- **Session file encrypted with Windows DPAPI** (`dpapi.py`): `bandcamp_session.json` is now
  version 2. Old plain files migrate automatically. Note: it can only be decrypted by the same
  Windows user, so after a reinstall or new PC you simply sign in again.
- **Artist bio + supporters** parsed natively from the album page (`page_extras.py`), sharing one
  page download with the fan state.
- **User-facing em dashes** replaced with regular dashes.
- **Packaging**: `launcher.spec` now bundles QtMultimedia (needed for native playback). A test
  PyInstaller build played correctly. QtWebEngine is still bundled for the sign-in window.

## Still to verify (cheap, manual)

- Tap wishlist/follow a few times in the app and confirm the website matches.
- Sign out, then sign in again, to exercise the lazy WebEngine profile path.

## Next up (in order)

1. **Image Viewer visualizer fed by real audio**
   - Today every IV viz mode (spectrum, radial, waveform, VU, progress ring) is procedural (sine
     waves).
   - The native engine already exposes `native_bridge.audio_snapshot(n_freq, n_time)`, which
     returns `{ok, freq[0..1], time[-1..1], rms}` from the real decoded audio.
   - Plan: in the viz tick, use the snapshot when `ok`, else keep the procedural fallback.
   - Two code paths need it:
     - The main-thread closure in `player_widgets.py` (~line 16420-16560, the
       `_viz_procedural_*` calls).
     - `IvClassicVizRuntime` in `iv_classic_viz.py`, used by the offloaded canvas engine
       `iv_canvas_viz_engine.py`. Check how that engine receives `is_playing` and pass the
       snapshot the same way.
   - `audio_loopback.py` (WASAPI capture of all system audio) is unused and can be retired.
2. **Winamp skins (.wsz)**
   - A .wsz is a zip of BMPs (`main.bmp`, `cbuttons.bmp`, `titlebar.bmp`, `text.bmp`,
     `numbers.bmp`, `posbar.bmp`, `volume.bmp`, `pledit.txt`, `viscolor.txt`).
   - Start with a skinned "Winamp mode" main window (275x116) driven by the native bridge.
3. **Drop QtWebEngine from the bundle** (biggest size win)
   - Only possible if sign-in no longer needs a browser.
   - Option: keep WebEngine as an optional download used only for sign-in.
4. **Qt Quick UI** - kept in the back pocket for later.

## Design refresh (2026-11-16, Widgets only - no Qt Quick)

Backups: `Backups\2026-11-16 pre-design-refresh (full)\` (before) and
`Backups\2026-11-16 design-refresh done\` (after). Every change reads the active palette, so it follows album themes.

- **Play button**: `AnimatedPlayButton` (`widgets.py`) paints a filled accent disc with a tinted glyph
  centered on its ink bounds (`_glyph_ink_box`). Set `hero_style = False` to revert to the flat look.
- **Buttons**: `soft_button_states_qss()` in `utils.py` gives soft hover/checked fills instead of 1px outlines.
  Used for transport buttons (regular/mini/micro/nano), title bars, the top bar, and playlist header + tabs.
- **List rows**: `paint_soft_row_fill()` in `widgets.py`. Now playing = accent tint + left bar; hover = faint tint.
  Used by `TracklistDelegate`, `PlaylistItemDelegate`, `NanoMenuDelegate`.
- **Spacing**: transport rows use an even `setSpacing(3)` (regular + nano).
- **Album line** uses `text_secondary`. **Menus**: rounded item highlights (`themes.menu_stylesheet`).
- **Scrollbars**: slim 4px pill handles that widen on hover (all copies).
- **Progress bar**: flat QSS handle hidden; `_PlaybackProgressSlider` draws a round knob on hover/drag.
- Deferred: blurred backdrop for regular mode, cover crossfade, bigger/bold titles.

## Decisions

- Packaging stays **PyInstaller + .py-file updates** (no Nuitka).
- Never toggle follow/wishlist or log out on the real account during automated testing without
  asking first.

## Dev notes

- Compile check: `py -3.11 -m py_compile <files>`.
- Restart the running app:
  - Quit: `py -3.11 "..\Beni Native Prototype\ipc.py" quit_for_replace`.
  - Relaunch: `$env:DEBUG='1'; Start-Process py -ArgumentList '-3.11','bandcamp_pl_gui.py'`.
- Back up files before editing (no git). Backups live in `Backups\<date> <topic>\`.
