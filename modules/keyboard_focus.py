"""Keyboard-only focus ring: dynamic property keyboardFocus is True for Tab/Backtab focus, False for mouse and window activation."""

import logging
import sys
import threading
import time
import traceback

from PySide6.QtCore import QEvent, QObject, Qt, QTimer
from PySide6.QtGui import QFocusEvent, QKeyEvent, QMouseEvent
from PySide6.QtWidgets import QApplication, QAbstractButton, QWidget

from modules.qt_compat import is_qobject_deleted

logger = logging.getLogger(__name__)

# Give the notify() re-entrancy guard headroom: the hard ceiling (see KeyboardFocusApplication) breaks
# a runaway loop well before this, so a higher Python recursion limit only prevents a spurious
# RecursionError during legitimately deep (processEvents-driven) nesting under heavy load.
try:
    if sys.getrecursionlimit() < 3000:
        sys.setrecursionlimit(3000)
except Exception:
    pass


def _qobject_cpp_alive(obj) -> bool:
    """False if not a QObject or the C++ side has been destroyed (common during DnD / list rebuilds)."""
    if obj is None or not isinstance(obj, QObject):
        return False
    try:
        return not is_qobject_deleted(obj)
    except Exception:
        return True

# Only these FocusIn reasons show the 2px keyboard ring. ActiveWindow/other reasons must stay false
# or the ring appears after switching main ↔ nano (restore focus) even though the user used the mouse.
# Tab / Shift+Tab only. Do not include NavigationFocusReason — some platforms report it for mouse clicks,
# which would keep the 2px ring after clicking the pin. Arrow-key level navigation uses TabFocusReason.
_KB_FOCUS_RING_REASONS = frozenset(
    (
        Qt.FocusReason.TabFocusReason,
        Qt.FocusReason.BacktabFocusReason,
    )
)

# Never treat these as "keyboard" for the 2px ring (belt-and-suspenders with _KB_FOCUS_RING_REASONS).
_MOUSELIKE_FOCUS_REASONS = frozenset(
    r
    for r in (
        Qt.FocusReason.MouseFocusReason,
        getattr(Qt.FocusReason, "ClickFocusReason", None),
        getattr(Qt.FocusReason, "ShortcutFocusReason", None),
    )
    if r is not None
)


def _refocus_button_if_stolen(btn: QWidget):
    """After Space/Enter on a button, some handlers steal focus; restore Tab-style focus to the button."""
    if not isinstance(btn, QAbstractButton):
        return
    try:
        if not btn.isVisible() or not btn.isEnabled():
            return
        if QApplication.focusWidget() != btn:
            btn.setFocus(Qt.FocusReason.TabFocusReason)
        # Focus may stay on the button but FocusIn used ActiveWindowReason (e.g. after setWindowFlags); re-apply ring.
        QTimer.singleShot(0, lambda b=btn: force_keyboard_focus_ring(b))
    except RuntimeError:
        pass


def force_keyboard_focus_ring(w: QWidget | None):
    """Re-apply the Tab-style ring after setFocus. Some platforms report ActiveWindowFocusReason on FocusIn,
    which would clear keyboardFocus in notify(); call from QTimer.singleShot(0,) after restoring focus."""
    if w is None or not isinstance(w, QWidget):
        return
    try:
        if not w.hasFocus():
            return
        w.setProperty("keyboardFocus", True)
        KeyboardFocusApplication._polish_kb(w)
    except RuntimeError:
        pass


def is_button_keyboard_focus_ring_active(btn) -> bool:
    """True when the Tab/Backtab keyboard focus ring property is set (Space/Enter on QAbstractButton keeps it)."""
    if btn is None:
        return False
    try:
        kb = btn.property("keyboardFocus")
    except Exception:
        return False
    return kb is True or kb == "true" or kb == 1


def _nav_btn_defer_enter_for_info_subfocus(receiver: QWidget) -> bool:
    """If True, Return/Enter must not trigger QAbstractButton.click() in notify() — the nav button's
    event filter opens album/track info when keyboard subfocus is on the embedded info icon."""
    if not isinstance(receiver, QAbstractButton):
        return False
    p = receiver
    for _ in range(16):
        if p is None:
            break
        try:
            if bool(getattr(p, "_album_nav_info_subfocus", False)):
                for name in ("album_menu_btn", "_image_viewer_album_btn"):
                    if getattr(p, name, None) is receiver and getattr(p, "_current_album_info", None):
                        return True
            if bool(getattr(p, "_track_nav_info_subfocus", False)):
                for name in ("track_menu_btn", "_image_viewer_track_btn"):
                    if getattr(p, name, None) is receiver and getattr(p, "_current_track_info", None):
                        return True
        except Exception:
            pass
        try:
            p = p.parentWidget()
        except Exception:
            break
    # Image viewer: albumlist/tracklist buttons are under the dialog, not under the same QWidget that
    # stores _album_nav_info_subfocus (RegularPlayerWidget). Without this, Enter calls click() and never
    # reaches the button's event filter; Space still does (no Enter shortcut in notify).
    try:
        dlg = receiver.window()
        pw = getattr(dlg, "_image_viewer_parent_window", None)
        if pw is None or getattr(pw, "_image_viewer_dialog", None) is not dlg:
            return False
        ctrls = getattr(pw, "_image_viewer_controls", None)
        if not isinstance(ctrls, dict):
            return False
        rpw = getattr(pw, "regular_player_widget", None)
        if rpw is None:
            return False
        if (
            bool(getattr(rpw, "_album_nav_info_subfocus", False))
            and ctrls.get("albumlist_btn") is receiver
            and getattr(rpw, "_current_album_info", None)
        ):
            return True
        if (
            bool(getattr(rpw, "_track_nav_info_subfocus", False))
            and ctrls.get("tracklist_btn") is receiver
            and getattr(rpw, "_current_track_info", None)
        ):
            return True
    except Exception:
        pass
    return False


def global_keyboard_focus_ring_qss(accent_hex: str) -> str:
    """Stylesheet fragment: keyboard-only focus ring when keyboardFocus is true (set by KeyboardFocusApplication)."""
    ring = (accent_hex or "#4a90e2").strip()
    # Buttons: use border + border-radius (not outline + border:none). Stripping the normal border makes Qt draw
    # the focus outline around the label only; a 2px accent border matches the full button shape.
    return (
        f"QPushButton:focus[keyboardFocus=\"true\"], QToolButton:focus[keyboardFocus=\"true\"] {{ "
        f"outline: none; border: 2px solid {ring}; border-radius: 4px; }}"
        f" QPushButton:checked[keyboardMenuAnchor=\"true\"] {{ "
        f"outline: none; border: 2px solid {ring}; border-radius: 4px; }}"
        f" QPushButton#bcAlbumMenuNavBtn:focus[keyboardFocus=\"true\"], QPushButton#bcTrackMenuNavBtn:focus[keyboardFocus=\"true\"] {{ "
        f"outline: none; border: 1px solid {ring}; border-radius: 3px; }}"
        f" QSlider:focus[keyboardFocus=\"true\"] {{ outline: none; border: 2px solid {ring}; border-radius: 6px; }}"
        f" QSlider:focus[keyboardFocus=\"true\"]::groove:horizontal {{ border: 1px solid {ring}; border-radius: 3px; }}"
        f" QListWidget:focus[keyboardFocus=\"true\"] {{ outline: 2px solid {ring}; outline-offset: 3px; }}"
        f" QCheckBox:focus[keyboardFocus=\"true\"] {{ outline: 2px solid {ring}; outline-offset: 4px; }}"
    )


class KeyboardFocusApplication(QApplication):
    """Sets dynamic property keyboardFocus for the 2px ring only on Tab/Backtab (not mouse or window activation)."""

    # Optional (receiver: QObject, event: QKeyEvent) -> bool; True = event consumed (main window Paste URL).
    _ctrl_v_paste_delegate = None
    # Optional (receiver: QObject, event: QEvent) -> None; e.g. clear playlist focus on click outside sidebar.
    _mouse_press_delegate = None
    # Optional () -> bool; True while playlist detach/reattach may spuriously Tab-focus the title pin.
    _title_pin_incidental_suppress_checker = None

    # Re-entrancy ceilings for notify(). Normal event nesting is only a few levels deep. Heavy work
    # driven by nested QApplication.processEvents() (bulk import resolve, thumbnail/artist-thumb
    # backfill, auto-enrich) can stack much deeper, so there are two ceilings:
    #   * SOFT: stop running our own per-event work (focus ring, delegates, arrow-nav) and just hand
    #     the event to Qt. This removes our overhead/recursion contribution while still DELIVERING the
    #     event — critically, Paint/UpdateRequest keep painting and queued network MetaCalls are not
    #     lost. (Dropping events here is what previously blanked widgets and the auto-enrich badge.)
    #   * HARD: genuine runaway (e.g. an event re-delivered to a torn-down receiver). Drop the event to
    #     break the loop rather than crash with a RecursionError.
    _NOTIFY_MAX_DEPTH = 64
    _NOTIFY_HARD_DEPTH = 200
    # Per-thread re-entrancy depth. MUST be thread-local: super().notify() is C++ and releases the GIL,
    # and blocking fetch helpers pump their own QEventLoop on worker threads, so notify() runs on more
    # than one thread. A single shared counter with save/restore loses an increment on every cross-
    # thread interleave and drifts upward until it permanently exceeds the ceiling — which silently
    # drops every event and freezes the UI. Thread-local state makes recursion depth correct per call
    # stack and immune to that interleaving.
    _notify_tls = threading.local()

    @classmethod
    def set_ctrl_v_paste_delegate(cls, fn):
        """Register or clear a Ctrl+V handler (see PlayerWindow._keyboard_focus_ctrl_v_delegate)."""
        cls._ctrl_v_paste_delegate = fn

    @classmethod
    def set_mouse_press_delegate(cls, fn):
        """Register or clear a MouseButtonPress hook (see PlayerWindow._keyboard_focus_mouse_press_delegate)."""
        cls._mouse_press_delegate = fn

    @classmethod
    def set_title_pin_incidental_suppress_checker(cls, fn):
        """Register or clear a hook that blocks keyboard ring on title pin during playlist chrome moves."""
        cls._title_pin_incidental_suppress_checker = fn

    def notify(self, receiver, event):
        # Re-entrancy guard. Deep nesting comes from two sources: (1) a deleted/teardown receiver that
        # Qt re-delivers faster than it unwinds (drag/drop, list rebuilds, window-activation churn), and
        # (2) legitimately heavy work driven by nested QApplication.processEvents() (bulk import,
        # thumbnail/artist-thumb backfill, auto-enrich). Past the SOFT ceiling we bypass our own
        # per-event work but still deliver the event to Qt, so the UI keeps painting and queued
        # signals are not lost. Only past the HARD ceiling do we drop, as a last resort against a
        # RecursionError crash.
        tls = KeyboardFocusApplication._notify_tls
        depth = getattr(tls, "depth", 0)
        if depth >= self._NOTIFY_MAX_DEPTH:
            if depth >= self._NOTIFY_HARD_DEPTH:
                self._note_notify_depth_guard_tripped(receiver, event)
                return False
            tls.depth = depth + 1
            try:
                try:
                    return super().notify(receiver, event)
                except RuntimeError:
                    # Receiver (or a related object) destroyed mid-dispatch — safe to swallow.
                    return False
                except Exception:
                    self._note_notify_unexpected_error(receiver, event)
                    return False
            finally:
                tls.depth = depth
        tls.depth = depth + 1
        try:
            return self._notify_impl(receiver, event)
        finally:
            tls.depth = depth

    # Throttle so a sustained loop logs once per window instead of flooding (cumulative count is kept).
    _notify_guard_trip_count = 0
    _notify_guard_last_log = 0.0
    _NOTIFY_GUARD_LOG_INTERVAL_SEC = 5.0

    _notify_guard_stack_dumped = False

    def _note_notify_depth_guard_tripped(self, receiver, event) -> None:
        try:
            KeyboardFocusApplication._notify_guard_trip_count += 1
            # One-shot diagnostic: dump the deep stack the first time we hit the hard ceiling so the
            # repeating recursion cycle is visible. Show the last ~70 frames (the cycle repeats, so the
            # tail reveals the loop) — this is what pinpoints which processEvents()/handler is nesting.
            if not KeyboardFocusApplication._notify_guard_stack_dumped:
                KeyboardFocusApplication._notify_guard_stack_dumped = True
                try:
                    frames = traceback.format_stack()
                    tail = "".join(frames[-70:])
                    logger.warning("[notify] hard-ceiling recursion stack (last 70 frames):\n%s", tail)
                except Exception:
                    pass
            now = time.monotonic()
            if now - KeyboardFocusApplication._notify_guard_last_log < self._NOTIFY_GUARD_LOG_INTERVAL_SEC:
                return
            KeyboardFocusApplication._notify_guard_last_log = now
            try:
                ev_type = event.type().name if hasattr(event.type(), "name") else event.type()
            except Exception:
                ev_type = "?"
            try:
                recv = type(receiver).__name__
            except Exception:
                recv = "?"
            logger.warning(
                "[notify] hard depth guard tripped (>=%d): dropped event=%s receiver=%s (total=%d)",
                self._NOTIFY_HARD_DEPTH,
                ev_type,
                recv,
                KeyboardFocusApplication._notify_guard_trip_count,
            )
        except Exception:
            pass

    # Throttle unexpected-error logging the same way (full traceback once per window; count is kept).
    _notify_error_count = 0
    _notify_error_last_log = 0.0
    _NOTIFY_ERROR_LOG_INTERVAL_SEC = 5.0

    def _note_notify_unexpected_error(self, receiver, event) -> None:
        try:
            KeyboardFocusApplication._notify_error_count += 1
            now = time.monotonic()
            if now - KeyboardFocusApplication._notify_error_last_log < self._NOTIFY_ERROR_LOG_INTERVAL_SEC:
                return
            KeyboardFocusApplication._notify_error_last_log = now
            try:
                ev_type = event.type().name if hasattr(event.type(), "name") else event.type()
            except Exception:
                ev_type = "?"
            try:
                recv = type(receiver).__name__
            except Exception:
                recv = "?"
            logger.warning(
                "[notify] swallowed eventFilter/slot exception: event=%s receiver=%s (total=%d)",
                ev_type,
                recv,
                KeyboardFocusApplication._notify_error_count,
                exc_info=True,
            )
        except Exception:
            pass

    def _notify_impl(self, receiver, event):
        # PySide6 can route layout items (QWidgetItem) through notify(); they are not QObject subclasses.
        if not isinstance(receiver, QObject):
            return False
        if not _qobject_cpp_alive(receiver):
            return False
        try:
            et = event.type()
            if et == QEvent.Type.MouseButtonPress:
                _mpdel = getattr(KeyboardFocusApplication, "_mouse_press_delegate", None)
                if _mpdel is not None:
                    try:
                        _mpdel(receiver, event)
                    except Exception:
                        pass
            if et == QEvent.Type.KeyPress:
                if isinstance(event, QKeyEvent) and isinstance(receiver, QWidget):
                    _paste_del = getattr(KeyboardFocusApplication, "_ctrl_v_paste_delegate", None)
                    if _paste_del is not None:
                        try:
                            if _paste_del(receiver, event):
                                return True
                        except Exception:
                            pass
                    if event.key() in (
                        Qt.Key.Key_Up,
                        Qt.Key.Key_Down,
                        Qt.Key.Key_Left,
                        Qt.Key.Key_Right,
                    ):
                        from modules.focus_level_navigation import (
                            try_consume_focus_level_arrow_keys,
                            try_consume_image_viewer_focus_level_arrow_keys,
                            try_consume_mini_autohide_arrow_reveal_player,
                            try_consume_nano_row_arrow_keys,
                            try_consume_volume_popup_arrow_keys,
                        )

                        if try_consume_volume_popup_arrow_keys(receiver, event):
                            return True
                        if try_consume_nano_row_arrow_keys(receiver, event):
                            return True
                        if try_consume_mini_autohide_arrow_reveal_player(receiver, event):
                            return True
                        if try_consume_image_viewer_focus_level_arrow_keys(receiver, event):
                            return True
                        if try_consume_focus_level_arrow_keys(receiver, event):
                            return True
                    if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
                        mods = event.modifiers()
                        if not (
                            mods
                            & (
                                Qt.KeyboardModifier.ControlModifier
                                | Qt.KeyboardModifier.AltModifier
                                | Qt.KeyboardModifier.MetaModifier
                            )
                        ):
                            if isinstance(receiver, QAbstractButton):
                                if _nav_btn_defer_enter_for_info_subfocus(receiver):
                                    pass
                                else:
                                    try:
                                        receiver.click()
                                        receiver.setProperty("keyboardFocus", True)
                                        KeyboardFocusApplication._polish_kb(receiver)
                                        b = receiver
                                        QTimer.singleShot(0, lambda b=b: _refocus_button_if_stolen(b))
                                    except RuntimeError:
                                        pass
                                    return True
            if et == QEvent.Type.FocusIn:
                if isinstance(event, QFocusEvent) and isinstance(receiver, QWidget):
                    r = event.reason()
                    kb = r in _KB_FOCUS_RING_REASONS and r not in _MOUSELIKE_FOCUS_REASONS
                    if kb and isinstance(receiver, QAbstractButton):
                        try:
                            if receiver.objectName() == "titleBarPinBtn":
                                _chk = getattr(
                                    KeyboardFocusApplication,
                                    "_title_pin_incidental_suppress_checker",
                                    None,
                                )
                                if callable(_chk) and _chk():
                                    kb = False
                        except RuntimeError:
                            kb = False
                    receiver.setProperty("keyboardFocus", kb)
                    self._polish_kb(receiver)
            elif et == QEvent.Type.FocusOut:
                if isinstance(receiver, QWidget):
                    receiver.setProperty("keyboardFocus", False)
                    self._polish_kb(receiver)
            elif et == QEvent.Type.MouseButtonPress:
                if isinstance(event, QMouseEvent) and event.button() == Qt.MouseButton.LeftButton:
                    fw = self.focusWidget()
                    if fw is not None and isinstance(fw, QWidget):
                        fw.setProperty("keyboardFocus", False)
                        self._polish_kb(fw)
        except Exception:
            pass
        try:
            result = super().notify(receiver, event)
        except RuntimeError:
            # Receiver (or related object) can be destroyed mid-session while Qt still delivers
            # follow-up events — e.g. track row → album list drop triggering list sync.
            return False
        except Exception:
            # An exception thrown by an installed eventFilter (or a slot) would otherwise propagate
            # up through notify() and hard-crash the whole app. Log it (throttled) and drop the event
            # so a transient bug during a heavy storm can't take the player down.
            self._note_notify_unexpected_error(receiver, event)
            return False
        try:
            # Left-click on a button: clear keyboard ring (a following FocusIn may use a misleading reason on some OSes).
            if (
                event.type() == QEvent.Type.MouseButtonPress
                and isinstance(event, QMouseEvent)
                and event.button() == Qt.MouseButton.LeftButton
                and isinstance(receiver, QAbstractButton)
            ):
                receiver.setProperty("keyboardFocus", False)
                self._polish_kb(receiver)
        except Exception:
            pass
        try:
            if (
                event.type() == QEvent.Type.KeyPress
                and isinstance(event, QKeyEvent)
                and isinstance(receiver, QAbstractButton)
            ):
                # Deferred Enter (nav info subfocus): refocus after super().notify like synthetic Enter path.
                if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter) and _nav_btn_defer_enter_for_info_subfocus(
                    receiver
                ):
                    b = receiver
                    QTimer.singleShot(0, lambda b=b: _refocus_button_if_stolen(b))
        except Exception:
            pass
        try:
            # QPushButton activates on Space at KeyRelease, not KeyPress. Scheduling refocus on KeyPress
            # runs before exec() returns, so it never runs after a modal dialog closes (Enter path refocuses
            # because click()+exec() happen inside notify before the timer is queued).
            if (
                event.type() == QEvent.Type.KeyRelease
                and isinstance(event, QKeyEvent)
                and not event.isAutoRepeat()
                and event.key() == Qt.Key.Key_Space
                and isinstance(receiver, QAbstractButton)
            ):
                b = receiver
                QTimer.singleShot(0, lambda b=b: _refocus_button_if_stolen(b))
        except Exception:
            pass
        try:
            if (
                event.type() == QEvent.Type.MouseButtonRelease
                and isinstance(event, QMouseEvent)
                and event.button() == Qt.MouseButton.LeftButton
                and isinstance(receiver, QAbstractButton)
            ):
                receiver.setProperty("keyboardFocus", False)
                self._polish_kb(receiver)
        except Exception:
            pass
        return result

    @staticmethod
    def _polish_kb(w: QWidget):
        try:
            w.style().unpolish(w)
            w.style().polish(w)
        except Exception:
            pass


class ChromeButtonMouseFocusClearFilter(QObject):
    """Title bar / nano window controls: after a mouse click, clear Qt focus if not keyboard-navigated.

    Play-style transport keeps hover working when the window regains activation; leaving mouse-focused
    chrome buttons focused can suppress :hover until the pointer moves."""

    def eventFilter(self, obj, event):
        if event.type() == QEvent.Type.MouseButtonRelease and isinstance(event, QMouseEvent):
            if event.button() == Qt.MouseButton.LeftButton and isinstance(obj, QAbstractButton):
                b = obj
                QTimer.singleShot(0, lambda: ChromeButtonMouseFocusClearFilter._maybe_clear_focus(b))
        return False

    @staticmethod
    def _maybe_clear_focus(btn: QAbstractButton):
        try:
            if QApplication.focusWidget() != btn:
                return
            # Only keep focus for real Tab-style navigation (strict bool; QVariant must not block clearFocus).
            if btn.property("keyboardFocus") is True:
                return
            btn.clearFocus()
        except RuntimeError:
            pass
