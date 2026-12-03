"""Scrolling (marquee) titles for truncated album/track labels when enabled in settings."""

from __future__ import annotations

from PySide6.QtCore import QObject, QTimer, Qt, QEvent, QRect
from PySide6.QtGui import QFont, QFontMetrics, QColor, QFocusEvent, QCursor
from PySide6.QtWidgets import QWidget, QListWidget

_NAV_BTN_LAST_FOCUS_REASON_ATTR = "_bbp_last_focus_reason"
# Focus-only marquee is allowed for these; popup/window hand-back (e.g. after info popup) is not.
_NAV_MARQUEE_FOCUS_REASONS_OK = frozenset({
    Qt.FocusReason.TabFocusReason,
    Qt.FocusReason.BacktabFocusReason,
    Qt.FocusReason.ShortcutFocusReason,
    Qt.FocusReason.MenuBarFocusReason,
    Qt.FocusReason.MouseFocusReason,
})

SETTING_KEY = "album_track_title_marquee"
SPEED_SETTING_KEY = "album_track_title_marquee_speed"
START_DELAY_SETTING_KEY = "album_track_title_marquee_start_delay_sec"

# ~60 Hz ticks with smaller steps (was 40 ms / 1 px) — same default speed, smoother motion.
MARQUEE_INTERVAL_MS = 16
MARQUEE_BASE_PIXELS_PER_TICK = 0.4
MARQUEE_GAP_PX = 24
MARQUEE_SPEED_MIN = 0.4
MARQUEE_SPEED_MAX = 3.0
MARQUEE_SPEED_DEFAULT = 2.0
MARQUEE_START_DELAY_DEFAULT = 0.4
MARQUEE_DELAY_MIN = 0.0
MARQUEE_DELAY_MAX = 2.0


def resolve_settings(host) -> dict:
    if host is None:
        return {}
    if isinstance(host, dict):
        return host
    pw = getattr(host, "parent_window", None) or host
    return getattr(pw, "settings", None) or {}


def marquee_host_widget(widget) -> QWidget | None:
    """Find main window (or any widget with a settings dict) for marquee/tooltip policy."""
    w = widget
    seen = set()
    while w is not None and id(w) not in seen:
        seen.add(id(w))
        if isinstance(getattr(w, "settings", None), dict):
            return w
        pw = getattr(w, "parent_window", None)
        if pw is not None:
            return pw
        try:
            w = w.parent()
        except RuntimeError:
            break
    return widget


def _clamp_delay(raw, default: float) -> float:
    try:
        val = float(raw)
    except (TypeError, ValueError):
        val = default
    return max(MARQUEE_DELAY_MIN, min(MARQUEE_DELAY_MAX, val))


def marquee_speed_multiplier(host) -> float:
    try:
        raw = float(resolve_settings(host).get(SPEED_SETTING_KEY, MARQUEE_SPEED_DEFAULT))
    except (TypeError, ValueError):
        raw = MARQUEE_SPEED_DEFAULT
    return max(MARQUEE_SPEED_MIN, min(MARQUEE_SPEED_MAX, raw))


def marquee_pixels_per_tick(host) -> float:
    return MARQUEE_BASE_PIXELS_PER_TICK * marquee_speed_multiplier(host)


def marquee_start_delay_sec(host) -> float:
    return _clamp_delay(
        resolve_settings(host).get(START_DELAY_SETTING_KEY, MARQUEE_START_DELAY_DEFAULT),
        MARQUEE_START_DELAY_DEFAULT,
    )


def marquee_gap_px(host) -> int:
    return MARQUEE_GAP_PX


def _delay_sec_to_ticks(sec: float) -> int:
    if sec <= 0:
        return 0
    return max(1, int(round(sec * 1000.0 / MARQUEE_INTERVAL_MS)))


def is_title_marquee_enabled(host) -> bool:
    return bool(resolve_settings(host).get(SETTING_KEY, True))


def list_hovered_row_index(list_widget: QListWidget) -> int:
    """Row under the cursor in the list viewport, or -1 if none."""
    if list_widget is None:
        return -1
    try:
        vp = list_widget.viewport()
        if vp is None:
            return -1
        pos = vp.mapFromGlobal(QCursor.pos())
        idx = list_widget.indexAt(pos)
        if idx.isValid():
            return idx.row()
    except RuntimeError:
        pass
    return -1


def list_row_title_marquee_active(
    list_widget: QListWidget | None,
    row: int,
    *,
    is_hovered: bool,
    kb_emphasis: bool,
) -> bool:
    """Whether this list row should drive the shared list marquee ticker.

    When the cursor is over the list, only the row under the cursor may scroll.
    That avoids the currentIndex / now-playing row (painted later) stealing the
    ticker from other truncated rows on hover.
    """
    if isinstance(list_widget, QListWidget):
        hovered = list_hovered_row_index(list_widget)
        if hovered >= 0:
            return row == hovered
    return is_hovered or kb_emphasis


def text_overflow_px(text: str, max_width: int, metrics: QFontMetrics) -> int:
    if not text or max_width <= 0:
        return 0
    return max(0, metrics.horizontalAdvance(str(text)) - max_width)


def _wrap_cycle_length(text_advance: int, gap_px: int) -> int:
    """One loop of seamless wrap = full string width plus gap before the duplicate."""
    return max(text_advance, 1) + max(gap_px, 8)


def _draw_marquee_wrap(
    painter,
    text: str,
    text_rect: QRect,
    scroll_px: float,
    *,
    gap_px: int,
    metrics: QFontMetrics,
) -> None:
    """Ticker: duplicate full title so the next copy enters from the right."""
    text = str(text)
    text_w = metrics.horizontalAdvance(text)
    if text_w <= 0:
        return
    cycle = float(_wrap_cycle_length(text_w, gap_px))
    scroll_mod = float(scroll_px) % cycle
    align = Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter
    painter.save()
    painter.translate(-scroll_mod, 0)
    x = text_rect.left()
    right_limit = text_rect.right() + text_w + int(cycle)
    while x < right_limit:
        painter.drawText(
            QRect(x, text_rect.top(), text_w + 4, text_rect.height()),
            align,
            text,
        )
        x += int(cycle)
    painter.restore()


def draw_marquee_text(
    painter,
    text: str,
    text_rect: QRect,
    scroll_px: float,
    *,
    host=None,
) -> None:
    if not text or text_rect.width() <= 0:
        return
    painter.save()
    painter.setClipRect(text_rect)
    _draw_marquee_wrap(
        painter,
        text,
        text_rect,
        scroll_px,
        gap_px=marquee_gap_px(host),
        metrics=QFontMetrics(painter.font()),
    )
    painter.restore()


def paint_elided_or_marquee_title(
    painter,
    text,
    text_rect: QRect,
    font,
    color: QColor,
    *,
    host,
    list_widget: QListWidget | None = None,
    row: int = -1,
    marquee_active: bool = False,
) -> None:
    """Paint a single-line title; scroll when setting is on and marquee_active."""
    text = str(text or "")
    if not text or text_rect.width() <= 0:
        return
    painter.setPen(color)
    painter.setFont(font)
    metrics = QFontMetrics(font)
    max_w = text_rect.width()
    text_advance = metrics.horizontalAdvance(text)
    scroll = 0
    if (
        marquee_active
        and list_widget is not None
        and row >= 0
        and is_title_marquee_enabled(host)
    ):
        overflow = text_overflow_px(text, max_w, metrics)
        if overflow > 0:
            scroll = list_marquee_controller(list_widget).offset_for_row(
                row, overflow, text_advance=text_advance
            )
    if scroll > 0:
        draw_marquee_text(painter, text, text_rect, scroll, host=host)
        return
    elided = metrics.elidedText(text, Qt.TextElideMode.ElideRight, max_w)
    painter.drawText(
        text_rect,
        Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
        elided,
    )


def should_suppress_truncation_tooltip(host) -> bool:
    return is_title_marquee_enabled(host)


class _MarqueeTicker(QObject):
    """Shared tick state for one active row or button."""

    def __init__(self, on_tick, settings_host_getter):
        super().__init__()
        self._on_tick = on_tick
        self._settings_host_getter = settings_host_getter
        self._timer = QTimer(self)
        self._timer.setInterval(MARQUEE_INTERVAL_MS)
        try:
            self._timer.setTimerType(Qt.TimerType.PreciseTimer)
        except Exception:
            pass
        self._timer.timeout.connect(self._handle_tick)
        self._key = None
        self._overflow = 0
        self._text_advance = 0
        self._offset = 0.0
        self._pause = 0

    def _begin_start_pause(self):
        host = self._settings_host_getter()
        self._pause = _delay_sec_to_ticks(marquee_start_delay_sec(host))

    def stop(self):
        self._timer.stop()
        self._key = None
        self._overflow = 0
        self._text_advance = 0
        self._offset = 0.0
        self._pause = 0

    def offset_for(self, key, overflow: int, *, text_advance: int = 0) -> float:
        if overflow <= 0:
            if self._key == key:
                self.stop()
            return 0.0
        advance = max(text_advance, overflow)
        if self._key != key:
            self._key = key
            self._overflow = overflow
            self._text_advance = advance
            self._offset = 0.0
            self._begin_start_pause()
        if not self._timer.isActive():
            self._timer.start()
        return self._offset

    def _handle_tick(self):
        if self._key is None or self._overflow <= 0:
            self.stop()
            return
        host = self._settings_host_getter()
        step = marquee_pixels_per_tick(host)
        gap = marquee_gap_px(host)

        if self._pause > 0:
            self._pause -= 1
        else:
            self._offset += step
            cycle = _wrap_cycle_length(self._text_advance, gap)
            if self._offset >= cycle:
                self._offset -= cycle
        try:
            self._on_tick()
        except RuntimeError:
            self.stop()


class ListMarqueeController(QObject):
    """One controller per QListWidget — animates the active hovered/focused row."""

    _ATTR = "_bbp_list_title_marquee"

    def __init__(self, list_widget: QListWidget):
        super().__init__(list_widget)
        self._list = list_widget

        def _host():
            return marquee_host_widget(self._list)

        self._ticker = _MarqueeTicker(self._repaint_list, _host)
        vp = list_widget.viewport()
        if vp is not None:
            vp.installEventFilter(self)
        list_widget.installEventFilter(self)

    def _repaint_list(self):
        try:
            vp = self._list.viewport()
            key = self._ticker._key
            if key and key[0] == "row":
                item = self._list.item(key[1])
                if item is not None:
                    rect = self._list.visualRect(self._list.indexFromItem(item))
                    if rect.isValid():
                        vp.update(rect)
                        return
            vp.update()
        except RuntimeError:
            self._ticker.stop()

    def offset_for_row(self, row: int, overflow: int, *, text_advance: int = 0) -> float:
        return self._ticker.offset_for(("row", row), overflow, text_advance=text_advance)

    def stop(self):
        self._ticker.stop()

    def eventFilter(self, obj, event):
        if event.type() in (QEvent.Type.Leave, QEvent.Type.Hide):
            self._ticker.stop()
        return False


def list_marquee_controller(list_widget: QListWidget) -> ListMarqueeController:
    attr = ListMarqueeController._ATTR
    ctrl = getattr(list_widget, attr, None)
    if ctrl is None:
        ctrl = ListMarqueeController(list_widget)
        setattr(list_widget, attr, ctrl)
    return ctrl


class ButtonMarqueeController(QObject):
    """Marquee for one nav-style button at a time on a host widget."""

    _ATTR = "_bbp_button_title_marquee"

    def __init__(self, host: QWidget):
        super().__init__(host)
        self._host = host
        self._button = None
        self._ticker = _MarqueeTicker(self._repaint_button, lambda: self._host)

    def _repaint_button(self):
        btn = self._button
        if btn is None:
            return
        try:
            btn.update()
        except RuntimeError:
            self._ticker.stop()

    def scroll_offset(
        self,
        button: QWidget,
        full_text: str,
        max_text_width: int,
        *,
        active: bool,
        font: QFont | None = None,
    ) -> float:
        if not active or not is_title_marquee_enabled(self._host) or max_text_width <= 0:
            if self._button is button:
                self._ticker.stop()
            return 0.0
        f = QFont(font if font is not None else button.font())
        if font is None:
            f.setPixelSize(11)
        metrics = QFontMetrics(f)
        text = str(full_text or "")
        text_advance = metrics.horizontalAdvance(text)
        overflow = max(0, text_advance - max_text_width)
        if overflow <= 0:
            if self._button is button:
                self._ticker.stop()
            return 0.0
        self._button = button
        return self._ticker.offset_for(id(button), overflow, text_advance=text_advance)

    def stop_all(self):
        self._button = None
        self._ticker.stop()


def button_marquee_controller(host: QWidget) -> ButtonMarqueeController:
    attr = ButtonMarqueeController._ATTR
    ctrl = getattr(host, attr, None)
    if ctrl is None:
        ctrl = ButtonMarqueeController(host)
        setattr(host, attr, ctrl)
    return ctrl


def record_nav_button_focus_event(button: QWidget | None, event) -> None:
    """Remember why a nav menu button received focus (used to ignore popup close hand-back)."""
    if button is None or event is None:
        return
    if event.type() == QEvent.Type.FocusIn and isinstance(event, QFocusEvent):
        setattr(button, _NAV_BTN_LAST_FOCUS_REASON_ATTR, event.reason())


def nav_button_marquee_active(button: QWidget, *, loading: bool = False) -> bool:
    if loading:
        return False
    try:
        if button.underMouse():
            return True
        if not button.hasFocus():
            return False
        reason = getattr(button, _NAV_BTN_LAST_FOCUS_REASON_ATTR, None)
        if reason is None:
            return True
        return reason in _NAV_MARQUEE_FOCUS_REASONS_OK
    except RuntimeError:
        return False
