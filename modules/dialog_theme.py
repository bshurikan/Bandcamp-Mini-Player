"""Shared theme + keyboard focus styling for small QMessageBox popups (not Settings / rich info dialogs)."""

from __future__ import annotations

import sys
import webbrowser
from pathlib import Path
from typing import Callable, Optional, Sequence

from PySide6.QtCore import QEvent, QObject, QPoint, Qt, QTimer
from PySide6.QtGui import QGuiApplication, QIcon, QKeyEvent
from PySide6.QtWidgets import (
    QAbstractSpinBox,
    QApplication,
    QButtonGroup,
    QCheckBox,
    QDialog,
    QDialogButtonBox,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QRadioButton,
    QSizePolicy,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from modules.keyboard_focus import KeyboardFocusApplication, global_keyboard_focus_ring_qss
from modules.utils import _contrasting_border, _hex_luminance, _lighten_hex, progress_bar_groove_background

# When no widget provides get_palette() (e.g. early startup, QMessageBox(None)).
_FALLBACK_PALETTE: dict = {
    "bg_main": "#2b2b2b",
    "text_primary": "#e0e0e0",
    "text_disabled": "#666666",
    "border": "#4a4a4a",
    "accent": "#4a90e2",
    "accent_hover": "#4a90e2",
}


def _startup_album_colors_from_cache(settings: dict) -> Optional[dict]:
    """Best-effort album palette from album_theme_cache.json for pre-main-window dialogs."""
    if (settings or {}).get("theme") != "album":
        return None
    try:
        import json
        from modules.crash_recovery import resolve_app_root

        cache_path = resolve_app_root() / "album_theme_cache.json"
        if not cache_path.is_file():
            return None
        with open(cache_path, "r", encoding="utf-8") as f:
            data = json.load(f)
        if not isinstance(data, dict) or not data:
            return None

        def _slot_palette(entry) -> Optional[dict]:
            if not isinstance(entry, dict):
                return None
            if "saved" in entry or "retrieved" in entry:
                slot = entry.get("saved") or entry.get("retrieved")
                if isinstance(slot, dict) and slot.get("bg_main"):
                    return dict(slot)
                return None
            if entry.get("bg_main"):
                return dict(entry)
            return None

        for key in ("last_url", "last_played_url", "initial_url", "startup_url"):
            url = (settings or {}).get(key)
            if url and url in data:
                pal = _slot_palette(data[url])
                if pal:
                    return pal
        for entry in data.values():
            pal = _slot_palette(entry)
            if pal:
                return pal
    except Exception:
        pass
    return None


def resolve_startup_dialog_palette(settings=None) -> dict:
    """Palette for dialogs shown before the main window (crash recovery, single instance).

    Uses the last saved theme from settings (light, dark, custom, album+cache).
    Falls back to the app default light theme when settings are missing or incomplete.
    """
    settings = dict(settings or {})
    try:
        from modules.themes import LIGHT_THEME, get_current_palette

        album_colors = _startup_album_colors_from_cache(settings)
        theme = settings.get("theme", "light")
        if theme == "album" and not album_colors:
            return dict(get_current_palette({"theme": "light"}))
        p = get_current_palette(
            settings,
            custom_theme_stem=settings.get("custom_theme"),
            album_colors=album_colors,
        )
        if isinstance(p, dict) and p:
            return p
        return dict(LIGHT_THEME)
    except Exception:
        pass
    try:
        from modules.themes import LIGHT_THEME

        return dict(LIGHT_THEME)
    except Exception:
        pass
    return dict(_FALLBACK_PALETTE)


def resolve_palette(parent: Optional[QWidget] = None, msg_box: Optional[QMessageBox] = None) -> dict:
    """Walk parent chain and parent_window hooks for get_palette(); else dark fallback.

    Includes ``_image_viewer_parent_window`` so dialogs parented to the image viewer window
    (e.g. Load album list?) still resolve the main player's theme.
    """
    seen: set[int] = set()

    def _try_widget(w: Optional[QWidget]) -> Optional[dict]:
        if w is None:
            return None
        try:
            wid = id(w)
        except Exception:
            return None
        if wid in seen:
            return None
        seen.add(wid)
        if hasattr(w, "get_palette"):
            try:
                p = w.get_palette()
                if isinstance(p, dict) and p:
                    return p
            except Exception:
                pass
        for attr in ("parent_window", "_parent_window", "_image_viewer_parent_window"):
            try:
                pw = getattr(w, attr, None)
            except Exception:
                pw = None
            if pw is not None and hasattr(pw, "get_palette"):
                try:
                    p = pw.get_palette()
                    if isinstance(p, dict) and p:
                        return p
                except Exception:
                    pass
        return None

    msg_parent = None
    if msg_box is not None:
        try:
            msg_parent = msg_box.parentWidget()
        except Exception:
            msg_parent = None
    for root in (parent, msg_parent):
        w = root
        depth = 0
        while w is not None and depth < 32:
            p = _try_widget(w)
            if p is not None:
                return p
            try:
                w = w.parentWidget()
            except Exception:
                break
            depth += 1
    try:
        from modules.themes import DARK_THEME

        if isinstance(DARK_THEME, dict) and DARK_THEME:
            return dict(DARK_THEME)
    except Exception:
        pass
    return dict(_FALLBACK_PALETTE)


def themed_message_box_stylesheet(p: dict) -> str:
    """QSS for QMessageBox subtree: Settings-style buttons + keyboard-only focus ring."""
    bg_main = p.get("bg_main", "#2b2b2b")
    text_primary = p.get("text_primary", "#e0e0e0")
    border = p.get("border", "#4a4a4a")
    accent = p.get("accent", "#4a90e2")
    accent_hover = p.get("accent_hover", accent)
    text_disabled = p.get("text_disabled", "#666666")
    is_light = _hex_luminance(bg_main) > 0.5
    if is_light:
        bg_btn = "#e8e8e8"
        bg_btn_hover = "#d0d0d0"
        bg_btn_pressed = "#c0c0c0"
        detail_bg = "#ffffff"
        detail_border = "#cccccc"
    else:
        bg_btn = _lighten_hex(bg_main, 0.12)
        bg_btn_hover = _lighten_hex(bg_main, 0.18)
        bg_btn_pressed = _lighten_hex(bg_main, 0.06)
        detail_bg = _lighten_hex(bg_main, 0.08)
        detail_border = border
    kb = global_keyboard_focus_ring_qss(accent)
    return f"""
            QMessageBox {{ background-color: {bg_main}; color: {text_primary}; }}
            QMessageBox QLabel {{ color: {text_primary}; background-color: transparent; }}
            QMessageBox QTextEdit {{
                background-color: {detail_bg};
                color: {text_primary};
                border: 1px solid {detail_border};
                border-radius: 4px;
            }}
            QPushButton:focus {{ outline: none; }}
            QToolButton:focus {{ outline: none; }}
            QMessageBox QPushButton {{
                background-color: {bg_btn};
                color: {text_primary};
                border: 1px solid {border};
                border-radius: 4px;
                padding: 6px 16px;
                min-width: 70px;
            }}
            QMessageBox QPushButton:hover {{
                background-color: {bg_btn_hover};
                border: 1px solid {accent_hover};
            }}
            QMessageBox QPushButton:pressed {{ background-color: {bg_btn_pressed}; }}
            QMessageBox QPushButton:disabled {{ color: {text_disabled}; }}
            QMessageBox QPushButton:hover:focus[keyboardFocus="true"] {{
                background-color: {bg_btn_hover};
                border: 2px solid {accent};
                border-radius: 4px;
            }}
            {kb}
        """


def _themed_bulk_import_frameless_stylesheet(p: dict) -> str:
    """QSS for frameless bulk-import busy panel (no native client area on Windows)."""
    bg_main = p.get("bg_main", "#2b2b2b")
    text_primary = p.get("text_primary", "#e0e0e0")
    accent = p.get("accent", "#4a90e2")
    return f"""
        QDialog#themedBulkImportProgressDialog {{
            background-color: transparent;
        }}
        QFrame#bulkImportChromeFrame {{
            background-color: {bg_main};
            border: 2px solid {accent};
            border-radius: 10px;
        }}
        QFrame#bulkImportChromeFrame QLabel {{
            color: {text_primary};
            font-size: 12px;
            background-color: transparent;
            border: none;
        }}
        QFrame#bulkImportChromeFrame QLabel#bulkImportTitleLabel {{
            color: {text_primary};
            font-size: 13px;
            font-weight: bold;
        }}
    """


class ThemedBulkImportProgressDialog(QDialog):
    """Frameless themed busy panel (title + message only).

    No indeterminate progress bar: bulk import runs on the UI thread, so a bar would not animate.
    A normal framed ``QDialog`` on Windows can leave a **native white client rectangle** under the
    title bar while QStylesheet paints the chrome; ``FramelessWindowHint`` + an inner ``QFrame``
    keeps the whole surface Qt-controlled (same palette family as Import Collection).
    """

    def __init__(self, parent: Optional[QWidget], *, title: str, message: str) -> None:
        super().__init__(parent)
        self.setObjectName("themedBulkImportProgressDialog")
        p = resolve_palette(parent=parent)
        self.setWindowTitle(title)
        self.setModal(True)
        self.setWindowModality(Qt.WindowModality.WindowModal)
        self.setWindowFlags(
            Qt.WindowType.Dialog
            | Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self.setStyleSheet(_themed_bulk_import_frameless_stylesheet(p))
        copy_stays_on_top_from_reference(self, parent)

        self.setFixedWidth(250)
        self.setMinimumHeight(130)

        root = QVBoxLayout(self)
        root.setContentsMargins(14, 14, 14, 14)
        frame = QFrame(self)
        frame.setObjectName("bulkImportChromeFrame")
        frame.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        root.addWidget(frame)

        inner = QVBoxLayout(frame)
        inner.setContentsMargins(16, 16, 16, 16)
        inner.setSpacing(12)
        title_lbl = QLabel(title)
        title_lbl.setObjectName("bulkImportTitleLabel")
        title_lbl.setWordWrap(True)
        title_lbl.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        inner.addWidget(title_lbl)
        self._label = QLabel(message)
        self._label.setWordWrap(True)
        self._label.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        inner.addWidget(self._label)

    def showEvent(self, event):
        super().showEvent(event)
        # Defer: frameless + translucent layout size is often wrong until after the first event-loop tick.
        QTimer.singleShot(0, self.reposition_over_parent)

    def reposition_over_parent(self, *, _retry: int = 0) -> None:
        """Place this dialog over the parent window (global coords). Safe to call again after ``show()``."""
        ref = self.parentWidget()
        if ref is None:
            return
        try:
            _ = self.winId()
            host = ref.window()
            if host is None:
                host = ref
            self.adjustSize()
            w, h = self.width(), self.height()
            if w < 32 or h < 32:
                if _retry < 12:
                    QTimer.singleShot(25, lambda r=_retry: self.reposition_over_parent(_retry=r + 1))
                return
            # mapToGlobal(center) is reliable for QMainWindow / embedded sidebars; frameGeometry() is not.
            center = host.mapToGlobal(host.rect().center())
            x = int(center.x() - w // 2)
            y = int(center.y() - h // 2)
            scr = QGuiApplication.screenAt(center) or QGuiApplication.screenAt(QPoint(x + w // 2, y + h // 2))
            if scr is not None:
                ag = scr.availableGeometry()
                x = max(ag.left(), min(x, ag.right() - w + 1))
                y = max(ag.top(), min(y, ag.bottom() - h + 1))
            self.move(x, y)
            self.raise_()
            self.activateWindow()
        except Exception:
            pass

    def set_status(self, text: str) -> None:
        """Optional: update body text while busy (not used by current import flow)."""
        try:
            self._label.setText(text)
        except Exception:
            pass


def wire_message_box_tab_focus(msg_box: QMessageBox) -> None:
    for btn in msg_box.findChildren(QPushButton):
        try:
            btn.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        except RuntimeError:
            pass


def copy_stays_on_top_from_reference(window: QWidget, reference_window: Optional[QWidget]) -> None:
    """If reference is always-on-top, apply the same hint to ``window`` (QMessageBox, QProgressDialog, etc.)."""
    if reference_window is None:
        return
    try:
        if bool(reference_window.windowFlags() & Qt.WindowType.WindowStaysOnTopHint):
            window.setWindowFlag(Qt.WindowType.WindowStaysOnTopHint, True)
    except Exception:
        pass


def apply_themed_message_box(
    msg_box: QMessageBox,
    *,
    parent: Optional[QWidget] = None,
    palette: Optional[dict] = None,
    strip_standard_icon: bool = True,
) -> None:
    """Apply palette-based QSS and Tab keyboard ring to an existing QMessageBox (any buttons)."""
    p = palette if isinstance(palette, dict) and palette else resolve_palette(parent=parent, msg_box=msg_box)
    msg_box.setStyleSheet(themed_message_box_stylesheet(p))
    if strip_standard_icon:
        try:
            msg_box.setIcon(QMessageBox.Icon.NoIcon)
        except Exception:
            pass
    wire_message_box_tab_focus(msg_box)


def polish_themed_message_box_buttons(
    msg: QMessageBox,
    *,
    center_buttons: bool = False,
    focus_default_after_show: bool = False,
) -> None:
    """Center button row (QMessageBox uses QGridLayout; Win style often ignores setCenterButtons alone).
    Optionally move keyboard focus to the default button once the dialog is shown (Tab order starts there)."""
    if center_buttons:
        bb = msg.findChild(QDialogButtonBox)
        if bb is not None:
            try:
                bb.setCenterButtons(True)
            except Exception:
                pass
            lay = msg.layout()
            if isinstance(lay, QGridLayout):
                try:
                    lay.setAlignment(bb, Qt.AlignmentFlag.AlignHCenter)
                except Exception:
                    pass
            elif isinstance(lay, QVBoxLayout):
                try:
                    lay.setAlignment(bb, Qt.AlignmentFlag.AlignHCenter)
                except Exception:
                    pass
    if focus_default_after_show:
        db = msg.defaultButton()
        if db is not None:

            def _focus() -> None:
                try:
                    db.setFocus(Qt.FocusReason.PopupFocusReason)
                except RuntimeError:
                    pass

            QTimer.singleShot(0, _focus)


def themed_message_box(
    parent: Optional[QWidget],
    icon: QMessageBox.Icon,
    title: str,
    text: str,
    buttons: QMessageBox.StandardButton = QMessageBox.StandardButton.Ok,
    default_button: Optional[QMessageBox.StandardButton] = None,
    *,
    strip_standard_icon: bool = True,
    detailed_text: Optional[str] = None,
    reference_for_top_hint: Optional[QWidget] = None,
    center_buttons: bool = False,
    focus_default_button: bool = False,
) -> QMessageBox.StandardButton:
    """Build, theme, and exec a QMessageBox; returns clicked standard button."""
    msg = QMessageBox(parent)
    try:
        msg.setIcon(icon)
    except Exception:
        pass
    msg.setWindowTitle(title)
    msg.setText(text)
    if detailed_text:
        msg.setDetailedText(detailed_text)
    msg.setStandardButtons(buttons)
    if default_button is not None:
        msg.setDefaultButton(default_button)
    apply_themed_message_box(msg, parent=parent, strip_standard_icon=strip_standard_icon)
    polish_themed_message_box_buttons(
        msg,
        center_buttons=center_buttons,
        focus_default_after_show=focus_default_button,
    )
    ref = reference_for_top_hint if reference_for_top_hint is not None else parent
    copy_stays_on_top_from_reference(msg, ref)
    try:
        msg.setWindowModality(Qt.WindowModality.ApplicationModal)
    except Exception:
        pass
    return msg.exec()


def themed_warning(parent: Optional[QWidget], title: str, text: str) -> QMessageBox.StandardButton:
    return themed_message_box(
        parent,
        QMessageBox.Icon.Warning,
        title,
        text,
        QMessageBox.StandardButton.Ok,
        strip_standard_icon=True,
    )


def themed_information(parent: Optional[QWidget], title: str, text: str) -> QMessageBox.StandardButton:
    return themed_message_box(
        parent,
        QMessageBox.Icon.Information,
        title,
        text,
        QMessageBox.StandardButton.Ok,
        strip_standard_icon=True,
    )


def themed_question(
    parent: Optional[QWidget],
    title: str,
    text: str,
    default_button: QMessageBox.StandardButton = QMessageBox.StandardButton.No,
) -> QMessageBox.StandardButton:
    return themed_message_box(
        parent,
        QMessageBox.Icon.Question,
        title,
        text,
        QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
        default_button=default_button,
        strip_standard_icon=True,
    )


class _TabRevealButtonRingFilter(QObject):
    """Default-focused buttons show no ring until Tab/Backtab (see show_themed_small_ok_dialog)."""

    def __init__(self, dlg: QDialog, buttons: tuple[QPushButton, ...]):
        super().__init__(dlg)
        self._buttons = buttons

    def eventFilter(self, obj, event):
        if event.type() == QEvent.Type.KeyPress and isinstance(event, QKeyEvent):
            if event.key() in (Qt.Key.Key_Tab, Qt.Key.Key_Backtab):
                QTimer.singleShot(0, self._polish_whichever_button_focused)
        return False

    def _polish_whichever_button_focused(self) -> None:
        for b in self._buttons:
            try:
                if b.hasFocus():
                    b.setProperty("keyboardFocus", True)
                    KeyboardFocusApplication._polish_kb(b)
                    return
            except RuntimeError:
                pass


def themed_logout_dialog_stylesheet(p: dict, *, include_line_edit: bool = False) -> str:
    """QSS for fan_logout-style QDialog: accent frame, transparent buttons, QLabel, optional QLineEdit, kb ring."""
    bg_main = p.get("bg_main", "#2b2b2b")
    text_primary = p.get("text_primary", "#e0e0e0")
    accent = p.get("accent", "#4a90e2")
    border = _contrasting_border(bg_main, p.get("border_strong", p.get("border", "#444")))
    kb = global_keyboard_focus_ring_qss(accent)
    is_light = _hex_luminance(bg_main) > 0.5
    if is_light:
        le_bg = "#ffffff"
        le_brd = "#cccccc"
        cb_bg_btn = "#e8e8e8"
    else:
        le_bg = _lighten_hex(bg_main, 0.08)
        le_brd = p.get("border", "#4a4a4a")
        cb_bg_btn = _lighten_hex(bg_main, 0.12)
    control_border_cb = progress_bar_groove_background(bg_main, accent)
    # Match SettingsDialog / _themed_radio_spin_supplement_qss so QCheckBox is visible on light & dark album themes.
    checkbox_block = f"""
        QCheckBox {{
            color: {text_primary};
            background-color: transparent;
            font-size: 11px;
            spacing: 6px;
        }}
        QCheckBox:focus {{ outline: none; }}
        QCheckBox::indicator {{
            width: 16px;
            height: 16px;
            background-color: {cb_bg_btn};
            border: 1px solid {control_border_cb};
            border-radius: 3px;
        }}
        QCheckBox::indicator:checked {{
            background-color: {accent};
            border: 1px solid {accent};
        }}
        QCheckBox::indicator:disabled {{
            background-color: {cb_bg_btn};
            border: 1px solid {control_border_cb};
        }}
    """
    line_block = ""
    if include_line_edit:
        line_block = f"""
        QLineEdit {{
            background-color: {le_bg};
            color: {text_primary};
            border: 1px solid {le_brd};
            border-radius: 4px;
            padding: 6px;
        }}
        QLineEdit:focus {{ outline: none; border: 1px solid {accent}; }}
        """
    return f"""
        QDialog {{
            background-color: {bg_main};
            border: 1px solid {accent};
            border-radius: 8px;
        }}
        QPushButton:focus {{ outline: none; }}
        QToolButton:focus {{ outline: none; }}
        QPushButton {{
            background-color: transparent;
            color: {text_primary};
            border: 1px solid {border};
            border-radius: 4px;
            padding: 6px 12px;
        }}
        QPushButton:hover {{
            border: 1px solid {accent};
            color: {accent};
        }}
        QPushButton:hover:focus[keyboardFocus="true"] {{
            background-color: transparent;
            border: 2px solid {accent};
            border-radius: 4px;
            color: {accent};
        }}
        QLabel {{ color: {text_primary}; font-size: 11px; background-color: transparent; border: none; }}
        QLabel#themedDialogDetailLabel {{ color: {p.get("text_secondary", text_primary)}; font-size: 11px; }}
        {checkbox_block}
        {line_block}
        {kb}
    """


def themed_inset_scroll_panel_stylesheet(p: dict) -> str:
    """QSS for inset scroll panels inside themed_logout_dialog-style QDialogs (Settings-style viewport + bg_btn well)."""
    bg_main = p.get("bg_main", "#2b2b2b")
    accent = p.get("accent", "#4a90e2")
    accent_hover = p.get("accent_hover", accent)
    control_border = progress_bar_groove_background(bg_main, accent)
    is_light = _hex_luminance(bg_main) > 0.5
    if is_light:
        well_bg = "#e8e8e8"
    else:
        well_bg = _lighten_hex(bg_main, 0.12)
    scroll_handle = accent
    return f"""
        QScrollArea#updateReleaseNotesScroll {{
            border: none;
            background-color: {bg_main};
        }}
        QScrollArea#updateReleaseNotesScroll::viewport {{
            background-color: {bg_main};
        }}
        QFrame#updateReleaseNotesWell {{
            background-color: {well_bg};
            border: 1px solid {control_border};
            border-radius: 6px;
        }}
        QScrollArea#updateReleaseNotesScroll QScrollBar:vertical {{
            background-color: {bg_main};
            width: 10px;
            margin: 0px;
            border: none;
        }}
        QScrollArea#updateReleaseNotesScroll QScrollBar::handle:vertical {{
            background-color: {scroll_handle};
            min-height: 24px;
            border-radius: 2px;
            margin: 2px 3px;
        }}
        QScrollArea#updateReleaseNotesScroll QScrollBar::handle:vertical:hover {{
            background-color: {accent_hover};
            margin: 2px 2px;
            border-radius: 3px;
        }}
        QScrollArea#updateReleaseNotesScroll QScrollBar::handle:vertical:pressed {{
            background-color: {scroll_handle};
        }}
        QScrollArea#updateReleaseNotesScroll QScrollBar::add-line:vertical,
        QScrollArea#updateReleaseNotesScroll QScrollBar::sub-line:vertical {{
            height: 0px;
        }}
        QScrollArea#updateReleaseNotesScroll QScrollBar::add-page:vertical,
        QScrollArea#updateReleaseNotesScroll QScrollBar::sub-page:vertical {{
            background: none;
        }}
    """


def _install_logout_dialog_button_ring_filters(dlg: QDialog, buttons: Sequence[QPushButton]) -> None:
    if not buttons:
        return
    t = tuple(buttons)
    filt = _TabRevealButtonRingFilter(dlg, t)
    dlg.installEventFilter(filt)
    for b in t:
        b.installEventFilter(filt)


def wire_dialog_pushbutton_keyboard_focus(root: Optional[QWidget]) -> None:
    """StrongFocus on all QPushButton descendants (Tab ring via KeyboardFocusApplication)."""
    if root is None:
        return
    for btn in root.findChildren(QPushButton):
        try:
            btn.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        except RuntimeError:
            pass


THEMED_COMPACT_DIALOG_WIDTH = 280


def apply_compact_wrapped_dialog_label(
    label: QLabel,
    content_width: int = THEMED_COMPACT_DIALOG_WIDTH,
) -> None:
    """Word-wrap body text at the same width as Import Collection progress / choice dialogs."""
    wrap_w = max(180, int(content_width) - 32)
    label.setWordWrap(True)
    label.setMaximumWidth(wrap_w)
    label.setAlignment(Qt.AlignmentFlag.AlignTop | Qt.AlignmentFlag.AlignLeft)
    label.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Minimum)
    label.setFocusPolicy(Qt.FocusPolicy.NoFocus)


def show_themed_small_ok_dialog(
    parent: Optional[QWidget],
    title: str,
    message: str,
    *,
    ok_text: str = "OK",
    content_width: int = THEMED_COMPACT_DIALOG_WIDTH,
) -> None:
    """Small modal QDialog: same chrome as fan logout (accent frame, transparent OK centered, keyboard focus ring)."""
    p = resolve_palette(parent=parent)
    dlg = QDialog(parent)
    dlg.setWindowTitle(title)
    dlg.setModal(True)
    dlg.setWindowFlags(dlg.windowFlags() | Qt.WindowType.WindowStaysOnTopHint)
    dlg.setStyleSheet(themed_logout_dialog_stylesheet(p, include_line_edit=False))
    copy_stays_on_top_from_reference(dlg, parent)
    dlg.setMinimumWidth(int(content_width))
    layout = QVBoxLayout(dlg)
    layout.setSpacing(12)
    layout.setContentsMargins(16, 16, 16, 16)
    msg = QLabel(message)
    apply_compact_wrapped_dialog_label(msg, content_width)
    layout.addWidget(msg)
    btn_layout = QHBoxLayout()
    btn_layout.addStretch()
    ok_btn = QPushButton(ok_text)
    ok_btn.setDefault(True)
    ok_btn.setAutoDefault(True)
    ok_btn.clicked.connect(dlg.accept)
    btn_layout.addWidget(ok_btn)
    btn_layout.addStretch()
    layout.addLayout(btn_layout)
    wire_dialog_pushbutton_keyboard_focus(dlg)
    _install_logout_dialog_button_ring_filters(dlg, (ok_btn,))
    dlg.exec()


def show_enrich_completion_ok_dialog(
    parent: Optional[QWidget],
    title: str,
    message: str,
    *,
    show_completion: bool,
    on_show_completion_changed: Callable[[bool], None],
    ok_text: str = "OK",
    content_width: int = THEMED_COMPACT_DIALOG_WIDTH,
) -> None:
    """Success summary for enrich runs; optional *Don't show this again* (persists on toggle)."""
    p = resolve_palette(parent=parent)
    dlg = QDialog(parent)
    dlg.setWindowTitle(title)
    dlg.setModal(True)
    dlg.setWindowFlags(dlg.windowFlags() | Qt.WindowType.WindowStaysOnTopHint)
    dlg.setStyleSheet(themed_logout_dialog_stylesheet(p, include_line_edit=False))
    copy_stays_on_top_from_reference(dlg, parent)
    dlg.setMinimumWidth(int(content_width))
    layout = QVBoxLayout(dlg)
    layout.setSpacing(12)
    layout.setContentsMargins(16, 16, 16, 16)
    msg = QLabel(message)
    apply_compact_wrapped_dialog_label(msg, content_width)
    layout.addWidget(msg)
    dont_show_cb = QCheckBox("Don\u2019t show this again")
    dont_show_cb.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
    layout.addWidget(dont_show_cb)

    def _on_dont_show_toggled(checked: bool) -> None:
        try:
            on_show_completion_changed(not bool(checked))
        except Exception:
            pass

    dont_show_cb.toggled.connect(_on_dont_show_toggled)
    dont_show_cb.blockSignals(True)
    dont_show_cb.setChecked(not bool(show_completion))
    dont_show_cb.blockSignals(False)

    btn_layout = QHBoxLayout()
    btn_layout.addStretch()
    ok_btn = QPushButton(ok_text)
    ok_btn.setDefault(True)
    ok_btn.setAutoDefault(True)
    ok_btn.clicked.connect(dlg.accept)
    btn_layout.addWidget(ok_btn)
    btn_layout.addStretch()
    layout.addLayout(btn_layout)
    wire_dialog_pushbutton_keyboard_focus(dlg)
    _install_logout_dialog_button_ring_filters(dlg, (ok_btn, dont_show_cb))
    dlg.exec()


def show_themed_headline_ok_dialog(
    parent: Optional[QWidget],
    title: str,
    body: str,
    *,
    ok_text: str = "OK",
    body_is_rich_text: bool = False,
    position_dialog: Optional[Callable[[QDialog], None]] = None,
) -> None:
    """Accent-frame modal: bold headline + body + centered OK + Tab-reveal focus ring (same pattern as About Beni's Bandcamp Player)."""
    p = resolve_palette(parent=parent)
    text_primary = p.get("text_primary", "#e0e0e0")
    link_color = p.get("accent", "#4a9eff")
    dlg = QDialog(parent)
    dlg.setWindowTitle(title)
    dlg.setModal(True)
    dlg.setWindowFlags(dlg.windowFlags() | Qt.WindowType.WindowStaysOnTopHint)
    dlg.setStyleSheet(themed_logout_dialog_stylesheet(p, include_line_edit=False))
    layout = QVBoxLayout(dlg)
    layout.setSpacing(12)
    layout.setContentsMargins(16, 16, 16, 16)
    title_lbl = QLabel(title)
    title_lbl.setStyleSheet(
        f"QLabel {{ color: {text_primary}; font-size: 13px; font-weight: bold; "
        f"background-color: transparent; border: none; }}"
    )
    title_lbl.setWordWrap(True)
    title_lbl.setFocusPolicy(Qt.FocusPolicy.NoFocus)
    layout.addWidget(title_lbl)
    msg_label = QLabel()
    msg_label.setWordWrap(True)
    msg_label.setFocusPolicy(Qt.FocusPolicy.NoFocus)
    if body_is_rich_text:
        styled = (
            f'<html><head><style>'
            f'body {{ color: {text_primary}; font-size: 12px; line-height: 1.4; margin: 0; }} '
            f'a {{ color: {link_color}; text-decoration: underline; }}'
            f'</style></head><body>{body}</body></html>'
        )
        msg_label.setText(styled)
        msg_label.setTextFormat(Qt.TextFormat.RichText)
        msg_label.setOpenExternalLinks(True)
        msg_label.setTextInteractionFlags(
            Qt.TextInteractionFlag.TextSelectableByMouse
            | Qt.TextInteractionFlag.LinksAccessibleByMouse
        )
    else:
        msg_label.setText(body)
    layout.addWidget(msg_label)
    btn_layout = QHBoxLayout()
    btn_layout.addStretch()
    ok_btn = QPushButton(ok_text)
    ok_btn.setDefault(True)
    ok_btn.setAutoDefault(True)
    ok_btn.clicked.connect(dlg.accept)
    btn_layout.addWidget(ok_btn)
    btn_layout.addStretch()
    layout.addLayout(btn_layout)
    wire_dialog_pushbutton_keyboard_focus(dlg)
    _install_logout_dialog_button_ring_filters(dlg, (ok_btn,))
    if position_dialog is not None:
        try:
            position_dialog(dlg)
        except Exception:
            pass
    dlg.exec()


def show_themed_multi_button_dialog(
    parent: Optional[QWidget],
    title: str,
    body: str,
    *,
    detail: Optional[str] = None,
    extra_widget: Optional[QWidget] = None,
    button_labels: Sequence[str],
    default_index: int = 0,
    reject_equals_index: Optional[int] = None,
    content_width: Optional[int] = None,
) -> int:
    """Logout-style QDialog with N horizontal buttons. Returns clicked index, or ``reject_equals_index`` / -1 on reject/Esc.

    When ``content_width`` is set, the dialog uses the same compact accent-frame chrome as
    ``show_themed_small_ok_dialog`` (fixed minimum width, wrapped body text).
    """
    if not button_labels:
        return -1
    p = resolve_palette(parent=parent)
    dlg = QDialog(parent)
    dlg.setWindowTitle(title)
    dlg.setModal(True)
    dlg.setWindowFlags(dlg.windowFlags() | Qt.WindowType.WindowStaysOnTopHint)
    dlg.setStyleSheet(themed_logout_dialog_stylesheet(p, include_line_edit=False))
    if content_width is not None:
        copy_stays_on_top_from_reference(dlg, parent)
        dlg.setMinimumWidth(int(content_width))
    layout = QVBoxLayout(dlg)
    layout.setSpacing(12)
    layout.setContentsMargins(16, 16, 16, 16)
    main = QLabel(body)
    if content_width is not None:
        apply_compact_wrapped_dialog_label(main, content_width)
    else:
        main.setWordWrap(True)
        main.setFocusPolicy(Qt.FocusPolicy.NoFocus)
    layout.addWidget(main)
    if detail:
        sub = QLabel(detail)
        sub.setObjectName("themedDialogDetailLabel")
        sub.setWordWrap(True)
        sub.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        layout.addWidget(sub)
    if extra_widget is not None:
        layout.addWidget(extra_widget)
    chosen: list[int] = [-1]

    def _accept_with(i: int) -> None:
        chosen[0] = i
        dlg.accept()

    row = QHBoxLayout()
    row.addStretch()
    buttons: list[QPushButton] = []
    for i, lab in enumerate(button_labels):
        b = QPushButton(lab)
        b.clicked.connect(lambda _checked=False, idx=i: _accept_with(idx))
        buttons.append(b)
        row.addWidget(b)
    row.addStretch()
    layout.addLayout(row)
    di = max(0, min(int(default_index), len(buttons) - 1))
    for b in buttons:
        b.setDefault(False)
        b.setAutoDefault(False)
    buttons[di].setDefault(True)
    buttons[di].setAutoDefault(True)
    wire_dialog_pushbutton_keyboard_focus(dlg)
    _install_logout_dialog_button_ring_filters(dlg, buttons)
    if dlg.exec() != QDialog.DialogCode.Accepted:
        return int(reject_equals_index) if reject_equals_index is not None else -1
    return int(chosen[0])


def show_themed_yes_no_dialog(
    parent: Optional[QWidget],
    title: str,
    body: str,
    *,
    default_no: bool = True,
) -> bool:
    """Yes / No in logout style. Esc maps to No when ``default_no`` is True (same as QMessageBox default)."""
    esc_idx = 1 if default_no else 0
    idx = show_themed_multi_button_dialog(
        parent,
        title,
        body,
        button_labels=("Yes", "No"),
        default_index=1 if default_no else 0,
        reject_equals_index=esc_idx,
    )
    return idx == 0


def _clamp_dialog_to_screen(dlg: QDialog, desired_x: int, desired_y: int) -> None:
    margin = 8
    try:
        screen = None
        wh = dlg.windowHandle()
        if wh is not None:
            screen = wh.screen()
        if screen is None:
            screen = QGuiApplication.primaryScreen()
        if screen is None:
            dlg.move(desired_x, desired_y)
            return
        avail = screen.availableGeometry()
        min_x = avail.left() + margin
        max_x = avail.right() - margin - dlg.width()
        min_y = avail.top() + margin
        max_y = avail.bottom() - margin - dlg.height()
        dlg.move(
            max(min_x, min(desired_x, max_x)),
            max(min_y, min(desired_y, max_y)),
        )
    except Exception:
        dlg.move(desired_x, desired_y)


def _find_main_window_hwnd_for_pid(pid: int) -> Optional[int]:
    """Best-effort: largest visible top-level HWND owned by *pid* (Windows only)."""
    if sys.platform != "win32" or not pid:
        return None
    try:
        import ctypes
        from ctypes import wintypes

        user32 = ctypes.windll.user32
        GW_OWNER = 4
        best_hwnd = None
        best_area = 0
        target_pid = int(pid)

        @ctypes.WINFUNCTYPE(ctypes.c_bool, wintypes.HWND, wintypes.LPARAM)
        def _enum(hwnd, _lparam):
            nonlocal best_hwnd, best_area
            if not user32.IsWindowVisible(hwnd):
                return True
            if user32.GetWindow(hwnd, GW_OWNER):
                return True
            proc = wintypes.DWORD()
            user32.GetWindowThreadProcessId(hwnd, ctypes.byref(proc))
            if int(proc.value) != target_pid:
                return True
            rect = wintypes.RECT()
            if not user32.GetWindowRect(hwnd, ctypes.byref(rect)):
                return True
            w = rect.right - rect.left
            h = rect.bottom - rect.top
            if w < 80 or h < 80:
                return True
            area = w * h
            if area > best_area:
                best_area = area
                best_hwnd = int(hwnd)
            return True

        user32.EnumWindows(_enum, 0)
        return best_hwnd
    except Exception:
        return None


def position_dialog_over_process_window(dlg: QDialog, pid: Optional[int]) -> None:
    """Center *dlg* on the other app instance's main window when possible."""
    try:
        dlg.adjustSize()
        hwnd = _find_main_window_hwnd_for_pid(int(pid)) if pid else None
        if hwnd and sys.platform == "win32":
            import ctypes
            from ctypes import wintypes

            rect = wintypes.RECT()
            if ctypes.windll.user32.GetWindowRect(hwnd, ctypes.byref(rect)):
                cx = (rect.left + rect.right) // 2
                cy = (rect.top + rect.bottom) // 2
                desired_x = int(cx - (dlg.width() / 2))
                desired_y = int(cy - (dlg.height() / 2))
                _clamp_dialog_to_screen(dlg, desired_x, desired_y)
                return
        screen = QGuiApplication.primaryScreen()
        if screen is not None:
            avail = screen.availableGeometry()
            desired_x = int(avail.center().x() - (dlg.width() / 2))
            desired_y = int(avail.center().y() - (dlg.height() / 2))
            _clamp_dialog_to_screen(dlg, desired_x, desired_y)
    except Exception:
        pass


def show_replace_instance_confirm_dialog(settings, *, other_pid: Optional[int] = None) -> bool:
    """Theme-aware Yes/No for second-instance launch. Returns True to replace the running instance."""
    p = resolve_startup_dialog_palette(settings)
    text_primary = p.get("text_primary", "#e0e0e0")
    text_secondary = p.get("text_secondary", text_primary)
    dlg = QDialog(None)
    dlg.setWindowTitle("Beni's Bandcamp Player")
    dlg.setModal(True)
    dlg.setWindowFlags(
        dlg.windowFlags()
        | Qt.WindowType.WindowStaysOnTopHint
        | Qt.WindowType.Dialog
    )
    dlg.setStyleSheet(themed_logout_dialog_stylesheet(p, include_line_edit=False))
    layout = QVBoxLayout(dlg)
    layout.setSpacing(12)
    layout.setContentsMargins(16, 16, 16, 16)
    title = QLabel("Another instance is already running")
    title.setStyleSheet(
        f"QLabel {{ color: {text_primary}; font-size: 13px; font-weight: bold; "
        f"background-color: transparent; border: none; }}"
    )
    title.setWordWrap(True)
    title.setFocusPolicy(Qt.FocusPolicy.NoFocus)
    layout.addWidget(title)
    msg = QLabel(
        "Replace the existing window with this one? "
        "The other instance will close so fan menu and playback stay in sync."
    )
    msg.setStyleSheet(
        f"QLabel {{ color: {text_secondary}; font-size: 11px; "
        f"background-color: transparent; border: none; }}"
    )
    msg.setWordWrap(True)
    msg.setFocusPolicy(Qt.FocusPolicy.NoFocus)
    layout.addWidget(msg)
    btn_layout = QHBoxLayout()
    btn_layout.addStretch()
    yes_btn = QPushButton("Yes")
    no_btn = QPushButton("No")
    no_btn.setDefault(True)
    no_btn.setAutoDefault(True)
    yes_btn.setDefault(False)
    yes_btn.setAutoDefault(False)
    no_btn.clicked.connect(dlg.reject)
    yes_btn.clicked.connect(dlg.accept)
    btn_layout.addWidget(yes_btn)
    btn_layout.addWidget(no_btn)
    btn_layout.addStretch()
    layout.addLayout(btn_layout)
    wire_dialog_pushbutton_keyboard_focus(dlg)
    _install_logout_dialog_button_ring_filters(dlg, (yes_btn, no_btn))
    position_dialog_over_process_window(dlg, other_pid)
    no_btn.setFocus(Qt.FocusReason.ActiveWindowFocusReason)
    try:
        dlg.raise_()
        dlg.activateWindow()
    except Exception:
        pass
    return dlg.exec() == QDialog.DialogCode.Accepted


_CRASH_RECOVERY_INSTRUCTIONS_HTML = """
<p>
Press <b>Continue</b> to carry on like nothing happened, or if the issue persists you can
<br><b>Reset settings</b> to apply defaults (renames settings.json and backups).
</p>

<p>
Use <b>Copy report</b> and <b>Report issue</b> to submit the issue on GitHub so it can be addressed <br>(your feedback is appreciated).
</p>
"""


def _crash_recovery_code_well(text: str, p: dict) -> QFrame:
    """Monospace inset panel for crash summary / traceback."""
    frame = QFrame()
    frame.setObjectName("crashRecoveryCodeWell")
    border = p.get("border_subtle", p.get("border", "#555555"))
    text_secondary = p.get("text_secondary", p.get("text_primary", "#e0e0e0"))
    if _hex_luminance(p.get("bg_main", "#2b2b2b")) > 0.5:
        well_bg = "rgba(0, 0, 0, 0.06)"
    else:
        well_bg = "rgba(0, 0, 0, 0.32)"
    frame.setStyleSheet(
        f"QFrame#crashRecoveryCodeWell {{"
        f"background-color: {well_bg};"
        f"border: 1px solid {border};"
        f"border-radius: 6px;"
        f"}}"
    )
    inner = QVBoxLayout(frame)
    inner.setContentsMargins(10, 8, 10, 8)
    lbl = QLabel(text)
    lbl.setWordWrap(True)
    lbl.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
    lbl.setFocusPolicy(Qt.FocusPolicy.NoFocus)
    lbl.setStyleSheet(
        f"QLabel {{ color: {text_secondary}; font-family: Consolas, 'Cascadia Mono', monospace; "
        f"font-size: 10px; background-color: transparent; border: none; }}"
    )
    inner.addWidget(lbl)
    return frame


def _show_crash_recovery_dialog_flash(parent: QWidget, message: str, p: dict, *, ms: int = 1700) -> None:
    """Semi-transparent overlay centered on the dialog with a short confirmation message."""
    overlay = QFrame(parent)
    overlay.setObjectName("crashRecoveryFlashOverlay")
    overlay.setGeometry(parent.rect())
    overlay.setStyleSheet(
        "QFrame#crashRecoveryFlashOverlay { background-color: rgba(0, 0, 0, 0.58); border: none; }"
    )
    bg_main = p.get("bg_main", "#2b2b2b")
    accent = p.get("accent", "#4a90e2")
    text_primary = p.get("text_primary", "#e0e0e0")
    outer = QVBoxLayout(overlay)
    outer.setContentsMargins(0, 0, 0, 0)
    outer.addStretch()
    row = QHBoxLayout()
    row.addStretch()
    card = QFrame()
    card.setObjectName("crashRecoveryFlashCard")
    card.setStyleSheet(
        f"QFrame#crashRecoveryFlashCard {{"
        f"background-color: {bg_main};"
        f"border: 2px solid {accent};"
        f"border-radius: 8px;"
        f"}}"
        f"QLabel {{ color: {text_primary}; font-size: 14px; font-weight: bold; "
        f"background-color: transparent; border: none; padding: 18px 28px; }}"
    )
    card_layout = QVBoxLayout(card)
    card_layout.setContentsMargins(0, 0, 0, 0)
    card_lbl = QLabel(message)
    card_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
    card_lbl.setFocusPolicy(Qt.FocusPolicy.NoFocus)
    card_layout.addWidget(card_lbl)
    row.addWidget(card)
    row.addStretch()
    outer.addLayout(row)
    outer.addStretch()
    overlay.show()
    overlay.raise_()
    try:
        QApplication.processEvents()
    except Exception:
        pass

    def _sync_geometry() -> None:
        try:
            overlay.setGeometry(0, 0, parent.width(), parent.height())
        except RuntimeError:
            pass

    _sync_geometry()

    class _ResizeForwarder(QObject):
        def eventFilter(self, obj, event):  # noqa: N802
            if event.type() == QEvent.Type.Resize:
                _sync_geometry()
            return False

    forwarder = _ResizeForwarder(overlay)
    parent.installEventFilter(forwarder)
    overlay._resize_forwarder = forwarder  # keep alive

    def _hide() -> None:
        try:
            parent.removeEventFilter(forwarder)
        except Exception:
            pass
        try:
            overlay.deleteLater()
        except RuntimeError:
            pass

    QTimer.singleShot(ms, _hide)


_SAFE_MODE_LAUNCH_INSTRUCTIONS_HTML = """
<p>
<b>Safe mode is now enabled in the startup profile.</b></p>
<p>Hardware acceleration is disabled to avoid issues with
incompatible GPU drivers causing crashes or high CPU use.
</p>
<p><b>What to know:</b></p>
<ul>
<li>You can now launch <b>Beni's Bandcamp Player.exe</b> normally (safe mode is enabled in the settings).</li>
<li>GPU Shader effects are unavailable in Image Viewer while in safe mode.</li>
<li>Safe mode can be turned off in <b>Settings &gt; Advanced</b>.</li>
<li>For better battery life on this PC, choose <b>Use Battery saver performance</b> below.</li>
</ul>
<p>
Stay safe,<br>
Beni's Safe Mode Committee
</p>
"""

SAFE_MODE_DIALOG_GOT_IT = 0
SAFE_MODE_DIALOG_BATTERY = 1


def show_safe_mode_launch_dialog(settings) -> int:
    """Explain persisted safe mode after Launch_Safe_Mode.bat (pre-main-window)."""
    p = resolve_startup_dialog_palette(settings)
    text_primary = p.get("text_primary", "#e0e0e0")
    text_secondary = p.get("text_secondary", text_primary)

    def _resolve_app_icon() -> Optional[QIcon]:
        try:
            if getattr(sys, "frozen", False):
                root = Path(sys.executable).resolve().parent
            else:
                root = Path(__file__).resolve().parent.parent
            for path in (root / "Logo" / "icon.ico", root / "icon.ico"):
                if path.is_file():
                    return QIcon(str(path))
        except Exception:
            pass
        return None

    dlg = QDialog(None)
    dlg.setWindowTitle("Beni's Bandcamp Player - Safe Mode")
    dlg.setModal(True)
    dlg.setMinimumWidth(520)
    dlg.setWindowFlags(
        dlg.windowFlags()
        | Qt.WindowType.WindowStaysOnTopHint
        | Qt.WindowType.Dialog
    )
    icon = _resolve_app_icon()
    if icon is not None and not icon.isNull():
        dlg.setWindowIcon(icon)
    dlg.setStyleSheet(themed_logout_dialog_stylesheet(p, include_line_edit=False))
    layout = QVBoxLayout(dlg)
    layout.setSpacing(12)
    layout.setContentsMargins(16, 16, 16, 16)

    headline = QLabel("App Started in Safe Mode")
    headline.setStyleSheet(
        f"QLabel {{ color: {text_primary}; font-size: 13px; font-weight: bold; "
        f"background-color: transparent; border: none; }}"
    )
    headline.setWordWrap(True)
    headline.setFocusPolicy(Qt.FocusPolicy.NoFocus)
    layout.addWidget(headline)

    instructions = QLabel(_SAFE_MODE_LAUNCH_INSTRUCTIONS_HTML)
    instructions.setTextFormat(Qt.TextFormat.RichText)
    instructions.setWordWrap(True)
    instructions.setFocusPolicy(Qt.FocusPolicy.NoFocus)
    instructions.setStyleSheet(
        f"QLabel {{ color: {text_secondary}; font-size: 11px; "
        f"background-color: transparent; border: none; }}"
    )
    layout.addWidget(instructions)

    chosen: list[int] = [SAFE_MODE_DIALOG_GOT_IT]

    def _finish(action: int) -> None:
        chosen[0] = action
        dlg.accept()

    btn_row = QHBoxLayout()
    btn_row.addStretch()
    battery_btn = QPushButton("Use Battery saver performance")
    ok_btn = QPushButton("Got it")
    btn_row.addWidget(battery_btn)
    btn_row.addWidget(ok_btn)
    btn_row.addStretch()
    layout.addLayout(btn_row)

    ok_btn.setDefault(True)
    ok_btn.setAutoDefault(True)
    battery_btn.setDefault(False)
    battery_btn.setAutoDefault(False)
    ok_btn.clicked.connect(lambda: _finish(SAFE_MODE_DIALOG_GOT_IT))
    battery_btn.clicked.connect(lambda: _finish(SAFE_MODE_DIALOG_BATTERY))

    wire_dialog_pushbutton_keyboard_focus(dlg)
    _install_logout_dialog_button_ring_filters(dlg, (battery_btn, ok_btn))
    ok_btn.setFocus(Qt.FocusReason.ActiveWindowFocusReason)
    try:
        dlg.raise_()
        dlg.activateWindow()
    except Exception:
        pass
    dlg.exec()
    return int(chosen[0])


def show_crash_recovery_dialog(
    settings,
    *,
    session_headline: str,
    crash_summary: str,
    traceback: Optional[str] = None,
    report_text: str = "",
    issues_url: str = "",
) -> int:
    """Recovery prompt before main window init. Returns crash_recovery.RECOVERY_*."""
    from modules import crash_recovery as _cr

    p = resolve_startup_dialog_palette(settings)
    text_primary = p.get("text_primary", "#e0e0e0")
    text_secondary = p.get("text_secondary", text_primary)

    def _resolve_app_icon() -> Optional[QIcon]:
        try:
            if getattr(sys, "frozen", False):
                root = Path(sys.executable).resolve().parent
            else:
                root = Path(__file__).resolve().parent.parent
            for path in (root / "Logo" / "icon.ico", root / "icon.ico"):
                if path.is_file():
                    return QIcon(str(path))
        except Exception:
            pass
        return None

    def _flash(message: str) -> None:
        _show_crash_recovery_dialog_flash(dlg, message, p)

    dlg = QDialog(None)
    dlg.setWindowTitle("Beni's Bandcamp Player")
    dlg.setModal(True)
    dlg.setMinimumWidth(520)
    dlg.setWindowFlags(
        dlg.windowFlags()
        | Qt.WindowType.WindowStaysOnTopHint
        | Qt.WindowType.Dialog
    )
    icon = _resolve_app_icon()
    if icon is not None and not icon.isNull():
        dlg.setWindowIcon(icon)
    dlg.setStyleSheet(themed_logout_dialog_stylesheet(p, include_line_edit=False))
    layout = QVBoxLayout(dlg)
    layout.setSpacing(12)
    layout.setContentsMargins(16, 16, 16, 16)

    headline = QLabel(session_headline)
    headline.setStyleSheet(
        f"QLabel {{ color: {text_primary}; font-size: 13px; font-weight: bold; "
        f"background-color: transparent; border: none; }}"
    )
    headline.setWordWrap(True)
    headline.setFocusPolicy(Qt.FocusPolicy.NoFocus)
    layout.addWidget(headline)

    instructions = QLabel(_CRASH_RECOVERY_INSTRUCTIONS_HTML)
    instructions.setTextFormat(Qt.TextFormat.RichText)
    instructions.setWordWrap(True)
    instructions.setFocusPolicy(Qt.FocusPolicy.NoFocus)
    instructions.setStyleSheet(
        f"QLabel {{ color: {text_secondary}; font-size: 11px; "
        f"background-color: transparent; border: none; }}"
    )
    layout.addWidget(instructions)

    crash_heading = QLabel("Crash Description:")
    crash_heading.setStyleSheet(
        f"QLabel {{ color: {text_primary}; font-size: 11px; font-weight: bold; "
        f"background-color: transparent; border: none; margin-top: 4px; }}"
    )
    crash_heading.setFocusPolicy(Qt.FocusPolicy.NoFocus)
    layout.addWidget(crash_heading)

    if crash_summary.strip():
        layout.addWidget(_crash_recovery_code_well(crash_summary.strip(), p))

    if traceback and traceback.strip():
        layout.addWidget(_crash_recovery_code_well(traceback.strip(), p))

    chosen: list[int] = [_cr.RECOVERY_EXIT]

    def _finish(action: int) -> None:
        chosen[0] = action
        dlg.accept()

    btn_row = QHBoxLayout()
    btn_row.addStretch()
    continue_btn = QPushButton("Continue")
    reset_btn = QPushButton("Reset settings")
    copy_btn = QPushButton("Copy report")
    report_btn = QPushButton("Report issue")
    exit_btn = QPushButton("Exit")
    buttons = (continue_btn, reset_btn, copy_btn, report_btn, exit_btn)
    for b in buttons:
        btn_row.addWidget(b)
    btn_row.addStretch()
    layout.addLayout(btn_row)

    continue_btn.setDefault(True)
    continue_btn.setAutoDefault(True)
    for b in (reset_btn, copy_btn, report_btn, exit_btn):
        b.setDefault(False)
        b.setAutoDefault(False)

    continue_btn.clicked.connect(lambda: _finish(_cr.RECOVERY_CONTINUE))
    reset_btn.clicked.connect(lambda: _finish(_cr.RECOVERY_RESET))
    exit_btn.clicked.connect(lambda: _finish(_cr.RECOVERY_EXIT))

    def _copy_report() -> None:
        try:
            app = QApplication.instance()
            if app and report_text:
                app.clipboard().setText(report_text)
                _flash("Report copied")
            elif app:
                _flash("Nothing to copy")
            else:
                _flash("Copy failed")
        except Exception:
            _flash("Copy failed")

    def _report_issue() -> None:
        url = (issues_url or _cr.GITHUB_ISSUES_URL).strip()
        if not url.startswith("https://github.com/bshurikan/"):
            _flash("Invalid link")
            return
        try:
            webbrowser.open(url)
            _flash("Opened in browser")
        except Exception:
            _flash("Could not open browser")

    copy_btn.clicked.connect(_copy_report)
    report_btn.clicked.connect(_report_issue)

    wire_dialog_pushbutton_keyboard_focus(dlg)
    _install_logout_dialog_button_ring_filters(dlg, buttons)
    continue_btn.setFocus(Qt.FocusReason.ActiveWindowFocusReason)
    try:
        dlg.raise_()
        dlg.activateWindow()
    except Exception:
        pass

    if dlg.exec() != QDialog.DialogCode.Accepted:
        return _cr.RECOVERY_CONTINUE
    return int(chosen[0])


def show_themed_line_input_dialog(
    parent: Optional[QWidget],
    title: str,
    label_text: str,
    text: str = "",
    *,
    minimum_width: int = 0,
    ok_button_first: bool = False,
) -> tuple[bool, str]:
    """Logout-style QDialog with label + line edit + action buttons. Returns ``(accepted, stripped_text)``.

    By default buttons are **Cancel** then **OK** (right). Pass ``ok_button_first=True`` for **OK** then **Cancel**.
    When ``minimum_width`` > 0, the dialog is given at least that width so long URLs stay readable.
    """
    p = resolve_palette(parent=parent)
    dlg = QDialog(parent)
    dlg.setWindowTitle(title)
    dlg.setModal(True)
    dlg.setWindowFlags(dlg.windowFlags() | Qt.WindowType.WindowStaysOnTopHint)
    dlg.setStyleSheet(themed_logout_dialog_stylesheet(p, include_line_edit=True))
    if minimum_width > 0:
        dlg.setMinimumWidth(minimum_width)
    layout = QVBoxLayout(dlg)
    layout.setSpacing(12)
    layout.setContentsMargins(16, 16, 16, 16)
    lbl = QLabel(label_text)
    lbl.setWordWrap(True)
    lbl.setFocusPolicy(Qt.FocusPolicy.NoFocus)
    layout.addWidget(lbl)
    le = QLineEdit(text)
    layout.addWidget(le)
    row = QHBoxLayout()
    row.addStretch()
    cancel_b = QPushButton("Cancel")
    ok_b = QPushButton("OK")
    ok_b.setDefault(True)
    ok_b.setAutoDefault(True)
    cancel_b.clicked.connect(dlg.reject)
    ok_b.clicked.connect(dlg.accept)
    if ok_button_first:
        row.addWidget(ok_b)
        row.addWidget(cancel_b)
        _ring_buttons = (ok_b, cancel_b)
    else:
        row.addWidget(cancel_b)
        row.addWidget(ok_b)
        _ring_buttons = (cancel_b, ok_b)
    row.addStretch()
    layout.addLayout(row)
    wire_dialog_pushbutton_keyboard_focus(dlg)
    _install_logout_dialog_button_ring_filters(dlg, _ring_buttons)
    le.setFocus(Qt.FocusReason.ActiveWindowFocusReason)
    if dlg.exec() != QDialog.DialogCode.Accepted:
        return False, ""
    return True, le.text().strip()


def _themed_radio_spin_supplement_qss(p: dict) -> str:
    """Extra QSS for Import Collection dialog (radios + spinbox).

    Radio indicators match ``SettingsDialog._apply_theme_styles`` (visible circle + accent when checked).
    """
    bg_main = p.get("bg_main", "#2b2b2b")
    text_primary = p.get("text_primary", "#e0e0e0")
    accent = p.get("accent", "#4a90e2")
    control_border = progress_bar_groove_background(bg_main, accent)
    is_light = _hex_luminance(bg_main) > 0.5
    if is_light:
        bg_btn = "#e8e8e8"
        spin_bg = "#ffffff"
        spin_brd = "#cccccc"
    else:
        bg_btn = _lighten_hex(bg_main, 0.12)
        spin_bg = _lighten_hex(bg_main, 0.08)
        spin_brd = control_border
    return f"""
        QRadioButton {{
            color: {text_primary};
            background-color: transparent;
            spacing: 6px;
        }}
        QRadioButton:focus {{ outline: none; }}
        QRadioButton::indicator {{
            width: 16px;
            height: 16px;
            border-radius: 8px;
            background-color: {bg_btn};
            border: 1px solid {control_border};
        }}
        QRadioButton::indicator:checked {{
            background-color: {accent};
            border-color: {accent};
        }}
        QAbstractSpinBox, QSpinBox {{
            background-color: {spin_bg};
            color: {text_primary};
            border: 1px solid {spin_brd};
            border-radius: 4px;
            padding: 4px 8px;
            min-width: 88px;
        }}
        QAbstractSpinBox:focus, QSpinBox:focus {{
            outline: none;
            border: 1px solid {accent};
        }}
    """


def _clamp_pos_to_visible_screen(x, y, w, h):
    """Clamp a saved top-left (x, y) so a w*h widget stays on a currently-attached screen.

    Restored positions may reference a monitor that has since been unplugged or rearranged, which
    would otherwise leave the badge/dialog stranded off-screen. We pick the screen nearest the saved
    point and clamp into its available geometry; returns None if no screens are available (caller
    then falls back to its default placement).
    """
    try:
        if x is None or y is None:
            return None
        x = int(x)
        y = int(y)
        w = max(1, int(w))
        h = max(1, int(h))
        center = QPoint(x + w // 2, y + h // 2)
        scr = (
            QGuiApplication.screenAt(center)
            or QGuiApplication.screenAt(QPoint(x, y))
            or QGuiApplication.primaryScreen()
        )
        if scr is None:
            return None
        ag = scr.availableGeometry()
        cx = max(ag.left(), min(x, ag.right() - w + 1))
        cy = max(ag.top(), min(y, ag.bottom() - h + 1))
        return (cx, cy)
    except Exception:
        return None


class _EnrichMinimizedBadge(QWidget):
    """Small frameless, draggable, always-on-top badge that stands in for a minimized dialog.

    Click to restore the owning dialog; drag to reposition anywhere on screen. A lightweight
    alternative to native taskbar minimize so a long-running dialog can be parked out of the way
    without losing it to a fixed screen-edge slot.
    """

    _DRAG_THRESHOLD = 4

    def __init__(
        self,
        *,
        on_restore: Callable[[], None],
        icon_name: Optional[str] = None,
        on_moved: Optional[Callable[[int, int], None]] = None,
    ) -> None:
        super().__init__(None)
        self._on_restore = on_restore
        self._on_moved = on_moved
        self._icon_name = icon_name
        self._accent = "#4a90e2"
        self._palette: dict = {}
        self._press_global: Optional[QPoint] = None
        self._press_origin: Optional[QPoint] = None
        self._moved = False
        self.setWindowFlags(
            Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.Tool
            | Qt.WindowType.WindowStaysOnTopHint
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setCursor(Qt.CursorShape.OpenHandCursor)
        self.setToolTip("Click to restore \u00b7 drag to move")
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        self._frame = QFrame(self)
        self._frame.setObjectName("enrichBadgeFrame")
        self._frame.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        outer.addWidget(self._frame)
        row = QHBoxLayout(self._frame)
        row.setContentsMargins(11, 6, 13, 6)
        row.setSpacing(8)
        self._icon_label = QLabel(self._frame)
        self._icon_label.setFixedSize(18, 18)
        self._icon_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._icon_label.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        row.addWidget(self._icon_label, 0, Qt.AlignmentFlag.AlignVCenter)
        self._text_label = QLabel("Enriching\u2026", self._frame)
        self._text_label.setObjectName("enrichBadgeText")
        self._text_label.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        row.addWidget(self._text_label, 0, Qt.AlignmentFlag.AlignVCenter)
        self.apply_theme(self._palette, self._accent, self._icon_name)

    def apply_theme(self, palette: Optional[dict], accent: Optional[str], icon_name: Optional[str] = None) -> None:
        self._palette = dict(palette or {})
        self._accent = accent or self._accent
        if icon_name:
            self._icon_name = icon_name
        bg = self._palette.get("bg_main", "#2b2b2b")
        text = self._palette.get("text_primary", "#e0e0e0")
        self._frame.setStyleSheet(
            f"#enrichBadgeFrame {{ background-color: {bg};"
            f" border: 2px solid {self._accent}; border-radius: 16px; }}"
            f" #enrichBadgeText {{ color: {text}; font-weight: 600; background: transparent; }}"
        )
        if self._icon_name:
            try:
                from modules.icons import get_icon

                icon = get_icon(self._icon_name, color=self._accent)
                if icon is not None and not icon.isNull():
                    self._icon_label.setPixmap(icon.pixmap(18, 18))
            except Exception:
                pass
        self.adjustSize()

    def set_progress_text(self, text: str) -> None:
        try:
            self._text_label.setText(text or "Enriching\u2026")
            self.adjustSize()
        except Exception:
            pass

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self._press_global = event.globalPosition().toPoint()
            self._press_origin = self.frameGeometry().topLeft()
            self._moved = False
            self.setCursor(Qt.CursorShape.ClosedHandCursor)
            event.accept()

    def mouseMoveEvent(self, event):
        if self._press_global is None or self._press_origin is None:
            return
        delta = event.globalPosition().toPoint() - self._press_global
        if not self._moved and delta.manhattanLength() >= self._DRAG_THRESHOLD:
            self._moved = True
        if self._moved:
            self.move(self._press_origin + delta)
        event.accept()

    def mouseReleaseEvent(self, event):
        if event.button() != Qt.MouseButton.LeftButton:
            return
        self.setCursor(Qt.CursorShape.OpenHandCursor)
        was_click = not self._moved
        self._press_global = None
        self._press_origin = None
        event.accept()
        if was_click:
            try:
                self._on_restore()
            except Exception:
                pass
        elif self._on_moved is not None:
            try:
                g = self.frameGeometry().topLeft()
                self._on_moved(g.x(), g.y())
            except Exception:
                pass


class ThemedFanImportFetchProgressDialog(QDialog):
    """Non-modal accent-frame dialog: status line + Cancel (matches Import Collection chrome).

    Supports optional live re-theming (``live_theme``) so a long-running dialog follows the album
    theme as the user navigates, and an optional Minimize button (``allow_minimize``). When
    minimized it collapses to a small draggable badge (``_EnrichMinimizedBadge``) instead of the
    native taskbar slot, so the user can park it anywhere and click to restore.
    """

    # Substituted with the current accent on each status update so the rich body counter follows
    # the live theme without the worker thread needing to know the palette.
    ACCENT_SENTINEL = "%ENRICH_ACCENT%"

    def __init__(
        self,
        parent: Optional[QWidget],
        *,
        initial_message: str,
        on_cancel_request: Callable[[], None],
        show_spinner: bool = False,
        show_title: bool = False,
        title_text: str = "",
        header_text: Optional[str] = None,
        header_icon: Optional[str] = None,
        rich_status: bool = False,
        allow_minimize: bool = False,
        live_theme: bool = False,
        restore_positions: Optional[dict] = None,
        on_positions_changed: Optional[Callable[[dict], None]] = None,
        enrich_show_completion: Optional[bool] = None,
        on_enrich_show_completion_changed: Optional[Callable[[bool], None]] = None,
    ) -> None:
        super().__init__(parent)
        self._cancel_cb = on_cancel_request
        self._completed_successfully = False
        # Persisted placement: caller supplies last-known {"window": (x, y), "badge": (x, y)} and a
        # callback to store new positions as the user drags either form. Restored coords are clamped
        # to a live screen at apply time (multi-monitor safe).
        self._restore_positions = dict(restore_positions or {})
        self._on_positions_changed = on_positions_changed
        # True while collapsed to the badge. Used to keep the expanded-window and badge positions
        # separate: only the visible form records its moves, and the expanded window is re-placed at
        # its own saved spot each time it is restored from the badge.
        self._badged = False
        # One-shot guard so a dialog that opens expanded (e.g. manual enrich) restores its saved
        # window position on first show. Dialogs that start collapsed restore on badge-restore instead.
        self._initial_window_pos_applied = False
        self._spinner = None
        self._spinner_row_h = 0
        self._title_label = None
        self._header_label = None
        self._header_icon_h = 0
        self._header_icon_label = None
        self._header_icon_name = header_icon
        self._rich_status = bool(rich_status)
        self._allow_minimize = bool(allow_minimize)
        self._live_theme = bool(live_theme)
        self._theme_poll_timer = None
        self._raw_status = ""
        self._badge = None
        self._restoring = False
        p = resolve_palette(parent=parent)
        self._palette = dict(p or {})
        self._accent = (p or {}).get("accent", "#4a90e2")
        self.setWindowTitle("Import Collection")
        self.setModal(False)
        flags = (
            (self.windowFlags() | Qt.WindowType.WindowStaysOnTopHint)
            & ~Qt.WindowType.WindowContextHelpButtonHint
        )
        if self._allow_minimize:
            flags |= (
                Qt.WindowType.WindowMinimizeButtonHint | Qt.WindowType.WindowSystemMenuHint
            )
        self.setWindowFlags(flags)
        self.setStyleSheet(themed_logout_dialog_stylesheet(p, include_line_edit=False))
        copy_stays_on_top_from_reference(self, parent)
        self._content_width = 320 if header_text else 280
        self.setMinimumWidth(self._content_width)
        accent = (p or {}).get("accent", "#4a90e2")
        layout = QVBoxLayout(self)
        layout.setSpacing(6)
        layout.setContentsMargins(14, 12, 14, 12)
        if show_spinner:
            try:
                from modules.widgets import LoadingArcOverlay

                self._spinner = LoadingArcOverlay(self, accent_hex=accent)
                self._spinner.setFixedSize(28, 28)
                spinner_row = QHBoxLayout()
                spinner_row.setContentsMargins(0, 0, 0, 0)
                spinner_row.addStretch(1)
                spinner_row.addWidget(self._spinner)
                spinner_row.addStretch(1)
                layout.addLayout(spinner_row)
                self._spinner_row_h = 34
            except Exception:
                self._spinner = None
                self._spinner_row_h = 0
        if show_title:
            self._title_label = QLabel(title_text or "")
            self._title_label.setWordWrap(True)
            self._title_label.setMaximumWidth(self._content_width - 32)
            self._title_label.setStyleSheet(f"font-weight: 600; color: {accent};")
            self._title_label.setFocusPolicy(Qt.FocusPolicy.NoFocus)
            self._title_label.setAlignment(
                Qt.AlignmentFlag.AlignTop | Qt.AlignmentFlag.AlignLeft
            )
            layout.addWidget(self._title_label)
        if header_text:
            header_row = QHBoxLayout()
            header_row.setContentsMargins(0, 0, 0, 0)
            header_row.setSpacing(8)
            if header_icon:
                try:
                    from modules.icons import get_icon

                    icon = get_icon(header_icon, color=accent)
                    if icon is not None and not icon.isNull():
                        icon_label = QLabel()
                        icon_label.setPixmap(icon.pixmap(28, 28))
                        icon_label.setFixedWidth(28)
                        icon_label.setFocusPolicy(Qt.FocusPolicy.NoFocus)
                        icon_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
                        # Span the wrapped (2-line) header text, centered vertically.
                        header_row.addWidget(
                            icon_label, 0, Qt.AlignmentFlag.AlignVCenter
                        )
                        self._header_icon_label = icon_label
                        self._header_icon_h = 28
                except Exception:
                    pass
            self._header_label = QLabel(header_text)
            self._header_label.setWordWrap(True)
            # Reserve room for the (left-side) icon + row spacing so wrapping matches measurement.
            icon_reserve = 36 if header_icon else 0
            self._header_label.setMaximumWidth(self._content_width - 32 - icon_reserve)
            self._header_label.setFocusPolicy(Qt.FocusPolicy.NoFocus)
            self._header_label.setAlignment(
                Qt.AlignmentFlag.AlignTop | Qt.AlignmentFlag.AlignLeft
            )
            header_row.addWidget(self._header_label, 1)
            layout.addLayout(header_row)
        self._label = QLabel(initial_message)
        if self._rich_status:
            self._label.setTextFormat(Qt.TextFormat.RichText)
        self._label.setWordWrap(True)
        self._label.setMaximumWidth(self._content_width - 32)
        self._label.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self._label.setAlignment(Qt.AlignmentFlag.AlignTop | Qt.AlignmentFlag.AlignLeft)
        self._label.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Minimum)
        layout.addWidget(self._label)
        self._enrich_completion_checkbox = None
        self._enrich_completion_cb_h = 0
        self._on_enrich_show_completion_changed = on_enrich_show_completion_changed
        if enrich_show_completion is not None and on_enrich_show_completion_changed is not None:
            cb = QCheckBox("Show confirmation when finished")
            cb.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
            cb.blockSignals(True)
            cb.setChecked(bool(enrich_show_completion))
            cb.blockSignals(False)

            def _on_completion_pref_toggled(checked: bool) -> None:
                try:
                    on_enrich_show_completion_changed(bool(checked))
                except Exception:
                    pass

            cb.toggled.connect(_on_completion_pref_toggled)
            layout.addWidget(cb)
            self._enrich_completion_checkbox = cb
            self._enrich_completion_cb_h = 26
        row = QHBoxLayout()
        row.addStretch(1)
        row.setContentsMargins(0, 0, 0, 0)
        ring_btns = []
        minimize_btn = None
        if self._allow_minimize:
            minimize_btn = QPushButton("Minimize")
            minimize_btn.clicked.connect(self._on_minimize_clicked)
            row.addWidget(minimize_btn)
            ring_btns.append(minimize_btn)
        cancel_btn = QPushButton("Cancel")
        cancel_btn.clicked.connect(self._on_cancel_clicked)
        row.addWidget(cancel_btn)
        ring_btns.append(cancel_btn)
        layout.addLayout(row)
        self._layout = layout
        self._btn_row_h = 30
        wire_dialog_pushbutton_keyboard_focus(self)
        ring_targets = list(ring_btns)
        if self._enrich_completion_checkbox is not None:
            ring_targets.append(self._enrich_completion_checkbox)
        _install_logout_dialog_button_ring_filters(self, tuple(ring_targets))
        self._fit_status_geometry()

    def sync_enrich_show_completion_checkbox(self, show: bool) -> None:
        """Keep the progress checkbox aligned with the shared enrich completion preference."""
        cb = getattr(self, "_enrich_completion_checkbox", None)
        if cb is None:
            return
        try:
            cb.blockSignals(True)
            cb.setChecked(bool(show))
        finally:
            cb.blockSignals(False)

    def _measure_label_h(self, label, *, rich: bool = False) -> int:
        """Wrapped height for a word-wrapping QLabel (HTML-aware when ``rich``)."""
        if label is None:
            return 0
        try:
            text = label.text() or ""
            fm = label.fontMetrics()
            line_h = max(int(fm.lineSpacing()), int(fm.height()), 15)
            wrap_w = int(label.maximumWidth())
            if wrap_w <= 0:
                wrap_w = self._content_width - 32
            wrap_w = max(160, wrap_w)
            if rich:
                from PySide6.QtGui import QTextDocument

                doc = QTextDocument()
                doc.setDefaultFont(label.font())
                doc.setTextWidth(wrap_w)
                doc.setHtml(text)
                h = int(doc.size().height()) + 6
            else:
                rect = fm.boundingRect(
                    0, 0, wrap_w, 10000, int(Qt.TextFlag.TextWordWrap), text
                )
                h = int(rect.height()) + 6
            return max(line_h, h)
        except Exception:
            return 0

    def _fit_status_geometry(self) -> None:
        try:
            fm = self._label.fontMetrics()
            line_h = max(int(fm.lineSpacing()), int(fm.height()), 15)
            title_h = self._measure_label_h(self._title_label)
            header_h = max(
                self._header_icon_h, self._measure_label_h(self._header_label)
            )
            body_h = max(line_h * 2, self._measure_label_h(self._label, rich=self._rich_status))
            self._label.setMinimumHeight(body_h)
            if self._title_label is not None:
                self._title_label.setMinimumHeight(title_h)
            if self._header_label is not None:
                self._header_label.setMinimumHeight(
                    self._measure_label_h(self._header_label)
                )
            m = int(
                self._layout.contentsMargins().top()
                + self._layout.contentsMargins().bottom()
            )
            rows = 2  # body + button row
            if self._spinner is not None:
                rows += 1
            if self._title_label is not None:
                rows += 1
            if self._header_label is not None:
                rows += 1
            if self._enrich_completion_checkbox is not None:
                rows += 1
            gaps = max(0, rows - 1)
            total_h = max(
                118,
                m
                + self._spinner_row_h
                + title_h
                + header_h
                + body_h
                + int(getattr(self, "_enrich_completion_cb_h", 0) or 0)
                + int(self._layout.spacing()) * gaps
                + self._btn_row_h,
            )
            self.setMinimumHeight(total_h)
            self.resize(max(self._content_width, self.width()), total_h)
        except Exception:
            pass

    def set_title(self, text: str) -> None:
        try:
            if self._title_label is not None:
                self._title_label.setText(text or "")
                self._fit_status_geometry()
        except Exception:
            pass

    def set_status(self, text: str) -> None:
        try:
            self._raw_status = text or ""
            self._label.setText(self._apply_accent_sentinel(text))
            self._fit_status_geometry()
            if self._badge is not None and self._badge.isVisible():
                self._badge.set_progress_text(self._badge_progress_text())
        except Exception:
            pass

    def _apply_accent_sentinel(self, text: str) -> str:
        """Swap the accent placeholder for the live accent so rich bodies follow the current theme."""
        if not text or not self._rich_status:
            return text or ""
        if self.ACCENT_SENTINEL in text:
            return text.replace(self.ACCENT_SENTINEL, str(self._accent or "#4a90e2"))
        return text

    def _on_minimize_clicked(self) -> None:
        self._show_badge()

    def _badge_progress_text(self) -> str:
        """Short one-line label for the minimized badge derived from the current status."""
        import re

        raw = getattr(self, "_raw_status", "") or ""
        m = re.search(r"Album\s+(\d+)\s+of\s+(\d+)", raw)
        if m:
            return f"Album {m.group(1)} of {m.group(2)}"
        txt = re.sub(r"<[^>]+>", " ", raw)
        txt = re.sub(r"\s+", " ", txt).strip()
        if not txt:
            return "Enriching\u2026"
        return (txt[:28] + "\u2026") if len(txt) > 29 else txt

    def _show_badge(self) -> None:
        """Collapse to the draggable badge; fall back to native minimize if it can't be built."""
        if not self._allow_minimize:
            try:
                self.showMinimized()
            except Exception:
                pass
            return
        badge = self._badge
        if badge is None:
            try:
                badge = _EnrichMinimizedBadge(
                    on_restore=self._restore_from_badge,
                    icon_name=self._header_icon_name,
                    on_moved=self._on_badge_moved,
                )
            except Exception:
                try:
                    self.showMinimized()
                except Exception:
                    pass
                return
            self._badge = badge
        try:
            badge.apply_theme(self._palette, self._accent, self._header_icon_name)
            badge.set_progress_text(self._badge_progress_text())
        except Exception:
            pass
        self._badged = True
        self.hide()
        # Realize the badge fully transparent first, then position it precisely and fade it in on the
        # next event-loop turn. A frameless translucent widget otherwise paints one frame at a default
        # geometry before its size/position settle — the "jumble" flash. Doing the first paint at
        # opacity 0 hides that settling completely (this is also why auto-enrich must NOT show() the
        # expanded window before collapsing — see _auto_enrich_ensure_dialog).
        try:
            self._position_badge()
            badge.setWindowOpacity(0.0)
            badge.show()
            badge.raise_()
        except Exception:
            pass
        QTimer.singleShot(0, self._reveal_badge)

    def _position_badge(self) -> None:
        """Place the badge at its saved spot (clamped to a live screen) or at the dialog's corner."""
        badge = self._badge
        if badge is None:
            return
        try:
            badge.ensurePolished()
            badge.adjustSize()
            saved = self._restore_positions.get("badge")
            pos = None
            if saved:
                pos = _clamp_pos_to_visible_screen(
                    saved[0], saved[1], badge.width(), badge.height()
                )
            if pos is None:
                # No saved spot. Prefer the visible dialog's corner; otherwise (auto-enrich starts
                # straight as a badge, so the dialog was never shown) anchor near the parent window
                # so the first badge doesn't land in a screen corner.
                anchor = None
                if self.isVisible():
                    g = self.frameGeometry()
                    anchor = (g.left(), g.top())
                if anchor is None:
                    par = self.parentWidget()
                    if par is not None and par.isVisible():
                        pg = par.frameGeometry()
                        anchor = (pg.left() + 24, pg.top() + 24)
                if anchor is None:
                    g = self.frameGeometry()
                    anchor = (g.left(), g.top())
                pos = _clamp_pos_to_visible_screen(
                    anchor[0], anchor[1], badge.width(), badge.height()
                ) or anchor
            badge.move(pos[0], pos[1])
        except Exception:
            pass

    def _reveal_badge(self) -> None:
        """Re-position once the badge is realized (correct size), then make it visible."""
        badge = self._badge
        if badge is None or not self._badged:
            return
        try:
            self._position_badge()
            badge.setWindowOpacity(1.0)
            badge.raise_()
        except Exception:
            pass

    def _restore_from_badge(self) -> None:
        self._restoring = True
        try:
            self._badged = False
            if self._badge is not None:
                self._badge.hide()
            self.setWindowState(self.windowState() & ~Qt.WindowState.WindowMinimized)
            # Re-place the expanded window at its own remembered spot each time it's reopened, so it
            # no longer snaps back over the main window.
            self._restore_window_position()
            self.show()
            self.raise_()
            self.activateWindow()
        except Exception:
            pass
        finally:
            self._restoring = False

    def _report_position(self, kind: str, x: int, y: int) -> None:
        """Persist a new badge/window position via the caller-supplied callback (best effort)."""
        self._restore_positions[kind] = (int(x), int(y))
        cb = self._on_positions_changed
        if cb is None:
            return
        try:
            cb({kind: (int(x), int(y))})
        except Exception:
            pass

    def _on_badge_moved(self, x: int, y: int) -> None:
        self._report_position("badge", x, y)

    def _restore_window_position(self) -> None:
        """Move the expanded dialog to its last-known spot, clamped to a live screen."""
        saved = self._restore_positions.get("window")
        if not saved:
            return
        try:
            pos = _clamp_pos_to_visible_screen(
                saved[0], saved[1], max(self.width(), 1), max(self.height(), 1)
            )
            if pos is not None:
                self.move(pos[0], pos[1])
        except Exception:
            pass

    def moveEvent(self, event):
        super().moveEvent(event)
        # Record only deliberate moves of the visible expanded dialog. Skip programmatic restores
        # (_restoring) and anything while collapsed to the badge (which tracks its own position).
        if self._restoring or self._badged:
            return
        try:
            if not self.isVisible():
                return
            g = self.frameGeometry().topLeft()
            self._report_position("window", g.x(), g.y())
        except Exception:
            pass

    def _enter_badge_mode(self) -> None:
        try:
            self.setWindowState(self.windowState() & ~Qt.WindowState.WindowMinimized)
        except Exception:
            pass
        self._show_badge()

    def changeEvent(self, event):
        try:
            if (
                self._allow_minimize
                and not self._restoring
                and event.type() == QEvent.Type.WindowStateChange
                and bool(self.windowState() & Qt.WindowState.WindowMinimized)
            ):
                QTimer.singleShot(0, self._enter_badge_mode)
        except Exception:
            pass
        super().changeEvent(event)

    def current_accent(self) -> str:
        return str(self._accent or "#4a90e2")

    def refresh_theme(self) -> None:
        """Re-resolve the palette and re-apply chrome/accent so the dialog follows the album theme.

        No-op when the palette is unchanged. Used by the live-theme poll timer for long-running
        dialogs (e.g. enrichment) so they re-theme as the user navigates albums.
        """
        try:
            p = resolve_palette(parent=self.parentWidget() or self)
        except Exception:
            return
        if not isinstance(p, dict) or not p or p == self._palette:
            return
        self._palette = dict(p)
        accent = p.get("accent", "#4a90e2")
        self._accent = accent
        try:
            self.setStyleSheet(themed_logout_dialog_stylesheet(p, include_line_edit=False))
        except Exception:
            pass
        if self._spinner is not None:
            try:
                self._spinner.set_accent_hex(accent)
            except Exception:
                pass
        if self._title_label is not None:
            try:
                self._title_label.setStyleSheet(f"font-weight: 600; color: {accent};")
            except Exception:
                pass
        if self._header_icon_label is not None and self._header_icon_name:
            try:
                from modules.icons import get_icon

                icon = get_icon(self._header_icon_name, color=accent)
                if icon is not None and not icon.isNull():
                    self._header_icon_label.setPixmap(icon.pixmap(28, 28))
            except Exception:
                pass
        # Re-render the current rich body so the accent-colored counter recolors immediately.
        try:
            raw = getattr(self, "_raw_status", None)
            if self._rich_status and raw:
                self._label.setText(self._apply_accent_sentinel(raw))
        except Exception:
            pass
        if self._badge is not None:
            try:
                self._badge.apply_theme(self._palette, self._accent, self._header_icon_name)
            except Exception:
                pass

    def _start_theme_poll(self) -> None:
        if not self._live_theme or self._theme_poll_timer is not None:
            return
        try:
            from PySide6.QtCore import QTimer

            t = QTimer(self)
            t.setInterval(600)
            t.timeout.connect(self.refresh_theme)
            t.start()
            self._theme_poll_timer = t
        except Exception:
            self._theme_poll_timer = None

    def _stop_theme_poll(self) -> None:
        t = self._theme_poll_timer
        self._theme_poll_timer = None
        if t is not None:
            try:
                t.stop()
            except Exception:
                pass

    def showEvent(self, event):
        super().showEvent(event)
        self._fit_status_geometry()
        # Dialogs that open expanded (manual enrich) restore their saved window spot once here;
        # collapsed-start dialogs (auto-enrich) restore on badge-restore. Guard with _restoring so the
        # programmatic move isn't recorded back as a user move.
        if not self._badged and not self._initial_window_pos_applied:
            self._initial_window_pos_applied = True
            prev_restoring = self._restoring
            self._restoring = True
            try:
                self._restore_window_position()
            finally:
                self._restoring = prev_restoring
        if self._spinner is not None:
            try:
                self._spinner.start_animation()
            except Exception:
                pass
        self._start_theme_poll()

    def mark_successful_completion(self) -> None:
        """Call before ``close()`` when the fetch finished (success or error) so window close is not treated as user cancel."""
        self._completed_successfully = True

    def _on_cancel_clicked(self) -> None:
        if not self._completed_successfully:
            try:
                self._cancel_cb()
            except Exception:
                pass
            self._completed_successfully = True
        self.close()

    def closeEvent(self, event):
        self._stop_theme_poll()
        if self._badge is not None:
            try:
                self._badge.close()
            except Exception:
                pass
            self._badge = None
        if self._spinner is not None:
            try:
                self._spinner.stop_animation()
            except Exception:
                pass
        if not self._completed_successfully:
            try:
                self._cancel_cb()
            except Exception:
                pass
            self._completed_successfully = True
        super().closeEvent(event)


def show_themed_fan_collection_unified_import_dialog(
    parent: Optional[QWidget],
    *,
    tab_title: str,
    discovered_urls: Sequence[str],
    profile_url: str,
    reported_in_tab: Optional[int] = None,
    selection_state: Optional[dict] = None,
) -> tuple[str, list[str]]:
    """After a full scan: show count, import-all vs first-N, and Add / Replace / Cancel.

    ``discovered_urls`` must be non-empty. Returns ``(\"cancel\", [])`` on cancel.
    Otherwise ``(\"add\", urls)`` or ``(\"replace\", urls)`` where ``urls`` is the subset to import.

    ``reported_in_tab`` is Bandcamp's hinted total for the tab (from pagedata); when set, the headline
    compares ``len(discovered_urls)`` to that hint and a short note explains typical gaps.

    ``selection_state`` is an optional in/out dict ({\"mode\": \"all\"|\"partial\", \"count\": int}). When
    provided, the all/first-N choice is restored from it on open and written back on Add/Replace, so a
    caller that reopens the dialog (e.g. after backing out of a save-first prompt) keeps the selection.
    """
    n = len(discovered_urls)
    if n <= 0:
        return "cancel", []

    p = resolve_palette(parent=parent)
    dlg = QDialog(parent)
    dlg.setWindowTitle("Import Collection")
    dlg.setModal(True)
    dlg.setWindowFlags(dlg.windowFlags() | Qt.WindowType.WindowStaysOnTopHint)
    dlg.setStyleSheet(
        themed_logout_dialog_stylesheet(p, include_line_edit=False) + _themed_radio_spin_supplement_qss(p)
    )
    if parent is not None:
        try:
            if bool(parent.windowFlags() & Qt.WindowType.WindowStaysOnTopHint):
                dlg.setWindowFlag(Qt.WindowType.WindowStaysOnTopHint, True)
        except Exception:
            pass

    layout = QVBoxLayout(dlg)
    layout.setSpacing(12)
    layout.setContentsMargins(16, 16, 16, 16)

    tab_label = (tab_title or "Collection").strip()
    if not tab_label:
        tab_label = "Collection"
    tab_lc = tab_label.lower()

    hint_ok = isinstance(reported_in_tab, int) and reported_in_tab > 0 and int(reported_in_tab) >= n
    if hint_ok:
        head = f"Found {n} release URL(s) of {reported_in_tab} reported in this {tab_lc}."
    else:
        head = f"Found {n} release URL(s) in this {tab_lc}."
    main = QLabel(head)
    main.setWordWrap(True)
    main.setFocusPolicy(Qt.FocusPolicy.NoFocus)
    layout.addWidget(main)

    if hint_ok and n < int(reported_in_tab):
        note = QLabel(
            "Too many requests may cause timeouts and URLs to be skipped, "
            "private, subscriber-only or removed items, and some API rows without usable URLs might also result in skips."
        )
        note.setObjectName("themedDialogDetailLabel")
        note.setWordWrap(True)
        note.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        layout.addWidget(note)

    detail = QLabel((profile_url or "").strip())
    detail.setObjectName("themedDialogDetailLabel")
    detail.setWordWrap(True)
    detail.setFocusPolicy(Qt.FocusPolicy.NoFocus)
    layout.addWidget(detail)

    radio_all = QRadioButton(f"Import all ({n})")
    radio_partial = QRadioButton("Import first:")
    spin = QSpinBox()
    spin.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
    spin.setRange(1, n)
    spin.setValue(min(50, n))
    radio_all.setChecked(True)
    spin.setEnabled(False)

    group = QButtonGroup(dlg)
    group.addButton(radio_all)
    group.addButton(radio_partial)

    layout.addWidget(radio_all)
    row = QHBoxLayout()
    row.setSpacing(10)
    row.addWidget(radio_partial)
    row.addWidget(spin, 0)
    row.addStretch(1)
    layout.addLayout(row)

    def _sync_spin():
        spin.setEnabled(radio_partial.isChecked())

    radio_all.toggled.connect(lambda _c: _sync_spin())
    radio_partial.toggled.connect(lambda _c: _sync_spin())

    # Restore a prior selection so reopening the chooser (after backing out of save-first) keeps it.
    if isinstance(selection_state, dict) and selection_state.get("mode") == "partial":
        try:
            cnt = int(selection_state.get("count", spin.value()))
        except Exception:
            cnt = spin.value()
        spin.setValue(max(1, min(n, cnt)))
        radio_partial.setChecked(True)  # same QButtonGroup -> unchecks "all"; toggled -> enables spin

    out: dict[str, object] = {"action": "cancel", "urls": []}

    def _chosen_urls() -> list[str]:
        if radio_all.isChecked():
            return list(discovered_urls)
        k = int(spin.value())
        return list(discovered_urls[:k])

    def _apply(action: str) -> None:
        out["action"] = action
        out["urls"] = _chosen_urls()
        if isinstance(selection_state, dict):
            selection_state["mode"] = "partial" if radio_partial.isChecked() else "all"
            selection_state["count"] = int(spin.value())
        dlg.accept()

    btn_row = QHBoxLayout()
    btn_row.addStretch()
    add_b = QPushButton("Add")
    rep_b = QPushButton("Replace")
    can_b = QPushButton("Cancel")
    add_b.setDefault(True)
    add_b.setAutoDefault(True)
    can_b.clicked.connect(dlg.reject)
    add_b.clicked.connect(lambda: _apply("add"))
    rep_b.clicked.connect(lambda: _apply("replace"))
    btn_row.addWidget(add_b)
    btn_row.addWidget(rep_b)
    btn_row.addWidget(can_b)
    btn_row.addStretch()
    layout.addLayout(btn_row)

    # Second row: save the chosen releases as a brand-new album list that stays linked to this
    # profile URL so it can be refreshed later (pulls in newly added releases).
    linked_row = QHBoxLayout()
    linked_row.addStretch()
    linked_b = QPushButton("Create New Linked Collection")
    linked_b.setToolTip(
        "Save these releases as a new album list linked to this collection URL so you can refresh it later."
    )
    linked_b.clicked.connect(lambda: _apply("linked"))
    linked_row.addWidget(linked_b)
    linked_row.addStretch()
    layout.addLayout(linked_row)

    wire_dialog_pushbutton_keyboard_focus(dlg)
    _install_logout_dialog_button_ring_filters(dlg, (add_b, rep_b, can_b, linked_b))
    if dlg.exec() != QDialog.DialogCode.Accepted:
        return "cancel", []
    act = str(out.get("action") or "cancel")
    urls = out.get("urls")
    if act not in ("add", "replace", "linked") or not isinstance(urls, list):
        return "cancel", []
    return act, urls


def show_themed_fan_collection_tab_choice_dialog(parent: Optional[QWidget]) -> Optional[tuple[str, bool]]:
    """Ask Collection vs Wishlist (same chrome as unified Import Collection).

    Returns ``(tab, skip_vanity_urls)`` where *tab* is ``\"collection\"`` or ``\"wishlist\"``, or None if cancelled.
    Custom-domain links are always resolved (cached + parallel); *skip_vanity_urls* is always False.
    """
    p = resolve_palette(parent=parent)
    dlg = QDialog(parent)
    dlg.setWindowTitle("Import Collection")
    dlg.setModal(True)
    dlg.setWindowFlags(dlg.windowFlags() | Qt.WindowType.WindowStaysOnTopHint)
    dlg.setStyleSheet(themed_logout_dialog_stylesheet(p, include_line_edit=False))
    copy_stays_on_top_from_reference(dlg, parent)
    layout = QVBoxLayout(dlg)
    layout.setSpacing(12)
    layout.setContentsMargins(16, 16, 16, 16)

    head = QLabel("Import from which tab?")
    head.setWordWrap(True)
    head.setFocusPolicy(Qt.FocusPolicy.NoFocus)
    layout.addWidget(head)
    sub = QLabel("Choose which profile tab to scan for album and track links.")
    sub.setObjectName("themedDialogDetailLabel")
    sub.setWordWrap(True)
    sub.setFocusPolicy(Qt.FocusPolicy.NoFocus)
    layout.addWidget(sub)

    result: dict[str, Optional[str]] = {"tab": None}

    def _pick(tab: str) -> None:
        result["tab"] = tab
        dlg.accept()

    btn_row = QHBoxLayout()
    btn_row.addStretch()
    col_b = QPushButton("Collection")
    wish_b = QPushButton("Wishlist")
    can_b = QPushButton("Cancel")
    col_b.setDefault(True)
    col_b.setAutoDefault(True)
    can_b.clicked.connect(dlg.reject)
    col_b.clicked.connect(lambda: _pick("collection"))
    wish_b.clicked.connect(lambda: _pick("wishlist"))
    btn_row.addWidget(col_b)
    btn_row.addWidget(wish_b)
    btn_row.addWidget(can_b)
    btn_row.addStretch()
    layout.addLayout(btn_row)

    wire_dialog_pushbutton_keyboard_focus(dlg)
    _install_logout_dialog_button_ring_filters(dlg, (col_b, wish_b, can_b))
    if dlg.exec() != QDialog.DialogCode.Accepted:
        return None
    tab = result.get("tab")
    if tab in ("collection", "wishlist"):
        return tab, False
    return None
