"""Local buffering of Bandcamp CDN streams for native playback.

Qt/FFmpeg reading live HTTPS (or a still-growing temp file via QIODevice) underruns/stutters.
We download each track fully to a temp ``.mp3``, then play the completed ``file://`` path.
The next track is prefetched to disk while the current one plays so album navigation stays snappy.
"""

from __future__ import annotations

import logging
import os
import tempfile
import threading
import urllib.error
import urllib.request
from pathlib import Path
from typing import Optional

from PySide6.QtCore import QIODevice, QObject, Signal

logger = logging.getLogger(__name__)

# ~16s of 128 kbps MP3 — enough headroom before play without a long first-audio wait.
START_BYTES = 256 * 1024
CHUNK_BYTES = 64 * 1024


def _download_stream(url: str, write_chunk, *, should_stop, timeout: float = 60.0) -> None:
    """Stream *url* to *write_chunk(bytes)*; raise on HTTP/network failure."""
    try:
        from modules.bandcamp_http import bandcamp_http_impersonation_available, _session
    except Exception:
        bandcamp_http_impersonation_available = lambda: False  # type: ignore
        _session = None  # type: ignore

    if bandcamp_http_impersonation_available() and _session is not None:
        resp = _session().get(url, stream=True, timeout=(10, timeout), allow_redirects=True)
        if resp.status_code >= 400:
            raise urllib.error.HTTPError(
                url, resp.status_code, getattr(resp, "reason", "") or "", None, None
            )
        try:
            for chunk in resp.iter_content(chunk_size=CHUNK_BYTES):
                if should_stop():
                    return
                if chunk:
                    write_chunk(chunk)
        finally:
            try:
                resp.close()
            except Exception:
                pass
        return

    req = urllib.request.Request(url, method="GET")
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        while True:
            if should_stop():
                return
            chunk = resp.read(CHUNK_BYTES)
            if not chunk:
                return
            write_chunk(chunk)


class GrowingFileDevice(QIODevice):
    """Read-only QIODevice over a file that may still be growing on disk."""

    def __init__(self, path: str, parent: Optional[QObject] = None) -> None:
        super().__init__(parent)
        self._path = path
        self._pos = 0
        self._size = 0
        self._done = False
        self._lock = threading.Lock()
        self._fh: Optional[object] = None
        self.open(QIODevice.OpenModeFlag.ReadOnly)

    def update(self, size: int, *, done: bool = False) -> None:
        with self._lock:
            self._size = max(0, int(size))
            if done:
                self._done = True

    def isSequential(self) -> bool:
        return False

    def size(self) -> int:
        with self._lock:
            return int(self._size)

    def pos(self) -> int:
        with self._lock:
            return int(self._pos)

    def seek(self, pos: int) -> bool:
        pos = max(0, int(pos))
        with self._lock:
            if pos > self._size and not self._done:
                return False
            if pos > self._size:
                pos = self._size
            self._pos = pos
        return super().seek(pos)

    def atEnd(self) -> bool:
        with self._lock:
            return bool(self._done and self._pos >= self._size)

    def bytesAvailable(self) -> int:
        with self._lock:
            avail = max(0, self._size - self._pos)
        return avail + super().bytesAvailable()

    def _ensure_fh(self):
        if self._fh is None:
            self._fh = open(self._path, "rb", buffering=0)
        return self._fh

    def readData(self, maxlen: int) -> bytes:  # noqa: N802 - Qt API
        if maxlen <= 0:
            return b""
        with self._lock:
            pos = self._pos
            size = self._size
        if pos >= size:
            return b""
        to_read = min(int(maxlen), size - pos)
        try:
            fh = self._ensure_fh()
            fh.seek(pos)
            data = fh.read(to_read) or b""
        except Exception:
            return b""
        with self._lock:
            self._pos = pos + len(data)
        return data

    def close(self) -> bool:
        try:
            if self._fh is not None:
                self._fh.close()
        except Exception:
            pass
        self._fh = None
        return super().close()


class StreamDiskBuffer(QObject):
    """Download a CDN stream to a temp file; emit when enough bytes exist to start playback."""

    readyToPlay = Signal(object)  # self
    downloadFinished = Signal(object)  # self
    failed = Signal(object, str)  # self, message

    def __init__(self, url: str, *, start_bytes: int = START_BYTES, parent: Optional[QObject] = None) -> None:
        super().__init__(parent)
        self.url = (url or "").strip()
        self.start_bytes = max(64 * 1024, int(start_bytes))
        self.path = ""
        self.bytes_written = 0
        self.done = False
        self.error = ""
        self.device: Optional[GrowingFileDevice] = None
        self._cancel = threading.Event()
        self._ready_emitted = False
        self._thread: Optional[threading.Thread] = None

    def start(self) -> None:
        if self._thread is not None:
            return
        self._thread = threading.Thread(target=self._run, name="native-disk-buffer", daemon=True)
        self._thread.start()

    def cancel(self) -> None:
        self._cancel.set()

    def is_ready(self) -> bool:
        return self.bytes_written >= self.start_bytes or self.done

    def ensure_device(self) -> Optional[GrowingFileDevice]:
        """Create the QIODevice on the owning (GUI) thread when playback needs it."""
        if self.device is not None:
            self.device.update(self.bytes_written, done=self.done)
            return self.device
        if not self.path:
            return None
        self.device = GrowingFileDevice(self.path, self)
        self.device.update(self.bytes_written, done=self.done)
        return self.device

    def cleanup_file(self) -> None:
        self.cancel()
        path = self.path
        self.path = ""
        if self.device is not None:
            try:
                self.device.close()
            except Exception:
                pass
            self.device = None
        if path:
            try:
                os.unlink(path)
            except Exception:
                pass

    def _run(self) -> None:
        if not self.url:
            self.failed.emit(self, "Empty stream URL")
            return
        tmp = None
        try:
            tmp = tempfile.NamedTemporaryFile(
                prefix="bandcamp_native_",
                suffix=".mp3",
                delete=False,
            )
            self.path = tmp.name

            def write_chunk(chunk: bytes) -> None:
                tmp.write(chunk)
                tmp.flush()
                self.bytes_written += len(chunk)
                # Device is created on the GUI thread; update is lock-safe if it already exists.
                device = self.device
                if device is not None:
                    device.update(self.bytes_written, done=False)
                if not self._ready_emitted and self.bytes_written >= self.start_bytes:
                    self._ready_emitted = True
                    self.readyToPlay.emit(self)

            _download_stream(self.url, write_chunk, should_stop=self._cancel.is_set)
            try:
                tmp.flush()
            except Exception:
                pass
            try:
                tmp.close()
            except Exception:
                pass
            tmp = None
            if self._cancel.is_set():
                return
            self.done = True
            device = self.device
            if device is not None:
                device.update(self.bytes_written, done=True)
            if not self._ready_emitted:
                # Short tracks may finish under START_BYTES.
                self._ready_emitted = True
                self.readyToPlay.emit(self)
            self.downloadFinished.emit(self)
            logger.info(
                "[Native] local buffer complete (%s bytes) %s",
                self.bytes_written,
                Path(self.path).name if self.path else "",
            )
        except Exception as e:
            self.error = str(e) or "download failed"
            logger.warning("[Native] local buffer failed: %s", self.error)
            try:
                if tmp is not None:
                    tmp.close()
            except Exception:
                pass
            self.failed.emit(self, self.error)
