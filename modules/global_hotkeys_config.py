"""
Write `bandcamp_player_global_hotkeys.tab` for the AutoHotkey helper.

Each non-comment line is: ipc_command<TAB>ahk_hotkey_string
Hardware media keys (play / next / previous) are handled only in the AHK script, not here.
"""

from __future__ import annotations

import logging
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtGui import QKeySequence


def _escape_ahk_key_tail(tail: str) -> str:
    """Escape single-character key tails that AHK treats as syntax in hotkey definitions."""
    if len(tail) != 1:
        return tail
    if tail.startswith("`"):
        return tail
    if tail in ";,^!+#`:%&*~\\":
        return "`" + tail
    return tail

logger = logging.getLogger(__name__)

# Qt::KeyboardModifierMask — fixed value (Qt docs). Do not read from PySide6 enums here: some builds
# expose KeyboardModifierMask as a non-int() enum member and crash at import.
_QT_KEYBOARD_MODIFIER_MASK = 0xFF000000

GLOBAL_HOTKEYS_TAB_FILENAME = "bandcamp_player_global_hotkeys.tab"


def effective_keyboard_shortcut(
    action_key: str,
    settings_keyboard: dict | None,
    default_shortcuts: dict,
) -> str | None:
    """
    Chord string for an action, or None if the user disabled that shortcut.

    - Key missing from settings_keyboard → use default (first run / legacy saves).
    - Key present with empty or whitespace-only value → disabled (no in-app or global binding).
    """
    sk = settings_keyboard or {}
    if action_key in sk:
        v = sk[action_key]
        if v is None:
            return None
        t = str(v).strip()
        return t if t else None
    return default_shortcuts.get(action_key)


def _qt_int(x: object) -> int:
    """Coerce Qt/PySide6 enum-like values to int (some builds reject int(enum) for certain types)."""
    if isinstance(x, int):
        return x
    v = getattr(x, "value", None)
    if isinstance(v, int):
        return v
    return int(x)


def _normalize_shortcut_display_text(s: str) -> str:
    """Normalize text read from settings / line edits (fullwidth plus, etc.)."""
    t = (s or "").strip()
    if not t:
        return t
    t = t.replace("\uFF0B", "+").replace("\uFE62", "+")  # fullwidth / small plus
    return t

# IPC strings must match PlayerWindow._read_ipc_command and bandcamp_player_hotkeys.ahk
SETTINGS_KEY_TO_IPC: dict[str, str] = {
    "play_pause": "playpause",
    "next_track": "next",
    "previous_track": "prev",
    "next_album": "next_album",
    "previous_album": "prev_album",
    "volume_up": "volume_up",
    "volume_down": "volume_down",
    "mute": "mute",
    "toggle_playlist": "toggle_playlist",
    "toggle_playlist_expand": "toggle_playlist_expand",
    "cycle_app_mode": "cycle_app_mode",
}

# Do not register these as dynamic hotkeys — the AHK script owns hardware media keys for these IPCs.
AHK_HARDWARE_MEDIA_NORMALIZED = frozenset(
    {
        "media_play_pause",
        "media_next",
        "media_prev",
    }
)


def _keysequence_from_user_string(text: str) -> QKeySequence:
    """Parse shortcut text as stored by the app (NativeText-style), with PortableText fallback."""
    seq = QKeySequence(text)
    if not seq.isEmpty():
        return seq
    fs = getattr(QKeySequence, "fromString", None)
    if callable(fs):
        for fmt in (
            QKeySequence.SequenceFormat.NativeText,
            QKeySequence.SequenceFormat.PortableText,
        ):
            try:
                s2 = fs(text, fmt)
            except TypeError:
                break
            if not s2.isEmpty():
                return s2
    return seq


def _combined_int_to_mods_and_key(combined: int) -> tuple[int, int]:
    """Unpack Qt6 QKeyCombination::toCombined() layout."""
    u = combined & 0xFFFFFFFF
    mods = u & _QT_KEYBOARD_MODIFIER_MASK
    key = u & (~_QT_KEYBOARD_MODIFIER_MASK & 0xFFFFFFFF)
    return mods, key


def _decode_sequence_entry_mods_and_key(entry) -> tuple[int, int] | None:
    """
    Return (keyboard_modifiers_int, qt_key_int) for the first slot of a QKeySequence.

    PySide6 normally returns a QKeyCombination-like object with .keyboardModifiers() and .key().
    Some builds expose only an int (packed combined) or an object with .toCombined().
    """
    if entry is None:
        return None
    try:
        if hasattr(entry, "keyboardModifiers") and hasattr(entry, "key"):
            km = entry.keyboardModifiers()
            k = entry.key()
            return _qt_int(km), _qt_int(k)
    except (AttributeError, TypeError, ValueError):
        pass
    combined = None
    if hasattr(entry, "toCombined"):
        try:
            combined = _qt_int(entry.toCombined())
        except (TypeError, ValueError, AttributeError):
            combined = None
    if combined is None:
        try:
            combined = _qt_int(entry)
        except (TypeError, ValueError):
            return None
    return _combined_int_to_mods_and_key(combined)


def _normalize_ahk_for_media_check(ahk: str) -> str:
    s = (ahk or "").strip().lower()
    if s.startswith("$"):
        s = s[1:]
    return s


def _modifier_bits_to_ahk_prefix(modifiers: int) -> str:
    """AHK modifier order: # ^ ! + (Win Ctrl Alt Shift)."""
    bits = int(modifiers)
    # Ignore KeypadModifier and GroupSwitch here — key tail handles keypad.
    bits &= int(
        Qt.KeyboardModifier.ControlModifier
        | Qt.KeyboardModifier.ShiftModifier
        | Qt.KeyboardModifier.AltModifier
        | Qt.KeyboardModifier.MetaModifier
    )
    out = ""
    if bits & int(Qt.KeyboardModifier.MetaModifier):
        out += "#"
    if bits & int(Qt.KeyboardModifier.ControlModifier):
        out += "^"
    if bits & int(Qt.KeyboardModifier.AltModifier):
        out += "!"
    if bits & int(Qt.KeyboardModifier.ShiftModifier):
        out += "+"
    return out


def _qt_key_to_ahk_key_tail(key: int, modifiers: int) -> str | None:
    """Non-modifier part of an AHK v2 hotkey (no prefix symbols)."""
    k = int(key)
    if k in (0, int(Qt.Key.Key_unknown)):
        return None
    if k in (
        int(Qt.Key.Key_Shift),
        int(Qt.Key.Key_Control),
        int(Qt.Key.Key_Meta),
        int(Qt.Key.Key_Alt),
        int(Qt.Key.Key_AltGr),
        int(Qt.Key.Key_Super_L),
        int(Qt.Key.Key_Super_R),
    ):
        return None

    mods = int(modifiers)

    # Numpad (Qt often sets KeypadModifier)
    if mods & int(Qt.KeyboardModifier.KeypadModifier):
        numpad_map = {
            int(Qt.Key.Key_0): "Numpad0",
            int(Qt.Key.Key_1): "Numpad1",
            int(Qt.Key.Key_2): "Numpad2",
            int(Qt.Key.Key_3): "Numpad3",
            int(Qt.Key.Key_4): "Numpad4",
            int(Qt.Key.Key_5): "Numpad5",
            int(Qt.Key.Key_6): "Numpad6",
            int(Qt.Key.Key_7): "Numpad7",
            int(Qt.Key.Key_8): "Numpad8",
            int(Qt.Key.Key_9): "Numpad9",
            int(Qt.Key.Key_Asterisk): "NumpadMult",
            int(Qt.Key.Key_Plus): "NumpadAdd",
            int(Qt.Key.Key_Minus): "NumpadSub",
            int(Qt.Key.Key_Slash): "NumpadDiv",
            int(Qt.Key.Key_Period): "NumpadDot",
            int(Qt.Key.Key_Enter): "NumpadEnter",
        }
        if k in numpad_map:
            return numpad_map[k]

    for fn in range(1, 25):
        if k == int(getattr(Qt.Key, f"Key_F{fn}")):
            return f"F{fn}"

    # Digits (main keyboard)
    if int(Qt.Key.Key_0) <= k <= int(Qt.Key.Key_9):
        return chr(k)

    # Latin letters
    if int(Qt.Key.Key_A) <= k <= int(Qt.Key.Key_Z):
        return chr(k).lower()

    named = {
        int(Qt.Key.Key_Space): "Space",
        int(Qt.Key.Key_Tab): "Tab",
        int(Qt.Key.Key_Backspace): "Backspace",
        int(Qt.Key.Key_Return): "Enter",
        int(Qt.Key.Key_Enter): "Enter",
        int(Qt.Key.Key_Escape): "Esc",
        int(Qt.Key.Key_Delete): "Del",
        int(Qt.Key.Key_Insert): "Ins",
        int(Qt.Key.Key_Pause): "Pause",
        int(Qt.Key.Key_Print): "PrintScreen",
        int(Qt.Key.Key_SysReq): "PrintScreen",
        int(Qt.Key.Key_Home): "Home",
        int(Qt.Key.Key_End): "End",
        int(Qt.Key.Key_PageUp): "PgUp",
        int(Qt.Key.Key_PageDown): "PgDn",
        int(Qt.Key.Key_Left): "Left",
        int(Qt.Key.Key_Right): "Right",
        int(Qt.Key.Key_Up): "Up",
        int(Qt.Key.Key_Down): "Down",
        int(Qt.Key.Key_CapsLock): "CapsLock",
        int(Qt.Key.Key_NumLock): "NumLock",
        int(Qt.Key.Key_ScrollLock): "ScrollLock",
        int(Qt.Key.Key_ApplicationLeft): "AppsKey",
        int(Qt.Key.Key_ApplicationRight): "AppsKey",
        int(Qt.Key.Key_Less): ",",
        int(Qt.Key.Key_Comma): ",",
        int(Qt.Key.Key_Period): ".",
        int(Qt.Key.Key_Slash): "/",
        int(Qt.Key.Key_Backslash): "\\",
        int(Qt.Key.Key_BracketLeft): "[",
        int(Qt.Key.Key_BracketRight): "]",
        int(Qt.Key.Key_Semicolon): ";",
        int(Qt.Key.Key_Apostrophe): "'",
        int(Qt.Key.Key_QuoteDbl): '"',
        int(Qt.Key.Key_QuoteLeft): "`",
        int(Qt.Key.Key_AsciiTilde): "~",
        int(Qt.Key.Key_Equal): "=",
        int(Qt.Key.Key_Minus): "-",
        int(Qt.Key.Key_BraceLeft): "[",
        int(Qt.Key.Key_BraceRight): "]",
    }
    if k in named:
        return named[k]

    # Fallback: Qt portable name (English), mapped where AHK differs.
    # Use QKeySequence(Qt.Key(...)) so we do not depend on QKeyCombination (not importable on some PySide6 builds).
    portable = QKeySequence(Qt.Key(k)).toString(QKeySequence.SequenceFormat.PortableText).strip()
    if not portable:
        return None

    portable_to_ahk = {
        "NumLock": "NumLock",
        "ScrollLock": "ScrollLock",
        "CapsLock": "CapsLock",
        "PgUp": "PgUp",
        "PgDn": "PgDn",
        "Return": "Enter",
        "Enter": "Enter",
        "Escape": "Esc",
        "Esc": "Esc",
        "Backspace": "Backspace",
        "Tab": "Tab",
        "Space": "Space",
        "Ins": "Ins",
        "Del": "Del",
        "Left": "Left",
        "Right": "Right",
        "Up": "Up",
        "Down": "Down",
        "Home": "Home",
        "End": "End",
    }
    if portable in portable_to_ahk:
        return portable_to_ahk[portable]
    if len(portable) == 1:
        ch = portable
        if ch.isalpha():
            return ch.lower()
        # AHK v2: prefix ` for some punctuation hotkeys
        if ch in ";,^!+#'\"\\":
            return "`" + ch
        return ch
    logger.debug("No AHK tail mapping for Qt key 0x%x portable=%r", k, portable)
    return None


def _ahk_from_app_ctrl_alt_style_string(text: str) -> str | None:
    """
    Parse 'Ctrl+Alt+Right' style strings produced by KeyboardShortcutCaptureHelper
    (English modifier names + Qt key display name). Primary path for global hotkeys
    because some PySide6 builds decode QKeySequence[0] unreliably.
    """
    if "+" not in text:
        return None
    parts = [p.strip() for p in text.split("+")]
    if len(parts) < 2:
        return None
    mod_canon: list[str] = []
    mod_synonyms = {
        "Ctrl": "Ctrl",
        "Control": "Ctrl",
        "Shift": "Shift",
        "Alt": "Alt",
        "Meta": "Meta",
        "Win": "Meta",
        "Windows": "Meta",
    }
    for j in range(len(parts) - 1):
        c = mod_synonyms.get(parts[j])
        if c is None:
            return None
        mod_canon.append(c)
    key_name = parts[-1]
    if not key_name:
        return None

    mod_set = set(mod_canon)
    prefix = ""
    for label in ("Meta", "Ctrl", "Alt", "Shift"):
        if label in mod_set:
            prefix += {"Meta": "#", "Ctrl": "^", "Alt": "!", "Shift": "+"}[label]

    name_map = {
        "Space": "Space",
        "Tab": "Tab",
        "Backspace": "Backspace",
        "Return": "Enter",
        "Enter": "Enter",
        "Esc": "Esc",
        "Escape": "Esc",
        "Ins": "Ins",
        "Del": "Del",
        "Left": "Left",
        "Right": "Right",
        "Up": "Up",
        "Down": "Down",
        "Home": "Home",
        "End": "End",
        "PgUp": "PgUp",
        "PgDn": "PgDn",
        "Page Up": "PgUp",
        "Page Down": "PgDn",
        "Caps Lock": "CapsLock",
        "Num Lock": "NumLock",
        "Scroll Lock": "ScrollLock",
        "Print Screen": "PrintScreen",
        "Pause": "Pause",
        "Apps": "AppsKey",
    }
    if key_name in name_map:
        tail = name_map[key_name]
    elif len(key_name) == 1:
        ch = key_name
        if ch.isalpha():
            tail = ch.lower()
        else:
            tail = _escape_ahk_key_tail(ch)
    elif key_name.startswith("F") and key_name[1:].isdigit():
        n = int(key_name[1:])
        if 1 <= n <= 24:
            tail = f"F{n}"
        else:
            return None
    else:
        seq2 = _keysequence_from_user_string(key_name)
        if seq2.isEmpty() or seq2.count() < 1:
            return None
        dec2 = _decode_sequence_entry_mods_and_key(seq2[0])
        if not dec2:
            return None
        m2, k2 = dec2
        if int(m2) != 0:
            return None
        tail = _qt_key_to_ahk_key_tail(k2, m2)
        if not tail:
            return None

    return prefix + _escape_ahk_key_tail(tail)


def qt_shortcut_string_to_ahk_hotkey(shortcut_str: str) -> str | None:
    """Convert a single-chord shortcut string (as stored in settings) to an AHK v2 hotkey string, or None."""
    text = _normalize_shortcut_display_text(shortcut_str)
    if not text:
        return None
    # App always stores shortcuts as "Ctrl+Alt+…" text; parse that first (reliable across PySide6 builds).
    if "+" in text:
        fb = _ahk_from_app_ctrl_alt_style_string(text)
        if fb:
            return fb
    seq = _keysequence_from_user_string(text)
    if seq.isEmpty():
        fb = _ahk_from_app_ctrl_alt_style_string(text)
        if fb:
            return fb
        logger.debug("QKeySequence could not parse shortcut %r", text)
        return None
    n = seq.count()
    if n > 1:
        logger.debug("Multi-chord shortcut: using first chord only for global hotkeys (%r)", text)
    try:
        entry = seq[0]
    except Exception:
        logger.debug("QKeySequence has no [0] for %r", text)
        return _ahk_from_app_ctrl_alt_style_string(text)
    decoded = _decode_sequence_entry_mods_and_key(entry)
    if not decoded:
        return _ahk_from_app_ctrl_alt_style_string(text)
    mods, key = decoded
    tail = _qt_key_to_ahk_key_tail(key, mods)
    if not tail:
        fb = _ahk_from_app_ctrl_alt_style_string(text)
        if fb:
            return fb
        logger.debug("No AHK key tail for shortcut %r (key=0x%x mods=0x%x)", text, int(key), int(mods))
        return None
    prefix = _modifier_bits_to_ahk_prefix(mods)
    # If Qt gave no modifiers but the stored string clearly has some, trust the string (some PySide6 builds).
    if not prefix and any(f"{m}+" in text for m in ("Ctrl", "Alt", "Shift", "Meta")):
        fb = _ahk_from_app_ctrl_alt_style_string(text)
        if fb:
            return fb
    return prefix + _escape_ahk_key_tail(tail)


def _ipc_skipped_for_hardware_media(ipc: str, ahk: str) -> bool:
    if _normalize_ahk_for_media_check(ahk) not in AHK_HARDWARE_MEDIA_NORMALIZED:
        return False
    # Only skip when the command duplicates what hardware media keys already send globally.
    return ipc in ("playpause", "next", "prev")


def build_global_hotkey_bindings(
    settings_shortcuts: dict,
    default_shortcuts: dict,
) -> list[tuple[str, str]]:
    """
    Return ordered (ipc, ahk) pairs. First row wins if the user somehow assigned the same chord twice.
    """
    seen_ahk: set[str] = set()
    out: list[tuple[str, str]] = []

    for settings_key, ipc in SETTINGS_KEY_TO_IPC.items():
        raw = effective_keyboard_shortcut(settings_key, settings_shortcuts, default_shortcuts)
        if not raw:
            continue
        ahk = qt_shortcut_string_to_ahk_hotkey(str(raw))
        if not ahk:
            logger.debug("Could not map shortcut %r (%s) for IPC %s", raw, settings_key, ipc)
            continue
        if _ipc_skipped_for_hardware_media(ipc, ahk):
            logger.debug(
                "Skipping global binding for %s (%r) — hardware media keys in the helper already send this.",
                ipc,
                raw,
            )
            continue
        norm = ahk.strip()
        if norm in seen_ahk:
            logger.debug("Skipping duplicate global hotkey %r for IPC %s", ahk, ipc)
            continue
        seen_ahk.add(norm)
        out.append((ipc, ahk))
    return out


def write_global_hotkeys_tab(
    output_dir: Path,
    settings_shortcuts: dict,
    default_shortcuts: dict,
) -> Path | None:
    """
    Write UTF-8 tab file next to the app. Returns path if written, None on total failure.
    """
    try:
        output_dir = Path(output_dir)
        output_dir.mkdir(parents=True, exist_ok=True)
        path = output_dir / GLOBAL_HOTKEYS_TAB_FILENAME
        bindings = build_global_hotkey_bindings(settings_shortcuts, default_shortcuts)
        if not bindings and default_shortcuts:
            logger.warning(
                "Global hotkeys tab has no bindings (expected rows like: next<TAB>^!Right). "
                "Keep bandcamp_player_hotkeys.ahk in the same folder as this file."
            )
        header = (
            "; bandcamp_player_global_hotkeys.tab - generated by Beni's Bandcamp Player.\n"
            "; Lines: ipc_command<TAB>ahk_hotkey_string (one binding per line).\n"
            "; Place bandcamp_player_hotkeys.ahk in this same folder so it can read this file.\n"
            "; Media Play/Pause, Media Next, and Media Previous are fixed in the .ahk script (not listed here).\n"
            "; After changing Keyboard Shortcuts, the helper reloads this file every few seconds.\n"
            "\n"
        )
        body = "".join(f"{ipc}\t{ahk}\n" for ipc, ahk in bindings)
        path.write_text(header + body, encoding="utf-8")
        return path
    except OSError as e:
        logger.debug("Could not write global hotkeys tab: %s", e)
        return None
