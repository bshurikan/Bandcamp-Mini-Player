"""Frameless off-process loading spinner chrome (logo, arc, status, dots, tips).

Runs in a dedicated Qt process so animation stays smooth while the main GUI thread hitches.
The main process owns the full-window black cover; this window is a separate top-level,
click-through Tool window owned by the main HWND (not SetParent — Qt paints over WS_CHILD).
"""

from __future__ import annotations

import math
import random
import sys
from pathlib import Path

from PySide6.QtCore import Qt, QElapsedTimer, QRect, QTimer
from PySide6.QtGui import (
    QBrush,
    QColor,
    QConicalGradient,
    QPainter,
    QPen,
    QPixmap,
)
from PySide6.QtWidgets import QWidget

# Keep tip/status strings in sync with modules.widgets (avoid importing that heavy module here).
# ASCII ellipsis ("...") — avoids UTF-8 tip mojibake on Windows stdin IPC / locale decode.
LOADING_OVERLAY_TIPS = [
    "Tuning guitars...",
    "Flipping the vinyl...",
    "Rewinding cassette...",
    "Firing up the amp...",
    "Warming up the tubes...",
    "Initializing vibes...",
    "Skipping the algorithm...",
    "Cueing the good stuff...",
    "Dropping the needle...",
    "Balancing levels...",
    "Checking the liner notes...",
    "Untangling the headphones...",
    "Dusting off the speakers...",
    "Loading the B-side...",
    "Threading the tape...",
    "Finding the groove...",
    "Mic check 1-2...",
    "Turning it to 11...",
    "Exporting from the DAW...",
    "Cranking the phonograph...",
    "Adding more cowbell...",
    "Llama's doing great, thanks for asking...",
    "I get knocked down, but I get up again...",
    "Look there's a lion, oh my god...",
    "Never gonna give you up...",
    "Is this the real life?...",
]
LOADING_OVERLAY_STATUS_LOADING = "Loading..."

# Fixed palette (matches AnimatedLoadingOverlay)
_OVERLAY_ACCENT = QColor(29, 160, 195)  # #1da0c3
_OVERLAY_TEXT = QColor(220, 220, 220)

# Default chrome window size (large enough for tips + spinner + status + dots)
DEFAULT_SPINNER_W = 320
DEFAULT_SPINNER_H = 240
# Settings / CompactLoadingOverlay footprint (keep in sync with dialogs.CompactLoadingOverlay).
SETTINGS_SPINNER_W = 180
SETTINGS_SPINNER_H = 200

_GWL_EXSTYLE = -20
_GWL_HWNDPARENT = -8
_WS_EX_TOOLWINDOW = 0x00000080
_WS_EX_TRANSPARENT = 0x00000020  # click-through
_WS_EX_NOACTIVATE = 0x08000000
_WS_EX_LAYERED = 0x00080000
_HWND_TOPMOST = -1
_SWP_NOSIZE = 0x0001
_SWP_NOMOVE = 0x0002
_SWP_NOACTIVATE = 0x0010
_SWP_SHOWWINDOW = 0x0040


def sys_platform_is_win32() -> bool:
    return sys.platform == "win32"


class OverlaySpinnerWindow(QWidget):
    """Transparent frameless top-level window that only draws the loading animation chrome."""

    def __init__(self) -> None:
        super().__init__(None)
        self.setWindowFlags(
            Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.Tool
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.WindowDoesNotAcceptFocus
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, True)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        self.setAttribute(Qt.WidgetAttribute.WA_NativeWindow, True)
        self.setFixedSize(DEFAULT_SPINNER_W, DEFAULT_SPINNER_H)

        self._status_text = LOADING_OVERLAY_STATUS_LOADING
        self._show_tips = False
        self._compact = False
        # When True, status/dots use CompactLoadingOverlay spacing (Settings Applying…).
        self._status_compact = False
        self._tip_message = None
        self._tips_shuffled = None
        self._tips_pos = 0
        self._owner_hwnd = 0

        logo_path = Path(__file__).resolve().parent.parent / "Logo" / "bandcamp-button-circle-line-aqua-128.png"
        if logo_path.exists():
            pm = QPixmap(str(logo_path))
            self._logo = pm.scaled(
                50,
                50,
                Qt.AspectRatioMode.KeepAspectRatio,
                Qt.TransformationMode.SmoothTransformation,
            )
        else:
            self._logo = None

        self._rotation_angle = 0.0
        self._pulse_opacity = 1.0
        self._anim_clock = QElapsedTimer()
        self._repaint_driver = QTimer(self)
        self._repaint_driver.setInterval(16)
        self._repaint_driver.setTimerType(Qt.TimerType.PreciseTimer)
        self._repaint_driver.timeout.connect(self.update)
        self._tip_timer = QTimer(self)
        self._tip_timer.setSingleShot(False)
        self._tip_timer.timeout.connect(self._pick_next_tip)

    def _hwnd(self) -> int:
        try:
            return int(self.winId() or 0)
        except Exception:
            return 0

    def _apply_click_through_exstyle(self) -> None:
        """Force Win32 click-through so a stuck/hidden spinner never blocks the main UI."""
        if not sys_platform_is_win32():
            return
        hwnd = self._hwnd()
        if hwnd <= 0:
            return
        try:
            import ctypes

            user32 = ctypes.windll.user32
            ex = int(user32.GetWindowLongPtrW(hwnd, _GWL_EXSTYLE))
            # Click-through + no-activate. Keep Qt's LAYERED bit if present; do not add it ourselves.
            ex |= _WS_EX_TOOLWINDOW | _WS_EX_TRANSPARENT | _WS_EX_NOACTIVATE
            user32.SetWindowLongPtrW(hwnd, _GWL_EXSTYLE, ex)
        except Exception:
            pass

    def apply_owner_hwnd(self, hwnd: int) -> None:
        """Set Win32 owner (GWLP_HWNDPARENT) — keeps z-order with main window, not a WS_CHILD."""
        hwnd = int(hwnd or 0)
        if hwnd <= 0:
            return
        if hwnd == self._owner_hwnd:
            return
        self._owner_hwnd = hwnd
        if not sys_platform_is_win32():
            return
        try:
            import ctypes

            child = self._hwnd()
            if child <= 0:
                return
            # Owner relationship only — never SetParent (Qt opaque paint covers WS_CHILD).
            ctypes.windll.user32.SetWindowLongPtrW(child, _GWL_HWNDPARENT, hwnd)
            self._apply_click_through_exstyle()
        except Exception:
            pass

    # Alias used by older IPC / host messages that said parent_hwnd by mistake
    def apply_parent_hwnd(self, hwnd: int) -> None:
        self.apply_owner_hwnd(hwnd)

    def set_chrome(
        self,
        *,
        status: str | None = None,
        tips: bool = False,
        tip_text: str | None = None,
        compact: bool = False,
        status_compact: bool = False,
    ) -> None:
        self._compact = bool(compact)
        self._status_compact = bool(status_compact)
        if status is not None:
            self._status_text = status or LOADING_OVERLAY_STATUS_LOADING
        want_tips = bool(tips)
        if want_tips != self._show_tips:
            self._show_tips = want_tips
            if want_tips:
                self._ensure_tip_session()
                if tip_text:
                    self._tip_message = tip_text
                if not self._tip_timer.isActive():
                    self._tip_timer.start(3000)
            else:
                self._tip_timer.stop()
                self._tip_message = None
                self._tips_shuffled = None
                self._tips_pos = 0
        elif want_tips and tip_text:
            self._tip_message = tip_text
        self.update()

    def show_at(self, x: int, y: int, w: int | None = None, h: int | None = None) -> None:
        """Show at global screen coordinates (centered over the black cover).

        Geometry is applied before becoming visible so the first painted frame is final.
        Avoid hide→show when already visible (that flicker showed up on Settings handoff).
        """
        ww = max(120, int(w)) if w else self.width()
        hh = max(100, int(h)) if h else self.height()
        self.setFixedSize(ww, hh)
        self.setGeometry(int(x), int(y), ww, hh)
        if not self._anim_clock.isValid():
            self._anim_clock.start()
        if not self._repaint_driver.isActive():
            self._repaint_driver.start()
        if self._show_tips and not self._tip_timer.isActive():
            self._ensure_tip_session()
            self._tip_timer.start(3000)
        self._apply_click_through_exstyle()
        if not self.isVisible():
            self.show()
        self.raise_topmost()

    def hide_chrome(self) -> None:
        self._repaint_driver.stop()
        self._tip_timer.stop()
        self.hide()
        # Clear owner so we do not leave a dangling owned top-level over the UI.
        if sys_platform_is_win32() and self._owner_hwnd:
            try:
                import ctypes

                hwnd = self._hwnd()
                if hwnd:
                    ctypes.windll.user32.SetWindowLongPtrW(hwnd, _GWL_HWNDPARENT, 0)
            except Exception:
                pass
            self._owner_hwnd = 0

    def raise_topmost(self) -> None:
        if not self.isVisible():
            return
        self.raise_()
        if not sys_platform_is_win32():
            return
        try:
            import ctypes

            hwnd = self._hwnd()
            if hwnd <= 0:
                return
            self._apply_click_through_exstyle()
            ctypes.windll.user32.SetWindowPos(
                hwnd,
                _HWND_TOPMOST,
                0,
                0,
                0,
                0,
                _SWP_NOSIZE | _SWP_NOMOVE | _SWP_NOACTIVATE,
            )
        except Exception:
            pass

    # Back-compat name from SetParent era
    def raise_in_parent(self) -> None:
        self.raise_topmost()

    def _ensure_tip_session(self) -> None:
        if not LOADING_OVERLAY_TIPS:
            return
        if not self._tips_shuffled:
            self._tips_shuffled = list(LOADING_OVERLAY_TIPS)
            random.shuffle(self._tips_shuffled)
            self._tips_pos = 0
        if not self._tip_message:
            self._pick_next_tip()

    def _pick_next_tip(self) -> None:
        if not self._tips_shuffled:
            return
        n = len(self._tips_shuffled)
        self._tip_message = self._tips_shuffled[self._tips_pos % n]
        self._tips_pos = (self._tips_pos + 1) % n
        self.update()

    def _advance_anim(self) -> None:
        if not self._anim_clock.isValid():
            return
        elapsed = self._anim_clock.elapsed()
        t = (elapsed % 1500) / 1500.0
        self._rotation_angle = 360.0 - t * 360.0
        self._pulse_opacity = 0.7 + 0.3 * math.sin(2.0 * math.pi * elapsed / 3000.0)

    def paintEvent(self, event) -> None:  # noqa: N802
        self._advance_anim()
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        center_x = self.width() / 2
        center_y = self.height() / 2
        loader_radius = 30
        loader_width = 4
        # Settings: CompactLoadingOverlay spacing. Player tips/startup: AnimatedLoadingOverlay.
        status_compact = bool(self._status_compact)
        if status_compact:
            spinner_center_y = center_y - 15
        else:
            spinner_center_y = center_y - 20

        if self._logo is not None and not self._logo.isNull():
            logo_size = self._logo.size()
            logo_x = int(center_x - logo_size.width() / 2)
            logo_y = int(spinner_center_y - logo_size.height() / 2)
            painter.drawPixmap(logo_x, logo_y, self._logo)

        pen = QPen()
        pen.setWidth(loader_width)
        pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        acc = _OVERLAY_ACCENT
        conical = QConicalGradient(center_x, spinner_center_y, self._rotation_angle)
        conical.setColorAt(0.0, acc)
        conical.setColorAt(0.25, acc.darker(110))
        conical.setColorAt(0.5, acc.darker(130))
        conical.setColorAt(0.75, acc.darker(110))
        conical.setColorAt(1.0, acc)
        pen.setBrush(conical)
        painter.setPen(pen)
        arc_rect = QRect(
            int(center_x - loader_radius),
            int(spinner_center_y - loader_radius),
            int(loader_radius * 2),
            int(loader_radius * 2),
        )
        painter.drawArc(arc_rect, int(self._rotation_angle * 16), int(270 * 16))

        if self._tip_message and self._show_tips and not self._compact:
            font = painter.font()
            font.setPointSize(10)
            font.setBold(False)
            painter.setFont(font)
            tip_color = QColor(_OVERLAY_TEXT)
            tip_color.setAlphaF(0.72)
            painter.setPen(tip_color)
            tip_rect = painter.fontMetrics().boundingRect(self._tip_message)
            tip_x = int(center_x - tip_rect.width() / 2)
            tip_y = int(spinner_center_y - loader_radius - 38)
            painter.drawText(tip_x, tip_y, self._tip_message)

        if not self._compact:
            font = painter.font()
            font.setPointSize(14)
            font.setBold(True)
            painter.setFont(font)
            text_color = QColor(_OVERLAY_TEXT)
            text_color.setAlphaF(self._pulse_opacity)
            painter.setPen(text_color)
            text = self._status_text or LOADING_OVERLAY_STATUS_LOADING
            fm = painter.fontMetrics()
            text_rect = fm.boundingRect(text)
            text_x = int(center_x - text_rect.width() / 2)
            if status_compact:
                # Match CompactLoadingOverlay: status anchored to spinner, not window center.
                text_y = int(spinner_center_y + loader_radius + 20 + fm.ascent())
                dots_y = text_y + fm.descent() + 8
            else:
                text_y = int(center_y + loader_radius + 30)
                dots_y = center_y + loader_radius + 50
            painter.drawText(text_x, text_y, text)

            dot_radius = 4
            dot_spacing = 12
            dots_start_x = center_x - (dot_spacing * 1.5)
            for i in range(3):
                dot_x = dots_start_x + (i * dot_spacing)
                dot_opacity = max(0.3, self._pulse_opacity - (i * 0.2))
                base = _OVERLAY_ACCENT
                bright = 1.0 + (i * 0.15)
                dot_color = QColor(
                    min(255, int(base.red() * bright)),
                    min(255, int(base.green() * bright)),
                    min(255, int(base.blue() * bright)),
                )
                dot_color.setAlphaF(dot_opacity)
                painter.setBrush(QBrush(dot_color))
                painter.setPen(Qt.PenStyle.NoPen)
                painter.drawEllipse(
                    int(dot_x - dot_radius),
                    int(dots_y - dot_radius),
                    int(dot_radius * 2),
                    int(dot_radius * 2),
                )


def center_chrome_rect(
    overlay_rect: QRect, *, compact: bool = False, status_compact: bool = False
) -> QRect:
    """Chrome geometry centered in an overlay rect (global or local — same math)."""
    if compact:
        w, h = 200, 120
    elif status_compact:
        w, h = SETTINGS_SPINNER_W, SETTINGS_SPINNER_H
    else:
        w, h = DEFAULT_SPINNER_W, DEFAULT_SPINNER_H
    x = int(overlay_rect.x() + (overlay_rect.width() - w) / 2)
    y = int(overlay_rect.y() + (overlay_rect.height() - h) / 2)
    return QRect(x, y, w, h)
