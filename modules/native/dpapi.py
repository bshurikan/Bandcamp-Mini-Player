"""Windows DPAPI (CryptProtectData) for small secrets: readable only by the same Windows user on this PC."""

from __future__ import annotations

import ctypes
import sys
from ctypes import wintypes
from typing import Optional

_ENTROPY = b"BeniBandcampPlayer.session.v1"
_CRYPTPROTECT_UI_FORBIDDEN = 0x01


class _Blob(ctypes.Structure):
    _fields_ = [("cbData", wintypes.DWORD), ("pbData", ctypes.POINTER(ctypes.c_char))]


def _blob(data: bytes) -> tuple[_Blob, ctypes.Array]:
    buf = ctypes.create_string_buffer(data, len(data))
    return _Blob(len(data), ctypes.cast(buf, ctypes.POINTER(ctypes.c_char))), buf


def available() -> bool:
    return sys.platform == "win32"


def _call(fn_name: str, data: bytes) -> Optional[bytes]:
    if not available():
        return None
    crypt32 = ctypes.windll.crypt32
    kernel32 = ctypes.windll.kernel32
    src, _src_buf = _blob(data)
    entropy, _entropy_buf = _blob(_ENTROPY)
    out = _Blob()
    fn = getattr(crypt32, fn_name)
    ok = fn(ctypes.byref(src), None, ctypes.byref(entropy), None, None, _CRYPTPROTECT_UI_FORBIDDEN, ctypes.byref(out))
    if not ok:
        return None
    try:
        return ctypes.string_at(out.pbData, out.cbData)
    finally:
        kernel32.LocalFree(out.pbData)


def protect(data: bytes) -> Optional[bytes]:
    return _call("CryptProtectData", data)


def unprotect(data: bytes) -> Optional[bytes]:
    return _call("CryptUnprotectData", data)
