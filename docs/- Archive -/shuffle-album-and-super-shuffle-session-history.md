# Shuffle Albums & Super Shuffle: playlist album navigation session

This document describes how **Next album** and **Previous album** behave when shuffle is set to **Shuffle Albums** (mode 2) or **Super Shuffle** (mode 3). It does **not** cover **Shuffle Tracks** (mode 1), which only affects track order within the current album.

## User-visible behavior

For both **Shuffle Albums** and **Super Shuffle**:

| Control | Behavior |
|--------|----------|
| **Next album** | Chooses a **random** album from the playlist, excluding the album you are on now. If you had used **Previous album** and are not at the “tip” of your session, forward navigation **drops** any “future” branch (browser-style) and then picks a **new** random next album. |
| **Previous album** | Steps **backward along albums you have already visited** in this session (including the album you started from when the session was seeded). It does **not** pick another random album. At the **root** of that history, **Previous album** does nothing (returns `False` from the navigation helper). |

Tracks **within** an album still follow each mode’s normal rules (e.g. in-order for Shuffle Albums; Super Shuffle’s random track / anti-repeat logic elsewhere in the app).

## What counts as a “session”

- A **path** of album URLs (`_album_shuffle_path`) and a **cursor** (`_album_shuffle_cursor`) on `PlaylistSidebar` record where you are in that path.
- Entering **Shuffle Albums** or **Super Shuffle** (via the shuffle toggle, including from a saved setting on startup) **initializes** the session from the **current playlist row** if possible, otherwise from the **main window web view URL**.
- **Leaving** either mode (shuffle off, Shuffle Tracks, or the other shuffle mode) **clears** that session state.

Switching **between** mode 2 and mode 3 clears and re-seeds the session, so you do not carry one mode’s path into the other.

## Jumps and continuity

If the loaded album **no longer matches** the URL stored at the current cursor (for example after **double-clicking** a different playlist row, or any load that desyncs selection from the path), the implementation **resets** the path to `[current album URL]`. From there, **Next album** again extends the path with random picks, and **Previous album** only goes back as far as that new root.

If a URL in the history **no longer exists** in the playlist (row removed), navigation clears the session and fails that **Previous** safely.

## Implementation map

| Area | Role |
|------|------|
| `modules/playlist.py` | `_album_shuffle_path`, `_album_shuffle_cursor`; `_init_album_shuffle_mode_session`, `_clear_album_shuffle_mode_session`, `_album_shuffle_sync_session_to_current`, `_album_shuffle_item_for_url`; `load_next_album` / `load_previous_album` branches for `shuffle_mode in (2, 3)`. |
| `modules/player_window.py` | After `toggle_shuffle`, and when the main `playlist_sidebar` is first wired to saved `shuffle_mode`, calls `_init_album_shuffle_mode_session` for modes 2 or 3 and `_clear_album_shuffle_mode_session` otherwise. |

Album next/previous from the player UI routes through `playlist_sidebar.load_next_album` / `load_previous_album`, so there is a **single** session stack for the main playlist.

## Related features

- **Super Shuffle** still uses separate logic (e.g. `_super_shuffle_history` on the playlist / player) for **random album+track** when playback advances automatically; this document is only about **explicit playlist album next/previous** in modes 2 and 3.
- **Continuous playback** and end-of-album behavior may still choose albums by other rules; this path is specific to the **playlist album navigation** actions.

## See also

- `README.md` — short overview of all shuffle/repeat modes.
- `docs/continuous-playback-last-track-debug.md` — mentions Super Shuffle in the context of end-of-track / album heuristics.
