"""QMediaPlayer-based Bandcamp playback (no browser).

The engine owns exactly one release (album or single) at a time. Navigation policy can live in the
app: with ``auto_advance=False`` the engine only reports ``trackFinished`` and the app picks what
plays next; otherwise it walks the release via ``set_next_index_provider`` and emits
``releaseFinished`` at the end.
"""

from __future__ import annotations

import logging
import os
import threading
import time
from typing import Callable, Optional

import numpy as np
from PySide6.QtCore import QCoreApplication, QObject, QUrl, Signal
from PySide6.QtMultimedia import (
    QAudioBufferOutput,
    QAudioDevice,
    QAudioFormat,
    QAudioOutput,
    QMediaDevices,
    QMediaPlayer,
    QPlaybackOptions,
)

from modules.bandcamp_http import bandcamp_resolve_redirect
from modules.native.qt_nogil import NoGilPlayer
from modules.native.release import Release, release_from_tralbum
from modules.native.stream_buffer import StreamDiskBuffer

logger = logging.getLogger(__name__)

SAMPLE_RATE = 44100
FFT_SIZE = 2048
_RING_SIZE = FFT_SIZE * 2

# resolver(url, fresh) -> tralbum dict (desktop data-tralbum or mobile API JSON) or None.
# ``fresh=True`` must bypass any memo: stream URLs inside carry expiring tokens.
Resolver = Callable[[str, bool], Optional[dict]]
NextIndexProvider = Callable[[Release, int], Optional[int]]


def _sequential_next(release: Release, index: int) -> Optional[int]:
    nxt = release.first_playable(index + 1, 1)
    return nxt if nxt >= 0 else None


class PlaybackEngine(QObject):
    releaseLoaded = Signal(object)          # Release
    loadFailed = Signal(str, str)           # url, message
    trackChanged = Signal(int)              # track index within release
    playingChanged = Signal(bool)
    positionChanged = Signal(int, int)      # position ms, duration ms
    releaseFinished = Signal()              # last track ended (no next index)
    trackFinished = Signal(int)             # natural end of track index (auto_advance=False)
    errorOccurred = Signal(str)
    timingReported = Signal(dict)           # {"resolve_ms", "first_audio_ms"}

    _resolvedSig = Signal(int, object, str, str)  # gen, release|None, url, error
    _streamSig = Signal(int, int, str)            # gen, index, cdn url

    def __init__(self, resolver: Resolver, parent: Optional[QObject] = None) -> None:
        super().__init__(parent)
        self._resolver = resolver
        self._next_index: NextIndexProvider = _sequential_next
        self.auto_advance = True

        self.player = NoGilPlayer(QMediaPlayer(self))
        # Prefer robust playback buffering over low-latency streaming (Bandcamp CDN MP3 over HTTP).
        try:
            _opts = QPlaybackOptions()
            _opts.setPlaybackIntent(QPlaybackOptions.PlaybackIntent.Playback)
            _opts.setNetworkTimeout(30000)  # ms; survive brief CDN/network hiccups
            self.player.setPlaybackOptions(_opts)
        except Exception:
            logger.debug("[Native] QPlaybackOptions unavailable; using backend defaults", exc_info=True)
        self.output = QAudioOutput(self)
        self.player.setAudioOutput(self.output)
        self._volume = 1.0
        self._muted = False
        self._was_stalled = False
        # QAudioOutput captures the system default at construction and does not follow later
        # Windows default-device changes. WebEngine used to; rebind when outputs change.
        self._media_devices = QMediaDevices(self)
        self._bound_output_id = ""
        self._sync_default_audio_output(force=True, reason="startup")
        self._media_devices.audioOutputsChanged.connect(self._on_audio_outputs_changed)
        fmt = QAudioFormat()
        fmt.setSampleRate(SAMPLE_RATE)
        fmt.setChannelCount(2)
        fmt.setSampleFormat(QAudioFormat.SampleFormat.Float)
        self._tap = QAudioBufferOutput(fmt, self)
        self.player.setAudioBufferOutput(self._tap)
        self._tap.audioBufferReceived.connect(self._on_buffer)

        self.player.mediaStatusChanged.connect(self._on_media_status)
        self.player.playbackStateChanged.connect(
            lambda s: self.playingChanged.emit(s == QMediaPlayer.PlaybackState.PlayingState)
        )
        self.player.positionChanged.connect(lambda p: self.positionChanged.emit(p, self.player.duration()))
        self.player.durationChanged.connect(lambda d: self.positionChanged.emit(self.player.position(), d))
        self.player.errorOccurred.connect(self._on_player_error)
        self._resolvedSig.connect(self._on_resolved)
        self._streamSig.connect(self._on_stream_ready)
        app = QCoreApplication.instance()
        if app is not None:
            app.aboutToQuit.connect(self.shutdown)

        self.release: Optional[Release] = None
        self.index = -1
        self._gen = 0
        self._pending: tuple[Optional[int], int, bool] = (0, 0, True)
        self._loading_url = ""
        self._pending_seek = 0
        self._autoplay = True
        self._awaiting_stream = False
        self._stream_cache: dict[int, str] = {}
        self._buffers: dict[int, StreamDiskBuffer] = {}
        self._playing_buffer: Optional[StreamDiskBuffer] = None
        self._awaiting_local = False
        self._resume_after_local_complete = False
        self._retried: Optional[tuple[str, int]] = None
        self._load_t0: Optional[float] = None
        self._play_t0: Optional[float] = None
        self._timing: dict = {}

        self._ring = np.zeros(_RING_SIZE, dtype=np.float32)
        self._window = np.hanning(FFT_SIZE).astype(np.float32)
        self._last_buffer_mono = 0.0

    # ------------------------------------------------------------------ policy

    def set_next_index_provider(self, provider: Optional[NextIndexProvider]) -> None:
        """Override in-release ordering (shuffle / repeat). ``None`` restores sequential."""
        self._next_index = provider or _sequential_next

    # ------------------------------------------------------------------ loading

    def load(self, url: str, *, track_index: Optional[int] = 0, position_ms: int = 0,
             autoplay: bool = True, fresh: bool = False) -> None:
        """Resolve *url* off-thread, then start *track_index* (first playable at/after it).

        ``track_index=None`` only resolves the release (``releaseLoaded``) without selecting a track.
        """
        url = (url or "").strip()
        if not url:
            return
        self._gen += 1
        gen = self._gen
        idx = None if track_index is None else max(0, int(track_index))
        self._pending = (idx, max(0, int(position_ms)), bool(autoplay))
        self._loading_url = url
        self._load_t0 = time.perf_counter()
        self.player.stop()
        if track_index is None:
            self.player.setSource(QUrl())
            self.release = None
            self.index = -1
        threading.Thread(
            target=self._resolve_worker, args=(gen, url, fresh), name="native-resolve", daemon=True
        ).start()

    def _resolve_worker(self, gen: int, url: str, fresh: bool) -> None:
        try:
            tralbum = self._resolver(url, fresh)
            release = release_from_tralbum(tralbum, url) if tralbum else None
            error = "" if release else "No playable data for this release"
        except Exception as e:  # resolver/network failures must never kill the worker silently
            msg = str(e) or "Could not load release"
            if "rate-limited" in msg.lower():
                logger.warning("[Native] resolve deferred for %s: %s", url[:80], msg)
            else:
                logger.debug("[Native] resolve failed for %s: %s", url[:80], e)
            release, error = None, msg
        self._resolvedSig.emit(gen, release, url, error)

    def _on_resolved(self, gen: int, release: Optional[Release], url: str, error: str) -> None:
        if gen != self._gen:
            return
        self._loading_url = ""
        if release is None:
            self.loadFailed.emit(url, error)
            return
        self.release = release
        self._stream_cache.clear()
        self._clear_buffers(keep=set())
        self._timing = {"resolve_ms": int((time.perf_counter() - (self._load_t0 or time.perf_counter())) * 1000)}
        self.releaseLoaded.emit(release)
        index, position, autoplay = self._pending
        if index is None:
            first = release.first_playable(0, 1)
            if first >= 0:
                self._resolve_stream_async(first)
            return
        self.play_track(index, position_ms=position, autoplay=autoplay)

    def is_resolving(self) -> bool:
        return bool(self._loading_url)

    # ------------------------------------------------------------------ transport

    def play_track(self, index: int, *, position_ms: int = 0, autoplay: bool = True) -> bool:
        if not self.release:
            return False
        index = self.release.first_playable(max(0, int(index)), 1)
        if index < 0:
            self.errorOccurred.emit("No streamable tracks on this release")
            return False
        self.index = index
        self._pending_seek = max(0, int(position_ms))
        self._autoplay = autoplay
        self._resume_after_local_complete = False
        self._awaiting_local = False
        self.player.stop()
        self._detach_playing_buffer()
        self._play_t0 = time.perf_counter() if autoplay else None
        self.trackChanged.emit(index)
        keep = {index}
        nxt = self._next_index(self.release, index)
        if nxt is not None:
            keep.add(nxt)
        self._clear_buffers(keep=keep)
        cached = self._stream_cache.get(index)
        if cached:
            self._start_local_buffer(index, cached)
        else:
            self._awaiting_stream = True
            self._resolve_stream_async(index)
        return True

    def _resolve_stream_async(self, index: int) -> None:
        if not self.release or not (0 <= index < len(self.release.tracks)):
            return
        gen, src = self._gen, self.release.tracks[index].stream_url
        if not src:
            return
        threading.Thread(
            target=lambda: self._streamSig.emit(gen, index, bandcamp_resolve_redirect(src)),
            name="native-stream",
            daemon=True,
        ).start()

    def _on_stream_ready(self, gen: int, index: int, url: str) -> None:
        if gen != self._gen:
            return
        if not url:
            if self._awaiting_stream and index == self.index:
                self._awaiting_stream = False
                self.errorOccurred.emit("No stream URL for this track")
            return
        self._stream_cache[index] = url
        if self._awaiting_stream and index == self.index:
            self._awaiting_stream = False
            self._start_local_buffer(index, url)
        elif index != self.index and index not in self._buffers:
            # Prefetch resolved next-track CDN into a local file while current plays.
            self._start_local_buffer(index, url, play_when_ready=False)

    def _start_local_buffer(self, index: int, cdn_url: str, *, play_when_ready: bool = True) -> None:
        existing = self._buffers.get(index)
        if existing is not None and existing.url == cdn_url and not existing.error:
            if play_when_ready and index == self.index:
                # Only play complete files — FFmpeg stutters on growing QIODevice sources.
                if existing.done and existing.path:
                    self._play_local_buffer(index, existing)
                else:
                    self._awaiting_local = True
            return
        if existing is not None:
            existing.cleanup_file()
        buf = StreamDiskBuffer(cdn_url, parent=self)
        self._buffers[index] = buf
        buf.downloadFinished.connect(self._on_local_finished)
        buf.failed.connect(self._on_local_failed)
        if play_when_ready and index == self.index:
            self._awaiting_local = True
        buf.start()

    def _on_local_finished(self, buf: StreamDiskBuffer) -> None:
        index = self._buffer_index(buf)
        if index is None:
            return
        if index == self.index:
            if self._resume_after_local_complete:
                self._resume_after_local_complete = False
                pos = int(self.player.position() or 0)
                self._pending_seek = max(self._pending_seek, pos)
                logger.info(
                    "[Native] local buffer finished after underrun; reopening file at %sms",
                    self._pending_seek,
                )
            if self._awaiting_local or self._playing_buffer is not buf or self.player.source().isEmpty():
                self._awaiting_local = False
                self._play_local_buffer(index, buf)
            # Prefetch next once current is fully on disk.
            if self.release:
                nxt = self._next_index(self.release, index)
                if nxt is not None and nxt not in self._buffers:
                    cached = self._stream_cache.get(nxt)
                    if cached:
                        self._start_local_buffer(nxt, cached, play_when_ready=False)
                    else:
                        self._resolve_stream_async(nxt)

    def _on_local_failed(self, buf: StreamDiskBuffer, message: str) -> None:
        index = self._buffer_index(buf)
        if index is None:
            return
        logger.warning("[Native] local buffer failed for track %s: %s", index, message)
        if index != self.index:
            self._buffers.pop(index, None)
            try:
                buf.cleanup_file()
            except Exception:
                pass
            return
        self._awaiting_local = False
        # Fall back to live CDN streaming if the disk buffer cannot start.
        cdn = self._stream_cache.get(index) or buf.url
        self._buffers.pop(index, None)
        try:
            buf.cleanup_file()
        except Exception:
            pass
        if cdn:
            logger.info("[Native] falling back to live CDN stream")
            self._start_cdn_source(cdn)
        else:
            self.errorOccurred.emit(f"Stream buffer failed: {message}")

    def _play_local_buffer(self, index: int, buf: StreamDiskBuffer) -> None:
        if index != self.index or buf is None:
            return
        if not buf.done or not buf.path:
            self._awaiting_local = True
            return
        # Already opened this completed file — don't restart (avoids a stutter on duplicate finish).
        src = self.player.source()
        if (
            self._playing_buffer is buf
            and src.isLocalFile()
            and os.path.normcase(src.toLocalFile()) == os.path.normcase(buf.path)
        ):
            if self._pending_seek and self.player.isSeekable():
                pos, self._pending_seek = self._pending_seek, 0
                self.player.setPosition(pos)
            return
        self._playing_buffer = buf
        try:
            self.player.setSource(QUrl.fromLocalFile(buf.path))
            logger.info(
                "[Native] playing local file (%s bytes) %s",
                buf.bytes_written,
                os.path.basename(buf.path),
            )
        except Exception as e:
            logger.warning("[Native] setSource local buffer failed: %s", e)
            cdn = self._stream_cache.get(index) or buf.url
            if cdn:
                self._start_cdn_source(cdn)
            return
        if self._autoplay:
            self.player.play()

    def _start_cdn_source(self, url: str) -> None:
        self._playing_buffer = None
        self.player.setSource(QUrl(url))
        if self._autoplay:
            self.player.play()

    def _start_source(self, url: str) -> None:
        """Back-compat entry: prefer local disk buffer over live CDN."""
        self._start_local_buffer(self.index, url)

    def _buffer_index(self, buf: StreamDiskBuffer) -> Optional[int]:
        for i, b in self._buffers.items():
            if b is buf:
                return i
        return None

    def _detach_playing_buffer(self) -> None:
        self._playing_buffer = None

    def _clear_buffers(self, *, keep: set) -> None:
        for i, buf in list(self._buffers.items()):
            if i in keep:
                continue
            try:
                if buf is self._playing_buffer:
                    self._playing_buffer = None
                buf.cleanup_file()
            except Exception:
                pass
            self._buffers.pop(i, None)

    def has_source(self) -> bool:
        return not self.player.source().isEmpty() or self.player.sourceDevice() is not None

    def play(self) -> None:
        if self.has_source():
            self.player.play()
        elif self.release:
            self.play_track(max(0, self.index))

    def pause(self) -> None:
        self.player.pause()

    def toggle(self) -> None:
        if self.is_playing():
            self.pause()
        else:
            self.play()

    def stop(self) -> None:
        self.player.stop()

    def shutdown(self) -> None:
        """Tear down decoder threads while the GIL can be released (before Qt destroys the player)."""
        self._gen += 1
        try:
            self.player.stop()
            self.player.setSource(QUrl())
        except Exception:
            pass
        self._clear_buffers(keep=set())

    def next_track(self) -> bool:
        """Advance within the release using the active ordering policy. False at the end."""
        if not self.release:
            return False
        nxt = self._next_index(self.release, self.index)
        if nxt is None:
            return False
        return self.play_track(nxt)

    def previous_track(self, *, restart_threshold_ms: int = 3000) -> bool:
        if not self.release:
            return False
        if self.player.position() > restart_threshold_ms:
            self.seek_ms(0)
            return True
        prv = self.release.first_playable(self.index - 1, -1)
        if prv < 0:
            self.seek_ms(0)
            return False
        return self.play_track(prv)

    def seek_ms(self, ms: int) -> None:
        if self.player.isSeekable():
            dur = self.player.duration()
            self.player.setPosition(max(0, min(int(ms), dur if dur > 0 else int(ms))))
        else:
            self._pending_seek = max(0, int(ms))

    def set_volume(self, value: float) -> None:
        """Linear 0..1 gain (same scale as HTMLMediaElement.volume)."""
        self._volume = max(0.0, min(1.0, float(value)))
        self.output.setVolume(self._volume)

    def volume(self) -> float:
        return self._volume

    def set_muted(self, muted: bool) -> None:
        self._muted = bool(muted)
        self.output.setMuted(self._muted)

    def is_muted(self) -> bool:
        return self._muted

    # ------------------------------------------------------------------ audio device

    def _on_audio_outputs_changed(self) -> None:
        self._sync_default_audio_output(reason="outputs_changed")

    def _sync_default_audio_output(self, *, force: bool = False, reason: str = "") -> None:
        """Keep QAudioOutput on the current system default playback device.

        Qt binds the concrete device chosen at ``QAudioOutput`` construction; switching the
        Windows default (headphones, HDMI, etc.) does not move playback unless we rebind.
        """
        try:
            default = QMediaDevices.defaultAudioOutput()
        except Exception:
            logger.debug("[Native] defaultAudioOutput unavailable", exc_info=True)
            return
        try:
            device_id = bytes(default.id() or b"").decode("utf-8", errors="replace")
        except Exception:
            device_id = ""
        description = ""
        try:
            description = str(default.description() or "")
        except Exception:
            description = ""
        if not force and device_id and device_id == getattr(self, "_bound_output_id", ""):
            return
        try:
            # Empty QAudioDevice => "system default"; also accept the concrete default object.
            self.output.setDevice(default if not default.isNull() else QAudioDevice())
        except Exception:
            logger.warning("[Native] failed to bind audio output (%s)", reason or "sync", exc_info=True)
            return
        self._bound_output_id = device_id
        try:
            self.output.setVolume(self._volume)
            self.output.setMuted(self._muted)
        except Exception:
            pass
        if description or device_id:
            logger.info(
                "[Native] audio output -> %s%s",
                description or device_id or "(default)",
                f" ({reason})" if reason else "",
            )

    # ------------------------------------------------------------------ state

    def is_playing(self) -> bool:
        return self.player.playbackState() == QMediaPlayer.PlaybackState.PlayingState

    def is_buffering(self) -> bool:
        S = QMediaPlayer.MediaStatus
        return (
            self._awaiting_stream
            or self._awaiting_local
            or self.player.mediaStatus() in (S.LoadingMedia, S.StalledMedia, S.BufferingMedia)
        )

    def position_ms(self) -> int:
        return int(self.player.position())

    def duration_ms(self) -> int:
        dur = int(self.player.duration())
        if dur <= 0 and self.release and 0 <= self.index < len(self.release.tracks):
            dur = int(self.release.tracks[self.index].duration * 1000)
        return dur

    def current_url(self) -> str:
        return self.release.url if self.release else ""

    def state(self) -> dict:
        """Snapshot for UI polls (seconds, 1-based track number like the page player exposed)."""
        track = self.release.tracks[self.index] if self.release and 0 <= self.index < len(self.release.tracks) else None
        return {
            "url": self.current_url(),
            "playing": self.is_playing(),
            "currentTime": self.position_ms() / 1000.0,
            "duration": self.duration_ms() / 1000.0,
            "trackIndex": self.index,
            "trackNumber": track.number if track else 0,
            "trackTitle": track.title if track else "",
            "trackArtist": track.artist if track else "",
            "albumTitle": self.release.title if self.release else "",
            "artist": self.release.artist if self.release else "",
            "trackCount": len(self.release.tracks) if self.release else 0,
            "volume": self._volume,
            "muted": self._muted,
        }

    def timing(self) -> dict:
        return dict(self._timing)

    # ------------------------------------------------------------------ media events

    def _on_media_status(self, status) -> None:
        S = QMediaPlayer.MediaStatus
        if status == S.StalledMedia:
            # Network underrun: FFmpeg usually resumes on its own; note it and nudge play() after.
            if not self._was_stalled:
                logger.info(
                    "[Native] stalled (buffer underrun) at %sms/%sms",
                    self.player.position(),
                    self.player.duration(),
                )
            self._was_stalled = True
            return
        if status in (S.BufferedMedia, S.BufferingMedia, S.LoadedMedia) and self._was_stalled:
            self._was_stalled = False
            logger.info("[Native] buffer recovered; ensuring playback")
            if self._autoplay and self.has_source() and not self.is_playing():
                try:
                    self.player.play()
                except Exception:
                    pass
        if status in (S.LoadedMedia, S.BufferedMedia) and self._pending_seek and self.player.isSeekable():
            pos, self._pending_seek = self._pending_seek, 0
            self.player.setPosition(pos)
        elif status == S.EndOfMedia:
            # HTTP/FFmpeg can emit EndOfMedia on underrun before the real end — don't skip the track.
            pos = int(self.player.position() or 0)
            dur = int(self.player.duration() or 0)
            if dur <= 0 and self.release and 0 <= self.index < len(self.release.tracks):
                dur = int(self.release.tracks[self.index].duration * 1000)
            if dur > 0 and pos < max(0, dur - 1500):
                logger.info(
                    "[Native] early EndOfMedia at %sms/%sms; treating as underrun",
                    pos,
                    dur,
                )
                self._recover_or_report("Early end of media (likely buffer underrun)")
                return
            self._was_stalled = False
            if not self.auto_advance:
                self.trackFinished.emit(self.index)
            elif not self.next_track():
                self.releaseFinished.emit()
        elif status == S.InvalidMedia:
            self._recover_or_report("Invalid media")

    def _on_player_error(self, _error, text: str) -> None:
        self._recover_or_report(text)

    def _recover_or_report(self, text: str) -> None:
        if not self.release:
            return
        key = (self.release.url, self.index)
        if self._retried != key:
            # Most failures are expired stream tokens: re-resolve the release once and resume in place.
            self._retried = key
            logger.info("[Native] stream error (%s); refreshing release", text)
            self.load(self.release.url, track_index=self.index, position_ms=self.player.position(),
                      autoplay=True, fresh=True)
        else:
            self.errorOccurred.emit(f"Playback error: {text}")

    def _on_buffer(self, buffer) -> None:
        if self._play_t0 is not None:
            self._timing["first_audio_ms"] = int((time.perf_counter() - self._play_t0) * 1000)
            self._play_t0 = None
            self._retried = None
            self.timingReported.emit(dict(self._timing))
            if self.release:
                nxt = self._next_index(self.release, self.index)
                if nxt is not None:
                    if nxt in self._stream_cache and nxt not in self._buffers:
                        self._start_local_buffer(nxt, self._stream_cache[nxt], play_when_ready=False)
                    elif nxt not in self._stream_cache:
                        self._resolve_stream_async(nxt)
        fmt = buffer.format()
        raw = buffer.constData()
        if fmt.sampleFormat() == QAudioFormat.SampleFormat.Float:
            data = np.frombuffer(raw, dtype=np.float32)
        elif fmt.sampleFormat() == QAudioFormat.SampleFormat.Int16:
            data = np.frombuffer(raw, dtype=np.int16).astype(np.float32) / 32768.0
        else:
            return
        channels = max(1, fmt.channelCount())
        if channels > 1:
            data = data[: data.size - data.size % channels].reshape(-1, channels).mean(axis=1)
        n = min(data.size, _RING_SIZE)
        if n:
            self._ring = np.roll(self._ring, -n)
            self._ring[-n:] = data[-n:]

    # ------------------------------------------------------------------ analysis

    def audio_snapshot(self, n_freq: int = 64, n_time: int = 128) -> dict:
        """Live analysis of decoded audio: ``{ok, freq[0..1], time[-1..1], rms}``.

        ``freq`` is log-spaced 40 Hz-16 kHz with a +3 dB/octave tilt (reads like a hardware analyzer).
        """
        if not self.is_playing():
            return {"ok": False}
        frame = self._ring[-FFT_SIZE:]
        rms = float(np.sqrt(np.mean(frame * frame)))
        mag = np.abs(np.fft.rfft(frame * self._window))
        bin_hz = SAMPLE_RATE / FFT_SIZE
        edges_hz = np.geomspace(40, 16000, n_freq + 1)
        edges = (edges_hz / bin_hz).astype(int)
        levels = np.array(
            [mag[a:max(a + 1, b)].max() for a, b in zip(edges[:-1], edges[1:])], dtype=np.float32
        )
        centers = np.sqrt(edges_hz[:-1] * edges_hz[1:])
        db = 20.0 * np.log10(levels + 1e-6) + 3.0 * np.log2(centers / 1000.0)
        freq = np.clip((db - 10.0) / 42.0, 0.0, 1.0)
        step = max(1, FFT_SIZE // n_time)
        wave = np.clip(frame[::step][:n_time], -1.0, 1.0)
        return {"ok": True, "freq": freq.tolist(), "time": wave.tolist(), "rms": rms}
