"""IV overlay session helpers: menu_open tracking, keepalive, and popup z-order (no canvas click shield)."""

from __future__ import annotations

import logging
from typing import Callable, Optional

from PySide6.QtCore import QPoint, QRect, Qt, QTimer
from PySide6.QtGui import QCursor
from PySide6.QtWidgets import QApplication, QDialog

logger = logging.getLogger("bandcamp.iv_canvas")


def iv_subprocess_offload_active(dialog) -> bool:
    """True when the subprocess canvas owns the cover (not merely pending connect)."""
    return bool(getattr(dialog, "_iv_canvas_offload_active", False))


def iv_image_viewer_open(parent_win) -> bool:
    """True when the image viewer dialog is open."""
    if not parent_win or not getattr(parent_win, "_image_viewer_modal_open", False):
        return False
    dlg = getattr(parent_win, "_image_viewer_dialog", None)
    if dlg is None:
        return False
    try:
        return bool(dlg.isVisible())
    except RuntimeError:
        return False


def iv_overlay_interaction_active(parent_win, dialog: Optional[QDialog] = None) -> bool:
    """True while any IV popup/menu should keep chrome stacked above the canvas."""
    if not iv_image_viewer_open(parent_win):
        return False
    ctrls = getattr(parent_win, "_image_viewer_controls", None) or {}
    return bool(ctrls.get("menu_open") or ctrls.get("modal_controls_menu_open"))


def _iv_menu_popup_rects(parent_win) -> list:
    rects = []
    if not parent_win:
        return rects
    ctrls = getattr(parent_win, "_image_viewer_controls", None) or {}
    for key in ("viz_menu_dialog", "particle_menu_dialog", "performance_menu_dialog"):
        menu = ctrls.get(key)
        if menu is None:
            continue
        try:
            if menu.isVisible():
                rects.append(QRect(menu.mapToGlobal(QPoint(0, 0)), menu.size()))
        except RuntimeError:
            pass
    for attr in ("_album_menu_dialog", "_track_menu_dialog"):
        menu = getattr(parent_win, attr, None)
        if menu is None:
            continue
        try:
            if menu.isVisible():
                rects.append(QRect(menu.mapToGlobal(QPoint(0, 0)), menu.size()))
        except RuntimeError:
            pass
    return rects


def iv_menu_blocks_chrome_hover(
    parent_win,
    dialog: Optional[QDialog] = None,
    g=None,
) -> bool:
    """True while IV menus/popups are open — suppress chrome/playlist manual hover."""
    if not iv_image_viewer_open(parent_win):
        return False
    if iv_overlay_interaction_active(parent_win, dialog):
        return True
    try:
        if QApplication.activePopupWidget() is not None:
            return True
    except Exception:
        pass
    try:
        modal = QApplication.activeModalWidget()
        dlg = dialog if dialog is not None else getattr(parent_win, "_image_viewer_dialog", None)
        if modal is not None and modal is not dlg:
            return True
    except Exception:
        pass
    if g is None:
        try:
            g = QCursor.pos()
        except Exception:
            return False
    for rect in _iv_menu_popup_rects(parent_win):
        try:
            if rect.contains(g):
                return True
        except Exception:
            pass
    return False


def iv_raise_overlay_popups(parent_win, dialog: Optional[QDialog] = None) -> None:
    """Single z-order pass: popup menus above chrome (skip chrome raise while menus are open)."""
    if not iv_image_viewer_open(parent_win):
        return
    dlg = dialog if dialog is not None else getattr(parent_win, "_image_viewer_dialog", None)
    menu_open = iv_overlay_interaction_active(parent_win, dlg)
    if not menu_open and dlg is not None and hasattr(parent_win, "_raise_iv_canvas_chrome_stack_once"):
        try:
            parent_win._raise_iv_canvas_chrome_stack_once(dlg)
        except Exception:
            pass
    raise_iv_open_popup_menus(parent_win, dlg)


def iv_overlay_session_begin(
    parent_win,
    *,
    keepalive: bool = True,
    show_chrome: bool = True,
    context: str = "",
) -> bool:
    """Mark IV menu_open, notify subprocess, and optional playlist/player keepalive."""
    if not iv_image_viewer_open(parent_win):
        return False
    ctrls = getattr(parent_win, "_image_viewer_controls", None)
    if not ctrls:
        return False
    was_cross = bool(getattr(parent_win, "_iv_cross_menu_switch_active", False))
    ctrls["menu_open"] = True
    host = getattr(parent_win, "_iv_canvas_host", None)
    if host is not None:
        try:
            host._canvas_interact_during_menu_blocked_mono = 0.0
            host._iv_menu_session_ended_mono = 0.0
        except Exception:
            pass
    dlg = getattr(parent_win, "_image_viewer_dialog", None)
    if dlg is not None:
        try:
            dlg._iv_await_canvas_interact_for_arm = False
            dlg._iv_prefer_native_hover_heal = False
        except Exception:
            pass
    if host is not None:
        try:
            host.push_iv_menu_state(True)
        except Exception:
            pass
    try:
        parent_win._iv_cross_menu_switch_active = False
    except Exception:
        pass
    try:
        from modules.player_widgets import _iv_schedule_menu_keepalive

        # After a cross-menu switch, force-show chrome (menu A close may have armed hide).
        # Do NOT Win32-restack here: try_stack with allow_topmost=False while menu_open
        # can demote chrome under the canvas HWND (hides chrome on every menu open).
        if was_cross:
            _iv_schedule_menu_keepalive(parent_win, cancel=True, show=True)
        elif keepalive:
            _iv_schedule_menu_keepalive(parent_win, cancel=True, show=show_chrome)
        elif show_chrome:
            _iv_schedule_menu_keepalive(parent_win, cancel=True, show=True)
    except Exception:
        pass
    QTimer.singleShot(0, lambda: iv_raise_overlay_popups(parent_win))
    return True


def iv_raise_volume_popup(parent_win, dialog: Optional[QDialog] = None) -> None:
    """Raise IV volume popup above chrome and the canvas subprocess (Win32 z-order when offloaded)."""
    if not iv_image_viewer_open(parent_win):
        return
    if not hasattr(parent_win, "is_volume_popup_open") or not parent_win.is_volume_popup_open():
        return
    if hasattr(parent_win, "_volume_popup_iv_hosted") and parent_win._volume_popup_iv_hosted():
        if hasattr(parent_win, "_raise_iv_hosted_volume_popup"):
            parent_win._raise_iv_hosted_volume_popup()
        return
    vp = getattr(parent_win, "volume_popup", None)
    dlg = dialog if dialog is not None else getattr(parent_win, "_image_viewer_dialog", None)
    if vp is None:
        return
    try:
        vp.raise_()
    except RuntimeError:
        pass

    import sys

    if sys.platform != "win32":
        return

    try:
        vol_hwnd = int(vp.winId())
    except Exception:
        vol_hwnd = 0
    if vol_hwnd <= 0:
        return

    chrome_hwnd = 0
    if dlg is not None:
        try:
            chrome_hwnd = int(dlg.winId())
        except Exception:
            pass

    canvas_hwnd = 0
    offload_active = bool(dlg is not None and getattr(dlg, "_iv_canvas_offload_active", False))
    host = getattr(parent_win, "_iv_canvas_host", None)
    if host is not None:
        canvas_hwnd = int(getattr(host, "_canvas_hwnd", 0) or 0)

    stacked_canvas = False
    stacked_chrome = False
    topmost_applied = False
    above_canvas = False
    try:
        from modules.iv_canvas_win32 import bring_window_topmost, is_window_above, stack_window_above

        if offload_active:
            topmost_applied = bool(bring_window_topmost(vol_hwnd, activate=False))
        if offload_active and canvas_hwnd > 0:
            stacked_canvas = bool(stack_window_above(vol_hwnd, canvas_hwnd))
            above_canvas = bool(is_window_above(vol_hwnd, canvas_hwnd))
        if chrome_hwnd > 0:
            stacked_chrome = bool(stack_window_above(vol_hwnd, chrome_hwnd))
    except Exception:
        pass

    try:
        from modules.iv_canvas_geometry_debug import log_iv_volume_popup

        g = vp.mapToGlobal(QPoint(0, 0))
        log_iv_volume_popup(
            "raise",
            vol_hwnd=vol_hwnd,
            chrome_hwnd=chrome_hwnd,
            canvas_hwnd=canvas_hwnd,
            offload=offload_active,
            stacked_canvas=stacked_canvas,
            stacked_chrome=stacked_chrome,
            topmost_applied=topmost_applied,
            above_canvas=above_canvas,
            pos=(g.x(), g.y()),
            size=(vp.width(), vp.height()),
            opacity=vp.windowOpacity(),
            visible=vp.isVisible(),
        )
    except Exception:
        pass


# Back-compat alias (older call sites).
iv_raise_volume_tooltip_only = iv_raise_volume_popup


def iv_maybe_exec_menu(
    parent_win,
    menu,
    global_pos,
    *,
    keepalive: bool = True,
    show_chrome: bool = False,
    context: str = "",
) -> None:
    """Exec QMenu with IV overlay treatment when the image viewer is open."""
    if parent_win and iv_image_viewer_open(parent_win):
        iv_exec_overlay_menu(
            parent_win,
            menu,
            global_pos,
            keepalive=keepalive,
            show_chrome=show_chrome,
            context=context,
        )
    else:
        menu.exec(global_pos)


def iv_maybe_exec_playlist_menu(
    sidebar,
    menu,
    global_pos,
    *,
    keepalive: bool = True,
    show_chrome: bool = False,
    context: str = "",
) -> None:
    """Exec playlist QMenu with IV overlay treatment for the image-viewer playlist sidebar."""
    pw = None
    if sidebar is not None and hasattr(sidebar, "_get_parent_window_for_playlist"):
        pw = sidebar._get_parent_window_for_playlist()
    if pw is None:
        menu.exec(global_pos)
        return
    iv_sidebar = getattr(pw, "image_viewer_playlist_sidebar", None)
    if iv_sidebar is not sidebar:
        menu.exec(global_pos)
        return
    if not iv_image_viewer_open(pw):
        menu.exec(global_pos)
        return
    iv_exec_overlay_menu(
        pw,
        menu,
        global_pos,
        keepalive=keepalive,
        show_chrome=show_chrome,
        context=context,
    )


def iv_overlay_session_end(parent_win) -> None:
    """Drop IV menu flags, notify canvas subprocess, restack chrome, refresh hover/autohide.

    Light chrome restore runs on every menu close. Silent-click / native-heal is NOT
    armed here — that path is only for canvas dismiss via iv_note_canvas_click_dismisses_iv_menu.
    Arming heal on every close (relay was blocked) caused button flash and flaky reopen
    when closing menus from chrome.

    Destructive canvas/chrome teardown is deferred one tick so Qt mouse-replay (and
    cursor hit-test arming below) can queue a cross-menu open before menu:close snap.
    """
    if not parent_win or not getattr(parent_win, "_image_viewer_controls", None):
        return
    ctrls = parent_win._image_viewer_controls
    # Arm cross-open before clearing session flags / burying chrome. Popup close
    # runs before the chrome button filter sees the press.
    try:
        from modules.player_widgets import iv_arm_pending_menu_open_at_cursor

        iv_arm_pending_menu_open_at_cursor(parent_win)
    except Exception:
        pass
    pending_cross = False
    try:
        from modules.player_widgets import _iv_resolve_pending_menu_host

        ph = _iv_resolve_pending_menu_host(parent_win)
        pending_cross = bool(
            ph is not None and callable(getattr(ph, "_iv_pending_menu_open_fn", None))
        )
    except Exception:
        pending_cross = False
    ctrls["menu_open"] = False
    ctrls["modal_controls_menu_open"] = False
    if pending_cross:
        # Keep relay blocked through the switch; cancel dismiss heal arm.
        # Do not Win32-restack here — menu/cross blocks topmost so force-stack demotes chrome.
        try:
            parent_win._iv_cross_menu_switch_active = True
        except Exception:
            pass
        host = getattr(parent_win, "_iv_canvas_host", None)
        if host is not None:
            try:
                host._iv_menu_session_ended_mono = 0.0
                host._canvas_interact_during_menu_blocked_mono = 0.0
            except Exception:
                pass
        try:
            dlg = getattr(parent_win, "_image_viewer_dialog", None)
            if dlg is not None:
                dlg._iv_await_canvas_interact_for_arm = False
                dlg._iv_prefer_native_hover_heal = False
        except Exception:
            pass
        try:
            from modules.player_widgets import iv_flush_pending_menu_open

            QTimer.singleShot(0, lambda pw=parent_win: iv_flush_pending_menu_open(pw))
        except Exception:
            pass
        return

    # Normal close: defer bury so a late-armed pending (mouse replay) can still win.
    QTimer.singleShot(
        0, lambda pw=parent_win: _iv_overlay_session_end_finish(pw)
    )


def _iv_overlay_session_end_finish(parent_win) -> None:
    """Complete menu-close chrome/canvas teardown after the cross-open arming window."""
    if not parent_win or not getattr(parent_win, "_image_viewer_controls", None):
        return
    ctrls = parent_win._image_viewer_controls
    pending_fn = False
    cross_active = False
    overlay_active = False
    try:
        from modules.player_widgets import _iv_resolve_pending_menu_host

        ph = _iv_resolve_pending_menu_host(parent_win)
        pending_fn = bool(
            ph is not None and callable(getattr(ph, "_iv_pending_menu_open_fn", None))
        )
        cross_active = bool(
            ph is not None and getattr(ph, "_iv_cross_menu_switch_active", False)
        )
    except Exception:
        pending_fn = False
        cross_active = False
    try:
        if iv_overlay_interaction_active(parent_win):
            overlay_active = True
    except Exception:
        overlay_active = False
    if pending_fn or cross_active or overlay_active:
        host = getattr(parent_win, "_iv_canvas_host", None)
        if host is not None:
            try:
                host._iv_menu_session_ended_mono = 0.0
                host._canvas_interact_during_menu_blocked_mono = 0.0
            except Exception:
                pass
        if pending_fn:
            try:
                from modules.player_widgets import iv_flush_pending_menu_open

                iv_flush_pending_menu_open(parent_win)
            except Exception:
                pass
        return

    try:
        from modules.player_widgets import mark_iv_post_menu_hover_fixup_pending

        mark_iv_post_menu_hover_fixup_pending(parent_win)
    except Exception:
        pass
    host = getattr(parent_win, "_iv_canvas_host", None)
    dlg = getattr(parent_win, "_image_viewer_dialog", None)
    if host is not None:
        try:
            import time

            # Stamp session end whenever a menu was open (relay blocked). Qt often closes
            # Popup menus on canvas HWND click before canvas_interact is processed; the
            # late interact uses this stamp (session_age) to arm silent-click heal.
            # Do NOT arm prefer_heal/await here — that caused chrome-button close flash.
            # Only iv_note_canvas_click_dismisses_iv_menu (or late interact via session_age)
            # should arm heal.
            canvas_noted = float(
                getattr(host, "_canvas_interact_during_menu_blocked_mono", 0.0) or 0.0
            ) > 0.0
            if canvas_noted or getattr(host, "_canvas_pointer_relay_blocked", False):
                host._iv_menu_session_ended_mono = time.monotonic()
        except Exception:
            pass
        try:
            host.push_iv_menu_state(False)
        except Exception:
            pass
    try:
        from modules.player_widgets import _iv_reset_autohide_hover_after_menu, _iv_schedule_post_menu_hide

        _iv_reset_autohide_hover_after_menu(parent_win)
        _iv_schedule_post_menu_hide(parent_win)
    except Exception:
        pass
    try:
        ensure = ctrls.get("_ensure_modal_chrome_stack")
        if callable(ensure):
            ensure()
    except Exception:
        pass
    try:
        from modules.player_widgets import (
            _iv_deferred_manual_hover_sync,
            restore_iv_chrome_input_after_menu,
        )

        restore_iv_chrome_input_after_menu(parent_win, reason="overlay_session_end")
        QTimer.singleShot(
            0,
            lambda pw=parent_win: restore_iv_chrome_input_after_menu(
                pw, reason="overlay_session_end:deferred"
            ),
        )
        dlg = getattr(parent_win, "_image_viewer_dialog", None)
        for delay_ms in (16, 50, 100, 200, 400):
            QTimer.singleShot(
                delay_ms,
                lambda pw=parent_win, d=dlg: _iv_deferred_manual_hover_sync(pw, d),
            )
        # Heal retries only if canvas dismiss already armed prefer/await flags.
        # Chrome-button closes must not silent-click.
        try:
            want_heal = bool(
                dlg is not None
                and (
                    getattr(dlg, "_iv_prefer_native_hover_heal", False)
                    or getattr(dlg, "_iv_await_canvas_interact_for_arm", False)
                )
            )
            if want_heal:
                from modules.player_widgets import _iv_try_arm_manual_hover_after_canvas_menu_dismiss

                for delay_ms in (0, 16, 50, 120):
                    QTimer.singleShot(
                        delay_ms,
                        lambda pw=parent_win, d=dlg, ms=delay_ms: _iv_try_arm_manual_hover_after_canvas_menu_dismiss(
                            pw, dialog=d, reason=f"overlay_session_end:retry{ms}ms"
                        ),
                    )
        except Exception:
            pass
        try:
            from modules.player_widgets import iv_flush_pending_menu_open

            QTimer.singleShot(0, lambda pw=parent_win: iv_flush_pending_menu_open(pw))
        except Exception:
            pass
    except Exception:
        pass


def iv_exec_overlay_menu(
    parent_win,
    menu,
    global_pos,
    *,
    keepalive: bool = True,
    show_chrome: bool = False,
    context: str = "",
):
    """Exec a QMenu with IV chrome-on-top treatment."""
    began = iv_overlay_session_begin(
        parent_win,
        keepalive=keepalive,
        show_chrome=show_chrome,
        context=context or "exec_overlay_menu",
    )
    if began:
        iv_raise_overlay_popups(parent_win)
    try:
        menu.exec(global_pos)
    finally:
        if began:
            iv_overlay_session_end(parent_win)


def iv_exec_overlay_fn(
    parent_win,
    fn: Callable[[], None],
    *,
    keepalive: bool = True,
    show_chrome: bool = False,
    context: str = "",
) -> None:
    """Run a blocking popup callback with IV chrome-on-top treatment."""
    began = iv_overlay_session_begin(
        parent_win,
        keepalive=keepalive,
        show_chrome=show_chrome,
        context=context or "exec_overlay_fn",
    )
    if began:
        iv_raise_overlay_popups(parent_win)
    try:
        fn()
    finally:
        if began:
            iv_overlay_session_end(parent_win)


def iv_exec_overlay_dialog(
    parent_win,
    dialog,
    *,
    keepalive: bool = True,
    show_chrome: bool = False,
    context: str = "",
):
    """Exec a QDialog popup with IV overlay treatment."""
    began = iv_overlay_session_begin(
        parent_win,
        keepalive=keepalive,
        show_chrome=show_chrome,
        context=context or "exec_overlay_dialog",
    )
    if began:
        iv_raise_overlay_popups(parent_win)
    try:
        dialog.exec()
    finally:
        if began:
            iv_overlay_session_end(parent_win)


def raise_iv_open_popup_menus(parent_win, dialog: Optional[QDialog] = None) -> None:
    """Qt z-order only — keep IV popup menus above chrome while they stay open."""
    if not parent_win:
        return
    if not iv_overlay_interaction_active(parent_win, dialog):
        return
    ctrls = getattr(parent_win, "_image_viewer_controls", None) or {}
    for key in ("viz_menu_dialog", "particle_menu_dialog", "performance_menu_dialog"):
        menu = ctrls.get(key)
        if menu is None:
            continue
        try:
            if menu.isVisible():
                menu.raise_()
        except RuntimeError:
            pass
    for attr in ("_album_menu_dialog", "_track_menu_dialog"):
        menu = getattr(parent_win, attr, None)
        if menu is None:
            continue
        try:
            if menu.isVisible():
                menu.raise_()
        except RuntimeError:
            pass
    try:
        popup = QApplication.activePopupWidget()
        if popup is not None:
            popup.raise_()
    except Exception:
        pass
    vp = getattr(parent_win, "volume_popup", None)
    if vp is not None:
        try:
            if vp.isVisible():
                iv_raise_volume_popup(parent_win, dialog)
        except RuntimeError:
            pass


def refresh_iv_chrome_hover_after_menu(dialog: QDialog, parent_win) -> None:
    """Restore Qt hover/enter after an IV menu closes under the cursor."""
    if getattr(dialog, "_iv_refresh_hover_active", False):
        return
    dialog._iv_refresh_hover_active = True
    try:
        _refresh_iv_chrome_hover_after_menu_impl(dialog, parent_win)
    finally:
        dialog._iv_refresh_hover_active = False


def _refresh_iv_chrome_hover_after_menu_impl(dialog: QDialog, parent_win) -> None:
    try:
        from modules.player_widgets import restore_iv_chrome_input_after_menu

        restore_iv_chrome_input_after_menu(parent_win, dialog, reason="hover_refresh")
    except Exception:
        pass
    filt = getattr(dialog, "_iv_player_autohide_move_filter", None)
    if filt is not None and hasattr(filt, "reset_hover_tracking"):
        try:
            filt.reset_hover_tracking(reseed_from_cursor=True)
        except TypeError:
            try:
                filt.reset_hover_tracking()
            except Exception:
                pass
        except Exception:
            pass
    if filt is not None and hasattr(filt, "handle_global_pointer"):
        try:
            filt.handle_global_pointer(QCursor.pos())
        except Exception:
            pass
