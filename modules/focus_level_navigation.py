"""Vertical focus levels for the main player: Up/Down jump between chrome rows; Left/Right move within a level.

Active for PlayerWindow in regular, mini, and micro modes (not nano — separate handler). Disabled inside lists,
text fields, web view, and when a modal dialog is open. QSlider keeps Left/Right for seeking; Up/Down still
change level. Micro mode uses ``micro_player_widget`` for transport rows; in-app tracklist level is skipped when hidden.

When the volume tooltip popup is visible, Up/Down adjust volume (before focus-level handling).

Mini + player autohide: Down from floating chrome reveals the hidden bar; Up is left to focus-level navigation (title bar) (see ``try_consume_mini_autohide_arrow_reveal_player``).

Nano player: Up/Down jump between the top chrome row and the progress/track row; closest horizontal match
keeps alignment (e.g. album menu ↔ track menu). See ``try_consume_nano_row_arrow_keys``.

Image viewer (Qt dialog): Up/Down between modal strip, player top row, album/track menus, transport, progress,
and playlist chrome when open. See ``try_consume_image_viewer_focus_level_arrow_keys``."""

from __future__ import annotations

from collections.abc import Callable

from PySide6.QtCore import QEvent, Qt
from PySide6.QtGui import QKeyEvent
from PySide6.QtWidgets import (
    QApplication,
    QAbstractItemView,
    QAbstractSpinBox,
    QComboBox,
    QLineEdit,
    QPlainTextEdit,
    QSlider,
    QTextEdit,
    QWidget,
)


def _is_main_player_window(win: QWidget | None) -> bool:
    if win is None:
        return False
    return hasattr(win, "regular_player_widget") and hasattr(win, "mini_mode_state")


def _is_nano_player_window(win: QWidget | None) -> bool:
    if win is None:
        return False
    return callable(getattr(win, "_nano_focus_row_lists", None))


def _is_web_engine_view(w: QWidget) -> bool:
    try:
        from PySide6.QtWebEngineWidgets import QWebEngineView

        return isinstance(w, QWebEngineView)
    except Exception:
        return False


def _blocks_vertical_level_navigation(w: QWidget) -> bool:
    if _is_web_engine_view(w):
        return True
    if isinstance(w, (QLineEdit, QTextEdit, QPlainTextEdit, QAbstractSpinBox)):
        return True
    if isinstance(w, QComboBox):
        return True
    if isinstance(w, QAbstractItemView):
        return True
    return False


def _is_usable_focus_target(w: QWidget | None) -> bool:
    if w is None:
        return False
    try:
        if not w.isVisible() or not w.isEnabled():
            return False
    except RuntimeError:
        return False
    return w.focusPolicy() != Qt.FocusPolicy.NoFocus


def _first_focusable(level: list) -> QWidget | None:
    for w in level:
        if _is_usable_focus_target(w):
            return w
    return None


def _last_focusable(level: list) -> QWidget | None:
    for w in reversed(level):
        if _is_usable_focus_target(w):
            return w
    return None


def _next_in_level_ring(
    level: list,
    idx: int,
    direction: int,
    is_target_ok: Callable[[QWidget | None], bool] | None = None,
) -> QWidget | None:
    ok = is_target_ok or _is_usable_focus_target
    n = len(level)
    if n <= 1:
        return None
    for step in range(1, n + 1):
        j = (idx + direction * step) % n
        if ok(level[j]):
            return level[j]
    return None


def _player_surface_for_focus_levels(win):
    """Regular/mini: ``regular_player_widget``. Micro: ``micro_player_widget`` when visible."""
    mode = getattr(win, "mini_mode_state", 0)
    if mode == 2:
        mpw = getattr(win, "micro_player_widget", None)
        if mpw is not None:
            try:
                if mpw.isVisible():
                    return mpw
            except RuntimeError:
                pass
    return getattr(win, "regular_player_widget", None)


def _build_focus_levels(win) -> list[list[QWidget]]:
    """Build ordered levels matching the user's chrome / player / sidebar mental model."""
    rpw = getattr(win, "regular_player_widget", None)
    surf = _player_surface_for_focus_levels(win)
    if surf is None:
        return []

    levels: list[list[QWidget]] = []

    row1: list[QWidget] = []
    if getattr(win, "frameless_mode", False) and getattr(win, "title_bar", None):
        for name in (
            "always_on_top_btn",
            "_title_bar_nano_btn",
            "mini_mode_btn",
            "_title_bar_image_viewer_btn",
            "_title_bar_close_btn",
        ):
            w = getattr(win, name, None)
            if w is not None:
                row1.append(w)
    if row1:
        levels.append(row1)

    row2: list[QWidget] = []
    cv = getattr(win, "cover_image_source_btn", None)
    if cv is not None:
        try:
            if cv.isVisible():
                row2.append(cv)
        except RuntimeError:
            pass
    cog = getattr(win, "autohide_trigger_btn", None)
    if cog is not None:
        row2.append(cog)
    if getattr(win, "mini_mode_state", 0) == 1 and rpw is not None:
        ah_nav = getattr(rpw, "autohide_toggle_btn", None)
        if ah_nav is not None:
            try:
                if ah_nav.isVisible():
                    row2.append(ah_nav)
            except RuntimeError:
                pass
    if row2:
        levels.append(row2)

    amb = getattr(surf, "album_menu_btn", None)
    if amb is not None:
        levels.append([amb])
    tmb = getattr(surf, "track_menu_btn", None)
    if tmb is not None:
        levels.append([tmb])

    transport: list[QWidget] = []
    for name in (
        "prev_album_btn",
        "prev_track_btn",
        "play_pause_btn",
        "next_track_btn",
        "next_album_btn",
        "player_playlist_btn",
        "shuffle_btn",
        "repeat_btn",
        "volume_btn",
        "account_btn",
    ):
        w = getattr(surf, name, None)
        if w is not None:
            transport.append(w)
    if transport:
        levels.append(transport)

    seek_row: list[QWidget] = []
    pb = getattr(surf, "progress_bar", None)
    if pb is not None:
        seek_row.append(pb)
    if getattr(win, "mini_mode_state", 0) != 1 and rpw is not None:
        ah = getattr(rpw, "autohide_toggle_btn", None)
        if ah is not None:
            try:
                if ah.isVisible():
                    seek_row.append(ah)
            except RuntimeError:
                pass
    if seek_row:
        levels.append(seek_row)

    if rpw is not None:
        tl = getattr(rpw, "tracklist_widget", None)
        if tl is not None:
            try:
                if tl.isVisible():
                    levels.append([tl])
            except RuntimeError:
                pass

    ps = getattr(win, "playlist_sidebar", None)
    row_pl: list[QWidget] = []
    if ps is not None:
        try:
            if ps.isVisible():
                for w in (
                    getattr(ps, "albums_tab_btn", None),
                    getattr(ps, "tracks_tab_btn", None),
                    getattr(ps, "playlist_menu_btn", None),
                    getattr(ps, "add_btn", None),
                    getattr(ps, "minimize_btn", None),
                    getattr(ps, "detach_btn", None),
                    getattr(ps, "close_btn", None),
                ):
                    if w is not None:
                        row_pl.append(w)
        except RuntimeError:
            pass
    if row_pl:
        levels.append(row_pl)

    return levels


def _find_level_and_index(fw: QWidget, levels: list[list[QWidget]]):
    for li, level in enumerate(levels):
        for wi, w in enumerate(level):
            if w is None:
                continue
            try:
                if fw is w or w.isAncestorOf(fw):
                    return li, wi
            except RuntimeError:
                continue
    return None, None


def _image_viewer_parent_player_window(widget: QWidget | None):
    """``PlayerWindow`` that owns the visible image viewer dialog containing ``widget``, or None."""
    if widget is None or not isinstance(widget, QWidget):
        return None
    dlg = widget.window()
    if dlg is None:
        return None
    pw = getattr(dlg, "_image_viewer_parent_window", None)
    if pw is None:
        return None
    try:
        if getattr(pw, "_image_viewer_dialog", None) is not dlg:
            return None
        if not dlg.isVisible():
            return None
    except RuntimeError:
        return None
    return pw


def _build_image_viewer_focus_levels(pw) -> list[list[QWidget]]:
    """Focus rows for image viewer: modal strip → player top row → album menu → track menu → transport → progress → playlist chrome."""
    dlg = getattr(pw, "_image_viewer_dialog", None)
    ctrls = getattr(pw, "_image_viewer_controls", None)
    if dlg is None or not isinstance(ctrls, dict):
        return []
    try:
        if not dlg.isVisible():
            return []
    except RuntimeError:
        return []

    levels: list[list[QWidget]] = []
    in_fs = False
    try:
        in_fs = bool(dlg.windowState() & Qt.WindowState.WindowFullScreen)
    except RuntimeError:
        pass

    iv_tab_ok = getattr(pw, "_iv_widget_accepts_iv_tab_focus", None)

    def _append_iv_tab_chain(row_out: list, w):
        """Same membership as IV Tab chain: enabled + focus policy; visibility ignored (autohide)."""
        if w is None:
            return
        try:
            if callable(iv_tab_ok) and iv_tab_ok(w):
                row_out.append(w)
            elif not callable(iv_tab_ok) and _is_usable_focus_target(w):
                row_out.append(w)
        except Exception:
            pass

    row_modal: list[QWidget] = []
    if in_fs:
        for key in (
            "modal_autohide_btn",
            "modal_settings_btn",
            "modal_letterbox_btn",
            "modal_fullscreen_btn",
            "modal_close_btn",
        ):
            _append_iv_tab_chain(row_modal, ctrls.get(key))
    else:
        for key in (
            "modal_autohide_btn",
            "modal_settings_btn",
            "modal_fullscreen_btn",
            "modal_close_btn",
        ):
            _append_iv_tab_chain(row_modal, ctrls.get(key))
    if row_modal:
        levels.append(row_modal)

    row_player: list[QWidget] = []
    for key in (
        "player_image_source_btn",
        "player_viz_btn",
        "player_particle_btn",
        "player_fps_btn",
        "player_autohide_btn",
        "player_letterbox_btn",
        "player_fullscreen_btn",
        "player_close_btn",
    ):
        _append_iv_tab_chain(row_player, ctrls.get(key))
    if row_player:
        levels.append(row_player)

    amb = ctrls.get("albumlist_btn")
    row_amb: list[QWidget] = []
    _append_iv_tab_chain(row_amb, amb)
    if row_amb:
        levels.append(row_amb)
    tmb = ctrls.get("tracklist_btn")
    row_tmb: list[QWidget] = []
    _append_iv_tab_chain(row_tmb, tmb)
    if row_tmb:
        levels.append(row_tmb)

    row_transport: list[QWidget] = []
    for key in (
        "prev_album_btn",
        "prev_track_btn",
        "play_pause_btn",
        "next_track_btn",
        "next_album_btn",
        "image_viewer_playlist_btn",
        "shuffle_btn",
        "repeat_btn",
        "volume_btn",
        "account_btn",
        "settings_btn",
    ):
        _append_iv_tab_chain(row_transport, ctrls.get(key))
    if row_transport:
        levels.append(row_transport)

    pb = ctrls.get("progress_bar")
    row_pb: list[QWidget] = []
    _append_iv_tab_chain(row_pb, pb)
    if row_pb:
        levels.append(row_pb)

    pl_btn = ctrls.get("image_viewer_playlist_btn")
    pl_on = bool(pl_btn.isChecked()) if pl_btn is not None else False
    plw = ctrls.get("playlist_widget")
    sb = getattr(pw, "image_viewer_playlist_sidebar", None)
    row_pl: list[QWidget] = []
    if pl_on and plw is not None and sb is not None:
        for w in (
            getattr(sb, "albums_tab_btn", None),
            getattr(sb, "tracks_tab_btn", None),
            getattr(sb, "playlist_menu_btn", None),
            getattr(sb, "add_btn", None),
            getattr(sb, "minimize_btn", None),
            getattr(sb, "detach_btn", None),
            getattr(sb, "close_btn", None),
        ):
            _append_iv_tab_chain(row_pl, w)
    if row_pl:
        levels.append(row_pl)

    return levels


def try_consume_image_viewer_focus_level_arrow_keys(receiver: QWidget, event: QEvent) -> bool:
    """Image viewer dialog: Up/Down between chrome rows; Left/Right within a row (same model as regular mode)."""
    if event.type() != QEvent.Type.KeyPress:
        return False
    if not isinstance(event, QKeyEvent):
        return False
    key = event.key()
    if key not in (
        Qt.Key.Key_Up,
        Qt.Key.Key_Down,
        Qt.Key.Key_Left,
        Qt.Key.Key_Right,
    ):
        return False
    if event.modifiers() & (
        Qt.KeyboardModifier.ShiftModifier
        | Qt.KeyboardModifier.ControlModifier
        | Qt.KeyboardModifier.AltModifier
        | Qt.KeyboardModifier.MetaModifier
    ):
        return False
    if not isinstance(receiver, QWidget):
        return False
    if QApplication.activeModalWidget() is not None:
        return False

    pw = _image_viewer_parent_player_window(receiver)
    if pw is None:
        return False

    if _blocks_vertical_level_navigation(receiver):
        return False

    if key in (Qt.Key.Key_Left, Qt.Key.Key_Right) and isinstance(receiver, QSlider):
        return False

    levels = _build_image_viewer_focus_levels(pw)
    if not levels:
        return False

    li, wi = _find_level_and_index(receiver, levels)
    if li is None:
        return False

    ctrls = getattr(pw, "_image_viewer_controls", None) or {}
    iv_tab_ok = getattr(pw, "_iv_widget_accepts_iv_tab_focus", None)
    ring_ok: Callable[[QWidget | None], bool] = (
        iv_tab_ok if callable(iv_tab_ok) else _is_usable_focus_target
    )

    def _iv_reveal_for(w: QWidget | None):
        if w is None:
            return
        fn = getattr(pw, "_iv_reveal_widget_region_for_keyboard", None)
        if callable(fn):
            try:
                fn(w, ctrls)
            except Exception:
                pass

    def _first_iv_row_focus(row: list) -> QWidget | None:
        t = _first_focusable(row)
        if t is not None:
            return t
        if not callable(iv_tab_ok):
            return None
        for w in row:
            try:
                if iv_tab_ok(w):
                    return w
            except Exception:
                continue
        return None

    def _last_iv_row_focus(row: list) -> QWidget | None:
        t = _last_focusable(row)
        if t is not None:
            return t
        if not callable(iv_tab_ok):
            return None
        for w in reversed(row):
            try:
                if iv_tab_ok(w):
                    return w
            except Exception:
                continue
        return None

    reason = Qt.FocusReason.TabFocusReason

    if key in (Qt.Key.Key_Left, Qt.Key.Key_Right):
        level = levels[li]
        direction = -1 if key == Qt.Key.Key_Left else 1
        nxt = _next_in_level_ring(level, wi, direction, ring_ok)
        if nxt is None or nxt is receiver:
            return False
        _iv_reveal_for(nxt)
        nxt.setFocus(reason)
        return True

    if key == Qt.Key.Key_Down:
        if li + 1 >= len(levels):
            return False
        row = levels[li + 1]
        if not row:
            return False
        rep = row[0]
        _iv_reveal_for(rep)
        tgt = _first_iv_row_focus(row)
        if tgt is None:
            return False
        _iv_reveal_for(tgt)
        tgt.setFocus(reason)
        return True

    if key == Qt.Key.Key_Up:
        if li - 1 < 0:
            return False
        row = levels[li - 1]
        if not row:
            return False
        rep = row[-1]
        _iv_reveal_for(rep)
        tgt = _last_iv_row_focus(row)
        if tgt is None:
            return False
        _iv_reveal_for(tgt)
        tgt.setFocus(reason)
        return True

    return False


_VOLUME_POPUP_KEY_STEP = 5


def _find_owner_with_visible_volume_popup(start: QWidget) -> QWidget | None:
    """PlayerWindow owns volume_popup; nano / other widgets may reach it via parent_window."""
    stack = [start]
    seen: set[int] = set()
    while stack:
        p = stack.pop()
        if p is None:
            continue
        pid = id(p)
        if pid in seen:
            continue
        seen.add(pid)
        vp = getattr(p, "volume_popup", None)
        if vp is not None:
            try:
                if vp.isVisible():
                    return p
            except RuntimeError:
                pass
        if isinstance(p, QWidget):
            par = p.parentWidget()
            if par is not None:
                stack.append(par)
        linked = getattr(p, "parent_window", None)
        if linked is not None:
            stack.append(linked)
    return None


def try_consume_volume_popup_arrow_keys(receiver: QWidget, event: QEvent) -> bool:
    """While volume popup is open, Up increases and Down decreases volume (main or nano)."""
    if event.type() != QEvent.Type.KeyPress:
        return False
    if not isinstance(event, QKeyEvent):
        return False
    key = event.key()
    if key not in (Qt.Key.Key_Up, Qt.Key.Key_Down):
        return False
    if event.modifiers() & (
        Qt.KeyboardModifier.ShiftModifier
        | Qt.KeyboardModifier.ControlModifier
        | Qt.KeyboardModifier.AltModifier
        | Qt.KeyboardModifier.MetaModifier
    ):
        return False
    if not isinstance(receiver, QWidget):
        return False
    if QApplication.activeModalWidget() is not None:
        return False
    if isinstance(receiver, QAbstractItemView):
        return False

    owner = _find_owner_with_visible_volume_popup(receiver)
    if owner is None:
        return False
    vp = getattr(owner, "volume_popup", None)
    if vp is None:
        return False
    try:
        if not vp.isVisible():
            return False
    except RuntimeError:
        return False

    step = _VOLUME_POPUP_KEY_STEP
    delta = step if key == Qt.Key.Key_Up else -step
    cur = int(getattr(owner, "volume_level", 0) or 0)
    new = max(0, min(100, cur + delta))
    on_vol = getattr(owner, "on_volume_changed", None)
    if not callable(on_vol):
        return False
    on_vol(new)
    vs = getattr(owner, "volume_slider", None)
    if vs is not None:
        try:
            vs.blockSignals(True)
            vs.setValue(new)
        finally:
            vs.blockSignals(False)
    return True


def _nano_widget_center_x_in_window(w: QWidget, win: QWidget) -> int | None:
    try:
        if not w.isVisible():
            return None
        c = w.geometry().center()
        return int(w.mapTo(win, c).x())
    except RuntimeError:
        return None


def _nano_closest_horizontal_focus_target(sender: QWidget, candidates: list, win: QWidget) -> QWidget | None:
    """Pick the enabled visible candidate whose horizontal center is closest to ``sender``'s (tie: more to the left)."""
    usable = [c for c in candidates if _is_usable_focus_target(c)]
    if not usable:
        return None
    sx = _nano_widget_center_x_in_window(sender, win)
    if sx is None:
        return usable[0]
    best: QWidget | None = None
    best_key: tuple | None = None
    for c in usable:
        cx = _nano_widget_center_x_in_window(c, win)
        if cx is None:
            continue
        d = abs(cx - sx)
        key = (d, cx)
        if best is None or key < best_key:
            best = c
            best_key = key
    return best if best is not None else usable[0]


def try_consume_mini_autohide_arrow_reveal_player(receiver: QWidget, event: QEvent) -> bool:
    """Mini + player autohide: Down from floating chrome reveals hidden bar (like Tab into strip).

    Up is not handled here so ``try_consume_focus_level_arrow_keys`` can move to the title bar row
    without forcing the bar visible."""
    if event.type() != QEvent.Type.KeyPress:
        return False
    if not isinstance(event, QKeyEvent):
        return False
    if event.key() != Qt.Key.Key_Down:
        return False
    if event.modifiers() & (
        Qt.KeyboardModifier.ShiftModifier
        | Qt.KeyboardModifier.ControlModifier
        | Qt.KeyboardModifier.AltModifier
        | Qt.KeyboardModifier.MetaModifier
    ):
        return False
    if not isinstance(receiver, QWidget):
        return False
    if QApplication.activeModalWidget() is not None:
        return False
    win = receiver.window()
    if not _is_main_player_window(win):
        return False
    if getattr(win, "mini_mode_state", 0) != 1:
        return False
    chrome = tuple(
        w
        for w in (
            getattr(win, "autohide_trigger_btn", None),
            getattr(win, "cover_image_source_btn", None),
        )
        if w is not None
    )
    if receiver not in chrome:
        return False
    rpw = getattr(win, "regular_player_widget", None)
    if not rpw or not getattr(rpw, "_autohide_enabled", False):
        return False
    ps = getattr(rpw, "player_section", None)
    if ps is None or ps.isVisible():
        return False
    rpw.reveal_player_for_keyboard_tab_from_chrome()
    nxt = rpw.first_mini_player_tab_target_after_cog()
    if nxt is not None:
        nxt.setFocus(Qt.FocusReason.TabFocusReason)
    return True


def try_consume_nano_row_arrow_keys(receiver: QWidget, event: QEvent) -> bool:
    """Nano player: Up/Down move between row 1 (chrome) and row 2 (progress + track); Left/Right unchanged."""
    if event.type() != QEvent.Type.KeyPress:
        return False
    if not isinstance(event, QKeyEvent):
        return False
    key = event.key()
    if key not in (Qt.Key.Key_Up, Qt.Key.Key_Down):
        return False
    if event.modifiers() & (
        Qt.KeyboardModifier.ShiftModifier
        | Qt.KeyboardModifier.ControlModifier
        | Qt.KeyboardModifier.AltModifier
        | Qt.KeyboardModifier.MetaModifier
    ):
        return False
    if not isinstance(receiver, QWidget):
        return False
    if QApplication.activeModalWidget() is not None:
        return False

    win = receiver.window()
    if not _is_nano_player_window(win):
        return False
    if _blocks_vertical_level_navigation(receiver):
        return False

    try:
        row1, row2 = win._nano_focus_row_lists()
    except Exception:
        return False
    if not row1 or not row2:
        return False

    reason = Qt.FocusReason.TabFocusReason
    if key == Qt.Key.Key_Down:
        if receiver not in row1:
            return False
        target = _nano_closest_horizontal_focus_target(receiver, row2, win)
    else:
        if receiver not in row2:
            return False
        target = _nano_closest_horizontal_focus_target(receiver, row1, win)
    if target is None or target is receiver:
        return False
    target.setFocus(reason)
    return True


def try_consume_focus_level_arrow_keys(receiver: QWidget, event: QEvent) -> bool:
    """Return True if Up/Down/Left/Right were handled for focus-level navigation."""
    if event.type() != QEvent.Type.KeyPress:
        return False
    if not isinstance(event, QKeyEvent):
        return False
    key = event.key()
    if key not in (
        Qt.Key.Key_Up,
        Qt.Key.Key_Down,
        Qt.Key.Key_Left,
        Qt.Key.Key_Right,
    ):
        return False
    if event.modifiers() & (
        Qt.KeyboardModifier.ShiftModifier
        | Qt.KeyboardModifier.ControlModifier
        | Qt.KeyboardModifier.AltModifier
        | Qt.KeyboardModifier.MetaModifier
    ):
        return False

    if not isinstance(receiver, QWidget):
        return False

    if QApplication.activeModalWidget() is not None:
        return False

    win = receiver.window()
    if not _is_main_player_window(win):
        return False

    if _blocks_vertical_level_navigation(receiver):
        return False

    if key in (Qt.Key.Key_Left, Qt.Key.Key_Right) and isinstance(receiver, QSlider):
        return False

    levels = _build_focus_levels(win)
    if not levels:
        return False

    li, wi = _find_level_and_index(receiver, levels)
    if li is None:
        return False

    reason = Qt.FocusReason.TabFocusReason

    if key in (Qt.Key.Key_Left, Qt.Key.Key_Right):
        level = levels[li]
        direction = -1 if key == Qt.Key.Key_Left else 1
        nxt = _next_in_level_ring(level, wi, direction)
        if nxt is None:
            return False
        nxt.setFocus(reason)
        return True

    if key == Qt.Key.Key_Down:
        if li + 1 >= len(levels):
            return False
        tgt = _first_focusable(levels[li + 1])
        if tgt is None:
            return False
        tgt.setFocus(reason)
        return True

    if key == Qt.Key.Key_Up:
        if li - 1 < 0:
            return False
        tgt = _last_focusable(levels[li - 1])
        if tgt is None:
            return False
        tgt.setFocus(reason)
        return True

    return False
