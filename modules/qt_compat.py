"""Qt binding helpers — PySide6 (LGPL).

Centralizes shiboken lifetime checks and version strings used for diagnostics.
"""

from __future__ import annotations

import json
from collections.abc import Mapping, Sequence

try:
    from shiboken6 import isValid as _shiboken_is_valid
except ImportError:  # pragma: no cover
    _shiboken_is_valid = None

try:
    from PySide6.QtCore import qVersion

    QT_VERSION_STR = qVersion()
except Exception:  # pragma: no cover
    QT_VERSION_STR = "unknown"

try:
    from PySide6 import __version__ as PYSIDE_VERSION_STR
except ImportError:  # pragma: no cover
    PYSIDE_VERSION_STR = "unknown"


def is_qobject_deleted(obj) -> bool:
    """True when the C++ QObject wrapper has been destroyed."""
    if obj is None:
        return True
    if _shiboken_is_valid is None:
        return False
    try:
        return not _shiboken_is_valid(obj)
    except Exception:
        return False


def qobject_signal_has_receivers(obj, signal_name: str) -> bool:
    """True when at least one slot is connected to a QObject signal.

    PySide6 requires the signal name as ``str`` (e.g. ``"clicked"``), not a SignalInstance.
    """
    if obj is None:
        return False
    try:
        return int(obj.receivers(signal_name)) > 0
    except Exception:
        return False


_webengine_js_patch_installed = False


def normalize_webengine_js_result(result):
    """Convert ``runJavaScript`` callback values to plain Python types.

    PySide6 may deliver JS objects/arrays as JSON strings, QJsonValue, QVariant,
    or mapping/sequence types that fail ``isinstance(..., dict|list)``.
    """
    if result is None:
        return None

    try:
        from PySide6.QtCore import QJsonValue

        if isinstance(result, QJsonValue):
            if result.isUndefined() or result.isNull():
                return None
            if result.isArray():
                arr = result.toArray()
                return [
                    normalize_webengine_js_result(arr.at(i))
                    for i in range(arr.size())
                ]
            if result.isObject():
                obj = result.toObject()
                return {
                    str(k): normalize_webengine_js_result(obj.value(k))
                    for k in obj.keys()
                }
            if result.isString():
                return result.toString()
            if result.isBool():
                return result.toBool()
            if result.isDouble():
                return result.toDouble()
    except Exception:
        pass

    try:
        from PySide6.QtCore import QVariant

        if isinstance(result, QVariant):
            if hasattr(result, "isValid") and not result.isValid():
                return None
            if hasattr(result, "toPyObject"):
                converted = result.toPyObject()
            elif hasattr(result, "value"):
                converted = result.value()
            else:
                converted = None
            if converted is not None and converted is not result:
                return normalize_webengine_js_result(converted)
            return None
    except Exception:
        pass

    for meth in ("toVariant", "toPython", "toPyObject"):
        conv = getattr(result, meth, None)
        if callable(conv):
            try:
                converted = conv()
            except Exception:
                continue
            if converted is not None and converted is not result:
                return normalize_webengine_js_result(converted)

    if isinstance(result, str):
        s = result.strip()
        if not s:
            return None
        # Callback scripts are JSON.stringify-wrapped (objects, arrays, strings, numbers, bools).
        try:
            return json.loads(s)
        except json.JSONDecodeError:
            pass
        if s in ("null", "undefined"):
            return None
        return result

    if isinstance(result, dict):
        return result

    if isinstance(result, Mapping):
        try:
            return dict(result)
        except Exception:
            pass

    if isinstance(result, list):
        return result

    if isinstance(result, tuple):
        return list(result)

    if isinstance(result, Sequence) and not isinstance(result, (str, bytes, bytearray)):
        try:
            return list(result)
        except Exception:
            pass

    return result


from PySide6.QtCore import QObject, Slot


def js_is_balanced_paren_expression(script: str) -> bool:
    """True when *script* is one parenthesized JS expression (e.g. ``(42)``)."""
    s = (script or "").strip()
    if s.endswith(";"):
        s = s[:-1].strip()
    if not s.startswith("("):
        return False
    depth = 0
    for i, ch in enumerate(s):
        if ch == "(":
            depth += 1
        elif ch == ")":
            depth -= 1
            if depth == 0:
                return i == len(s) - 1
    return False


def js_is_direct_callback_expression(script: str) -> bool:
    """True when ``var __bp_r=(script)`` is valid (IIFE invoke, parenthesized expr, etc.)."""
    s = (script or "").strip()
    if s.endswith(";"):
        s = s[:-1].strip()
    if not s:
        return False
    if js_is_balanced_paren_expression(s):
        return True
    # IIFE invoke: (function () { ... })() — outer parens close before trailing ().
    if s.startswith("(") and s.endswith(")()"):
        return True
    return False


def wrap_js_body_as_returning_iife(body: str) -> str:
    """Wrap statement-list JS in one IIFE so callback ``runJavaScript`` can parenthesize it safely."""
    body = (body or "").strip()
    if not body:
        return "(function(){return null;})();"
    if js_is_direct_callback_expression(body):
        return body if body.endswith(";") else body + ";"
    return f"(function() {{\n{body}\n}})();"


def _wrap_script_for_json_callback(script: str) -> str:
    """PySide6 often delivers JS arrays/objects as ``None``; stringify then parse in Python."""
    s = (script or "").strip()
    if s.endswith(";"):
        s = s[:-1].strip()
    if js_is_direct_callback_expression(s):
        expr = s
    else:
        # Legacy statement-list scripts (helper defs + return) — must not double-wrap IIFEs.
        expr = f"(function(){{{s}}})()"
    return (
        "(function(){try{var __bp_r=" + expr + ";"
        "if(typeof __bp_r==='undefined')return null;"
        "return JSON.stringify(__bp_r);"
        "}catch(e){return null;}})();"
    )


class _WebEngineJsCallbackReceiver(QObject):
    """Hold a Python callback alive until PySide6 delivers the JS result via @Slot."""

    _pending: list["_WebEngineJsCallbackReceiver"] = []

    def __init__(self, fn):
        super().__init__()
        self._fn = fn
        _WebEngineJsCallbackReceiver._pending.append(self)

    @Slot(object)
    def deliver(self, result):
        try:
            self._fn(normalize_webengine_js_result(result))
        except Exception:
            pass
        finally:
            try:
                _WebEngineJsCallbackReceiver._pending.remove(self)
            except ValueError:
                pass
            try:
                self.deleteLater()
            except Exception:
                pass


def webengine_page_run_javascript(page, script, *args):
    """PySide6-safe ``QWebEnginePage.runJavaScript`` (C++ binding ignores monkey-patches).

    Supports ``(script)``, ``(script, callback)``, ``(script, worldId)``,
    and ``(script, worldId, callback)``.
    """
    shim_run = getattr(page, "native_run_javascript", None)
    if shim_run is not None:
        return shim_run(script, *args)

    from PySide6.QtWebEngineCore import QWebEnginePage

    native_run = QWebEnginePage.runJavaScript

    callback = None
    world_id = 0
    if len(args) == 1:
        if callable(args[0]):
            callback = args[0]
        else:
            world_id = int(args[0])
    elif len(args) >= 2:
        world_id = int(args[0])
        if callable(args[1]):
            callback = args[1]

    if callback is None:
        if not args:
            return native_run(page, script)
        try:
            return native_run(page, script, world_id)
        except TypeError:
            return native_run(page, script)

    receiver = _WebEngineJsCallbackReceiver(callback)
    payload = _wrap_script_for_json_callback(script)
    try:
        return native_run(page, payload, world_id, receiver.deliver)
    except TypeError:
        return native_run(page, payload, receiver.deliver)


def webengine_js_callback(fn):
    """Legacy helper; prefer ``webengine_page_run_javascript`` for new code."""
    if fn is None:
        return None
    if getattr(fn, "__webengine_js_wrapped__", False):
        return fn

    from PySide6.QtCore import Slot

    @Slot(object)
    def _wrapper(result):
        return fn(normalize_webengine_js_result(result))

    _wrapper.__webengine_js_wrapped__ = True
    _wrapper.__name__ = getattr(fn, "__name__", "webengine_js_callback")
    return _wrapper


def install_webengine_runjavascript_callback_patch() -> None:
    """No-op kept for startup compatibility; use ``BandcampOnlyWebEnginePage.runJavaScript`` override."""
    global _webengine_js_patch_installed
    _webengine_js_patch_installed = True
