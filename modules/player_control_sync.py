"""Shared UI updates for playback controls (shuffle, repeat, play/pause) across player surfaces."""

from PySide6.QtGui import QIcon
from PySide6.QtWidgets import QApplication

from modules.icons import get_icon, get_shuffle_albums_icon, get_shuffle_tracks_albums_icon, HAS_QT_AWESOME

# Shuffle mode 2 (albums): single source for tooltips (sidebar, main window, nano, detached bar)
SHUFFLE_ALBUMS_TOOLTIP = (
    "Shuffle: Albums (randomizes Albums in queue)."
)


def shuffle_tooltip(shuffle_mode: int, repeat_mode: int = 0) -> str:
    if shuffle_mode == 0:
        return "Shuffle: Off"
    if shuffle_mode == 1:
        if repeat_mode == 1:
            return "Shuffle: Tracks (overridden by Repeat Track)"
        return "Shuffle: Tracks (shuffle tracks in Album)"
    if shuffle_mode == 2:
        if repeat_mode == 1:
            return "Shuffle: Albums (overridden by Repeat Track)"
        if repeat_mode == 2:
            return "Shuffle: Albums (overridden by Repeat Album)"
        if repeat_mode == 3:
            return "Shuffle: Albums (random albums in queue, looped by Repeat All)"
        return SHUFFLE_ALBUMS_TOOLTIP
    # Shuffle Tracks + Albums (3)
    if shuffle_mode == 3:
        if repeat_mode == 1:
            return "Shuffle: Tracks + Albums (overridden by Repeat Track)"
        if repeat_mode == 2:
            return "Shuffle: Tracks + Albums \u2192 Shuffle Tracks (Repeat Album keeps playback on current album)"
        if repeat_mode == 3:
            return "Shuffle: Tracks + Albums (random album + shuffled tracks, queue looped by Repeat All)"
        return "Shuffle: Tracks + Albums (random album, shuffled tracks)"
    # Super Shuffle (4)
    if repeat_mode == 1:
        return "Super Shuffle (overridden by Repeat Track)"
    if repeat_mode == 2:
        return "Super Shuffle \u2192 Shuffle Tracks (Repeat Album keeps playback on current album)"
    if repeat_mode == 3:
        return "Super Shuffle (random Album + Track, queue looped by Repeat All)"
    return "Super Shuffle (random Album + Track)"


def repeat_tooltip(repeat_mode: int) -> str:
    if repeat_mode == 0:
        return "Repeat: Off"
    if repeat_mode == 1:
        return "Repeat: Track (loop current track)"
    if repeat_mode == 2:
        return "Repeat: Album (loop current album)"
    return "Repeat: All (loop entire queue)"


def apply_shuffle_button_state(
    shuffle_btn,
    shuffle_mode: int,
    accent: str,
    inactive: str,
    *,
    repeat_mode: int = 0,
    force_qicon_refresh: bool = False,
) -> None:
    """Update a shuffle toggle button: checked state, tooltip, icon. Uses blockSignals internally."""
    if not shuffle_btn:
        return
    shuffle_btn.blockSignals(True)
    try:
        shuffle_btn.setChecked(shuffle_mode > 0)
        shuffle_btn.setToolTip(shuffle_tooltip(shuffle_mode, repeat_mode))
        if not HAS_QT_AWESOME:
            return
        icon_color = inactive if shuffle_mode == 0 else accent
        if shuffle_mode == 0:
            icon = get_icon("random", color=icon_color)
        elif shuffle_mode == 1:
            icon = get_icon("random", color=icon_color)
        elif shuffle_mode == 2:
            icon = get_shuffle_albums_icon(icon_color)
        elif shuffle_mode == 3:
            icon = get_shuffle_tracks_albums_icon(icon_color) or get_icon("random", color=icon_color)
        else:
            icon = get_icon("ei.asl", color=icon_color)
        if not icon:
            return
        if force_qicon_refresh:
            shuffle_btn.setIcon(QIcon())
            QApplication.processEvents()
        shuffle_btn.setIcon(icon)
        if force_qicon_refresh:
            shuffle_btn.update()
            shuffle_btn.repaint()
            if shuffle_btn.parent():
                shuffle_btn.parent().update()
            QApplication.processEvents()
    finally:
        shuffle_btn.blockSignals(False)


def apply_repeat_button_state(
    repeat_btn,
    repeat_mode: int,
    accent: str,
    inactive: str,
    *,
    force_qicon_refresh: bool = False,
) -> None:
    """Update a repeat toggle button: checked state, tooltip, repeat icon."""
    if not repeat_btn:
        return
    repeat_btn.blockSignals(True)
    try:
        repeat_btn.setChecked(repeat_mode > 0)
        repeat_btn.setToolTip(repeat_tooltip(repeat_mode))
        if not HAS_QT_AWESOME:
            return
        icon_color = inactive if repeat_mode == 0 else accent
        if repeat_mode == 2:
            icon = get_icon("fa5s.compact-disc", color=icon_color)
        else:
            icon = get_icon("ei.repeat", color=icon_color)
        if not icon:
            return
        if force_qicon_refresh:
            repeat_btn.setIcon(QIcon())
            QApplication.processEvents()
        repeat_btn.setIcon(icon)
        if force_qicon_refresh:
            repeat_btn.update()
            repeat_btn.repaint()
            if repeat_btn.parent():
                repeat_btn.parent().update()
            QApplication.processEvents()
    finally:
        repeat_btn.blockSignals(False)


def set_play_pause_button_playing_state(btn, is_playing: bool, icon_color: str) -> None:
    """Set play (paused) or pause (playing) icon/text on a play/pause control."""
    if not btn:
        return
    try:
        if is_playing:
            if HAS_QT_AWESOME:
                icon = get_icon("pause", color=icon_color)
                if icon:
                    btn.setIcon(icon)
                else:
                    btn.setText("⏸")
            else:
                btn.setText("⏸")
        else:
            if HAS_QT_AWESOME:
                icon = get_icon("play", color=icon_color)
                if icon:
                    btn.setIcon(icon)
                else:
                    btn.setText("▶")
            else:
                btn.setText("▶")
    except RuntimeError:
        pass
