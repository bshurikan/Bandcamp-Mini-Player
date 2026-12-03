"""Call QMediaPlayer transport methods with the Python GIL released.

Qt's FFmpeg backend implements stop()/setSource() (and sometimes play/pause/seek) as *blocking*
cross-thread invocations into its worker threads. The app installs a Python ``QApplication.notify``
override, so those worker threads need the GIL to dispatch the event; calling the method through
PySide keeps the GIL held on the main thread and the process deadlocks. ctypes releases the GIL
around foreign calls, which breaks the cycle. Falls back to the PySide call when unavailable.
"""

from __future__ import annotations

import ctypes
import logging
import os
import sys

from PySide6.QtCore import QUrl
from PySide6.QtMultimedia import QMediaPlayer

logger = logging.getLogger(__name__)

_SYMBOLS = {
    "stop": ("?stop@QMediaPlayer@@QEAAXXZ", (ctypes.c_void_p,)),
    "play": ("?play@QMediaPlayer@@QEAAXXZ", (ctypes.c_void_p,)),
    "pause": ("?pause@QMediaPlayer@@QEAAXXZ", (ctypes.c_void_p,)),
    "setSource": ("?setSource@QMediaPlayer@@QEAAXAEBVQUrl@@@Z", (ctypes.c_void_p, ctypes.c_void_p)),
    "setPosition": ("?setPosition@QMediaPlayer@@QEAAX_J@Z", (ctypes.c_void_p, ctypes.c_longlong)),
}


def _load() -> dict:
    if sys.platform != "win32" or ctypes.sizeof(ctypes.c_void_p) != 8:
        return {}
    try:
        import PySide6
        import shiboken6  # noqa: F401

        lib = ctypes.CDLL(os.path.join(os.path.dirname(PySide6.__file__), "Qt6Multimedia.dll"))
        out = {}
        for key, (sym, args) in _SYMBOLS.items():
            fn = getattr(lib, sym)
            fn.restype = None
            fn.argtypes = list(args)
            out[key] = fn
        return out
    except Exception as exc:
        logger.warning("[Native] GIL-free QMediaPlayer calls unavailable (%s); using PySide calls", exc)
        return {}


_FNS = _load()


def _ptr(obj) -> int:
    import shiboken6

    return shiboken6.getCppPointer(obj)[0]


class NoGilPlayer:
    """Thin proxy over a QMediaPlayer whose transport calls release the GIL."""

    def __init__(self, player: QMediaPlayer):
        self._player = player

    def _call(self, name: str, *args) -> bool:
        fn = _FNS.get(name)
        if fn is None:
            return False
        try:
            fn(_ptr(self._player), *args)
            return True
        except Exception:
            logger.exception("[Native] GIL-free %s failed; falling back", name)
            return False

    def stop(self) -> None:
        if not self._call("stop"):
            self._player.stop()

    def play(self) -> None:
        if not self._call("play"):
            self._player.play()

    def pause(self) -> None:
        if not self._call("pause"):
            self._player.pause()

    def setPosition(self, ms: int) -> None:
        if not self._call("setPosition", int(ms)):
            self._player.setPosition(int(ms))

    def setSource(self, url: QUrl) -> None:
        if not self._call("setSource", _ptr(url)):
            self._player.setSource(url)

    def __getattr__(self, name):
        return getattr(self._player, name)
