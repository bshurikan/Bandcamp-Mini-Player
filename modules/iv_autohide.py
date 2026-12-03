"""IV player + playlist unified autohide — single chrome stack, one fade, one state machine.

Modal autohide remains separate in player_widgets.
"""
from __future__ import annotations

import logging
import time
from typing import Callable, Optional

from PySide6.QtCore import (
    QEasingCurve,
    QPoint,
    QPointF,
    QPropertyAnimation,
    QRect,
    QTimer,
    Qt,
    QObject,
)
from PySide6.QtGui import QCursor, QEnterEvent
from PySide6.QtWidgets import QApplication, QGraphicsOpacityEffect, QWidget

logger = logging.getLogger("bandcamp.iv_autohide")

IV_AUTOHIDE_FADE_MS = 160
_FADE_MS = IV_AUTOHIDE_FADE_MS
_HIDE_DELAY_MS = 300
_PLAYLIST_GAP_PX = 10
_PLAYLIST_HEIGHT_PX = 300
_OPACITY_VISIBLE_THRESHOLD = 0.05


def iv_autohide_hide_blocked(parent_win, dialog=None, *, chrome_owner=None) -> bool:
    """True when IV unified player+playlist autohide must not hide chrome."""
    if parent_win is None:
        return True
    try:
        dlg = dialog if dialog is not None else getattr(parent_win, "_image_viewer_dialog", None)
        if dlg is None or not dlg.isVisible():
            return True
    except RuntimeError:
        return True
    # Taskbar / WindowActivate restore: keep chrome up while the cursor is still on the taskbar.
    try:
        until = float(getattr(dlg, "_iv_taskbar_activate_grace_until", 0.0) or 0.0)
        if until and time.monotonic() < until:
            return True
    except Exception:
        pass
    try:
        if hasattr(parent_win, "is_volume_popup_open") and parent_win.is_volume_popup_open():
            return True
        if (
            hasattr(parent_win, "is_playlist_search_filter_shell_open")
            and parent_win.is_playlist_search_filter_shell_open()
        ):
            return True
    except Exception:
        pass
    ctrls = getattr(parent_win, "_image_viewer_controls", None) or {}
    if ctrls.get("menu_open", False) or ctrls.get("modal_controls_menu_open", False):
        return True
    try:
        from modules.iv_canvas_menu_shield import iv_overlay_interaction_active

        if iv_overlay_interaction_active(parent_win, dialog):
            return True
    except Exception:
        pass
    for owner in (chrome_owner, parent_win, getattr(parent_win, "player_widget", None)):
        if owner is None:
            continue
        for attr in ("_album_menu_dialog", "_track_menu_dialog"):
            menu_dlg = getattr(owner, attr, None)
            if menu_dlg is not None:
                try:
                    if menu_dlg.isVisible():
                        return True
                except RuntimeError:
                    pass
    return False


class IVPlayerPlaylistAutohideController(QObject):
    """Show/hide player bar + optional playlist panel as one chrome unit."""

    def __init__(
        self,
        dialog,
        parent_win,
        chrome_stack: QWidget,
        controls_widget: QWidget,
        player_hotspot: QWidget,
        *,
        chrome_owner=None,
        stack_width: int,
        url_load_blocking: Optional[Callable[[], bool]] = None,
        menu_active: Optional[Callable[[], bool]] = None,
        restack_chrome: Optional[Callable[[], None]] = None,
        maybe_activate_hover: Optional[Callable[[], None]] = None,
        on_progress_sync: Optional[Callable[[], None]] = None,
        hotspot_geometry_fn: Optional[Callable] = None,
        always_reserve_playlist_slot: bool = True,
    ):
        super().__init__(chrome_stack)
        self._dialog = dialog
        self._pw = parent_win
        self._stack = chrome_stack
        self._controls = controls_widget
        self._player_hotspot = player_hotspot
        self._chrome_owner = chrome_owner
        self._stack_width = stack_width
        self._always_reserve_playlist_slot = bool(always_reserve_playlist_slot)
        self._url_load_blocking = url_load_blocking or (lambda: False)
        self._menu_active = menu_active or (lambda: False)
        self._restack_chrome = restack_chrome
        self._maybe_activate_hover = maybe_activate_hover
        self._on_progress_sync = on_progress_sync
        self._hotspot_geometry_fn = hotspot_geometry_fn

        self._playlist_widget: Optional[QWidget] = None
        self._playlist_hotspot: Optional[QWidget] = None
        self._playlist_toggle_btn = None
        self._playlist_sidebar = None

        self._enabled = False
        self._fade_ms = _FADE_MS
        self._hide_delay_ms = _HIDE_DELAY_MS

        self._opacity_effect = QGraphicsOpacityEffect(chrome_stack)
        chrome_stack.setGraphicsEffect(self._opacity_effect)
        self._opacity_effect.setOpacity(1.0)
        self._fade = QPropertyAnimation(self._opacity_effect, b"opacity")
        self._fade.setDuration(self._fade_ms)
        self._fade.stateChanged.connect(self._on_fade_state)
        self._fade.finished.connect(self._on_fade_finished)

        self._hide_timer = QTimer(self)
        self._hide_timer.setSingleShot(True)
        self._hide_timer.timeout.connect(self._hide_timer_fired)

        chrome_stack.setMouseTracking(True)
        dialog._iv_timers.append(self._hide_timer)
        self._wire_stack_passthrough()

    @staticmethod
    def _event_local_point(event) -> QPoint:
        if hasattr(event, "position"):
            try:
                return event.position().toPoint()
            except Exception:
                pass
        return event.pos()

    def _wire_stack_passthrough(self) -> None:
        """When the playlist panel is closed, pass mouse hits in the reserved slot to the canvas."""
        stack = self._stack
        ah = self

        def _wrap(method_name: str, original):
            def handler(event):
                if ah._stack_local_passes_through(ah._event_local_point(event)):
                    event.ignore()
                    return
                if original is not None:
                    original(event)
                else:
                    getattr(QWidget, method_name)(stack, event)

            return handler

        for name in (
            "mousePressEvent",
            "mouseReleaseEvent",
            "mouseMoveEvent",
        ):
            orig = getattr(stack, name, None)
            setattr(stack, name, _wrap(name, orig))

    # ------------------------------------------------------------------ register
    def register_playlist(
        self,
        playlist_widget: QWidget,
        playlist_hotspot: QWidget,
        playlist_toggle_btn,
        *,
        sidebar=None,
    ) -> None:
        self._playlist_widget = playlist_widget
        self._playlist_hotspot = playlist_hotspot
        self._playlist_toggle_btn = playlist_toggle_btn
        self._playlist_sidebar = sidebar
        try:
            playlist_widget.setParent(self._stack)
        except RuntimeError:
            pass
        self._layout_stack_children()
        self.sync_hotspots()

    def set_enabled(self, enabled: bool) -> None:
        self._enabled = bool(enabled)
        self.sync_hotspots()
        if not self._enabled:
            self.cancel_hide()
            self.show(instant=True)
            try:
                self._player_hotspot.hide()
                self._player_hotspot.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
            except RuntimeError:
                pass
        elif not self.effectively_visible():
            self._sync_player_hotspot()

    def is_enabled(self) -> bool:
        return self._enabled

    def playlist_panel_open(self) -> bool:
        btn = self._playlist_toggle_btn
        if btn is None:
            return False
        try:
            return bool(btn.isChecked())
        except RuntimeError:
            return False

    # ------------------------------------------------------------------ geometry
    def _controls_height(self) -> int:
        try:
            return max(1, self._controls.sizeHint().height())
        except RuntimeError:
            return 1

    def _stack_reserved_height(self) -> int:
        """Layout height: always reserve the playlist slot so the player bar never shifts vertically."""
        h = self._controls_height()
        if self._always_reserve_playlist_slot or self._playlist_widget is not None:
            h += _PLAYLIST_GAP_PX + _PLAYLIST_HEIGHT_PX
        return h

    def _stack_content_height(self) -> int:
        return self._stack_reserved_height()

    def _stack_local_passes_through(self, local: QPoint) -> bool:
        """True for the reserved playlist band when the panel is toggled off (canvas receives the hit)."""
        if self.playlist_panel_open():
            return False
        if not (self._always_reserve_playlist_slot or self._playlist_widget is not None):
            return False
        return local.y() > self._controls_height()

    def stack_accepts_global(self, g: QPoint) -> bool:
        try:
            if not self._stack.isVisible():
                return False
            local = self._stack.mapFromGlobal(g)
            if not self._stack.rect().contains(local):
                return False
            return not self._stack_local_passes_through(local)
        except RuntimeError:
            return False

    def layout_on_dialog(self, x: int, y: int) -> None:
        """Position the chrome stack on the IV dialog and lay out children."""
        try:
            if not self._stack.parent():
                return
            stack_h = self._stack_reserved_height()
            self._stack.setGeometry(x, y, self._stack_width, stack_h)
            self._layout_stack_children()
            self._position_player_hotspot()
            self._position_playlist_hotspot()
        except RuntimeError:
            pass

    def _ensure_stack_children_visible(self) -> None:
        """Stack opacity drives autohide; children stay shown while the stack is in use."""
        try:
            dlg = getattr(self._stack, "_iv_dialog_ref", None)
            if dlg is None:
                dlg = getattr(self._controls, "_iv_dialog_ref", None)
            if getattr(dlg, "_iv_grip_resize_chrome_hidden", False):
                return
            self._controls.show()
            pl = self._playlist_widget
            if pl is not None and self.playlist_panel_open():
                pl.show()
        except RuntimeError:
            pass

    def _layout_stack_children(self) -> None:
        try:
            cw = self._controls
            ch = self._controls_height()
            cw.setGeometry(0, 0, self._stack_width, ch)
            pl = self._playlist_widget
            if pl is None:
                self._ensure_stack_children_visible()
                return
            if self.playlist_panel_open():
                pl.setGeometry(0, ch + _PLAYLIST_GAP_PX, self._stack_width, _PLAYLIST_HEIGHT_PX)
                pl.show()
            else:
                pl.hide()
            self._ensure_stack_children_visible()
        except RuntimeError:
            pass

    def _hotspot_source_rect(self) -> QRect:
        """Dialog coords for the unified autohide hotspot (player + playlist when open)."""
        off = self._stack.pos()
        if self.playlist_panel_open() and self._playlist_widget is not None:
            return QRect(off.x(), off.y(), self._stack_width, self._stack_reserved_height())
        ch = self._controls_height()
        return QRect(off.x(), off.y(), self._stack_width, ch)

    def _hotspot_scale(self) -> float:
        settings = getattr(self._pw, "settings", None) or {} if self._pw else {}
        key = str(settings.get("image_viewer_autohide_sensitivity", "full")).strip().lower()
        return {"full": 1.0, "half": 0.5, "quarter": 0.25}.get(key, 1.0)

    def _position_player_hotspot(self) -> None:
        hs = self._player_hotspot
        if hs is None or not hs.parent():
            return
        try:
            src = self._hotspot_source_rect()
            min_w = 60 if self.playlist_panel_open() else 24
            if self._hotspot_geometry_fn is not None:
                x, y, w, h = self._hotspot_geometry_fn(src, self._hotspot_scale(), min_width=min_w)
            else:
                w = max(min_w, int(round(src.width() * self._hotspot_scale())))
                x = src.x() + (src.width() - w) // 2
                y, h = src.y(), src.height()
            hs.setGeometry(x, y, w, h)
        except RuntimeError:
            pass

    def _position_playlist_hotspot(self) -> None:
        """Legacy second hotspot — unified hotspot covers player+playlist; keep hidden."""
        pl_hs = self._playlist_hotspot
        if pl_hs is None:
            return
        try:
            pl_hs.hide()
            pl_hs.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        except RuntimeError:
            pass

    def sync_hotspots(self) -> None:
        self._sync_player_hotspot()
        self._sync_playlist_hotspot()

    def _sync_player_hotspot(self) -> None:
        hs = self._player_hotspot
        if hs is None:
            return
        try:
            if not self._enabled:
                hs.hide()
                hs.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
                return
            if self.effectively_visible():
                hs.hide()
                hs.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
            else:
                self._position_player_hotspot()
                hs.show()
                hs.raise_()
                hs.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, False)
        except RuntimeError:
            pass

    def _sync_playlist_hotspot(self) -> None:
        self._position_playlist_hotspot()

    # ------------------------------------------------------------------ visibility
    def effectively_visible(self) -> bool:
        try:
            return bool(
                self._stack.isVisible()
                and float(self._opacity_effect.opacity()) > _OPACITY_VISIBLE_THRESHOLD
            )
        except RuntimeError:
            return False

    def playlist_effectively_visible(self) -> bool:
        if not self.playlist_panel_open():
            return False
        return self.effectively_visible()

    def _use_fade_anim(self) -> bool:
        try:
            active = bool(self._dialog.isActiveWindow())
        except RuntimeError:
            active = True
        settings = getattr(self._pw, "settings", None) or {} if self._pw else {}
        if active:
            return bool(settings.get("image_viewer_autohide_fade_when_focused", False))
        return bool(settings.get("image_viewer_autohide_fade_when_unfocused", False))

    def _settle_opacity_effect(self) -> None:
        try:
            if self._opacity_effect.opacity() >= 0.999:
                self._opacity_effect.setEnabled(False)
        except Exception:
            pass

    def _set_opacity_instant(self, value: float) -> None:
        try:
            self._fade.stop()
        except Exception:
            pass
        try:
            self._opacity_effect.setOpacity(float(value))
        except Exception:
            pass

    def _start_fade_to(self, end: float) -> bool:
        """Tween stack opacity; return False if already at target (caller snaps)."""
        try:
            start = float(self._opacity_effect.opacity())
        except Exception:
            start = 1.0 if end >= 0.5 else 0.0
        end = float(end)
        if abs(start - end) < 0.01:
            return False
        try:
            self._fade.stop()
        except Exception:
            pass
        try:
            self._opacity_effect.setEnabled(True)
        except Exception:
            pass
        curve = QEasingCurve.Type.OutCubic if end > start else QEasingCurve.Type.InCubic
        try:
            self._fade.setEasingCurve(curve)
            self._fade.setStartValue(start)
            self._fade.setEndValue(end)
            self._fade.start()
        except RuntimeError:
            return False
        return True

    def cancel_hide(self) -> None:
        try:
            self._hide_timer.stop()
        except Exception:
            pass
        try:
            self._fade.stop()
        except Exception:
            pass

    def schedule_hide(self, delay_ms: Optional[int] = None) -> None:
        if not self._enabled:
            return
        self.cancel_hide()
        d = self._hide_delay_ms if delay_ms is None else int(delay_ms)
        if d <= 0:
            if self.cursor_over_combined():
                QTimer.singleShot(0, self._refresh_after_spurious_leave)
                return
            self.hide()
            return
        self._hide_timer.start(d)

    def show(self, *, instant: bool = False) -> None:
        if not self._enabled:
            return
        try:
            if self._pw and getattr(self._pw, "is_loading", False) and self._url_load_blocking():
                self._stack.lower()
                return
        except Exception:
            pass
        self.cancel_hide()
        try:
            self._opacity_effect.setEnabled(True)
            self._stack.show()
            self._stack.raise_()
            self._stack.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, False)
            self._controls.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, False)
            self._layout_stack_children()
            self._ensure_stack_children_visible()
        except RuntimeError:
            return
        menu_on = self._menu_active()
        if instant or menu_on or not self._use_fade_anim():
            self._set_opacity_instant(1.0)
            self._settle_opacity_effect()
        elif not self._start_fade_to(1.0):
            self._set_opacity_instant(1.0)
            self._settle_opacity_effect()
        if self._on_progress_sync:
            try:
                self._on_progress_sync()
            except Exception:
                pass
        self.sync_hotspots()
        if self._restack_chrome and not menu_on:
            QTimer.singleShot(0, self._restack_chrome)

    def hide(self, *, instant: bool = False) -> None:
        if not self._enabled:
            return
        if iv_autohide_hide_blocked(self._pw, self._dialog, chrome_owner=self._chrome_owner):
            return
        try:
            if instant or not self._use_fade_anim():
                self._set_opacity_instant(0.0)
                self._finish_hide()
            elif not self._start_fade_to(0.0):
                self._set_opacity_instant(0.0)
                self._finish_hide()
        except RuntimeError:
            pass

    def hide_instant(self) -> None:
        self.cancel_hide()
        self._set_opacity_instant(0.0)
        self._finish_hide()

    def _finish_hide(self) -> None:
        if iv_autohide_hide_blocked(self._pw, self._dialog, chrome_owner=self._chrome_owner):
            return
        try:
            if float(self._opacity_effect.opacity()) <= 0.01:
                self._stack.hide()
                self._stack.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
                if self._playlist_widget is not None:
                    self._playlist_widget.hide()
        except RuntimeError:
            pass
        self.sync_hotspots()
        try:
            fn = getattr(self._dialog, "_iv_refresh_autohide_pointers_eager", None)
            if callable(fn):
                QTimer.singleShot(0, fn)
        except Exception:
            pass

    def _hide_timer_fired(self) -> None:
        if not self._enabled:
            return
        if self.cursor_over_combined():
            QTimer.singleShot(0, self._refresh_after_spurious_leave)
            return
        self.hide()

    def _on_fade_state(self, new_state, _old_state) -> None:
        try:
            if new_state == QPropertyAnimation.State.Running:
                self._opacity_effect.setEnabled(True)
                self._ensure_stack_children_visible()
            elif (
                new_state == QPropertyAnimation.State.Stopped
                and self._opacity_effect.opacity() >= 0.999
            ):
                self._opacity_effect.setEnabled(False)
        except Exception:
            pass

    def _on_fade_finished(self) -> None:
        try:
            op = float(self._opacity_effect.opacity())
        except Exception:
            return
        if op >= 0.99:
            try:
                self._stack.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, False)
                self._stack.setUpdatesEnabled(True)
                self._stack.raise_()
                self._controls.setUpdatesEnabled(True)
                self._layout_stack_children()
                self._ensure_stack_children_visible()
            except RuntimeError:
                pass
            if self._on_progress_sync:
                try:
                    self._on_progress_sync()
                except Exception:
                    pass
            if self._restack_chrome and not self._menu_active():
                QTimer.singleShot(0, self._restack_chrome)
        elif op <= 0.01:
            self._finish_hide()
        self.sync_hotspots()

    def on_playlist_toggle_changed(self, *, force_show: bool = True) -> None:
        """Playlist panel toggled on/off — relayout stack; hide playlist hotspot when off.

        force_show: when False (IV entry with autohide), sync layout/hotspots only and
        leave visibility to hover / entry cursor check.
        """
        self._layout_stack_children()
        try:
            parent = self._stack.parentWidget()
            if parent is not None:
                g = self._stack.geometry()
                self.layout_on_dialog(g.x(), g.y())
        except RuntimeError:
            pass
        self.sync_hotspots()
        if not force_show:
            return
        if self.playlist_panel_open():
            if self._enabled:
                if not self.effectively_visible():
                    self.show(instant=True)
                else:
                    self._layout_stack_children()
                    self._ensure_stack_children_visible()
            elif self._playlist_widget is not None:
                try:
                    self._playlist_widget.show()
                    self._playlist_widget.raise_()
                except RuntimeError:
                    pass

    def prepare_playlist_for_autohide_start(self, *, panel_should_be_open: bool) -> None:
        """Initial/autohide-on state: hide stack content until hover."""
        if not self._enabled:
            return
        if panel_should_be_open and self._playlist_widget is not None:
            try:
                self._playlist_widget.hide()
            except RuntimeError:
                pass
        self._set_opacity_instant(0.0)
        try:
            self._stack.hide()
        except RuntimeError:
            pass
        self.sync_hotspots()

    # ------------------------------------------------------------------ hit tests
    def _rect_contains_global(self, widget: QWidget, g: QPoint) -> bool:
        try:
            if widget is None or not widget.isVisible():
                return False
            r = QRect(widget.mapToGlobal(QPoint(0, 0)), widget.size())
            return r.contains(g)
        except RuntimeError:
            return False

    def cursor_over_combined_at(self, g: Optional[QPoint] = None) -> bool:
        gp = g if g is not None else QCursor.pos()
        if self.stack_accepts_global(gp):
            return True
        if self._rect_contains_global(self._player_hotspot, gp):
            return True
        if self.playlist_panel_open():
            if self._rect_contains_global(self._playlist_widget, gp):
                return True
        try:
            sb = self._playlist_sidebar
            if sb is not None and hasattr(sb, "cursor_over_playlist_search_filter_shell"):
                if sb.cursor_over_playlist_search_filter_shell(gp):
                    return True
        except Exception:
            pass
        return False

    def cursor_over_combined(self) -> bool:
        return self.cursor_over_combined_at(None)

    def _refresh_after_spurious_leave(self) -> None:
        try:
            self._stack.raise_()
            g = QCursor.pos()
            if not self.effectively_visible():
                hs = self._player_hotspot
                if hs is not None and hs.isVisible():
                    local_p = QPointF(hs.mapFromGlobal(g))
                    if hs.rect().contains(local_p.toPoint()):
                        w = hs.window()
                        scene_p = QPointF(w.mapFromGlobal(g)) if w else local_p
                        QApplication.sendEvent(
                            hs, QEnterEvent(local_p, scene_p, QPointF(g))
                        )
                return
            local_p = QPointF(self._stack.mapFromGlobal(g))
            if self._stack_local_passes_through(local_p.toPoint()):
                return
            if not self._stack.rect().contains(local_p.toPoint()):
                return
            w = self._stack.window()
            scene_p = QPointF(w.mapFromGlobal(g)) if w else local_p
            QApplication.sendEvent(
                self._stack, QEnterEvent(local_p, scene_p, QPointF(g))
            )
            if self._restack_chrome:
                QTimer.singleShot(0, self._restack_chrome)
        except Exception:
            pass

    def wire_controls_dict(self, ctrls: dict) -> None:
        """Register unified API on _image_viewer_controls for menus, offload, etc."""
        ctrls["player_playlist_chrome_stack"] = self._stack
        ctrls["show_both"] = self.show
        ctrls["hide_both"] = self.hide
        ctrls["cancel_hide_both"] = self.cancel_hide
        ctrls["schedule_hide_both"] = self.schedule_hide
        ctrls["playlist_autohide_show"] = self.show
        ctrls["playlist_autohide_cancel_hide"] = self.cancel_hide
        ctrls["_is_cursor_over_combined"] = self.cursor_over_combined
        ctrls["_iv_cursor_over_combined_at"] = self.cursor_over_combined_at
        ctrls["_iv_player_controls_effectively_visible"] = self.effectively_visible
        ctrls["_iv_playlist_effectively_visible"] = self.playlist_effectively_visible
        ctrls["_show_playlist_fn"] = lambda: self.show(instant=False)
        ctrls["_hide_playlist_fn"] = self.hide
        ctrls["_hide_playlist_immediate_fn"] = self.hide_instant
        ctrls["_sync_player_autohide_hotspot"] = self.sync_hotspots
        ctrls["_sync_playlist_hotspot_interactivity"] = self.sync_hotspots
        ctrls["_update_playlist_hotspot_position"] = self._position_playlist_hotspot
        ctrls["_on_player_autohide_toggled"] = lambda: self.sync_hotspots()
        ctrls["_iv_player_playlist_autohide"] = self
