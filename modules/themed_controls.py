"""Theme-aware Qt controls — menu-backed option pickers (same QMenu styling as context menus)."""

from __future__ import annotations

from typing import Any, List, Optional

from PySide6.QtCore import QPoint, QRect, QSize, Qt, Signal, QEvent, QTimer
from PySide6.QtGui import QAction, QActionGroup, QCursor, QKeyEvent, QMouseEvent
from PySide6.QtWidgets import (
    QAbstractItemView,
    QApplication,
    QDialog,
    QListWidget,
    QListWidgetItem,
    QMenu,
    QPushButton,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from modules.keyboard_focus import KeyboardFocusApplication
from modules.themes import menu_stylesheet
from modules.utils import _hex_luminance


_AUTO_SCROLL_MENU_THRESHOLD = 12
_DEFAULT_SCROLL_VISIBLE_ROWS = 8


def apply_themed_menu_combo_palette(combo: "ThemedMenuCombo", palette: dict) -> None:
    if not palette or combo is None:
        return
    combo.apply_palette(palette)


def apply_themed_menu_combo_palettes(root: QWidget, palette: dict) -> None:
    """Store palette on every ThemedMenuCombo under root (menus styled at open time)."""
    if not palette or root is None:
        return
    for combo in root.findChildren(ThemedMenuCombo):
        apply_themed_menu_combo_palette(combo, palette)


def _menu_list_stylesheet(p: dict) -> str:
    """QListWidget popup list — matches IV visualization / mode menus."""
    bg = p.get("bg_main", "#2b2b2b")
    fg = p.get("text_primary", "#e0e0e0")
    accent = p.get("accent", "#4a90e2")
    accent_hover = p.get("accent_hover", accent)
    text_on_accent = "#ffffff" if _hex_luminance(accent) <= 0.5 else "#1e1e1e"
    disabled = p.get("text_disabled", "#666666")
    return f"""
        QListWidget {{
            background-color: {bg};
            color: {fg};
            border: none;
            outline: none;
        }}
        QListWidget::item {{
            padding: 2px 8px;
            border: none;
            border-radius: 2px;
        }}
        QListWidget::item:selected {{
            background-color: {bg};
            color: {accent};
            border: 1px solid {accent};
            border-radius: 2px;
        }}
        QListWidget::item:hover:!selected {{
            background-color: {accent};
            color: {text_on_accent};
        }}
        QListWidget::item:selected:hover {{
            background-color: {bg};
            color: {accent};
            border: 1px solid {accent};
            border-radius: 2px;
        }}
        QListWidget::item:disabled {{
            color: {disabled};
        }}
        QListWidget QScrollBar:vertical {{
            background-color: {bg};
            width: 10px;
            margin: 0px;
            border: none;
        }}
        QListWidget QScrollBar::handle:vertical {{
            background-color: {accent};
            min-height: 24px;
            border-radius: 2px;
            margin: 2px 3px;
        }}
        QListWidget QScrollBar::handle:vertical:hover {{
            background-color: {accent_hover};
            margin: 2px 2px;
            border-radius: 3px;
        }}
        QListWidget QScrollBar::add-line:vertical, QListWidget QScrollBar::sub-line:vertical {{
            height: 0px;
        }}
        QListWidget QScrollBar::add-page:vertical, QListWidget QScrollBar::sub-page:vertical {{
            background: none;
        }}
    """


# Back-compat aliases from the earlier QComboBox-popup experiment.
ThemedComboBox = None  # set after class definition
apply_themed_combobox_palettes = apply_themed_menu_combo_palettes


class ThemedMenuCombo(QWidget):
    """Combo-like control that opens a themed QMenu (accent border, same as context menus)."""

    currentIndexChanged = Signal(int)
    menuAboutToShow = Signal()
    menuClosed = Signal()

    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        self.setObjectName("themedMenuCombo")
        self._entries: List[dict] = []
        self._index = -1
        self._theme_palette: Optional[dict] = None
        self._menu_max_visible_rows: Optional[int] = None
        self._menu_open = False
        self._menu_close_click = False

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        self._trigger = QPushButton(self)
        self._trigger.setObjectName("themedMenuComboTrigger")
        self._trigger.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self._trigger.clicked.connect(self._open_menu)
        self._trigger.installEventFilter(self)
        layout.addWidget(self._trigger)
        self._trigger.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.setFocusProxy(self._trigger)

    def setMenuMaxVisibleRows(self, rows: Optional[int]) -> None:
        """Cap scrollable popup height (IV viz menu style). Also lowers auto-scroll threshold."""
        if rows is not None and rows < 1:
            rows = 1
        self._menu_max_visible_rows = rows

    def apply_palette(self, palette: Optional[dict]) -> None:
        self._theme_palette = dict(palette) if palette else None

    def _resolve_palette(self) -> Optional[dict]:
        if self._theme_palette:
            return self._theme_palette
        dlg = self.window()
        if dlg is not None:
            dlg_name = type(dlg).__name__
            pw = getattr(dlg, "parent_window", None) or getattr(dlg, "_parent_window", None)
            if dlg_name == "SettingsDialog" and pw is not None:
                try:
                    from modules.themes import get_palette_for_settings_dialog
                    return get_palette_for_settings_dialog(pw)
                except Exception:
                    pass
            if dlg_name == "ThemeEditPopup" and hasattr(dlg, "_get_edit_dialog_palette_vars"):
                try:
                    return dlg._get_edit_dialog_palette_vars()
                except Exception:
                    pass
        w: Optional[QWidget] = self
        while w is not None:
            if hasattr(w, "_get_settings_palette"):
                try:
                    return w._get_settings_palette()
                except Exception:
                    pass
            pw = getattr(w, "parent_window", None)
            if pw is not None and hasattr(pw, "get_palette"):
                try:
                    return pw.get_palette()
                except Exception:
                    pass
            if hasattr(w, "get_palette"):
                try:
                    return w.get_palette()
                except Exception:
                    pass
            w = w.parentWidget()
        return None

    def _is_selectable_index(self, index: int) -> bool:
        if index < 0 or index >= len(self._entries):
            return False
        ent = self._entries[index]
        return bool(ent.get("enabled", True))

    def _scrollable_threshold(self) -> int:
        if self._menu_max_visible_rows is not None:
            return self._menu_max_visible_rows
        return _AUTO_SCROLL_MENU_THRESHOLD

    def _visible_row_cap(self) -> int:
        return self._menu_max_visible_rows if self._menu_max_visible_rows is not None else _DEFAULT_SCROLL_VISIBLE_ROWS

    def _update_trigger_text(self) -> None:
        text = self.currentText()
        if not text:
            self._trigger.setText("▾")
            return
        avail = max(40, self._trigger.width() - 28)
        elided = self._trigger.fontMetrics().elidedText(text, Qt.TextElideMode.ElideRight, avail)
        self._trigger.setText(f"{elided}  ▾")

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._update_trigger_text()

    def _begin_menu_session(self) -> None:
        self._menu_close_click = False
        self._menu_open = True
        self.menuAboutToShow.emit()

    def _schedule_clear_menu_open(self) -> None:
        QTimer.singleShot(0, self._deferred_after_menu_close)

    def _deferred_after_menu_close(self) -> None:
        self._menu_open = False
        self._reset_trigger_button_chrome()
        self.menuClosed.emit()

    def _clear_menu_open_flag(self) -> None:
        self._menu_open = False

    def _reset_trigger_button_chrome(self) -> None:
        """Clear stuck :hover/:focus paint on the trigger after a menu popup closes (Qt Windows quirk)."""
        btn = self._trigger
        if btn is None:
            return
        try:
            btn.setProperty("keyboardMenuAnchor", False)
            btn.setProperty("keyboardFocus", False)
            KeyboardFocusApplication._polish_kb(btn)
            if QApplication.focusWidget() is btn:
                btn.clearFocus()
            gp = QCursor.pos()
            top_left = btn.mapToGlobal(QPoint(0, 0))
            if not QRect(top_left, btn.size()).contains(gp):
                QApplication.postEvent(btn, QEvent(QEvent.Type.Leave))
            st = btn.style()
            if st is not None:
                st.unpolish(btn)
                st.polish(btn)
            btn.update()
        except RuntimeError:
            pass

    def _open_menu(self) -> None:
        if not self.isEnabled() or self._menu_open:
            return
        selectable = [i for i in range(len(self._entries)) if self._is_selectable_index(i)]
        if not selectable:
            return
        palette = self._resolve_palette()
        if len(selectable) > self._scrollable_threshold():
            self._open_scrollable_menu(palette)
        else:
            self._open_qmenu(palette)

    def _open_qmenu(self, palette: Optional[dict]) -> None:
        menu = QMenu(self)
        if palette:
            menu.setStyleSheet(menu_stylesheet(palette))
        group = QActionGroup(menu)
        group.setExclusive(True)
        for i, ent in enumerate(self._entries):
            text = ent["text"]
            if not ent.get("enabled", True):
                act = QAction(text, menu)
                act.setEnabled(False)
                menu.addAction(act)
                continue
            act = QAction(text, menu)
            act.setData(ent.get("data"))
            act.setCheckable(True)
            act.setChecked(i == self._index)
            group.addAction(act)
            act.triggered.connect(lambda checked=False, idx=i: self._select_index(idx))
            menu.addAction(act)
        pos = self._trigger.mapToGlobal(QPoint(0, self._trigger.height()))
        self._begin_menu_session()
        try:
            menu.exec(pos)
        finally:
            self._schedule_clear_menu_open()

    def _list_row_height(self, menu_list: QListWidget) -> int:
        try:
            row_hint = menu_list.sizeHintForRow(0)
            if row_hint <= 0:
                row_hint = menu_list.fontMetrics().height() + 8
            return max(18, int(row_hint))
        except Exception:
            return 22

    def _size_menu_list(self, menu_list: QListWidget, *, max_visible_rows: int) -> int:
        row_count = menu_list.count()
        if row_count <= 0:
            return 0
        row_h = self._list_row_height(menu_list)
        visible = min(row_count, max(1, int(max_visible_rows)))
        target_height = (row_h * visible) + (menu_list.frameWidth() * 2) + 2
        menu_list.setMinimumHeight(target_height)
        menu_list.setMaximumHeight(target_height)
        if row_count > visible:
            menu_list.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        else:
            menu_list.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        return target_height

    def _open_scrollable_menu(self, palette: Optional[dict]) -> None:
        p = palette or {}
        bg = p.get("bg_main", "#2b2b2b")
        accent = p.get("accent", "#4a90e2")

        popup = QDialog(self, Qt.WindowType.Popup | Qt.WindowType.FramelessWindowHint)
        popup.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose, True)
        popup.setStyleSheet(f"QDialog {{ background-color: {bg}; border: 1px solid {accent}; border-radius: 4px; }}")

        layout = QVBoxLayout(popup)
        layout.setContentsMargins(2, 2, 2, 2)
        layout.setSpacing(0)

        menu_list = QListWidget(popup)
        menu_list.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        menu_list.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        menu_list.setStyleSheet(_menu_list_stylesheet(p))

        for i, ent in enumerate(self._entries):
            item = QListWidgetItem(ent["text"])
            item.setData(Qt.ItemDataRole.UserRole, i)
            if not ent.get("enabled", True):
                item.setFlags(item.flags() & ~Qt.ItemFlag.ItemIsEnabled & ~Qt.ItemFlag.ItemIsSelectable)
            menu_list.addItem(item)

        if self._index >= 0:
            for row in range(menu_list.count()):
                item = menu_list.item(row)
                if item and item.data(Qt.ItemDataRole.UserRole) == self._index:
                    menu_list.setCurrentRow(row)
                    break

        layout.addWidget(menu_list)

        def _accept_row(row: int) -> None:
            item = menu_list.item(row)
            if item is None:
                return
            idx = item.data(Qt.ItemDataRole.UserRole)
            if idx is None or not self._is_selectable_index(int(idx)):
                return
            self._select_index(int(idx))
            popup.accept()

        def _on_item_clicked(item: QListWidgetItem) -> None:
            if item is None:
                return
            _accept_row(menu_list.row(item))

        def _on_item_activated(item: QListWidgetItem) -> None:
            if item is None:
                return
            _accept_row(menu_list.row(item))

        menu_list.itemClicked.connect(_on_item_clicked)
        menu_list.itemActivated.connect(_on_item_activated)

        visible_cap = self._visible_row_cap()
        list_height = self._size_menu_list(menu_list, max_visible_rows=visible_cap)
        popup.adjustSize()

        menu_width = max(self.width(), self.minimumWidth(), 180)
        popup.setFixedWidth(menu_width)
        frame_h = list_height + layout.contentsMargins().top() + layout.contentsMargins().bottom() + 4
        popup.setFixedHeight(frame_h)

        anchor_below = self._trigger.mapToGlobal(QPoint(0, self._trigger.height()))
        anchor_above = self._trigger.mapToGlobal(QPoint(0, 0))
        menu_x = anchor_below.x()
        menu_y = anchor_below.y() + 2

        screen = QApplication.screenAt(anchor_below)
        if screen is not None:
            geom = screen.availableGeometry()
            max_below = max(120, geom.bottom() - menu_y - 8)
            max_above = max(120, anchor_above.y() - geom.top() - 8)
            if frame_h > max_below and max_above > max_below:
                menu_y = anchor_above.y() - frame_h - 2
                max_fit = max_above
            else:
                max_fit = max_below
            if frame_h > max_fit:
                spare = max_fit - (layout.contentsMargins().top() + layout.contentsMargins().bottom() + 4)
                row_h = self._list_row_height(menu_list)
                fit_rows = max(1, int(spare // row_h))
                list_height = self._size_menu_list(menu_list, max_visible_rows=fit_rows)
                frame_h = list_height + layout.contentsMargins().top() + layout.contentsMargins().bottom() + 4
                popup.setFixedHeight(frame_h)
            if menu_x + menu_width > geom.right():
                menu_x = max(geom.left(), geom.right() - menu_width)
            if menu_x < geom.left():
                menu_x = geom.left()
            if menu_y + frame_h > geom.bottom():
                menu_y = max(geom.top(), geom.bottom() - frame_h)
            if menu_y < geom.top():
                menu_y = geom.top()

        popup.move(menu_x, menu_y)
        if menu_list.currentRow() < 0 and menu_list.count() > 0:
            menu_list.setCurrentRow(0)
        cur = menu_list.currentItem()
        if cur is not None:
            menu_list.scrollToItem(cur, QAbstractItemView.ScrollHint.PositionAtCenter)
        menu_list.setFocus(Qt.FocusReason.PopupFocusReason)
        self._begin_menu_session()
        try:
            popup.exec()
        finally:
            self._schedule_clear_menu_open()

    def _select_index(self, index: int, emit: bool = True) -> None:
        if not self._is_selectable_index(index):
            return
        old = self._index
        self._index = index
        self._update_trigger_text()
        if emit and not self.signalsBlocked() and old != index:
            self.currentIndexChanged.emit(index)

    def eventFilter(self, obj, event):
        if obj is self._trigger:
            if event.type() in (QEvent.Type.MouseButtonPress, QEvent.Type.MouseButtonRelease):
                if isinstance(event, QMouseEvent) and event.button() == Qt.MouseButton.LeftButton:
                    # Same latch as fan account / settings cog: Qt closes the menu on anchor
                    # click, then delivers press+release — swallow both so clicked() won't reopen.
                    if event.type() == QEvent.Type.MouseButtonRelease and self._menu_close_click:
                        self._menu_close_click = False
                        return True
                    if self._menu_open:
                        if event.type() == QEvent.Type.MouseButtonPress:
                            self._menu_close_click = True
                            return True
            if isinstance(event, QKeyEvent) and event.type() == QEvent.Type.KeyPress:
                if (
                    not self._menu_open
                    and event.key() in (Qt.Key.Key_Down, Qt.Key.Key_Space, Qt.Key.Key_Return, Qt.Key.Key_Enter)
                ):
                    self._open_menu()
                    return True
        return super().eventFilter(obj, event)

    def addItem(self, text: str, userData: Any = None) -> None:
        enabled = not (text == "--" and userData is None)
        self._entries.append({"text": text, "data": userData, "enabled": enabled})
        if self._index < 0 and enabled:
            self._index = len(self._entries) - 1
            self._update_trigger_text()

    def addItems(self, texts: List[str]) -> None:
        for text in texts:
            self.addItem(text)

    def clear(self) -> None:
        self._entries.clear()
        self._index = -1
        self._trigger.setText("▾")

    def count(self) -> int:
        return len(self._entries)

    def currentIndex(self) -> int:
        return self._index

    def setCurrentIndex(self, index: int) -> None:
        if index < 0 or index >= len(self._entries):
            return
        self._select_index(index)

    def currentText(self) -> str:
        if self._index < 0 or self._index >= len(self._entries):
            return ""
        return self._entries[self._index]["text"]

    def currentData(self) -> Any:
        if self._index < 0 or self._index >= len(self._entries):
            return None
        return self._entries[self._index].get("data")

    def itemData(self, index: int) -> Any:
        if index < 0 or index >= len(self._entries):
            return None
        return self._entries[index].get("data")

    def findText(self, text: str) -> int:
        for i, ent in enumerate(self._entries):
            if ent["text"] == text:
                return i
        return -1

    def findData(self, data: Any) -> int:
        for i, ent in enumerate(self._entries):
            if ent.get("data") == data:
                return i
        return -1

    def setCurrentText(self, text: str) -> None:
        idx = self.findText(text)
        if idx >= 0:
            self.setCurrentIndex(idx)

    def setFixedHeight(self, h: int) -> None:
        super().setFixedHeight(h)
        if self._trigger is not None:
            self._trigger.setFixedHeight(h)

    def setToolTip(self, tip: str) -> None:
        super().setToolTip(tip)
        if self._trigger is not None:
            self._trigger.setToolTip(tip)

    def setEnabled(self, enabled: bool) -> None:
        super().setEnabled(enabled)
        self._trigger.setEnabled(enabled)

    def setSizePolicy(self, *args) -> None:
        super().setSizePolicy(*args)
        if self._trigger is not None:
            self._trigger.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)

    def sizeHint(self):
        """Prefer full (unelided) label width so layouts don't squash on first show."""
        fm = self._trigger.fontMetrics()
        label = self.currentText() or ""
        # Longest entry wins so switching items (e.g. Battery saver ↔ Balanced) doesn't reflow.
        for ent in self._entries:
            t = str(ent.get("text") or "")
            if t and (not label or fm.horizontalAdvance(t) > fm.horizontalAdvance(label)):
                label = t
        text = f"{label}  ▾" if label else "▾"
        w = fm.horizontalAdvance(text) + 28
        h = max(24, self._trigger.sizeHint().height())
        return QSize(max(80, w), h)

    def minimumSizeHint(self):
        return self.sizeHint()


ThemedComboBox = ThemedMenuCombo
