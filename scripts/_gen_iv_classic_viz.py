"""One-off generator: build modules/iv_classic_viz.py from player_widgets IV viz blocks."""
from __future__ import annotations

from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PW = ROOT / "modules" / "player_widgets.py"
OUT = ROOT / "modules" / "iv_classic_viz.py"

HEADER = '''"""Shared IV classic viz + particle runtime (main IV and subprocess canvas)."""

from __future__ import annotations

import logging
import math
import random
import time
from typing import Any, Callable, Optional

from PySide6.QtCore import Qt, QRect
from PySide6.QtGui import (
    QBrush,
    QColor,
    QPainter,
    QPainterPath,
    QPen,
)

from modules import image_viewer_particles as ivp
from modules.utils import palette_hued_accent_for_glow_hex, _lighten_hex

logger = logging.getLogger("bandcamp.iv_classic_viz")

VIZ_PROCEDURAL_VARIATION_COUNT = 6
_VIZ_FADE_IN_SEC = 0.4


def _ease_out_cubic(t: float) -> float:
    if t <= 0.0:
        return 0.0
    if t >= 1.0:
        return 1.0
    t_inv = 1.0 - t
    return 1.0 - (t_inv * t_inv * t_inv)


def _phase_to_wave(phase: float) -> float:
    norm = phase / (2 * 3.14159)
    return (norm * 2) if norm < 0.5 else (2 - (norm * 2))


def _viz_proc_sine(phase: float) -> float:
    return 0.5 + 0.5 * math.sin(float(phase))


def _viz_smooth_bar(cur, target, *, attack=0.35, decay=0.04, peak=1.2):
    t = float(target)
    c = float(cur)
    if t > c:
        return min(peak, c * (1.0 - attack) + t * attack)
    return max(0.0, c - decay)


def _ring_smooth_scalar(cur, target, *, peak=1.2):
    return _viz_smooth_bar(cur, target, attack=0.40, decay=0.040, peak=peak)


def _ring_smooth_energy(cur, target):
    t = min(2.5, float(target))
    c = float(cur)
    if t > c:
        return min(2.5, c * 0.55 + t * 0.45)
    return max(0.0, c - 0.040)


def _ring_pulse_from_phase(phase: float) -> float:
    pulse = _phase_to_wave(phase)
    return 0.82 + 0.14 * (0.5 + 0.5 * (pulse * 2.0 - 1.0))


def _viz_hex_to_rgb(hex_str, fallback=(74, 144, 226)):
    h = (hex_str or "").strip().lstrip("#")
    if len(h) >= 6:
        try:
            return (int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16))
        except ValueError:
            pass
    return fallback


class IvClassicVizRuntime:
    """Classic IV overlay viz + particles (progress ring, spectrum, classic particles)."""

    def __init__(self) -> None:
        self.viz_mode = "none"
        self.particle_mode = "none"
        self.particles: list[dict] = []
        self.pool = ivp.ParticlePool()
        self.particle_timer = 0.0
        self.particle_guard_factor = 1.0
        self.particle_guard_low_streak = 0
        self.particle_guard_recover_streak = 0

        self.current_time = 0.0
        self.duration = 0.0
        self.playback_sync_time = 0.0
        self.playback_sync_wall = 0.0
        self.is_playing = False

        self.glow_phase = 0.0
        self.spectrum_data = [0.0] * 64
        self.spectrum_phase = 0.0
        self.radial_spectrum_data = [0.0] * 48
        self.radial_phase = 0.0
        self.waveform_data = [0.0] * 128
        self.waveform_phase = 0.0
        self.vu_levels = [0.0, 0.0]

        self.ring_energy = 0.0
        self.ring_bass_energy = 0.0
        self.ring_treble_energy = 0.0
        self.ring_smoothed_energy = 0.0
        self.ring_smoothed_glow_energy = 0.0
        self.ring_pulse = 0.85
        self.ring_size_mod = 1.0
        self.ring_geom_cache = {
            "w": 0,
            "h": 0,
            "cx": 0.0,
            "cy": 0.0,
            "ring_radius": 0.0,
            "arc_rect": None,
        }
        self.ring_theme_cache = {
            "key": None,
            "primary": (74, 144, 226),
            "secondary": (224, 224, 224),
        }

        self.proc_variation = random.randint(0, VIZ_PROCEDURAL_VARIATION_COUNT - 1)
        self.proc_variation_phase_watch = 0.0
        self.fade_in_start_time: Optional[float] = None
        self.last_wall = time.time()

    def reset_particles(self) -> None:
        self.pool.release_all(self.particles)
        self.particles = []
        self.particle_timer = 0.0

    def set_modes(self, viz_mode: str, particle_mode: str) -> None:
        viz_mode = str(viz_mode or "none")
        particle_mode = str(particle_mode or "none")
        if viz_mode != self.viz_mode or particle_mode != self.particle_mode:
            self.reset_particles()
        self.viz_mode = viz_mode
        self.particle_mode = particle_mode

    def sync_playback(self, current_time: float, duration: float, playing: bool) -> None:
        self.playback_sync_time = float(current_time or 0)
        self.duration = float(duration or 0)
        self.is_playing = bool(playing)
        self.playback_sync_wall = time.time()
        self.current_time = self.playback_sync_time

    def _interp_time(self) -> float:
        if not self.is_playing or self.duration <= 0:
            return self.playback_sync_time
        return self.playback_sync_time + max(0.0, time.time() - self.playback_sync_wall)

    def _playback_progress(self) -> float:
        if self.duration <= 0:
            return 0.0
        return min(1.0, max(0.0, self._interp_time() / self.duration))

    def _pick_next_proc_variation(self, *, force_different: bool = True) -> None:
        prev = self.proc_variation
        if force_different and VIZ_PROCEDURAL_VARIATION_COUNT > 1:
            pool = [i for i in range(VIZ_PROCEDURAL_VARIATION_COUNT) if i != prev]
            self.proc_variation = random.choice(pool)
        else:
            self.proc_variation = random.randint(0, VIZ_PROCEDURAL_VARIATION_COUNT - 1)

    def _active_motion_phase(self) -> Optional[float]:
        if self.viz_mode == "progress_ring":
            return self.glow_phase
        if self.viz_mode == "spectrum":
            return self.spectrum_phase
        if self.viz_mode == "radial_spectrum":
            return self.radial_phase
        if self.viz_mode in ("waveform", "vu_meter"):
            return self.waveform_phase
        return None

    def _sync_proc_variation_watch(self) -> None:
        if not self.is_playing or self.viz_mode == "none":
            return
        phase = self._active_motion_phase()
        if phase is None:
            return
        prev = float(self.proc_variation_phase_watch)
        if phase < prev - 0.15:
            self._pick_next_proc_variation()
        self.proc_variation_phase_watch = float(phase)

    def _ring_procedural_band_targets(self):
        tf = time.time() % 10.0
        p = self.glow_phase
        v = self.proc_variation % VIZ_PROCEDURAL_VARIATION_COUNT
        if v == 0:
            bass = _viz_proc_sine(p * 0.8 + tf) * 1.18
            mid = _viz_proc_sine(p * 1.6 + 1.5 + tf * 0.7) * 1.10
            treble = _viz_proc_sine(p * 2.8 + 3.0 + tf * 0.5) * 1.06
        elif v == 1:
            bass = _viz_proc_sine(p * 0.45 + tf * 0.35) * 1.22
            mid = _viz_proc_sine(p * 0.9 + 2.1 + tf * 0.4) * 1.08
            treble = _viz_proc_sine(p * 1.4 + 4.2 + tf * 0.3) * 1.04
        elif v == 2:
            bass = _viz_proc_sine(p * 1.1 + tf * 1.1) * 1.15
            mid = _viz_proc_sine(p * 2.2 + 0.8 + tf * 0.9) * 1.12
            treble = _viz_proc_sine(p * 3.6 + 2.2 + tf * 0.8) * 1.08
        elif v == 3:
            bass = (0.55 * _viz_proc_sine(p * 0.7 + tf) + 0.45 * _viz_proc_sine(p * 1.3 + 1.2)) * 1.16
            mid = (
                0.6 * _viz_proc_sine(p * 1.5 + 2.0 + tf * 0.6)
                + 0.4 * _viz_proc_sine(p * 0.9 + tf * 0.5)
            ) * 1.10
            treble = _viz_proc_sine(p * 2.5 + 0.4 + tf * 0.55) * 1.06
        elif v == 4:
            pulse = _phase_to_wave(p * 0.55 + tf * 0.25)
            bass = (0.65 + 0.35 * pulse) * _viz_proc_sine(p * 0.65 + tf * 0.8) * 1.20
            mid = _viz_proc_sine(p * 1.8 + 1.1 + tf * 0.65) * 1.08
            treble = _viz_proc_sine(p * 3.2 + 2.8 + tf * 0.45) * 1.02
        else:
            wobble = 0.08 * math.sin(tf * 4.5 + p * 0.3)
            bass = _viz_proc_sine(p * (0.75 + wobble) + tf) * 1.14
            mid = _viz_proc_sine(p * (1.7 + wobble * 1.3) + 1.8 + tf * 0.75) * 1.11
            treble = _viz_proc_sine(p * (2.9 + wobble * 2.0) + 3.4 + tf * 0.55) * 1.07
        return bass, mid, treble

    def _procedural_bar_energy(self, i, num_bars, phase, *, playing, radial=False):
        t = i / max(1, num_bars)
        angle = t * 2 * math.pi if radial else 0.0
        v = self.proc_variation % VIZ_PROCEDURAL_VARIATION_COUNT
        base_energy = 0.15 if playing else 0.05
        if not radial:
            base_energy = 0.1 if playing else 0.05
        presets = (
            (4.0, 8.0, 0.7, 0.3, 1.6, 0.15, 1.5),
            (2.2, 5.0, 0.75, 0.25, 0.95, 0.08, 2.0),
            (6.0, 11.0, 0.65, 0.35, 2.4, 0.22, 1.0),
            (3.2, 6.5, 0.5, 0.5, 1.3, 0.11, 2.4),
            (5.0, 9.0, 0.8, 0.2, 1.1, 0.05, 0.8),
            (3.8, 7.2, 0.6, 0.4, 2.0, 0.18, 3.1),
        )
        f1, f2, w1, w2, beat_f, beat_i_s, o2 = presets[v]
        freq1 = t * f1
        freq2 = t * f2
        value1 = _viz_proc_sine(phase * freq1 + angle)
        value2 = _viz_proc_sine(phase * freq2 + angle + o2)
        combined = value1 * w1 + value2 * w2
        if playing:
            amp = 0.9 if not radial else 0.85
            energy = base_energy + combined * amp
            beat = 0.12 * _viz_proc_sine(phase * beat_f + i * beat_i_s)
            energy = min(1.0, energy + beat)
        else:
            energy = base_energy + combined * 0.3
        return energy

    def _procedural_wave_amplitude(self, position, phase, *, playing):
        v = self.proc_variation % VIZ_PROCEDURAL_VARIATION_COUNT
        base_amplitude = 0.2 if playing else 0.1

        def triangle_wave(phase_norm):
            phase_norm = phase_norm % 1.0
            if phase_norm < 0.5:
                return phase_norm * 2
            return 2 - (phase_norm * 2)

        wave_presets = (
            ((4.0, 0.5), (8.0, 0.3), (12.0, 0.2), 1.4, 0.5),
            ((2.5, 0.55), (5.5, 0.35), (9.0, 0.1), 0.85, 0.35),
            ((5.5, 0.45), (10.0, 0.35), (15.0, 0.2), 2.0, 0.55),
            ((3.5, 0.4), (7.0, 0.35), (10.5, 0.25), 1.2, 0.45),
            ((6.0, 0.5), (9.0, 0.3), (13.0, 0.2), 1.0, 0.65),
            ((4.8, 0.42), (8.5, 0.33), (11.5, 0.25), 1.65, 0.4),
        )
        (f1, m1), (f2, m2), (f3, m3), beat_f, beat_pos = wave_presets[v]
        wave1 = ((phase * f1 + position * 2) % (2 * math.pi)) / (2 * math.pi)
        wave2 = ((phase * f2 + position * 3 + 1.0) % (2 * math.pi)) / (2 * math.pi)
        wave3 = ((phase * f3 + position * 4 + 2.0) % (2 * math.pi)) / (2 * math.pi)
        combined = (
            triangle_wave(wave1) * m1
            + triangle_wave(wave2) * m2
            + triangle_wave(wave3) * m3
        )
        if playing:
            amplitude = base_amplitude + combined * 0.8
            beat = 0.1 * triangle_wave((phase * beat_f + position * beat_pos) % 1.0)
            amplitude = min(1.0, amplitude + beat)
        else:
            amplitude = base_amplitude + combined * 0.4
        return amplitude

    def _procedural_vu_targets(self, phase, *, playing):
        v = self.proc_variation % VIZ_PROCEDURAL_VARIATION_COUNT
        base = 0.15 if playing else 0.05
        vu_presets = (
            (1.3, 1.9, 0.0, 1.7),
            (0.75, 1.1, 0.6, 2.4),
            (1.9, 2.6, 1.1, 0.8),
            (1.1, 1.6, 2.0, 2.9),
            (0.95, 1.45, 3.3, 0.4),
            (1.55, 2.15, 4.1, 3.6),
        )
        bf, tf, bo, to = vu_presets[v]
        bass = base + 0.25 * (0.5 + 0.5 * math.sin(phase * bf + bo))
        treble = base + 0.25 * (0.5 + 0.5 * math.sin(phase * tf + to))
        return bass, treble

    def _theme_colors(self, settings: dict, palette: dict) -> tuple[tuple[int, int, int], tuple[int, int, int]]:
        primary = (74, 144, 226)
        secondary = (224, 224, 224)
        if not settings.get("image_viewer_viz_use_theme_colors", True):
            return primary, secondary
        if palette:
            try:
                hx = palette_hued_accent_for_glow_hex(palette)
                primary = _viz_hex_to_rgb(hx)
                secondary = _viz_hex_to_rgb(_lighten_hex(hx, 0.32))
            except Exception:
                pass
        return primary, secondary

'''

FOOTER = '''
'''

print('Header written conceptually; use manual file build')
print(len(HEADER))
