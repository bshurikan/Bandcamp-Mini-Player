"""Keyboard shortcuts, notification settings, and theme picker dialogs. Requires PySide6."""
import logging
import sys
from html import escape
from pathlib import Path

from modules.app_constants import APP_DISPLAY_NAME

from PySide6.QtCore import Qt, QSize, QRect, QEvent, QUrl, QTimer, QObject, QPropertyAnimation, QEasingCurve, Property, Signal, QByteArray
from PySide6.QtGui import (
    QKeySequence,
    QShortcut,
    QFont,
    QFontMetrics,
    QPixmap,
    QPainter,
    QColor,
    QPalette,
    QBrush,
    QPen,
    QConicalGradient,
    QCursor,
    QDesktopServices,
    QKeyEvent,
    QAction,
)
from PySide6.QtWidgets import (
    QDialog,
    QVBoxLayout,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QLineEdit,
    QTextEdit,
    QFrame,
    QScrollArea,
    QWidget,
    QGridLayout,
    QCheckBox,
    QComboBox,
    QSpinBox,
    QDoubleSpinBox,
    QSlider,
    QApplication,
    QRadioButton,
    QSizePolicy,
    QListWidget,
    QListWidgetItem,
    QStackedWidget,
    QColorDialog,
    QFormLayout,
    QStyledItemDelegate,
    QStyleOptionViewItem,
    QStyle,
    QAbstractButton,
    QAbstractSpinBox,
    QMenu,
    QToolTip,
)

from modules.icons import get_icon, set_icon_safe
from modules.dialog_theme import (
    show_themed_headline_ok_dialog,
    show_themed_line_input_dialog,
    show_themed_multi_button_dialog,
    show_themed_small_ok_dialog,
    show_themed_yes_no_dialog,
    resolve_palette,
    themed_logout_dialog_stylesheet,
    wire_dialog_pushbutton_keyboard_focus,
    _install_logout_dialog_button_ring_filters,
)
from modules.keyboard_focus import global_keyboard_focus_ring_qss
from modules.interceptor import (
    PLAYER_ONLY_FP_BANDCAMP_SAFE,
    PLAYER_ONLY_FP_SETTING_KEYS,
    login_allow_fraud_recaptcha_from_settings,
    migrate_player_only_settings,
    player_only_fp_is_bandcamp_safe,
    sync_legacy_player_only_master,
)
from modules.utils import (
    _hex_luminance,
    _lighten_hex,
    _darken_hex,
    _mix_hex_linear,
    progress_bar_groove_background,
)
from modules.nano_player import _normalize_nano_autohide_transition
from modules.title_marquee import MARQUEE_SPEED_DEFAULT, MARQUEE_START_DELAY_DEFAULT
from modules.performance_profiles import (
    PROFILE_BALANCED,
    PROFILE_CUSTOM,
    PROFILE_IDS,
    PROFILE_LABELS,
    apply_profile_to_settings,
    mark_settings_custom_if_diverged,
    profile_combo_index,
    ensure_performance_profile_key,
)
from modules.themed_controls import (
    ThemedMenuCombo,
    apply_themed_menu_combo_palette,
    apply_themed_menu_combo_palettes,
)
from modules.tooltip_timing import (
    SETTING_KEY as TOOLTIP_SHOW_DELAY_SETTING_KEY,
    ms_to_slider,
    slider_to_ms,
    tooltip_delay_label,
    tooltip_show_delay_default_ms,
    resolve_tooltip_show_delay_ms,
    apply_tooltip_show_delay,
)

logger = logging.getLogger(__name__)


def _regular_mode_outline_hex(bg_main: str) -> str:
    """Same 1px chrome outline as regular mode (see player_window._apply_theme_styles_regular_mode)."""
    return _darken_hex(bg_main, 0.12) if _hex_luminance(bg_main) > 0.5 else _lighten_hex(bg_main, 0.22)


def _theme_notes_auxiliary_text_hex(bg_main: str, text_primary: str) -> str:
    """Themes page short notes: same family as regular-mode outline, shifted toward body text for contrast."""
    return _mix_hex_linear(_regular_mode_outline_hex(bg_main), text_primary or "#e0e0e0", 0.42)


def _settings_inset_caption_text_hex(bg_main: str, text_primary: str) -> str:
    """Inset panel helper text — brighter than theme notes for readability on darker inset backgrounds."""
    return _mix_hex_linear(
        _theme_notes_auxiliary_text_hex(bg_main, text_primary),
        text_primary or "#e0e0e0",
        0.45,
    )


# Integer QEvent types for category-list viewport filter only (avoid app-wide filter + deep stacks).
_SETTINGS_CATEGORY_VP_EVT_TYPES = frozenset(
    (int(QEvent.Type.Enter), int(QEvent.Type.Leave), int(QEvent.Type.MouseMove))
)

# Order must match nano_autohide_transition combo items (same keys as modules.nano_player._NANO_AUTOHIDE_TRANSITION_IDS).
_NANO_AUTOHIDE_TRANSITION_ORDER = (
    "instant",
    "fade",
    "slide",
    "slide_elastic",
    "slide_overshoot",
    "slide_fade",
)


def _nano_autohide_transition_combo_index(settings_key_value):
    k = _normalize_nano_autohide_transition(settings_key_value)
    try:
        return _NANO_AUTOHIDE_TRANSITION_ORDER.index(k)
    except ValueError:
        return 1

# Icon chevrons (same family) for theme folder accordions — avoids mismatched Unicode ▼ vs ▶ rasterization.
_THEME_ACCORDION_CHEVRON_PX = 16


def _theme_accordion_chevron_color(p):
    """Chevron color for theme accordions: prefer icon_default (like toolbar icons), else text_primary; nudge if it matches bg luminance."""
    if not p:
        return "#1e1e1e"
    bg = p.get("bg_main", "#2b2b2b")
    text_primary = p.get("text_primary", "#e0e0e0")
    candidate = p.get("icon_default") or text_primary
    bg_lum = _hex_luminance(bg)
    cand_lum = _hex_luminance(candidate)
    if bg_lum > 0.5 and cand_lum > 0.55:
        return "#1a1a1a"
    if bg_lum <= 0.5 and cand_lum < 0.45:
        return "#e8e8e8"
    return candidate


def _palette_for_theme_picker_accordion(theme_picker):
    """Live palette when toggling accordions (avoid stale closure; Settings uses settings-dialog palette)."""
    if hasattr(theme_picker, "_get_settings_palette"):
        return theme_picker._get_settings_palette()
    pw = getattr(theme_picker, "parent_window", None)
    if pw and hasattr(pw, "get_palette"):
        return pw.get_palette()
    return None


def _refresh_theme_accordion_chevrons(scroll_content, color_hex):
    """Re-raster chevrons after palette change (pixmap color is baked; stylesheet alone is not enough)."""
    if not scroll_content or not color_hex:
        return
    try:
        for arrow in scroll_content.findChildren(QLabel):
            if arrow.objectName() != "themeSectionArrow":
                continue
            header = arrow.parent()
            if not header:
                continue
            cont = header.parent()
            if not cont or not cont.layout() or cont.layout().count() < 2:
                continue
            item = cont.layout().itemAt(1)
            if not item:
                continue
            content = item.widget()
            expanded = content.isVisible() if content else True
            _set_theme_accordion_arrow(arrow, expanded, color_hex)
    except RuntimeError:
        pass


def _set_theme_accordion_arrow(label, expanded, color_hex):
    """Set expand/collapse chevron on a QLabel: vector icons when qtawesome is available."""
    ch = color_hex or "#1a1a1a"
    # Inline color so parent scroll widgets cannot override after repolish when section collapses; match dialog bold chevron.
    label.setStyleSheet(f"QLabel {{ color: {ch}; background-color: transparent; border: none; font-weight: bold; }}")
    icon = get_icon("ei.chevron-down" if expanded else "ei.chevron-right", color=ch)
    if icon:
        pm = icon.pixmap(_THEME_ACCORDION_CHEVRON_PX, _THEME_ACCORDION_CHEVRON_PX)
        if pm is not None and not pm.isNull():
            label.setPixmap(pm)
            label.setText("")
            label.setAlignment(Qt.AlignmentFlag.AlignCenter)
            label.setScaledContents(False)
            label.setMinimumSize(_THEME_ACCORDION_CHEVRON_PX, _THEME_ACCORDION_CHEVRON_PX)
            label.setMaximumSize(_THEME_ACCORDION_CHEVRON_PX, _THEME_ACCORDION_CHEVRON_PX)
            return
    label.setPixmap(QPixmap())
    label.setText("\u25bc" if expanded else "\u25b6")
    label.setMinimumSize(0, 0)
    label.setMaximumSize(16777215, 16777215)


def _theme_edit_saved_file_matches_player(p_window, folder_name, stem):
    """True if the saved theme file (folder + stem) is the one currently driving the player palette."""
    if not p_window or not getattr(p_window, "settings", None):
        return False
    s = p_window.settings
    t = s.get("theme") or ""
    folder = (folder_name or "").strip()
    stem_s = (stem or "").strip()
    ct = (s.get("custom_theme") or "").strip()
    cf = (s.get("custom_theme_folder") or "").strip()
    if t == "custom_folder":
        return cf == folder and ct == stem_s
    if t == "custom_dark" and folder == "Dark":
        return ct == stem_s
    if t == "custom_light" and folder == "Light":
        return ct == stem_s
    if t == "custom" and folder == "Dark":
        return ct == stem_s
    if t == "album" and folder == "Album":
        try:
            from modules.themes import find_album_stem_by_urls
            wv = getattr(p_window, "web_view", None)
            urls = []
            if wv and wv.url():
                urls.append(wv.url().toString())
            cache_url = getattr(p_window, "_album_colors_url", None)
            if cache_url:
                cu = str(cache_url).strip()
                if cu and cu not in urls:
                    urls.append(cu)
            if urls:
                stem_for_url, _ = find_album_stem_by_urls(urls)
                if stem_for_url and stem_for_url == stem_s:
                    return True
        except Exception:
            pass
        return False
    return False


def _shortcut_is_modifier_only_key(key: int) -> bool:
    """True for bare modifier keys (do not treat as the main key of a shortcut)."""
    return key in (
        Qt.Key.Key_Shift,
        Qt.Key.Key_Control,
        Qt.Key.Key_Meta,
        Qt.Key.Key_Alt,
        Qt.Key.Key_AltGr,
        Qt.Key.Key_Super_L,
        Qt.Key.Key_Super_R,
        Qt.Key.Key_Hyper_L,
        Qt.Key.Key_Hyper_R,
    )


def _shortcut_modifiers_to_names(modifiers: Qt.KeyboardModifier) -> list:
    out = []
    if modifiers & Qt.KeyboardModifier.ControlModifier:
        out.append("Ctrl")
    if modifiers & Qt.KeyboardModifier.ShiftModifier:
        out.append("Shift")
    if modifiers & Qt.KeyboardModifier.AltModifier:
        out.append("Alt")
    if modifiers & Qt.KeyboardModifier.MetaModifier:
        out.append("Meta")
    return out


def _shortcut_format_sequence(modifiers: Qt.KeyboardModifier, qt_key: int) -> str | None:
    mods = _shortcut_modifiers_to_names(modifiers)
    key_name = QKeySequence(qt_key).toString()
    if not key_name:
        return None
    if mods:
        return "+".join(mods) + "+" + key_name
    return key_name


def _shortcut_preview_modifiers_only(modifiers: Qt.KeyboardModifier) -> str:
    names = _shortcut_modifiers_to_names(modifiers)
    if names:
        return "+".join(names) + "+…"
    return "…"


# Idle-focus hint overlay (recording guidance uses the line edit placeholder only)
_SHORTCUT_FOCUS_HINT_TEXT = "Press Space or Enter to edit"


class ShortcutFieldWithOverlays(QWidget):
    """Read-only line edit with an idle-focus hint overlay (clicks pass through to the edit)."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.line_edit = QLineEdit(self)
        self.hint_idle = QLabel(_SHORTCUT_FOCUS_HINT_TEXT, self)
        self.hint_idle.setObjectName("shortcutFocusHint")
        self.hint_idle.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        self.hint_idle.hide()
        self.hint_idle.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignBottom)

    def resizeEvent(self, event):
        self.line_edit.setGeometry(0, 0, self.width(), self.height())
        self._layout_overlays()
        super().resizeEvent(event)

    def _layout_overlays(self):
        m = 6
        if self.hint_idle.isVisible():
            self.hint_idle.adjustSize()
            iw = min(self.hint_idle.width(), max(1, self.width() - 2 * m))
            ih = self.hint_idle.height()
            self.hint_idle.setGeometry(self.width() - iw - m, self.height() - ih - m, iw, ih)
        self.hint_idle.raise_()

    def set_idle_hint_visible(self, visible: bool):
        self.hint_idle.setVisible(visible)
        self._layout_overlays()


class KeyboardShortcutCaptureHelper:
    """
    Two-phase shortcut recording for read-only QLineEdit fields.

    Idle: Tab / Shift+Tab use the normal focus chain; plain Arrow keys move between shortcut fields.
    Click the field, or Space / Enter, to start recording.

    Recording: modifier keys are ignored until a non-modifier key is pressed; the shortcut is
    committed when that non-modifier key is released (chords like Ctrl+Alt+Right work).
    While recording, the field shows a live preview of modifiers and the chord before you release.
    Tab cancels and moves to the next shortcut field; Escape cancels. Focus loss reverts.
    """

    _PLACEHOLDER_IDLE = "Click, Space, or Enter to record"
    _PLACEHOLDER_RECORDING = "Hold keys to make new combo, then release"
    _FOCUS_HINT_TEXT = _SHORTCUT_FOCUS_HINT_TEXT

    def __init__(self, shortcut_widgets: dict, field_overlays: dict | None = None, clear_buttons: dict | None = None):
        self.shortcut_widgets = shortcut_widgets
        self.field_overlays = field_overlays or {}
        self.clear_buttons = clear_buttons or {}
        self.ordered_keys = list(shortcut_widgets.keys())
        self.recording_key = None
        self.backup_text = {}
        self._pending_key = None
        self._pending_mods = None

    def _sync_focus_hint(self, sk: str, obj):
        """Overlay hint when focused and idle; hide while recording or unfocused."""
        c = self.field_overlays.get(sk)
        if c:
            show = bool(obj.hasFocus()) and self.recording_key != sk
            c.set_idle_hint_visible(show)
            return

    def _clear_pending(self):
        self._pending_key = None
        self._pending_mods = None

    def cancel_all_capture(self):
        if self.recording_key and self.recording_key in self.shortcut_widgets:
            w = self.shortcut_widgets[self.recording_key]
            w.setText(self.backup_text.get(self.recording_key, ""))
            w.setPlaceholderText(self._PLACEHOLDER_IDLE)
        self.recording_key = None
        self._clear_pending()
        for _sk, _w in self.shortcut_widgets.items():
            self._sync_focus_hint(_sk, _w)

    def _focus_neighbor(self, current_sk: str, delta: int):
        try:
            idx = self.ordered_keys.index(current_sk)
        except ValueError:
            return
        n = len(self.ordered_keys)
        if n <= 0:
            return
        nxt = self.ordered_keys[(idx + delta) % n]
        w = self.shortcut_widgets.get(nxt)
        if w:
            w.setFocus(Qt.FocusReason.TabFocusReason)

    def _focus_next_field_nonwrap(self, current_sk: str) -> bool:
        try:
            idx = self.ordered_keys.index(current_sk)
        except ValueError:
            return False
        if idx + 1 >= len(self.ordered_keys):
            return False
        nxt = self.shortcut_widgets.get(self.ordered_keys[idx + 1])
        if not nxt:
            return False
        nxt.setFocus(Qt.FocusReason.TabFocusReason)
        return True

    def _focus_clear_for_key(self, sk: str):
        b = self.clear_buttons.get(sk)
        if b:
            b.setFocus(Qt.FocusReason.TabFocusReason)

    def _focus_clear_neighbor(self, current_sk: str, delta: int):
        try:
            idx = self.ordered_keys.index(current_sk)
        except ValueError:
            return
        n = len(self.ordered_keys)
        if n <= 0:
            return
        nxt = self.ordered_keys[(idx + delta) % n]
        b = self.clear_buttons.get(nxt)
        if b:
            b.setFocus(Qt.FocusReason.TabFocusReason)

    def _focus_prev_clear_for_key(self, sk: str) -> bool:
        try:
            idx = self.ordered_keys.index(sk)
        except ValueError:
            return False
        if idx <= 0:
            return False
        prev_key = self.ordered_keys[idx - 1]
        b = self.clear_buttons.get(prev_key)
        if b:
            b.setFocus(Qt.FocusReason.TabFocusReason)
            return True
        return False

    def _abort_recording(self, obj, sk: str):
        obj.setText(self.backup_text.get(sk, ""))
        self.recording_key = None
        self._clear_pending()
        obj.setPlaceholderText(self._PLACEHOLDER_IDLE)
        self._sync_focus_hint(sk, obj)

    def _apply_full_preview(self, obj, sk: str):
        if self._pending_key is None:
            return
        seq = _shortcut_format_sequence(self._pending_mods or Qt.KeyboardModifier.NoModifier, self._pending_key)
        if seq:
            obj.setText(seq)

    def filter_event(self, obj, event) -> bool:
        clear_prop = obj.property("shortcut_clear_key")
        if clear_prop is not None:
            sk = str(clear_prop)
            if event.type() == QEvent.Type.KeyPress:
                if event.key() in (Qt.Key.Key_Tab, Qt.Key.Key_Backtab):
                    backward = event.key() == Qt.Key.Key_Backtab or (
                        event.key() == Qt.Key.Key_Tab and (event.modifiers() & Qt.KeyboardModifier.ShiftModifier)
                    )
                    if backward:
                        w = self.shortcut_widgets.get(sk)
                        if w:
                            w.setFocus(Qt.FocusReason.TabFocusReason)
                    else:
                        if not self._focus_next_field_nonwrap(sk):
                            ww = obj.window()
                            if ww:
                                ww.focusNextPrevChild(True)
                    return True
                if event.modifiers() == Qt.KeyboardModifier.NoModifier:
                    if event.key() in (Qt.Key.Key_Up, Qt.Key.Key_Down):
                        delta = -1 if event.key() == Qt.Key.Key_Up else 1
                        self._focus_clear_neighbor(sk, delta)
                        return True
                    if event.key() == Qt.Key.Key_Left:
                        w = self.shortcut_widgets.get(sk)
                        if w:
                            w.setFocus(Qt.FocusReason.TabFocusReason)
                        return True
            return False

        sk_prop = obj.property("shortcut_key")
        if sk_prop is None:
            return False
        sk = str(sk_prop)

        if event.type() == QEvent.Type.FocusIn:
            self._sync_focus_hint(sk, obj)
            return False

        if event.type() == QEvent.Type.FocusOut:
            c = self.field_overlays.get(sk)
            if c:
                c.set_idle_hint_visible(False)
            if sk and self.recording_key == sk:
                try:
                    obj.setText(self.backup_text.get(sk, ""))
                finally:
                    self.recording_key = None
                    self._clear_pending()
                    obj.setPlaceholderText(self._PLACEHOLDER_IDLE)
            return False

        if event.type() == QEvent.Type.MouseButtonPress:
            if sk not in self.shortcut_widgets:
                return False
            if event.button() != Qt.MouseButton.LeftButton:
                return False
            recording = self.recording_key == sk
            if not recording:
                obj.setFocus(Qt.FocusReason.MouseFocusReason)
                self.recording_key = sk
                self.backup_text[sk] = obj.text()
                self._clear_pending()
                obj.setText("")
                obj.setPlaceholderText(self._PLACEHOLDER_RECORDING)
                self._sync_focus_hint(sk, obj)
                return True
            return False

        if event.type() == QEvent.Type.KeyRelease:
            if self.recording_key != sk:
                return False
            if self._pending_key is None:
                return False
            if event.key() != self._pending_key:
                return False
            seq = _shortcut_format_sequence(self._pending_mods or Qt.KeyboardModifier.NoModifier, self._pending_key)
            if seq:
                obj.setText(seq)
            self.recording_key = None
            self._clear_pending()
            obj.setPlaceholderText(self._PLACEHOLDER_IDLE)
            self._sync_focus_hint(sk, obj)
            return True

        if event.type() != QEvent.Type.KeyPress:
            return False

        recording = self.recording_key == sk

        if not recording:
            if event.key() in (Qt.Key.Key_Tab, Qt.Key.Key_Backtab):
                backward = event.key() == Qt.Key.Key_Backtab or (
                    event.key() == Qt.Key.Key_Tab and (event.modifiers() & Qt.KeyboardModifier.ShiftModifier)
                )
                if backward:
                    if not self._focus_prev_clear_for_key(sk):
                        w = obj.window()
                        if w:
                            w.focusNextPrevChild(False)
                else:
                    self._focus_clear_for_key(sk)
                return True
            if event.modifiers() == Qt.KeyboardModifier.NoModifier and event.key() in (
                Qt.Key.Key_Up,
                Qt.Key.Key_Down,
            ):
                delta = -1 if event.key() == Qt.Key.Key_Up else 1
                self._focus_neighbor(sk, delta)
                return True
            if event.modifiers() == Qt.KeyboardModifier.NoModifier and event.key() == Qt.Key.Key_Right:
                self._focus_clear_for_key(sk)
                return True
            if event.key() in (Qt.Key.Key_Space, Qt.Key.Key_Return, Qt.Key.Key_Enter):
                self.recording_key = sk
                self.backup_text[sk] = obj.text()
                self._clear_pending()
                obj.setText("")
                obj.setPlaceholderText(self._PLACEHOLDER_RECORDING)
                self._sync_focus_hint(sk, obj)
                return True
            return False

        if event.key() == Qt.Key.Key_Escape:
            self._abort_recording(obj, sk)
            return True

        if event.key() in (Qt.Key.Key_Tab, Qt.Key.Key_Backtab):
            self._abort_recording(obj, sk)
            forward = event.key() == Qt.Key.Key_Tab and not (event.modifiers() & Qt.KeyboardModifier.ShiftModifier)
            if forward:
                self._focus_clear_for_key(sk)
            else:
                if not self._focus_prev_clear_for_key(sk):
                    w = obj.window()
                    if w:
                        w.focusNextPrevChild(False)
            return True

        if self._pending_key is not None:
            # Main key is down; ignore repeat/noise until KeyRelease finalizes.
            return True

        if _shortcut_is_modifier_only_key(event.key()):
            obj.setText(_shortcut_preview_modifiers_only(event.modifiers()))
            return True

        self._pending_mods = event.modifiers()
        self._pending_key = event.key()
        self._apply_full_preview(obj, sk)
        return True


class KeyboardShortcutsDialog(QDialog):
    """Dialog for customizing keyboard shortcuts. Theme-aware via parent get_palette()."""
    
    # Default shortcuts
    DEFAULT_SHORTCUTS = {
        "play_pause": "Ctrl+Alt+Space",
        "next_track": "Ctrl+Alt+Right",
        "previous_track": "Ctrl+Alt+Left",
        "next_album": "Ctrl+Shift+Alt+Right",
        "previous_album": "Ctrl+Shift+Alt+Left",
        "volume_up": "Ctrl+Shift+Up",
        "volume_down": "Ctrl+Shift+Down",
        "mute": "Ctrl+Shift+M",
        "toggle_playlist": "Ctrl+Alt+P",
        "toggle_playlist_expand": "Ctrl+Shift+Alt+P",
        "cycle_app_mode": "Ctrl+Alt+M",
    }
    
    def __init__(self, parent=None, current_shortcuts=None):
        super().__init__(parent)
        self.parent_window = parent
        self.setWindowTitle("Keyboard Shortcuts")
        self.setMinimumSize(600, 500)
        
        # Default (dark) styles; _apply_theme_styles() overwrites when parent has get_palette()
        self.setStyleSheet("""
            QDialog { background-color: #2b2b2b; color: #e0e0e0; }
            QLabel { color: #e0e0e0; }
            QLabel#shortcutFocusHint { color: #888888; font-size: 11px; }
            QLineEdit {
                background-color: #1e1e1e;
                color: #e0e0e0;
                border: 1px solid #3a3a3a;
                border-radius: 4px;
                padding: 4px;
            }
            QLineEdit:focus { border: 1px solid #4a90e2; }
            QPushButton {
                background-color: #3a3a3a;
                color: #e0e0e0;
                border: 1px solid #4a4a4a;
                border-radius: 4px;
                padding: 6px 12px;
            }
            QPushButton:hover { background-color: #4a4a4a; }
            QPushButton:pressed { background-color: #2a2a2a; }
        """)
        
        layout = QVBoxLayout(self)
        
        # Description (theme color via object name in _apply_theme_styles)
        desc_label = QLabel(
            "Select a Shortcut field to toggle recording and press a new key combo."
        )
        desc_label.setObjectName("shortcutsDescLabel")
        desc_label.setWordWrap(True)
        layout.addWidget(desc_label)
        
        # Shortcuts table
        self.shortcut_widgets = {}
        self.field_overlays = {}
        self.clear_buttons = {}
        shortcuts_layout = QVBoxLayout()
        
        # Define shortcuts with labels
        shortcuts_def = [
            ("play_pause", "Play/Pause"),
            ("next_track", "Next Track"),
            ("previous_track", "Previous Track"),
            ("next_album", "Next Album"),
            ("previous_album", "Previous Album"),
            ("volume_up", "Volume Up"),
            ("volume_down", "Volume Down"),
            ("mute", "Mute"),
            ("toggle_playlist", "Toggle Playlist"),
            ("toggle_playlist_expand", "Expand/Collapse Playlist"),
            ("cycle_app_mode", "Cycle App Mode"),
        ]
        
        for key, label in shortcuts_def:
            row_layout = QHBoxLayout()
            
            # Label
            label_widget = QLabel(label + ":")
            label_widget.setMinimumWidth(150)
            row_layout.addWidget(label_widget)
            
            field = ShortcutFieldWithOverlays(self)
            shortcut_input = field.line_edit
            shortcut_input.setPlaceholderText(KeyboardShortcutCaptureHelper._PLACEHOLDER_IDLE)
            shortcut_input.setReadOnly(True)
            shortcut_input.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
            
            # Load current shortcut (empty string in settings = user disabled)
            if current_shortcuts and key in current_shortcuts:
                v = current_shortcuts[key]
                shortcut_input.setText("" if v is None else str(v))
            elif key in self.DEFAULT_SHORTCUTS:
                shortcut_input.setText(self.DEFAULT_SHORTCUTS[key])
            
            shortcut_input.setProperty("shortcut_key", key)
            field.setMinimumHeight(max(26, shortcut_input.sizeHint().height()))
            
            row_layout.addWidget(field, 1)
            
            # Clear button
            clear_btn = QPushButton("Clear")
            clear_btn.setProperty("shortcut_clear_key", key)
            clear_btn.clicked.connect(lambda checked, k=key: self.clear_shortcut(k))
            row_layout.addWidget(clear_btn)
            
            shortcuts_layout.addLayout(row_layout)
            self.shortcut_widgets[key] = shortcut_input
            self.field_overlays[key] = field
            self.clear_buttons[key] = clear_btn
        
        self._shortcut_capture = KeyboardShortcutCaptureHelper(
            self.shortcut_widgets, self.field_overlays, self.clear_buttons
        )
        for _w in self.shortcut_widgets.values():
            _w.installEventFilter(self)
        for _b in self.clear_buttons.values():
            _b.installEventFilter(self)
        ordered_keys = [k for k, _ in shortcuts_def]
        for i, k in enumerate(ordered_keys):
            f = self.shortcut_widgets.get(k)
            b = self.clear_buttons.get(k)
            if f and b:
                self.setTabOrder(f, b)
            if b and i + 1 < len(ordered_keys):
                nf = self.shortcut_widgets.get(ordered_keys[i + 1])
                if nf:
                    self.setTabOrder(b, nf)
        
        layout.addLayout(shortcuts_layout)
        layout.addStretch()
        
        # Buttons
        buttons_layout = QHBoxLayout()
        buttons_layout.addStretch()
        
        reset_btn = QPushButton("Reset to Defaults")
        reset_btn.clicked.connect(self.reset_to_defaults)
        buttons_layout.addWidget(reset_btn)
        if ordered_keys:
            last_clear = self.clear_buttons.get(ordered_keys[-1])
            if last_clear:
                self.setTabOrder(last_clear, reset_btn)
        
        cancel_btn = QPushButton("Cancel")
        cancel_btn.clicked.connect(self.reject)
        buttons_layout.addWidget(cancel_btn)
        
        ok_btn = QPushButton("OK")
        ok_btn.clicked.connect(self.accept)
        ok_btn.setDefault(True)
        buttons_layout.addWidget(ok_btn)
        
        layout.addLayout(buttons_layout)
        
        self.current_shortcuts = current_shortcuts or {}
        self._apply_theme_styles()
    
    def _apply_theme_styles(self):
        """Apply current theme palette from parent window so dialog matches app theme."""
        p = None
        if self.parent_window and hasattr(self.parent_window, "get_palette"):
            p = self.parent_window.get_palette()
        if not p:
            return
        bg_main = p.get("bg_main", "#2b2b2b")
        text_primary = p.get("text_primary", "#e0e0e0")
        text_disabled = p.get("text_disabled", "#666666")
        accent = p.get("accent", "#4a90e2")
        border = p.get("border", "#4a4a4a")
        # Button and field background: same as notification buttons / progress bar — #e8e8e8 in light, lighter-than-bg in dark
        is_light = _hex_luminance(bg_main) > 0.5
        if is_light:
            bg_btn = "#e8e8e8"
            bg_btn_hover = "#d0d0d0"
            bg_btn_pressed = "#c0c0c0"
        else:
            bg_btn = _lighten_hex(bg_main, 0.12)
            bg_btn_hover = _lighten_hex(bg_main, 0.18)
            bg_btn_pressed = _lighten_hex(bg_main, 0.06)
        self.setStyleSheet(f"""
            QDialog {{ background-color: {bg_main}; color: {text_primary}; }}
            QLabel {{ color: {text_primary}; }}
            QLabel#shortcutsDescLabel {{ color: {text_primary}; padding: 10px; }}
            QLabel#shortcutFocusHint {{ color: {text_disabled}; font-size: 11px; }}
            QLineEdit {{
                background-color: {bg_btn};
                color: {text_primary};
                border: 1px solid {border};
                border-radius: 4px;
                padding: 4px;
            }}
            QLineEdit:focus {{ border: 1px solid {accent}; }}
            QPushButton {{
                background-color: {bg_btn};
                color: {text_primary};
                border: 1px solid {border};
                border-radius: 4px;
                padding: 6px 12px;
            }}
            QPushButton:hover {{ background-color: {bg_btn_hover}; }}
            QPushButton:pressed {{ background-color: {bg_btn_pressed}; }}
            QPushButton:disabled {{ color: {text_disabled}; }}
        """)
    
    def showEvent(self, event):
        super().showEvent(event)
        self._apply_theme_styles()
    
    def eventFilter(self, obj, event):
        """Capture key presses in shortcut input fields (two-phase: Space/Enter arms recording)."""
        cap = getattr(self, "_shortcut_capture", None)
        if cap is not None and cap.filter_event(obj, event):
            return True
        return super().eventFilter(obj, event)

    def mousePressEvent(self, event):
        cap = getattr(self, "_shortcut_capture", None)
        if cap is not None and cap.recording_key:
            rec_field = cap.shortcut_widgets.get(cap.recording_key)
            if rec_field is not None:
                target = QApplication.widgetAt(event.globalPosition().toPoint())
                inside_recording_field = bool(target and (target is rec_field or rec_field.isAncestorOf(target)))
                if not inside_recording_field:
                    cap.cancel_all_capture()
                    rec_field.clearFocus()
        target = QApplication.widgetAt(event.globalPosition().toPoint())
        focused = QApplication.focusWidget()
        if focused in self.shortcut_widgets.values():
            in_any_field = False
            if target is not None:
                for key, line in self.shortcut_widgets.items():
                    container = self.field_overlays.get(key)
                    if target is line:
                        in_any_field = True
                        break
                    if container is not None and (target is container or container.isAncestorOf(target)):
                        in_any_field = True
                        break
            if not in_any_field:
                focused.clearFocus()
        super().mousePressEvent(event)
    
    def clear_shortcut(self, key):
        """Clear a shortcut"""
        if key in self.shortcut_widgets:
            cap = getattr(self, "_shortcut_capture", None)
            if cap is not None and cap.recording_key == key:
                cap.recording_key = None
                cap._clear_pending()
            w = self.shortcut_widgets[key]
            w.setText("")
            w.setPlaceholderText(KeyboardShortcutCaptureHelper._PLACEHOLDER_IDLE)
            if cap is not None:
                cap._sync_focus_hint(key, w)
    
    def reset_to_defaults(self):
        """Reset all shortcuts to defaults"""
        cap = getattr(self, "_shortcut_capture", None)
        if cap is not None:
            cap.cancel_all_capture()
        for key, widget in self.shortcut_widgets.items():
            if key in self.DEFAULT_SHORTCUTS:
                widget.setText(self.DEFAULT_SHORTCUTS[key])
            else:
                widget.setText("")
            if cap is not None:
                cap._sync_focus_hint(key, widget)
    
    def get_shortcuts(self):
        """All shortcut keys; empty string means user cleared / disabled that action."""
        return {key: widget.text().strip() for key, widget in self.shortcut_widgets.items()}

# ============================================================================
# MEDIA KEY NATIVE EVENT FILTER
# ============================================================================


class NotificationSettingsDialog(QDialog):
    """Dialog for configuring track change notifications. Theme-aware via parent get_palette()."""
    
    def __init__(self, parent=None):
        super().__init__(parent)
        self.parent_window = parent
        self.setWindowTitle("Track Change Notification Settings")
        self.setFixedSize(400, 480)
        # Default (dark) styles; _apply_theme_styles() overwrites when parent has get_palette()
        self.setStyleSheet("""
            QDialog {
                background-color: #2b2b2b;
                color: #e0e0e0;
            }
            QLabel { color: #e0e0e0; }
            QCheckBox { color: #e0e0e0; }
            QRadioButton { color: #e0e0e0; }
            QSlider { background-color: #2b2b2b; }
            QSlider::groove:horizontal {
                background-color: #3a3a3a;
                height: 6px;
                border-radius: 3px;
            }
            QSlider::handle:horizontal {
                background-color: #4a90e2;
                width: 16px;
                height: 16px;
                margin: -5px 0;
                border-radius: 8px;
            }
            QSlider::handle:horizontal:hover { background-color: #5aa0f2; }
            QSlider::sub-page:horizontal { background-color: #4a90e2; }
            QSlider::add-page:horizontal { background-color: #3a3a3a; }
            QWidget#themedMenuCombo QPushButton#themedMenuComboTrigger {
                background-color: #3a3a3a;
                color: #e0e0e0;
                border: 1px solid #555;
                border-radius: 4px;
                padding: 4px 8px;
                text-align: left;
            }
            QPushButton {
                background-color: #3a3a3a;
                color: #e0e0e0;
                border: 1px solid #555;
                border-radius: 4px;
                padding: 6px 12px;
            }
            QPushButton:hover { background-color: #4a4a4a; }
        """)
        
        layout = QVBoxLayout(self)
        layout.setSpacing(15)
        layout.setContentsMargins(20, 20, 20, 20)
        
        # Enable checkbox
        self.enable_checkbox = QCheckBox("Enable Track Change Notifications", self)
        settings = getattr(parent, 'settings', {}) if parent else {}
        self.enable_checkbox.setChecked(settings.get('track_notification_enabled', True))
        layout.addWidget(self.enable_checkbox)
        
        # Duration setting with slider
        duration_label = QLabel("Display duration:", self)
        layout.addWidget(duration_label)
        
        # Value label showing current duration
        current_duration = settings.get('track_notification_duration', 5)
        self.duration_value_label = QLabel(f"{current_duration} seconds", self)
        self.duration_value_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.duration_value_label.setStyleSheet("font-size: 14px; font-weight: bold;")
        layout.addWidget(self.duration_value_label)
        
        # Slider
        self.duration_slider = QSlider(Qt.Orientation.Horizontal, self)
        self.duration_slider.setMinimum(3)
        self.duration_slider.setMaximum(60)
        current_duration = settings.get('track_notification_duration', 5)
        self.duration_slider.setValue(max(3, min(current_duration, 60)))  # Clamp to valid range
        self.duration_slider.setTickPosition(QSlider.TickPosition.TicksBelow)
        self.duration_slider.setTickInterval(5)
        
        def update_duration_label(value):
            self.duration_value_label.setText(f"{value} seconds")
        
        self.duration_slider.valueChanged.connect(update_duration_label)
        layout.addWidget(self.duration_slider)
        
        self.fade_checkbox = QCheckBox("Fade in/out", self)
        self.fade_checkbox.setChecked(settings.get("track_notification_fade", True))
        self.fade_checkbox.setToolTip(
            "Animate notification show and dismiss. Turn off for instant show/hide "
            "(can reduce flicker on some displays)."
        )
        layout.addWidget(self.fade_checkbox)
        
        # Info label
        #duration_info_label = QLabel("Range: 3 - 60 seconds")
        #duration_info_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        #self._duration_info_label = duration_info_label  # for theme refresh
        #duration_info_label.setStyleSheet("color: #a0a0a0; font-size: 11px;")
        #layout.addWidget(duration_info_label)
        
        # Position setting
        position_layout = QHBoxLayout()
        position_label = QLabel("Position:", self)
        position_layout.addWidget(position_label)
        
        self.position_combo = ThemedMenuCombo(self)
        self.position_combo.addItems([
            "Top Left",
            "Top Center",
            "Top Right",
            "Bottom Left",
            "Bottom Center",
            "Bottom Right",
            "Center"
        ])
        current_position = settings.get('track_notification_position', 'bottom-right')
        position_map = {
            'top-left': 0,
            'top-center': 1,
            'top-right': 2,
            'bottom-left': 3,
            'bottom-center': 4,
            'bottom-right': 5,
            'center': 6
        }
        self.position_combo.setCurrentIndex(position_map.get(current_position, 5))
        position_layout.addWidget(self.position_combo)
        position_layout.addStretch()
        layout.addLayout(position_layout)
        
        # Monitor / display setting
        monitor_layout = QHBoxLayout()
        monitor_label = QLabel("Display on:", self)
        monitor_layout.addWidget(monitor_label)
        self.monitor_combo = ThemedMenuCombo(self)
        screens = QApplication.screens()
        for i, screen in enumerate(screens):
            name = screen.name() if hasattr(screen, 'name') and screen.name() else None
            if name:
                monitor_label_text = f"Display {i + 1} ({name})"
            else:
                monitor_label_text = f"Display {i + 1}"
            self.monitor_combo.addItem(monitor_label_text, i)
        current_screen = settings.get('track_notification_screen', 0)
        screen_count = self.monitor_combo.count()
        if screen_count > 0:
            idx = max(0, min(current_screen, screen_count - 1))
            self.monitor_combo.setCurrentIndex(idx)
        monitor_layout.addWidget(self.monitor_combo)
        monitor_layout.addStretch()
        layout.addLayout(monitor_layout)
        
        layout.addStretch()
        
        # Buttons
        button_layout = QHBoxLayout()
        button_layout.addStretch()
        
        ok_btn = QPushButton("OK", self)
        ok_btn.clicked.connect(self.accept)
        button_layout.addWidget(ok_btn)
        
        cancel_btn = QPushButton("Cancel", self)
        cancel_btn.clicked.connect(self.reject)
        button_layout.addWidget(cancel_btn)
        
        layout.addLayout(button_layout)
        
        self._apply_theme_styles()
    
    def _apply_theme_styles(self):
        """Apply current theme palette from parent window so dialog matches app theme.
        Uses same button/field style as Keyboard Shortcuts (notification-style: #e8e8e8 in light, lightened bg in dark)."""
        p = None
        if self.parent_window and hasattr(self.parent_window, "get_palette"):
            p = self.parent_window.get_palette()
        if not p:
            return
        bg_main = p.get("bg_main", "#2b2b2b")
        text_primary = p.get("text_primary", "#e0e0e0")
        text_secondary = p.get("text_secondary", "#b0b0b0")
        text_disabled = p.get("text_disabled", "#666666")
        accent = p.get("accent", "#4a90e2")
        accent_hover = p.get("accent_hover", accent)
        border = p.get("border", "#555")
        # Same as Keyboard Shortcuts: button/field bg #e8e8e8 in light, lightened in dark
        is_light = _hex_luminance(bg_main) > 0.5
        if is_light:
            bg_btn = "#e8e8e8"
            bg_btn_hover = "#d0d0d0"
            bg_btn_pressed = "#c0c0c0"
        else:
            bg_btn = _lighten_hex(bg_main, 0.12)
            bg_btn_hover = _lighten_hex(bg_main, 0.18)
            bg_btn_pressed = _lighten_hex(bg_main, 0.06)
        text_on_accent = "#ffffff" if _hex_luminance(accent) <= 0.5 else "#1e1e1e"
        self.setStyleSheet(f"""
            QDialog {{ background-color: {bg_main}; color: {text_primary}; }}
            QLabel {{ color: {text_primary}; }}
            QCheckBox {{ color: {text_primary}; }}
            QCheckBox::indicator {{
                width: 16px; height: 16px;
                background-color: {bg_btn};
                border: 1px solid {border};
                border-radius: 3px;
            }}
            QCheckBox::indicator:checked {{ background-color: {accent}; border-color: {accent}; }}
            QRadioButton {{ color: {text_primary}; }}
            QRadioButton::indicator {{
                width: 16px; height: 16px;
                border-radius: 8px;
                background-color: {bg_btn};
                border: 1px solid {border};
            }}
            QRadioButton::indicator:checked {{ background-color: {accent}; border-color: {accent}; }}
            QSlider {{ background-color: transparent; }}
            QSlider::groove:horizontal {{
                background-color: {bg_btn};
                height: 6px;
                border-radius: 3px;
            }}
            QSlider::handle:horizontal {{
                background-color: {accent};
                width: 16px; height: 16px;
                margin: -5px 0;
                border-radius: 8px;
            }}
            QSlider::handle:horizontal:hover {{ background-color: {accent_hover}; }}
            QSlider::sub-page:horizontal {{ background-color: {accent}; }}
            QSlider::add-page:horizontal {{ background-color: {bg_btn}; }}
            QWidget#themedMenuCombo QPushButton#themedMenuComboTrigger {{
                background-color: {bg_btn};
                color: {text_primary};
                border: 1px solid {border};
                border-radius: 4px;
                padding: 4px 8px;
                text-align: left;
            }}
            QWidget#themedMenuCombo QPushButton#themedMenuComboTrigger:hover {{ background-color: {bg_btn_hover}; }}
            QWidget#themedMenuCombo QPushButton#themedMenuComboTrigger:focus {{ border: 1px solid {accent}; outline: none; }}
            QWidget#themedMenuCombo QPushButton#themedMenuComboTrigger:disabled {{ color: {text_disabled}; }}
            QPushButton {{
                background-color: {bg_btn};
                color: {text_primary};
                border: 1px solid {border};
                border-radius: 4px;
                padding: 6px 12px;
            }}
            QPushButton:hover {{ background-color: {bg_btn_hover}; }}
            QPushButton:pressed {{ background-color: {bg_btn_pressed}; }}
            QPushButton:disabled {{ color: {text_disabled}; }}
        """)
        apply_themed_menu_combo_palettes(self, p)
        if getattr(self, "_duration_info_label", None):
            self._duration_info_label.setStyleSheet(f"color: {text_secondary}; font-size: 11px;")
    
    def showEvent(self, event):
        super().showEvent(event)
        self._apply_theme_styles()
    
    def get_settings(self):
        """Get current settings from dialog."""
        position_map = {
            0: 'top-left',
            1: 'top-center',
            2: 'top-right',
            3: 'bottom-left',
            4: 'bottom-center',
            5: 'bottom-right',
            6: 'center'
        }
        screen_index = self.monitor_combo.currentData() if self.monitor_combo.currentData() is not None else self.monitor_combo.currentIndex()
        return {
            'track_notification_enabled': self.enable_checkbox.isChecked(),
            'track_notification_duration': self.duration_slider.value(),
            'track_notification_fade': self.fade_checkbox.isChecked(),
            'track_notification_position': position_map.get(self.position_combo.currentIndex(), 'bottom-right'),
            'track_notification_screen': screen_index,
            'track_notification_trigger': 'both'
        }


# ============================================================================
# THEME PICKER DIALOG
# ============================================================================

def _make_swatch_pixmap(hex_colors, cell_w=12, h=14, border_hex="#555"):
    """Create a small pixmap showing horizontal color swatches. hex_colors = list of #RRGGBB."""
    if not hex_colors:
        return QPixmap()
    n = len(hex_colors)
    spacing = 2
    w = n * cell_w + (n - 1) * spacing
    pix = QPixmap(max(w, 1), max(h, 1))
    pix.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pix)
    try:
        border = QColor(border_hex)
        for i, hex_str in enumerate(hex_colors):
            x = i * (cell_w + spacing)
            try:
                c = QColor(hex_str)
                painter.fillRect(x, 0, cell_w, h, c)
                painter.setPen(border)
                painter.drawRect(x, 0, cell_w - 1, h - 1)
            except Exception:
                pass
    finally:
        painter.end()
    return pix


_BUILTIN_PLAYER_THEME_TOOLTIPS = {
    "dark": "Default Dark Theme",
    "light": "Default Light Theme",
    "album": (
        "Theme samples from currently playing Bandcamp album cover"
    ),
}


def _builtin_player_theme_tooltip(theme_key):
    return _BUILTIN_PLAYER_THEME_TOOLTIPS.get((theme_key or "").strip())


def _apply_builtin_theme_row_tooltip(theme_key, row, check, name_label, swatch_label, *, folder_name=None):
    """Hover help for built-in Dark / Light / Album rows (not custom folder themes)."""
    if folder_name:
        return
    tip = _builtin_player_theme_tooltip(theme_key)
    if not tip:
        return
    for widget in (row, check, name_label, swatch_label):
        widget.setToolTip(tip)


class ThemePickerDialog(QDialog):
    """Theme picker: built-in + custom dark/light with palette swatches. Click a row to apply; dialog stays open."""

    # Only the 3 colors that define theme identity (Player uses more in UI, but these are the main preview)
    SWATCH_KEYS = ("bg_main", "accent", "text_primary")

    def __init__(self, parent=None):
        super().__init__(parent)
        self.parent_window = parent
        self.setWindowTitle("Theme")
        self.setMinimumSize(520, 420)
        self.setSizePolicy(self.sizePolicy().horizontalPolicy(), self.sizePolicy().verticalPolicy())
        self._row_widgets = []  # list of (theme_key, stem_or_none, row_widget, check_label)
        self.setStyleSheet("""
            QDialog { background-color: #2b2b2b; color: #e0e0e0; }
            QLabel { color: #e0e0e0; }
            QPushButton {
                background-color: #3a3a3a; color: #e0e0e0;
                border: 1px solid #4a4a4a; border-radius: 4px;
                padding: 6px 12px;
            }
            QPushButton:hover { background-color: #4a4a4a; }
            QFrame#themeRow:hover { background-color: #3a3a3a; }
        """)
        self._build_ui()

    def _build_ui(self):
        layout = QVBoxLayout(self)
        layout.setSpacing(12)
        layout.setContentsMargins(16, 8, 16, 16)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(scroll.horizontalScrollBarPolicy())
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setBackgroundRole(scroll.backgroundRole())
        self._theme_scroll = scroll
        scroll_content = QWidget()
        self._theme_scroll_content = scroll_content
        scroll_content.setObjectName("themeScrollContent")
        # Prevent content from stretching when accordions are closed: use Maximum vertical policy
        # so the widget stays only as tall as its content (constant line height).
        scroll_content.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Maximum)
        self._scroll_layout = QVBoxLayout(scroll_content)
        self._scroll_layout.setSpacing(0)
        self._scroll_layout.setContentsMargins(0, 0, 0, 8)
        scroll.setWidget(scroll_content)
        layout.addWidget(scroll, 1)

        self._populate_themes()

        btn_layout = QHBoxLayout()
        btn_layout.addStretch()
        create_btn = QPushButton("Create Theme")
        create_btn.setToolTip("Create a new theme from the current theme")
        def on_create_theme():
            try:
                from modules.themes import get_color_scheme_folders
            except ImportError:
                return
            folders = get_color_scheme_folders()
            settings = getattr(self.parent_window, "settings", None) or {}
            default_folder = settings.get("custom_theme_folder") or "Dark"
            if folders and default_folder not in folders:
                default_folder = folders[0]
            popup = ThemeEditPopup(self, default_folder, "New_theme", "New theme", self._refresh_themes, create_new=True)
            popup.setWindowModality(Qt.WindowModality.NonModal)
            popup.finished.connect(lambda r, p=popup: self._on_theme_edit_popup_finished(r, p))
            popup.show()
        create_btn.clicked.connect(on_create_theme)
        btn_layout.addWidget(create_btn)
        open_btn = QPushButton("Open Themes Folder")
        open_btn.setToolTip("Open the Themes folder in your file manager")
        open_btn.clicked.connect(self._open_color_scheme_folder)
        btn_layout.addWidget(open_btn)
        refresh_btn = QPushButton("Refresh")
        refresh_btn.setToolTip("Reload the theme list from disk")
        refresh_btn.clicked.connect(self._refresh_themes)
        btn_layout.addWidget(refresh_btn)
        clear_btn = QPushButton("Clear Cache")
        clear_btn.setToolTip("Clear cached album theme colors")
        clear_btn.clicked.connect(self._clear_theme_cache)
        btn_layout.addWidget(clear_btn)
        close_btn = QPushButton("Close")
        close_btn.clicked.connect(self.accept)
        btn_layout.addWidget(close_btn)
        btn_layout.addStretch()
        layout.addLayout(btn_layout)

        self._apply_theme_styles()

    def _palette_to_swatch_list(self, pal):
        """Return list of hex strings for swatch strip from a palette dict."""
        out = []
        for k in self.SWATCH_KEYS:
            v = (pal or {}).get(k)
            if v:
                out.append(v)
        return out if out else ["#2b2b2b", "#4a90e2", "#e0e0e0"]

    def _populate_themes(self, *, invalidate_album_url_cache=False):
        if invalidate_album_url_cache:
            try:
                from modules.themes import clear_album_url_cache
                clear_album_url_cache()
            except Exception:
                pass
        for _ in range(self._scroll_layout.count()):
            child = self._scroll_layout.takeAt(0)
            if child and child.widget():
                child.widget().deleteLater()
        self._row_widgets.clear()

        try:
            from modules.themes import (
                load_custom_theme, get_color_scheme_dir, get_color_scheme_folders,
                get_custom_themes_in_folder, DARK_THEME, LIGHT_THEME,
            )
        except ImportError:
            self._scroll_layout.addWidget(QLabel("Theme module not available."))
            return

        base_dir = get_color_scheme_dir()
        settings = getattr(self.parent_window, "settings", None) or {}
        current_theme = settings.get("theme", "light")
        current_stem = settings.get("custom_theme", "")
        current_folder = settings.get("custom_theme_folder", "")
        p_dialog = None
        if self.parent_window:
            try:
                from modules.themes import get_palette_for_settings_dialog
                p_dialog = get_palette_for_settings_dialog(self.parent_window)
            except Exception:
                if hasattr(self.parent_window, "get_palette"):
                    p_dialog = self.parent_window.get_palette()
        arrow_color_dialog = _theme_accordion_chevron_color(p_dialog)

        def add_section(title):
            lab = QLabel(title)
            lab.setObjectName("themeSectionLabel")
            self._scroll_layout.addWidget(lab)

        def add_row(theme_key, stem, display_name, colors, target_layout=None, folder_name=None):
            row = QFrame()
            row.setObjectName("themeRow")
            row.setCursor(Qt.CursorShape.PointingHandCursor)
            row.setProperty("theme_key", theme_key)
            row.setProperty("theme_stem", stem or "")
            row.setProperty("theme_folder", folder_name or "")
            row_layout = QHBoxLayout(row)
            row_layout.setContentsMargins(6, 4, 6, 4)
            row_layout.setSpacing(10)
            check = QLabel("")
            check.setFixedWidth(18)
            check.setCursor(Qt.CursorShape.PointingHandCursor)
            check.setObjectName("themeCheck")
            row_layout.addWidget(check)
            name_label = QLabel(display_name)
            name_label.setCursor(Qt.CursorShape.PointingHandCursor)
            name_label.setObjectName("themeName")
            row_layout.addWidget(name_label)
            row_layout.addStretch()
            swatch_label = QLabel()
            swatch_label.setObjectName("themeRowSwatch")
            swatch_label.setPixmap(_make_swatch_pixmap(colors))
            swatch_label.setCursor(Qt.CursorShape.PointingHandCursor)
            row_layout.addWidget(swatch_label)
            _apply_builtin_theme_row_tooltip(
                theme_key, row, check, name_label, swatch_label, folder_name=folder_name
            )

            def on_row_click(event=None):
                if event and event.button() != Qt.MouseButton.LeftButton:
                    return
                self._apply_theme(theme_key, stem, folder_name)

            row.mousePressEvent = lambda e: on_row_click(e)
            for w in (check, name_label, swatch_label):
                w.mousePressEvent = lambda e, key=theme_key, s=stem, fn=folder_name: (on_row_click(e) if e.button() == Qt.MouseButton.LeftButton else None)
                w.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
            layout = target_layout if target_layout is not None else self._scroll_layout
            layout.addWidget(row)
            self._row_widgets.append((theme_key, stem, row, check))

        def add_collapsible_section(title, start_collapsed=False):
            header = QFrame()
            header.setObjectName("themeSectionHeader")
            header.setCursor(Qt.CursorShape.PointingHandCursor)
            header_layout = QHBoxLayout(header)
            header_layout.setContentsMargins(0, 4, 0, 2)
            header_layout.setSpacing(6)
            arrow = QLabel()
            arrow.setObjectName("themeSectionArrow")
            arrow.setCursor(Qt.CursorShape.PointingHandCursor)
            arrow.setFocusPolicy(Qt.FocusPolicy.NoFocus)
            _set_theme_accordion_arrow(arrow, not start_collapsed, arrow_color_dialog)
            title_lab = QLabel(title)
            title_lab.setObjectName("themeSectionLabel")
            title_lab.setCursor(Qt.CursorShape.PointingHandCursor)
            title_lab.setFocusPolicy(Qt.FocusPolicy.NoFocus)
            header_layout.addWidget(arrow)
            header_layout.addWidget(title_lab)
            header_layout.addStretch()
            content = QWidget()
            content.setObjectName("themeSectionContent")
            content.setVisible(not start_collapsed)
            content_layout = QVBoxLayout(content)
            content_layout.setContentsMargins(0, 0, 0, 0)
            content_layout.setSpacing(0)
            container = QWidget()
            container_layout = QVBoxLayout(container)
            container_layout.setContentsMargins(0, 0, 0, 0)
            container_layout.setSpacing(0)
            container_layout.addWidget(header)
            container_layout.addWidget(content)
            self._scroll_layout.addWidget(container)

            def toggle():
                visible = content.isVisible()
                content.setVisible(not visible)
                p = _palette_for_theme_picker_accordion(self)
                cc = _theme_accordion_chevron_color(p)
                _set_theme_accordion_arrow(arrow, content.isVisible(), cc)

            def on_header_click(e):
                if e and e.button() == Qt.MouseButton.LeftButton:
                    toggle()

            header.mousePressEvent = on_header_click
            arrow.mousePressEvent = on_header_click
            title_lab.mousePressEvent = on_header_click
            return content_layout

        #add_section("Built-in")
        add_row("dark", None, "Dark", self._palette_to_swatch_list(DARK_THEME))
        add_row("light", None, "Light", self._palette_to_swatch_list(LIGHT_THEME))
        add_row("album", None, "Album (URL's Theme)", self._palette_to_swatch_list(
            getattr(self.parent_window, "_album_colors", None) or {"bg_main": "#2b2b2b", "accent": "#4a90e2", "text_primary": "#e0e0e0", "border": "#3a3a3a", "bg_hover": "#3a3a3a"}
        ))
        for folder_name in get_color_scheme_folders():
            folder_layout = add_collapsible_section(folder_name, start_collapsed=True)
            for display_name, stem in get_custom_themes_in_folder(folder_name):
                path = base_dir / folder_name / f"{stem}.css"
                pal = load_custom_theme(path)
                fallback = ["#1a1a1a", "#4a90e2", "#e0e0e0"] if folder_name != "Light" else ["#f0f0f0", "#2563eb", "#1e1e1e"]
                add_row("custom_folder", stem, display_name, self._palette_to_swatch_list(pal) or fallback, target_layout=folder_layout, folder_name=folder_name)

        self._update_check_marks(current_theme, current_stem)

    def _update_check_marks(self, current_theme, current_stem):
        settings = getattr(self.parent_window, "settings", None) or {}
        current_folder = settings.get("custom_theme_folder", "")
        for theme_key, stem, row, check in self._row_widgets:
            row_folder = row.property("theme_folder") or ""
            if theme_key == "custom_folder":
                folder_match = (current_theme == "custom_folder" and (row_folder or "") == (current_folder or "")) or (current_theme == "custom_dark" and row_folder == "Dark") or (current_theme == "custom_light" and row_folder == "Light")
                selected = folder_match and (stem or "") == (current_stem or "")
            else:
                selected = (theme_key == current_theme and (stem or "") == (current_stem or ""))
            if selected:
                check.setText("✓")
                row.setObjectName("themeRowSelected")
            else:
                check.setText("")
                row.setObjectName("themeRow")

    def _apply_theme(self, theme_key, stem, folder_name=None):
        if not self.parent_window or not hasattr(self.parent_window, "settings"):
            return
        self.parent_window.settings["theme"] = theme_key
        self.parent_window.settings["custom_theme"] = stem or ""
        if theme_key == "custom_folder" and folder_name:
            self.parent_window.settings["custom_theme_folder"] = folder_name
        else:
            self.parent_window.settings["custom_theme_folder"] = ""
        if hasattr(self.parent_window, "save_settings"):
            self.parent_window.save_settings()
        if theme_key == "album":
            if hasattr(self.parent_window, "_sample_album_colors"):
                self.parent_window._sample_album_colors()
        else:
            if hasattr(self.parent_window, "apply_theme"):
                self.parent_window.apply_theme()
        self._update_check_marks(theme_key, stem)
        self._apply_theme_styles()

    def _refresh_themes(self):
        self._populate_themes(invalidate_album_url_cache=True)
        self._apply_theme_styles()

    def _refresh_themes_list_only(self):
        """Reload theme rows from disk without full dialog stylesheet (player theme unchanged)."""
        self._populate_themes()
        self._apply_theme_styles()

    def _on_theme_edit_popup_finished(self, result, popup=None):
        """After Save: full Settings refresh only if the saved file is the active player theme; else reload list like Close."""
        if result != QDialog.DialogCode.Accepted:
            return
        pw = getattr(self, "parent_window", None)
        if popup is None:
            self._refresh_themes()
            return
        folder = getattr(popup, "_folder_name", None) or ""
        stem = getattr(popup, "_stem", None) or ""
        if _theme_edit_saved_file_matches_player(pw, folder, stem):
            self._refresh_themes()
        else:
            self._refresh_themes_list_only()
        if pw is not None and getattr(pw, "_theme_edit_skip_next_settings_full_sync", False):
            QTimer.singleShot(0, lambda p=pw: setattr(p, "_theme_edit_skip_next_settings_full_sync", False))

    def _open_color_scheme_folder(self):
        try:
            from modules.themes import get_color_scheme_dir
            folder = get_color_scheme_dir()
            if folder.exists():
                QDesktopServices.openUrl(QUrl.fromLocalFile(str(folder.resolve())))
            else:
                show_themed_small_ok_dialog(self, "Theme", "Themes folder not found.")
        except Exception as e:
            show_themed_small_ok_dialog(self, "Theme", f"Could not open folder: {e}")

    def _clear_theme_cache(self):
        if self.parent_window and hasattr(self.parent_window, "_clear_theme_cache"):
            self.parent_window._clear_theme_cache()
        self._apply_theme_styles()

    def _apply_theme_styles(self):
        """Apply current theme palette from parent (same pattern as NotificationSettingsDialog)."""
        p = None
        if self.parent_window and hasattr(self.parent_window, "get_palette"):
            p = self.parent_window.get_palette()
        if not p:
            return
        bg_main = p.get("bg_main", "#2b2b2b")
        text_primary = p.get("text_primary", "#e0e0e0")
        text_secondary = p.get("text_secondary", "#b0b0b0")
        text_disabled = p.get("text_disabled", "#666666")
        border = p.get("border", "#3a3a3a")
        accent = p.get("accent", "#4a90e2")
        accent_hover = p.get("accent_hover", accent)
        bg_hover = p.get("bg_hover", "#3a3a3a")
        text_on_accent = "#ffffff" if _hex_luminance(accent) <= 0.5 else "#1e1e1e"
        chevron_color = _theme_accordion_chevron_color(p)
        is_light = _hex_luminance(bg_main) > 0.5
        if is_light:
            bg_btn = "#e8e8e8"
            bg_btn_hover = "#d0d0d0"
            bg_btn_pressed = "#c0c0c0"
        else:
            bg_btn = _lighten_hex(bg_main, 0.12)
            bg_btn_hover = _lighten_hex(bg_main, 0.18)
            bg_btn_pressed = _lighten_hex(bg_main, 0.06)
        # Scrollbar: same theme-aware style as regular mode tracklist (bg_main track, accent handle)
        scroll_handle = accent
        scroll_handle_hover = accent_hover
        scroll_handle_pressed = accent
        theme_notes_text = _theme_notes_auxiliary_text_hex(bg_main, text_primary)
        self.setStyleSheet(f"""
            QDialog {{ background-color: {bg_main}; color: {text_primary}; }}
            QLabel {{ color: {text_primary}; }}
            QLabel#themeSectionLabel {{ color: {text_primary}; font-weight: bold; margin-top: 4px; margin-bottom: 2px; }}
            QLabel#themeSectionHeaderNote {{ color: {theme_notes_text}; font-size: 11px; }}
            QFrame#themeSectionHeader {{ background-color: transparent; border: none; border-radius: 4px; }}
            QFrame#themeSectionHeader:hover {{ background-color: {bg_btn}; }}
            QLabel#themeSectionArrow {{ color: {chevron_color}; font-weight: bold; }}
            QLabel#themeSectionArrow:focus {{ color: {chevron_color}; }}
            QLabel#themeSectionArrow:hover {{ color: {chevron_color}; }}
            QFrame#themeRow {{ background-color: transparent; border: 2px solid transparent; border-radius: 4px; }}
            QFrame#themeRow:hover, QFrame#themeRow[forceHover="true"] {{ background-color: {accent}; color: {text_on_accent}; border: 2px solid transparent; }}
            QFrame#themeRow:hover QLabel, QFrame#themeRow[forceHover="true"] QLabel {{ color: {text_on_accent}; }}
            QFrame#themeRowSelected {{ background-color: transparent; color: {accent}; border: 2px solid {accent}; border-radius: 4px; }}
            QFrame#themeRowSelected:hover, QFrame#themeRowSelected[forceHover="true"] {{ background-color: {accent}; color: {text_on_accent}; border: 2px solid transparent; }}
            QPushButton {{
                background-color: {bg_btn}; color: {text_primary};
                border: 1px solid {border}; border-radius: 4px;
                padding: 6px 12px;
            }}
            QPushButton:hover {{ background-color: {bg_btn_hover}; }}
            QPushButton:pressed {{ background-color: {bg_btn_pressed}; }}
            QPushButton:disabled {{ color: {text_disabled}; }}
            QScrollArea {{ border: none; background-color: {bg_main}; }}
            QScrollArea::viewport {{ background-color: {bg_main}; }}
            QScrollArea QScrollBar:vertical {{ background-color: {bg_main}; width: 10px; margin: 0px; border: none; }}
            QScrollArea QScrollBar::handle:vertical {{ background-color: {scroll_handle}; min-height: 24px; border-radius: 2px; margin: 2px 3px; }}
            QScrollArea QScrollBar::handle:vertical:hover {{ background-color: {scroll_handle_hover}; margin: 2px 2px; border-radius: 3px; }}
            QScrollArea QScrollBar::handle:vertical:pressed {{ background-color: {scroll_handle_pressed}; }}
            QScrollArea QScrollBar::add-line:vertical, QScrollArea QScrollBar::sub-line:vertical {{ height: 0px; }}
            QScrollArea QScrollBar::add-page:vertical, QScrollArea QScrollBar::sub-page:vertical {{ background: none; }}
        """)
        # Style only the viewport/content widgets themselves (not descendants), so theme row
        # hover/selected styles from the dialog stylesheet are not overridden.
        if getattr(self, "_theme_scroll", None):
            vp = self._theme_scroll.viewport()
            vp.setObjectName("themeScrollViewport")
            vp.setStyleSheet(f"QWidget#themeScrollViewport {{ background-color: {bg_main}; }}")
        if getattr(self, "_theme_scroll_content", None):
            self._theme_scroll_content.setStyleSheet(
                f"QWidget#themeScrollContent {{ background-color: {bg_main}; }}"
            )
        _refresh_theme_accordion_chevrons(getattr(self, "_theme_scroll_content", None), chevron_color)

    def showEvent(self, event):
        super().showEvent(event)
        self._apply_theme_styles()
        # Refresh which theme is selected (in case it changed elsewhere)
        s = getattr(self.parent_window, "settings", None) or {}
        self._update_check_marks(s.get("theme", "light"), s.get("custom_theme", ""))


# ============================================================================
# EMBEDDABLE WIDGETS FOR SETTINGS DIALOG (same UI as standalone dialogs, no OK/Cancel)
# ============================================================================

class KeyboardShortcutsWidget(QWidget):
    """Keyboard shortcuts form for embedding in Settings dialog. Theme via parent_window.get_palette()."""
    DEFAULT_SHORTCUTS = KeyboardShortcutsDialog.DEFAULT_SHORTCUTS

    def __init__(self, parent=None, parent_window=None, current_shortcuts=None):
        super().__init__(parent)
        self.parent_window = parent_window or parent
        layout = QVBoxLayout(self)
        desc_label = QLabel(
            "Select a Shortcut field to toggle recording and press a new key combo."
        )
        desc_label.setObjectName("shortcutsDescLabel")
        desc_label.setWordWrap(True)
        layout.addWidget(desc_label)
        self.global_hotkeys_enable_cb = None
        self.global_hotkeys_launch_mode_combo = None
        if sys.platform == "win32":
            s = getattr(self.parent_window, "settings", None) or {}
            self.global_hotkeys_enable_cb = QCheckBox(
                "Global Hotkeys (Enable system-wide)",
                self,
            )
            self.global_hotkeys_enable_cb.setChecked(bool(s.get("global_hotkeys_enabled", False)))
            self.global_hotkeys_launch_mode_combo = ThemedMenuCombo(self)
            self.global_hotkeys_launch_mode_combo.addItem("EXE (Recommended) – No setup required", True)
            self.global_hotkeys_launch_mode_combo.addItem("AHK (Advanced) – Requires AutoHotkey v2", False)
            self.global_hotkeys_launch_mode_combo.setCurrentIndex(0)
            self.global_hotkeys_launch_mode_combo.setToolTip(                
                "bandcamp_player_hotkeys.exe: compiled ahk script - works out of the box.\n"
                "bandcamp_player_hotkeys.ahk: requires AutoHotkey v2 to be installed"
            )
            self.global_hotkeys_enable_cb.toggled.connect(self._on_global_hotkeys_enable_toggled)
            self._on_global_hotkeys_enable_toggled(self.global_hotkeys_enable_cb.isChecked())
            self.global_hotkeys_launch_mode_combo.setSizePolicy(
                QSizePolicy.Policy.Expanding,
                QSizePolicy.Policy.Fixed,
            )
            self.global_hotkeys_launch_mode_combo.setVisible(False)
            gh_row = QHBoxLayout()
            gh_row.setSpacing(12)
            gh_row.addWidget(self.global_hotkeys_enable_cb, 0)
            gh_row.addWidget(self.global_hotkeys_launch_mode_combo, 1)
            layout.addLayout(gh_row)
        self.shortcut_widgets = {}
        self.field_overlays = {}
        self.clear_buttons = {}
        shortcuts_layout = QVBoxLayout()
        shortcuts_def = [
            ("play_pause", "Play/Pause"),
            ("next_track", "Next Track"),
            ("previous_track", "Previous Track"),
            ("next_album", "Next Album"),
            ("previous_album", "Previous Album"),
            ("volume_up", "Volume Up"),
            ("volume_down", "Volume Down"),
            ("mute", "Mute"),
            ("toggle_playlist", "Toggle Playlist"),
            ("toggle_playlist_expand", "Expand/Collapse Playlist"),
            ("cycle_app_mode", "Cycle App Mode"),
        ]
        for key, label in shortcuts_def:
            row_layout = QHBoxLayout()
            label_widget = QLabel(label + ":")
            label_widget.setMinimumWidth(150)
            row_layout.addWidget(label_widget)
            field = ShortcutFieldWithOverlays(self)
            shortcut_input = field.line_edit
            shortcut_input.setPlaceholderText(KeyboardShortcutCaptureHelper._PLACEHOLDER_IDLE)
            shortcut_input.setReadOnly(True)
            shortcut_input.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
            if current_shortcuts and key in current_shortcuts:
                v = current_shortcuts[key]
                shortcut_input.setText("" if v is None else str(v))
            elif key in self.DEFAULT_SHORTCUTS:
                shortcut_input.setText(self.DEFAULT_SHORTCUTS[key])
            shortcut_input.setProperty("shortcut_key", key)
            field.setMinimumHeight(max(26, shortcut_input.sizeHint().height()))
            row_layout.addWidget(field, 1)
            clear_btn = QPushButton("Clear")
            clear_btn.setProperty("shortcut_clear_key", key)
            clear_btn.clicked.connect(lambda checked, k=key: self._clear_shortcut(k))
            row_layout.addWidget(clear_btn)
            shortcuts_layout.addLayout(row_layout)
            self.shortcut_widgets[key] = shortcut_input
            self.field_overlays[key] = field
            self.clear_buttons[key] = clear_btn
        self._shortcut_capture = KeyboardShortcutCaptureHelper(
            self.shortcut_widgets, self.field_overlays, self.clear_buttons
        )
        for _w in self.shortcut_widgets.values():
            _w.installEventFilter(self)
        for _b in self.clear_buttons.values():
            _b.installEventFilter(self)
        ordered_keys = [k for k, _ in shortcuts_def]
        for i, k in enumerate(ordered_keys):
            f = self.shortcut_widgets.get(k)
            b = self.clear_buttons.get(k)
            if f and b:
                self.setTabOrder(f, b)
            if b and i + 1 < len(ordered_keys):
                nf = self.shortcut_widgets.get(ordered_keys[i + 1])
                if nf:
                    self.setTabOrder(b, nf)
        if sys.platform == "win32" and getattr(self, "global_hotkeys_enable_cb", None) and getattr(
            self, "global_hotkeys_launch_mode_combo", None
        ):
            self.setTabOrder(self.global_hotkeys_enable_cb, self.global_hotkeys_launch_mode_combo)
            if ordered_keys:
                first_f = self.shortcut_widgets.get(ordered_keys[0])
                if first_f is not None:
                    self.setTabOrder(self.global_hotkeys_launch_mode_combo, first_f)
        layout.addLayout(shortcuts_layout)
        layout.addStretch()
        self.reset_btn = QPushButton("Reset to Defaults")
        self.reset_btn.clicked.connect(self._reset_to_defaults)
        layout.addWidget(self.reset_btn)
        if ordered_keys:
            last_clear = self.clear_buttons.get(ordered_keys[-1])
            if last_clear:
                self.setTabOrder(last_clear, self.reset_btn)

    def eventFilter(self, obj, event):
        cap = getattr(self, "_shortcut_capture", None)
        if cap is not None and cap.filter_event(obj, event):
            return True
        return super().eventFilter(obj, event)

    def mousePressEvent(self, event):
        cap = getattr(self, "_shortcut_capture", None)
        if cap is not None and cap.recording_key:
            rec_field = cap.shortcut_widgets.get(cap.recording_key)
            if rec_field is not None:
                target = QApplication.widgetAt(event.globalPosition().toPoint())
                inside_recording_field = bool(target and (target is rec_field or rec_field.isAncestorOf(target)))
                if not inside_recording_field:
                    cap.cancel_all_capture()
                    rec_field.clearFocus()
        target = QApplication.widgetAt(event.globalPosition().toPoint())
        focused = QApplication.focusWidget()
        if focused in self.shortcut_widgets.values():
            in_any_field = False
            if target is not None:
                for key, line in self.shortcut_widgets.items():
                    container = self.field_overlays.get(key)
                    if target is line:
                        in_any_field = True
                        break
                    if container is not None and (target is container or container.isAncestorOf(target)):
                        in_any_field = True
                        break
            if not in_any_field:
                focused.clearFocus()
        super().mousePressEvent(event)

    def _clear_shortcut(self, key):
        if key in self.shortcut_widgets:
            cap = getattr(self, "_shortcut_capture", None)
            if cap is not None and cap.recording_key == key:
                cap.recording_key = None
                cap._clear_pending()
            w = self.shortcut_widgets[key]
            w.setText("")
            w.setPlaceholderText(KeyboardShortcutCaptureHelper._PLACEHOLDER_IDLE)
            if cap is not None:
                cap._sync_focus_hint(key, w)

    def _reset_to_defaults(self):
        cap = getattr(self, "_shortcut_capture", None)
        if cap is not None:
            cap.cancel_all_capture()
        for key, widget in self.shortcut_widgets.items():
            if key in self.DEFAULT_SHORTCUTS:
                widget.setText(self.DEFAULT_SHORTCUTS[key])
            else:
                widget.setText("")
            if cap is not None:
                cap._sync_focus_hint(key, widget)

    def get_shortcuts(self):
        """All shortcut keys; empty string means user cleared / disabled that action."""
        return {key: widget.text().strip() for key, widget in self.shortcut_widgets.items()}

    def _on_global_hotkeys_enable_toggled(self, checked: bool) -> None:
        c = getattr(self, "global_hotkeys_launch_mode_combo", None)
        if c is not None:
            c.setEnabled(bool(checked))
        win = getattr(self, "parent_window", None)
        if win is None:
            return
        settings = getattr(win, "settings", None)
        if settings is None:
            return
        settings["global_hotkeys_enabled"] = checked
        settings["global_hotkeys_use_exe"] = True
        if hasattr(win, "_sync_global_hotkeys_helper"):
            win._sync_global_hotkeys_helper()

    def get_global_hotkeys_settings(self) -> dict:
        if getattr(self, "global_hotkeys_enable_cb", None) is None:
            return {}
        return {
            "global_hotkeys_enabled": self.global_hotkeys_enable_cb.isChecked(),
            "global_hotkeys_use_exe": bool(self.global_hotkeys_launch_mode_combo.currentData()),
        }


class NotificationSettingsWidget(QWidget):
    """Notification settings form for embedding in Settings dialog."""
    NOTIFICATION_DURATION_DEFAULT = 5

    def __init__(self, parent=None, parent_window=None, compact_duration_layout=True):
        super().__init__(parent)
        self.parent_window = parent_window or parent
        settings = getattr(self.parent_window, 'settings', {}) if self.parent_window else {}
        layout = QVBoxLayout(self)
        layout.setSpacing(15)
        layout.setContentsMargins(0, 0, 0, 0)
        self.enable_checkbox = QCheckBox("Enable Track Change Notifications", self)
        self.enable_checkbox.setChecked(settings.get('track_notification_enabled', True))
        layout.addWidget(self.enable_checkbox)
        current_duration = settings.get('track_notification_duration', self.NOTIFICATION_DURATION_DEFAULT)
        current_duration = max(3, min(60, current_duration))
        if compact_duration_layout:
            duration_row = QHBoxLayout()
            duration_row.addWidget(QLabel("Display duration:", self))
            self.duration_slider = QSlider(Qt.Orientation.Horizontal, self)
            self.duration_slider.setMinimum(3)
            self.duration_slider.setMaximum(60)
            self.duration_slider.setValue(current_duration)
            self.duration_slider.setToolTip("How long the track change notification stays visible.")
            duration_row.addWidget(self.duration_slider, 1)
            self.duration_value_label = QLabel(f"{current_duration} seconds", self)
            self.duration_value_label.setMinimumWidth(72)
            duration_row.addWidget(self.duration_value_label)
            self.duration_default_btn = QPushButton("Default", self)
            self.duration_default_btn.clicked.connect(lambda: self.duration_slider.setValue(self.NOTIFICATION_DURATION_DEFAULT))
            duration_row.addWidget(self.duration_default_btn)
            self.duration_slider.valueChanged.connect(lambda v: self.duration_value_label.setText(f"{v} seconds"))
            layout.addLayout(duration_row)
            #self._duration_info_label = QLabel("Range: 3–60 seconds. How long the notification stays visible.", self)
            #self._duration_info_label.setStyleSheet("color: gray; font-size: 11px;")
            #layout.addWidget(self._duration_info_label)
        else:
            duration_label = QLabel("Display duration:", self)
            layout.addWidget(duration_label)
            self.duration_value_label = QLabel(f"{current_duration} seconds", self)
            self.duration_value_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
            self.duration_value_label.setStyleSheet("font-size: 14px; font-weight: bold;")
            layout.addWidget(self.duration_value_label)
            self.duration_slider = QSlider(Qt.Orientation.Horizontal, self)
            self.duration_slider.setMinimum(3)
            self.duration_slider.setMaximum(60)
            self.duration_slider.setValue(current_duration)
            self.duration_slider.setTickPosition(QSlider.TickPosition.TicksBelow)
            self.duration_slider.setTickInterval(5)
            self.duration_slider.valueChanged.connect(lambda v: self.duration_value_label.setText(f"{v} seconds"))
            layout.addWidget(self.duration_slider)
            #self._duration_info_label = QLabel("Range: 3 - 60 seconds")
            #self._duration_info_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
            #layout.addWidget(self._duration_info_label)
        self.fade_checkbox = QCheckBox("Fade in/out", self)
        self.fade_checkbox.setChecked(settings.get("track_notification_fade", True))
        self.fade_checkbox.setToolTip(
            "Animate notification show and dismiss. Turn off for instant show/hide "
            "(can reduce flicker on some displays)."
        )
        layout.addWidget(self.fade_checkbox)
        position_layout = QHBoxLayout()
        position_layout.addWidget(QLabel("Position:", self))
        self.position_combo = ThemedMenuCombo(self)
        self.position_combo.addItems(["Top Left", "Top Center", "Top Right", "Bottom Left", "Bottom Center", "Bottom Right", "Center"])
        position_map = {'top-left': 0, 'top-center': 1, 'top-right': 2, 'bottom-left': 3, 'bottom-center': 4, 'bottom-right': 5, 'center': 6}
        self.position_combo.setCurrentIndex(position_map.get(settings.get('track_notification_position', 'bottom-right'), 5))
        position_layout.addWidget(self.position_combo)
        position_layout.addStretch()
        layout.addLayout(position_layout)
        monitor_layout = QHBoxLayout()
        monitor_layout.addWidget(QLabel("Display on:", self))
        self.monitor_combo = ThemedMenuCombo(self)
        for i, screen in enumerate(QApplication.screens()):
            name = screen.name() if hasattr(screen, 'name') and screen.name() else None
            label = f"Display {i + 1} ({name})" if name else f"Display {i + 1}"
            self.monitor_combo.addItem(label, i)
        idx = max(0, min(settings.get('track_notification_screen', 0), self.monitor_combo.count() - 1)) if self.monitor_combo.count() else 0
        self.monitor_combo.setCurrentIndex(idx)
        monitor_layout.addWidget(self.monitor_combo)
        monitor_layout.addStretch()
        layout.addLayout(monitor_layout)
        layout.addStretch()

    def get_settings(self):
        position_map = {0: 'top-left', 1: 'top-center', 2: 'top-right', 3: 'bottom-left', 4: 'bottom-center', 5: 'bottom-right', 6: 'center'}
        screen_index = self.monitor_combo.currentData() if self.monitor_combo.currentData() is not None else self.monitor_combo.currentIndex()
        return {
            'track_notification_enabled': self.enable_checkbox.isChecked(),
            'track_notification_duration': self.duration_slider.value(),
            'track_notification_fade': self.fade_checkbox.isChecked(),
            'track_notification_position': position_map.get(self.position_combo.currentIndex(), 'bottom-right'),
            'track_notification_screen': screen_index,
            'track_notification_trigger': 'both'
        }

    def set_state(self, state):
        """Restore widget state from a dict (e.g. from _notif_saved_state). Used on Cancel."""
        pos_map = {'top-left': 0, 'top-center': 1, 'top-right': 2, 'bottom-left': 3, 'bottom-center': 4, 'bottom-right': 5, 'center': 6}
        self.enable_checkbox.setChecked(state.get('track_notification_enabled', True))
        self.duration_slider.setValue(max(3, min(60, state.get('track_notification_duration', self.NOTIFICATION_DURATION_DEFAULT))))
        self.duration_value_label.setText(f"{self.duration_slider.value()} seconds")
        self.fade_checkbox.setChecked(state.get('track_notification_fade', True))
        self.position_combo.setCurrentIndex(pos_map.get(state.get('track_notification_position', 'bottom-right'), 5))
        idx = max(0, min(state.get('track_notification_screen', 0), self.monitor_combo.count() - 1)) if self.monitor_combo.count() else 0
        self.monitor_combo.setCurrentIndex(idx)


def _make_theme_picker_separator(parent: QWidget | None = None) -> QFrame:
    sep = QFrame(parent)
    sep.setObjectName("themePickerTopSeparator")
    sep.setFrameShape(QFrame.Shape.NoFrame)
    sep.setFixedHeight(1)
    sep.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
    return sep


def _apply_theme_picker_separator_stylesheet(sep: QFrame | None, themes_sep: str) -> None:
    if sep is None:
        return
    try:
        sep.setStyleSheet(
            f"QFrame#themePickerTopSeparator {{ background-color: {themes_sep}; border: none; min-height: 1px; max-height: 1px; }}"
        )
    except RuntimeError:
        pass


class ThemePickerWidget(QWidget):
    """Theme picker content for embedding in Settings dialog. Apply on click; parent_window for apply/settings."""
    SWATCH_KEYS = ("bg_main", "accent", "text_primary")

    def __init__(self, parent=None, parent_window=None):
        super().__init__(parent)
        self.parent_window = parent_window or parent
        self._pending_theme_selection = None  # (theme_key, stem, folder_name) during Settings live preview
        self._row_widgets = []
        self._deleted_row_widgets = []
        self._album_save_btn = None
        self._album_edit_btn = None
        self._album_delete_btn = None
        self._album_cover_mode_combo = None
        self._album_current_url_saved_stem = ""
        self._album_theme_row = None
        self._last_album_saved_lookup_url = ""
        self._last_album_saved_lookup_key = None
        self._hovered_theme_row = None
        self._menu_hover_theme_row = None  # row kept in hover chrome while an in-row menu is open
        layout = QVBoxLayout(self)
        layout.setSpacing(12)
        layout.setContentsMargins(0, 0, 0, 0)
        # Settings theme row: Same as Player | Light | Dark | Choose (custom themes)
        settings_theme_row = QWidget()
        settings_theme_row_layout = QHBoxLayout(settings_theme_row)
        settings_theme_row_layout.setContentsMargins(0, 0, 0, 0)
        settings_theme_label = QLabel("Settings Theme:")
        settings_theme_label.setObjectName("themePageSectionHeader")
        settings_theme_label.setToolTip("Choose a separate theme for the Settings window or choose Same as Player")
        settings_theme_row_layout.addWidget(settings_theme_label)
        self._settings_theme_combo = ThemedMenuCombo()
        self._settings_theme_combo.setMinimumWidth(220)
        self._settings_theme_combo.setMenuMaxVisibleRows(8)
        self._populate_settings_theme_combo()
        self._settings_theme_combo.currentIndexChanged.connect(self._on_settings_theme_changed)
        settings_theme_row_layout.addWidget(self._settings_theme_combo)
        settings_theme_row_layout.addStretch()
        layout.addWidget(settings_theme_row)
        self._themes_top_separator = _make_theme_picker_separator(self)
        layout.addWidget(self._themes_top_separator)
        self._themes_album_accordion_separator = None
        self._theme_preview_notice_label = QLabel(
            "Notice: theme changes are only partially applied for quick preview, press OK to fully apply."
        )
        self._theme_preview_notice_label.setObjectName("themePreviewNoticeLabel")
        self._theme_preview_notice_label.setWordWrap(True)
        layout.addWidget(self._theme_preview_notice_label)
        # Player theme header + chrome style (flat vs shaded gradients on supported surfaces)
        player_theme_header = QWidget()
        player_theme_header_layout = QHBoxLayout(player_theme_header)
        player_theme_header_layout.setContentsMargins(0, 0, 0, 0)
        player_theme_label = QLabel("Player Theme:")
        player_theme_label.setObjectName("themePageSectionHeader")
        player_theme_header_layout.addWidget(player_theme_label)
        player_theme_header_layout.addStretch()
        style_label = QLabel("Style:")
        style_label.setObjectName("themePageSectionHeader")
        style_label.setToolTip(
            "Flat: plain background. Shaded: subtle highlights where the app supports it."            
        )
        player_theme_header_layout.addWidget(style_label)
        self._chrome_style_combo = ThemedMenuCombo()
        self._chrome_style_combo.setMinimumWidth(140)
        self._chrome_style_combo.addItem("Flat", "flat")
        self._chrome_style_combo.addItem("Shaded", "shaded")
        self._chrome_style_combo.setToolTip(style_label.toolTip())
        self._chrome_style_combo.currentIndexChanged.connect(self._on_chrome_style_changed)
        player_theme_header_layout.addWidget(self._chrome_style_combo)
        self._sync_chrome_style_combo_from_settings()
        layout.addWidget(player_theme_header)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll_content = QWidget()
        scroll_content.setObjectName("themeScrollContent")
        scroll_content.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Maximum)
        scroll_content.setMaximumWidth(680)
        self._scroll_layout = QVBoxLayout(scroll_content)
        self._scroll_layout.setSpacing(0)
        self._scroll_layout.setContentsMargins(0, 0, 0, 8)
        scroll.setWidget(scroll_content)
        layout.addWidget(scroll, 1)
        self._theme_scroll = scroll
        self._theme_scroll_content = scroll_content
        scroll.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self._themes_populated = False
        # Theme rows are built on first show (Settings) — see ensure_themes_populated().
        btn_layout = QHBoxLayout()
        btn_layout.addStretch()
        create_btn = QPushButton("Create Theme")
        create_btn.setToolTip("Create a new theme from the current theme")
        def on_create_theme():
            try:
                from modules.themes import get_color_scheme_folders
            except ImportError:
                return
            folders = get_color_scheme_folders()
            settings = getattr(self.parent_window, "settings", None) or {}
            default_folder = settings.get("custom_theme_folder") or "Dark"
            if folders and default_folder not in folders:
                default_folder = folders[0]
            popup = ThemeEditPopup(self, default_folder, "New_theme", "New theme", self._refresh_themes, create_new=True)
            popup.setWindowModality(Qt.WindowModality.NonModal)
            popup.finished.connect(lambda r, p=popup: self._on_theme_edit_popup_finished(r, p))
            popup.show()
        create_btn.clicked.connect(on_create_theme)
        btn_layout.addWidget(create_btn)
        open_btn = QPushButton("Open Themes Folder")
        open_btn.setToolTip("Open the Themes folder in your file manager")
        open_btn.clicked.connect(self._open_color_scheme_folder)
        btn_layout.addWidget(open_btn)
        refresh_btn = QPushButton("Refresh")
        refresh_btn.setToolTip("Reload the theme list from disk")
        refresh_btn.clicked.connect(self._refresh_themes)
        btn_layout.addWidget(refresh_btn)
        clear_btn = QPushButton("Clear Cache")
        clear_btn.setToolTip("Clear cached album theme colors")
        clear_btn.clicked.connect(self._clear_theme_cache)
        btn_layout.addWidget(clear_btn)
        btn_layout.addStretch()
        layout.addLayout(btn_layout)
        self._footer_create_btn = create_btn
        self._footer_open_folder_btn = open_btn
        self._footer_refresh_btn = refresh_btn
        self._footer_clear_cache_btn = clear_btn

    def ensure_themes_populated(self) -> None:
        """Build theme rows once (deferred from Settings open so the shell can paint first)."""
        if getattr(self, "_themes_populated", False):
            return
        self._themes_populated = True
        self._populate_themes()

    def _theme_nav_widget_in_tab_chain(self, w) -> bool:
        """Tab chain must include scroll content even before the Settings dialog is shown (isVisible() is false then).
        Only omit controls that are intentionally hidden (Album edit/delete when no saved URL theme)."""
        if w is None:
            return False
        ae = getattr(self, "_album_edit_btn", None)
        ad = getattr(self, "_album_delete_btn", None)
        if w is ae or w is ad:
            return w.isVisible()
        return True

    def theme_focus_chain(self):
        """Ordered focusables for Settings tab order: combos → theme list/accordions → footer actions."""
        out = []
        if getattr(self, "_settings_theme_combo", None):
            out.append(self._settings_theme_combo)
        if getattr(self, "_chrome_style_combo", None):
            out.append(self._chrome_style_combo)
        for w in getattr(self, "_theme_keyboard_nav_widgets", None) or []:
            if not self._theme_nav_widget_in_tab_chain(w):
                continue
            out.append(w)
        for name in ("_footer_create_btn", "_footer_open_folder_btn", "_footer_refresh_btn", "_footer_clear_cache_btn"):
            w = getattr(self, name, None)
            if w is not None:
                out.append(w)
        return [w for w in out if w is not None]

    def _clear_theme_nav_event_filters(self):
        for w in getattr(self, "_theme_nav_event_widgets", None) or []:
            try:
                w.removeEventFilter(self)
            except Exception:
                pass
        self._theme_nav_event_widgets = []

    def _finalize_theme_keyboard_nav_filters(self):
        self._clear_theme_nav_event_filters()
        for w in getattr(self, "_theme_keyboard_nav_widgets", None) or []:
            try:
                w.installEventFilter(self)
                self._theme_nav_event_widgets.append(w)
            except Exception:
                pass

    def _maybe_rewire_settings_themes_tab_order(self):
        dlg = self.window()
        if dlg is None or not hasattr(dlg, "_schedule_coalesced_themes_tab_rewire"):
            return
        if getattr(dlg, "_settings_themes_suppress_tab_rewire", False):
            return
        try:
            if getattr(dlg, "category_list", None) and dlg.category_list.currentRow() == 2:
                dlg._schedule_coalesced_themes_tab_rewire()
        except Exception:
            pass

    def _theme_nav_cell_is_usable(self, w) -> bool:
        """Skip widgets inside a collapsed folder accordion (content uses objectName themeSectionContent)."""
        if w is None:
            return False
        if isinstance(w, QWidget) and not w.isVisible():
            return False
        x = w
        while x is not None:
            if isinstance(x, QWidget) and x.objectName() == "themeSectionContent":
                return x.isVisible()
            par = x.parent()
            x = par if isinstance(par, QWidget) else None
        return True

    def _theme_scroll_ensure_widget_visible(self, w: QWidget) -> None:
        """Keep keyboard-focused theme rows/headers inside the scroll viewport (like tracklist scrollToItem)."""
        scroll = getattr(self, "_theme_scroll", None)
        if scroll is None or w is None:
            return

        def _do():
            try:
                scroll.ensureWidgetVisible(w, 12, 20)
            except Exception:
                pass

        QTimer.singleShot(0, _do)

    def _theme_nav_arrow_key(self, obj, key) -> bool:
        """Arrow keys move by column (like Keyboard Shortcuts): Up/Down stay in column; Left/Right move across row."""
        if key not in (
            Qt.Key.Key_Up,
            Qt.Key.Key_Down,
            Qt.Key.Key_Left,
            Qt.Key.Key_Right,
        ):
            return False
        grid = getattr(self, "_theme_nav_grid", None) or []
        if not grid:
            return False
        pos = None
        for ei, cols in enumerate(grid):
            for cj, cell in enumerate(cols):
                if cell is obj:
                    pos = (ei, cj)
                    break
            if pos is not None:
                break
        if pos is None:
            return False
        ei, cj = pos
        n = len(grid)

        def cell_at(ri, kj):
            if ri < 0 or ri >= n:
                return None
            row = grid[ri]
            if kj < 0 or kj >= len(row):
                return None
            return row[kj]

        def row_focus_target(ek, prefer_j):
            """Prefer column prefer_j; if empty/unusable (e.g. sparse row), use rightmost usable in that grid row."""
            w = cell_at(ek, prefer_j)
            if w is not None and self._theme_nav_cell_is_usable(w):
                return w
            row = grid[ek]
            for kj in range(len(row) - 1, -1, -1):
                w = row[kj]
                if w is not None and self._theme_nav_cell_is_usable(w):
                    return w
            return None

        if key == Qt.Key.Key_Up:
            for ek in range(ei - 1, -1, -1):
                w = row_focus_target(ek, cj)
                if w is not None:
                    w.setFocus(Qt.FocusReason.TabFocusReason)
                    self._theme_scroll_ensure_widget_visible(w)
                    return True
            return False
        if key == Qt.Key.Key_Down:
            for ek in range(ei + 1, n):
                w = row_focus_target(ek, cj)
                if w is not None:
                    w.setFocus(Qt.FocusReason.TabFocusReason)
                    self._theme_scroll_ensure_widget_visible(w)
                    return True
            return False
        if key == Qt.Key.Key_Left:
            if cj <= 0:
                return False
            cur_row = grid[ei]
            for kj in range(cj - 1, -1, -1):
                w = cur_row[kj] if kj < len(cur_row) else None
                if w is not None and self._theme_nav_cell_is_usable(w):
                    w.setFocus(Qt.FocusReason.TabFocusReason)
                    self._theme_scroll_ensure_widget_visible(w)
                    return True
            return False
        if key == Qt.Key.Key_Right:
            cur_row = grid[ei]
            for kj in range(cj + 1, len(cur_row)):
                w = cur_row[kj]
                if w is not None and self._theme_nav_cell_is_usable(w):
                    w.setFocus(Qt.FocusReason.TabFocusReason)
                    self._theme_scroll_ensure_widget_visible(w)
                    return True
            return False
        return False

    def eventFilter(self, obj, event):
        row_widgets = getattr(self, "_row_widgets", None) or []
        deleted_widgets = getattr(self, "_deleted_row_widgets", None) or []
        row_set = {r for (_, _, r, _) in row_widgets} | {r for (r, _) in deleted_widgets}
        if event.type() == QEvent.Type.FocusIn:
            content = getattr(self, "_theme_scroll_content", None)
            scroll = getattr(self, "_theme_scroll", None)
            if content is not None and scroll is not None and isinstance(obj, QWidget):
                p = obj
                while p is not None:
                    if p is content:
                        self._theme_scroll_ensure_widget_visible(obj)
                        break
                    p = p.parentWidget()
        if event.type() == QEvent.Type.KeyPress and isinstance(event, QKeyEvent):
            key = event.key()
            if event.modifiers() == Qt.KeyboardModifier.NoModifier and key in (
                Qt.Key.Key_Up,
                Qt.Key.Key_Down,
                Qt.Key.Key_Left,
                Qt.Key.Key_Right,
            ):
                if self._theme_nav_arrow_key(obj, key):
                    return True
            if key in (Qt.Key.Key_Space, Qt.Key.Key_Return, Qt.Key.Key_Enter):
                if isinstance(obj, QCheckBox):
                    return False
                fn = getattr(obj, "_theme_row_apply", None)
                if callable(fn):
                    fn()
                    return True
                toggle = getattr(obj, "_theme_accordion_toggle", None)
                if callable(toggle):
                    toggle()
                    return True
        if obj in row_set and event.type() in (QEvent.Type.Enter, QEvent.Type.Leave):
            prev_h = getattr(self, "_hovered_theme_row", None)
            if event.type() == QEvent.Type.Enter:
                new_h = obj
            else:
                # Popup menus steal the cursor — keep hover while an in-row menu pins this row.
                if getattr(self, "_menu_hover_theme_row", None) is obj:
                    new_h = prev_h if prev_h is not None else obj
                else:
                    # Leave on a row we were not tracking (e.g. focus churn): keep hover state.
                    new_h = None if prev_h is obj else prev_h
            if new_h != prev_h:
                self._hovered_theme_row = new_h
                p = self._get_settings_palette()
                if p:
                    # Only repaint rows whose label colors changed — not the whole list, icons, or accordions.
                    affected = {r for r in (prev_h, new_h) if r is not None}
                    self._apply_theme_row_text_for_row_frames(p, affected)
        return False

    def _set_theme_row_forced_hover(self, row, active: bool) -> None:
        """Keep a theme row in full hover chrome while an in-row dropdown menu is open."""
        if row is None:
            return
        prev_h = getattr(self, "_hovered_theme_row", None)
        try:
            row.setProperty("forceHover", bool(active))
            st = row.style()
            if st is not None:
                st.unpolish(row)
                st.polish(row)
            row.update()
        except RuntimeError:
            pass
        if active:
            self._menu_hover_theme_row = row
            self._hovered_theme_row = row
        else:
            if getattr(self, "_menu_hover_theme_row", None) is row:
                self._menu_hover_theme_row = None
            over = False
            try:
                over = row.rect().contains(row.mapFromGlobal(QCursor.pos()))
            except RuntimeError:
                over = False
            self._hovered_theme_row = row if over else None
        p = self._get_settings_palette()
        if p:
            affected = {r for r in (prev_h, getattr(self, "_hovered_theme_row", None), row) if r is not None}
            self._apply_theme_row_text_for_row_frames(p, affected)

    _THEME_ICON_FALLBACKS = {"save": "Save", "pen": "Rename", "trash-alt": "Delete", "undo": "Restore"}

    def _get_settings_palette(self):
        """Return the palette for the Settings dialog (Settings theme, not app theme). Used for theme page and row colors."""
        if not self.parent_window:
            return None
        try:
            from modules.themes import get_palette_for_settings_dialog
            return get_palette_for_settings_dialog(self.parent_window)
        except Exception:
            if hasattr(self.parent_window, "get_palette"):
                return self.parent_window.get_palette()
        return None

    def _label_color_for_theme_list_row(self, row, p):
        """Text color for check / name / row checkboxes: hover, selected, or idle."""
        text_primary = p.get("text_primary", "#e0e0e0")
        accent = p.get("accent", "#4a90e2")
        text_on_accent = "#ffffff" if _hex_luminance(accent) <= 0.5 else "#1e1e1e"
        hovered = getattr(self, "_hovered_theme_row", None)
        menu_hover = getattr(self, "_menu_hover_theme_row", None)
        if row is hovered or row is menu_hover or str(row.property("forceHover")).lower() == "true":
            return text_on_accent
        # Album URL match highlight (idle state): keep this in Python styling too because
        # apply_theme_row_colors sets inline label styles that can override QSS selectors.
        if str(row.property("albumUrlMatch")).lower() == "true":
            return accent
        if row.objectName() == "themeRowSelected":
            return accent
        return text_primary

    @staticmethod
    def _theme_checkbox_stylesheet(color, p):
        """Checkbox + tooltip QSS for theme rows (separate rule blocks — required for QToolTip on Windows)."""
        tt_bg = p.get("bg_main", "#2b2b2b")
        tt_accent = p.get("accent", "#4a90e2")
        tt_text = "#ffffff" if _hex_luminance(tt_bg) <= 0.5 else "#1e1e1e"
        return (
            "QCheckBox { background-color: transparent; border: none; color: "
            f"{color}; }}\n"
            f"QToolTip, QTipLabel {{ background-color: {tt_bg}; color: {tt_text}; "
            f"border: 1px solid {tt_accent}; padding: 4px 6px; font-size: 11px; }}"
        )

    @staticmethod
    def _apply_theme_checkbox_tooltip_palette(checkbox, p):
        """ToolTip palette roles on the checkbox (fallback when QSS is not picked up)."""
        if checkbox is None or not p:
            return
        try:
            tt_bg = p.get("bg_main", "#2b2b2b")
            tt_text = "#ffffff" if _hex_luminance(tt_bg) <= 0.5 else "#1e1e1e"
            pal = checkbox.palette()
            c_bg = QColor(tt_bg)
            c_tx = QColor(tt_text)
            for grp in (
                QPalette.ColorGroup.Active,
                QPalette.ColorGroup.Inactive,
                QPalette.ColorGroup.Disabled,
            ):
                pal.setColor(grp, QPalette.ColorRole.ToolTipBase, c_bg)
                pal.setColor(grp, QPalette.ColorRole.ToolTipText, c_tx)
            checkbox.setPalette(pal)
        except RuntimeError:
            pass

    def _apply_normal_theme_row_text(self, p, row, check):
        base = "background-color: transparent; border: none;"
        color = self._label_color_for_theme_list_row(row, p)
        is_album_url_match = str(row.property("albumUrlMatch")).lower() == "true"
        try:
            check.setStyleSheet(f"{base} color: {color};")
            layout = row.layout()
            if layout and layout.count() >= 2:
                name_item = layout.itemAt(1)
                if name_item and name_item.widget():
                    weight = "font-weight: 700;" if is_album_url_match else "font-weight: normal;"
                    name_item.widget().setStyleSheet(f"{base} color: {color}; {weight}")
            for cb in row.findChildren(QCheckBox):
                # Qt styles tooltips from the hovered widget's sheet; QToolTip must be its own rule block
                # (appending " QToolTip { }" inside one block breaks parsing → native black on Windows).
                cb.setStyleSheet(self._theme_checkbox_stylesheet(color, p))
                self._apply_theme_checkbox_tooltip_palette(cb, p)
        except RuntimeError:
            pass

    def _apply_deleted_theme_row_text(self, p, row, label):
        text_primary = p.get("text_primary", "#e0e0e0")
        accent = p.get("accent", "#4a90e2")
        text_on_accent = "#ffffff" if _hex_luminance(accent) <= 0.5 else "#1e1e1e"
        hovered = getattr(self, "_hovered_theme_row", None)
        color = text_on_accent if row is hovered else text_primary
        base = "background-color: transparent; border: none;"
        try:
            label.setStyleSheet(f"{base} color: {color};")
        except RuntimeError:
            pass

    def _apply_theme_row_text_for_row_frames(self, p, row_frames):
        """Update label colors only for the given row QFrames (used for hover enter/leave)."""
        if not p or not row_frames:
            return
        for _theme_key, _stem, row, check in getattr(self, "_row_widgets", None) or []:
            if row in row_frames:
                self._apply_normal_theme_row_text(p, row, check)
        for row, label in getattr(self, "_deleted_row_widgets", None) or []:
            if row in row_frames:
                self._apply_deleted_theme_row_text(p, row, label)

    def apply_theme_row_colors(self, p, refresh_chrome=True):
        """Theme row text: selected = accent (outline); hover = text_on_accent (on accent bg); idle = text_primary.
        Programmatic setStyleSheet with background-color: transparent; border: none so it wins over cascade.
        Also styles Deleted theme rows (idle = text_primary, hover = text_on_accent).
        When refresh_chrome is True, refreshes theme action button icons and accordion chevrons (palette changes).
        Hover updates call _apply_theme_row_text_for_row_frames only — avoids scanning the whole scroll area each move."""
        if not p:
            return
        text_primary = p.get("text_primary", "#e0e0e0")
        icon_color = p.get("icon_default", text_primary)
        for _theme_key, _stem, row, check in getattr(self, "_row_widgets", None) or []:
            self._apply_normal_theme_row_text(p, row, check)
        for row, label in getattr(self, "_deleted_row_widgets", None) or []:
            self._apply_deleted_theme_row_text(p, row, label)
        if not refresh_chrome:
            return
        scroll_content = getattr(self, "_theme_scroll_content", None)
        if scroll_content is not None:
            try:
                for btn in scroll_content.findChildren(QPushButton):
                    icon_name = btn.property("themeIcon")
                    if icon_name:
                        set_icon_safe(btn, icon_name, color=icon_color, fallback_text=self._THEME_ICON_FALLBACKS.get(icon_name, ""))
            except RuntimeError:
                pass
        _refresh_theme_accordion_chevrons(scroll_content, _theme_accordion_chevron_color(p))

    def _palette_to_swatch_list(self, pal):
        out = []
        for k in self.SWATCH_KEYS:
            v = (pal or {}).get(k)
            if v:
                out.append(v)
        return out if out else ["#2b2b2b", "#4a90e2", "#e0e0e0"]

    def _populate_themes(self, *, invalidate_album_url_cache=False):
        if invalidate_album_url_cache:
            try:
                from modules.themes import clear_album_url_cache
                clear_album_url_cache()
            except Exception:
                pass
        expanded_sections = set()
        for i in range(self._scroll_layout.count()):
            item = self._scroll_layout.itemAt(i)
            if not item or not item.widget():
                continue
            w = item.widget()
            title = w.property("sectionTitle")
            if title is None or title == "":
                continue
            ly = w.layout()
            if not ly or ly.count() < 2:
                continue
            content_item = ly.itemAt(1)
            if not content_item or not content_item.widget():
                continue
            if content_item.widget().isVisible():
                expanded_sections.add(str(title))
        # Ensure the accordion containing the currently selected theme is expanded when the dialog is opened
        settings = getattr(self.parent_window, "settings", None) or {}
        if settings.get("theme") == "custom_folder" and settings.get("custom_theme_folder"):
            expanded_sections.add(str(settings.get("custom_theme_folder")))
        for _ in range(self._scroll_layout.count()):
            child = self._scroll_layout.takeAt(0)
            if child and child.widget():
                child.widget().deleteLater()
        self._clear_theme_nav_event_filters()
        self._theme_nav_grid = []
        # When lazy-building folder/deleted rows, insert after this header index (not append — append breaks tab order).
        self._theme_nav_lazy_insert_index = None
        self._theme_keyboard_nav_widgets = []
        self._row_widgets.clear()
        self._deleted_row_widgets = []
        self._album_save_btn = None
        self._album_edit_btn = None
        self._album_delete_btn = None
        self._album_cover_mode_combo = None
        self._album_theme_row = None
        self._themes_album_accordion_separator = None
        def _rebuild_theme_nav_widgets():
            self._theme_keyboard_nav_widgets = []
            for nav_cols in self._theme_nav_grid:
                for j in range(len(nav_cols)):
                    if nav_cols[j] is not None:
                        self._theme_keyboard_nav_widgets.append(nav_cols[j])
            self._finalize_theme_keyboard_nav_filters()
            self._maybe_rewire_settings_themes_tab_order()
        try:
            from modules.themes import (
                load_custom_theme, get_color_scheme_dir, get_color_scheme_folders,
                get_custom_themes_in_folder, list_deleted_themes, move_theme_to_deleted,
                restore_deleted_theme, permanently_delete_theme, rename_theme, write_theme_css,
                find_album_stem_by_url, find_album_stem_by_urls, DARK_THEME, LIGHT_THEME,
            )
            from modules.utils import sanitize_filename
        except ImportError:
            self._scroll_layout.addWidget(QLabel("Theme module not available."))
            return
        base_dir = get_color_scheme_dir()
        settings = getattr(self.parent_window, "settings", None) or {}
        current_theme = settings.get("theme", "light")
        current_stem = settings.get("custom_theme", "")
        current_folder = settings.get("custom_theme_folder", "")
        pending = getattr(self, "_pending_theme_selection", None)
        if pending:
            current_theme, current_stem, current_folder = pending
        current_url = ""
        try:
            wv = getattr(self.parent_window, "web_view", None)
            if wv is not None and wv.url():
                current_url = wv.url().toString().strip()
        except Exception:
            current_url = ""
        album_saved_stem_for_url = None
        try:
            lookup_urls = self._current_album_theme_lookup_urls()
            if lookup_urls:
                album_saved_stem_for_url, _ = find_album_stem_by_urls(lookup_urls)
        except Exception:
            album_saved_stem_for_url = None
        album_saved_display_for_url = (album_saved_stem_for_url or "").replace("_", " ") if album_saved_stem_for_url else ""
        self._album_current_url_saved_stem = album_saved_stem_for_url or ""
        effective_theme = current_theme
        if album_saved_stem_for_url and effective_theme == "album":
            expanded_sections.add("Album")
        p = self._get_settings_palette()
        chevron_color = _theme_accordion_chevron_color(p)
        icon_color = (p.get("icon_default", p.get("text_primary", "#e0e0e0")) if p else "#e0e0e0")

        def add_section(title):
            lab = QLabel(title)
            lab.setObjectName("themeSectionLabel")
            self._scroll_layout.addWidget(lab)

        max_name_width = 320

        def _nav_grid_add(entry):
            ins = self._theme_nav_lazy_insert_index
            if ins is not None:
                self._theme_nav_grid.insert(ins, entry)
                self._theme_nav_lazy_insert_index = ins + 1
            else:
                self._theme_nav_grid.append(entry)

        def _nav_grid_index_of_header(hdr):
            """Current row index for this accordion header (must be resolved at build time — earlier inserts shift indices)."""
            for i, nav_cols in enumerate(self._theme_nav_grid):
                if nav_cols and nav_cols[0] is hdr:
                    return i
            return -1

        def add_row(theme_key, stem, display_name, colors, target_layout=None, folder_name=None, add_save_album_button=False):
            row = QFrame()
            row.setObjectName("themeRow")
            row.setCursor(Qt.CursorShape.PointingHandCursor)
            row.setProperty("theme_key", theme_key)
            row.setProperty("theme_stem", stem or "")
            row.setProperty("theme_folder", folder_name or "")
            row.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
            row_layout = QHBoxLayout(row)
            row_layout.setContentsMargins(6, 4, 6, 4)
            row_layout.setSpacing(10)
            check = QLabel("")
            check.setFixedWidth(18)
            check.setCursor(Qt.CursorShape.PointingHandCursor)
            check.setObjectName("themeCheck")
            row_layout.addWidget(check)
            name_label = QLabel()
            name_label.setCursor(Qt.CursorShape.PointingHandCursor)
            name_label.setObjectName("themeName")
            name_label.setProperty("albumUrlMatch", "false")
            name_label.setMaximumWidth(max_name_width)
            fm = name_label.fontMetrics()
            name_label.setText(fm.elidedText(display_name, Qt.TextElideMode.ElideRight, max_name_width))
            if folder_name or not _builtin_player_theme_tooltip(theme_key):
                name_label.setToolTip(display_name)
            row_layout.addWidget(name_label)
            row_layout.addStretch()
            if add_save_album_button:
                self._album_theme_row = row
                # Same ThemedMenuCombo chrome as Style: / Settings Theme (not native QComboBox).
                # Keep default objectName "themedMenuCombo" so Settings dialog QSS applies.
                cover_mode_combo = ThemedMenuCombo()
                cover_mode_combo.setToolTip(
                    "Cover-art palette style: Dark (default) or Light - like Dark Themes vs Light Themes"
                )
                cover_mode_combo.addItem("Dark", "dark")
                cover_mode_combo.addItem("Light", "light")
                # 22px clips descenders on "Light"; keep width tight to "Light  ▾" (row is crowded).
                cover_mode_combo.setFixedHeight(26)
                cover_mode_combo.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
                _cm_fm = cover_mode_combo.fontMetrics()
                _cm_w = max(
                    _cm_fm.horizontalAdvance("Dark  ▾"),
                    _cm_fm.horizontalAdvance("Light  ▾"),
                ) + 14
                cover_mode_combo.setFixedWidth(max(58, min(72, _cm_w)))
                _cover_mode = "dark"
                if self.parent_window and getattr(self.parent_window, "settings", None) is not None:
                    _cover_mode = str(
                        self.parent_window.settings.get("album_theme_cover_mode", "dark") or "dark"
                    ).strip().lower()
                    if _cover_mode not in ("dark", "light"):
                        _cover_mode = "dark"
                _idx = cover_mode_combo.findData(_cover_mode)
                cover_mode_combo.setCurrentIndex(_idx if _idx >= 0 else 0)

                def on_cover_mode_changed(_i):
                    if not (self.parent_window and getattr(self.parent_window, "settings", None) is not None):
                        return
                    mode = cover_mode_combo.currentData()
                    mode = "light" if mode == "light" else "dark"
                    if self.parent_window.settings.get("album_theme_cover_mode") == mode:
                        return
                    self.parent_window.settings["album_theme_cover_mode"] = mode
                    if hasattr(self.parent_window, "save_settings"):
                        self.parent_window.save_settings()
                    pw = self.parent_window
                    # Force a fresh cover-designed palette for the new mode
                    try:
                        pw._album_colors_cover_source = None
                        pw._album_colors_cover_mode = None
                        if hasattr(pw, "_invalidate_album_hydrate_memo"):
                            pw._invalidate_album_hydrate_memo()
                        pw._album_hydrate_fp = None
                        if hasattr(pw, "_last_applied_palette"):
                            pw._last_applied_palette = None
                    except Exception:
                        pass
                    _pend = getattr(self, "_pending_theme_selection", None)
                    _pending_album = bool(_pend and (_pend[0] or "") == "album")
                    if pw.settings.get("theme") == "album" or _pending_album:
                        if hasattr(pw, "_sample_album_colors"):
                            try:
                                pw._sample_album_colors()
                            except Exception:
                                pass
                        pending = getattr(self, "_pending_theme_selection", None)
                        if pending and (pending[0] or "") == "album":
                            self._apply_theme(pending[0], pending[1], pending[2])
                        elif pw.settings.get("theme") == "album":
                            self._apply_theme("album", "", "")
                        self.refresh_album_swatch()

                cover_mode_combo.currentIndexChanged.connect(on_cover_mode_changed)
                # Keep the Album row in full hover chrome while this menu is open (popup steals Leave).
                cover_mode_combo.menuAboutToShow.connect(
                    lambda r=row: self._set_theme_row_forced_hover(r, True)
                )
                cover_mode_combo.menuClosed.connect(
                    lambda r=row: self._set_theme_row_forced_hover(r, False)
                )
                self._album_cover_mode_combo = cover_mode_combo

                prefer_saved_cb = QCheckBox("Prefer Saved")
                prefer_saved_cb.setObjectName("themePreferSavedCheck")
                prefer_saved_cb.setToolTip("Use saved (user edited) Album theme for current URL if available")
                if self.parent_window and getattr(self.parent_window, "settings", None) is not None:
                    prefer_saved_cb.setChecked(bool(self.parent_window.settings.get("album_theme_prefer_saved", True)))
                def on_prefer_saved_toggled(checked):
                    if self.parent_window and getattr(self.parent_window, "settings", None) is not None:
                        self.parent_window.settings["album_theme_prefer_saved"] = checked
                        if hasattr(self.parent_window, "save_settings"):
                            self.parent_window.save_settings()
                        # Prefer Saved changes which palette is used for this URL; sync _album_colors before preview.
                        pw = self.parent_window
                        _pend = getattr(self, "_pending_theme_selection", None)
                        _pending_album = bool(_pend and (_pend[0] or "") == "album")
                        if pw.settings.get("theme") == "album" or _pending_album:
                            # Drop settle memo so hydrate/sample re-resolve after the toggle
                            if hasattr(pw, "_invalidate_album_hydrate_memo"):
                                try:
                                    pw._invalidate_album_hydrate_memo()
                                except Exception:
                                    pass
                            if hasattr(pw, "_last_applied_palette"):
                                pw._last_applied_palette = None
                            if hasattr(pw, "_hydrate_album_colors_for_url") and getattr(pw, "web_view", None):
                                try:
                                    pw._hydrate_album_colors_for_url(pw.web_view.url())
                                except Exception:
                                    pass
                            if not checked and hasattr(pw, "_sample_album_colors"):
                                # Prefer Saved off: force native fetch (do not keep saved-only colors)
                                try:
                                    pw._album_hydrate_fp = None
                                    pw._sample_album_colors()
                                except Exception:
                                    pass
                        # Keep Prefer Saved responsive: use the same lightweight preview path as row clicks
                        # (skip expensive full apply/tooltip/global restyles while Settings is open).
                        pending = getattr(self, "_pending_theme_selection", None)
                        if pending:
                            theme_key, stem_s, folder_s = pending
                            if (theme_key or "") == "album":
                                self._apply_theme(theme_key, stem_s, folder_s)
                                self.refresh_album_swatch()
                                return

                        # No pending preview: if committed theme is Album, still update through lightweight path
                        # so toggling Prefer Saved immediately previews retrieved vs saved palette.
                        if self.parent_window.settings.get("theme") == "album":
                            self._apply_theme("album", "", "")
                            self.refresh_album_swatch()
                prefer_saved_cb.toggled.connect(on_prefer_saved_toggled)
                _ps_pal = self._get_settings_palette()
                if _ps_pal:
                    _ps_color = self._label_color_for_theme_list_row(row, _ps_pal)
                    prefer_saved_cb.setStyleSheet(
                        self._theme_checkbox_stylesheet(_ps_color, _ps_pal)
                    )
                    self._apply_theme_checkbox_tooltip_palette(prefer_saved_cb, _ps_pal)
                    apply_themed_menu_combo_palette(cover_mode_combo, _ps_pal)
                row_layout.addWidget(cover_mode_combo)
                row_layout.addWidget(prefer_saved_cb)
            swatch_label = QLabel()
            swatch_label.setObjectName("themeRowSwatch")
            swatch_label.setPixmap(_make_swatch_pixmap(colors))
            swatch_label.setCursor(Qt.CursorShape.PointingHandCursor)
            row_layout.addWidget(swatch_label)
            if add_save_album_button:
                save_btn = QPushButton()
                save_btn.setProperty("themeIcon", "save")
                save_btn.setToolTip("Save current Album theme to Album folder")
                save_btn.setFixedSize(28, 24)
                set_icon_safe(save_btn, "save", color=icon_color, fallback_text="Save")
                save_btn.clicked.connect(self._save_current_to_album)
                row_layout.addWidget(save_btn)
                self._album_save_btn = save_btn
                edit_btn = QPushButton()
                edit_btn.setProperty("themeIcon", "pen")
                edit_btn.setFixedSize(28, 24)
                set_icon_safe(edit_btn, "pen", color=icon_color, fallback_text="Edit")

                def on_edit_album_saved():
                    active_stem = (getattr(self, "_album_current_url_saved_stem", None) or "").strip()
                    if not active_stem:
                        return
                    active_display = active_stem.replace("_", " ")
                    popup = ThemeEditPopup(
                        self,
                        "Album",
                        active_stem,
                        active_display,
                        self._refresh_themes,
                    )
                    popup.setWindowModality(Qt.WindowModality.NonModal)
                    popup.finished.connect(lambda r, p=popup: self._on_theme_edit_popup_finished(r, p))
                    popup.show()

                edit_btn.clicked.connect(on_edit_album_saved)
                row_layout.addWidget(edit_btn)
                self._album_edit_btn = edit_btn

                del_btn_album_saved = QPushButton()
                del_btn_album_saved.setProperty("themeIcon", "trash-alt")
                del_btn_album_saved.setFixedSize(28, 24)
                set_icon_safe(del_btn_album_saved, "trash-alt", color=icon_color, fallback_text="Delete")

                def on_delete_album_saved():
                    active_stem = (getattr(self, "_album_current_url_saved_stem", None) or "").strip()
                    if not active_stem:
                        return
                    active_display = active_stem.replace("_", " ")
                    if not show_themed_yes_no_dialog(
                        self,
                        "Delete Theme",
                        f"Move \"{active_display}\" to Deleted?",
                        default_no=True,
                    ):
                        return
                    if not move_theme_to_deleted("Album", active_stem):
                        return
                    pw = self.parent_window
                    settings = getattr(pw, "settings", None) or {} if pw else {}
                    effective_key, effective_stem, effective_folder = self._effective_theme_selection()
                    url = None
                    if pw and getattr(pw, "web_view", None) and pw.web_view.url():
                        url = pw.web_view.url().toString()
                    if pw and hasattr(pw, "_revert_album_saved_theme_for_url"):
                        pw._revert_album_saved_theme_for_url(url)
                    if (
                        pw
                        and settings.get("theme") == "custom_folder"
                        and settings.get("custom_theme_folder") == "Album"
                        and (settings.get("custom_theme") or "") == active_stem
                    ):
                        pw.settings["theme"] = "album"
                        pw.settings["custom_theme"] = ""
                        pw.settings["custom_theme_folder"] = ""
                        if hasattr(pw, "save_settings"):
                            pw.save_settings()
                    stay_on_album = (effective_key or "") == "album" or (
                        effective_key == "custom_folder"
                        and (effective_folder or "") == "Album"
                        and self._album_stems_match(effective_stem, active_stem)
                    )
                    if stay_on_album:
                        self._apply_theme("album", "", "")
                    else:
                        pending = getattr(self, "_pending_theme_selection", None)
                        if pending:
                            self._apply_theme(pending[0], pending[1] or "", pending[2] or "")
                    self._last_album_saved_lookup_url = ""
                    self._last_album_saved_lookup_key = None
                    self._update_album_saved_row_state("")
                    self._refresh_themes_list_only()

                del_btn_album_saved.clicked.connect(on_delete_album_saved)
                row_layout.addWidget(del_btn_album_saved)
                self._album_delete_btn = del_btn_album_saved
                self._update_album_saved_row_state(album_saved_stem_for_url or "")
            if folder_name:
                rename_btn = QPushButton()
                rename_btn.setProperty("themeIcon", "pen")
                rename_btn.setToolTip("Edit theme (rename, folder, palette)")
                rename_btn.setFixedSize(28, 24)
                set_icon_safe(rename_btn, "pen", color=icon_color, fallback_text="Edit")
                def on_edit():
                    popup = ThemeEditPopup(self, folder_name, stem, display_name, self._refresh_themes)
                    popup.setWindowModality(Qt.WindowModality.NonModal)
                    popup.finished.connect(lambda r, p=popup: self._on_theme_edit_popup_finished(r, p))
                    popup.show()
                rename_btn.clicked.connect(on_edit)
                row_layout.addWidget(rename_btn)
                del_btn = QPushButton()
                del_btn.setProperty("themeIcon", "trash-alt")
                del_btn.setToolTip("Move theme to Deleted folder (can be restored later)")
                del_btn.setFixedSize(28, 24)
                set_icon_safe(del_btn, "trash-alt", color=icon_color, fallback_text="Delete")
                del_btn.setProperty("theme_folder", folder_name)
                del_btn.setProperty("theme_stem", stem or "")
                def on_delete():
                    if not show_themed_yes_no_dialog(
                        self,
                        "Delete Theme",
                        f"Move \"{display_name}\" to Deleted? You can restore it later.",
                        default_no=True,
                    ):
                        return
                    if move_theme_to_deleted(folder_name, stem):
                        if current_theme == "custom_folder" and current_folder == folder_name and (current_stem or "") == (stem or ""):
                            if self.parent_window and hasattr(self.parent_window, "settings"):
                                self.parent_window.settings["theme"] = "dark"
                                self.parent_window.settings["custom_theme"] = ""
                                self.parent_window.settings["custom_theme_folder"] = ""
                                if hasattr(self.parent_window, "save_settings"):
                                    self.parent_window.save_settings()
                                if hasattr(self.parent_window, "apply_theme"):
                                    self.parent_window.apply_theme()
                        self._refresh_themes()
                del_btn.clicked.connect(on_delete)
                row_layout.addWidget(del_btn)
            else:
                del_btn = None

            def on_row_click(event=None):
                if event and event.button() != Qt.MouseButton.LeftButton:
                    return
                self._apply_theme(theme_key, stem, folder_name)

            row.mousePressEvent = lambda e: on_row_click(e)
            row._theme_row_apply = lambda tk=theme_key, s=stem, fn=folder_name: self._apply_theme(tk, s, fn)
            if folder_name == "Album" and self._album_stems_match(stem, self._resolve_album_saved_stem_for_current_page()):
                row.setProperty("albumUrlMatch", "true")
                name_label.setProperty("albumUrlMatch", "true")
            for w in (check, name_label, swatch_label):
                w.mousePressEvent = lambda e, key=theme_key, s=stem, fn=folder_name: (on_row_click(e) if e.button() == Qt.MouseButton.LeftButton else None)
                w.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
            _apply_builtin_theme_row_tooltip(
                theme_key, row, check, name_label, swatch_label, folder_name=folder_name
            )
            layout_target = target_layout if target_layout is not None else self._scroll_layout
            layout_target.addWidget(row)
            # Nav grid: col0 = row; Album = Prefer Saved, Save, Edit, Delete; folder = Rename, Delete.
            if add_save_album_button:
                _nav_grid_add(
                    [row, cover_mode_combo, prefer_saved_cb, save_btn, edit_btn, del_btn_album_saved]
                )
            elif folder_name:
                _nav_grid_add([row, rename_btn, del_btn])
            else:
                _nav_grid_add([row, None, None])
            self._row_widgets.append((theme_key, stem, row, check))

        def add_collapsible_section(title, start_collapsed=None, header_note=None, build_rows=None):
            if start_collapsed is None:
                start_collapsed = title not in expanded_sections
            header = QFrame()
            header.setObjectName("themeSectionHeader")
            header.setCursor(Qt.CursorShape.PointingHandCursor)
            header_layout = QHBoxLayout(header)
            header_layout.setContentsMargins(0, 4, 0, 2)
            header_layout.setSpacing(6)
            arrow = QLabel()
            arrow.setObjectName("themeSectionArrow")
            arrow.setCursor(Qt.CursorShape.PointingHandCursor)
            arrow.setFocusPolicy(Qt.FocusPolicy.NoFocus)
            _set_theme_accordion_arrow(arrow, not start_collapsed, chevron_color)
            title_lab = QLabel(title)
            title_lab.setObjectName("themeSectionLabel")
            title_lab.setCursor(Qt.CursorShape.PointingHandCursor)
            title_lab.setFocusPolicy(Qt.FocusPolicy.NoFocus)
            header_layout.addWidget(arrow)
            header_layout.addWidget(title_lab)
            note_lab = None
            if header_note:
                note_lab = QLabel(f"({header_note})")
                note_lab.setObjectName("themeSectionHeaderNote")
                note_lab.setCursor(Qt.CursorShape.PointingHandCursor)
                note_lab.setToolTip("Themes saved from the Album player mode (Save) appear in this folder.")
                note_lab.setFocusPolicy(Qt.FocusPolicy.NoFocus)
                header_layout.addWidget(note_lab)
            header_layout.addStretch()
            content = QWidget()
            content.setObjectName("themeSectionContent")
            content.setVisible(not start_collapsed)
            content_layout = QVBoxLayout(content)
            content_layout.setContentsMargins(0, 0, 0, 0)
            content_layout.setSpacing(0)
            section_built = False

            def ensure_built():
                nonlocal section_built
                if section_built or build_rows is None:
                    return
                prev_lazy = self._theme_nav_lazy_insert_index
                hi = _nav_grid_index_of_header(header)
                self._theme_nav_lazy_insert_index = (
                    hi + 1 if hi >= 0 else len(self._theme_nav_grid)
                )
                try:
                    build_rows(content_layout)
                finally:
                    self._theme_nav_lazy_insert_index = prev_lazy
                section_built = True
                _rebuild_theme_nav_widgets()
                # Lazy-built rows need immediate selected/idle text styling; otherwise colors may appear
                # stale until hover triggers a repaint path.
                s = getattr(self.parent_window, "settings", None) or {}
                pending = getattr(self, "_pending_theme_selection", None)
                if pending:
                    self._update_check_marks(pending[0], pending[1], pending[2])
                else:
                    self._update_check_marks(
                        s.get("theme", "dark"),
                        s.get("custom_theme", "") or "",
                        s.get("custom_theme_folder", "") or "",
                    )
                self._sync_album_saved_row_state_from_url(force=True)

            container = QWidget()
            container.setProperty("sectionTitle", title)
            container_layout = QVBoxLayout(container)
            container_layout.setContentsMargins(0, 0, 0, 0)
            container_layout.setSpacing(0)
            container_layout.addWidget(header)
            container_layout.addWidget(content)
            self._scroll_layout.addWidget(container)

            def toggle():
                visible = content.isVisible()
                if not visible:
                    ensure_built()
                content.setVisible(not visible)
                p = _palette_for_theme_picker_accordion(self)
                cc = _theme_accordion_chevron_color(p)
                _set_theme_accordion_arrow(arrow, content.isVisible(), cc)

            def on_header_click(e):
                if e and e.button() == Qt.MouseButton.LeftButton:
                    toggle()

            header.mousePressEvent = on_header_click
            arrow.mousePressEvent = on_header_click
            title_lab.mousePressEvent = on_header_click
            if note_lab is not None:
                note_lab.mousePressEvent = on_header_click
            header.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
            header._theme_accordion_toggle = toggle
            self._theme_nav_grid.append([header, None, None])
            if not start_collapsed:
                ensure_built()
            return content_layout, ensure_built

        #add_section("Built-in")
        add_row("dark", None, "Dark", self._palette_to_swatch_list(DARK_THEME))
        add_row("light", None, "Light", self._palette_to_swatch_list(LIGHT_THEME))
        add_row("album", None, "Album (URL's Theme)", self._palette_to_swatch_list(
            getattr(self.parent_window, "_album_colors", None) or {"bg_main": "#2b2b2b", "accent": "#4a90e2", "text_primary": "#e0e0e0", "border": "#3a3a3a", "bg_hover": "#3a3a3a"}
        ), add_save_album_button=True)
        sep_block = QWidget(self._theme_scroll_content)
        sep_block_layout = QVBoxLayout(sep_block)
        sep_block_layout.setContentsMargins(0, 12, 0, 12)
        sep_block_layout.setSpacing(0)
        self._themes_album_accordion_separator = _make_theme_picker_separator(sep_block)
        sep_block_layout.addWidget(self._themes_album_accordion_separator)
        self._scroll_layout.addWidget(sep_block)
        for folder_name in get_color_scheme_folders():
            album_note = "Saved URL Themes - Used by Prefer Saved" if folder_name == "Album" else None
            fallback = ["#1a1a1a", "#4a90e2", "#e0e0e0"] if folder_name != "Light" else ["#f0f0f0", "#2563eb", "#1e1e1e"]
            add_collapsible_section(
                folder_name,
                start_collapsed=None,
                header_note=album_note,
                build_rows=lambda target_layout, fn=folder_name, fb=fallback: [
                    add_row(
                        "custom_folder",
                        stem,
                        display_name,
                        self._palette_to_swatch_list(load_custom_theme(base_dir / fn / f"{stem}.css")) or fb,
                        target_layout=target_layout,
                        folder_name=fn,
                    )
                    for display_name, stem in get_custom_themes_in_folder(fn)
                ],
            )
        deleted_list = list_deleted_themes()
        if deleted_list:
            def _build_deleted_rows(target_layout):
                for folder_name, stem, display_name in deleted_list:
                    row = QFrame()
                    row.setObjectName("themeRow")
                    row.setCursor(Qt.CursorShape.PointingHandCursor)
                    row_layout = QHBoxLayout(row)
                    row_layout.setContentsMargins(6, 4, 6, 4)
                    row_layout.setSpacing(10)
                    deleted_full_text = f"{folder_name} / {display_name}"
                    deleted_name_label = QLabel()
                    deleted_name_label.setObjectName("themeName")
                    deleted_name_label.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
                    deleted_name_label.setMaximumWidth(max_name_width)
                    fm = deleted_name_label.fontMetrics()
                    deleted_name_label.setText(fm.elidedText(deleted_full_text, Qt.TextElideMode.ElideRight, max_name_width))
                    deleted_name_label.setToolTip(deleted_full_text)
                    row_layout.addWidget(deleted_name_label)
                    row_layout.addStretch()
                    row.installEventFilter(self)
                    self._deleted_row_widgets.append((row, deleted_name_label))
                    restore_btn = QPushButton()
                    restore_btn.setProperty("themeIcon", "undo")
                    restore_btn.setToolTip("Move theme back to its original folder")
                    restore_btn.setFixedSize(28, 24)
                    set_icon_safe(restore_btn, "undo", color=icon_color, fallback_text="Restore")
                    def on_restore(checked, fn=folder_name, s=stem):
                        if restore_deleted_theme(fn, s):
                            self._apply_restored_album_saved_theme_if_needed(fn, s)
                            self._refresh_themes_list_only()
                        else:
                            show_themed_small_ok_dialog(
                                self,
                                "Restore Theme",
                                f"Could not restore \"{s}\" to {fn}. Check that the file exists in Deleted.",
                            )
                    restore_btn.clicked.connect(on_restore)
                    row_layout.addWidget(restore_btn)
                    perm_del_btn = QPushButton()
                    perm_del_btn.setProperty("themeIcon", "trash-alt")
                    perm_del_btn.setToolTip("Permanently delete this theme (cannot be restored)")
                    perm_del_btn.setFixedSize(28, 24)
                    set_icon_safe(perm_del_btn, "trash-alt", color=icon_color, fallback_text="Delete")
                    def on_permanent_delete(checked, fn=folder_name, s=stem):
                        if not show_themed_yes_no_dialog(
                            self,
                            "Permanently delete",
                            f"Permanently delete \"{display_name}\"? This cannot be undone.",
                            default_no=True,
                        ):
                            return
                        if permanently_delete_theme(fn, s):
                            self._refresh_themes()
                    perm_del_btn.clicked.connect(on_permanent_delete)
                    row_layout.addWidget(perm_del_btn)
                    _nav_grid_add([restore_btn, perm_del_btn, None])
                    target_layout.addWidget(row)
            add_collapsible_section("Deleted themes", start_collapsed=None, build_rows=_build_deleted_rows)
        _rebuild_theme_nav_widgets()
        self._update_check_marks(current_theme, current_stem, current_folder)
        self._sync_album_saved_row_state_from_url(force=True)

    def _current_album_theme_lookup_urls(self):
        """Candidate page URLs when matching saved Album themes (track page vs cache key, etc.)."""
        urls = []
        pw = self.parent_window
        if not pw:
            return urls
        wv = getattr(pw, "web_view", None)
        if wv is not None and wv.url():
            u = wv.url().toString().strip()
            if u:
                urls.append(u)
        cache_url = getattr(pw, "_album_colors_url", None)
        if cache_url:
            cu = str(cache_url).strip()
            if cu and cu not in urls:
                urls.append(cu)
        return urls

    def _resolve_album_saved_stem_for_current_page(self):
        try:
            from modules.themes import find_album_stem_by_urls
            urls = self._current_album_theme_lookup_urls()
            if not urls:
                return ""
            stem, _ = find_album_stem_by_urls(urls)
            return (stem or "").strip()
        except Exception:
            return ""

    def _sync_album_saved_row_state_from_url(self, *, force=False):
        """Refresh Album-folder URL-match highlight + Save/Edit/Delete row state."""
        lookup_urls = self._current_album_theme_lookup_urls()
        lookup_key = tuple(lookup_urls)
        if not force and lookup_key == getattr(self, "_last_album_saved_lookup_key", None):
            return
        self._last_album_saved_lookup_key = lookup_key
        self._last_album_saved_lookup_url = lookup_urls[0] if lookup_urls else ""
        prev_stem = (getattr(self, "_album_current_url_saved_stem", None) or "").strip()
        stem = self._resolve_album_saved_stem_for_current_page()
        self._update_album_saved_row_state(stem)
        if prev_stem and not stem:
            pw = self.parent_window
            if pw and hasattr(pw, "_revert_album_saved_theme_for_url"):
                try:
                    url = lookup_urls[0] if lookup_urls else None
                    pw._revert_album_saved_theme_for_url(url)
                except Exception:
                    pass

    def refresh_album_swatch(self):
        """Update the Album row's color swatch from current _album_colors (e.g. after URL change)."""
        for theme_key, stem, row, check in self._row_widgets:
            if theme_key == "album" and (stem or "") == "":
                swatch_label = row.findChild(QLabel, "themeRowSwatch")
                if swatch_label is not None:
                    colors = self._palette_to_swatch_list(
                        getattr(self.parent_window, "_album_colors", None)
                        or {"bg_main": "#2b2b2b", "accent": "#4a90e2", "text_primary": "#e0e0e0", "border": "#3a3a3a", "bg_hover": "#3a3a3a"}
                    )
                    swatch_label.setPixmap(_make_swatch_pixmap(colors))
                break
        self._sync_album_saved_row_state_from_url()

    def _album_stems_match(self, row_stem, saved_stem):
        """Match Album stems robustly (handles Scheme_ prefix and case differences)."""
        def _norm(s):
            t = (s or "").strip()
            if t.startswith("Scheme_"):
                t = t[7:]
            return t.lower()
        return bool(_norm(row_stem)) and _norm(row_stem) == _norm(saved_stem)

    def _update_album_saved_row_state(self, saved_stem):
        """Update Album row buttons + Album folder highlight without rebuilding the full theme list."""
        new_saved = (saved_stem or "").strip()
        self._album_current_url_saved_stem = new_saved
        has_saved = bool(new_saved)
        saved_display = new_saved.replace("_", " ") if has_saved else ""

        if getattr(self, "_album_edit_btn", None) is not None:
            self._album_edit_btn.setVisible(has_saved)
            self._album_edit_btn.setEnabled(has_saved)
            self._album_edit_btn.setToolTip(
                f"Edit saved theme for current URL ({saved_display})" if has_saved else "Edit saved theme for current URL"
            )
        if getattr(self, "_album_delete_btn", None) is not None:
            self._album_delete_btn.setVisible(has_saved)
            self._album_delete_btn.setEnabled(has_saved)
            self._album_delete_btn.setToolTip(
                "Delete saved theme for current URL (moves to Deleted)" if has_saved else "No saved theme for current URL"
            )

        changed_rows = []
        for theme_key, stem, row, _check in self._row_widgets:
            if theme_key != "custom_folder" or (row.property("theme_folder") or "") != "Album":
                continue
            is_match = has_saved and self._album_stems_match(stem, new_saved)
            old_match = str(row.property("albumUrlMatch")).lower() == "true"
            name_label = row.findChild(QLabel, "themeName")
            old_label_match = bool(name_label is not None and str(name_label.property("albumUrlMatch")).lower() == "true")
            if is_match != old_match:
                row.setProperty("albumUrlMatch", "true" if is_match else "false")
                changed_rows.append(row)
            if name_label is not None and is_match != old_label_match:
                name_label.setProperty("albumUrlMatch", "true" if is_match else "false")
                style = name_label.style()
                if style is not None:
                    style.unpolish(name_label)
                    style.polish(name_label)
                name_label.update()
        for row in changed_rows:
            style = row.style()
            if style is not None:
                style.unpolish(row)
                style.polish(row)
            row.update()
        # Inline row text styles are applied in Python; refresh immediately so highlight/bold updates
        # as soon as URL changes (without requiring hover to trigger a repaint path).
        p = self._get_settings_palette()
        if p:
            self.apply_theme_row_colors(p, refresh_chrome=False)
        self._maybe_rewire_settings_themes_tab_order()

    def _update_check_marks(self, current_theme=None, current_stem=None, current_folder=None):
        settings = getattr(self.parent_window, "settings", None) or {}
        if current_theme is None:
            current_theme = settings.get("theme", "dark")
        if current_stem is None:
            current_stem = settings.get("custom_theme", "")
        if current_folder is None:
            current_folder = settings.get("custom_theme_folder", "")
        if getattr(self, "_album_save_btn", None) is not None:
            self._album_save_btn.setEnabled(current_theme == "album")
        for theme_key, stem, row, check in self._row_widgets:
            row_folder = row.property("theme_folder") or ""
            if theme_key == "custom_folder":
                # Match custom_folder row, or legacy custom_dark/custom_light (same as folder Dark/Light)
                folder_match = (current_theme == "custom_folder" and (row_folder or "") == (current_folder or "")) or (current_theme == "custom_dark" and row_folder == "Dark") or (current_theme == "custom_light" and row_folder == "Light")
                selected = folder_match and (stem or "") == (current_stem or "")
            else:
                selected = (theme_key == current_theme and (stem or "") == (current_stem or ""))
            if selected:
                check.setText("✓")
                row.setObjectName("themeRowSelected")
            else:
                check.setText("")
                row.setObjectName("themeRow")
        p = self._get_settings_palette()
        if p:
            self.apply_theme_row_colors(p, refresh_chrome=False)

    def _build_preview_palette_for_selection(self, theme_key, stem_s, folder_s):
        """Build a full preview palette for a theme row selection (no UI apply)."""
        if not self.parent_window or not hasattr(self.parent_window, "settings"):
            return None
        try:
            from modules.themes import get_current_palette
            album_colors_for_preview = None
            if theme_key == "album" and self.parent_window is not None:
                try:
                    url = ""
                    wv = getattr(self.parent_window, "web_view", None)
                    if wv is not None and wv.url():
                        url = wv.url().toString()
                    if url and "bandcamp.com" in url.lower():
                        if hasattr(self.parent_window, "_hydrate_album_colors_for_url"):
                            self.parent_window._hydrate_album_colors_for_url(url)
                        cache_key = None
                        if hasattr(self.parent_window, "_normalize_album_cache_url"):
                            cache_key = self.parent_window._normalize_album_cache_url(url)
                        ac = getattr(self.parent_window, "_album_colors", None)
                        if (
                            isinstance(ac, dict)
                            and ac
                            and cache_key
                            and getattr(self.parent_window, "_album_colors_url", None) == cache_key
                        ):
                            album_colors_for_preview = dict(ac)
                except Exception:
                    pass
            preview_settings = {
                "theme": theme_key,
                "custom_theme": stem_s,
                "custom_theme_folder": folder_s if theme_key == "custom_folder" else "",
            }
            preview_palette = get_current_palette(
                preview_settings,
                custom_theme_stem=stem_s,
                album_colors=album_colors_for_preview,
            )
            return dict(preview_palette) if isinstance(preview_palette, dict) else None
        except Exception:
            return None

    def get_pending_preview_palette(self):
        """Palette for the uncommitted Themes-tab selection, if any."""
        pending = getattr(self, "_pending_theme_selection", None)
        if not pending:
            return None
        theme_key, stem_s, folder_s = pending
        return self._build_preview_palette_for_selection(theme_key, stem_s or "", folder_s or "")

    def restore_pending_preview_if_any(self) -> bool:
        """Re-apply lightweight Themes-tab preview after Edit Theme preview ends."""
        pending = getattr(self, "_pending_theme_selection", None)
        if not pending:
            return False
        theme_key, stem_s, folder_s = pending
        self._apply_theme(theme_key, stem_s or "", folder_s or "")
        return True

    def _apply_theme(self, theme_key, stem, folder_name=None):
        if not self.parent_window or not hasattr(self.parent_window, "settings"):
            return
        stem_s = stem or ""
        folder_s = folder_name or ""
        self._pending_theme_selection = (theme_key, stem_s, folder_s)
        self._update_check_marks(theme_key, stem_s, folder_s)

        # Lightweight preview: scope-limited apply via _preview_palette (no settings save, no loading overlay).
        try:
            preview_palette = self._build_preview_palette_for_selection(theme_key, stem_s, folder_s)
            self.parent_window._preview_palette = preview_palette
        except Exception:
            self.parent_window._preview_palette = None

        try:
            if hasattr(self.parent_window, "_apply_theme_styles"):
                self.parent_window._apply_theme_styles()
        except Exception:
            pass
        # Keep Settings dialog in sync when "Settings Theme = Same as Player".
        dlg = self.window()
        if dlg is not None and hasattr(dlg, "_apply_theme_styles"):
            try:
                dlg._apply_theme_styles()
            except RuntimeError:
                pass

    def _effective_theme_selection(self):
        """Themes tab: pending live-preview row, or committed player settings."""
        pending = getattr(self, "_pending_theme_selection", None)
        if pending:
            return pending
        settings = getattr(self.parent_window, "settings", None) or {}
        return (
            settings.get("theme", "dark"),
            settings.get("custom_theme", "") or "",
            settings.get("custom_theme_folder", "") or "",
        )

    def apply_theme_selection_to_settings(self):
        """Commit pending player-theme selection to settings (no save/apply)."""
        if not self.parent_window or not hasattr(self.parent_window, "settings"):
            return False
        pending = getattr(self, "_pending_theme_selection", None)
        if not pending:
            return False
        theme_key, stem, folder_name = pending
        self.parent_window.settings["theme"] = theme_key
        self.parent_window.settings["custom_theme"] = stem or ""
        if theme_key == "custom_folder" and folder_name:
            self.parent_window.settings["custom_theme_folder"] = folder_name
        else:
            self.parent_window.settings["custom_theme_folder"] = ""
        return True

    def clear_player_theme_preview(self, reapply=True):
        """Clear pending preview selection and optional preview palette; optionally re-apply full theme."""
        pw = self.parent_window
        if not pw:
            return
        had_preview = getattr(pw, "_preview_palette", None) is not None
        if had_preview:
            pw._preview_palette = None
        self._pending_theme_selection = None
        if reapply:
            restyled = pw.apply_theme() if hasattr(pw, "apply_theme") else False
            if hasattr(pw, "_apply_theme_styles") and not restyled:
                pw._apply_theme_styles()
        s = getattr(pw, "settings", None) or {}
        self._update_check_marks(
            s.get("theme", "dark"),
            s.get("custom_theme", "") or "",
            s.get("custom_theme_folder", "") or "",
        )

    def refresh_pending_album_preview_after_player_album_colors_changed(self):
        """While Album is the pending Settings preview, recompute _preview_palette after URL/sampling updates _album_colors."""
        pending = getattr(self, "_pending_theme_selection", None)
        if not pending or not self.parent_window:
            return
        if (pending[0] or "") != "album":
            return
        self._apply_theme("album", pending[1] or "", pending[2] or "")
        try:
            self.refresh_album_swatch()
        except Exception:
            pass

    def _refresh_themes(self):
        self._populate_themes(invalidate_album_url_cache=True)
        if getattr(self, "_settings_theme_combo", None) is not None:
            self._populate_settings_theme_combo()
        dlg = self.window()
        if dlg is not None and hasattr(dlg, "_apply_theme_styles"):
            dlg._apply_theme_styles()

    def _refresh_themes_list_only(self):
        """Reload theme rows from disk; refresh Themes tab chrome only (skip full Settings stylesheet when player theme unchanged)."""
        self._populate_themes()
        if getattr(self, "_settings_theme_combo", None) is not None:
            self._populate_settings_theme_combo()
        dlg = self.window()
        if dlg is not None and hasattr(dlg, "_apply_themes_page_styles"):
            dlg._apply_themes_page_styles()
        elif dlg is not None and hasattr(dlg, "_apply_theme_styles"):
            dlg._apply_theme_styles()

    def _on_theme_edit_popup_finished(self, result, popup=None):
        """After Save: full Settings refresh only if the saved file is the active player theme; else reload list like Close."""
        if result != QDialog.DialogCode.Accepted:
            return
        pw = getattr(self, "parent_window", None)
        if popup is None:
            self._refresh_themes()
            return
        folder = getattr(popup, "_folder_name", None) or ""
        stem = getattr(popup, "_stem", None) or ""
        if _theme_edit_saved_file_matches_player(pw, folder, stem):
            self._refresh_themes()
        else:
            self._refresh_themes_list_only()
        if pw is not None and getattr(pw, "_theme_edit_skip_next_settings_full_sync", False):
            QTimer.singleShot(0, lambda p=pw: setattr(p, "_theme_edit_skip_next_settings_full_sync", False))

    def _refresh_album_palette_after_save(self, settings):
        """After writing Album .css: reload saved palette when Prefer Saved is on."""
        if not settings.get("album_theme_prefer_saved"):
            return
        pw = self.parent_window
        if not pw:
            return
        pending = getattr(self, "_pending_theme_selection", None)
        if pending and (pending[0] or "") == "album":
            self._apply_theme(pending[0], pending[1] or "", pending[2] or "")
            return
        if settings.get("theme") == "album" and getattr(pw, "_sample_album_colors", None):
            pw._sample_album_colors()

    def _apply_restored_album_saved_theme_if_needed(self, folder_name, stem):
        """After restoring an Album .css from Deleted: re-apply saved palette when it matches the current URL."""
        if (folder_name or "") != "Album" or not (stem or "").strip():
            return
        pw = self.parent_window
        if not pw:
            return
        settings = getattr(pw, "settings", None) or {}
        url = ""
        wv = getattr(pw, "web_view", None)
        if wv is not None and wv.url():
            url = wv.url().toString().strip()
        if not url:
            return
        try:
            from modules.themes import find_album_stem_by_url
            url_stem, _ = find_album_stem_by_url(url)
        except Exception:
            return
        if not self._album_stems_match(url_stem or "", stem):
            return
        self._last_album_saved_lookup_url = ""
        self._last_album_saved_lookup_key = None
        effective_key, _, _ = self._effective_theme_selection()
        album_active = (effective_key or "") == "album" or settings.get("theme") == "album"
        if settings.get("album_theme_prefer_saved", True) and album_active:
            if hasattr(pw, "_hydrate_album_colors_for_url"):
                pw._hydrate_album_colors_for_url(url)
            self._refresh_album_palette_after_save(settings)
        else:
            self._update_album_saved_row_state(url_stem or stem)
        try:
            self.refresh_album_swatch()
        except Exception:
            pass

    def _save_current_to_album(self):
        """Save current palette as a .css in Themes/Album. Only when Album theme selected. Same-URL = replace prompt."""
        try:
            from modules.themes import write_theme_css, get_color_scheme_dir, find_album_stem_by_url
            from modules.utils import sanitize_filename
        except ImportError:
            show_themed_small_ok_dialog(self, "Theme", "Could not import theme or utils module.")
            return
        settings = getattr(self.parent_window, "settings", None) or {}
        effective_theme, _, _ = self._effective_theme_selection()
        if (effective_theme or "") != "album":
            show_themed_small_ok_dialog(
                self,
                "Theme",
                "Select the Album theme first so the saved colors match the current page.",
            )
            return
        p = getattr(self.parent_window, "get_palette", None) and self.parent_window and self.parent_window.get_palette()
        if not p:
            show_themed_small_ok_dialog(self, "Theme", "No current palette available.")
            return
        url = None
        if getattr(self.parent_window, "web_view", None) and self.parent_window.web_view.url():
            url = self.parent_window.web_view.url().toString().strip()
        existing_stem, _ = find_album_stem_by_url(url) if url else (None, None)
        if existing_stem:
            if not show_themed_yes_no_dialog(
                self,
                "Theme already saved from this URL",
                f"You already have a theme saved from this URL (\"{existing_stem}\"). Replace it?",
                default_no=True,
            ):
                return
            stem = existing_stem
            if write_theme_css("Album", stem, p, saved_from_url=url):
                show_themed_small_ok_dialog(self, "Theme", f"Replaced \"{stem}.css\" in Themes/Album.")
                self._refresh_themes()
                self._refresh_album_palette_after_save(settings)
            else:
                show_themed_small_ok_dialog(self, "Theme", "Could not write theme file.")
            return
        default_name = "Album_theme"
        if url and getattr(self.parent_window, "extract_artist_album_from_url", None):
            extracted = self.parent_window.extract_artist_album_from_url(url)
            if extracted and " - " in extracted:
                artist, album = extracted.split(" - ", 1)
                default_name = f"{album.strip()} | {artist.strip()}"
            elif extracted:
                default_name = extracted.strip()
        ok, name = show_themed_line_input_dialog(
            self,
            "Save to Album",
            "Theme name (used to generate file name):",
            default_name,
        )
        if not ok or not name or not name.strip():
            return
        stem = sanitize_filename(name.strip().replace(" | ", "_").replace(" ", "_")) or "Album_theme"
        album_dir = get_color_scheme_dir() / "Album"
        existing = album_dir / f"{stem}.css"
        if existing.exists():
            if not show_themed_yes_no_dialog(
                self,
                "Theme already exists",
                f"A theme named \"{stem}\" already exists in Album. Overwrite?",
                default_no=True,
            ):
                return
        if write_theme_css("Album", stem, p, saved_from_url=url):
            show_themed_small_ok_dialog(self, "Theme", f"Saved as \"{stem}.css\" in Themes/Album.")
            self._refresh_themes()
            self._refresh_album_palette_after_save(settings)
        else:
            show_themed_small_ok_dialog(self, "Theme", "Could not write theme file.")

    def _open_color_scheme_folder(self):
        try:
            from modules.themes import get_color_scheme_dir
            folder = get_color_scheme_dir()
            if folder.exists():
                QDesktopServices.openUrl(QUrl.fromLocalFile(str(folder.resolve())))
            else:
                show_themed_small_ok_dialog(self, "Theme", "Themes folder not found.")
        except Exception as e:
            show_themed_small_ok_dialog(self, "Theme", f"Could not open folder: {e}")

    def _clear_theme_cache(self):
        if self.parent_window and hasattr(self.parent_window, "_clear_theme_cache"):
            self.parent_window._clear_theme_cache()
        dlg = self.window()
        if dlg is not None and hasattr(dlg, "_apply_theme_styles"):
            QTimer.singleShot(0, lambda: dlg._apply_theme_styles() if dlg.isVisible() else None)

    def _sync_chrome_style_combo_from_settings(self):
        combo = getattr(self, "_chrome_style_combo", None)
        if combo is None or not self.parent_window:
            return
        settings = getattr(self.parent_window, "settings", None) or {}
        v = str(settings.get("chrome_style", "shaded") or "shaded").strip().lower()
        if v not in ("flat", "shaded"):
            v = "shaded"
        idx = 1 if v == "shaded" else 0
        combo.blockSignals(True)
        combo.setCurrentIndex(idx)
        combo.blockSignals(False)

    def _on_chrome_style_changed(self, index):
        combo = getattr(self, "_chrome_style_combo", None)
        win = self.parent_window
        if combo is None or not win or not hasattr(win, "settings"):
            return
        data = combo.itemData(index)
        if data is None:
            data = "shaded" if index else "flat"
        win.settings["chrome_style"] = str(data)
        if hasattr(win, "save_settings"):
            win.save_settings()
        if hasattr(win, "apply_chrome_style_changed"):
            win.apply_chrome_style_changed()

    def _populate_settings_theme_combo(self):
        """Fill Settings theme combo: Same as Player, Light, Dark, then custom themes from Themes folders."""
        combo = self._settings_theme_combo
        combo.blockSignals(True)
        combo.clear()
        combo.addItem("Same as Player", ("same", None, None))
        combo.addItem("Light", ("light", None, None))
        combo.addItem("Dark", ("dark", None, None))
        combo.addItem("--", None)
        try:
            from modules.themes import get_color_scheme_folders, get_custom_themes_in_folder
            for folder_name in get_color_scheme_folders():
                for display_name, stem in get_custom_themes_in_folder(folder_name):
                    label = f"{folder_name}: {display_name}"
                    combo.addItem(label, ("custom", folder_name, stem))
        except Exception:
            pass
        combo.blockSignals(False)
        # Restore selection from settings
        settings = getattr(self.parent_window, "settings", None) or {}
        mode = (settings.get("settings_dialog_theme") or "same").lower()
        folder = settings.get("settings_dialog_theme_folder") or ""
        stem = settings.get("settings_dialog_theme_stem") or ""
        idx = 0
        if mode == "light":
            idx = 1
        elif mode == "dark":
            idx = 2
        elif mode == "custom" and folder and stem:
            for i in range(combo.count()):
                data = combo.itemData(i)
                if isinstance(data, (list, tuple)) and len(data) == 3 and data[0] == "custom" and data[1] == folder and data[2] == stem:
                    idx = i
                    break
        combo.setCurrentIndex(idx)

    def _on_settings_theme_changed(self, index):
        """Save chosen Settings theme and refresh the dialog."""
        combo = self._settings_theme_combo
        data = combo.itemData(index)
        if data is None:  # separator – keep selection on a valid item
            combo.setCurrentIndex(0)  # Same as Player
            return
        if not isinstance(data, (list, tuple)) or len(data) != 3:
            return
        mode, folder, stem = data
        win = self.parent_window
        if not win or not hasattr(win, "settings"):
            return
        win.settings["settings_dialog_theme"] = mode
        win.settings["settings_dialog_theme_folder"] = folder or ""
        win.settings["settings_dialog_theme_stem"] = stem or ""
        if hasattr(win, "save_settings"):
            win.save_settings()
        dlg = self.window()
        if dlg is not None and hasattr(dlg, "_apply_theme_styles"):
            dlg._apply_theme_styles()


# ============================================================================
# COMPACT LOADING OVERLAY (matches image viewer: small, transparent, animated)
# ============================================================================

class _LoadingAnimationProps(QObject):
    """Holds rotation and pulse for loading animation (Property for QPropertyAnimation)."""
    rotation_angle_changed = Signal(float)
    pulse_opacity_changed = Signal(float)

    def __init__(self, parent=None):
        super().__init__(parent)
        self._rotation_angle = 0.0
        self._pulse_opacity = 1.0

    def get_rotation_angle(self):
        return self._rotation_angle

    def set_rotation_angle(self, value):
        self._rotation_angle = value
        self.rotation_angle_changed.emit(value)

    def get_pulse_opacity(self):
        return self._pulse_opacity

    def set_pulse_opacity(self, value):
        self._pulse_opacity = value
        self.pulse_opacity_changed.emit(value)

    rotation_angle = Property(float, get_rotation_angle, set_rotation_angle)
    pulse_opacity = Property(float, get_pulse_opacity, set_pulse_opacity)


class CompactLoadingOverlay(QWidget):
    """Small, semi-transparent, animated loading overlay (same style as image viewer)."""
    OVERLAY_WIDTH = 180
    OVERLAY_HEIGHT = 200

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setAutoFillBackground(False)
        self.setFixedSize(self.OVERLAY_WIDTH, self.OVERLAY_HEIGHT)
        self.hide()
        self._cover_parent = False

        logo_path = Path(__file__).resolve().parent.parent / "Logo" / "bandcamp-button-circle-line-aqua-128.png"
        self._logo_pixmap = None
        if logo_path.exists():
            self._logo_pixmap = QPixmap(str(logo_path))
            self._logo_pixmap = self._logo_pixmap.scaled(50, 50, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation)

        self._props = _LoadingAnimationProps(self)
        self._status_text = "Loading..."
        self._offprocess_chrome = False
        # When covering a parent: dim fill is on by default. Digests etc. can disable it
        # so only the spinner/chrome paints over an already-dark well.
        self._cover_dim = True
        # Clockwise rotation (360 → 0), same as regular mode and image viewer
        self._rotation_anim = QPropertyAnimation(self._props, b"rotation_angle")
        self._rotation_anim.setDuration(1500)
        self._rotation_anim.setStartValue(360)
        self._rotation_anim.setEndValue(0)
        self._rotation_anim.setLoopCount(-1)
        self._rotation_anim.setEasingCurve(QEasingCurve.Type.Linear)

        self._pulse_anim = QPropertyAnimation(self._props, b"pulse_opacity")
        self._pulse_anim.setDuration(1500)
        self._pulse_anim.setStartValue(0.4)
        self._pulse_anim.setEndValue(1.0)
        self._pulse_anim.setLoopCount(1)
        self._pulse_anim.setEasingCurve(QEasingCurve.Type.InOutSine)
        self._pulse_reverse = QPropertyAnimation(self._props, b"pulse_opacity")
        self._pulse_reverse.setDuration(1500)
        self._pulse_reverse.setStartValue(1.0)
        self._pulse_reverse.setEndValue(0.4)
        self._pulse_reverse.setLoopCount(1)
        self._pulse_reverse.setEasingCurve(QEasingCurve.Type.InOutSine)
        self._pulse_anim.finished.connect(self._pulse_reverse.start)
        self._pulse_reverse.finished.connect(self._pulse_anim.start)

        self._props.rotation_angle_changed.connect(self.update)
        self._props.pulse_opacity_changed.connect(self.update)

    def set_offprocess_chrome(self, enabled: bool) -> None:
        """When True, paint dim cover only; off-process spinner owns logo/arc/status."""
        enabled = bool(enabled)
        self._offprocess_chrome = enabled
        if enabled:
            if getattr(self, "_rotation_anim", None) is not None:
                self._rotation_anim.stop()
            if getattr(self, "_pulse_anim", None) is not None:
                self._pulse_anim.stop()
            if getattr(self, "_pulse_reverse", None) is not None:
                self._pulse_reverse.stop()
        elif self.isVisible():
            if getattr(self, "_rotation_anim", None) is not None:
                self._rotation_anim.start()
            if getattr(self, "_pulse_anim", None) is not None:
                self._pulse_anim.start()
        self.update()

    def showEvent(self, event):
        super().showEvent(event)
        if getattr(self, "_offprocess_chrome", False):
            return
        if getattr(self, "_rotation_anim", None) is not None:
            self._rotation_anim.start()
        if getattr(self, "_pulse_anim", None) is not None:
            self._pulse_anim.start()

    def hideEvent(self, event):
        super().hideEvent(event)
        self._offprocess_chrome = False
        if getattr(self, "_rotation_anim", None) is not None:
            self._rotation_anim.stop()
        if getattr(self, "_pulse_anim", None) is not None:
            self._pulse_anim.stop()
        if getattr(self, "_pulse_reverse", None) is not None:
            self._pulse_reverse.stop()

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        rect = self.rect()
        if getattr(self, "_cover_parent", False):
            # Full-dialog cover: optional dim fill (skip when well is already dark).
            if getattr(self, "_cover_dim", True):
                painter.fillRect(rect, QColor(0, 0, 0, 180))
        else:
            painter.setBrush(QBrush(QColor(0, 0, 0, 180)))
            painter.setPen(QPen(QColor(255, 255, 255, 30), 1))
            painter.drawRoundedRect(rect.adjusted(0, 0, -1, -1), 8, 8)

        if getattr(self, "_offprocess_chrome", False):
            painter.end()
            return

        center_x = self.width() / 2
        center_y = self.height() / 2
        loader_radius = 30
        loader_width = 4
        # Measure status first so the full chrome stack (arc + label + dots) can be
        # vertically centered as one unit — especially important for tall cover wells
        # (digest) where the old center_y-15 bias sat the group too low and looked jumpy
        # as the parent height settled.
        font = painter.font()
        font.setPointSize(14)
        font.setBold(True)
        painter.setFont(font)
        text = self._status_text or "Loading..."
        fm = painter.fontMetrics()
        text_gap = 20
        dot_radius = 4
        dots_gap = 8
        cluster_above = float(loader_radius)
        cluster_below = float(loader_radius + text_gap + fm.ascent() + fm.descent() + dots_gap + dot_radius)
        cluster_h = cluster_above + cluster_below
        if getattr(self, "_cover_parent", False):
            loader_center_y = center_y - cluster_h / 2.0 + cluster_above
        else:
            # Compact card: keep the slight upward bias used historically.
            loader_center_y = center_y - 15

        pen = QPen()
        pen.setWidth(loader_width)
        pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        ag = self._props._rotation_angle
        conical = QConicalGradient(center_x, loader_center_y, ag)
        conical.setColorAt(0.0, QColor(29, 160, 195))
        conical.setColorAt(0.25, QColor(20, 140, 175))
        conical.setColorAt(0.5, QColor(15, 120, 155))
        conical.setColorAt(0.75, QColor(20, 140, 175))
        conical.setColorAt(1.0, QColor(29, 160, 195))
        pen.setBrush(conical)
        painter.setPen(pen)
        loader_rect = QRect(
            int(center_x - loader_radius),
            int(loader_center_y - loader_radius),
            int(loader_radius * 2),
            int(loader_radius * 2),
        )
        painter.drawArc(loader_rect, int(ag * 16), int(270 * 16))

        if self._logo_pixmap and not self._logo_pixmap.isNull():
            ls = self._logo_pixmap.size()
            painter.drawPixmap(int(center_x - ls.width() / 2), int(loader_center_y - ls.height() / 2), self._logo_pixmap)

        text_color = QColor(220, 220, 220)
        text_color.setAlphaF(self._props._pulse_opacity)
        painter.setPen(text_color)
        text_x = int(center_x - fm.boundingRect(text).width() / 2)
        text_y = int(loader_center_y + loader_radius + text_gap + fm.ascent())
        painter.drawText(text_x, text_y, text)

        dot_spacing = 12
        dots_start_x = center_x - (dot_spacing * 1.5)
        dots_y = text_y + fm.descent() + dots_gap
        base = QColor(29, 160, 195)
        for i in range(3):
            dot_x = dots_start_x + (i * dot_spacing)
            dot_opacity = max(0.3, self._props._pulse_opacity - (i * 0.2))
            dot_color = QColor(
                min(255, int(base.red() * (1.0 + i * 0.15))),
                min(255, int(base.green() * (1.0 + i * 0.15))),
                min(255, int(base.blue() * (1.0 + i * 0.15))),
            )
            dot_color.setAlphaF(dot_opacity)
            painter.setBrush(QBrush(dot_color))
            painter.setPen(Qt.PenStyle.NoPen)
            painter.drawEllipse(int(dot_x - dot_radius), int(dots_y - dot_radius), dot_radius * 2, dot_radius * 2)
        painter.end()

    def set_status_text(self, text):
        self._status_text = text or "Loading..."
        self.update()

    def set_cover_parent(self, enabled):
        self._cover_parent = bool(enabled)
        if self._cover_parent and self.parentWidget() is not None:
            # Release fixed-size constraints so full-cover geometry can take effect.
            self.setMinimumSize(0, 0)
            self.setMaximumSize(16777215, 16777215)
            self.setGeometry(self.parentWidget().rect())
        elif not self._cover_parent:
            self.setFixedSize(self.OVERLAY_WIDTH, self.OVERLAY_HEIGHT)
        self.update()

    def set_cover_dim(self, enabled: bool) -> None:
        """When covering a parent, optionally skip the black dim fill (spinner only)."""
        self._cover_dim = bool(enabled)
        self.update()


# ============================================================================
# Theme Edit Popup (single dialog: rename, folder, create folder, palette, preview)
# ============================================================================

# Only these 3 keys are shown in the theme editor. Accent also sets accent_hover; Text Primary also sets icon_default.
THEME_EDIT_PALETTE_KEYS = ("bg_main", "accent", "text_primary")  # Order matches Themes menu palette


def _palette_key_label(key):
    """Human-readable label for a palette key in the Edit theme dialog."""
    labels = {"bg_main": "Background", "accent": "Accent", "text_primary": "Text & Icons"}
    return labels.get(key, key.replace("_", " ").title())


def _format_theme_linked_url_display(url, parent_window=None):
    """Human-friendly one-line label for a saved-from-url binding (full URL in tooltip)."""
    url = (url or "").strip()
    if not url:
        return ""
    if parent_window and getattr(parent_window, "extract_artist_album_from_url", None):
        try:
            extracted = parent_window.extract_artist_album_from_url(url)
            if extracted:
                return extracted
        except Exception:
            pass
    return url


def _theme_edit_linked_url_html(url, display_text, accent, font_metrics, elide_width=360):
    """Rich-text anchor for theme edit dialog linked URL row."""
    url = (url or "").strip()
    display_text = display_text or url
    if not url:
        return escape(display_text)
    elided = font_metrics.elidedText(display_text, Qt.TextElideMode.ElideRight, elide_width)
    acc = escape(accent or "#4a90e2")
    return (
        f'<a href="{escape(url, quote=True)}" style="color:{acc}; text-decoration:none;">'
        f"{escape(elided)}</a>"
    )


class ThemeEditLinkedUrlLabel(QLabel):
    """Linked album URL row: left- or right-click on the text opens action menu."""

    _ELIDE_WIDTH = 360

    def __init__(self, popup: "ThemeEditPopup"):
        super().__init__(popup)
        self._popup = popup
        self.setSizePolicy(QSizePolicy.Policy.Maximum, QSizePolicy.Policy.Preferred)

    def _link_hit_rect(self) -> QRect:
        display = getattr(self._popup, "_linked_url_display", None) or ""
        if not display:
            return QRect()
        fm = self.fontMetrics()
        elided = fm.elidedText(display, Qt.TextElideMode.ElideRight, self._ELIDE_WIDTH)
        text_w = fm.horizontalAdvance(elided)
        text_h = fm.height()
        cr = self.contentsRect()
        x = cr.x()
        y = cr.y() + max(0, (cr.height() - text_h) // 2)
        return QRect(x, y, text_w, text_h)

    def _pos_on_link(self, pos) -> bool:
        return self._link_hit_rect().contains(pos)

    def mousePressEvent(self, event):
        pos = event.position().toPoint() if hasattr(event, "position") else event.pos()
        if self._pos_on_link(pos):
            if event.button() in (Qt.MouseButton.LeftButton, Qt.MouseButton.RightButton):
                self._popup._show_linked_url_context_menu(pos)
                event.accept()
                return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event):
        pos = event.position().toPoint() if hasattr(event, "position") else event.pos()
        self.setCursor(
            Qt.CursorShape.PointingHandCursor
            if self._pos_on_link(pos)
            else Qt.CursorShape.ArrowCursor
        )
        super().mouseMoveEvent(event)

    def leaveEvent(self, event):
        self.unsetCursor()
        super().leaveEvent(event)


def _theme_edit_swatch_button_qss(hex_val: str, accent_hex: str) -> str:
    """Swatch buttons set their own stylesheet; include focus ring so it is not lost vs. dialog QSS."""
    a = (accent_hex or "#4a90e2").strip()
    return (
        f"QPushButton {{ background-color: {hex_val}; border: 1px solid #555; border-radius: 3px; }}"
        f" QPushButton:focus {{ outline: none; border: 2px solid {a}; border-radius: 3px; }}"
        f" QPushButton:focus[keyboardFocus=\"true\"] {{ outline: none; border: 2px solid {a}; border-radius: 3px; }}"
    )


def _theme_edit_orig_linked_url(linked_url_attr, orig_folder, orig_stem, base_dir) -> str:
    """URL binding carried by this theme file (dialog field or saved-from-url comment)."""
    linked = (linked_url_attr or "").strip()
    if linked:
        return linked
    try:
        from modules.themes import get_saved_from_url_in_css
    except ImportError:
        return ""
    orig_path = base_dir / orig_folder / f"{orig_stem}.css"
    if orig_path.exists():
        return (get_saved_from_url_in_css(orig_path) or "").strip()
    return ""


def _theme_edit_save_confirm_text(
    display_name,
    new_display,
    orig_folder,
    new_folder,
    folder_changed,
    name_changed,
    linked_url,
):
    """Body + detail for edit-mode save confirm (Save changes / Save a copy)."""
    if folder_changed and name_changed:
        body = (
            f'Move "{display_name}" to {new_folder} as "{new_display}" '
            f"and save your changes?"
        )
    elif folder_changed:
        body = f'Move "{display_name}" to {new_folder} and save your changes?'
    elif name_changed:
        body = f'Rename and save as "{new_display}"?'
    else:
        body = f'Update "{display_name}" with your changes?'

    detail = None
    if linked_url and orig_folder == "Album" and new_folder != "Album":
        detail = (
            "This theme is linked to an album URL. Themes outside the Album folder "
            "are not used by Prefer Saved for that page; the link will be removed."
        )
    return body, detail


def _theme_edit_saved_from_url_for_write(linked_url, dest_folder) -> str | None:
    """Album folder keeps URL binding; other folders write without saved-from-url."""
    if (dest_folder or "") == "Album" and (linked_url or "").strip():
        return linked_url.strip()
    return None


_THEME_EDIT_COPY_EXCLUDED_FOLDERS = frozenset({"Album", "Deleted"})


def _theme_edit_copy_folder_choices(all_folders):
    return [f for f in (all_folders or []) if f not in _THEME_EDIT_COPY_EXCLUDED_FOLDERS]


def _theme_edit_folder_combo_choices(all_folders, current_folder, *, create_new=False):
    """Folder picker for edit/create. Album only when already editing a theme in Album."""
    choices = [f for f in (all_folders or []) if f != "Deleted"]
    if create_new or (current_folder or "") != "Album":
        choices = [f for f in choices if f != "Album"]
    return choices


def _theme_edit_default_copy_folder(form_folder, parent_window, copy_folders):
    if form_folder in copy_folders:
        return form_folder
    settings = getattr(parent_window, "settings", None) or {} if parent_window else {}
    preferred = (settings.get("custom_theme_folder") or "").strip()
    if preferred in copy_folders:
        return preferred
    if "Dark" in copy_folders:
        return "Dark"
    return copy_folders[0] if copy_folders else "Dark"


def show_theme_edit_save_copy_dialog(parent, default_name, default_folder, copy_folders):
    """Name + folder for Save a copy (Album excluded — URL themes use Save / Apply to Current URL)."""
    if not copy_folders:
        return False, "", ""
    try:
        from modules.utils import sanitize_filename
    except ImportError:
        return False, "", ""

    p = resolve_palette(parent=parent)
    dlg = QDialog(parent)
    dlg.setWindowTitle("Save a copy")
    dlg.setModal(True)
    dlg.setWindowFlags(dlg.windowFlags() | Qt.WindowType.WindowStaysOnTopHint)
    dlg.setStyleSheet(themed_logout_dialog_stylesheet(p, include_line_edit=True))
    dlg.setMinimumWidth(420)
    layout = QVBoxLayout(dlg)
    layout.setSpacing(12)
    layout.setContentsMargins(16, 16, 16, 16)

    intro = QLabel(
        "Save a separate copy of this palette. The Album folder is only for themes linked "
        "to a Bandcamp page (use Save or Apply to Current URL for those)."
    )
    intro.setWordWrap(True)
    intro.setFocusPolicy(Qt.FocusPolicy.NoFocus)
    layout.addWidget(intro)

    name_lab = QLabel("Theme name:")
    name_lab.setFocusPolicy(Qt.FocusPolicy.NoFocus)
    layout.addWidget(name_lab)
    name_edit = QLineEdit(default_name or "")
    layout.addWidget(name_edit)

    folder_lab = QLabel("Folder:")
    folder_lab.setFocusPolicy(Qt.FocusPolicy.NoFocus)
    layout.addWidget(folder_lab)
    folder_combo = ThemedMenuCombo()
    folder_combo.addItems(copy_folders)
    idx = folder_combo.findText(default_folder or "")
    folder_combo.setCurrentIndex(idx if idx >= 0 else 0)
    layout.addWidget(folder_combo)

    row = QHBoxLayout()
    row.addStretch()
    cancel_b = QPushButton("Cancel")
    save_b = QPushButton("Save copy")
    save_b.setDefault(True)
    save_b.setAutoDefault(True)
    cancel_b.clicked.connect(dlg.reject)

    def _accept():
        stem = sanitize_filename(
            (name_edit.text() or "").strip().replace(" | ", "_").replace(" ", "_")
        )
        if not stem:
            show_themed_small_ok_dialog(dlg, "Save a copy", "Enter a theme name.")
            return
        dlg.accept()

    save_b.clicked.connect(_accept)
    row.addWidget(cancel_b)
    row.addWidget(save_b)
    row.addStretch()
    layout.addLayout(row)
    wire_dialog_pushbutton_keyboard_focus(dlg)
    _install_logout_dialog_button_ring_filters(dlg, (cancel_b, save_b))
    name_edit.setFocus(Qt.FocusReason.ActiveWindowFocusReason)

    if dlg.exec() != QDialog.DialogCode.Accepted:
        return False, "", ""
    save_folder = folder_combo.currentText()
    save_stem = sanitize_filename(
        (name_edit.text() or "").strip().replace(" | ", "_").replace(" ", "_")
    )
    return bool(save_stem), save_folder, save_stem


class ThemeEditPopup(QDialog):
    """Single edit dialog: inline rename, folder dropdown, create folder, palette (used keys only), preview. Optional create_new=True for creating a new theme."""
    def __init__(self, parent, folder_name, stem, display_name, on_refresh, create_new=False):
        super().__init__(parent)
        self._create_mode = bool(create_new)
        self.setWindowTitle("Create theme" if create_new else "Edit theme")
        self._folder_name = folder_name
        self._stem = stem
        self._display_name = display_name
        self._on_refresh = on_refresh
        self._parent_window = getattr(parent, "parent_window", parent) if parent else None
        try:
            from modules.themes import load_custom_theme, get_color_scheme_dir, get_color_scheme_folders, get_saved_from_url_in_css, DARK_THEME, LIGHT_THEME
        except ImportError:
            self._palette = {}
            self._folder_combo = None
            self._name_edit = None
            self._color_widgets = {}
            self._linked_url = ""
            layout = QVBoxLayout(self)
            layout.addWidget(QLabel("Theme module not available."))
            return
        base_dir = get_color_scheme_dir()
        self._linked_url = ""
        if create_new:
            # Start from current app palette or dark theme
            p = None
            if self._parent_window and hasattr(self._parent_window, "get_palette"):
                p = self._parent_window.get_palette()
            self._palette = dict(p) if p else dict(DARK_THEME)
        else:
            path = base_dir / folder_name / f"{stem}.css"
            self._linked_url = (get_saved_from_url_in_css(path) or "").strip()
            custom = load_custom_theme(path)
            base = dict(LIGHT_THEME if folder_name == "Light" else DARK_THEME)
            for k, v in custom.items():
                base[k] = v
            if "accent_hover" not in custom and base.get("accent"):
                base["accent_hover"] = base["accent"]
            self._palette = base
        # Sync linked keys so 3-row editor and save use consistent values
        if self._palette.get("accent"):
            self._palette["accent_hover"] = self._palette["accent"]
        if self._palette.get("text_primary"):
            self._palette["icon_default"] = self._palette["text_primary"]
        self.setMinimumSize(480, 340)
        layout = QVBoxLayout(self)
        layout.setSpacing(0)  # We use explicit addSpacing for even gaps
        layout.setContentsMargins(20, 12, 20, 12)
        _gap = 8  # Uniform vertical gap between all sections

        # Name
        name_row = QHBoxLayout()
        name_lab = QLabel("Name:")
        name_lab.setMinimumWidth(52)
        name_row.addWidget(name_lab)
        self._name_edit = QLineEdit()
        self._name_edit.setText(display_name)
        self._name_edit.setPlaceholderText("Theme name")
        self._name_edit.setMinimumWidth(200)
        self._name_edit.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        name_row.addWidget(self._name_edit)
        layout.addLayout(name_row)
        layout.addSpacing(_gap)

        # Folder
        folder_row = QHBoxLayout()
        folder_lab = QLabel("Folder:")
        folder_lab.setMinimumWidth(52)
        folder_row.addWidget(folder_lab)
        self._folder_combo = ThemedMenuCombo()
        folders = _theme_edit_folder_combo_choices(
            get_color_scheme_folders(), folder_name, create_new=self._create_mode
        )
        self._folder_combo.addItems(folders)
        idx = folders.index(folder_name) if folder_name in folders else 0
        self._folder_combo.setCurrentIndex(idx)
        self._folder_combo.setMinimumWidth(180)
        self._folder_combo.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        if "Album" not in folders:
            self._folder_combo.setToolTip(
                "Palette folders only. To save a theme linked to the current Bandcamp page, "
                "use Apply to Current URL or Save on the Settings Themes page."
            )
        folder_row.addWidget(self._folder_combo, 1)  # stretch so combo fills space between label and button
        create_folder_btn = QPushButton("Create new folder…")
        create_folder_btn.setToolTip("Create a new folder and add it to the list")
        create_folder_btn.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        create_folder_btn.clicked.connect(self._do_create_folder)
        folder_row.addWidget(create_folder_btn)
        layout.addLayout(folder_row)
        layout.addSpacing(_gap)

        if self._linked_url:
            url_row = QHBoxLayout()
            url_lab = QLabel("Linked URL:")
            url_fm = url_lab.fontMetrics()
            # ~1.5 space gap: tighter than the old 10px row spacing, looser than a single space.
            url_row.setSpacing(url_fm.horizontalAdvance(" ") + 4)
            url_lab.setFixedWidth(url_fm.horizontalAdvance("Linked URL:"))
            url_row.addWidget(url_lab)
            self._linked_url_display = _format_theme_linked_url_display(
                self._linked_url, self._parent_window
            )
            self._linked_url_label = ThemeEditLinkedUrlLabel(self)
            self._linked_url_label.setObjectName("themeEditLinkedUrl")
            self._linked_url_label.setTextFormat(Qt.TextFormat.RichText)
            self._linked_url_label.setTextInteractionFlags(Qt.TextInteractionFlag.NoTextInteraction)
            self._linked_url_label.setToolTip(self._linked_url)
            self._linked_url_label.setContextMenuPolicy(Qt.ContextMenuPolicy.DefaultContextMenu)
            url_row.addWidget(self._linked_url_label)
            url_row.addStretch(1)
            layout.addLayout(url_row)
            layout.addSpacing(_gap)
        else:
            self._linked_url_display = ""
            self._linked_url_label = None

        # Preview (state persisted in settings)
        self._preview_check = QCheckBox("Live Preview (apply colors while editing - Settings Dialog excluded for speed)")
        _default_preview = False
        if self._parent_window and getattr(self._parent_window, "settings", None):
            _default_preview = bool(self._parent_window.settings.get("theme_edit_preview", True))
        self._preview_check.setChecked(_default_preview)
        self._preview_check.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self._preview_check.toggled.connect(self._on_preview_toggled)
        layout.addWidget(self._preview_check)
        layout.addSpacing(_gap)

        # Palette (used keys only)
        
        scroll = QScrollArea()
        scroll.setObjectName("themeEditScrollArea")
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        scroll.setMaximumHeight(120)  # Tight fit for 3 color rows
        scroll_content = QWidget()
        scroll_content.setObjectName("themeEditScrollContent")
        form = QGridLayout(scroll_content)
        form.setVerticalSpacing(4)
        self._color_widgets = {}
        for i, key in enumerate(THEME_EDIT_PALETTE_KEYS):
            lab = QLabel(_palette_key_label(key))
            lab.setMinimumWidth(120)
            form.addWidget(lab, i, 0)
            btn = QPushButton()
            btn.setFixedSize(36, 24)
            btn.setToolTip(key)
            btn.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
            hex_val = self._palette.get(key, "#2b2b2b")
            pv0 = self._get_edit_dialog_palette_vars()
            btn.setStyleSheet(_theme_edit_swatch_button_qss(hex_val, pv0.get("accent", "#4a90e2")))
            btn.setProperty("_palette_key", key)
            btn.clicked.connect(self._pick_color)
            form.addWidget(btn, i, 1)
            self._color_widgets[key] = btn
        scroll.setWidget(scroll_content)
        layout.addWidget(scroll)
        layout.addSpacing(_gap)

        # Buttons (centered as a group)
        btn_row = QHBoxLayout()
        btn_row.addStretch(1)
        save_btn = QPushButton("Save")
        save_btn.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        save_btn.clicked.connect(self._save)
        btn_row.addWidget(save_btn)
        self._apply_to_url_btn = QPushButton("Apply to Current URL")
        self._apply_to_url_btn.setToolTip("Save this theme's palette as the Album theme for the current page URL (overwrites existing or creates new).")
        self._apply_to_url_btn.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self._apply_to_url_btn.clicked.connect(self._apply_to_current_url)
        btn_row.addWidget(self._apply_to_url_btn)
        close_btn = QPushButton("Close")
        close_btn.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        close_btn.clicked.connect(self._close_dialog)
        btn_row.addWidget(close_btn)
        btn_row.addStretch(1)
        layout.addLayout(btn_row)

        # Restore applied theme when the dialog closes (single path — avoid duplicate work from closeEvent/reject).
        self.finished.connect(self._on_theme_edit_finished_cleanup)
        self.finished.connect(self._clear_preview)
        # Debounce preview apply when editing (e.g. color drag) so we apply once after user pauses
        self._preview_apply_timer = QTimer(self)
        self._preview_apply_timer.setSingleShot(True)
        self._preview_apply_timer.timeout.connect(self._do_apply_preview)

        self._apply_dialog_style()

    def _on_theme_edit_finished_cleanup(self, _result=None):
        """Unregister from player so coalesced preview timer cannot call a destroyed popup."""
        self._stop_theme_edit_preview_timer()
        pw = self._parent_window
        if pw and getattr(pw, "_theme_edit_popup", None) is self:
            pw._theme_edit_popup = None

    def _stop_theme_edit_preview_timer(self):
        pw = self._parent_window
        if not pw:
            return
        t = getattr(pw, "_theme_edit_live_preview_timer", None)
        if t is not None:
            try:
                t.stop()
            except Exception:
                pass

    def showEvent(self, event):
        super().showEvent(event)
        if self._parent_window:
            self._parent_window._theme_edit_popup = self
        self._apply_dialog_style()
        # If preview preference on, apply it so the app shows the theme being edited (immediate when opening)
        if self._preview_check.isChecked() and self._parent_window:
            self._do_apply_preview()
        # Enable "Apply to Current URL" only when a URL is loaded
        if getattr(self, "_apply_to_url_btn", None) is not None:
            url = ""
            if getattr(self._parent_window, "web_view", None) and self._parent_window.web_view.url():
                url = self._parent_window.web_view.url().toString().strip()
            self._apply_to_url_btn.setEnabled(bool(url))

    def refresh_chrome_for_player_theme_change(self):
        """Re-style dialog when player URL / album palette changes while editor is open."""
        try:
            if (
                getattr(self, "_preview_check", None)
                and self._preview_check.isChecked()
                and self._parent_window
            ):
                self._do_apply_preview()
            self._apply_dialog_style()
            self._refresh_linked_url_label()
        except Exception:
            pass

    def _refresh_linked_url_label(self, palette_vars=None):
        label = getattr(self, "_linked_url_label", None)
        url = (getattr(self, "_linked_url", None) or "").strip()
        if label is None or not url:
            return
        if palette_vars is None:
            palette_vars = self._get_edit_dialog_palette_vars()
        accent = palette_vars.get("accent", "#4a90e2")
        display = getattr(self, "_linked_url_display", None) or _format_theme_linked_url_display(
            url, self._parent_window
        )
        label.setText(
            _theme_edit_linked_url_html(url, display, accent, label.fontMetrics())
        )
        label.setToolTip(url)
        label.adjustSize()

    def _show_linked_url_context_menu(self, pos):
        url = (getattr(self, "_linked_url", None) or "").strip()
        label = getattr(self, "_linked_url_label", None)
        if not url or label is None:
            return
        pv = self._get_edit_dialog_palette_vars()
        icon_color = pv.get("text_primary", "#e0e0e0")
        menu = QMenu(self)
        try:
            from modules.themes import menu_stylesheet
            menu.setStyleSheet(menu_stylesheet(pv))
        except Exception:
            pass
        copy_act = QAction("Copy URL", self)
        icon = get_icon("copy", color=icon_color)
        if icon:
            copy_act.setIcon(icon)

        def _copy_url():
            QApplication.clipboard().setText(url)
            QToolTip.showText(label.mapToGlobal(pos), "URL copied", label, QRect(), 1500)

        copy_act.triggered.connect(_copy_url)
        menu.addAction(copy_act)

        open_act = QAction("Open in Browser", self)
        icon = get_icon("external-link-alt", color=icon_color)
        if icon:
            open_act.setIcon(icon)
        open_act.triggered.connect(lambda: QDesktopServices.openUrl(QUrl(url)))
        menu.addAction(open_act)

        play_act = QAction("Play in Player", self)
        icon = get_icon("play", color=icon_color)
        if icon:
            play_act.setIcon(icon)
        pw = self._parent_window

        def _play_in_player():
            if not pw or not hasattr(pw, "load_url"):
                return
            pw.load_url(url, is_user_initiated=True)
            settings = getattr(pw, "settings", None) or {}
            if settings.get("theme") == "album" and hasattr(pw, "schedule_sample_album_colors"):
                pw.schedule_sample_album_colors(500)

        play_act.triggered.connect(_play_in_player)
        play_act.setEnabled(bool(pw and hasattr(pw, "load_url")))
        menu.addAction(play_act)
        menu.exec(label.mapToGlobal(pos))

    def _get_edit_dialog_palette_vars(self):
        """Compute palette-derived style vars once for Edit dialog and color picker (avoids duplicate work during preview)."""
        p = None
        if self._parent_window:
            try:
                from modules.themes import get_palette_for_settings_dialog
                p = get_palette_for_settings_dialog(self._parent_window)
            except Exception:
                pass
            if not p and hasattr(self._parent_window, "get_palette"):
                p = self._parent_window.get_palette()
        bg_main = p.get("bg_main", "#2b2b2b") if p else "#2b2b2b"
        text_primary = p.get("text_primary", "#e0e0e0") if p else "#e0e0e0"
        text_disabled = p.get("text_disabled", "#666666") if p else "#666666"
        accent = p.get("accent", "#4a90e2") if p else "#4a90e2"
        border = p.get("border", "#4a4a4a") if p else "#4a4a4a"
        is_light = _hex_luminance(bg_main) > 0.5
        if is_light:
            bg_btn = "#e8e8e8"
            bg_btn_hover = "#d0d0d0"
            bg_btn_pressed = "#c0c0c0"
        else:
            bg_btn = _lighten_hex(bg_main, 0.12)
            bg_btn_hover = _lighten_hex(bg_main, 0.18)
            bg_btn_pressed = _lighten_hex(bg_main, 0.06)
        return {
            "bg_main": bg_main,
            "text_primary": text_primary,
            "text_disabled": text_disabled,
            "accent": accent,
            "border": border,
            "bg_btn": bg_btn,
            "bg_btn_hover": bg_btn_hover,
            "bg_btn_pressed": bg_btn_pressed,
        }

    def _apply_dialog_style(self, palette_vars=None):
        if palette_vars is None:
            palette_vars = self._get_edit_dialog_palette_vars()
        bg_main = palette_vars["bg_main"]
        text_primary = palette_vars["text_primary"]
        text_disabled = palette_vars["text_disabled"]
        accent = palette_vars["accent"]
        border = palette_vars["border"]
        bg_btn = palette_vars["bg_btn"]
        bg_btn_hover = palette_vars["bg_btn_hover"]
        bg_btn_pressed = palette_vars["bg_btn_pressed"]
        _kb_ring = global_keyboard_focus_ring_qss(accent)
        self.setStyleSheet(f"""
            QDialog {{ background-color: {bg_main}; color: {text_primary}; }}
            QLabel {{ color: {text_primary}; }}
            QLabel#themeEditColorsLabel {{ color: {text_primary}; font-weight: bold; margin: 0; padding: 0; }}
            QCheckBox {{ color: {text_primary}; margin: 0; padding: 0; }}
            QCheckBox:focus {{ outline: none; }}
            QScrollArea#themeEditScrollArea {{ background-color: {bg_main}; border: none; margin: 0; }}
            QScrollArea#themeEditScrollArea::viewport {{ background-color: {bg_main}; }}
            QScrollArea#themeEditScrollArea QWidget#themeEditScrollContent {{ background-color: {bg_main}; border-radius: 4px; }}
            QLineEdit {{
                background-color: {bg_btn};
                color: {text_primary};
                border: 1px solid {border};
                border-radius: 4px;
                padding: 4px;
            }}
            QLineEdit:focus {{ outline: none; border: 2px solid {accent}; }}
            QWidget#themedMenuCombo QPushButton#themedMenuComboTrigger {{
                background-color: {bg_btn};
                color: {text_primary};
                border: 1px solid {border};
                border-radius: 4px;
                padding: 4px 8px;
                min-height: 20px;
                text-align: left;
            }}
            QWidget#themedMenuCombo QPushButton#themedMenuComboTrigger:focus {{ outline: none; border: 2px solid {accent}; }}
            QWidget#themedMenuCombo QPushButton#themedMenuComboTrigger:hover {{ background-color: {bg_btn_hover}; }}
            QPushButton {{
                background-color: {bg_btn};
                color: {text_primary};
                border: 1px solid {border};
                border-radius: 4px;
                padding: 6px 12px;
            }}
            QPushButton:focus {{ outline: none; }}
            QPushButton:hover {{ background-color: {bg_btn_hover}; }}
            QPushButton:pressed {{ background-color: {bg_btn_pressed}; }}
            QPushButton:disabled {{ color: {text_disabled}; }}
            QScrollArea {{ background-color: transparent; border: none; }}
            {_kb_ring}
        """)
        apply_themed_menu_combo_palettes(self, {
            "bg_main": bg_main,
            "text_primary": text_primary,
            "text_disabled": text_disabled,
            "accent": accent,
            "accent_hover": palette_vars.get("accent_hover", accent),
        })
        for _k, _btn in (self._color_widgets or {}).items():
            try:
                _btn.setStyleSheet(
                    _theme_edit_swatch_button_qss(self._palette.get(_k, "#2b2b2b"), accent)
                )
            except Exception:
                pass
        self._refresh_linked_url_label(palette_vars)

    def _apply_color_dialog_style(self, color_dlg, palette_vars=None):
        """Apply theme palette to an open QColorDialog so it matches the Edit theme dialog."""
        if palette_vars is None:
            palette_vars = self._get_edit_dialog_palette_vars()
        bg_main = palette_vars["bg_main"]
        text_primary = palette_vars["text_primary"]
        text_disabled = palette_vars["text_disabled"]
        accent = palette_vars["accent"]
        border = palette_vars["border"]
        bg_btn = palette_vars["bg_btn"]
        bg_btn_hover = palette_vars["bg_btn_hover"]
        bg_btn_pressed = palette_vars["bg_btn_pressed"]
        _kb_ring_cd = global_keyboard_focus_ring_qss(accent)
        color_dlg.setStyleSheet(f"""
            QColorDialog {{ background-color: {bg_main}; color: {text_primary}; }}
            QLabel {{ color: {text_primary}; }}
            QLineEdit {{ background-color: {bg_btn}; color: {text_primary}; border: 1px solid {border}; border-radius: 4px; padding: 4px; }}
            QLineEdit:focus {{ outline: none; border: 2px solid {accent}; }}
            QPushButton {{ background-color: {bg_btn}; color: {text_primary}; border: 1px solid {border}; border-radius: 4px; padding: 6px 12px; }}
            QPushButton:focus {{ outline: none; }}
            QPushButton:hover {{ background-color: {bg_btn_hover}; }}
            QPushButton:pressed {{ background-color: {bg_btn_pressed}; }}
            QPushButton:disabled {{ color: {text_disabled}; }}
            {_kb_ring_cd}
        """)

    def _sync_linked_palette_key(self, key, hex_val):
        """When editing text_primary or accent, sync the linked key (icon_default, accent_hover)."""
        if key == "text_primary":
            self._palette["icon_default"] = hex_val
        elif key == "accent":
            self._palette["accent_hover"] = hex_val

    def _customize_color_dialog(self, color_dlg):
        """Change 'Pick Screen Color' to 'Color Picker' and add an icon-only picker button next to the HTML hex field."""
        try:
            # Find the screen color / eyedropper button (Qt may use "Pick Screen Color" or similar)
            eyedropper_btn = None
            for b in color_dlg.findChildren(QPushButton):
                t = b.text().strip()
                if ("pick" in t.lower() and "screen" in t.lower()) or "screen color" in t.lower() or t == "Pick Screen Color":
                    b.setText("Color Picker")
                    eyedropper_btn = b
                    break
            # Find the HTML hex line edit and the layout that contains it
            hex_edit = None
            container_layout = None
            for lab in color_dlg.findChildren(QLabel):
                if "HTML" not in lab.text():
                    continue
                parent = lab.parentWidget()
                if not parent or not parent.layout():
                    continue
                lay = parent.layout()
                if isinstance(lay, QFormLayout):
                    try:
                        field_role = QFormLayout.ItemRole.FieldRole
                    except AttributeError:
                        field_role = 1
                    for r in range(lay.rowCount()):
                        item = lay.itemAt(r, field_role)
                        if item and item.widget() and isinstance(item.widget(), QLineEdit):
                            hex_edit = item.widget()
                            container_layout = lay
                            break
                else:
                    for i in range(lay.count()):
                        item = lay.itemAt(i)
                        if item and item.widget() and isinstance(item.widget(), QLineEdit):
                            hex_edit = item.widget()
                            container_layout = lay
                            break
                if hex_edit is not None:
                    break
            if eyedropper_btn is None or container_layout is None or hex_edit is None:
                return
            # Add icon-only button that triggers the same action as "Color Picker"
            icon_btn = QPushButton(color_dlg)
            icon_btn.setToolTip("Color Picker")
            icon_btn.setFixedSize(28, 28)
            icon_btn.setCursor(Qt.CursorShape.PointingHandCursor)
            try:
                eye_icon = get_icon("fa5s.eye-dropper", color="#e0e0e0")
                if not eye_icon:
                    eye_icon = get_icon("fa.eye-dropper", color="#e0e0e0")
                if eye_icon:
                    icon_btn.setIcon(eye_icon)
            except Exception:
                pass
            icon_btn.clicked.connect(eyedropper_btn.click)

            if isinstance(container_layout, QGridLayout):
                idx = container_layout.indexOf(hex_edit)
                if idx >= 0:
                    row, col, _, _ = container_layout.getItemPosition(idx)
                    container_layout.addWidget(icon_btn, row, col + 1)
            elif isinstance(container_layout, QFormLayout):
                # Put hex edit and icon button in one row: wrap in a horizontal layout
                row_idx = -1
                try:
                    field_role = QFormLayout.ItemRole.FieldRole
                except AttributeError:
                    field_role = 1  # FieldRole value in Qt
                for r in range(container_layout.rowCount()):
                    item = container_layout.itemAt(r, field_role)
                    if item and item.widget() == hex_edit:
                        row_idx = r
                        break
                if row_idx >= 0:
                    label_w = container_layout.labelForField(hex_edit)
                    container_layout.removeRow(row_idx)
                    wrapper = QWidget(color_dlg)
                    hbox = QHBoxLayout(wrapper)
                    hbox.setContentsMargins(0, 0, 0, 0)
                    hbox.setSpacing(4)
                    hbox.addWidget(hex_edit)
                    hbox.addWidget(icon_btn)
                    container_layout.insertRow(row_idx, label_w, wrapper)
            else:
                idx = container_layout.indexOf(hex_edit)
                if idx >= 0:
                    container_layout.insertWidget(idx + 1, icon_btn)
        except Exception:
            pass

    def _pick_color(self):
        btn = self.sender()
        if not btn or not isinstance(btn, QPushButton):
            return
        key = btn.property("_palette_key")
        if not key:
            return
        current = self._palette.get(key, "#2b2b2b")
        prev_hex = current
        color_dlg = QColorDialog(QColor(current), self)
        color_dlg.setOption(QColorDialog.ColorDialogOption.DontUseNativeDialog)
        color_dlg.setWindowModality(Qt.WindowModality.NonModal)
        self._current_color_dlg = color_dlg
        self._apply_color_dialog_style(color_dlg)
        # Customize dialog after it's built: "Pick Screen Color" -> "Color Picker", icon button next to HTML field
        QTimer.singleShot(0, lambda: self._customize_color_dialog(color_dlg))

        def on_color_changed(color):
            if not color.isValid():
                return
            hex_val = color.name()
            self._palette[key] = hex_val
            self._sync_linked_palette_key(key, hex_val)
            _acc = self._get_edit_dialog_palette_vars().get("accent", "#4a90e2")
            btn.setStyleSheet(_theme_edit_swatch_button_qss(hex_val, _acc))
            if self._preview_check.isChecked() and self._parent_window:
                # Coalesce on the main window so rapid slider/drag updates merge; do not restyle QColorDialog each tick
                self._parent_window._schedule_coalesced_single_shot(
                    "_theme_edit_live_preview_timer",
                    180,
                    self._parent_window._flush_theme_edit_preview,
                )
        color_dlg.currentColorChanged.connect(on_color_changed)

        def on_color_selected(color):
            if not color.isValid():
                return
            hex_val = color.name()
            self._palette[key] = hex_val
            self._sync_linked_palette_key(key, hex_val)
            _acc = self._get_edit_dialog_palette_vars().get("accent", "#4a90e2")
            btn.setStyleSheet(_theme_edit_swatch_button_qss(hex_val, _acc))
            if self._preview_check.isChecked() and self._parent_window:
                self._do_apply_preview()

        def on_finished(result):
            self._current_color_dlg = None
            self._stop_theme_edit_preview_timer()
            if result != QDialog.DialogCode.Accepted:
                self._palette[key] = prev_hex
                self._sync_linked_palette_key(key, prev_hex)
                _acc = self._get_edit_dialog_palette_vars().get("accent", "#4a90e2")
                btn.setStyleSheet(_theme_edit_swatch_button_qss(prev_hex, _acc))
                if self._preview_check.isChecked() and self._parent_window:
                    self._do_apply_preview()

        color_dlg.colorSelected.connect(on_color_selected)
        color_dlg.finished.connect(on_finished)
        color_dlg.show()

    def _on_preview_toggled(self, checked):
        if self._parent_window and getattr(self._parent_window, "settings", None) is not None:
            self._parent_window.settings["theme_edit_preview"] = checked
            if hasattr(self._parent_window, "save_settings"):
                self._parent_window.save_settings()
        if not self._parent_window:
            return
        if checked:
            self._do_apply_preview()  # Immediate when toggling preview on
        else:
            self._clear_preview()

    def _apply_preview(self):
        """Schedule a single preview apply in 120ms (debounce when editing so we apply once after user pauses)."""
        if not self._parent_window:
            return
        t = getattr(self, "_preview_apply_timer", None)
        if t is not None:
            t.stop()
            t.start(120)

    def _do_apply_preview(self):
        """Apply current palette to the player only (scope: main / nano / image viewer). Settings and this dialog stay on the real theme."""
        if not self._parent_window:
            return
        if hasattr(self._parent_window, "_apply_theme_edit_player_preview"):
            self._parent_window._apply_theme_edit_player_preview(dict(self._palette))
            return
        self._parent_window._preview_palette = dict(self._palette)
        if hasattr(self._parent_window, "_apply_theme_styles"):
            self._parent_window._apply_theme_styles()

    def _clear_preview(self):
        if not self._parent_window:
            return
        self._stop_theme_edit_preview_timer()
        t = getattr(self, "_preview_apply_timer", None)
        if t is not None and t.isActive():
            t.stop()
        had_preview = getattr(self._parent_window, "_preview_palette", None) is not None
        # Only restore when we actually had preview active (avoid unnecessary work when preview was off)
        if had_preview:
            pw = self._parent_window
            # Lightweight scoped restore to committed theme (same path as preview-on), not full apply_theme.
            if hasattr(pw, "_apply_theme_edit_player_preview"):
                pw._apply_theme_edit_player_preview(None)
            else:
                pw._preview_palette = None
                if hasattr(pw, "_apply_theme_styles"):
                    pw._apply_theme_styles()
            palette_vars = self._get_edit_dialog_palette_vars()
            self._apply_dialog_style(palette_vars)
            if getattr(self, "_current_color_dlg", None) is not None and self._current_color_dlg.isVisible():
                self._apply_color_dialog_style(self._current_color_dlg, palette_vars)

    def _do_create_folder(self):
        try:
            from modules.themes import ensure_color_scheme_folder, get_color_scheme_folders
            from modules.utils import sanitize_filename
        except ImportError:
            show_themed_small_ok_dialog(self, "Create folder", "Theme module not available.")
            return
        ok, new_name = show_themed_line_input_dialog(self, "Create folder", "New folder name:", "")
        if not ok or not new_name or not new_name.strip():
            return
        raw = new_name.strip()
        folder_name = sanitize_filename(raw.replace(" ", "_").replace("-", "_")) or raw
        if not folder_name:
            show_themed_small_ok_dialog(self, "Create folder", "Invalid folder name.")
            return
        if folder_name in get_color_scheme_folders():
            show_themed_small_ok_dialog(
                self, "Create folder", f"Folder \"{folder_name}\" already exists."
            )
            return
        if not ensure_color_scheme_folder(folder_name):
            show_themed_small_ok_dialog(self, "Create folder", "Could not create folder.")
            return
        self._folder_combo.addItem(folder_name)
        self._folder_combo.setCurrentText(folder_name)
        self._on_refresh()

    @staticmethod
    def _theme_edit_urls_match(url_a: str, url_b: str) -> bool:
        try:
            from modules.themes import _normalize_url_for_album_match

            return _normalize_url_for_album_match(url_a) == _normalize_url_for_album_match(url_b)
        except Exception:
            a = (url_a or "").strip().rstrip("/")
            b = (url_b or "").strip().rstrip("/")
            return bool(a and b and a == b)

    def _sync_saved_album_theme_to_player_after_save(self, linked_url: str) -> None:
        """After Save on a URL-bound Album .css: commit palette to cache/player when that URL is loaded."""
        url = (linked_url or "").strip()
        pw = self._parent_window
        if not url or not pw:
            return
        wv = getattr(pw, "web_view", None)
        cur = ""
        if wv and wv.url():
            cur = wv.url().toString().strip()
        if not cur or not self._theme_edit_urls_match(url, cur):
            return
        should_apply = False
        if hasattr(pw, "_sync_album_saved_palette_for_url"):
            should_apply = pw._sync_album_saved_palette_for_url(url, dict(self._palette))
        elif getattr(pw, "settings", None) and pw.settings.get("theme") == "album":
            if hasattr(pw, "_try_set_album_colors_from_saved"):
                pw._try_set_album_colors_from_saved(url)
            should_apply = True
        if should_apply:
            if hasattr(pw, "_apply_album_colors_result_if_current"):
                pw._apply_album_colors_result_if_current(skip_debounce=True)
            elif hasattr(pw, "apply_theme"):
                pw.apply_theme()
        tw = pw._settings_theme_picker_widget() if hasattr(pw, "_settings_theme_picker_widget") else None
        if tw is not None:
            try:
                from modules.themes import find_album_stem_by_url

                if hasattr(tw, "_sync_album_saved_row_state_from_url"):
                    tw._sync_album_saved_row_state_from_url(force=True)
                elif hasattr(tw, "_update_album_saved_row_state"):
                    stem, _ = find_album_stem_by_url(url)
                    tw._update_album_saved_row_state(stem or "")
                if should_apply and hasattr(tw, "refresh_pending_album_preview_after_player_album_colors_changed"):
                    tw.refresh_pending_album_preview_after_player_album_colors_changed()
            except Exception:
                pass

    def _apply_to_current_url(self):
        """Save the current dialog palette as the Album theme for the current page URL. Overwrites existing or creates new. Optionally apply immediately if Album theme is selected."""
        if not self._parent_window:
            return
        url = ""
        if getattr(self._parent_window, "web_view", None) and self._parent_window.web_view.url():
            url = self._parent_window.web_view.url().toString().strip()
        if not url:
            show_themed_small_ok_dialog(self, "Apply to Current URL", "No URL is loaded.")
            return
        try:
            from modules.themes import (
                write_theme_css,
                get_color_scheme_dir,
                find_album_stem_by_url,
                get_saved_from_url_in_css,
            )
            from modules.utils import sanitize_filename
        except ImportError:
            show_themed_small_ok_dialog(self, "Apply to Current URL", "Theme module not available.")
            return

        def _norm(u):
            if not u:
                return ""
            u = u.strip()
            if u.startswith("http://"):
                u = "https://" + u[7:]
            return (u.split("#")[0].rstrip("/") or u)

        url_norm = _norm(url)
        existing_stem, existing_path = find_album_stem_by_url(url)

        if existing_stem:
            # Overwrite: show theme display name in prompt
            display = existing_stem[7:].replace("_", " ") if existing_stem.startswith("Scheme_") else existing_stem.replace("_", " ")
            if not show_themed_yes_no_dialog(
                self,
                "Apply to Current URL",
                f"This will overwrite the saved theme for this album. Overwrite '{display}'?",
                default_no=True,
            ):
                return
            if not write_theme_css("Album", existing_stem, self._palette, saved_from_url=url):
                show_themed_small_ok_dialog(self, "Apply to Current URL", "Could not write theme file.")
                return
            show_themed_small_ok_dialog(
                self, "Apply to Current URL", f"Replaced \"{existing_stem}.css\" for this album."
            )
        else:
            # Create new: default name "Album | Artist" from current URL
            default_name = "Album_theme"
            if getattr(self._parent_window, "extract_artist_album_from_url", None):
                extracted = self._parent_window.extract_artist_album_from_url(url)
                if extracted and " - " in extracted:
                    artist, album = extracted.split(" - ", 1)
                    default_name = f"{album.strip()} | {artist.strip()}"
                elif extracted:
                    default_name = extracted.strip()
            stem_base = sanitize_filename(default_name.replace(" | ", "_").replace(" ", "_")) or "Album_theme"
            album_dir = get_color_scheme_dir() / "Album"
            stem = stem_base
            n = 2
            while (album_dir / f"{stem}.css").exists():
                stored = get_saved_from_url_in_css(album_dir / f"{stem}.css")
                if stored and _norm(stored) == url_norm:
                    break
                stem = f"{stem_base}_{n}"
                n += 1
            if not write_theme_css("Album", stem, self._palette, saved_from_url=url):
                show_themed_small_ok_dialog(self, "Apply to Current URL", "Could not write theme file.")
                return
            show_themed_small_ok_dialog(
                self, "Apply to Current URL", f"Saved as \"{stem}.css\" in Themes/Album for this album."
            )

        self._on_refresh()
        pw = self._parent_window
        if not pw:
            return
        should_apply = False
        if hasattr(pw, "_sync_album_saved_palette_for_url"):
            should_apply = pw._sync_album_saved_palette_for_url(url, dict(self._palette))
        else:
            settings = getattr(pw, "settings", None) or {}
            if settings.get("theme") == "album" and settings.get("album_theme_prefer_saved"):
                if hasattr(pw, "_try_set_album_colors_from_saved"):
                    pw._try_set_album_colors_from_saved(url)
                should_apply = True
        if should_apply:
            if getattr(pw, "_theme_edit_popup", None) is self and hasattr(pw, "_apply_theme_edit_player_preview"):
                pw._apply_theme_edit_player_preview(dict(self._palette))
            elif hasattr(pw, "_apply_album_colors_result_if_current"):
                pw._apply_album_colors_result_if_current(skip_debounce=True)
            elif hasattr(pw, "apply_theme"):
                pw.apply_theme()
        tw = pw._settings_theme_picker_widget() if hasattr(pw, "_settings_theme_picker_widget") else None
        if tw is not None:
            try:
                if hasattr(tw, "_sync_album_saved_row_state_from_url"):
                    tw._sync_album_saved_row_state_from_url(force=True)
                elif hasattr(tw, "_update_album_saved_row_state"):
                    stem, _ = find_album_stem_by_url(url)
                    tw._update_album_saved_row_state(stem or "")
                if should_apply and hasattr(tw, "refresh_pending_album_preview_after_player_album_colors_changed"):
                    tw.refresh_pending_album_preview_after_player_album_colors_changed()
            except Exception:
                pass

    def _save(self):
        try:
            from modules.themes import rename_theme, move_theme_to_folder, write_theme_css, get_color_scheme_dir, get_color_scheme_folders, get_saved_from_url_in_css
            from modules.utils import sanitize_filename
        except ImportError:
            show_themed_small_ok_dialog(self, "Save Theme", "Theme module not available.")
            return
        orig_folder = self._folder_name
        orig_stem = self._stem
        new_display = (self._name_edit.text() or "").strip() if self._name_edit else self._display_name
        new_stem = sanitize_filename(new_display.replace(" | ", "_").replace(" ", "_")) or self._stem
        new_folder = self._folder_combo.currentText() if self._folder_combo else self._folder_name
        folder_changed = new_folder != orig_folder
        name_changed = new_stem != orig_stem
        base = get_color_scheme_dir()
        target_path = base / new_folder / f"{new_stem}.css"
        target_is_same_file = (not self._create_mode) and (new_folder == orig_folder and new_stem == orig_stem)
        linked_url = ""
        if not self._create_mode:
            linked_url = _theme_edit_orig_linked_url(
                getattr(self, "_linked_url", None), orig_folder, orig_stem, base
            )

        if new_folder == "Album" and (self._create_mode or orig_folder != "Album"):
            show_themed_small_ok_dialog(
                self,
                "Save Theme",
                "The Album folder is for themes linked to a Bandcamp page. "
                "Use Apply to Current URL to register a palette for the current page.",
            )
            return

        # When editing: apply changes to this theme (move/rename if needed) or save a separate copy.
        if not self._create_mode:
            body, detail = _theme_edit_save_confirm_text(
                self._display_name,
                new_display,
                orig_folder,
                new_folder,
                folder_changed,
                name_changed,
                linked_url,
            )
            idx = show_themed_multi_button_dialog(
                self,
                "Save Theme",
                body,
                detail=detail,
                button_labels=("Save changes", "Save a copy", "Cancel"),
                default_index=0,
                reject_equals_index=2,
            )
            if idx == 2:
                return
            if idx == 1:
                copy_folders = _theme_edit_copy_folder_choices(get_color_scheme_folders())
                if not copy_folders:
                    show_themed_small_ok_dialog(
                        self,
                        "Save a copy",
                        "No palette folders are available for copies.",
                    )
                    return
                default_copy_name = (
                    new_display
                    if name_changed
                    else f"{self._display_name} copy"
                )
                default_copy_folder = _theme_edit_default_copy_folder(
                    new_folder, self._parent_window, copy_folders
                )
                ok, save_folder, save_stem = show_theme_edit_save_copy_dialog(
                    self,
                    default_copy_name,
                    default_copy_folder,
                    copy_folders,
                )
                if not ok:
                    return
                if not self._write_theme_save_copy(save_folder, save_stem, base):
                    return
                self._prepare_theme_save_finished_refresh()
                self._clear_preview()
                self.accept()
                return
            # Save changes: fall through to move/rename + write (clear destination if needed)
            if target_path.exists() and not target_is_same_file:
                target_path.unlink(missing_ok=True)

        # When creating: only prompt if target already exists
        elif target_path.exists():
            idx = show_themed_multi_button_dialog(
                self,
                "Save Theme",
                f"A theme named \"{new_stem}\" already exists in {new_folder}.",
                detail="Overwrite the existing theme, save under a different name, or cancel.",
                button_labels=("Overwrite", "Save as new", "Cancel"),
                default_index=1,
                reject_equals_index=2,
            )
            if idx == 2:
                return
            if idx == 1:
                ok, new_name = show_themed_line_input_dialog(self, "Save Theme", "New theme name:", "")
                if not ok or not new_name or not new_name.strip():
                    return
                new_stem = sanitize_filename(new_name.strip().replace(" | ", "_").replace(" ", "_")) or "New_theme"
                target_path = base / new_folder / f"{new_stem}.css"
                while target_path.exists():
                    idx2 = show_themed_multi_button_dialog(
                        self,
                        "Save Theme",
                        f"A theme named \"{new_stem}\" already exists in {new_folder}.",
                        detail="Overwrite the existing file, choose a different name, or cancel.",
                        button_labels=("Overwrite", "Choose different name", "Cancel"),
                        default_index=2,
                        reject_equals_index=2,
                    )
                    if idx2 == 2:
                        return
                    if idx2 == 1:
                        ok, new_name = show_themed_line_input_dialog(
                            self, "Save Theme", "New theme name:", new_stem.replace("_", " ")
                        )
                        if not ok or not new_name or not new_name.strip():
                            return
                        new_stem = sanitize_filename(new_name.strip().replace(" | ", "_").replace(" ", "_")) or "New_theme"
                        target_path = base / new_folder / f"{new_stem}.css"
                        continue
                    break
                if target_path.exists():
                    target_path.unlink(missing_ok=True)
                self._folder_name = new_folder
                self._stem = new_stem
                if not write_theme_css(self._folder_name, self._stem, self._palette):
                    show_themed_small_ok_dialog(self, "Save Theme", "Could not save theme file.")
                    return
                if self._parent_window and hasattr(self._parent_window, "settings"):
                    s = self._parent_window.settings
                    s["theme"] = "custom_folder"
                    s["custom_theme_folder"] = self._folder_name
                    s["custom_theme"] = self._stem
                    if hasattr(self._parent_window, "save_settings"):
                        self._parent_window.save_settings()
                    self._apply_current_theme_after_theme_file_change()
                self._prepare_theme_save_finished_refresh()
                if (
                    self._folder_name == "Album"
                    and self._parent_window
                    and getattr(self._parent_window, "settings", None)
                    and self._parent_window.settings.get("theme") == "album"
                    and hasattr(self._parent_window, "_sample_album_colors")
                ):
                    self._parent_window._sample_album_colors()
                self._clear_preview()
                pw = self._parent_window
                if pw and _theme_edit_saved_file_matches_player(pw, self._folder_name, self._stem):
                    pw._settings_ok_force_full_theme_apply = True
                self.accept()
                return
            target_path.unlink(missing_ok=True)

        if not self._create_mode:
            if folder_changed:
                if not move_theme_to_folder(orig_folder, orig_stem, new_folder):
                    show_themed_small_ok_dialog(
                        self,
                        "Save Theme",
                        "Could not move theme to the selected folder (file may already exist there).",
                    )
                    return
                self._folder_name = new_folder
            if name_changed and new_stem != self._stem:
                if (base / self._folder_name / f"{new_stem}.css").exists():
                    (base / self._folder_name / f"{new_stem}.css").unlink(missing_ok=True)
                if not rename_theme(self._folder_name, self._stem, new_stem):
                    show_themed_small_ok_dialog(self, "Save Theme", "Could not rename theme.")
                    return
                self._stem = new_stem
        else:
            self._folder_name = new_folder
            self._stem = new_stem

        saved_from_url = _theme_edit_saved_from_url_for_write(linked_url, self._folder_name)

        if not write_theme_css(self._folder_name, self._stem, self._palette, saved_from_url=saved_from_url):
            show_themed_small_ok_dialog(self, "Save Theme", "Could not save theme file.")
            return
        if (
            not self._create_mode
            and linked_url
            and orig_folder == "Album"
            and self._folder_name != "Album"
        ):
            self._revert_album_theme_link_after_move(linked_url)
        if self._create_mode:
            if self._parent_window and hasattr(self._parent_window, "settings"):
                s = self._parent_window.settings
                s["theme"] = "custom_folder"
                s["custom_theme_folder"] = self._folder_name
                s["custom_theme"] = self._stem
                if hasattr(self._parent_window, "save_settings"):
                    self._parent_window.save_settings()
                self._apply_current_theme_after_theme_file_change()
        else:
            self._update_current_if_this_theme(orig_folder, orig_stem, new_stem=new_stem if name_changed else None, new_folder=new_folder if folder_changed else None)
        self._prepare_theme_save_finished_refresh()
        # Commit saved Album palette to player memory when editing the theme for the loaded URL.
        # Do not re-sample the page HTML here — that overwrites saved edits with retrieved colors.
        if not self._create_mode and self._folder_name == "Album" and (linked_url or "").strip():
            self._sync_saved_album_theme_to_player_after_save(linked_url)
        self._clear_preview()
        pw = self._parent_window
        if pw and _theme_edit_saved_file_matches_player(pw, self._folder_name, self._stem):
            pw._settings_ok_force_full_theme_apply = True
        self.accept()

    def _write_theme_save_copy(self, save_folder, save_stem, base) -> bool:
        """Write Save a copy (no URL binding). Prompts if the target file already exists."""
        try:
            from modules.themes import write_theme_css
            from modules.utils import sanitize_filename
        except ImportError:
            show_themed_small_ok_dialog(self, "Save Theme", "Theme module not available.")
            return False
        save_path = base / save_folder / f"{save_stem}.css"
        while save_path.exists():
            idx2 = show_themed_multi_button_dialog(
                self,
                "Save a copy",
                f"A theme named \"{save_stem}\" already exists in {save_folder}.",
                detail="Overwrite the existing file, choose a different name, or cancel.",
                button_labels=("Overwrite", "Choose different name", "Cancel"),
                default_index=2,
                reject_equals_index=2,
            )
            if idx2 == 2:
                return False
            if idx2 == 1:
                ok, new_name = show_themed_line_input_dialog(
                    self, "Save a copy", "New theme name:", save_stem.replace("_", " ")
                )
                if not ok or not new_name or not new_name.strip():
                    return False
                save_stem = sanitize_filename(
                    new_name.strip().replace(" | ", "_").replace(" ", "_")
                ) or "New_theme"
                save_path = base / save_folder / f"{save_stem}.css"
                continue
            break
        if save_path.exists():
            save_path.unlink(missing_ok=True)
        if not write_theme_css(save_folder, save_stem, self._palette, saved_from_url=None):
            show_themed_small_ok_dialog(self, "Save Theme", "Could not save theme file.")
            return False
        return True

    def _revert_album_theme_link_after_move(self, linked_url: str) -> None:
        """After moving a URL-bound theme out of Album: drop cached saved palette for that URL."""
        url = (linked_url or "").strip()
        if not url:
            return
        pw = self._parent_window
        if pw is None or not hasattr(pw, "_revert_album_saved_theme_for_url"):
            return
        try:
            pw._revert_album_saved_theme_for_url(url)
        except Exception:
            pass

    def _prepare_theme_save_finished_refresh(self):
        """finished() will refresh the theme list; defer tail skips duplicate full Settings apply (see player _sync_settings_dialog_after_theme_apply)."""
        pw = self._parent_window
        if pw is not None:
            pw._theme_edit_skip_next_settings_full_sync = True

    def _close_dialog(self):
        # Reject = dismissed without Save so finished handlers can skip expensive _refresh_themes (theme list rebuild).
        self.reject()

    def reject(self):
        super().reject()

    def closeEvent(self, event):
        super().closeEvent(event)

    def _apply_current_theme_after_theme_file_change(self):
        """After save/rename/move: prefer lightweight restore via Theme Picker preview when available."""
        pw = self._parent_window
        if not pw:
            return
        restored_via_theme_picker_preview = False
        dlg = getattr(pw, "_settings_dialog", None)
        try:
            if dlg is not None and dlg.isVisible() and hasattr(dlg, "stack"):
                theme_widget = dlg.stack.widget(2) if dlg.stack.count() > 2 else None
                if isinstance(theme_widget, ThemePickerWidget):
                    pending = getattr(theme_widget, "_pending_theme_selection", None)
                    if pending:
                        theme_key, stem, folder_name = pending
                    else:
                        s = getattr(pw, "settings", None) or {}
                        theme_key = s.get("theme", "dark")
                        stem = s.get("custom_theme", "") or ""
                        folder_name = s.get("custom_theme_folder", "") or ""
                    theme_widget._apply_theme(theme_key, stem, folder_name)
                    restored_via_theme_picker_preview = True
        except RuntimeError:
            pass
        if not restored_via_theme_picker_preview and hasattr(pw, "apply_theme"):
            pw.apply_theme()

    def _update_current_if_this_theme(self, folder_name, stem, new_stem=None, new_folder=None):
        if not self._parent_window or not hasattr(self._parent_window, "settings"):
            return
        s = self._parent_window.settings
        current_theme = s.get("theme", "")
        current_folder = s.get("custom_theme_folder", "")
        current_stem = s.get("custom_theme", "")
        if current_theme != "custom_folder" or current_folder != folder_name or current_stem != stem:
            return
        if new_stem is not None:
            s["custom_theme"] = new_stem
        if new_folder is not None:
            s["custom_theme_folder"] = new_folder
        if hasattr(self._parent_window, "save_settings"):
            self._parent_window.save_settings()
        self._apply_current_theme_after_theme_file_change()


# ============================================================================
# SETTINGS DIALOG (unified: General, Themes, Notifications, Keyboard Shortcuts, Advanced)
# ============================================================================


def _make_settings_section_header(
    text: str, parent: QWidget, *, compact: bool = False, inset: bool = False
) -> QLabel:
    """Section header with room for descenders above the accent underline (Windows/Fusion clips tight QLabels)."""
    label = QLabel(text, parent)
    if inset:
        label.setObjectName("settingsInsetSubsectionHeader")
    else:
        label.setObjectName("settingsSubsectionHeader" if compact else "experimentalSectionHeader")
    label.setWordWrap(False)
    fm = QFontMetrics(label.font())
    # Match QSS padding-bottom + border-bottom (1px) + descender clearance.
    label.setMinimumHeight(fm.height() + (5 if inset else 8))
    label.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Minimum)
    return label


def _make_advanced_separator(parent: QWidget | None = None) -> QFrame:
    sep = QFrame(parent)
    sep.setObjectName("themePickerTopSeparator")
    sep.setFrameShape(QFrame.Shape.NoFrame)
    sep.setFixedHeight(1)
    sep.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
    return sep


def _make_settings_inset_panel(parent: QWidget | None = None) -> QWidget:
    panel = QWidget(parent)
    panel.setObjectName("settingsInsetPanel")
    panel.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Maximum)
    return panel


_SETTINGS_CATEGORY_ICON_PX = 16
_SETTINGS_CATEGORY_ITEM_V_PAD = 16  # settingsCategoryList::item 8px top + 8px bottom
_SETTINGS_CATEGORY_ITEM_BORDER = 4  # 2px transparent border top + bottom


class _SettingsCategoryListDelegate(QStyledItemDelegate):
    """Draw category-tab outlines: 2px accent when selected; thicker keyboard ring when tabbing (matches Themes rows)."""

    def __init__(self, list_widget):
        super().__init__(list_widget)
        self._list = list_widget
        self._accent_hex = "#4a90e2"
        self._text_primary_hex = "#e0e0e0"

    def set_palette_colors(self, accent_hex, text_primary_hex):
        self._accent_hex = (accent_hex or "#4a90e2").strip()
        self._text_primary_hex = (text_primary_hex or "#e0e0e0").strip()

    def set_accent_hex(self, hex_color):
        self._accent_hex = (hex_color or "#4a90e2").strip()

    @staticmethod
    def _draw_row_ring(painter, rect, *, color_hex, pen_width):
        c = QColor(color_hex)
        if not c.isValid():
            return
        inset = max(1, (pen_width + 1) // 2)
        r = rect.adjusted(inset, inset, -inset, -inset)
        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        pen = QPen(c)
        pen.setWidth(pen_width)
        pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
        painter.setPen(pen)
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawRoundedRect(r, 4, 4)
        painter.restore()

    def sizeHint(self, option, index):
        """Row height must include QSS padding/border; style polish can lag in frozen builds until hover."""
        opt = QStyleOptionViewItem(option)
        self.initStyleOption(opt, index)
        sh = super().sizeHint(option, index)
        try:
            icon_px = max(1, int(self._list.iconSize().height()))
        except Exception:
            icon_px = _SETTINGS_CATEGORY_ICON_PX
        content_h = max(icon_px, opt.fontMetrics.height())
        row_h = content_h + _SETTINGS_CATEGORY_ITEM_V_PAD + _SETTINGS_CATEGORY_ITEM_BORDER
        return QSize(sh.width(), max(int(sh.height()), row_h))

    def paint(self, painter, option, index):
        opt = QStyleOptionViewItem(option)
        self.initStyleOption(opt, index)
        has_focus = bool(opt.state & QStyle.StateFlag.State_HasFocus)
        is_selected = bool(opt.state & QStyle.StateFlag.State_Selected)
        if has_focus:
            opt.state &= ~QStyle.StateFlag.State_HasFocus
        super().paint(painter, opt, index)
        kb = self._list.property("keyboardFocus")
        if has_focus and kb:
            if is_selected:
                self._draw_row_ring(
                    painter, option.rect, color_hex=self._text_primary_hex, pen_width=3
                )
            else:
                self._draw_row_ring(
                    painter, option.rect, color_hex=self._accent_hex, pen_width=2
                )
        elif is_selected:
            self._draw_row_ring(
                painter, option.rect, color_hex=self._accent_hex, pen_width=2
            )


class _SettingsDialogEventFilter(QObject):
    """Hover-only filter on the category ``QListWidget`` viewport (left column icon tint).

    Do **not** install this on ``QApplication``: that runs on every event in the process and, with many
    other global filters, can blow the Python stack (``RecursionError`` in ``event.type()``) when the
    Themes page loads. Column/Enter keyboard handling uses ``QShortcut`` on the dialog instead.
    """

    def __init__(self, dlg):
        super().__init__(dlg)
        self._dlg = dlg

    def eventFilter(self, obj, event):
        dlg = self._dlg
        try:
            if dlg is None:
                return False
            category_list = dlg.category_list
        except RuntimeError:
            return False
        try:
            viewport = category_list.viewport()
        except RuntimeError:
            return False
        if obj is not viewport:
            return False
        try:
            et = int(event.type())
        except Exception:
            return False
        if et not in _SETTINGS_CATEGORY_VP_EVT_TYPES:
            return False
        row = None
        if et != int(QEvent.Type.Leave):
            idx = category_list.indexAt(event.pos())
            row = idx.row() if idx.isValid() else None
        if getattr(dlg, "_category_list_hovered_row", None) != row:
            dlg._category_list_hovered_row = row
            QTimer.singleShot(0, dlg._update_category_list_icons)
        return False


def _settings_category_list_row_size(list_widget: QListWidget) -> QSize:
    """Height for one Settings left-nav row (icon/text + QSS padding/border)."""
    fm = QFontMetrics(list_widget.font())
    try:
        icon_px = max(1, int(list_widget.iconSize().height()))
    except Exception:
        icon_px = _SETTINGS_CATEGORY_ICON_PX
    content_h = max(icon_px, fm.height())
    row_h = content_h + _SETTINGS_CATEGORY_ITEM_V_PAD + _SETTINGS_CATEGORY_ITEM_BORDER
    return QSize(list_widget.width(), row_h)


def _settings_category_list_width_px(labels, *, icon_px: int = _SETTINGS_CATEGORY_ICON_PX) -> int:
    """Width for Settings left tab column — symmetric padding around icon + longest label."""
    app = QApplication.instance()
    fm = QFontMetrics(app.font() if app else QFont())
    text_w = max(fm.horizontalAdvance(str(t)) for t in labels)
    item_h_pad = 10  # settingsCategoryList::item 5px left + 5px right
    list_h_pad = 4  # #settingsCategoryList padding 2px × 2
    icon_gap = 4
    selected_border = 4  # 2px border each side on selected/hover rows
    return (
        list_h_pad
        + item_h_pad
        + icon_px
        + icon_gap
        + text_w
        + item_h_pad
        + list_h_pad
        + selected_border
    )


class SettingsDialog(QDialog):
    """Unified Settings dialog with vertical tabs. initial_tab: 'general', 'themes', 'nano', or 'notifications'."""

    _SETTINGS_OUTER_H_MARGIN = 24  # outer_layout left+right (12+12)
    _SETTINGS_CONTENT_GAP = 16  # content_row spacing between tabs and stack
    _SETTINGS_STACK_MIN_WIDTH_PX = 504  # right-hand page column (tuned at 764px total with 220px tabs)
    _SETTINGS_DEFAULT_HEIGHT = 620

    def __init__(self, parent_window, initial_tab="general"):
        # Keep an explicit reference to the player window for settings I/O and callbacks, but make
        # Settings an independent top-level window so z-order follows focus like detached playlist.
        # (Owned windows are kept above their owner on Windows and cannot freely swap stacking.)
        super().__init__(None)
        self.parent_window = parent_window
        # Clear Dialog-type semantics and use a normal top-level window frame with close button.
        # On Windows, keeping QDialog/owned semantics can still pin stacking against the main window.
        self.setWindowFlags(
            Qt.WindowType.Window
            | Qt.WindowType.WindowTitleHint
            | Qt.WindowType.WindowSystemMenuHint
            | Qt.WindowType.WindowMinimizeButtonHint
            | Qt.WindowType.WindowCloseButtonHint
        )
        # Closing Settings must never terminate the app (especially when opened from image viewer flow).
        self.setAttribute(Qt.WidgetAttribute.WA_QuitOnClose, False)
        self.setAttribute(Qt.WidgetAttribute.WA_AlwaysShowToolTips, True)
        # Modeless: user can interact with the main window (e.g. WebView page inspect) while Settings is open.
        self.setWindowModality(Qt.WindowModality.NonModal)
        self.setWindowTitle("Settings")
        # (label, icon_name) for each tab; icons refreshed in _apply_theme_styles
        self._category_icons = [
            ("General", "cog"),
            ("Nano Mode", "window-minimize"),
            ("Themes", "palette"),
            ("Notifications", "bell"),
            ("Keyboard Shortcuts", "keyboard"),
            ("Advanced", "sliders-h"),
        ]
        self._category_list_width = _settings_category_list_width_px(
            label for label, _ in self._category_icons
        )
        self._settings_default_width = (
            SettingsDialog._SETTINGS_OUTER_H_MARGIN
            + self._category_list_width
            + SettingsDialog._SETTINGS_CONTENT_GAP
            + SettingsDialog._SETTINGS_STACK_MIN_WIDTH_PX
        )
        self._settings_default_height = SettingsDialog._SETTINGS_DEFAULT_HEIGHT
        self.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Preferred)
        # First tab-stop per settings page row (updated in _wire_settings_tab_order_for_page). Used by
        # focusObjectChanged shortcut refresh — must NOT call theme_focus_chain() there (Themes has 100+
        # widgets; rebuild per focus event blows the stack with global event filters).
        self._settings_focus_chain_head_by_row = {}

        outer_layout = QVBoxLayout(self)
        outer_layout.setSpacing(16)
        outer_layout.setContentsMargins(12, 12, 12, 12)

        content_row = QHBoxLayout()
        content_row.setSpacing(16)
        self.category_list = QListWidget()
        self.category_list.setObjectName("settingsCategoryList")
        self._category_list_delegate = _SettingsCategoryListDelegate(self.category_list)
        self.category_list.setItemDelegate(self._category_list_delegate)
        self.category_list.setFixedWidth(self._category_list_width)
        self.category_list.setIconSize(QSize(_SETTINGS_CATEGORY_ICON_PX, _SETTINGS_CATEGORY_ICON_PX))
        self.category_list.setUniformItemSizes(True)
        self.category_list.setTextElideMode(Qt.TextElideMode.ElideNone)
        self.category_list.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.category_list.setSizeAdjustPolicy(
            QListWidget.SizeAdjustPolicy.AdjustIgnored
        )
        # (label, icon_name) for each tab; icons refreshed in _apply_theme_styles
        default_icon_color = "#e0e0e0"
        for label, icon_name in self._category_icons:
            item = QListWidgetItem(label)
            icon = get_icon(icon_name, color=default_icon_color)
            if icon:
                item.setIcon(icon)
            self.category_list.addItem(item)
        self.category_list.setCurrentRow(0)
        self._settings_event_filter = _SettingsDialogEventFilter(self)
        self.category_list.viewport().installEventFilter(self._settings_event_filter)
        self._category_list_hovered_row = None
        content_row.addWidget(self.category_list)

        self.stack = QStackedWidget()
        self.stack.setMinimumWidth(SettingsDialog._SETTINGS_STACK_MIN_WIDTH_PX)
        settings = getattr(parent_window, "settings", {}) or {}
        ensure_performance_profile_key(settings)

        # ---- General ----
        general_page = QWidget()
        general_layout = QVBoxLayout(general_page)
        general_layout.setSpacing(12)
        self._applying_performance_profile = False
        self.general_auto_check = QCheckBox("Automatically check for updates on app startup", general_page)
        self.general_auto_check.setChecked(settings.get("auto_check_updates", True))
        self.general_auto_check.setToolTip("Checks for updates on startup.")
        general_layout.addWidget(self.general_auto_check)
        general_actions_row = QHBoxLayout()
        general_actions_row.setSpacing(8)
        self.general_check_now_btn = QPushButton("Check for Updates Now", general_page)
        self.general_check_now_btn.clicked.connect(lambda: getattr(parent_window, "check_for_updates", lambda *a, **k: None)())
        self.general_open_root_btn = QPushButton("Open Application Folder", general_page)
        self.general_open_root_btn.setToolTip(
            "Open the app folder in Explorer (settings, Themes, Playlists, Logs, and other local files)."
        )
        self.general_open_root_btn.clicked.connect(self._open_application_root_folder)
        general_actions_row.addWidget(self.general_check_now_btn, 1)
        general_actions_row.addWidget(self.general_open_root_btn, 1)
        general_layout.addLayout(general_actions_row)
        self.general_following_digest_startup = QCheckBox(
            "Show Following Digest on app startup (when signed in)",
            general_page,
        )
        self.general_following_digest_startup.setChecked(
            bool(settings.get("following_digest_on_startup", True))
        )
        self.general_following_digest_startup.setToolTip(
            "After launch, open a visual digest of new releases from artists and labels you follow. "
            "On by default; untick to stop showing it at startup. Also available from the account (heart) menu."
        )
        general_layout.addWidget(self.general_following_digest_startup)
        self.general_autoplay_startup = QCheckBox("Autoplay on app startup", general_page)
        self.general_autoplay_startup.setChecked(getattr(parent_window, "autoplay_on_startup", False))
        self.general_autoplay_startup.setToolTip(
            "Playback starts automatically when the app opens."
        )
        general_layout.addWidget(self.general_autoplay_startup)
        self.general_autoplay = QCheckBox("Autoplay on URL load", general_page)
        self.general_autoplay.setChecked(getattr(parent_window, "autoplay", True))
        self.general_autoplay.setToolTip(
            "Start playback after loading an album or Single."            
        )
        general_layout.addWidget(self.general_autoplay)
        self.general_continuous_playback = QCheckBox("Continuous playback (play next URL when last track finishes)", general_page)
        self.general_continuous_playback.setChecked(settings.get("continuous_playback", True))
        self.general_continuous_playback.setToolTip("Autoplay next album when current one ends (stops at end of queue if Repeat: off).")
        general_layout.addWidget(self.general_continuous_playback)
        self.general_resume_track = QCheckBox("Resume from last played track (on manual URL change)", general_page)
        self.general_resume_track.setChecked(getattr(parent_window, "resume_track_on_user_load", True))
        self.general_resume_track.setToolTip(
            "When Autoplay on URL load is on, switching to an album you already played resumes from the last track you played on that album."
        )
        general_layout.addWidget(self.general_resume_track)
        self.general_transparent_overlay = QCheckBox("Transparent loading overlay", general_page)
        self.general_transparent_overlay.setChecked(getattr(parent_window, "transparent_overlay", True))
        self.general_transparent_overlay.setToolTip("The loading overlay is semi-transparent so you can see the interface behind it.")
        general_layout.addWidget(self.general_transparent_overlay)
        perf_panel = _make_settings_inset_panel(general_page)
        perf_panel_layout = QVBoxLayout(perf_panel)
        perf_panel_layout.setContentsMargins(10, 8, 10, 8)
        perf_panel_layout.setSpacing(6)
        perf_top = QWidget(perf_panel)
        perf_top_layout = QVBoxLayout(perf_top)
        perf_top_layout.setContentsMargins(0, 0, 0, 0)
        perf_top_layout.setSpacing(3)
        perf_top_layout.addWidget(
            _make_settings_section_header("Performance Profile", perf_panel, compact=True, inset=True)
        )
        perf_row = QHBoxLayout()
        perf_row.setSpacing(10)
        _perf_profile_tooltip = (
            "Battery saver = flat, low-motion / "
            "Balanced = default / "
            "Quality = max visual effects"
        )
        self.general_performance_profile_combo = ThemedMenuCombo(perf_panel)
        for pid in PROFILE_IDS:
            self.general_performance_profile_combo.addItem(PROFILE_LABELS[pid], pid)
        self.general_performance_profile_combo.setCurrentIndex(
            profile_combo_index(settings.get("performance_profile"))
        )
        self.general_performance_profile_combo.setToolTip(_perf_profile_tooltip)
        self.general_performance_profile_combo.setSizePolicy(
            QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed
        )
        # Min sizes before first layout pass — Expanding + unset mins squashed the row until resize.
        try:
            _perf_combo_min = max(140, int(self.general_performance_profile_combo.sizeHint().width()))
        except Exception:
            _perf_combo_min = 140
        self.general_performance_profile_combo.setMinimumWidth(_perf_combo_min)
        perf_row.addWidget(self.general_performance_profile_combo, 1)
        self.general_performance_profile_default_btn = QPushButton("Default", perf_panel)
        self.general_performance_profile_default_btn.setToolTip(
            "Reset to Balanced (recommended default)."
        )
        self.general_performance_profile_default_btn.setSizePolicy(
            QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed
        )
        try:
            _perf_btn_min = max(72, int(self.general_performance_profile_default_btn.sizeHint().width()))
        except Exception:
            _perf_btn_min = 72
        self.general_performance_profile_default_btn.setMinimumWidth(_perf_btn_min)
        self.general_performance_profile_default_btn.clicked.connect(
            self._reset_performance_profile_to_default
        )
        perf_row.addWidget(self.general_performance_profile_default_btn)
        perf_top_layout.addLayout(perf_row)
        perf_panel_layout.addWidget(perf_top)
        self.general_performance_profile_caption = QLabel(
            "Quickly adjust settings throughout the app for better performance or quality.",
            perf_panel,
        )
        self.general_performance_profile_caption.setObjectName("settingsInsetCaption")
        self.general_performance_profile_caption.setWordWrap(True)
        perf_panel_layout.addWidget(self.general_performance_profile_caption)
        self.general_performance_profile_detail = QLabel(_perf_profile_tooltip, perf_panel)
        self.general_performance_profile_detail.setObjectName("settingsInsetCaption")
        self.general_performance_profile_detail.setWordWrap(True)
        perf_panel_layout.addWidget(self.general_performance_profile_detail)
        general_layout.addWidget(perf_panel)
        progress_row = QHBoxLayout()
        progress_row.setSpacing(8)
        _progress_ctrl_w = 120  # compact; fits one row in the settings page column
        _progress_speed_slider_w = _progress_ctrl_w - 40
        progress_effect_lab = QLabel("Progress bar effect:", general_page)
        progress_effect_lab.setMinimumWidth(progress_effect_lab.sizeHint().width() + 5)
        progress_effect_lab.setSizePolicy(QSizePolicy.Policy.Minimum, QSizePolicy.Policy.Fixed)
        progress_row.addWidget(progress_effect_lab)
        self.general_progress_effect_combo = ThemedMenuCombo(general_page)
        self.general_progress_effect_combo.addItems(["Static", "Gradient", "Pulse", "Pulse + Gradient"])
        _progress_effect = str(settings.get("progress_bar_effect", "gradient") or "gradient").strip().lower()
        if _progress_effect == "gradient":
            self.general_progress_effect_combo.setCurrentIndex(1)
        elif _progress_effect == "pulse":
            self.general_progress_effect_combo.setCurrentIndex(2)
        elif _progress_effect == "pulse_gradient":
            self.general_progress_effect_combo.setCurrentIndex(3)
        else:
            self.general_progress_effect_combo.setCurrentIndex(0)
        self.general_progress_effect_combo.setToolTip("Adds a subtle animation to the seek bar while playback is active.")
        self.general_progress_effect_combo.setFixedWidth(_progress_ctrl_w)
        self.general_progress_effect_combo.setSizePolicy(
            QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed
        )
        progress_row.addWidget(self.general_progress_effect_combo)
        progress_row.addSpacing(10)
        progress_speed_lab = QLabel("Speed:", general_page)
        progress_speed_lab.setSizePolicy(QSizePolicy.Policy.Maximum, QSizePolicy.Policy.Fixed)
        progress_row.addWidget(progress_speed_lab)
        self.general_progress_speed_slider = QSlider(Qt.Orientation.Horizontal, general_page)
        self.general_progress_speed_slider.setMinimum(6)   # 0.6s
        self.general_progress_speed_slider.setMaximum(36)  # 3.6s
        self.general_progress_speed_slider.setFixedWidth(_progress_speed_slider_w)
        self.general_progress_speed_slider.setSizePolicy(
            QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed
        )
        _cycle_saved = settings.get("progress_bar_effect_cycle_sec", None)
        if _cycle_saved is None:
            _legacy_speed = str(settings.get("progress_bar_effect_speed", "normal") or "normal").strip().lower()
            _cycle_saved = {"slow": 3.2, "normal": 2.4, "fast": 1.8}.get(_legacy_speed, 1.0)
        _cycle_saved = max(0.6, min(3.6, float(_cycle_saved)))
        self.general_progress_speed_slider.setValue(int(round(_cycle_saved * 10.0)))
        self.general_progress_speed_slider.setToolTip("Pulse cycle duration. Lower = faster, higher = slower.")
        self.general_progress_speed_value_label = QLabel(f"{_cycle_saved:.1f}s", general_page)
        self.general_progress_speed_value_label.setFixedWidth(28)
        self.general_progress_speed_value_label.setAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        progress_speed_slider_group = QWidget(general_page)
        progress_speed_slider_layout = QHBoxLayout(progress_speed_slider_group)
        progress_speed_slider_layout.setContentsMargins(0, 0, 0, 0)
        progress_speed_slider_layout.setSpacing(10)
        progress_speed_slider_layout.addWidget(self.general_progress_speed_slider)
        progress_speed_slider_layout.addWidget(self.general_progress_speed_value_label)
        progress_row.addWidget(progress_speed_slider_group)
        self.general_progress_speed_default_btn = QPushButton("Default", general_page)
        self.general_progress_speed_default_btn.setSizePolicy(
            QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed
        )
        self.general_progress_speed_default_btn.clicked.connect(lambda: self.general_progress_speed_slider.setValue(10))
        progress_row.addWidget(self.general_progress_speed_default_btn)
        progress_row.addStretch(1)
        self.general_progress_speed_slider.valueChanged.connect(lambda v: self.general_progress_speed_value_label.setText(f"{max(0.6, min(3.6, v / 10.0)):.1f}s"))
        general_layout.addLayout(progress_row)
        self.general_title_marquee = QCheckBox(
            "Scroll truncated Album/Track titles on hover or focus (disable to show tooltips instead)",
            general_page,
        )
        self.general_title_marquee.setChecked(bool(settings.get("album_track_title_marquee", True)))
        self.general_title_marquee.setToolTip(
            "When on, long album and track names scroll in the playlist, tracklist, and player labels. "            
        )
        general_layout.addWidget(self.general_title_marquee)

        def _marquee_delay_from_settings(key, default):
            try:
                return max(0.0, min(2.0, float(settings.get(key, default))))
            except (TypeError, ValueError):
                return default

        _marquee_speed = MARQUEE_SPEED_DEFAULT
        try:
            _marquee_speed = float(settings.get("album_track_title_marquee_speed", MARQUEE_SPEED_DEFAULT))
        except (TypeError, ValueError):
            pass
        _marquee_speed = max(0.4, min(3.0, _marquee_speed))
        _marquee_start_delay = _marquee_delay_from_settings(
            "album_track_title_marquee_start_delay_sec", MARQUEE_START_DELAY_DEFAULT
        )

        marquee_row = QHBoxLayout()
        marquee_row.setSpacing(10)
        marquee_row.addWidget(QLabel("Title scroll speed:", general_page))
        self.general_title_marquee_speed_slider = QSlider(Qt.Orientation.Horizontal, general_page)
        self.general_title_marquee_speed_slider.setMinimum(4)   # 0.4×
        self.general_title_marquee_speed_slider.setMaximum(30)  # 3.0×
        self.general_title_marquee_speed_slider.setValue(int(round(_marquee_speed * 10.0)))
        self.general_title_marquee_speed_slider.setToolTip(
            "How fast truncated titles scroll. Lower = slower, higher = faster."
        )
        marquee_row.addWidget(self.general_title_marquee_speed_slider, 1)
        self.general_title_marquee_speed_value_label = QLabel(f"{_marquee_speed:.1f}×", general_page)
        self.general_title_marquee_speed_value_label.setMinimumWidth(36)
        marquee_row.addWidget(self.general_title_marquee_speed_value_label)
        self.general_title_marquee_speed_slider.valueChanged.connect(
            lambda v: self.general_title_marquee_speed_value_label.setText(f"{max(0.4, min(3.0, v / 10.0)):.1f}×")
        )
        marquee_row.addSpacing(8)
        marquee_row.addWidget(QLabel("Delay before scroll:", general_page))
        self.general_title_marquee_start_delay_slider = QSlider(Qt.Orientation.Horizontal, general_page)
        self.general_title_marquee_start_delay_slider.setMinimum(0)
        self.general_title_marquee_start_delay_slider.setMaximum(40)
        self.general_title_marquee_start_delay_slider.setValue(int(round(_marquee_start_delay * 20.0)))
        self.general_title_marquee_start_delay_slider.setToolTip(
            "How long to wait after hover or focus before scrolling begins."
        )
        marquee_row.addWidget(self.general_title_marquee_start_delay_slider, 1)
        self.general_title_marquee_start_delay_label = QLabel(f"{_marquee_start_delay:.2f}s", general_page)
        self.general_title_marquee_start_delay_label.setMinimumWidth(44)
        marquee_row.addWidget(self.general_title_marquee_start_delay_label)
        self.general_title_marquee_start_delay_slider.valueChanged.connect(
            lambda v: self.general_title_marquee_start_delay_label.setText(f"{max(0.0, min(2.0, v / 20.0)):.2f}s")
        )
        self.general_title_marquee_default_btn = QPushButton("Default", general_page)
        self.general_title_marquee_default_btn.setToolTip(
            "Reset title scroll speed and delay before scroll to defaults."
        )

        def _reset_title_marquee_sliders_to_default():
            self.general_title_marquee_speed_slider.setValue(int(round(MARQUEE_SPEED_DEFAULT * 10.0)))
            self.general_title_marquee_start_delay_slider.setValue(
                int(round(MARQUEE_START_DELAY_DEFAULT * 20.0))
            )

        self.general_title_marquee_default_btn.clicked.connect(_reset_title_marquee_sliders_to_default)
        marquee_row.addWidget(self.general_title_marquee_default_btn)
        general_layout.addLayout(marquee_row)

        _tooltip_delay_ms = resolve_tooltip_show_delay_ms(settings)
        tooltip_delay_row = QHBoxLayout()
        tooltip_delay_row.addWidget(QLabel("Tooltips Show delay:", general_page))
        self.general_tooltip_delay_slider = QSlider(Qt.Orientation.Horizontal, general_page)
        self.general_tooltip_delay_slider.setMinimum(0)
        self.general_tooltip_delay_slider.setMaximum(60)
        self.general_tooltip_delay_slider.setValue(ms_to_slider(_tooltip_delay_ms))
        self.general_tooltip_delay_slider.setToolTip(
            "How long before a tooltip will appear when hovering elements"      
        )
        tooltip_delay_row.addWidget(self.general_tooltip_delay_slider, 1)
        self.general_tooltip_delay_label = QLabel(tooltip_delay_label(_tooltip_delay_ms), general_page)
        self.general_tooltip_delay_label.setMinimumWidth(52)
        tooltip_delay_row.addWidget(self.general_tooltip_delay_label)
        self.general_tooltip_delay_default_btn = QPushButton("Default", general_page)
        self.general_tooltip_delay_default_btn.clicked.connect(
            lambda: self.general_tooltip_delay_slider.setValue(
                ms_to_slider(tooltip_show_delay_default_ms())
            )
        )
        tooltip_delay_row.addWidget(self.general_tooltip_delay_default_btn)
        self.general_tooltip_delay_slider.valueChanged.connect(
            lambda v: self.general_tooltip_delay_label.setText(
                tooltip_delay_label(slider_to_ms(v))
            )
        )
        tooltip_delay_row.addStretch()
        general_layout.addLayout(tooltip_delay_row)

        self.general_now_playing_outline_animated = QCheckBox(
            "Animate now playing row outline (album list & tracklist)", general_page
        )
        self.general_now_playing_outline_animated.setChecked(bool(settings.get("now_playing_outline_animated", False)))
        self.general_now_playing_outline_animated.setToolTip(
            "When on, the thin accent outline on the current track/album row breathes by opacity while music is playing (same speed and phase as the progress bar when it pulses); paused or idle stays a solid accent outline."
        )
        general_layout.addWidget(self.general_now_playing_outline_animated)
        # Hidden for now (revisit: setVisible(True) to show again). Setting stays in settings.json + full code path.
        self.general_now_playing_outline_animated.setVisible(False)
        self._update_progress_effect_dependent_widgets()
        self._update_title_marquee_dependent_widgets()
        # Snapshot of general settings when dialog opened; restored on Cancel.
        self._general_saved_state = {
            "autoplay": getattr(parent_window, "autoplay", True),
            "autoplay_on_startup": getattr(parent_window, "autoplay_on_startup", False),
            "continuous_playback": settings.get("continuous_playback", True),
            "resume_track_on_user_load": getattr(parent_window, "resume_track_on_user_load", True),
            "album_track_title_marquee": bool(settings.get("album_track_title_marquee", True)),
            "album_track_title_marquee_speed": _marquee_speed,
            "album_track_title_marquee_start_delay_sec": _marquee_start_delay,
            TOOLTIP_SHOW_DELAY_SETTING_KEY: _tooltip_delay_ms,
            "transparent_overlay": getattr(parent_window, "transparent_overlay", True),
            "progress_bar_effect": _progress_effect if _progress_effect in ("off", "gradient", "pulse", "pulse_gradient") else "gradient",
            "progress_bar_effect_cycle_sec": _cycle_saved,
            "now_playing_outline_animated": bool(settings.get("now_playing_outline_animated", False)),
            "performance_profile": str(settings.get("performance_profile", "balanced") or "balanced"),
        }
        self.general_performance_profile_combo.currentIndexChanged.connect(
            self._on_performance_profile_changed
        )
        self.general_autoplay_startup.toggled.connect(self._apply_general_preview)
        self.general_autoplay.toggled.connect(self._apply_general_preview)
        self.general_continuous_playback.toggled.connect(self._apply_general_preview)
        self.general_resume_track.toggled.connect(self._apply_general_preview)
        self.general_transparent_overlay.toggled.connect(self._apply_general_preview)
        self.general_progress_effect_combo.currentIndexChanged.connect(self._maybe_mark_performance_profile_custom)
        self.general_progress_effect_combo.currentIndexChanged.connect(self._apply_general_preview)
        self.general_progress_effect_combo.currentIndexChanged.connect(self._update_progress_effect_dependent_widgets)
        self.general_progress_speed_slider.valueChanged.connect(self._maybe_mark_performance_profile_custom)
        self.general_progress_speed_slider.valueChanged.connect(self._apply_general_preview)
        self.general_now_playing_outline_animated.toggled.connect(self._apply_general_preview)
        self.general_title_marquee.toggled.connect(self._update_title_marquee_dependent_widgets)
        self.general_title_marquee.toggled.connect(self._maybe_mark_performance_profile_custom)
        self.general_title_marquee.toggled.connect(self._apply_general_preview)
        self.general_title_marquee_speed_slider.valueChanged.connect(self._maybe_mark_performance_profile_custom)
        self.general_title_marquee_speed_slider.valueChanged.connect(self._apply_general_preview)
        self.general_title_marquee_start_delay_slider.valueChanged.connect(self._maybe_mark_performance_profile_custom)
        self.general_tooltip_delay_slider.valueChanged.connect(self._apply_general_preview)
        general_layout.addStretch()
        self.stack.addWidget(general_page)

        # ---- Nano Mode (autohide when docked, sensitivity, delay, indicator sliver) ----
        nano_page = QWidget()
        nano_layout = QVBoxLayout(nano_page)
        nano_layout.setSpacing(12)
        self.nano_autohide_when_docked = QCheckBox("Autohide Nano when Docked", nano_page)
        self.nano_autohide_when_docked.setChecked(settings.get("nano_autohide_when_docked", False))
        self.nano_autohide_when_docked.setToolTip("Hide to screen edge when docked; move the mouse to the edge to reveal it.")
        nano_layout.addWidget(self.nano_autohide_when_docked)
        trans_row = QHBoxLayout()
        trans_row.addWidget(QLabel("Autohide Transition:", nano_page))
        self.nano_autohide_transition_combo = ThemedMenuCombo(nano_page)
        self.nano_autohide_transition_combo.addItems(
            [
                "Instant Teleport",
                "Fade In/Out",
                "Slide (smooth)",
                "Slide (elastic)",
                "Slide (overshoot)",
                "Slide + Fade",
            ]
        )
        self.nano_autohide_transition_combo.setCurrentIndex(
            _nano_autohide_transition_combo_index(settings.get("nano_autohide_transition", "fade"))
        )
        self.nano_autohide_transition_combo.setToolTip(
            "Choose a transition option"
        )
        trans_row.addWidget(self.nano_autohide_transition_combo, 1)
        nano_layout.addLayout(trans_row)
        sens_row = QHBoxLayout()
        sens_row.addWidget(QLabel("Autohide Sensitivity (px):", nano_page))
        self.nano_sensitivity_slider = QSlider(Qt.Orientation.Horizontal, nano_page)
        self.nano_sensitivity_slider.setMinimum(5)
        self.nano_sensitivity_slider.setMaximum(200)
        self.nano_sensitivity_slider.setValue(max(5, min(200, settings.get("nano_autohide_sensitivity", 10))))
        self.nano_sensitivity_slider.setToolTip("How many pixels at the screen edge act as the reveal hotspot. Lower = smaller hotspot.")
        sens_row.addWidget(self.nano_sensitivity_slider, 1)
        self.nano_sensitivity_value_label = QLabel(f"{self.nano_sensitivity_slider.value()} px", nano_page)
        self.nano_sensitivity_value_label.setMinimumWidth(48)
        sens_row.addWidget(self.nano_sensitivity_value_label)
        self.nano_sensitivity_default_btn = QPushButton("Default", nano_page)
        self.nano_sensitivity_default_btn.clicked.connect(lambda: self.nano_sensitivity_slider.setValue(10))
        sens_row.addWidget(self.nano_sensitivity_default_btn)
        self.nano_sensitivity_slider.valueChanged.connect(lambda v: self.nano_sensitivity_value_label.setText(f"{v} px"))
        nano_layout.addLayout(sens_row)
        #sens_hint = QLabel("Range: 5–200 px. Lower = smaller hotspot (less blocking).", nano_page)
        #sens_hint.setStyleSheet("color: gray; font-size: 11px;")
        #nano_layout.addWidget(sens_hint)
        delay_row = QHBoxLayout()
        delay_row.addWidget(QLabel("Autohide Delay (s):", nano_page))
        self.nano_delay_slider = QSlider(Qt.Orientation.Horizontal, nano_page)
        self.nano_delay_slider.setMinimum(0)
        self.nano_delay_slider.setMaximum(20)
        delay_secs = max(0.0, min(10.0, float(settings.get("nano_autohide_delay_seconds", 1.0))))
        self.nano_delay_slider.setValue(int(round(delay_secs * 2)))
        self.nano_delay_slider.setToolTip("Time to wait after the mouse leaves before the nano hides. 0 = instant.")
        delay_row.addWidget(self.nano_delay_slider, 1)
        self.nano_delay_value_label = QLabel(f"{self.nano_delay_slider.value() / 2.0:.1f} s", nano_page)
        self.nano_delay_value_label.setMinimumWidth(40)
        delay_row.addWidget(self.nano_delay_value_label)
        self.nano_delay_default_btn = QPushButton("Default", nano_page)
        self.nano_delay_default_btn.clicked.connect(lambda: self.nano_delay_slider.setValue(2))
        delay_row.addWidget(self.nano_delay_default_btn)
        self.nano_delay_slider.valueChanged.connect(lambda v: self.nano_delay_value_label.setText(f"{v / 2.0:.1f} s"))
        nano_layout.addLayout(delay_row)
        #delay_hint = QLabel("Range: 0–10 s. 0 = instant.", nano_page)
        #delay_hint.setStyleSheet("color: gray; font-size: 11px;")
        #nano_layout.addWidget(delay_hint)
        nano_layout.addWidget(
            _make_settings_section_header("Autohide Indicator (sliver at edge)", nano_page, compact=True)
        )
        self.nano_indicator_show = QCheckBox("Show Window Sliver at Edge", nano_page)
        self.nano_indicator_show.setChecked(settings.get("nano_autohide_indicator", True))
        self.nano_indicator_show.setToolTip("Show a thin strip at screen edge when the nano is autohidden.")
        nano_layout.addWidget(self.nano_indicator_show)
        indicator_width_row = QHBoxLayout()
        indicator_width_row.addWidget(QLabel("Width:", nano_page))
        self.nano_indicator_width_combo = ThemedMenuCombo(nano_page)
        self.nano_indicator_width_combo.addItems(["Player", "Screen"])
        _width_mode = str(settings.get("nano_autohide_indicator_width_mode", "player") or "player").strip().lower()
        if _width_mode not in ("player", "screen"):
            _width_mode = "player"
        self.nano_indicator_width_combo.setCurrentIndex(0 if _width_mode == "player" else 1)
        self.nano_indicator_width_combo.setToolTip("Player = nano width. Screen = full docked edge on current monitor.")
        indicator_width_row.addWidget(self.nano_indicator_width_combo)
        indicator_width_row.addStretch()
        nano_layout.addLayout(indicator_width_row)
        indicator_row1 = QHBoxLayout()
        indicator_row1.addWidget(QLabel("Effect:", nano_page))
        self.nano_effect_combo = ThemedMenuCombo(nano_page)
        self.nano_effect_combo.addItems(["Off", "Breathing", "Static", "Pulse"])
        effect_val = settings.get("nano_autohide_indicator_breathing", "breathing")
        if effect_val in ("off", "breathing", "static", "pulse"):
            idx = ["off", "breathing", "static", "pulse"].index(effect_val)
            self.nano_effect_combo.setCurrentIndex(idx)
        else:
            self.nano_effect_combo.setCurrentIndex(1)
        self.nano_effect_combo.setToolTip("Choose an Effect")
        indicator_row1.addWidget(self.nano_effect_combo)
        indicator_row1.addStretch()
        nano_layout.addLayout(indicator_row1)
        self.nano_effect_combo.currentIndexChanged.connect(self._maybe_mark_performance_profile_custom)
        indicator_row2 = QHBoxLayout()
        indicator_row2.addWidget(QLabel("Breathing Speed:", nano_page))
        self.nano_breathing_speed_slider = QSlider(Qt.Orientation.Horizontal, nano_page)
        self.nano_breathing_speed_slider.setMinimum(4)   # 0.4s cycle
        self.nano_breathing_speed_slider.setMaximum(40)  # 4.0s cycle
        _nano_cycle_saved = settings.get("nano_autohide_indicator_cycle_sec", None)
        if _nano_cycle_saved is None:
            _legacy_speed = str(settings.get("nano_autohide_indicator_breathing_speed", "fast") or "fast").strip().lower()
            _nano_cycle_saved = {"slow": 4.0, "normal": 3.0, "fast": 2.0}.get(_legacy_speed, 1.0)
        _nano_cycle_saved = max(0.4, min(4.0, float(_nano_cycle_saved)))
        self.nano_breathing_speed_slider.setValue(int(round(_nano_cycle_saved * 10.0)))
        self.nano_breathing_speed_slider.setToolTip("Indicator pulse/breathing cycle duration. Lower = faster, higher = slower.")
        indicator_row2.addWidget(self.nano_breathing_speed_slider, 1)
        self.nano_breathing_speed_value_label = QLabel(f"{_nano_cycle_saved:.1f} s", nano_page)
        self.nano_breathing_speed_value_label.setMinimumWidth(40)
        indicator_row2.addWidget(self.nano_breathing_speed_value_label)
        self.nano_breathing_speed_default_btn = QPushButton("Default", nano_page)
        self.nano_breathing_speed_default_btn.clicked.connect(lambda: self.nano_breathing_speed_slider.setValue(10))
        indicator_row2.addWidget(self.nano_breathing_speed_default_btn)
        self.nano_breathing_speed_slider.valueChanged.connect(lambda v: self.nano_breathing_speed_value_label.setText(f"{max(0.4, min(4.0, v / 10.0)):.1f} s"))
        indicator_row2.addStretch()
        nano_layout.addLayout(indicator_row2)
        indicator_row3 = QHBoxLayout()
        indicator_row3.addWidget(QLabel("Thickness (px):", nano_page))
        self.nano_thickness_slider = QSlider(Qt.Orientation.Horizontal, nano_page)
        self.nano_thickness_slider.setMinimum(1)
        self.nano_thickness_slider.setMaximum(10)
        self.nano_thickness_slider.setValue(max(1, min(10, settings.get("nano_autohide_indicator_height", 5))))
        self.nano_thickness_slider.setToolTip("Height of the indicator sliver in pixels (1-10).")
        indicator_row3.addWidget(self.nano_thickness_slider, 1)
        self.nano_thickness_value_label = QLabel(f"{self.nano_thickness_slider.value()} px", nano_page)
        self.nano_thickness_value_label.setMinimumWidth(36)
        indicator_row3.addWidget(self.nano_thickness_value_label)
        self.nano_thickness_default_btn = QPushButton("Default", nano_page)
        self.nano_thickness_default_btn.clicked.connect(lambda: self.nano_thickness_slider.setValue(5))
        indicator_row3.addWidget(self.nano_thickness_default_btn)
        self.nano_thickness_slider.valueChanged.connect(lambda v: self.nano_thickness_value_label.setText(f"{v} px"))
        nano_layout.addLayout(indicator_row3)
        nano_layout.addStretch()
        self.stack.addWidget(nano_page)
        # Snapshot of nano state when dialog was opened (or last OK); restored on Cancel
        self._nano_saved_state = {
            "nano_autohide_when_docked": settings.get("nano_autohide_when_docked", False),
            "nano_autohide_sensitivity": max(5, min(200, settings.get("nano_autohide_sensitivity", 10))),
            "nano_autohide_delay_seconds": max(0.0, min(10.0, float(settings.get("nano_autohide_delay_seconds", 1.0)))),
            "nano_autohide_indicator": settings.get("nano_autohide_indicator", True),
            "nano_autohide_indicator_width_mode": _width_mode,
            "nano_autohide_indicator_breathing": settings.get("nano_autohide_indicator_breathing", "breathing") if settings.get("nano_autohide_indicator_breathing") in ("off", "breathing", "static", "pulse") else "breathing",
            "nano_autohide_indicator_cycle_sec": _nano_cycle_saved,
            "nano_autohide_indicator_height": max(1, min(10, settings.get("nano_autohide_indicator_height", 5))),
            "nano_autohide_transition": _normalize_nano_autohide_transition(
                settings.get("nano_autohide_transition", "fade")
            ),
        }
        # Live preview: push current Nano page values to nano window (no save)
        self.nano_autohide_when_docked.toggled.connect(self._apply_nano_preview)
        self.nano_autohide_when_docked.toggled.connect(self._update_nano_autohide_dependent_widgets)
        self.nano_autohide_transition_combo.currentIndexChanged.connect(self._apply_nano_preview)
        self.nano_sensitivity_slider.valueChanged.connect(self._apply_nano_preview)
        self.nano_delay_slider.valueChanged.connect(self._apply_nano_preview)
        self.nano_indicator_show.toggled.connect(self._apply_nano_preview)
        self.nano_indicator_width_combo.currentIndexChanged.connect(self._apply_nano_preview)
        self.nano_effect_combo.currentIndexChanged.connect(self._apply_nano_preview)
        self.nano_breathing_speed_slider.valueChanged.connect(self._apply_nano_preview)
        self.nano_thickness_slider.valueChanged.connect(self._apply_nano_preview)
        self._update_nano_autohide_dependent_widgets()

        # ---- Themes ----
        # Lazy-create the Themes page: building ThemePickerWidget eagerly can be expensive
        # (theme scan + row/widget creation) and slows opening Settings on non-Themes tabs.
        self._theme_page_initialized = False
        self._theme_page_placeholder = QWidget(self)
        self._theme_page_placeholder.setObjectName("themePagePlaceholder")
        self.stack.addWidget(self._theme_page_placeholder)
        self._settings_defer_themes_page_until_reveal = initial_tab == "themes"
        # Snapshot of committed player theme state when dialog opens; restored on Cancel.
        self._theme_saved_state = {
            "theme": settings.get("theme", "dark"),
            "custom_theme": settings.get("custom_theme", ""),
            "custom_theme_folder": settings.get("custom_theme_folder", ""),
        }

        # ---- Notifications ----
        notif_page = NotificationSettingsWidget(self, parent_window)
        self.stack.addWidget(notif_page)
        self._notif_saved_state = notif_page.get_settings()
        notif_page.enable_checkbox.toggled.connect(self._apply_notif_preview)
        notif_page.duration_slider.valueChanged.connect(self._apply_notif_preview)
        notif_page.fade_checkbox.toggled.connect(self._apply_notif_preview)
        notif_page.position_combo.currentIndexChanged.connect(self._apply_notif_preview)
        notif_page.monitor_combo.currentIndexChanged.connect(self._apply_notif_preview)

        # ---- Keyboard Shortcuts ----
        current_shortcuts = settings.get("keyboard_shortcuts", {})
        shortcuts_page = KeyboardShortcutsWidget(self, parent_window, current_shortcuts)
        self.stack.addWidget(shortcuts_page)

        # ---- Advanced ----
        advanced_page = QWidget()
        advanced_layout = QVBoxLayout(advanced_page)
        advanced_layout.setSpacing(12)
        migrate_player_only_settings(settings)

        self.advanced_bandcamp_hq_art_viewer = QCheckBox(
            "High-quality cover art/artist photo in Image Viewer and lightboxes",
            advanced_page,
        )
        self.advanced_bandcamp_hq_art_viewer.setChecked(bool(settings.get("bandcamp_hq_art_in_viewer_and_lightboxes", True)))
        self.advanced_bandcamp_hq_art_viewer.setToolTip(
            "Mobile art loaded everywhere first for seamless display; high quality images fetched and displayed in image viewer/lightboxes when ready"
        )
        self.advanced_bandcamp_hq_art_viewer.toggled.connect(self._maybe_mark_performance_profile_custom)
        advanced_layout.addWidget(self.advanced_bandcamp_hq_art_viewer)

        # Native playback: WebEngine-player leftovers are built but hidden (keys preserved).
        self._advanced_native_mode = False
        try:
            if parent_window is not None and hasattr(parent_window, "_native_playback_active"):
                self._advanced_native_mode = bool(parent_window._native_playback_active())
        except Exception:
            self._advanced_native_mode = False

        self.advanced_force_auth_restore_on_startup = QCheckBox(
            "Stay Logged In (Same as Fan Menu) [Restart Required]", advanced_page
        )
        self.advanced_force_auth_restore_on_startup.setChecked(
            settings.get("force_auth_restore_on_startup", False)
        )
        self.advanced_force_auth_restore_on_startup.setToolTip(
            "re-applies saved login backup on startup if cookie storage is missing Requires app restart to apply."
        )
        advanced_layout.addWidget(self.advanced_force_auth_restore_on_startup)

        self.advanced_disable_gpu = QCheckBox(
            "Disable GPU for web view (Chromium) [Restart Required]", advanced_page
        )
        self.advanced_disable_gpu.setChecked(settings.get("disable_gpu", False))
        self.advanced_disable_gpu.setToolTip(
            "Starts Qt WebEngine with --disable-gpu on next launch."
        )
        advanced_layout.addWidget(self.advanced_disable_gpu)

        self.advanced_graphics_safe_mode = QCheckBox(
            "Safe Mode (full software graphics) [Restart Required]", advanced_page
        )
        self.advanced_graphics_safe_mode.setChecked(settings.get("graphics_safe_mode", False))
        self.advanced_graphics_safe_mode.setToolTip(
            "(Same as Launch_Safe_Mode.bat) Disable GPU compositing and force Qt "
            "software OpenGL for highest compatibility."
        )
        advanced_layout.addWidget(self.advanced_graphics_safe_mode)

        def _sync_graphics_safe_mode_ui():
            safe_on = self.advanced_graphics_safe_mode.isChecked()
            if safe_on:
                self.advanced_disable_gpu.setChecked(True)
                self.advanced_disable_gpu.setEnabled(False)
            else:
                self.advanced_disable_gpu.setEnabled(True)

        def _on_graphics_safe_mode_toggled(_checked):
            _sync_graphics_safe_mode_ui()

        def _on_disable_gpu_toggled(checked):
            if not checked and self.advanced_graphics_safe_mode.isChecked():
                self.advanced_graphics_safe_mode.setChecked(False)
            _sync_graphics_safe_mode_ui()

        self.advanced_graphics_safe_mode.toggled.connect(_on_graphics_safe_mode_toggled)
        self.advanced_disable_gpu.toggled.connect(_on_disable_gpu_toggled)
        _sync_graphics_safe_mode_ui()

        self._advanced_sep_after_gpu = _make_advanced_separator(advanced_page)
        advanced_layout.addWidget(self._advanced_sep_after_gpu)

        # Granular first-party toggles (hidden — kept for future tuning; not wired to the UI).
        self._fp_debug_group = QWidget(advanced_page)
        _fp_debug_layout = QVBoxLayout(self._fp_debug_group)
        _fp_debug_layout.setContentsMargins(0, 0, 0, 0)

        def _fp_debug_cb(label: str, key: str) -> QCheckBox:
            cb = QCheckBox(label, self._fp_debug_group)
            cb.setChecked(
                bool(settings.get(key, PLAYER_ONLY_FP_BANDCAMP_SAFE.get(key, False)))
            )
            _fp_debug_layout.addWidget(cb)
            return cb

        self.advanced_fp_disable_auto_load_images = _fp_debug_cb(
            "Disable AutoLoadImages", "interceptor_fp_disable_auto_load_images"
        )
        self.advanced_fp_block_image_urls = _fp_debug_cb(
            "Block image URLs", "interceptor_fp_block_image_urls"
        )
        self.advanced_fp_block_image_resource_type = _fp_debug_cb(
            "Block Image resource type", "interceptor_fp_block_image_resource_type"
        )
        self.advanced_fp_block_fonts = _fp_debug_cb("Block fonts", "interceptor_fp_block_fonts")
        self.advanced_fp_block_prefetch = _fp_debug_cb("Block prefetch", "interceptor_fp_block_prefetch")
        self.advanced_fp_block_favicon_ping = _fp_debug_cb(
            "Block favicon & ping", "interceptor_fp_block_favicon_ping"
        )
        self._fp_debug_group.setVisible(False)
        self._fp_debug_group.setMaximumSize(0, 0)

        self._fp_settings_saved_state = {
            key: bool(settings.get(key, PLAYER_ONLY_FP_BANDCAMP_SAFE.get(key, False)))
            for key in PLAYER_ONLY_FP_SETTING_KEYS
        }

        self.advanced_show_dev = QCheckBox("Show 'Developer Tools' and 'Show Webview' in Settings menu", advanced_page)
        _show_dev_initial = bool(settings.get("show_developer_options_in_menu", False))
        if self._advanced_native_mode:
            _show_dev_initial = False
        self.advanced_show_dev.setChecked(_show_dev_initial)
        self.advanced_show_dev.setToolTip("Useful for checking the page and app interactions")
        advanced_layout.addWidget(self.advanced_show_dev)
        self._advanced_menu_saved_state = {
            "show_developer_options_in_menu": _show_dev_initial,
        }
        self.advanced_show_dev.toggled.connect(self._apply_advanced_menu_preview)

        self.advanced_show_experimental = QCheckBox("Show 'Experimental' Options", advanced_page)
        self.advanced_show_experimental.setChecked(settings.get("show_experimental_options_in_advanced", False))
        self.advanced_show_experimental.setToolTip(
            "Shows less-common Advanced options below (defaults are recommended for most users)."
        )
        advanced_layout.addWidget(self.advanced_show_experimental)

        self._advanced_experimental_group = QWidget(advanced_page)
        _exp_layout = QVBoxLayout(self._advanced_experimental_group)
        _exp_layout.setContentsMargins(0, 0, 0, 0)
        _exp_layout.setSpacing(12)

        _exp_layout.addWidget(
            _make_settings_section_header("Experimental", self._advanced_experimental_group)
        )

        self.advanced_iv_canvas_subprocess = QCheckBox(
            "Use Dual Process for Image Viewer (improved performance)",
            self._advanced_experimental_group,
        )
        self.advanced_iv_canvas_subprocess.setChecked(
            bool(settings.get("image_viewer_canvas_subprocess", True))
        )
        self.advanced_iv_canvas_subprocess.setToolTip(
            "Runs Image Viewer canvas drawing in a separate process for smoother UI. "
            "Takes effect on the next Image Viewer open."
        )
        _exp_layout.addWidget(self.advanced_iv_canvas_subprocess)

        self.advanced_interceptor_player_only_test = QCheckBox(
            "Block first-party fonts, prefetch, favicon, static CDN, etc. in webview [Restart Required]",
            self._advanced_experimental_group,
        )
        self.advanced_interceptor_player_only_test.setChecked(
            player_only_fp_is_bandcamp_safe(settings)
        )
        self.advanced_interceptor_player_only_test.setToolTip(
            "Reduces underlying webview RAM utilization for faster URL loading and performance"
        )
        _exp_layout.addWidget(self.advanced_interceptor_player_only_test)

        self.advanced_interceptor_block_sales_feed = QCheckBox(
            "Block sales feed requests (reduce long-session memory churn) [Restart Required]",
            self._advanced_experimental_group,
        )
        self.advanced_interceptor_block_sales_feed.setChecked(
            bool(settings.get("interceptor_block_sales_feed", True))
        )
        self.advanced_interceptor_block_sales_feed.setToolTip(
            "Fixes massive memory leak by blocking sales feed requests [Restart Required]"
        )
        _exp_layout.addWidget(self.advanced_interceptor_block_sales_feed)

        self.advanced_helper_process = QCheckBox(
            "Use background helper for metadata/thumbnails",
            self._advanced_experimental_group,
        )
        self.advanced_helper_process.setChecked(bool(settings.get("helper_process_enabled", True)))
        self.advanced_helper_process.setToolTip(
            "Separate process for fetching album titles, thumbnails and search "
            "metadata, keeping GUI smoother."
        )
        _exp_layout.addWidget(self.advanced_helper_process)

        self.advanced_shared_request_budget = QCheckBox(
            "Share Bandcamp request rate limit with helper",
            self._advanced_experimental_group,
        )
        self.advanced_shared_request_budget.setChecked(
            bool(settings.get("shared_request_budget_enabled", True))
        )
        self.advanced_shared_request_budget.setToolTip(
            "App and helper coordinate requests to avoid HTTP 429 rate limits."
        )
        _exp_layout.addWidget(self.advanced_shared_request_budget)

        self.advanced_single_instance = QCheckBox(
            "Only allow one app instance [Restart Required]",
            self._advanced_experimental_group,
        )
        self.advanced_single_instance.setChecked(settings.get("single_instance", True))
        self.advanced_single_instance.setToolTip(
            "When enabled, prompts to replace an existing instance when you open the app again. "
            "Requires a restart to take effect."
        )
        _exp_layout.addWidget(self.advanced_single_instance)

        # Former Experimental controls — kept for save/load compatibility, not shown in UI.
        self._advanced_experimental_legacy_hidden = QWidget(advanced_page)
        self._advanced_experimental_legacy_hidden.setVisible(False)
        self._advanced_experimental_legacy_hidden.setMaximumSize(0, 0)
        _legacy = self._advanced_experimental_legacy_hidden

        self.advanced_login_allow_fraud_recaptcha = QCheckBox(
            "Allow reCAPTCHA on album pages (high RAM) [Restart Required]",
            _legacy,
        )
        self.advanced_login_allow_fraud_recaptcha.setChecked(
            login_allow_fraud_recaptcha_from_settings(settings)
        )

        self.advanced_show_free_memory_in_menu = QCheckBox(
            "Show 'Free Memory' in Settings menu", _legacy
        )
        self.advanced_show_free_memory_in_menu.setChecked(settings.get("show_free_memory_in_menu", False))

        self.advanced_idle_pause_reclaim_enabled = QCheckBox(
            "Idle pause memory reclaim: after", _legacy
        )
        self.advanced_idle_pause_reclaim_enabled.setChecked(
            bool(settings.get("idle_pause_reclaim_enabled", False))
        )
        self.advanced_idle_pause_reclaim_minutes = QSpinBox(_legacy)
        self.advanced_idle_pause_reclaim_minutes.setRange(1, 240)
        self.advanced_idle_pause_reclaim_minutes.setSingleStep(1)
        try:
            self.advanced_idle_pause_reclaim_minutes.setValue(
                max(1, min(240, int(settings.get("idle_pause_reclaim_minutes", 15) or 15)))
            )
        except Exception:
            self.advanced_idle_pause_reclaim_minutes.setValue(15)
        self.advanced_idle_pause_reclaim_minutes.setSuffix(" min")

        self.advanced_js_heap_cap = QCheckBox("Cap JS heap (V8) at:", _legacy)
        self.advanced_js_heap_cap.setChecked(settings.get("js_heap_cap_enabled", False))
        self.advanced_js_heap_cap_mb = QSpinBox(_legacy)
        self.advanced_js_heap_cap_mb.setRange(512, 8192)
        self.advanced_js_heap_cap_mb.setSingleStep(256)
        self.advanced_js_heap_cap_mb.setValue(int(settings.get("js_heap_cap_mb", 3072)))
        self.advanced_js_heap_cap_mb.setSuffix(" MB")

        self.advanced_http_cache_use_custom = QCheckBox("Customize HTTP cache:", _legacy)
        self.advanced_http_cache_use_custom.setChecked(bool(settings.get("http_cache_use_custom_settings", False)))
        self.advanced_http_cache_mode = ThemedMenuCombo(_legacy)
        self.advanced_http_cache_mode.addItem("Disk (capped)", "disk")
        self.advanced_http_cache_mode.addItem("No cache", "no_cache")
        _cm = str(settings.get("http_cache_mode", "disk") or "disk").strip().lower()
        self.advanced_http_cache_mode.setCurrentIndex(1 if _cm == "no_cache" else 0)
        self.advanced_http_cache_cap_mb = QSpinBox(_legacy)
        self.advanced_http_cache_cap_mb.setRange(16, 1024)
        self.advanced_http_cache_cap_mb.setSingleStep(16)
        self.advanced_http_cache_cap_mb.setSuffix(" MB")
        try:
            self.advanced_http_cache_cap_mb.setValue(int(settings.get("http_cache_cap_mb", 100) or 100))
        except Exception:
            self.advanced_http_cache_cap_mb.setValue(100)

        self.advanced_unload_windows = QCheckBox(
            "Unload closed windows (can free memory but unstable)", _legacy
        )
        self.advanced_unload_windows.setChecked(settings.get("unload_windows_when_closed", False))

        self.advanced_prevent_mode_switch_while_url_loading = QCheckBox(
            "Prevent switching modes while URL is loading", _legacy
        )
        self.advanced_prevent_mode_switch_while_url_loading.setChecked(
            settings.get("prevent_switch_modes_while_url_loading", True)
        )

        self.advanced_wait_for_fan_account_on_url_change = QCheckBox(
            "Wait for fan menu before URL change", _legacy
        )
        self.advanced_wait_for_fan_account_on_url_change.setChecked(
            settings.get("wait_for_fan_account_on_url_change", False)
        )

        advanced_layout.addWidget(self._advanced_experimental_group)
        self._advanced_experimental_group.setVisible(
            settings.get("show_experimental_options_in_advanced", False)
        )
        self.advanced_show_experimental.toggled.connect(self._advanced_experimental_group.setVisible)

        if self._advanced_native_mode:
            # WebEngine-player leftovers: keep widgets for save compatibility, hide from UI.
            self.advanced_force_auth_restore_on_startup.setChecked(False)
            self.advanced_force_auth_restore_on_startup.setVisible(False)
            self.advanced_force_auth_restore_on_startup.setEnabled(False)
            self.advanced_disable_gpu.setVisible(False)
            self.advanced_show_dev.setChecked(False)
            self.advanced_show_dev.setVisible(False)
            self.advanced_show_dev.setEnabled(False)
            self.advanced_interceptor_player_only_test.setVisible(False)
            self.advanced_interceptor_block_sales_feed.setVisible(False)
            _sync_graphics_safe_mode_ui()

        advanced_layout.addStretch()
        self.stack.addWidget(advanced_page)

        content_row.addWidget(self.stack, 1)
        outer_layout.addLayout(content_row)

        self.category_list.currentRowChanged.connect(self._on_settings_category_row_changed)

        if initial_tab == "themes":
            self.category_list.blockSignals(True)
            self.category_list.setCurrentRow(2)
            # Keep a real page visible under the loading overlay until Themes is built
            # (placeholder is default-white and flashes if shown at index 2).
            self.stack.setCurrentIndex(0)
            self.category_list.blockSignals(False)
        elif initial_tab == "nano":
            self.category_list.setCurrentRow(1)
        elif initial_tab == "notifications":
            self.category_list.setCurrentRow(3)
        else:
            self.category_list.setCurrentRow(0)

        buttons_layout = QHBoxLayout()
        buttons_layout.addStretch()
        self._ok_btn = QPushButton("OK")
        # No default button: Enter should activate the focused control (like Space), not always OK.
        self._ok_btn.setDefault(False)
        self._ok_btn.setAutoDefault(False)
        self._ok_btn.clicked.connect(self._on_accept)
        buttons_layout.addWidget(self._ok_btn)
        self._cancel_btn = QPushButton("Cancel")
        self._cancel_btn.setAutoDefault(False)
        self._cancel_btn.clicked.connect(self.reject)
        buttons_layout.addWidget(self._cancel_btn)
        buttons_layout.addStretch()
        # Center buttons under the page (second column): left spacer = list width + gap
        button_row = QHBoxLayout()
        left_spacer = QWidget()
        left_spacer.setFixedWidth(self._category_list_width + SettingsDialog._SETTINGS_CONTENT_GAP)
        left_spacer.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
        button_row.addWidget(left_spacer)
        button_row.addLayout(buttons_layout)
        outer_layout.addLayout(button_row)

        self._theme_loading_overlay = CompactLoadingOverlay(self)
        if hasattr(self._theme_loading_overlay, "set_cover_parent"):
            self._theme_loading_overlay.set_cover_parent(True)
        self._theme_loading_overlay.raise_()
        self._theme_overlay_spinner_active = False
        # Warm the silky spinner child while Settings is open so Applying… is not waiting on launch.
        try:
            pw = getattr(self, "parent_window", None)
            if pw is not None and hasattr(pw, "_prewarm_overlay_spinner"):
                pw._prewarm_overlay_spinner()
        except Exception:
            pass
        self._settings_reveal_fade_animation = None
        self._settings_ok_applying_theme = False

        self._apply_theme_styles()
        self._wire_settings_tab_order_for_page(self.category_list.currentRow())
        self._init_settings_keyboard_shortcuts()
        self._apply_settings_dialog_default_size_constraints()

    def schedule_settings_shell_reveal(self, *, activate: bool = False, delay_ms: int = 0) -> None:
        """Show Settings after geometry / window-flag work (avoids open or AOT flash)."""
        self._settings_reveal_activate = bool(activate)
        # AOT sync: one tick. Fresh open: slightly longer so Win32 applies restored frame before paint.
        wait = max(0, int(delay_ms))
        QTimer.singleShot(wait, self._settings_shell_reveal_now)

    def _settings_shell_reveal_now(self) -> None:
        try:
            defer_themes = bool(getattr(self, "_settings_defer_themes_page_until_reveal", False))
            if defer_themes:
                # No "Loading themes..." overlay — it would paint (off-process) before the shell fades in.
                self._deferred_build_themes_tab_after_reveal()
            self._reveal_settings_shell_opacity()
            if getattr(self, "_settings_reveal_activate", False):
                self._settings_reveal_activate = False
                self.raise_()
                self.activateWindow()
            if defer_themes:
                self._schedule_deferred_settings_themes_tab_order()
            QTimer.singleShot(0, self._sync_category_list_item_layout)
        except RuntimeError:
            pass

    def _reveal_settings_shell_opacity(self) -> None:
        """Fade Settings in (masks single-frame layout races on Themes tab open)."""
        try:
            if self.windowOpacity() >= 0.99:
                self.setWindowOpacity(1.0)
                return
            prev = getattr(self, "_settings_reveal_fade_animation", None)
            if prev is not None:
                try:
                    prev.stop()
                except Exception:
                    pass
            self.setWindowOpacity(0.0)
            fade = QPropertyAnimation(self, b"windowOpacity")
            fade.setDuration(120)
            fade.setStartValue(0.0)
            fade.setEndValue(1.0)
            fade.setEasingCurve(QEasingCurve.Type.OutCubic)
            self._settings_reveal_fade_animation = fade
            fade.start()
        except RuntimeError:
            pass

    def _on_settings_category_row_changed(self, row: int) -> None:
        """Switch settings pages; defer Themes stack index until the lazy page is built."""
        self._update_category_list_icons()
        try:
            self.category_list.viewport().update()
        except Exception:
            pass
        if row == 2 and not getattr(self, "_theme_page_initialized", False):
            self._on_settings_page_changed(row)
            return
        self.stack.setCurrentIndex(row)
        self._on_settings_page_changed(row)

    def _schedule_deferred_settings_themes_tab_order(self, delay_ms: int = 300) -> None:
        """Wire Themes tab order after the dialog has painted — avoids open-time setTabOrder flashes."""
        QTimer.singleShot(
            max(0, int(delay_ms)),
            lambda: self._wire_settings_tab_order_for_page(2),
        )

    def _deferred_build_themes_tab_after_reveal(self) -> None:
        """Build Themes page while the Settings shell is still transparent."""
        if getattr(self, "category_list", None) is None or self.category_list.currentRow() != 2:
            self._settings_defer_themes_page_until_reveal = False
            return
        self._settings_defer_themes_page_until_reveal = False
        self._settings_themes_suppress_tab_rewire = True
        try:
            tw = self._ensure_theme_page_created()
            if tw is not None and hasattr(tw, "ensure_themes_populated"):
                tw.ensure_themes_populated()
            self.stack.setCurrentIndex(2)
            self._apply_themes_page_styles()
            QApplication.processEvents()
        finally:
            self._settings_themes_suppress_tab_rewire = False
            self._cancel_settings_themes_tab_order_wiring()
            if getattr(self, "_themes_rewire_coalesce_timer", None) is not None:
                try:
                    self._themes_rewire_coalesce_timer.stop()
                except Exception:
                    pass

    def _apply_settings_dialog_default_size_constraints(self) -> None:
        """Default open size is also the minimum; the window may only grow from there."""
        w = int(getattr(self, "_settings_default_width", 720))
        h = SettingsDialog._SETTINGS_DEFAULT_HEIGHT
        self._settings_default_width = w
        self._settings_default_height = h
        self.setMinimumSize(w, h)
        self.resize(w, h)

    def _init_settings_keyboard_shortcuts(self):
        """Window shortcuts for column arrows + Enter (replaces QApplication event filter — avoids stack blowup)."""
        self._settings_key_shortcuts = []
        self._settings_focus_shortcut_connected = False
        sc_l = QShortcut(QKeySequence(Qt.Key.Key_Left), self)
        sc_l.setContext(Qt.ShortcutContext.WindowShortcut)
        sc_l.setAutoRepeat(False)
        sc_l.activated.connect(lambda: self._settings_shortcut_column(Qt.Key.Key_Left))
        self._settings_key_shortcuts.append(sc_l)
        sc_r = QShortcut(QKeySequence(Qt.Key.Key_Right), self)
        sc_r.setContext(Qt.ShortcutContext.WindowShortcut)
        sc_r.setAutoRepeat(False)
        sc_r.activated.connect(lambda: self._settings_shortcut_column(Qt.Key.Key_Right))
        self._settings_key_shortcuts.append(sc_r)
        for k in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            sc = QShortcut(QKeySequence(k), self)
            sc.setContext(Qt.ShortcutContext.WindowShortcut)
            sc.setAutoRepeat(False)
            sc.activated.connect(self._settings_shortcut_enter)
            self._settings_key_shortcuts.append(sc)
        for sc in self._settings_key_shortcuts:
            sc.setEnabled(False)

    def _settings_shortcut_column(self, key):
        self._handle_settings_column_arrow_nav(key)

    def _settings_shortcut_enter(self):
        self._apply_settings_enter_on_focused()

    def _on_settings_focus_shortcut_update(self, _obj=None):
        """Coalesce: focusObjectChanged can fire in bursts; avoid synchronous work in the same notify stack."""
        if getattr(self, "_settings_sc_debounce_timer", None) is None:
            t = QTimer(self)
            t.setSingleShot(True)
            t.timeout.connect(self._apply_settings_focus_shortcut_update_impl)
            self._settings_sc_debounce_timer = t
        self._settings_sc_debounce_timer.stop()
        self._settings_sc_debounce_timer.start(0)

    def _apply_settings_focus_shortcut_update_impl(self):
        """Enable Left/Right/Enter shortcuts only when they match prior event-filter rules (no steal from text fields)."""
        shorts = getattr(self, "_settings_key_shortcuts", None) or []
        if len(shorts) < 4:
            return
        if getattr(self, "_dialog_close_done", False):
            for sc in shorts:
                sc.setEnabled(False)
            return
        if not self.isVisible() or not self.isActiveWindow():
            for sc in shorts:
                sc.setEnabled(False)
            return
        fw = QApplication.focusWidget()
        if fw is None or not self.isAncestorOf(fw):
            for sc in shorts:
                sc.setEnabled(False)
            return
        row = self.category_list.currentRow()
        left_ok = self._settings_focus_matches_page_first(fw, row)
        right_ok = self._settings_focus_in_category_list_column(fw)
        text_like = isinstance(fw, (QLineEdit, QTextEdit, QAbstractSpinBox))
        slider_like = isinstance(fw, QSlider)
        ok_btn = getattr(self, "_ok_btn", None)
        cancel_btn = getattr(self, "_cancel_btn", None)
        footer_enter = fw in (ok_btn, cancel_btn)
        shorts[0].setEnabled(left_ok and not text_like and not slider_like)
        shorts[1].setEnabled(right_ok and not text_like and not slider_like)
        enter_on = not text_like and not footer_enter
        shorts[2].setEnabled(enter_on)
        shorts[3].setEnabled(enter_on)

    def _ensure_theme_page_created(self):
        """Create ThemePickerWidget on demand and place it at stack index 2."""
        if getattr(self, "_theme_page_initialized", False):
            tw = self.stack.widget(2) if self.stack.count() > 2 else None
            return tw if isinstance(tw, ThemePickerWidget) else None
        if self.stack.count() <= 2:
            return None
        theme_page = ThemePickerWidget(self, self.parent_window)
        old_page = self.stack.widget(2)
        self.stack.removeWidget(old_page)
        self.stack.insertWidget(2, theme_page)
        if old_page is not None:
            old_page.deleteLater()
        self._theme_page_initialized = True
        return theme_page

    def _theme_loading_overlay_geometry(self):
        """Geometry for theme overlay (full-dialog cover for Settings)."""
        if getattr(self, "_theme_loading_overlay", None) and getattr(self._theme_loading_overlay, "_cover_parent", False):
            return self.rect()
        w, h = self.width(), self.height()
        ow, oh = CompactLoadingOverlay.OVERLAY_WIDTH, CompactLoadingOverlay.OVERLAY_HEIGHT
        return QRect((w - ow) // 2, (h - oh) // 2, ow, oh)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._sync_theme_overlay_spinner_geometry()

    def moveEvent(self, event):
        super().moveEvent(event)
        # Host Win32-syncs the off-process spinner HWND so Settings caption drag stays glued.
        self._sync_theme_overlay_spinner_geometry()

    def _sync_theme_overlay_spinner_geometry(self) -> None:
        if getattr(self, "_theme_loading_overlay", None) and self._theme_loading_overlay.isVisible():
            self._theme_loading_overlay.setGeometry(self._theme_loading_overlay_geometry())
            if getattr(self, "_theme_overlay_spinner_active", False):
                pw = getattr(self, "parent_window", None)
                host = getattr(pw, "_overlay_spinner", None) if pw is not None else None
                if host is not None:
                    try:
                        cover_rect = self._theme_overlay_cover_global_rect()
                        if cover_rect is not None:
                            host.sync_geometry(cover_rect)
                        else:
                            host.sync_geometry()
                    except Exception:
                        pass

    def _theme_overlay_cover_global_rect(self):
        """Stable global rect for centering the off-process spinner (dialog client area)."""
        try:
            top_left = self.mapToGlobal(self.rect().topLeft())
            return QRect(top_left.x(), top_left.y(), max(1, self.width()), max(1, self.height()))
        except Exception:
            return None

    def _show_theme_loading_overlay(self, text="Loading..."):
        """Show the theme-applying cover; prefer off-process spinner chrome (falls back in-process)."""
        if not getattr(self, "_theme_loading_overlay", None):
            return
        if hasattr(self._theme_loading_overlay, "set_status_text"):
            self._theme_loading_overlay.set_status_text(text)
        ov = self._theme_loading_overlay
        ov.setGeometry(self._theme_loading_overlay_geometry())
        ov.raise_()
        self._theme_overlay_spinner_active = False
        pw = getattr(self, "parent_window", None)
        host = None
        if pw is not None and hasattr(pw, "_overlay_spinner_host"):
            try:
                host = pw._overlay_spinner_host()
            except Exception:
                host = None
        host_warm = bool(
            host is not None
            and not getattr(host, "failed", False)
            and getattr(host, "active", False)
        )
        cover_rect = self._theme_overlay_cover_global_rect()
        show_kwargs = dict(
            status=text,
            tips=False,
            tip=None,
            cover=ov,
            cover_rect=cover_rect,
            compact=False,
            status_compact=True,
        )

        def _process_events(rounds: int = 1) -> None:
            try:
                from PySide6.QtWidgets import QApplication
                from PySide6.QtCore import QEventLoop

                app = QApplication.instance()
                for _ in range(max(1, rounds)):
                    if app is not None:
                        app.processEvents(QEventLoop.ProcessEventsFlag.ExcludeUserInputEvents)
            except Exception:
                pass

        # Warm child (normal after startup/prewarm): dim cover + silky chrome only — no
        # in-process bridge (that handoff was the flicker).
        if host_warm:
            if hasattr(ov, "set_offprocess_chrome"):
                try:
                    ov.set_offprocess_chrome(True)
                except Exception:
                    pass
            ov.show()
            try:
                ok = bool(host.show_chrome(**show_kwargs))
            except Exception:
                ok = False
            if ok:
                try:
                    host.raise_chrome()
                except Exception:
                    pass
                _process_events(8)
                self._theme_overlay_spinner_active = True
                return
            # Show failed — fall through to in-process.
            if hasattr(ov, "set_offprocess_chrome"):
                try:
                    ov.set_offprocess_chrome(False)
                except Exception:
                    pass

        # Cold child / fallback: in-process immediately; live ack hands off (matched spacing).
        if hasattr(ov, "set_offprocess_chrome"):
            try:
                ov.set_offprocess_chrome(False)
            except Exception:
                pass
        ov.show()
        _process_events(1)
        ok = False
        if host is not None and not getattr(host, "failed", False):
            try:
                ok = bool(host.show_chrome(**show_kwargs))
            except Exception:
                ok = False
        if not ok:
            return
        self._theme_overlay_spinner_active = True
        # Cold: keep in-process until `_on_overlay_spinner_live`.

    def _hide_theme_loading_overlay(self):
        """Hide the theme-applying overlay. Call when theme apply is done."""
        # Cover first — chrome is parented into it; never hide chrome while black remains.
        was_active = bool(getattr(self, "_theme_overlay_spinner_active", False))
        self._theme_overlay_spinner_active = False
        if getattr(self, "_theme_loading_overlay", None):
            if hasattr(self._theme_loading_overlay, "set_offprocess_chrome"):
                try:
                    self._theme_loading_overlay.set_offprocess_chrome(False)
                except Exception:
                    pass
            self._theme_loading_overlay.hide()
        if was_active:
            pw = getattr(self, "parent_window", None)
            host = getattr(pw, "_overlay_spinner", None) if pw is not None else None
            if host is not None:
                try:
                    host.hide_chrome()
                except Exception:
                    pass

    def _finish_settings_ok_theme_apply_and_close(self):
        """Dismiss Applying overlay and close after OK theme commit (overlay stays up until this runs)."""
        self._settings_ok_applying_theme = False
        try:
            self._hide_theme_loading_overlay()
        except RuntimeError:
            pass
        self.accept()

    def _on_accept(self):
        win = self.parent_window
        settings = getattr(win, "settings", {}) or {}
        settings["auto_check_updates"] = self.general_auto_check.isChecked()
        settings["following_digest_on_startup"] = self.general_following_digest_startup.isChecked()
        single_instance_before = bool(settings.get("single_instance", True))
        settings["single_instance"] = self.advanced_single_instance.isChecked()
        single_instance_changed = (
            bool(settings.get("single_instance", True)) != single_instance_before
        )
        iv_canvas_before = bool(settings.get("image_viewer_canvas_subprocess", True))
        settings["image_viewer_canvas_subprocess"] = self.advanced_iv_canvas_subprocess.isChecked()
        iv_canvas_after = bool(settings.get("image_viewer_canvas_subprocess", True))
        if iv_canvas_after != iv_canvas_before:
            if not iv_canvas_after:
                # Drop idle warm pool immediately; leave an open IV session alone until next open.
                try:
                    win._stop_iv_canvas_warm_host()
                except Exception:
                    pass
                if not getattr(win, "_image_viewer_is_open", lambda: False)():
                    try:
                        win._stop_iv_canvas_subprocess(recycle=False)
                    except Exception:
                        pass
            elif not getattr(win, "_image_viewer_is_open", lambda: False)():
                try:
                    QTimer.singleShot(0, win._startup_prewarm_iv_canvas_subprocess)
                except Exception:
                    pass
        helper_before = bool(settings.get("helper_process_enabled", True))
        settings["helper_process_enabled"] = self.advanced_helper_process.isChecked()
        helper_after = bool(settings.get("helper_process_enabled", True))
        if helper_after != helper_before:
            try:
                win._invalidate_helper_process_enabled_cache()
            except Exception:
                pass
            if helper_after:
                # Re-enabling clears a tripped breaker so the helper gets a fresh chance, then launches.
                try:
                    win._helper_circuit_broken = False
                    win._helper_fast_fail_count = 0
                    win._invalidate_helper_process_enabled_cache()
                    win._ensure_helper_process()
                except Exception:
                    pass
            else:
                try:
                    win._shutdown_helper_process()
                    # Allow a later re-enable within the same session to relaunch the child.
                    win._helper_shutting_down = False
                except Exception:
                    pass
        shared_budget_before = bool(settings.get("shared_request_budget_enabled", True))
        settings["shared_request_budget_enabled"] = self.advanced_shared_request_budget.isChecked()
        shared_budget_after = bool(settings.get("shared_request_budget_enabled", True))
        if shared_budget_after != shared_budget_before:
            try:
                win._apply_shared_request_budget_setting()
            except Exception:
                pass
            if helper_after:
                try:
                    win._shutdown_helper_process()
                    win._helper_shutting_down = False
                    win._ensure_helper_process()
                except Exception:
                    pass
        win.autoplay = self.general_autoplay.isChecked()
        win.autoplay_on_startup = self.general_autoplay_startup.isChecked()
        win.resume_track_on_user_load = self.general_resume_track.isChecked()
        win.continuous_playback = self.general_continuous_playback.isChecked()
        settings["continuous_playback"] = win.continuous_playback
        win.transparent_overlay = self.general_transparent_overlay.isChecked()
        hq_before = bool(settings.get("bandcamp_hq_art_in_viewer_and_lightboxes", True))
        settings["bandcamp_hq_art_in_viewer_and_lightboxes"] = self.advanced_bandcamp_hq_art_viewer.isChecked()
        if hq_before and not settings.get("bandcamp_hq_art_in_viewer_and_lightboxes", True) and hasattr(win, "_clear_hq_cover_art_cache"):
            win._clear_hq_cover_art_cache()
        if not hq_before and settings.get("bandcamp_hq_art_in_viewer_and_lightboxes", True) and hasattr(win, "_maybe_refresh_hq_album_art"):
            try:
                win._maybe_refresh_hq_album_art(immediate=True)
            except Exception:
                pass
        _progress_effect_idx = self.general_progress_effect_combo.currentIndex()
        settings["progress_bar_effect"] = ("off", "gradient", "pulse", "pulse_gradient")[_progress_effect_idx] if _progress_effect_idx in (0, 1, 2, 3) else "off"
        settings["progress_bar_effect_cycle_sec"] = max(0.6, min(3.6, self.general_progress_speed_slider.value() / 10.0))
        settings["now_playing_outline_animated"] = self.general_now_playing_outline_animated.isChecked()
        settings["album_track_title_marquee"] = self.general_title_marquee.isChecked()
        settings["album_track_title_marquee_speed"] = max(
            0.4, min(3.0, self.general_title_marquee_speed_slider.value() / 10.0)
        )
        settings["album_track_title_marquee_start_delay_sec"] = self._marquee_delay_slider_sec(
            self.general_title_marquee_start_delay_slider
        )
        settings[TOOLTIP_SHOW_DELAY_SETTING_KEY] = slider_to_ms(
            self.general_tooltip_delay_slider.value()
        )
        try:
            apply_tooltip_show_delay(win)
        except Exception:
            pass
        if getattr(win, "autoplay_action", None):
            win.autoplay_action.setChecked(win.autoplay)
        if getattr(win, "autoplay_on_startup_action", None):
            win.autoplay_on_startup_action.setChecked(win.autoplay_on_startup)
        if getattr(win, "resume_track_on_user_load_action", None):
            win.resume_track_on_user_load_action.setChecked(win.resume_track_on_user_load)
        if getattr(win, "transparent_overlay_action", None):
            win.transparent_overlay_action.setChecked(win.transparent_overlay)
        if getattr(win, "auto_check_updates_action", None):
            win.auto_check_updates_action.setChecked(settings.get("auto_check_updates", True))
        if getattr(win, "single_instance_action", None):
            win.single_instance_action.setChecked(settings.get("single_instance", True))
        for widget_attr in ("regular_player_widget", "mini_player_widget", "micro_player_widget"):
            w = getattr(win, widget_attr, None)
            if w and hasattr(w, "_sync_progress_effect_from_settings"):
                try:
                    w._sync_progress_effect_from_settings(force_refresh=True)
                except Exception:
                    pass
        nano = getattr(win, "nano_player_window", None)
        if nano and hasattr(nano, "_sync_progress_effect_from_settings"):
            try:
                nano._sync_progress_effect_from_settings(force_refresh=True)
            except Exception:
                pass
        if hasattr(win, "_sync_now_playing_outline_timer"):
            try:
                win._sync_now_playing_outline_timer()
            except Exception:
                pass
        if hasattr(win, "_apply_title_marquee_setting"):
            try:
                win._apply_title_marquee_setting()
            except Exception:
                pass

        _native_mode = bool(getattr(self, "_advanced_native_mode", False))
        settings["show_developer_options_in_menu"] = (
            False if _native_mode else self.advanced_show_dev.isChecked()
        )
        settings["show_experimental_options_in_advanced"] = self.advanced_show_experimental.isChecked()
        settings["show_free_memory_in_menu"] = self.advanced_show_free_memory_in_menu.isChecked()
        settings["unload_windows_when_closed"] = self.advanced_unload_windows.isChecked()
        http_cache_mode_before = str(settings.get("http_cache_mode", "disk") or "disk").strip().lower()
        http_cache_cap_before = int(settings.get("http_cache_cap_mb", 100) or 100)
        http_cache_use_custom_before = bool(settings.get("http_cache_use_custom_settings", False))
        settings["http_cache_mode"] = str(self.advanced_http_cache_mode.currentData() or "disk")
        settings["http_cache_cap_mb"] = max(16, min(1024, int(self.advanced_http_cache_cap_mb.value())))
        settings["http_cache_use_custom_settings"] = self.advanced_http_cache_use_custom.isChecked()
        disable_gpu_before = bool(settings.get("disable_gpu", False))
        graphics_safe_mode_before = bool(settings.get("graphics_safe_mode", False))
        settings["graphics_safe_mode"] = self.advanced_graphics_safe_mode.isChecked()
        if settings["graphics_safe_mode"]:
            settings["disable_gpu"] = True
        elif _native_mode:
            # Disable-GPU checkbox is hidden in native; preserve existing value unless Safe Mode forces it.
            settings["disable_gpu"] = bool(disable_gpu_before)
        else:
            settings["disable_gpu"] = self.advanced_disable_gpu.isChecked()
        js_heap_enabled_before = bool(settings.get("js_heap_cap_enabled", False))
        js_heap_mb_before = int(settings.get("js_heap_cap_mb", 3072))
        block_sales_feed_before = bool(settings.get("interceptor_block_sales_feed", True))
        login_allow_fraud_recaptcha_before = login_allow_fraud_recaptcha_from_settings(settings)
        settings["js_heap_cap_enabled"] = self.advanced_js_heap_cap.isChecked()
        settings["js_heap_cap_mb"] = max(512, min(8192, int(self.advanced_js_heap_cap_mb.value())))
        settings["prevent_switch_modes_while_url_loading"] = self.advanced_prevent_mode_switch_while_url_loading.isChecked()
        settings["wait_for_fan_account_on_url_change"] = self.advanced_wait_for_fan_account_on_url_change.isChecked()
        force_auth_restore_before = bool(settings.get("force_auth_restore_on_startup", False))
        settings["force_auth_restore_on_startup"] = (
            False if _native_mode else self.advanced_force_auth_restore_on_startup.isChecked()
        )
        settings["idle_pause_reclaim_enabled"] = self.advanced_idle_pause_reclaim_enabled.isChecked()
        settings["idle_pause_reclaim_minutes"] = max(
            1, min(240, int(self.advanced_idle_pause_reclaim_minutes.value()))
        )
        if _native_mode:
            # Preserve interceptor keys (controls hidden; not applicable to native playback).
            player_only_fp_changed = False
            block_sales_feed_changed = False
        else:
            if self.advanced_interceptor_player_only_test.isChecked():
                for key, value in PLAYER_ONLY_FP_BANDCAMP_SAFE.items():
                    settings[key] = bool(value)
            else:
                for key in PLAYER_ONLY_FP_SETTING_KEYS:
                    settings[key] = False
            sync_legacy_player_only_master(settings)
            settings["interceptor_block_sales_feed"] = self.advanced_interceptor_block_sales_feed.isChecked()
            player_only_fp_changed = any(
                bool(settings.get(key, False)) != bool(getattr(self, "_fp_settings_saved_state", {}).get(key, False))
                for key in PLAYER_ONLY_FP_SETTING_KEYS
            )
            block_sales_feed_changed = (
                bool(settings.get("interceptor_block_sales_feed", True)) != block_sales_feed_before
            )
        settings["login_allow_fraud_recaptcha"] = self.advanced_login_allow_fraud_recaptcha.isChecked()
        if hasattr(win, "_stop_idle_pause_reclaim_timer") and not settings.get("idle_pause_reclaim_enabled", False):
            win._stop_idle_pause_reclaim_timer()
        disable_gpu_changed = bool(settings.get("disable_gpu", False)) != disable_gpu_before
        graphics_safe_mode_changed = (
            bool(settings.get("graphics_safe_mode", False)) != graphics_safe_mode_before
        )
        http_cache_changed = (
            str(settings.get("http_cache_mode", "disk") or "disk").strip().lower() != http_cache_mode_before
            or int(settings.get("http_cache_cap_mb", 100) or 100) != http_cache_cap_before
            or bool(settings.get("http_cache_use_custom_settings", False)) != http_cache_use_custom_before
        )
        js_heap_changed = (
            bool(settings.get("js_heap_cap_enabled", False)) != js_heap_enabled_before
            or int(settings.get("js_heap_cap_mb", 3072)) != js_heap_mb_before
        )
        login_allow_fraud_recaptcha_changed = (
            login_allow_fraud_recaptcha_from_settings(settings)
            != login_allow_fraud_recaptcha_before
        )
        force_auth_restore_changed = bool(settings.get("force_auth_restore_on_startup", False)) != force_auth_restore_before
        if hasattr(win, "force_auth_restore_on_startup"):
            win.force_auth_restore_on_startup = settings["force_auth_restore_on_startup"]
        if getattr(win, "force_auth_restore_on_startup_action", None):
            win.force_auth_restore_on_startup_action.setChecked(settings["force_auth_restore_on_startup"])
        self._apply_developer_menu_visibility(win, settings.get("show_developer_options_in_menu", False))
        self._apply_free_memory_menu_visibility(win, settings.get("show_free_memory_in_menu", False))

        notif_widget = self.stack.widget(3)
        if isinstance(notif_widget, NotificationSettingsWidget):
            new_notif = notif_widget.get_settings()
            settings.update(new_notif)
            self._notif_saved_state = new_notif
            if hasattr(win, "track_notification") and win.track_notification:
                win.track_notification._update_position()

        shortcuts_widget = self.stack.widget(4)
        if isinstance(shortcuts_widget, KeyboardShortcutsWidget):
            new_shortcuts = shortcuts_widget.get_shortcuts()
            settings["keyboard_shortcuts"] = new_shortcuts
            settings.update(shortcuts_widget.get_global_hotkeys_settings())
            kbd = getattr(win, "keyboard_shortcuts", None)
            if kbd is not None:
                for shortcut in list(kbd.values()):
                    try:
                        shortcut.setParent(None)
                    except Exception:
                        pass
                kbd.clear()
            if hasattr(win, "setup_keyboard_shortcuts"):
                win.setup_keyboard_shortcuts()
            if hasattr(win, "_sync_global_hotkeys_helper"):
                win._sync_global_hotkeys_helper()

        # Nano Mode page (stack index 1)
        settings["nano_autohide_when_docked"] = self.nano_autohide_when_docked.isChecked()
        settings["nano_autohide_sensitivity"] = max(5, min(200, self.nano_sensitivity_slider.value()))
        settings["nano_autohide_delay_seconds"] = max(0.0, min(10.0, self.nano_delay_slider.value() / 2.0))
        settings["nano_autohide_indicator"] = self.nano_indicator_show.isChecked()
        settings["nano_autohide_indicator_width_mode"] = "player" if self.nano_indicator_width_combo.currentIndex() == 0 else "screen"
        effect_index = self.nano_effect_combo.currentIndex()
        settings["nano_autohide_indicator_breathing"] = ["off", "breathing", "static", "pulse"][effect_index]
        settings["nano_autohide_indicator_cycle_sec"] = max(0.4, min(4.0, self.nano_breathing_speed_slider.value() / 10.0))
        settings["nano_autohide_indicator_height"] = max(1, min(10, self.nano_thickness_slider.value()))
        _ti = self.nano_autohide_transition_combo.currentIndex()
        settings["nano_autohide_transition"] = (
            _NANO_AUTOHIDE_TRANSITION_ORDER[_ti]
            if 0 <= _ti < len(_NANO_AUTOHIDE_TRANSITION_ORDER)
            else "slide"
        )
        # Sync to nano window if it exists (same code path as nano context menu — avoids drift / double-toggle bugs)
        nano = getattr(win, "nano_player_window", None)
        if nano and hasattr(nano, "apply_autohide_policy_from_settings"):
            newly_on = bool(settings.get("nano_autohide_when_docked")) and not self._nano_saved_state.get(
                "nano_autohide_when_docked", False
            )
            nano.apply_autohide_policy_from_settings(
                newly_enabled_autohide=newly_on, source="settings_ok"
            )

        mark_settings_custom_if_diverged(settings)
        if hasattr(self, "general_performance_profile_combo"):
            self.general_performance_profile_combo.blockSignals(True)
            self.general_performance_profile_combo.setCurrentIndex(
                profile_combo_index(settings.get("performance_profile"))
            )
            self.general_performance_profile_combo.blockSignals(False)
        if hasattr(win, "apply_performance_profile_effects"):
            try:
                win.apply_performance_profile_effects(refresh_hq_art=False)
            except Exception:
                pass

        if hasattr(win, "save_settings"):
            win.save_settings()
        webengine_restart_needed = (
            disable_gpu_changed
            or graphics_safe_mode_changed
            or js_heap_changed
            or http_cache_changed
            or block_sales_feed_changed
            or login_allow_fraud_recaptcha_changed
            or player_only_fp_changed
        )
        if webengine_restart_needed or force_auth_restore_changed or single_instance_changed:
            parts = []
            if webengine_restart_needed:
                parts.append(
                    "A WebEngine startup/profile option was changed. A restart is required for it to take effect."
                )
            if force_auth_restore_changed:
                parts.append(
                    "Stay Logged In (auth restore on startup) was changed."
                )
            if single_instance_changed:
                parts.append(
                    "Only allow one app instance was changed."
                )
            if hasattr(win, "offer_restart_after_settings_change"):
                if win.offer_restart_after_settings_change(
                    self, reason_lines=parts, settings_dialog=self
                ):
                    return
            else:
                pos_fn = getattr(win, "_position_dialog_like_bandcamp_listen_limit", None)
                pos = pos_fn if callable(pos_fn) else None
                body = "\n\n".join(parts) + f"\n\nPlease restart {APP_DISPLAY_NAME} for the change to take effect."
                show_themed_headline_ok_dialog(
                    self,
                    "Restart Required",
                    body,
                    position_dialog=pos,
                )
        # Commit pending player-theme preview selection (if any) and apply once globally.
        theme_widget = self.stack.widget(2)
        had_theme_preview = bool(getattr(win, "_preview_palette", None))
        committed_pending_theme = False
        if isinstance(theme_widget, ThemePickerWidget):
            committed_pending_theme = theme_widget.apply_theme_selection_to_settings()
        force_full_theme_apply = bool(getattr(win, "_settings_ok_force_full_theme_apply", False))
        theme_edit_save_only_ok = (
            force_full_theme_apply and not had_theme_preview and not committed_pending_theme
        )
        needs_full_theme_apply = had_theme_preview or committed_pending_theme or force_full_theme_apply
        if needs_full_theme_apply:
            if theme_edit_save_only_ok:
                # Theme Edit Save already committed palette + deferred chrome; avoid duplicate full apply on OK.
                def _commit_theme_edit_save_then_close():
                    win._settings_ok_force_full_theme_apply = False
                    win._theme_edit_scoped_restore = False
                    win._preview_palette = None
                    if hasattr(win, "_apply_application_tooltip_stylesheet"):
                        win._apply_application_tooltip_stylesheet()
                    try:
                        if hasattr(self, "_hide_theme_loading_overlay"):
                            self._hide_theme_loading_overlay()
                    except RuntimeError:
                        pass
                    self._theme_saved_state = {
                        "theme": settings.get("theme", "dark"),
                        "custom_theme": settings.get("custom_theme", ""),
                        "custom_theme_folder": settings.get("custom_theme_folder", ""),
                    }
                    self.accept()

                QTimer.singleShot(0, _commit_theme_edit_save_then_close)
                return
            self._settings_ok_applying_theme = True
            if hasattr(self, "_show_theme_loading_overlay"):
                self._show_theme_loading_overlay("Applying...")
                # Let the overlay paint (and warm off-process handoff) before the heavy apply stalls Qt.
                for _ in range(3):
                    QApplication.processEvents()
            def _do_full_apply_then_close():
                win._settings_ok_force_full_theme_apply = False
                win._theme_edit_scoped_restore = False
                win._preview_palette = None
                # Guarantee full re-apply path (including deferred tail) even if palette compares equal.
                if hasattr(win, "_last_applied_palette"):
                    win._last_applied_palette = None
                if isinstance(theme_widget, ThemePickerWidget):
                    if settings.get("theme") == "album" and hasattr(win, "_hydrate_album_colors_for_url"):
                        wv = getattr(win, "web_view", None)
                        if wv is not None and wv.url():
                            try:
                                win._hydrate_album_colors_for_url(wv.url())
                            except Exception:
                                pass
                        if hasattr(win, "_sample_album_colors") and not getattr(win, "_album_colors", None):
                            try:
                                win._sample_album_colors()
                            except Exception:
                                pass
                    theme_widget.clear_player_theme_preview(reapply=True)
                else:
                    win._preview_palette = None
                    restyled = win.apply_theme() if hasattr(win, "apply_theme") else False
                    if hasattr(win, "_apply_theme_styles") and not restyled:
                        win._apply_theme_styles()
                # Persist committed player theme after pending selection is applied.
                if hasattr(win, "save_settings"):
                    win.save_settings()
                self._theme_saved_state = {
                    "theme": settings.get("theme", "dark"),
                    "custom_theme": settings.get("custom_theme", ""),
                    "custom_theme_folder": settings.get("custom_theme_folder", ""),
                }
                QTimer.singleShot(320, self._finish_settings_ok_theme_apply_and_close)

            QTimer.singleShot(0, _do_full_apply_then_close)
            return
        # Update saved nano state so Cancel (if dialog reopened) restores to this
        self._general_saved_state = {
            "autoplay": getattr(win, "autoplay", True),
            "autoplay_on_startup": getattr(win, "autoplay_on_startup", False),
            "continuous_playback": settings.get("continuous_playback", True),
            "resume_track_on_user_load": getattr(win, "resume_track_on_user_load", True),
            "album_track_title_marquee": bool(settings.get("album_track_title_marquee", True)),
            "album_track_title_marquee_speed": float(
                settings.get("album_track_title_marquee_speed", MARQUEE_SPEED_DEFAULT)
            ),
            "album_track_title_marquee_start_delay_sec": float(
                settings.get("album_track_title_marquee_start_delay_sec", MARQUEE_START_DELAY_DEFAULT)
            ),
            TOOLTIP_SHOW_DELAY_SETTING_KEY: resolve_tooltip_show_delay_ms(settings),
            "transparent_overlay": getattr(win, "transparent_overlay", True),
            "progress_bar_effect": settings.get("progress_bar_effect", "gradient"),
            "progress_bar_effect_cycle_sec": settings.get("progress_bar_effect_cycle_sec", 1.0),
            "now_playing_outline_animated": bool(settings.get("now_playing_outline_animated", False)),
        }
        self._nano_saved_state = {
            "nano_autohide_when_docked": settings["nano_autohide_when_docked"],
            "nano_autohide_sensitivity": settings["nano_autohide_sensitivity"],
            "nano_autohide_delay_seconds": settings["nano_autohide_delay_seconds"],
            "nano_autohide_indicator": settings["nano_autohide_indicator"],
            "nano_autohide_indicator_width_mode": settings["nano_autohide_indicator_width_mode"],
            "nano_autohide_indicator_breathing": settings["nano_autohide_indicator_breathing"],
            "nano_autohide_indicator_cycle_sec": settings["nano_autohide_indicator_cycle_sec"],
            "nano_autohide_indicator_height": settings["nano_autohide_indicator_height"],
            "nano_autohide_transition": settings["nano_autohide_transition"],
        }
        self._advanced_menu_saved_state = {
            "show_developer_options_in_menu": bool(settings.get("show_developer_options_in_menu", False)),
        }
        self.accept()

    def _restore_theme_to_saved(self):
        """Restore player theme from dialog-open snapshot and clear any preview palette (on Cancel)."""
        win = self.parent_window
        settings = getattr(win, "settings", None) or {}
        saved = getattr(self, "_theme_saved_state", None) or {}
        logger.debug(
            "[Theme preview] cancel_restore begin saved_theme=%s saved_custom=%s saved_folder=%s current_theme=%s current_custom=%s current_folder=%s has_preview=%s",
            saved.get("theme", "<none>"),
            saved.get("custom_theme", ""),
            saved.get("custom_theme_folder", ""),
            settings.get("theme", "<none>"),
            settings.get("custom_theme", ""),
            settings.get("custom_theme_folder", ""),
            bool(getattr(win, "_preview_palette", None)),
        )
        settings["theme"] = saved.get("theme", settings.get("theme", "dark"))
        settings["custom_theme"] = saved.get("custom_theme", settings.get("custom_theme", ""))
        settings["custom_theme_folder"] = saved.get("custom_theme_folder", settings.get("custom_theme_folder", ""))
        theme_widget = None
        try:
            stack = getattr(self, "stack", None)
            if stack is not None:
                theme_widget = stack.widget(2)
        except RuntimeError:
            # Dialog widgets may already be torn down during close in some image-viewer paths.
            theme_widget = None
        if isinstance(theme_widget, ThemePickerWidget):
            logger.debug(
                "[Theme preview] cancel_restore theme_widget pending=%s",
                getattr(theme_widget, "_pending_theme_selection", None),
            )
            theme_widget.clear_player_theme_preview(reapply=False)
        if hasattr(win, "_preview_palette"):
            win._preview_palette = None
        # Force a real repaint path on cancel restore even if palette comparisons would otherwise short-circuit.
        if hasattr(win, "_last_applied_palette"):
            win._last_applied_palette = None
        restyled = win.apply_theme() if hasattr(win, "apply_theme") else False
        if hasattr(win, "_apply_theme_styles") and not restyled:
            win._apply_theme_styles()
        logger.debug(
            "[Theme preview] cancel_restore applied restyled=%s final_theme=%s final_custom=%s final_folder=%s has_preview=%s",
            restyled,
            settings.get("theme", "<none>"),
            settings.get("custom_theme", ""),
            settings.get("custom_theme_folder", ""),
            bool(getattr(win, "_preview_palette", None)),
        )
        if isinstance(theme_widget, ThemePickerWidget):
            theme_widget._update_check_marks(
                settings.get("theme", "dark"),
                settings.get("custom_theme", "") or "",
                settings.get("custom_theme_folder", "") or "",
            )
        if hasattr(self, "_apply_theme_styles"):
            try:
                self._apply_theme_styles()
            except Exception:
                # Dialog widgets can already be deleted in image-viewer close races.
                pass

    def _apply_nano_preview(self):
        """Live preview: mirror Nano page into win.settings and apply the same autohide path as OK (reveals nano when autohide is turned off)."""
        win = self.parent_window
        nano = getattr(win, "nano_player_window", None)
        if not nano or not hasattr(nano, "apply_autohide_policy_from_settings"):
            return
        settings = getattr(win, "settings", None)
        if settings is None:
            return
        prev_autohide = bool(settings.get("nano_autohide_when_docked", False))
        settings["nano_autohide_when_docked"] = self.nano_autohide_when_docked.isChecked()
        settings["nano_autohide_sensitivity"] = max(5, min(200, self.nano_sensitivity_slider.value()))
        settings["nano_autohide_delay_seconds"] = max(0.0, min(10.0, self.nano_delay_slider.value() / 2.0))
        _ti = self.nano_autohide_transition_combo.currentIndex()
        settings["nano_autohide_transition"] = (
            _NANO_AUTOHIDE_TRANSITION_ORDER[_ti]
            if 0 <= _ti < len(_NANO_AUTOHIDE_TRANSITION_ORDER)
            else "fade"
        )
        settings["nano_autohide_indicator"] = self.nano_indicator_show.isChecked()
        settings["nano_autohide_indicator_width_mode"] = "player" if self.nano_indicator_width_combo.currentIndex() == 0 else "screen"
        effect_index = self.nano_effect_combo.currentIndex()
        settings["nano_autohide_indicator_breathing"] = ["off", "breathing", "static", "pulse"][effect_index]
        settings["nano_autohide_indicator_cycle_sec"] = max(0.4, min(4.0, self.nano_breathing_speed_slider.value() / 10.0))
        settings["nano_autohide_indicator_height"] = max(1, min(10, self.nano_thickness_slider.value()))
        nano_on = bool(settings["nano_autohide_when_docked"])
        newly_enabled = nano_on and not prev_autohide
        nano.apply_autohide_policy_from_settings(
            newly_enabled_autohide=newly_enabled, source="settings_preview"
        )

    def sync_nano_widgets_from_parent_settings(self):
        """Refresh Nano page controls from parent_window.settings (e.g. context menu changed autohide while dialog is open)."""
        win = self.parent_window
        settings = getattr(win, "settings", None) or {}
        self.nano_autohide_when_docked.blockSignals(True)
        self.nano_autohide_when_docked.setChecked(bool(settings.get("nano_autohide_when_docked", False)))
        self.nano_autohide_when_docked.blockSignals(False)
        self.nano_autohide_transition_combo.blockSignals(True)
        self.nano_autohide_transition_combo.setCurrentIndex(
            _nano_autohide_transition_combo_index(settings.get("nano_autohide_transition", "fade"))
        )
        self.nano_autohide_transition_combo.blockSignals(False)
        self._update_nano_autohide_dependent_widgets()
        sens = max(5, min(200, int(settings.get("nano_autohide_sensitivity", 10))))
        self.nano_sensitivity_slider.blockSignals(True)
        self.nano_sensitivity_slider.setValue(sens)
        self.nano_sensitivity_slider.blockSignals(False)
        self.nano_sensitivity_value_label.setText(f"{sens} px")
        try:
            delay_secs = max(0.0, min(10.0, float(settings.get("nano_autohide_delay_seconds", 1.0))))
        except (TypeError, ValueError):
            delay_secs = 1.0
        self.nano_delay_slider.blockSignals(True)
        self.nano_delay_slider.setValue(int(round(delay_secs * 2)))
        self.nano_delay_slider.blockSignals(False)
        self.nano_delay_value_label.setText(f"{delay_secs:.1f} s")
        self.nano_indicator_show.blockSignals(True)
        self.nano_indicator_show.setChecked(bool(settings.get("nano_autohide_indicator", True)))
        self.nano_indicator_show.blockSignals(False)
        width_mode = str(settings.get("nano_autohide_indicator_width_mode", "player") or "player").strip().lower()
        if width_mode not in ("player", "screen"):
            width_mode = "player"
        self.nano_indicator_width_combo.blockSignals(True)
        self.nano_indicator_width_combo.setCurrentIndex(0 if width_mode == "player" else 1)
        self.nano_indicator_width_combo.blockSignals(False)
        breath = settings.get("nano_autohide_indicator_breathing", "breathing")
        self.nano_effect_combo.blockSignals(True)
        if breath in ("off", "breathing", "static", "pulse"):
            self.nano_effect_combo.setCurrentIndex(["off", "breathing", "static", "pulse"].index(breath))
        else:
            self.nano_effect_combo.setCurrentIndex(1)
        self.nano_effect_combo.blockSignals(False)
        try:
            nano_cycle = max(0.4, min(4.0, float(settings.get("nano_autohide_indicator_cycle_sec", 1.0))))
        except (TypeError, ValueError):
            nano_cycle = 1.0
        self.nano_breathing_speed_slider.blockSignals(True)
        self.nano_breathing_speed_slider.setValue(int(round(nano_cycle * 10.0)))
        self.nano_breathing_speed_slider.blockSignals(False)
        self.nano_breathing_speed_value_label.setText(f"{nano_cycle:.1f} s")
        th = max(1, min(10, int(settings.get("nano_autohide_indicator_height", 5))))
        self.nano_thickness_slider.blockSignals(True)
        self.nano_thickness_slider.setValue(th)
        self.nano_thickness_slider.blockSignals(False)
        self.nano_thickness_value_label.setText(f"{th} px")

    def _maybe_mark_performance_profile_custom(self, *_args) -> None:
        if getattr(self, "_applying_performance_profile", False):
            return
        combo = getattr(self, "general_performance_profile_combo", None)
        if combo is None:
            return
        if combo.currentData() == PROFILE_CUSTOM:
            return
        win = self.parent_window
        settings = getattr(win, "settings", None) or {}
        settings["performance_profile"] = PROFILE_CUSTOM
        combo.blockSignals(True)
        combo.setCurrentIndex(profile_combo_index(PROFILE_CUSTOM))
        combo.blockSignals(False)

    def _sync_general_widgets_from_profile_settings(self) -> None:
        win = self.parent_window
        settings = getattr(win, "settings", None) or {}
        eff = str(settings.get("progress_bar_effect", "gradient") or "gradient").strip().lower()
        if hasattr(self, "general_progress_effect_combo"):
            self.general_progress_effect_combo.blockSignals(True)
            self.general_progress_effect_combo.setCurrentIndex(
                {"off": 0, "gradient": 1, "pulse": 2, "pulse_gradient": 3}.get(eff, 1)
            )
            self.general_progress_effect_combo.blockSignals(False)
        if hasattr(self, "general_title_marquee"):
            self.general_title_marquee.blockSignals(True)
            self.general_title_marquee.setChecked(bool(settings.get("album_track_title_marquee", True)))
            self.general_title_marquee.blockSignals(False)
        if hasattr(self, "advanced_bandcamp_hq_art_viewer"):
            self.advanced_bandcamp_hq_art_viewer.blockSignals(True)
            self.advanced_bandcamp_hq_art_viewer.setChecked(
                bool(settings.get("bandcamp_hq_art_in_viewer_and_lightboxes", True))
            )
            self.advanced_bandcamp_hq_art_viewer.blockSignals(False)
        self._update_progress_effect_dependent_widgets()
        self._update_title_marquee_dependent_widgets()

    def _sync_nano_widgets_from_profile_settings(self) -> None:
        if not hasattr(self, "nano_effect_combo"):
            return
        settings = getattr(self.parent_window, "settings", None) or {}
        breath = settings.get("nano_autohide_indicator_breathing", "breathing")
        self.nano_effect_combo.blockSignals(True)
        if breath in ("off", "breathing", "static", "pulse"):
            self.nano_effect_combo.setCurrentIndex(
                ["off", "breathing", "static", "pulse"].index(breath)
            )
        else:
            self.nano_effect_combo.setCurrentIndex(1)
        self.nano_effect_combo.blockSignals(False)

    def _on_performance_profile_changed(self, index: int) -> None:
        if getattr(self, "_applying_performance_profile", False):
            return
        combo = getattr(self, "general_performance_profile_combo", None)
        if combo is None:
            return
        profile_id = combo.itemData(index)
        if not profile_id or profile_id == PROFILE_CUSTOM:
            return
        win = self.parent_window
        settings = getattr(win, "settings", None) or {}
        self._applying_performance_profile = True
        try:
            apply_profile_to_settings(settings, str(profile_id))
            self._sync_general_widgets_from_profile_settings()
            self._sync_nano_widgets_from_profile_settings()
            self._apply_general_preview()
            if hasattr(win, "apply_performance_profile_effects"):
                win.apply_performance_profile_effects()
        finally:
            self._applying_performance_profile = False

    def _polish_performance_profile_row(self) -> None:
        """After first show, re-assert min widths / geometry so the profile combo isn't squashed."""
        combo = getattr(self, "general_performance_profile_combo", None)
        btn = getattr(self, "general_performance_profile_default_btn", None)
        try:
            if combo is not None:
                combo.setMinimumWidth(max(combo.minimumWidth(), int(combo.sizeHint().width())))
                combo.updateGeometry()
                if hasattr(combo, "_update_trigger_text"):
                    combo._update_trigger_text()
            if btn is not None:
                btn.setMinimumWidth(max(btn.minimumWidth(), int(btn.sizeHint().width()), 72))
                btn.updateGeometry()
        except Exception:
            pass

    def _reset_performance_profile_to_default(self) -> None:
        combo = getattr(self, "general_performance_profile_combo", None)
        if combo is None:
            return
        combo.setCurrentIndex(profile_combo_index(PROFILE_BALANCED))

    def _update_progress_effect_dependent_widgets(self):
        """Keep the speed slider/default always adjustable regardless of effect.

        Greying these out for non-animated effects (Static/Gradient) confused users, so the controls
        stay active; the saved cycle value simply has no visible effect until an animated effect is
        chosen.
        """
        if hasattr(self, "general_progress_speed_slider"):
            self.general_progress_speed_slider.setEnabled(True)
        if hasattr(self, "general_progress_speed_value_label"):
            self.general_progress_speed_value_label.setEnabled(True)
        if hasattr(self, "general_progress_speed_default_btn"):
            self.general_progress_speed_default_btn.setEnabled(True)

    def _update_title_marquee_dependent_widgets(self):
        """Enable marquee controls only when title scrolling is on."""
        enabled = (
            hasattr(self, "general_title_marquee")
            and self.general_title_marquee.isChecked()
        )
        for attr in (
            "general_title_marquee_speed_slider",
            "general_title_marquee_speed_value_label",
            "general_title_marquee_start_delay_slider",
            "general_title_marquee_start_delay_label",
            "general_title_marquee_default_btn",
        ):
            w = getattr(self, attr, None)
            if w is not None:
                w.setEnabled(enabled)

    def _marquee_delay_slider_sec(self, slider) -> float:
        return max(0.0, min(2.0, slider.value() / 20.0))

    def _open_application_root_folder(self) -> None:
        """Reveal the install/app-data root (settings, Themes, Playlists, Logs) in Explorer."""
        try:
            root = None
            win = self.parent_window
            settings_file = getattr(win, "settings_file", None) if win is not None else None
            if settings_file:
                root = Path(settings_file).resolve().parent
            if root is None or not root.is_dir():
                root = Path(__file__).resolve().parent.parent
            if root.is_dir():
                QDesktopServices.openUrl(QUrl.fromLocalFile(str(root)))
            else:
                show_themed_small_ok_dialog(self, "Application Folder", "Application folder not found.")
        except Exception as e:
            show_themed_small_ok_dialog(self, "Application Folder", f"Could not open folder: {e}")

    def _apply_general_preview(self):
        """Live-preview selected General settings without persisting to disk."""
        win = self.parent_window
        settings = getattr(win, "settings", {}) or {}
        win.autoplay = self.general_autoplay.isChecked()
        win.autoplay_on_startup = self.general_autoplay_startup.isChecked()
        win.continuous_playback = self.general_continuous_playback.isChecked()
        settings["continuous_playback"] = win.continuous_playback
        win.resume_track_on_user_load = self.general_resume_track.isChecked()
        win.transparent_overlay = self.general_transparent_overlay.isChecked()
        _progress_effect_idx = self.general_progress_effect_combo.currentIndex()
        settings["progress_bar_effect"] = ("off", "gradient", "pulse", "pulse_gradient")[_progress_effect_idx] if _progress_effect_idx in (0, 1, 2, 3) else "off"
        settings["progress_bar_effect_cycle_sec"] = max(0.6, min(3.6, self.general_progress_speed_slider.value() / 10.0))
        settings["now_playing_outline_animated"] = self.general_now_playing_outline_animated.isChecked()
        settings["album_track_title_marquee"] = self.general_title_marquee.isChecked()
        settings["album_track_title_marquee_speed"] = max(
            0.4, min(3.0, self.general_title_marquee_speed_slider.value() / 10.0)
        )
        settings["album_track_title_marquee_start_delay_sec"] = self._marquee_delay_slider_sec(
            self.general_title_marquee_start_delay_slider
        )
        settings[TOOLTIP_SHOW_DELAY_SETTING_KEY] = slider_to_ms(
            self.general_tooltip_delay_slider.value()
        )
        try:
            apply_tooltip_show_delay(win)
        except Exception:
            pass
        if getattr(win, "autoplay_action", None):
            win.autoplay_action.setChecked(win.autoplay)
        if getattr(win, "autoplay_on_startup_action", None):
            win.autoplay_on_startup_action.setChecked(win.autoplay_on_startup)
        if getattr(win, "resume_track_on_user_load_action", None):
            win.resume_track_on_user_load_action.setChecked(win.resume_track_on_user_load)
        if getattr(win, "transparent_overlay_action", None):
            win.transparent_overlay_action.setChecked(win.transparent_overlay)
        if hasattr(win, "_apply_title_marquee_setting"):
            try:
                win._apply_title_marquee_setting()
            except Exception:
                pass
        for widget_attr in ("regular_player_widget", "mini_player_widget", "micro_player_widget"):
            w = getattr(win, widget_attr, None)
            if w and hasattr(w, "_sync_progress_effect_from_settings"):
                try:
                    w._sync_progress_effect_from_settings(force_refresh=True)
                except Exception:
                    pass
        nano = getattr(win, "nano_player_window", None)
        if nano and hasattr(nano, "_sync_progress_effect_from_settings"):
            try:
                nano._sync_progress_effect_from_settings(force_refresh=True)
            except Exception:
                pass
        if hasattr(win, "_sync_now_playing_outline_timer"):
            try:
                win._sync_now_playing_outline_timer()
            except Exception:
                pass

    def _restore_general_to_saved(self):
        """Restore General live-previewed settings/state to dialog-open snapshot (on Cancel)."""
        s = getattr(self, "_general_saved_state", None) or {}
        self.general_autoplay_startup.blockSignals(True)
        self.general_autoplay_startup.setChecked(bool(s.get("autoplay_on_startup", False)))
        self.general_autoplay_startup.blockSignals(False)
        self.general_autoplay.blockSignals(True)
        self.general_autoplay.setChecked(bool(s.get("autoplay", True)))
        self.general_autoplay.blockSignals(False)
        self.general_continuous_playback.blockSignals(True)
        self.general_continuous_playback.setChecked(bool(s.get("continuous_playback", True)))
        self.general_continuous_playback.blockSignals(False)
        self.general_resume_track.blockSignals(True)
        self.general_resume_track.setChecked(bool(s.get("resume_track_on_user_load", True)))
        self.general_resume_track.blockSignals(False)
        self.general_transparent_overlay.blockSignals(True)
        self.general_transparent_overlay.setChecked(bool(s.get("transparent_overlay", True)))
        self.general_transparent_overlay.blockSignals(False)
        if hasattr(self, "general_performance_profile_combo"):
            self.general_performance_profile_combo.blockSignals(True)
            self.general_performance_profile_combo.setCurrentIndex(
                profile_combo_index(s.get("performance_profile"))
            )
            self.general_performance_profile_combo.blockSignals(False)
        self.general_progress_effect_combo.blockSignals(True)
        eff = str(s.get("progress_bar_effect", "gradient") or "gradient").strip().lower()
        self.general_progress_effect_combo.setCurrentIndex({"off": 0, "gradient": 1, "pulse": 2, "pulse_gradient": 3}.get(eff, 0))
        self.general_progress_effect_combo.blockSignals(False)
        self.general_progress_speed_slider.blockSignals(True)
        cycle = max(0.6, min(3.6, float(s.get("progress_bar_effect_cycle_sec", 1.0))))
        self.general_progress_speed_slider.setValue(int(round(cycle * 10.0)))
        self.general_progress_speed_slider.blockSignals(False)
        if hasattr(self, "general_progress_speed_value_label"):
            self.general_progress_speed_value_label.setText(f"{cycle:.1f}s")
        self._update_progress_effect_dependent_widgets()
        if hasattr(self, "general_now_playing_outline_animated"):
            self.general_now_playing_outline_animated.blockSignals(True)
            self.general_now_playing_outline_animated.setChecked(bool(s.get("now_playing_outline_animated", False)))
            self.general_now_playing_outline_animated.blockSignals(False)
        if hasattr(self, "general_title_marquee"):
            self.general_title_marquee.blockSignals(True)
            self.general_title_marquee.setChecked(bool(s.get("album_track_title_marquee", True)))
            self.general_title_marquee.blockSignals(False)
        if hasattr(self, "general_title_marquee_speed_slider"):
            try:
                _ms = float(s.get("album_track_title_marquee_speed", MARQUEE_SPEED_DEFAULT))
            except (TypeError, ValueError):
                _ms = MARQUEE_SPEED_DEFAULT
            _ms = max(0.4, min(3.0, _ms))
            self.general_title_marquee_speed_slider.blockSignals(True)
            self.general_title_marquee_speed_slider.setValue(int(round(_ms * 10.0)))
            self.general_title_marquee_speed_slider.blockSignals(False)
            if hasattr(self, "general_title_marquee_speed_value_label"):
                self.general_title_marquee_speed_value_label.setText(f"{_ms:.1f}×")
        if hasattr(self, "general_title_marquee_start_delay_slider"):
            try:
                _mstart = max(
                    0.0,
                    min(2.0, float(s.get("album_track_title_marquee_start_delay_sec", MARQUEE_START_DELAY_DEFAULT))),
                )
            except (TypeError, ValueError):
                _mstart = MARQUEE_START_DELAY_DEFAULT
            self.general_title_marquee_start_delay_slider.blockSignals(True)
            self.general_title_marquee_start_delay_slider.setValue(int(round(_mstart * 20.0)))
            self.general_title_marquee_start_delay_slider.blockSignals(False)
            if hasattr(self, "general_title_marquee_start_delay_label"):
                self.general_title_marquee_start_delay_label.setText(f"{_mstart:.2f}s")
        if hasattr(self, "general_tooltip_delay_slider"):
            try:
                _tt = int(s.get(TOOLTIP_SHOW_DELAY_SETTING_KEY, tooltip_show_delay_default_ms()))
            except (TypeError, ValueError):
                _tt = tooltip_show_delay_default_ms()
            _tt = max(0, min(3000, _tt))
            self.general_tooltip_delay_slider.blockSignals(True)
            self.general_tooltip_delay_slider.setValue(ms_to_slider(_tt))
            self.general_tooltip_delay_slider.blockSignals(False)
            if hasattr(self, "general_tooltip_delay_label"):
                self.general_tooltip_delay_label.setText(tooltip_delay_label(_tt))
        self._update_title_marquee_dependent_widgets()
        win = self.parent_window
        settings = getattr(win, "settings", {}) or {}
        win.autoplay = bool(s.get("autoplay", True))
        win.autoplay_on_startup = bool(s.get("autoplay_on_startup", False))
        win.continuous_playback = bool(s.get("continuous_playback", True))
        settings["continuous_playback"] = win.continuous_playback
        win.resume_track_on_user_load = bool(s.get("resume_track_on_user_load", True))
        win.transparent_overlay = bool(s.get("transparent_overlay", True))
        settings["progress_bar_effect"] = eff if eff in ("off", "gradient", "pulse", "pulse_gradient") else "off"
        settings["progress_bar_effect_cycle_sec"] = cycle
        settings["now_playing_outline_animated"] = bool(s.get("now_playing_outline_animated", False))
        settings["album_track_title_marquee"] = bool(s.get("album_track_title_marquee", True))
        try:
            settings["album_track_title_marquee_speed"] = max(
                0.4, min(3.0, float(s.get("album_track_title_marquee_speed", MARQUEE_SPEED_DEFAULT)))
            )
        except (TypeError, ValueError):
            settings["album_track_title_marquee_speed"] = MARQUEE_SPEED_DEFAULT
        try:
            settings["album_track_title_marquee_start_delay_sec"] = max(
                0.0,
                min(2.0, float(s.get("album_track_title_marquee_start_delay_sec", MARQUEE_START_DELAY_DEFAULT))),
            )
        except (TypeError, ValueError):
            settings["album_track_title_marquee_start_delay_sec"] = MARQUEE_START_DELAY_DEFAULT
        try:
            settings[TOOLTIP_SHOW_DELAY_SETTING_KEY] = max(
                0,
                min(3000, int(s.get(TOOLTIP_SHOW_DELAY_SETTING_KEY, tooltip_show_delay_default_ms()))),
            )
        except (TypeError, ValueError):
            settings[TOOLTIP_SHOW_DELAY_SETTING_KEY] = tooltip_show_delay_default_ms()
        try:
            apply_tooltip_show_delay(win)
        except Exception:
            pass
        if getattr(win, "autoplay_action", None):
            win.autoplay_action.setChecked(win.autoplay)
        if getattr(win, "autoplay_on_startup_action", None):
            win.autoplay_on_startup_action.setChecked(win.autoplay_on_startup)
        if getattr(win, "resume_track_on_user_load_action", None):
            win.resume_track_on_user_load_action.setChecked(win.resume_track_on_user_load)
        if getattr(win, "transparent_overlay_action", None):
            win.transparent_overlay_action.setChecked(win.transparent_overlay)
        for widget_attr in ("regular_player_widget", "mini_player_widget", "micro_player_widget"):
            w = getattr(win, widget_attr, None)
            if w and hasattr(w, "_sync_progress_effect_from_settings"):
                try:
                    w._sync_progress_effect_from_settings(force_refresh=True)
                except Exception:
                    pass
        nano = getattr(win, "nano_player_window", None)
        if nano and hasattr(nano, "_sync_progress_effect_from_settings"):
            try:
                nano._sync_progress_effect_from_settings(force_refresh=True)
            except Exception:
                pass
        if hasattr(win, "_sync_now_playing_outline_timer"):
            try:
                win._sync_now_playing_outline_timer()
            except Exception:
                pass
        if hasattr(win, "_apply_title_marquee_setting"):
            try:
                win._apply_title_marquee_setting()
            except Exception:
                pass

    def _update_nano_autohide_dependent_widgets(self):
        """Enable transition choice only when autohide when docked is on."""
        if hasattr(self, "nano_autohide_transition_combo"):
            self.nano_autohide_transition_combo.setEnabled(self.nano_autohide_when_docked.isChecked())

    def _restore_nano_to_saved(self):
        """Restore Nano Mode page widgets and nano window to _nano_saved_state (on Cancel)."""
        s = self._nano_saved_state
        self.nano_autohide_when_docked.blockSignals(True)
        self.nano_autohide_when_docked.setChecked(s["nano_autohide_when_docked"])
        self.nano_autohide_when_docked.blockSignals(False)
        self.nano_autohide_transition_combo.blockSignals(True)
        self.nano_autohide_transition_combo.setCurrentIndex(
            _nano_autohide_transition_combo_index(s.get("nano_autohide_transition", "slide"))
        )
        self.nano_autohide_transition_combo.blockSignals(False)
        self._update_nano_autohide_dependent_widgets()
        self.nano_sensitivity_slider.blockSignals(True)
        self.nano_sensitivity_slider.setValue(s["nano_autohide_sensitivity"])
        self.nano_sensitivity_slider.blockSignals(False)
        self.nano_sensitivity_value_label.setText(f"{s['nano_autohide_sensitivity']} px")
        self.nano_delay_slider.blockSignals(True)
        self.nano_delay_slider.setValue(int(round(s["nano_autohide_delay_seconds"] * 2)))
        self.nano_delay_slider.blockSignals(False)
        self.nano_delay_value_label.setText(f"{s['nano_autohide_delay_seconds']:.1f} s")
        self.nano_indicator_show.blockSignals(True)
        self.nano_indicator_show.setChecked(s["nano_autohide_indicator"])
        self.nano_indicator_show.blockSignals(False)
        self.nano_indicator_width_combo.blockSignals(True)
        width_mode = s.get("nano_autohide_indicator_width_mode", "player")
        self.nano_indicator_width_combo.setCurrentIndex(0 if width_mode == "player" else 1)
        self.nano_indicator_width_combo.blockSignals(False)
        self.nano_effect_combo.blockSignals(True)
        idx = ["off", "breathing", "static", "pulse"].index(s["nano_autohide_indicator_breathing"]) if s["nano_autohide_indicator_breathing"] in ("off", "breathing", "static", "pulse") else 1
        self.nano_effect_combo.setCurrentIndex(idx)
        self.nano_effect_combo.blockSignals(False)
        self.nano_breathing_speed_slider.blockSignals(True)
        nano_cycle = max(0.4, min(4.0, float(s.get("nano_autohide_indicator_cycle_sec", 1.0))))
        self.nano_breathing_speed_slider.setValue(int(round(nano_cycle * 10.0)))
        self.nano_breathing_speed_slider.blockSignals(False)
        self.nano_breathing_speed_value_label.setText(f"{nano_cycle:.1f} s")
        self.nano_thickness_slider.blockSignals(True)
        self.nano_thickness_slider.setValue(s["nano_autohide_indicator_height"])
        self.nano_thickness_slider.blockSignals(False)
        self.nano_thickness_value_label.setText(f"{s['nano_autohide_indicator_height']} px")
        # Push saved state to nano window
        win = self.parent_window
        nano = getattr(win, "nano_player_window", None)
        if nano and hasattr(nano, "nano_autohide_when_docked"):
            nano.nano_autohide_when_docked = s["nano_autohide_when_docked"]
            nano.nano_autohide_sensitivity = s["nano_autohide_sensitivity"]
            nano.nano_autohide_delay_seconds = s["nano_autohide_delay_seconds"]
            nano.nano_autohide_transition = _normalize_nano_autohide_transition(
                s.get("nano_autohide_transition", "fade")
            )
            nano.nano_autohide_indicator = s["nano_autohide_indicator"]
            width_mode = s.get("nano_autohide_indicator_width_mode", "player")
            nano.nano_autohide_indicator_width_mode = width_mode if width_mode in ("player", "screen") else "player"
            nano.nano_autohide_indicator_breathing = s["nano_autohide_indicator_breathing"]
            nano.nano_autohide_indicator_cycle_sec = nano_cycle
            nano.nano_autohide_indicator_height = s["nano_autohide_indicator_height"]
            if hasattr(nano, "_update_autohide_hover_area"):
                nano._update_autohide_hover_area()
            if hasattr(nano, "_autohide_sliver") and nano._autohide_sliver:
                nano._autohide_sliver.set_animation_mode(nano.nano_autohide_indicator_breathing)
                nano._autohide_sliver.set_height(nano.nano_autohide_indicator_height)
            if not nano.nano_autohide_indicator and hasattr(nano, "_autohide_sliver") and nano._autohide_sliver:
                nano._autohide_sliver.hide_sliver()
            if s["nano_autohide_when_docked"] and nano._docked_edge and hasattr(nano, "_autohide_timer"):
                nano._autohide_timer.start()
            elif hasattr(nano, "_autohide_timer"):
                nano._autohide_timer.stop()

    def _apply_notif_preview(self):
        """Push current Notifications page values to settings and notification (live preview; no save)."""
        notif_widget = self.stack.widget(3)
        if not isinstance(notif_widget, NotificationSettingsWidget):
            return
        win = self.parent_window
        new_notif = notif_widget.get_settings()
        for k, v in new_notif.items():
            win.settings[k] = v
        if hasattr(win, "track_notification") and win.track_notification:
            win.track_notification._update_position()
            if hasattr(win.track_notification, "restart_dismiss_timer_if_visible"):
                win.track_notification.restart_dismiss_timer_if_visible()

    def _restore_notif_to_saved(self):
        """Restore Notifications page widgets and in-memory settings to _notif_saved_state (on Cancel)."""
        notif_widget = self.stack.widget(3)
        if not isinstance(notif_widget, NotificationSettingsWidget):
            return
        s = self._notif_saved_state
        notif_widget.set_state(s)
        win = self.parent_window
        for k, v in s.items():
            win.settings[k] = v
        if hasattr(win, "track_notification") and win.track_notification:
            win.track_notification._update_position()
            if hasattr(win.track_notification, "restart_dismiss_timer_if_visible"):
                win.track_notification.restart_dismiss_timer_if_visible()

    def _cancel_general_is_dirty(self):
        """True if General tab live-preview differs from dialog-open snapshot."""
        s = getattr(self, "_general_saved_state", None) or {}
        if self.general_autoplay_startup.isChecked() != bool(s.get("autoplay_on_startup", False)):
            return True
        if self.general_autoplay.isChecked() != bool(s.get("autoplay", True)):
            return True
        if self.general_continuous_playback.isChecked() != bool(s.get("continuous_playback", True)):
            return True
        if self.general_resume_track.isChecked() != bool(s.get("resume_track_on_user_load", True)):
            return True
        if self.general_transparent_overlay.isChecked() != bool(s.get("transparent_overlay", True)):
            return True
        if hasattr(self, "general_performance_profile_combo"):
            cur_pid = self.general_performance_profile_combo.currentData()
            saved_pid = str(s.get("performance_profile", "balanced") or "balanced")
            if str(cur_pid or PROFILE_CUSTOM) != saved_pid:
                return True
        eff_idx = self.general_progress_effect_combo.currentIndex()
        eff = ("off", "gradient", "pulse", "pulse_gradient")[eff_idx] if eff_idx in (0, 1, 2, 3) else "off"
        seff = str(s.get("progress_bar_effect", "gradient") or "gradient").strip().lower()
        if seff not in ("off", "gradient", "pulse", "pulse_gradient"):
            seff = "gradient"
        if eff != seff:
            return True
        cycle = max(0.6, min(3.6, self.general_progress_speed_slider.value() / 10.0))
        scycle = float(s.get("progress_bar_effect_cycle_sec", 1.0))
        if abs(cycle - scycle) > 1e-5:
            return True
        if hasattr(self, "general_now_playing_outline_animated"):
            if self.general_now_playing_outline_animated.isChecked() != bool(s.get("now_playing_outline_animated", False)):
                return True
        if hasattr(self, "general_title_marquee"):
            if self.general_title_marquee.isChecked() != bool(s.get("album_track_title_marquee", True)):
                return True
        if hasattr(self, "general_title_marquee_speed_slider"):
            mspeed = max(0.4, min(3.0, self.general_title_marquee_speed_slider.value() / 10.0))
            try:
                smspeed = float(s.get("album_track_title_marquee_speed", MARQUEE_SPEED_DEFAULT))
            except (TypeError, ValueError):
                smspeed = MARQUEE_SPEED_DEFAULT
            smspeed = max(0.4, min(3.0, smspeed))
            if abs(mspeed - smspeed) > 1e-5:
                return True
        if hasattr(self, "general_title_marquee_start_delay_slider"):
            mdelay = self._marquee_delay_slider_sec(self.general_title_marquee_start_delay_slider)
            try:
                smdelay = max(
                    0.0,
                    min(2.0, float(s.get("album_track_title_marquee_start_delay_sec", MARQUEE_START_DELAY_DEFAULT))),
                )
            except (TypeError, ValueError):
                smdelay = MARQUEE_START_DELAY_DEFAULT
            if abs(mdelay - smdelay) > 1e-5:
                return True
        if hasattr(self, "general_tooltip_delay_slider"):
            cur_tt = slider_to_ms(self.general_tooltip_delay_slider.value())
            try:
                saved_tt = int(s.get(TOOLTIP_SHOW_DELAY_SETTING_KEY, tooltip_show_delay_default_ms()))
            except (TypeError, ValueError):
                saved_tt = tooltip_show_delay_default_ms()
            if cur_tt != max(0, min(3000, saved_tt)):
                return True
        return False

    def _cancel_notif_is_dirty(self):
        notif_widget = self.stack.widget(3)
        if not isinstance(notif_widget, NotificationSettingsWidget):
            return False
        return notif_widget.get_settings() != (getattr(self, "_notif_saved_state", None) or {})

    def _cancel_nano_is_dirty(self):
        s = getattr(self, "_nano_saved_state", None)
        if not s:
            return False
        _ti = self.nano_autohide_transition_combo.currentIndex()
        trans = (
            _NANO_AUTOHIDE_TRANSITION_ORDER[_ti]
            if 0 <= _ti < len(_NANO_AUTOHIDE_TRANSITION_ORDER)
            else "fade"
        )
        cycle = max(0.4, min(4.0, self.nano_breathing_speed_slider.value() / 10.0))
        idx = self.nano_effect_combo.currentIndex()
        breathing = ["off", "breathing", "static", "pulse"][idx] if idx in (0, 1, 2, 3) else "breathing"
        cur = {
            "nano_autohide_when_docked": self.nano_autohide_when_docked.isChecked(),
            "nano_autohide_sensitivity": self.nano_sensitivity_slider.value(),
            "nano_autohide_delay_seconds": max(0.0, min(10.0, self.nano_delay_slider.value() / 2.0)),
            "nano_autohide_indicator": self.nano_indicator_show.isChecked(),
            "nano_autohide_indicator_width_mode": ("player" if self.nano_indicator_width_combo.currentIndex() == 0 else "screen"),
            "nano_autohide_indicator_breathing": breathing,
            "nano_autohide_indicator_cycle_sec": cycle,
            "nano_autohide_indicator_height": self.nano_thickness_slider.value(),
            "nano_autohide_transition": trans,
        }
        for k, v in cur.items():
            if k not in s:
                return True
            sv = s[k]
            if k == "nano_autohide_indicator_cycle_sec":
                if abs(float(v) - float(sv)) > 1e-6:
                    return True
            elif v != sv:
                return True
        return False

    def _cancel_theme_restore_level(self):
        """How much theme undo work Cancel needs: skip | light | full."""
        win = self.parent_window
        settings = getattr(win, "settings", {}) or {}
        saved = getattr(self, "_theme_saved_state", None) or {}
        theme_widget = self.stack.widget(2) if self.stack.count() > 2 else None

        def nt(x):
            return (x or "") if isinstance(x, str) else ""

        st = (saved.get("theme", "dark"), nt(saved.get("custom_theme")), nt(saved.get("custom_theme_folder")))
        cur_set = (settings.get("theme", "dark"), nt(settings.get("custom_theme")), nt(settings.get("custom_theme_folder")))

        pending = getattr(theme_widget, "_pending_theme_selection", None) if isinstance(theme_widget, ThemePickerWidget) else None
        pending_st = (pending[0], nt(pending[1]), nt(pending[2])) if pending else None

        has_preview = bool(getattr(win, "_preview_palette", None))

        if cur_set != st:
            return "full"
        if pending_st is not None and pending_st != st:
            return "full"
        if has_preview:
            return "light" if pending_st == st else "full"
        return "skip"

    def _apply_advanced_menu_preview(self, _checked=None):
        """Live-preview developer menu visibility without persisting to disk."""
        win = self.parent_window
        if not win:
            return
        settings = getattr(win, "settings", {}) or {}
        show = self.advanced_show_dev.isChecked()
        settings["show_developer_options_in_menu"] = show
        self._apply_developer_menu_visibility(win, show)

    def _restore_advanced_menu_to_saved(self):
        """Restore developer menu visibility to dialog-open snapshot (on Cancel)."""
        s = getattr(self, "_advanced_menu_saved_state", None) or {}
        show = bool(s.get("show_developer_options_in_menu", False))
        self.advanced_show_dev.blockSignals(True)
        try:
            self.advanced_show_dev.setChecked(show)
        finally:
            self.advanced_show_dev.blockSignals(False)
        win = self.parent_window
        if not win:
            return
        settings = getattr(win, "settings", {}) or {}
        settings["show_developer_options_in_menu"] = show
        self._apply_developer_menu_visibility(win, show)

    def _cancel_advanced_menu_is_dirty(self):
        """True if developer menu live-preview differs from dialog-open snapshot."""
        s = getattr(self, "_advanced_menu_saved_state", None) or {}
        return self.advanced_show_dev.isChecked() != bool(s.get("show_developer_options_in_menu", False))

    def _apply_developer_menu_visibility(self, win, show):
        if bool(getattr(self, "_advanced_native_mode", False)):
            show = False
        else:
            try:
                if win is not None and hasattr(win, "_native_playback_active") and win._native_playback_active():
                    show = False
            except Exception:
                pass
        action = getattr(win, "dev_tools_action", None)
        if action is not None:
            action.setVisible(show)
        wv = getattr(win, "webview_inspect_action", None)
        if wv is not None:
            wv.setVisible(show)
        diag = getattr(win, "copy_runtime_diag_action", None)
        if diag is not None:
            diag.setVisible(show)

    def _apply_free_memory_menu_visibility(self, win, show):
        action = getattr(win, "free_mem_action", None)
        if action is not None:
            action.setVisible(show)

    def _sync_category_list_item_layout(self) -> None:
        """Recompute left-nav row heights after QSS is applied (dist builds can cache cramped rows until hover)."""
        try:
            category_list = self.category_list
        except RuntimeError:
            return
        if not category_list or category_list.count() <= 0:
            return
        hint = _settings_category_list_row_size(category_list)
        for row in range(category_list.count()):
            item = category_list.item(row)
            if item is None:
                continue
            item.setSizeHint(hint)
        try:
            category_list.doItemsLayout()
            category_list.viewport().update()
        except Exception:
            pass

    def _update_category_list_icons(self):
        """Category list icons: selected = accent (outline); hovered and not selected = text_on_accent (contrast on hover bg); else = icon_color. Uses Settings theme palette."""
        try:
            category_list = self.category_list
        except RuntimeError:
            return
        if not category_list:
            return
        p = None
        if self.parent_window:
            try:
                from modules.themes import get_palette_for_settings_dialog
                p = get_palette_for_settings_dialog(self.parent_window)
            except Exception:
                if hasattr(self.parent_window, "get_palette"):
                    p = self.parent_window.get_palette()
        if not p:
            return
        accent = p.get("accent", "#4a90e2")
        text_on_accent = "#ffffff" if _hex_luminance(accent) <= 0.5 else "#1e1e1e"
        icon_color = p.get("icon_default", p.get("text_primary", "#e0e0e0"))
        current = category_list.currentRow()
        hovered = getattr(self, "_category_list_hovered_row", None)
        for row, (_, icon_name) in enumerate(self._category_icons):
            if row >= category_list.count():
                break
            if row == current:
                color = accent
            elif row == hovered:
                color = text_on_accent
            else:
                color = icon_color
            icon = get_icon(icon_name, color=color)
            if icon:
                category_list.item(row).setIcon(icon)

    def _apply_settings_enter_on_focused(self) -> bool:
        """Map Enter/Return to Space for most controls; line edits / OK / Cancel unchanged (caller gates)."""
        fw = QApplication.focusWidget()
        if fw is None or not self.isAncestorOf(fw):
            return False
        if isinstance(fw, (QLineEdit, QTextEdit)):
            return False
        if isinstance(fw, QAbstractSpinBox):
            return False
        if fw in (self._ok_btn, self._cancel_btn):
            return False
        if isinstance(fw, QAbstractButton):
            fw.click()
            return True
        sp_press = QKeyEvent(
            QEvent.Type.KeyPress,
            Qt.Key.Key_Space,
            Qt.KeyboardModifier.NoModifier,
            " ",
        )
        sp_rel = QKeyEvent(
            QEvent.Type.KeyRelease,
            Qt.Key.Key_Space,
            Qt.KeyboardModifier.NoModifier,
            " ",
        )
        QApplication.sendEvent(fw, sp_press)
        QApplication.sendEvent(fw, sp_rel)
        return True

    def _handle_settings_enter_key(self, event):
        """Map Enter to the same activation as Space for most controls; leave line edits and OK/Cancel to Qt."""
        if event.key() not in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            return False
        return self._apply_settings_enter_on_focused()

    def _apply_theme_styles(self):
        p = None
        if self.parent_window:
            try:
                from modules.themes import get_palette_for_settings_dialog
                p = get_palette_for_settings_dialog(self.parent_window)
            except Exception:
                if hasattr(self.parent_window, "get_palette"):
                    p = self.parent_window.get_palette()
        if not p:
            return
        bg_main = p.get("bg_main", "#2b2b2b")
        text_primary = p.get("text_primary", "#e0e0e0")
        text_disabled = p.get("text_disabled", "#666666")
        accent = p.get("accent", "#4a90e2")
        control_border = progress_bar_groove_background(bg_main, accent)
        theme_notes_text = _theme_notes_auxiliary_text_hex(bg_main, text_primary)
        settings_inset_caption_text = _settings_inset_caption_text_hex(bg_main, text_primary)
        accent_hover = p.get("accent_hover", accent)
        bg_hover = p.get("bg_hover", "#3a3a3a")
        text_on_accent = "#ffffff" if _hex_luminance(accent) <= 0.5 else "#1e1e1e"
        icon_color = p.get("icon_default", text_primary)
        chevron_color = _theme_accordion_chevron_color(p)
        is_light = _hex_luminance(bg_main) > 0.5
        # Refresh left-column tab icons: selected row uses text_on_accent for contrast on accent bg (like menus)
        self._update_category_list_icons()
        if getattr(self, "_category_list_delegate", None):
            self._category_list_delegate.set_palette_colors(accent, text_primary)
        if is_light:
            bg_btn = "#e8e8e8"
            bg_btn_hover = "#d0d0d0"
            bg_btn_pressed = "#c0c0c0"
            settings_inset_bg = _darken_hex(bg_main, 0.08)
        else:
            bg_btn = _lighten_hex(bg_main, 0.12)
            bg_btn_hover = _lighten_hex(bg_main, 0.18)
            bg_btn_pressed = _lighten_hex(bg_main, 0.06)
            settings_inset_bg = _darken_hex(bg_main, 0.14)
        scroll_handle = accent
        scroll_handle_hover = accent_hover
        scroll_handle_pressed = accent
        _kb_ring = global_keyboard_focus_ring_qss(accent)
        tt_bg = bg_main
        tt_text = "#ffffff" if _hex_luminance(tt_bg) <= 0.5 else "#1e1e1e"
        self.setStyleSheet(f"""
            QDialog {{ background-color: {bg_main}; color: {text_primary}; }}
            QWidget#themePagePlaceholder {{ background-color: {bg_main}; }}
            QToolTip, QTipLabel {{ background-color: {tt_bg}; color: {tt_text}; border: 1px solid {accent}; padding: 4px 6px; font-size: 11px; }}
            QPushButton:focus {{ outline: none; }}
            QToolButton:focus {{ outline: none; }}
            QSlider:focus {{ outline: none; border: none; }}
            QListWidget:focus {{ outline: none; }}
            QCheckBox:focus {{ outline: none; }}
            QListWidget {{ background-color: {bg_main}; color: {text_primary}; border: 1px solid {control_border}; border-radius: 4px; padding: 4px; outline: none; }}
            QListWidget#settingsCategoryList {{ border: none; border-radius: 4px; padding: 2px; }}
            QListWidget#settingsCategoryList::item {{ padding: 8px 5px; border-radius: 4px; outline: none; border: 2px solid transparent; }}
            QListWidget#settingsCategoryList::item:selected {{ background-color: transparent; color: {accent}; outline: none; border: 2px solid transparent; }}
            QListWidget#settingsCategoryList::item:selected:focus {{ background-color: transparent; color: {accent}; outline: none; border: 2px solid transparent; }}
            QListWidget#settingsCategoryList::item:hover:!selected {{ background-color: {accent}; color: {text_on_accent}; outline: none; border: 2px solid transparent; }}
            QListWidget::item {{ padding: 8px 12px; border-radius: 4px; outline: none; border: 2px solid transparent; }}
            QListWidget::item:focus {{ outline: none; border: 2px solid transparent; }}
            QListWidget::item:selected {{ background-color: transparent; color: {accent}; outline: none; border: 2px solid {accent}; }}
            QListWidget::item:selected:focus {{ background-color: transparent; color: {accent}; outline: none; border: 2px solid {accent}; }}
            QListWidget::item:hover:!selected {{ background-color: {accent}; color: {text_on_accent}; outline: none; border: 2px solid transparent; }}
            QLabel {{ color: {text_primary}; }}
            QLabel#shortcutsDescLabel {{ color: {text_primary}; padding: 10px; }}
            QLabel#shortcutFocusHint {{ color: {text_disabled}; font-size: 11px; }}
            QLabel#themePreviewNoticeLabel {{ color: {theme_notes_text}; font-size: 11px; }}
            QLabel#themeSectionHeaderNote {{ color: {theme_notes_text}; font-size: 11px; }}
            QCheckBox {{ color: {text_primary}; }}
            QCheckBox::indicator {{ width: 16px; height: 16px; background-color: {bg_btn}; border: 1px solid {control_border}; border-radius: 3px; }}
            QCheckBox::indicator:checked {{ background-color: {accent}; border: 1px solid {control_border}; border-radius: 3px; }}
            QRadioButton {{ color: {text_primary}; }}
            QRadioButton::indicator {{ width: 16px; height: 16px; border-radius: 8px; background-color: {bg_btn}; border: 1px solid {control_border}; }}
            QRadioButton::indicator:checked {{ background-color: {accent}; border-color: {accent}; }}
            QPushButton {{ background-color: {bg_btn}; color: {text_primary}; border: 1px solid {control_border}; border-radius: 4px; padding: 6px 12px; }}
            QPushButton:hover {{ background-color: {bg_btn_hover}; }}
            QPushButton:pressed {{ background-color: {bg_btn_pressed}; }}
            QPushButton:disabled {{ color: {text_disabled}; }}
            QLineEdit {{ background-color: {bg_btn}; color: {text_primary}; border: 1px solid {control_border}; border-radius: 4px; padding: 4px; }}
            QLineEdit:focus {{ border: 1px solid {accent}; }}
            QWidget#themedMenuCombo QPushButton#themedMenuComboTrigger {{ background-color: {bg_btn}; color: {text_primary}; border: 1px solid {control_border}; border-radius: 4px; padding: 4px 8px; text-align: left; }}
            QWidget#themedMenuCombo QPushButton#themedMenuComboTrigger:hover {{ border: 1px solid {accent_hover}; }}
            QWidget#themedMenuCombo QPushButton#themedMenuComboTrigger:focus {{ border: 1px solid {accent}; outline: none; }}
            QWidget#themedMenuCombo QPushButton#themedMenuComboTrigger:disabled {{ color: {text_disabled}; }}
            QSlider::groove:horizontal {{ background: {bg_btn}; height: 6px; border-radius: 3px; }}
            QSlider::handle:horizontal {{ background: {accent}; width: 16px; margin: -5px 0; border-radius: 8px; }}
            QSlider::handle:horizontal:hover {{ background: {accent_hover}; }}
            QScrollArea {{ border: none; background-color: {bg_main}; }}
            QScrollArea::viewport {{ background-color: {bg_main}; }}
            QScrollArea QScrollBar:vertical {{ background-color: {bg_main}; width: 10px; margin: 0px; border: none; }}
            QScrollArea QScrollBar::handle:vertical {{ background-color: {scroll_handle}; min-height: 24px; border-radius: 2px; margin: 2px 3px; }}
            QScrollArea QScrollBar::handle:vertical:hover {{ background-color: {scroll_handle_hover}; margin: 2px 2px; border-radius: 3px; }}
            QScrollArea QScrollBar::handle:vertical:pressed {{ background-color: {scroll_handle_pressed}; }}
            QScrollArea QScrollBar::add-line:vertical, QScrollArea QScrollBar::sub-line:vertical {{ height: 0px; }}
            QScrollArea QScrollBar::add-page:vertical, QScrollArea QScrollBar::sub-page:vertical {{ background: none; }}
            QLabel#themeSectionLabel {{ color: {text_primary}; font-weight: bold; margin-top: 4px; margin-bottom: 2px; }}
            QLabel#experimentalSectionHeader {{ color: {accent}; font-weight: bold; font-size: 12px; margin-top: 14px; margin-bottom: 6px; border-bottom: 1px solid {accent}; padding: 0px 0px 6px 0px; min-height: 22px; }}
            QLabel#settingsSubsectionHeader {{ color: {accent}; font-weight: bold; font-size: 12px; margin-top: 0px; margin-bottom: 0px; border-bottom: 1px solid {accent}; padding: 0px 0px 4px 0px; min-height: 22px; }}
            QLabel#settingsInsetSubsectionHeader {{ color: {accent}; font-weight: bold; font-size: 12px; margin-top: 0px; margin-bottom: 0px; border-bottom: 1px solid {accent}; padding: 0px 0px 2px 0px; min-height: 18px; }}
            QWidget#settingsInsetPanel {{ background-color: {settings_inset_bg}; border: 1px solid {control_border}; border-radius: 6px; }}
            QLabel#settingsInsetCaption {{ color: {settings_inset_caption_text}; font-size: 11px; }}
            QLabel#themePageSectionHeader {{ color: {accent}; font-weight: bold; font-size: 12px; margin-top: 8px; margin-bottom: 4px; }}
            QFrame#themeSectionHeader {{ background-color: transparent; border: none; border-radius: 4px; }}
            QFrame#themeSectionHeader:hover {{ background-color: {bg_btn}; }}
            QLabel#themeSectionArrow {{ color: {chevron_color}; font-weight: bold; }}
            QLabel#themeSectionArrow:focus {{ color: {chevron_color}; }}
            QLabel#themeSectionArrow:hover {{ color: {chevron_color}; }}
            QFrame#themeRow {{ background-color: transparent; border: 2px solid transparent; border-radius: 4px; color: {text_primary}; }}
            QFrame#themeRow QLabel {{ color: {text_primary}; }}
            QFrame#themeRow:hover, QFrame#themeRow[forceHover="true"] {{ background-color: {accent}; color: {text_on_accent}; border: 2px solid transparent; }}
            QFrame#themeRow:hover QLabel, QFrame#themeRow[forceHover="true"] QLabel {{ color: {text_on_accent}; }}
            QFrame#themeRowSelected {{ background-color: transparent; color: {accent}; border: 2px solid {accent}; border-radius: 4px; }}
            QFrame#themeRowSelected:hover, QFrame#themeRowSelected[forceHover="true"] {{ background-color: {accent}; color: {text_on_accent}; border: 2px solid transparent; }}
            QFrame#themeRowSelected QLabel {{ color: {accent}; }}
            QFrame#themeRowSelected:hover QLabel, QFrame#themeRowSelected[forceHover="true"] QLabel {{ color: {text_on_accent}; }}
            QFrame#themeRow[albumUrlMatch="true"] QLabel#themeName {{ color: {accent}; }}
            QFrame#themeRowSelected[albumUrlMatch="true"] QLabel#themeName {{ color: {accent}; }}
            QLabel#themeName[albumUrlMatch="true"] {{ color: {accent}; }}
            /* Border (not outline): Fusion+QSS often draws no outline on QFrame; selected rows use objectName themeRowSelected. */
            QFrame#themeRow:focus[keyboardFocus="true"] {{ outline: none; border: 2px solid {accent}; border-radius: 4px; }}
            QFrame#themeRow:hover:focus[keyboardFocus="true"], QFrame#themeRow[forceHover="true"]:focus[keyboardFocus="true"] {{ outline: none; border: 2px solid {accent}; border-radius: 4px; background-color: {accent}; }}
            QFrame#themeRowSelected:focus[keyboardFocus="true"] {{ outline: none; border: 3px solid {text_primary}; border-radius: 4px; }}
            QFrame#themeRowSelected:hover:focus[keyboardFocus="true"], QFrame#themeRowSelected[forceHover="true"]:focus[keyboardFocus="true"] {{ outline: none; border: 3px solid {text_primary}; border-radius: 4px; background-color: {accent}; }}
            QFrame#themeSectionHeader:focus[keyboardFocus="true"] {{ outline: none; border: 2px solid {accent}; border-radius: 4px; }}
            QFrame#themeSectionHeader:hover:focus[keyboardFocus="true"] {{ outline: none; border: 2px solid {accent}; border-radius: 4px; background-color: {bg_btn}; }}
            QWidget#themeScrollViewport {{ background-color: {bg_main}; }}
            QWidget#themeScrollContent {{ background-color: {bg_main}; }}
            {_kb_ring}
            QListWidget#settingsCategoryList:focus[keyboardFocus="true"] {{ outline: none; }}
            QSlider:focus[keyboardFocus="true"]::groove:horizontal {{
                background: {bg_btn};
                height: 6px;
                border-radius: 3px;
                border: 1px solid {accent};
            }}
        """)
        self._sync_category_list_item_layout()
        try:
            pal = self.palette()
            c_bg = QColor(tt_bg)
            c_tx = QColor(tt_text)
            for grp in (
                QPalette.ColorGroup.Active,
                QPalette.ColorGroup.Inactive,
                QPalette.ColorGroup.Disabled,
            ):
                pal.setColor(grp, QPalette.ColorRole.ToolTipBase, c_bg)
                pal.setColor(grp, QPalette.ColorRole.ToolTipText, c_tx)
            self.setPalette(pal)
        except Exception:
            pass
        # Sliders must participate in the tab chain and repaint keyboard focus (Fusion + QSS can skip otherwise).
        for _sl in self.findChildren(QSlider):
            try:
                _sl.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
            except Exception:
                pass
        # Themes tab is stack index 2 (0=General, 1=Nano, 2=Themes). Always refresh ThemePickerWidget
        # so changing Settings theme updates scroll viewport, accordions, and row/hover colors immediately.
        apply_themed_menu_combo_palettes(self, p)
        self._apply_themes_page_styles(p)

    def _settings_dialog_link_tab_chain(self, widgets):
        """Return (first, last) after wiring consecutive setTabOrder pairs on this dialog (global focus chain)."""
        chain = [w for w in widgets if w is not None]
        if not chain:
            return None, None
        for i in range(len(chain) - 1):
            self.setTabOrder(chain[i], chain[i + 1])
        return chain[0], chain[-1]

    # Order must match KeyboardShortcutsWidget.shortcuts_def and _wire_settings_tab_order_for_page (row 4).
    _SETTINGS_SHORTCUTS_TAB_KEY_ORDER = (
        "play_pause",
        "next_track",
        "previous_track",
        "next_album",
        "previous_album",
        "volume_up",
        "volume_down",
        "mute",
        "toggle_playlist",
        "toggle_playlist_expand",
        "cycle_app_mode",
    )

    def _settings_page_focus_chain_widgets(self, row):
        """Ordered focus targets for a settings stack row (same order as tab chain); no setTabOrder."""
        if row == 2:
            self._ensure_theme_page_created()
        if row == 0:
            gen = [
                getattr(self, "general_auto_check", None),
                getattr(self, "general_check_now_btn", None),
                getattr(self, "general_open_root_btn", None),
                getattr(self, "general_following_digest_startup", None),
            ]
            gen.extend(
                [
                    getattr(self, "general_autoplay_startup", None),
                    getattr(self, "general_autoplay", None),
                    getattr(self, "general_continuous_playback", None),
                    getattr(self, "general_resume_track", None),
                    getattr(self, "general_transparent_overlay", None),
                    getattr(self, "general_performance_profile_combo", None),
                    getattr(self, "general_performance_profile_default_btn", None),
                    getattr(self, "general_progress_effect_combo", None),
                    getattr(self, "general_progress_speed_slider", None),
                    getattr(self, "general_progress_speed_default_btn", None),
                    getattr(self, "general_title_marquee", None),
                    getattr(self, "general_title_marquee_speed_slider", None),
                    getattr(self, "general_title_marquee_start_delay_slider", None),
                    getattr(self, "general_title_marquee_default_btn", None),
                    getattr(self, "general_tooltip_delay_slider", None),
                    getattr(self, "general_tooltip_delay_default_btn", None),
                ]
            )
            outline = getattr(self, "general_now_playing_outline_animated", None)
            if outline is not None and outline.isVisible():
                gen.append(outline)
            return [w for w in gen if w is not None]
        if row == 1:
            nano = [
                getattr(self, "nano_autohide_when_docked", None),
                getattr(self, "nano_autohide_transition_combo", None),
                getattr(self, "nano_sensitivity_slider", None),
                getattr(self, "nano_sensitivity_default_btn", None),
                getattr(self, "nano_delay_slider", None),
                getattr(self, "nano_delay_default_btn", None),
                getattr(self, "nano_indicator_show", None),
                getattr(self, "nano_indicator_width_combo", None),
                getattr(self, "nano_effect_combo", None),
                getattr(self, "nano_breathing_speed_slider", None),
                getattr(self, "nano_breathing_speed_default_btn", None),
                getattr(self, "nano_thickness_slider", None),
                getattr(self, "nano_thickness_default_btn", None),
            ]
            return [w for w in nano if w is not None]
        if row == 2:
            tw = self.stack.widget(2)
            if tw is not None and hasattr(tw, "theme_focus_chain"):
                return [w for w in tw.theme_focus_chain() if w is not None]
            return []
        if row == 3:
            nw = self.stack.widget(3)
            if nw is not None and hasattr(nw, "enable_checkbox"):
                notif = [
                    nw.enable_checkbox,
                    getattr(nw, "duration_slider", None),
                    getattr(nw, "duration_default_btn", None),
                    getattr(nw, "position_combo", None),
                    getattr(nw, "monitor_combo", None),
                ]
                return [w for w in notif if w is not None]
            return []
        if row == 4:
            sw = self.stack.widget(4)
            if not isinstance(sw, KeyboardShortcutsWidget) or not sw.shortcut_widgets:
                return []
            kb = []
            for w in (getattr(sw, "global_hotkeys_enable_cb", None), getattr(sw, "global_hotkeys_launch_mode_combo", None)):
                if w is not None:
                    kb.append(w)
            for k in self._SETTINGS_SHORTCUTS_TAB_KEY_ORDER:
                f = sw.shortcut_widgets.get(k)
                b = sw.clear_buttons.get(k) if getattr(sw, "clear_buttons", None) else None
                if f is not None:
                    kb.append(f)
                if b is not None:
                    kb.append(b)
            kb.append(getattr(sw, "reset_btn", None))
            return [w for w in kb if w is not None]
        if row == 5:
            adv = [
                getattr(self, "advanced_bandcamp_hq_art_viewer", None),
                getattr(self, "advanced_force_auth_restore_on_startup", None),
                getattr(self, "advanced_disable_gpu", None),
                getattr(self, "advanced_graphics_safe_mode", None),
                getattr(self, "advanced_show_dev", None),
                getattr(self, "advanced_show_experimental", None),
                getattr(self, "advanced_iv_canvas_subprocess", None),
                getattr(self, "advanced_interceptor_player_only_test", None),
                getattr(self, "advanced_interceptor_block_sales_feed", None),
                getattr(self, "advanced_helper_process", None),
                getattr(self, "advanced_shared_request_budget", None),
                getattr(self, "advanced_single_instance", None),
            ]
            return [w for w in adv if w is not None]
        return []

    def _settings_focus_in_category_list_column(self, fw) -> bool:
        if fw is None or not getattr(self, "category_list", None):
            return False
        cl = self.category_list
        return fw is cl or (isinstance(fw, QWidget) and cl.isAncestorOf(fw))

    def _settings_focus_matches_page_first(self, fw, row) -> bool:
        head = getattr(self, "_settings_focus_chain_head_by_row", {}).get(row)
        if head is None or fw is None:
            return False
        if fw is head:
            return True
        try:
            proxy = head.focusProxy()
        except Exception:
            proxy = None
        return proxy is not None and fw is proxy

    def _handle_settings_column_arrow_nav(self, key) -> bool:
        """Right from category list → first control on page; Left from first control → category list."""
        fw = QApplication.focusWidget()
        if fw is None:
            return False
        row = self.category_list.currentRow()
        if key == Qt.Key.Key_Right:
            if not self._settings_focus_in_category_list_column(fw):
                return False
            head = getattr(self, "_settings_focus_chain_head_by_row", {}).get(row)
            if head is None:
                chain = self._settings_page_focus_chain_widgets(row)
                if not chain:
                    return False
                head = chain[0]
            head.setFocus(Qt.FocusReason.TabFocusReason)
            return True
        if key == Qt.Key.Key_Left:
            if not self._settings_focus_matches_page_first(fw, row):
                return False
            self.category_list.setFocus(Qt.FocusReason.TabFocusReason)
            return True
        return False

    def _schedule_coalesced_themes_tab_rewire(self):
        """ThemePicker rebuild calls this many times per populate; one wire per event-loop tick."""
        if getattr(self, "_themes_rewire_coalesce_timer", None) is None:
            self._themes_rewire_coalesce_timer = QTimer(self)
            self._themes_rewire_coalesce_timer.setSingleShot(True)
            self._themes_rewire_coalesce_timer.timeout.connect(self._run_coalesced_themes_tab_rewire)
        self._themes_rewire_coalesce_timer.start(0)

    def _run_coalesced_themes_tab_rewire(self):
        try:
            if getattr(self, "category_list", None) and self.category_list.currentRow() == 2:
                self._wire_settings_tab_order_for_page(2)
        except Exception:
            pass

    def _cancel_settings_themes_tab_order_wiring(self):
        """Invalidate deferred Themes tab-order chunks (dialog closing or switching away)."""
        self._themes_tab_order_seq = getattr(self, "_themes_tab_order_seq", 0) + 1
        if getattr(self, "_themes_tab_order_timer", None) is not None:
            try:
                self._themes_tab_order_timer.stop()
            except Exception:
                pass
        self._themes_tab_order_state = None
        if getattr(self, "_themes_rewire_coalesce_timer", None) is not None:
            try:
                self._themes_rewire_coalesce_timer.stop()
            except Exception:
                pass

    def _schedule_settings_themes_tab_order_deferred(self, chain):
        """Themes page can have 100+ focus targets; hundreds of synchronous ``setTabOrder`` calls nest Qt
        event delivery through every QApplication event filter → RecursionError (often reported as
        ``event.type()`` / enum). Wire consecutive pairs in small batches on the next event-loop ticks."""
        list_w = self.category_list
        ok_btn = getattr(self, "_ok_btn", None)
        cancel_btn = getattr(self, "_cancel_btn", None)
        if not list_w or not ok_btn or len(chain) < 1:
            return
        self._cancel_settings_themes_tab_order_wiring()
        self._settings_focus_chain_head_by_row[2] = chain[0]
        seq = self._themes_tab_order_seq
        pairs = [(chain[i], chain[i + 1]) for i in range(len(chain) - 1)]
        self._themes_tab_order_state = {
            "seq": seq,
            "pairs": pairs,
            "idx": 0,
            "list_w": list_w,
            "first": chain[0],
            "last": chain[-1],
            "ok_btn": ok_btn,
            "cancel_btn": cancel_btn,
        }
        if not hasattr(self, "_themes_tab_order_timer"):
            self._themes_tab_order_timer = QTimer(self)
            self._themes_tab_order_timer.setSingleShot(True)
            self._themes_tab_order_timer.timeout.connect(self._apply_settings_themes_tab_order_chunk)
        self._themes_tab_order_timer.start(0)

    def _apply_settings_themes_tab_order_chunk(self):
        st = getattr(self, "_themes_tab_order_state", None)
        if not st:
            return
        if st["seq"] != getattr(self, "_themes_tab_order_seq", 0):
            return
        pairs = st["pairs"]
        idx = st["idx"]
        chunk = 18
        end = min(idx + chunk, len(pairs))
        for j in range(idx, end):
            a, b = pairs[j]
            try:
                if (
                    a is not None
                    and b is not None
                    and a.window() is self
                    and b.window() is self
                ):
                    self.setTabOrder(a, b)
            except Exception:
                pass
        if end < len(pairs):
            st["idx"] = end
            self._themes_tab_order_timer.start(0)
            return
        list_w = st["list_w"]
        first = st["first"]
        last = st["last"]
        ok_btn = st["ok_btn"]
        cancel_btn = st["cancel_btn"]
        self._themes_tab_order_state = None
        try:
            if first is not None and first.window() is self:
                self.setTabOrder(list_w, first)
            if last is not None and last.window() is self:
                self.setTabOrder(last, ok_btn)
            if cancel_btn is not None:
                self.setTabOrder(ok_btn, cancel_btn)
        except Exception:
            pass
        self._settings_focus_chain_head_by_row[2] = first

    def _wire_settings_tab_order_for_page(self, row):
        """Tab from the category list should enter the visible page at its first control, not the dialog buttons.
        Each page gets a full in-page chain. Visiting Themes rewires the whole-window tab order; partial links
        (list→first only) left other pages' controls pointing at OK, so we always rebuild the active page chain.

        The Themes tab chain can include every theme row/accordion (100+ widgets). Wiring that with one
        synchronous ``setTabOrder`` loop caused RecursionError across global event filters — see
        ``_schedule_settings_themes_tab_order_deferred``."""
        list_w = self.category_list
        ok_btn = getattr(self, "_ok_btn", None)
        cancel_btn = getattr(self, "_cancel_btn", None)
        if not list_w or not ok_btn:
            return
        chain = self._settings_page_focus_chain_widgets(row)
        chain = [w for w in chain if w is not None and w.window() is self]
        if row == 2 and len(chain) > 12:
            self._schedule_settings_themes_tab_order_deferred(chain)
            return
        self._cancel_settings_themes_tab_order_wiring()
        first, last = self._settings_dialog_link_tab_chain(chain)
        self._settings_focus_chain_head_by_row[row] = first
        if first is not None:
            self.setTabOrder(list_w, first)
        if last is not None:
            self.setTabOrder(last, ok_btn)
        if cancel_btn is not None:
            self.setTabOrder(ok_btn, cancel_btn)

    def _on_settings_page_changed(self, row):
        """When user switches to the Themes tab, ensure that page repaints (palette already applied)."""
        if row == 2:
            needs_populate = not getattr(self, "_theme_page_initialized", False)
            # Skip "Loading themes..." overlay — first populate is brief; Applying/Reverting still use it.
            self._settings_themes_suppress_tab_rewire = needs_populate
            try:
                tw = self._ensure_theme_page_created()
                if tw is not None and hasattr(tw, "ensure_themes_populated"):
                    tw.ensure_themes_populated()
                QApplication.processEvents()
                self.stack.setCurrentIndex(row)
                self._apply_themes_page_styles()
                if tw is not None and hasattr(tw, "_sync_chrome_style_combo_from_settings"):
                    tw._sync_chrome_style_combo_from_settings()
            finally:
                self._settings_themes_suppress_tab_rewire = False
                self._cancel_settings_themes_tab_order_wiring()
                if needs_populate:
                    self._schedule_deferred_settings_themes_tab_order()
                    return
            self._apply_themes_page_styles()
        self._wire_settings_tab_order_for_page(row)
        self._on_settings_focus_shortcut_update()

    def _apply_themes_page_styles(self, p=None):
        """Apply viewport/content and row colors to the Themes page. Call when Themes tab is visible."""
        if p is None and self.parent_window:
            try:
                from modules.themes import get_palette_for_settings_dialog
                p = get_palette_for_settings_dialog(self.parent_window)
            except Exception:
                if hasattr(self.parent_window, "get_palette"):
                    p = self.parent_window.get_palette()
        if not p:
            return
        bg_main = p.get("bg_main", "#2b2b2b")
        text_primary = p.get("text_primary", "#e0e0e0")
        accent = p.get("accent", "#4a90e2")
        themes_sep = progress_bar_groove_background(bg_main, accent)
        theme_page = self.stack.widget(2) if self.stack.count() > 2 else None
        if theme_page is not None:
            _apply_theme_picker_separator_stylesheet(
                getattr(theme_page, "_themes_top_separator", None), themes_sep
            )
            _apply_theme_picker_separator_stylesheet(
                getattr(theme_page, "_themes_album_accordion_separator", None), themes_sep
            )
        for _sep_attr in (
            "_advanced_sep_after_gpu",
            "_advanced_sep_before_menu_toggles",
        ):
            _apply_theme_picker_separator_stylesheet(getattr(self, _sep_attr, None), themes_sep)
        if theme_page is not None and hasattr(theme_page, "_theme_scroll"):
            vp = theme_page._theme_scroll.viewport()
            vp.setObjectName("themeScrollViewport")
            vp.setStyleSheet(f"QWidget#themeScrollViewport {{ background-color: {bg_main}; }}")
        if theme_page is not None and hasattr(theme_page, "_theme_scroll_content"):
            theme_page._theme_scroll_content.setStyleSheet(
                f"QWidget#themeScrollContent {{ background-color: {bg_main}; }}"
            )
        if theme_page is not None and hasattr(theme_page, "apply_theme_row_colors"):
            theme_page.apply_theme_row_colors(p)
        if theme_page is not None and hasattr(theme_page, "_sync_album_saved_row_state_from_url"):
            theme_page._sync_album_saved_row_state_from_url(force=False)
        apply_themed_menu_combo_palettes(self, p)

    def _clamp_settings_frame_to_minimum(self) -> None:
        try:
            mw, mh = self.minimumWidth(), self.minimumHeight()
            if self.width() < mw or self.height() < mh:
                self.resize(max(self.width(), mw), max(self.height(), mh))
        except Exception:
            pass

    def prepare_opening_frame(self) -> None:
        """Apply saved or default geometry before the first show (avoids a left-edge flash on open)."""
        if getattr(self, "_settings_open_frame_prepared", False):
            return
        self._settings_open_frame_prepared = True
        settings = getattr(self.parent_window, "settings", None) if self.parent_window else None
        geometry_hex = settings.get("settings_dialog_geometry") if settings else None
        if geometry_hex and not getattr(self, "_settings_saved_geometry_restored", False):
            self._settings_saved_geometry_restored = True
            try:
                geometry_bytes = QByteArray.fromHex(geometry_hex.encode())
                self.restoreGeometry(geometry_bytes)
                saved_pos = self.pos()
                dw = int(getattr(self, "_settings_default_width", self.minimumWidth()))
                dh = int(getattr(self, "_settings_default_height", SettingsDialog._SETTINGS_DEFAULT_HEIGHT))
                self.resize(max(dw, self.minimumWidth()), max(dh, self.minimumHeight()))
                self.move(saved_pos)
                screen = QApplication.screenAt(saved_pos)
                if not screen:
                    screens = QApplication.screens()
                    target_screen = None
                    min_distance = float("inf")
                    for s in screens:
                        screen_geom = s.geometry()
                        center = screen_geom.center()
                        dx = saved_pos.x() - center.x()
                        dy = saved_pos.y() - center.y()
                        distance = (dx * dx + dy * dy) ** 0.5
                        if distance < min_distance:
                            min_distance = distance
                            target_screen = s
                    if not target_screen:
                        target_screen = QApplication.primaryScreen()
                    if target_screen:
                        g = target_screen.availableGeometry()
                        self.move(
                            g.center().x() - self.width() // 2,
                            g.center().y() - self.height() // 2,
                        )
            except Exception:
                pass
        elif (
            not geometry_hex
            and not getattr(self, "_settings_default_size_applied", False)
        ):
            self._settings_default_size_applied = True
            try:
                dw = int(getattr(self, "_settings_default_width", self.minimumWidth()))
                dh = int(getattr(self, "_settings_default_height", self.minimumHeight()))
                self.resize(dw, dh)
                scr = QApplication.primaryScreen()
                if self.parent_window:
                    scr = self.parent_window.screen() or scr
                if scr:
                    g = scr.availableGeometry()
                    self.move(
                        g.x() + (g.width() - self.width()) // 2,
                        g.y() + (g.height() - self.height()) // 2,
                    )
            except Exception:
                pass
        self._clamp_settings_frame_to_minimum()

    def showEvent(self, event):
        super().showEvent(event)
        settling = self.windowOpacity() < 1.0
        app = QApplication.instance()
        if app and not getattr(self, "_settings_focus_shortcut_connected", False):
            try:
                app.focusObjectChanged.connect(self._on_settings_focus_shortcut_update)
                self._settings_focus_shortcut_connected = True
            except Exception:
                pass
        if not settling:
            self._on_settings_focus_shortcut_update()
        if self.parent_window is not None:
            self.parent_window._settings_dialog = self
            if not getattr(self, "_settings_open_frame_prepared", False):
                self.prepare_opening_frame()
        self._clamp_settings_frame_to_minimum()
        if not getattr(self, "_settings_theme_styles_shown_once", False):
            self._settings_theme_styles_shown_once = True
        else:
            self._apply_theme_styles()
        # Tab order was first wired in __init__ while hidden; re-wire after first show for theme scroll rows.
        QTimer.singleShot(0, self._sync_category_list_item_layout)
        # Perf profile row: force a second layout pass so Expanding combo + Default aren't squashed.
        QTimer.singleShot(0, self._polish_performance_profile_row)
        if settling:
            row = self.category_list.currentRow()
            QTimer.singleShot(0, lambda r=row: self._settings_finish_deferred_show_tail(r))
        else:
            try:
                self._wire_settings_tab_order_for_page(self.category_list.currentRow())
            except Exception:
                pass

        # First-launch centering handled in prepare_opening_frame().

    def _settings_finish_deferred_show_tail(self, row: int) -> None:
        try:
            if row == 2:
                return
            self._wire_settings_tab_order_for_page(row)
            self._on_settings_focus_shortcut_update()
            self._sync_category_list_item_layout()
        except Exception:
            pass

    def persist_geometry_to_parent_settings(self) -> None:
        """Write current frame to player settings (e.g. after move or window-flag sync)."""
        if not self.isVisible():
            return
        pw = self.parent_window
        if pw is None:
            return
        settings = getattr(pw, "settings", None)
        if settings is None:
            return
        try:
            settings["settings_dialog_geometry"] = self.saveGeometry().toHex().data().decode()
        except Exception:
            pass

    def _on_dialog_close(self):
        """Clear player's reference, save position/geometry for next open, and schedule dialog for deletion (restores player performance)."""
        if getattr(self, "_dialog_close_done", False):
            return
        self._cancel_settings_themes_tab_order_wiring()
        if getattr(self, "_settings_sc_debounce_timer", None) is not None:
            try:
                self._settings_sc_debounce_timer.stop()
            except Exception:
                pass
        app = QApplication.instance()
        if app and getattr(self, "_settings_focus_shortcut_connected", False):
            try:
                app.focusObjectChanged.disconnect(self._on_settings_focus_shortcut_update)
            except (TypeError, RuntimeError):
                pass
            self._settings_focus_shortcut_connected = False
        for sc in getattr(self, "_settings_key_shortcuts", None) or []:
            try:
                sc.setEnabled(False)
            except Exception:
                pass
        fe = getattr(self, "_settings_event_filter", None)
        if fe is not None and getattr(self, "category_list", None) is not None:
            try:
                self.category_list.viewport().removeEventFilter(fe)
            except Exception:
                pass
        self._dialog_close_done = True
        if self.parent_window is not None:
            if getattr(self.parent_window, "_settings_dialog", None) is self:
                self.parent_window._settings_dialog = None
            # Remember position and geometry so next open returns to where user closed it
            settings = getattr(self.parent_window, "settings", None)
            if settings is not None:
                try:
                    geometry = self.saveGeometry()
                    settings["settings_dialog_geometry"] = geometry.toHex().data().decode()
                except Exception:
                    pass
        try:
            self.deleteLater()
        except RuntimeError:
            # Already deleted by Qt teardown path.
            pass

    def closeEvent(self, event):
        """Ensure cleanup and deleteLater run when user closes via X (not just OK/Cancel)."""
        self._on_dialog_close()
        super().closeEvent(event)

    def accept(self):
        self._settings_ok_applying_theme = False
        try:
            self._hide_theme_loading_overlay()
        except RuntimeError:
            pass
        self._on_dialog_close()
        super().accept()

    def reject(self):
        """Cancel: restore live-previewed state only when something diverged from dialog-open snapshots."""
        self._settings_ok_applying_theme = False
        try:
            self._hide_theme_loading_overlay()
        except RuntimeError:
            pass
        if getattr(self, "_cancel_restore_in_progress", False):
            return
        self._cancel_restore_in_progress = True

        theme_level = self._cancel_theme_restore_level()
        general_dirty = self._cancel_general_is_dirty()
        notif_dirty = self._cancel_notif_is_dirty()
        nano_dirty = self._cancel_nano_is_dirty()
        advanced_menu_dirty = self._cancel_advanced_menu_is_dirty()

        if theme_level == "skip" and not general_dirty and not notif_dirty and not nano_dirty and not advanced_menu_dirty:
            self._cancel_restore_in_progress = False
            self._on_dialog_close()
            super().reject()
            return

        if (
            theme_level == "light"
            and not general_dirty
            and not notif_dirty
            and not nano_dirty
            and not advanced_menu_dirty
        ):
            try:
                theme_widget = self.stack.widget(2)
                if isinstance(theme_widget, ThemePickerWidget):
                    theme_widget.clear_player_theme_preview(reapply=False)
            except Exception as e:
                logger.debug("SettingsDialog: light theme clear on cancel (%s)", e)
            self._cancel_restore_in_progress = False
            self._on_dialog_close()
            super().reject()
            return

        need_overlay = theme_level == "full"
        if need_overlay and hasattr(self, "_show_theme_loading_overlay"):
            self._show_theme_loading_overlay("Reverting...")
            QApplication.processEvents()

        def _do_restore_then_close():
            try:
                if general_dirty:
                    self._restore_general_to_saved()
            except Exception as e:
                logger.debug("SettingsDialog: general restore on cancel (%s)", e)
            try:
                if theme_level == "full":
                    self._restore_theme_to_saved()
                elif theme_level == "light":
                    theme_widget = self.stack.widget(2)
                    if isinstance(theme_widget, ThemePickerWidget):
                        theme_widget.clear_player_theme_preview(reapply=False)
            except Exception as e:
                logger.debug("SettingsDialog: theme restore skipped during close (%s)", e)
            try:
                if notif_dirty:
                    self._restore_notif_to_saved()
            except Exception as e:
                logger.debug("SettingsDialog: notification restore skipped during close (%s)", e)
            try:
                if nano_dirty:
                    self._restore_nano_to_saved()
            except Exception as e:
                logger.debug("SettingsDialog: nano restore skipped during close (%s)", e)
            try:
                if advanced_menu_dirty:
                    self._restore_advanced_menu_to_saved()
            except Exception as e:
                logger.debug("SettingsDialog: advanced menu restore on cancel (%s)", e)

            def _finish_reject():
                self._cancel_restore_in_progress = False
                self._on_dialog_close()
                try:
                    super(SettingsDialog, self).reject()
                except RuntimeError:
                    pass

            if need_overlay:
                QTimer.singleShot(320, _finish_reject)
            else:
                _finish_reject()

        QTimer.singleShot(0, _do_restore_then_close)

