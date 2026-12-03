"""WASAPI loopback audio analysis (Windows). Optional deps: numpy, pyaudiowpatch, pycaw."""

import sys
import threading
import time
from pathlib import Path

# Cache for default loopback device to avoid repeated COM/pycaw calls (reduces handle churn)
_loopback_cache = None
_loopback_cache_ts = 0.0
_loopback_cache_ttl = 5.0  # seconds

# Optional deps for WASAPI loopback
_HAS_NUMPY = False
_HAS_PYAUDIOWPATCH = False
try:
    import numpy as np  # type: ignore
    _HAS_NUMPY = True
except Exception:
    _HAS_NUMPY = False

try:
    import pyaudiowpatch as pyaudio  # type: ignore
    _HAS_PYAUDIOWPATCH = True
except Exception:
    _HAS_PYAUDIOWPATCH = False

_HAS_PYCAW = False
if sys.platform == 'win32':
    try:
        from pycaw.pycaw import AudioUtilities  # type: ignore
        _HAS_PYCAW = True
    except Exception:
        _HAS_PYCAW = False

HAS_WASAPI_LOOPBACK = (sys.platform == 'win32' and _HAS_NUMPY and _HAS_PYAUDIOWPATCH)
WASAPI_LOOPBACK_STATUS = (
    "ok" if HAS_WASAPI_LOOPBACK else
    ("numpy-missing" if (sys.platform == 'win32' and not _HAS_NUMPY) else
     ("pyaudiowpatch-missing" if (sys.platform == 'win32' and not _HAS_PYAUDIOWPATCH) else
      "unsupported-platform")))


def get_current_default_loopback_info(pa):
    """Return WASAPI loopback device info for the *current* Windows default playback device.

    When pycaw is available, queries Windows COM for the current default (so switching
    devices is followed). Otherwise falls back to PortAudio's get_default_wasapi_loopback(),
    which is cached at init and does not update when the user changes the default device.
    Results are cached for _loopback_cache_ttl seconds to reduce COM/handle churn when
    the analyzer is restarted (e.g. after stream death).
    """
    global _loopback_cache, _loopback_cache_ts
    now = time.time()
    if _loopback_cache is not None and (now - _loopback_cache_ts) <= _loopback_cache_ttl:
        return _loopback_cache
    result = None
    if _HAS_PYCAW:
        try:
            speakers = AudioUtilities.GetSpeakers()
            if speakers and hasattr(speakers, 'FriendlyName'):
                default_name = (speakers.FriendlyName or '').strip()
                if default_name:
                    try:
                        for loopback in pa.get_loopback_device_info_generator():
                            loop_name = (loopback.get('name') or '').strip()
                            if default_name in loop_name:
                                result = loopback
                                break
                    except Exception:
                        pass
        except Exception:
            pass
    if result is None:
        try:
            result = pa.get_default_wasapi_loopback()
        except Exception:
            result = None
    _loopback_cache = result
    _loopback_cache_ts = now
    return result


class WasapiLoopbackAnalyzer:
    """Capture system output via WASAPI loopback and provide FFT/time snapshots.

    Captures the *default* playback device mix (i.e. anything playing through that device).
    """

    def __init__(self, samplerate=48000, channels=2, buffer_seconds=0.25, fft_size=2048):
        self.samplerate = int(samplerate)
        self.channels = int(max(1, channels))
        self.buffer_seconds = float(buffer_seconds)
        self.fft_size = int(fft_size)
        self._buf_len = int(max(self.fft_size * 2, self.samplerate * self.buffer_seconds))
        self._buf = None
        self._buf_pos = 0
        self._lock = threading.Lock()
        self._pa = None
        self._stream = None
        self._running = False
        self._last_error = None
        self._agc_peak = 1e-6
        self._rms_smooth = 0.01
        self._device_index = None
        self._device_name = None

    def start(self):
        """Start capture using current default loopback device."""
        if not HAS_WASAPI_LOOPBACK:
            self._last_error = WASAPI_LOOPBACK_STATUS
            return False
        try:
            self._pa = pyaudio.PyAudio()
            loopback = get_current_default_loopback_info(self._pa)
            if loopback is None:
                self._last_error = "no default WASAPI loopback"
                try:
                    self._pa.terminate()
                except Exception:
                    pass
                self._pa = None
                return False
            device_index = loopback.get("index")
            device_name = (loopback.get("name") or "default")[:64]
            self._buf = np.zeros(self._buf_len, dtype=np.float32)
            self._buf_pos = 0
            self._device_index = device_index
            self._device_name = device_name

            def callback(in_data, frame_count, time_info, status_flags):
                try:
                    if status_flags:
                        self._last_error = f"pyaudio status: {status_flags}"
                    if not in_data or frame_count <= 0 or self._buf is None:
                        return (None, pyaudio.paContinue)

                    raw = np.frombuffer(in_data, dtype=np.int16)
                    if raw.size <= 0:
                        return (None, pyaudio.paContinue)
                    try:
                        frames = raw.reshape(-1, self.channels)
                    except Exception:
                        ch = 2 if self.channels != 1 else 1
                        frames = raw.reshape(-1, ch)
                    mono = frames.mean(axis=1).astype(np.float32, copy=False) / 32768.0
                    n = int(mono.shape[0])
                    if n <= 0:
                        return (None, pyaudio.paContinue)

                    with self._lock:
                        if n >= self._buf_len:
                            self._buf[:] = mono[-self._buf_len:]
                            self._buf_pos = 0
                        else:
                            end = self._buf_pos + n
                            if end < self._buf_len:
                                self._buf[self._buf_pos:end] = mono
                            else:
                                first = self._buf_len - self._buf_pos
                                self._buf[self._buf_pos:] = mono[:first]
                                self._buf[:end - self._buf_len] = mono[first:]
                            self._buf_pos = end % self._buf_len
                except Exception:
                    pass
                return (None, pyaudio.paContinue)

            self._stream = self._pa.open(
                format=pyaudio.paInt16,
                channels=self.channels,
                rate=self.samplerate,
                input=True,
                input_device_index=device_index,
                frames_per_buffer=1024,
                stream_callback=callback
            )
            self._stream.start_stream()
            self._running = True
            self._last_error = None
            return True
        except Exception as e:
            self._last_error = f"start failed: {e}"
            try:
                if self._stream:
                    self._stream.close()
            except Exception:
                pass
            self._stream = None
            try:
                if self._pa:
                    self._pa.terminate()
            except Exception:
                pass
            self._pa = None
            self._running = False
            return False

    def stop(self):
        self._running = False
        try:
            if self._stream:
                try:
                    self._stream.stop_stream()
                except Exception:
                    pass
                try:
                    self._stream.close()
                except Exception:
                    pass
        except Exception:
            pass
        self._stream = None
        try:
            if self._pa:
                self._pa.terminate()
        except Exception:
            pass
        self._pa = None

    def get_snapshot(self, bins=64, time_samples=128):
        """Return {'ok': bool, 'freq': [...], 'time': [...], 'rms': float, 'error': str?}."""
        if not HAS_WASAPI_LOOPBACK:
            return {'ok': False, 'error': 'deps-missing'}
        if not self._running or self._buf is None:
            return {'ok': False, 'error': self._last_error or 'not-running'}

        bins = int(max(8, min(256, bins)))
        time_samples = int(max(8, min(256, time_samples)))

        with self._lock:
            buf = self._buf.copy()
            pos = int(self._buf_pos)

        if pos > 0:
            data = np.concatenate((buf[pos:], buf[:pos]))
        else:
            data = buf

        if data.shape[0] < self.fft_size:
            return {'ok': False, 'error': 'buffer-too-small'}
        window = data[-self.fft_size:].astype(np.float32, copy=False)

        rms = float(np.sqrt(np.mean(window * window))) if window.size else 0.0

        win = np.hanning(window.size).astype(np.float32, copy=False)
        spec = np.fft.rfft(window * win)
        mag = np.abs(spec).astype(np.float32, copy=False)
        if mag.size > 1:
            mag = mag[1:]
        mag = np.log1p(mag)

        out_freq = np.zeros(bins, dtype=np.float32)
        if mag.size > 0:
            step = max(1, int(mag.size / bins))
            for i in range(bins):
                start = i * step
                end = min(mag.size, (i + 1) * step)
                if start >= mag.size:
                    out_freq[i] = 0.0
                else:
                    out_freq[i] = float(np.mean(mag[start:end]))
            try:
                peak = float(np.percentile(out_freq, 98)) if out_freq.size else 0.0
            except Exception:
                peak = float(out_freq.max()) if out_freq.size else 0.0
            self._agc_peak = max(1e-6, self._agc_peak * 0.985)
            if peak > self._agc_peak:
                self._agc_peak = peak
            scale = max(self._agc_peak, 1e-6)
            out_freq = np.clip(out_freq / scale, 0.0, 1.0)

        t = data[-min(data.size, max(self.fft_size, time_samples * 2)):]
        if t.size > 0:
            idx = np.linspace(0, t.size - 1, num=time_samples).astype(np.int32)
            out_time = t[idx].astype(np.float32, copy=False)
            m = float(np.max(np.abs(out_time))) if out_time.size else 0.0
            if m > 1e-9:
                out_time = out_time / m
        else:
            out_time = np.zeros(time_samples, dtype=np.float32)

        self._rms_smooth = self._rms_smooth * 0.92 + rms * 0.08
        rms_scale = 0.35 / max(self._rms_smooth, 0.01)
        rms_scale = min(2.5, max(0.5, rms_scale))
        out_freq = np.clip(out_freq * rms_scale, 0.0, 1.0).astype(np.float32, copy=False)
        out_time = np.clip(out_time * rms_scale, -1.0, 1.0).astype(np.float32, copy=False)
        rms = min(1.0, rms * rms_scale)

        return {
            'ok': True,
            'freq': out_freq.tolist(),
            'time': out_time.tolist(),
            'rms': rms,
        }
