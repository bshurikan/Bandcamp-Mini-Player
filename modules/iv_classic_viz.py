"""Shared IV classic viz + particle runtime (main IV and subprocess canvas)."""

from __future__ import annotations

import logging
import math
import random
import time
from typing import Any, Optional

from PySide6.QtCore import Qt, QRect
from PySide6.QtGui import QBrush, QColor, QFont, QPainter, QPainterPath, QPen

from modules import image_viewer_particles as ivp
from modules.utils import palette_hued_accent_for_glow_hex, _lighten_hex

logger = logging.getLogger("bandcamp.iv_classic_viz")

VIZ_PROCEDURAL_VARIATION_COUNT = 6
_VIZ_FADE_IN_SEC = 0.4
_VIZ_DT_SCALE_MAX = 5.0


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
    """Smooth 0..1 procedural envelope (vs sawtooth which reads as tic/pulse at 25–50 Hz)."""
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
        self.particle_pool = ivp.ParticlePool()
        self.particle_timer = 0.0
        self.particle_guard_factor = 1.0
        self.particle_guard_low_streak = 0
        self.particle_guard_recover_streak = 0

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

        self.fps_frame_count = 0
        self.fps_last_time = time.time()
        self.fps_current = 0.0
        self.fps_sample_seq = 0

        self.particle_draw_size_scale = 1.0
        self.particle_res_scale = 1.0

    def reset_particles(self) -> None:
        self.particle_pool.release_all(self.particles)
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

    def reset_playback_progress(self) -> None:
        """Zero progress ring / spectrum sync (URL load or track end)."""
        self.playback_sync_time = 0.0
        self.duration = 0.0
        self.is_playing = False
        self.playback_sync_wall = time.time()
        self.ring_energy = 0.0
        self.ring_bass_energy = 0.0
        self.ring_treble_energy = 0.0
        self.ring_smoothed_energy = 0.0
        self.ring_smoothed_glow_energy = 0.0
        self.ring_pulse = 0.91
        self.ring_size_mod = 1.0

    def _interp_time(self) -> float:
        if self.duration <= 0:
            return 0.0
        t = float(self.playback_sync_time)
        if self.is_playing:
            t += time.time() - float(self.playback_sync_wall)
        return min(float(self.duration), max(0.0, t))

    def _playback_progress(self) -> float:
        if self.duration <= 0:
            return 0.0
        return min(1.0, max(0.0, self._interp_time() / float(self.duration)))

    def _spawn_particle(self, fields: dict) -> None:
        color = fields.get("color")
        if color is not None and getattr(self, "_classic_theme_accent", None) is not None:
            try:
                fields["color"] = ivp.tint_classic_particle_rgb(
                    color,
                    self.particle_mode,
                    self._classic_theme_accent,
                    use_theme=True,
                )
            except Exception:
                pass
        self.particles.append(self.particle_pool.acquire(**fields))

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
            bass = (
                0.55 * _viz_proc_sine(p * 0.7 + tf)
                + 0.45 * _viz_proc_sine(p * 1.3 + 1.2)
            ) * 1.16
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

    def _update_particle_guard_state(self, settings: dict) -> None:
        auto_guard_enabled = bool(settings.get("image_viewer_auto_particle_guard", False))
        if not auto_guard_enabled:
            self.particle_guard_factor = 1.0
            self.particle_guard_low_streak = 0
            self.particle_guard_recover_streak = 0
            return
        if self.fps_current <= 0:
            return
        target_fps = int(settings.get("image_viewer_viz_fps", 50))
        target_fps = 50 if target_fps not in (25, 30, 50) else target_fps
        low_threshold = target_fps * 0.72
        recover_threshold = target_fps * 0.90
        if self.fps_current < low_threshold:
            self.particle_guard_low_streak += 1
            self.particle_guard_recover_streak = 0
            if self.particle_guard_low_streak >= 2:
                self.particle_guard_factor = max(0.45, self.particle_guard_factor - 0.10)
                self.particle_guard_low_streak = 0
        elif self.fps_current > recover_threshold:
            self.particle_guard_recover_streak += 1
            self.particle_guard_low_streak = 0
            if self.particle_guard_recover_streak >= 3:
                self.particle_guard_factor = min(1.0, self.particle_guard_factor + 0.05)
                self.particle_guard_recover_streak = 0
        else:
            self.particle_guard_low_streak = 0
            self.particle_guard_recover_streak = 0

    def tick(
        self,
        *,
        settings: dict,
        palette: dict,
        canvas_w: int,
        canvas_h: int,
        fullscreen: bool,
        interval_ms: float,
    ) -> None:
        _now = time.time()
        _elapsed_ms = max(0.0, (_now - self.last_wall) * 1000.0)
        self.last_wall = _now
        _target_ms = float(interval_ms) if interval_ms > 0 else 20.0
        _dt_scale = (_elapsed_ms / _target_ms) if _target_ms > 0 else 1.0
        _dt_scale = max(0.0, min(_VIZ_DT_SCALE_MAX, _dt_scale))
        if _dt_scale <= 0.0:
            _dt_scale = 1.0
        _particle_friction = pow(0.98, _dt_scale)

        classic_active = self.particle_mode != "none"
        viz_active = self.viz_mode != "none"
        if not classic_active and not viz_active:
            return

        if self.viz_mode == 'progress_ring':

            ring_motion = True
            if settings:
                ring_motion = bool(
                    settings.get("image_viewer_progress_ring_motion", True)
                )

            if not ring_motion:
                self.ring_smoothed_energy = 0.0
                self.ring_smoothed_glow_energy = 0.0
                self.ring_pulse = 0.91
                self.ring_size_mod = 1.0
            else:
                MAX_RING_ENERGY = 2.5
                MAX_GLOW_ENERGY = 3.625
                ENERGY_DIFF_THRESHOLD = 0.001
                _tau = 2 * math.pi

                if self.is_playing:
                    bass_t, mid_t, treble_t = self._ring_procedural_band_targets()
                    self.ring_bass_energy = _ring_smooth_scalar(self.ring_bass_energy, bass_t)
                    self.ring_treble_energy = _ring_smooth_scalar(self.ring_treble_energy, treble_t)
                    combined = (bass_t * 0.55 + mid_t * 0.30 + treble_t * 0.20) * 1.18
                    boosted = combined * (1.0 + self.ring_bass_energy * 0.48)
                    self.ring_energy = _ring_smooth_energy(self.ring_energy, boosted)
                    phase_speed = (
                        0.030 + (self.ring_energy * 0.045) + (self.ring_bass_energy * 0.040)
                    ) * 2.0 * _dt_scale
                    self.glow_phase = (self.glow_phase + phase_speed) % _tau
                else:
                    self.ring_energy = max(0.2, self.ring_energy - 0.055 * _dt_scale)
                    self.ring_bass_energy = max(0.0, self.ring_bass_energy - 0.06 * _dt_scale)
                    self.ring_treble_energy = max(0.0, self.ring_treble_energy - 0.06 * _dt_scale)
                    self.glow_phase = (self.glow_phase + 0.036 * _dt_scale) % _tau

                self.ring_pulse = _ring_pulse_from_phase(self.glow_phase)
                self.ring_size_mod = 0.80 + 0.28 * _viz_proc_sine(self.glow_phase * 2.3)

                energy_diff = self.ring_energy - self.ring_smoothed_energy
                energy_diff_abs = abs(energy_diff)
                if energy_diff_abs > ENERGY_DIFF_THRESHOLD:
                    normalized_diff = min(1.0, energy_diff_abs / MAX_RING_ENERGY)
                    eased_progress = _ease_out_cubic(normalized_diff)
                    smoothing_factor = 0.14 + (eased_progress * 0.22)
                    self.ring_smoothed_energy += energy_diff * min(1.0, smoothing_factor * _dt_scale)
                else:
                    self.ring_smoothed_energy = self.ring_energy

                glow_target_energy = self.ring_energy * 1.45
                glow_energy_diff = glow_target_energy - self.ring_smoothed_glow_energy
                glow_energy_diff_abs = abs(glow_energy_diff)
                if glow_energy_diff_abs > ENERGY_DIFF_THRESHOLD:
                    normalized_diff = min(1.0, glow_energy_diff_abs / MAX_GLOW_ENERGY)
                    eased_progress = _ease_out_cubic(normalized_diff)
                    glow_smoothing_factor = 0.17 + (eased_progress * 0.24)
                    self.ring_smoothed_glow_energy += glow_energy_diff * min(1.0, glow_smoothing_factor * _dt_scale)
                else:
                    self.ring_smoothed_glow_energy = glow_target_energy

        elif self.viz_mode == 'spectrum':
            # Update spectrum analyzer animation (smooth phase for pleasant motion)
            self.spectrum_phase = (self.spectrum_phase + 0.06 * _dt_scale) % (2 * 3.14159)

            num_bars = len(self.spectrum_data)
            _spec_attack = 1.0 - (1.0 - 0.35) ** _dt_scale
            _spec_decay = min(1.0, 0.04 * _dt_scale)
            for i in range(num_bars):
                energy = self._procedural_bar_energy(
                    i, num_bars, self.spectrum_phase, playing=self.is_playing, radial=False
                )
                self.spectrum_data[i] = _viz_smooth_bar(
                    self.spectrum_data[i], energy, attack=_spec_attack, decay=_spec_decay
                )

        elif self.viz_mode == 'radial_spectrum':
            self.radial_phase = (self.radial_phase + 0.05 * _dt_scale) % (2 * 3.14159)

            num_bars = len(self.radial_spectrum_data)
            _rad_attack = 1.0 - (1.0 - 0.4) ** _dt_scale
            _rad_decay = min(1.0, 0.04 * _dt_scale)
            for i in range(num_bars):
                energy = self._procedural_bar_energy(
                    i, num_bars, self.radial_phase, playing=self.is_playing, radial=True
                )
                self.radial_spectrum_data[i] = _viz_smooth_bar(
                    self.radial_spectrum_data[i], energy, attack=_rad_attack, decay=_rad_decay, peak=1.0
                )

        elif self.viz_mode == 'waveform':
            self.waveform_phase = (self.waveform_phase + 0.07 * _dt_scale) % (2 * 3.14159)

            num_points = len(self.waveform_data)
            _wave_attack = 1.0 - (1.0 - 0.35) ** _dt_scale
            _wave_decay = min(1.0, 0.04 * _dt_scale)
            for i in range(num_points):
                position = i / num_points
                amplitude = self._procedural_wave_amplitude(
                    position, self.waveform_phase, playing=self.is_playing
                )
                self.waveform_data[i] = _viz_smooth_bar(
                    self.waveform_data[i], amplitude, attack=_wave_attack, decay=_wave_decay
                )

        elif self.viz_mode == 'vu_meter':
            # Two-band VU meter (bass/treble) - same fast response as progress ring / spectrum
            try:
                bass_target, treble_target = self._procedural_vu_targets(
                    self.waveform_phase, playing=self.is_playing
                )
                targets = [bass_target, treble_target]
                for i in range(2):
                    cur = float(self.vu_levels[i]) if i < len(self.vu_levels) else 0.0
                    tgt = float(targets[i])
                    if self.is_playing:
                        if tgt > cur:
                            cur = min(1.2, cur * (1.0 - 0.65 * min(1.0, _dt_scale)) + tgt * (0.65 * min(1.0, _dt_scale)))
                        else:
                            cur = max(0.0, cur - 0.04 * _dt_scale)
                    else:
                        cur = max(0.0, cur - 0.05 * _dt_scale)
                    if i < len(self.vu_levels):
                        self.vu_levels[i] = cur

            except Exception:
                # Fail-safe: decay
                try:
                    self.vu_levels[0] = max(0.0, self.vu_levels[0] - 0.08 * _dt_scale)
                    self.vu_levels[1] = max(0.0, self.vu_levels[1] - 0.08 * _dt_scale)
                except Exception:
                    pass
        particle_speed_setting = settings.get("image_viewer_particle_speed", 50)
        if isinstance(particle_speed_setting, str):
            speed_mult = {"slow": 0.5, "medium": 1.0, "fast": 2.0}.get(particle_speed_setting, 1.0)
        else:
            speed_mult = ivp.slider_to_multiplier(particle_speed_setting)
        motion_mult = speed_mult * _dt_scale
        particle_count_setting = settings.get("image_viewer_particle_count", 50)
        try:
            raw_count = int(round(float(particle_count_setting)))
        except (TypeError, ValueError):
            raw_count = 50
        raw_count = max(0, min(100, raw_count))
        count_mult = ivp.slider_to_multiplier(raw_count)
        self._update_particle_guard_state(settings)
        effective_count_mult = count_mult * self.particle_guard_factor
        _ps = settings
        _canvas_w = canvas_w
        _canvas_h = canvas_h
        _iv_fullscreen = fullscreen
        res_scale = ivp.resolution_scale(_canvas_w, _canvas_h, fullscreen=_iv_fullscreen)
        fall_scale = ivp.vertical_fall_scale(_canvas_h)
        width_motion_scale = ivp.horizontal_motion_scale(_canvas_w)
        size_scale = res_scale * ivp.size_multiplier(_ps)
        user_ceiling = ivp.user_max_particles(_ps)
        spawn_mult = effective_count_mult * res_scale
        self.particle_draw_size_scale = size_scale
        self.particle_res_scale = res_scale
        if classic_active and ivp.classic_use_theme_colors(settings):
            self._classic_theme_accent = ivp.accent_rgb_from_palette(palette)
        else:
            self._classic_theme_accent = None

        def scaled_spawn(base_lo, base_hi):
            return ivp.scaled_spawn_amount(base_lo, base_hi, spawn_mult)

        def _pcap(base_cap):
            return ivp.particle_cap(
                base_cap,
                res_scale=res_scale,
                effective_count_mult=effective_count_mult,
                user_ceiling=user_ceiling,
            )

        def _trim_fall(cap: int, margin: int = 50):
            return ivp.trim_particles_fall_modes(
                self.particles, cap, _canvas_w, _canvas_h, margin=margin, pool=self.particle_pool
            )

        def _trim_blizzard(cap: int, margin: int = 50):
            alive = []
            for p in self.particles:
                if ivp.blizzard_particle_offscreen(p, _canvas_w, _canvas_h, margin):
                    self.particle_pool.release(p)
                else:
                    alive.append(p)
            return ivp.trim_particles_fall_modes(
                alive, cap, _canvas_w, _canvas_h, margin=margin, pool=self.particle_pool
            )

        def _trim_rise(cap: int, margin: int = 50):
            return ivp.trim_particles_rise_modes(
                self.particles, cap, _canvas_w, _canvas_h, margin=margin, pool=self.particle_pool
            )

        def _psize(lo, hi):
            return ivp.rand_particle_size(lo, hi, size_scale)


        if self.particle_mode == 'particles':
            # Update particle system (original - attraction to center)
            self.particle_timer += 0.1 * motion_mult

            # Generate new particles when playing
            if self.is_playing and self.particle_timer >= 0.3:
                self.particle_timer = 0.0
                _cw, _ch = canvas_w, canvas_h
                center_x = _cw / 2
                center_y = _ch / 2

                # Generate 1-3 particles per frame (scaled by count multiplier)
                num_new = scaled_spawn(1, 3)
                for _ in range(num_new):
                    # Spawn from edges or center
                    spawn_type = random.choice(['edge', 'center'])
                    if spawn_type == 'edge':
                        side = random.choice(['top', 'bottom', 'left', 'right'])
                        if side == 'top':
                            x = random.uniform(0, _cw)
                            y = 0
                        elif side == 'bottom':
                            x = random.uniform(0, _cw)
                            y = _ch
                        elif side == 'left':
                            x = 0
                            y = random.uniform(0, _ch)
                        else:  # right
                            x = _cw
                            y = random.uniform(0, _ch)
                    else:  # center
                        x = center_x + random.uniform(-20, 20)
                        y = center_y + random.uniform(-20, 20)

                    # Velocity towards or away from center
                    dx = x - center_x
                    dy = y - center_y
                    dist = (dx*dx + dy*dy) ** 0.5
                    if dist > 0:
                        # Normalize and set speed
                        speed = random.uniform(0.5, 2.0)
                        vx = (dx / dist) * speed
                        vy = (dy / dist) * speed
                    else:
                        angle = random.uniform(0, 2 * math.pi)
                        speed = random.uniform(0.5, 2.0)
                        vx = speed * math.cos(angle)
                        vy = speed * math.sin(angle)

                    # Particle properties
                    life = random.uniform(1.0, 2.5)
                    size = _psize(4.0, 8.0)

                    # Color based on position (gradient)
                    color_ratio = random.uniform(0, 1)
                    if color_ratio < 0.33:
                        r, g, b = 255, int(100 + color_ratio * 3 * 155), 0
                    elif color_ratio < 0.66:
                        t = (color_ratio - 0.33) / 0.33
                        r, g, b = int(255 * (1 - t)), 255, int(255 * t)
                    else:
                        t = (color_ratio - 0.66) / 0.34
                        r, g, b = 0, int(255 * (1 - t)), 255

                    self._spawn_particle({
                        'x': x, 'y': y, 'vx': vx, 'vy': vy,
                        'life': life, 'max_life': life,
                        'size': size, 'color': (r, g, b)
                    })

            # Update existing particles
            _cw, _ch = canvas_w, canvas_h
            center_x = _cw / 2
            center_y = _ch / 2

            particles_to_remove = []
            for i, particle in enumerate(self.particles):
                # Update position
                particle['x'] = particle.get('x', 0) + particle.get('vx', 0) * motion_mult
                particle['y'] = particle.get('y', 0) + particle.get('vy', 0) * motion_mult

                # Apply gravity/attraction towards center
                dx = center_x - particle.get('x', center_x)
                dy = center_y - particle.get('y', center_y)
                dist = (dx*dx + dy*dy) ** 0.5
                if dist > 0:
                    attraction = 0.02 * motion_mult
                    particle['vx'] = particle.get('vx', 0) + (dx / dist) * attraction
                    particle['vy'] = particle.get('vy', 0) + (dy / dist) * attraction

                # Decay velocity (friction)
                particle['vx'] = particle.get('vx', 0) * _particle_friction
                particle['vy'] = particle.get('vy', 0) * _particle_friction

                # Update life
                particle['life'] = particle.get('life', 1.0) - 0.05 * motion_mult

                # Remove if dead or out of bounds
                if particle.get('life', 0) <= 0:
                    particles_to_remove.append(i)
                elif (particle.get('x', 0) < -50 or particle.get('x', 0) > _cw + 50 or
                      particle.get('y', 0) < -50 or particle.get('y', 0) > _ch + 50):
                    particles_to_remove.append(i)

            # Remove dead particles (single-pass filter for performance)
            ivp.remove_particles_at_indices(self.particles, particles_to_remove, self.particle_pool)

            # Limit particle count
            ivp.trim_particles(self.particles, _pcap(150), self.particle_pool)

        elif self.particle_mode == 'snow':
            # Snow effect - falling flakes with slight drift
            self.particle_timer += 0.1 * motion_mult
            _cw, _ch = canvas_w, canvas_h

            # Generate new snowflakes
            spawn_rate = 0.15 if self.is_playing else 0.08
            if self.particle_timer >= spawn_rate:
                self.particle_timer = 0.0
                num_new = scaled_spawn(1, 2) if self.is_playing else scaled_spawn(0, 1)
                for _ in range(num_new):
                    x = random.uniform(-20, _cw + 20)
                    y = -10  # Start above screen
                    # Horizontal drift (wind effect)
                    vx = random.uniform(-0.3, 0.3)
                    # Falling speed varies by size (size between original and current)
                    size = _psize(3.0, 7.0)
                    vy = random.uniform(1.0, 1.8) * (size / 5.0)  # Larger flakes fall faster
                    # Rotation for tumbling effect
                    rotation = random.uniform(0, 2 * math.pi)
                    rotation_speed = random.uniform(-0.05, 0.05)

                    self._spawn_particle({
                        'x': x, 'y': y, 'vx': vx, 'vy': vy,
                        'life': 1.0, 'max_life': 1.0,
                        'size': size, 'color': (255, 255, 255),
                        'rotation': rotation, 'rotation_speed': rotation_speed
                    })

            # Update snowflakes
            particles_to_remove = []
            for i, particle in enumerate(self.particles):
                particle['x'] += particle.get('vx', 0) * motion_mult
                particle['y'] += particle.get('vy', 0) * motion_mult * fall_scale
                particle['rotation'] = particle.get('rotation', 0) + particle.get('rotation_speed', 0) * motion_mult

                # Slight horizontal drift variation (wind gusts)
                particle['vx'] += random.uniform(-0.01, 0.01)
                particle['vx'] = max(-0.5, min(0.5, particle['vx']))  # Limit drift

                # Remove if below screen
                if particle['y'] > _ch + 20:
                    particles_to_remove.append(i)

            ivp.remove_particles_at_indices(self.particles, particles_to_remove, self.particle_pool)

            # Limit particle count
            self.particles = _trim_fall(_pcap(200))

        elif self.particle_mode == 'rain':
            # Rain - layered depth with splashes at the bottom
            self.particle_timer += 0.1 * motion_mult
            _cw, _ch = canvas_w, canvas_h

            spawn_rate = 0.12 if self.is_playing else 0.18
            if self.particle_timer >= spawn_rate:
                self.particle_timer = 0.0
                num_new = scaled_spawn(3, 7) if self.is_playing else scaled_spawn(2, 4)
                for _ in range(num_new):
                    x = random.uniform(-10, _cw + 10)
                    y = -random.uniform(10, 50)
                    # Depth layer: 0=background(far), 1=foreground(close)
                    depth = random.random()
                    # Foreground: faster, longer, thicker, brighter
                    speed = 3.0 + depth * 4.0
                    length = _psize(10.0, 18.0) * (0.6 + depth * 0.6)
                    thickness = 1.0 + depth * 1.5
                    # Slight wind angle (nearly vertical)
                    vx = random.uniform(-0.1, 0.3)
                    vy = speed
                    # Color: deeper drops are dimmer
                    alpha_base = int(100 + 140 * depth)
                    b_tone = random.randint(220, 255)

                    self._spawn_particle({
                        'x': x, 'y': y, 'vx': vx, 'vy': vy,
                        'length': length, 'thickness': thickness,
                        'depth': depth, 'alpha': alpha_base,
                        'color': (180, 200, b_tone),
                        'life': 1.0, 'max_life': 1.0,
                        'size': 1.0, 'splash': False, 'splash_frame': 0
                    })

            particles_to_remove = []
            for i, particle in enumerate(self.particles):
                if particle.get('splash'):
                    particle['splash_frame'] = particle.get('splash_frame', 0) + 1
                    if particle['splash_frame'] >= 4:
                        particles_to_remove.append(i)
                    continue
                particle['x'] += particle.get('vx', 0) * motion_mult
                particle['y'] += particle.get('vy', 4.0) * motion_mult * fall_scale

                # Hit bottom: convert to splash
                if particle['y'] > _ch - 5:
                    if particle.get('depth', 0) > 0.5:
                        particle['splash'] = True
                        particle['splash_frame'] = 0
                        particle['y'] = _ch - 3
                    else:
                        particles_to_remove.append(i)
                elif particle['x'] < -50 or particle['x'] > _cw + 50:
                    particles_to_remove.append(i)

            ivp.remove_particles_at_indices(self.particles, particles_to_remove, self.particle_pool)

            self.particles = _trim_fall(_pcap(300))

        elif self.particle_mode == 'blizzard':
            # Blizzard - fast diagonal snowflakes driven by wind
            self.particle_timer += 0.1 * motion_mult
            _cw, _ch = canvas_w, canvas_h

            spawn_rate = 0.08 if self.is_playing else 0.15
            if self.particle_timer >= spawn_rate:
                self.particle_timer = 0.0
                num_new = scaled_spawn(2, 4) if self.is_playing else scaled_spawn(1, 2)
                for _ in range(num_new):
                    # Spawn along the top so paths cross the full height before exiting left.
                    x = random.uniform(-30, _cw + 30)
                    y = -random.uniform(8, 45)
                    # Diagonal velocity (wind down-left); steeper angle + softer vx than before.
                    angle = random.uniform(4.05, 4.72)
                    speed = random.uniform(2.8, 5.5)
                    vx = speed * math.cos(angle) * 0.55
                    vy = -speed * math.sin(angle)
                    size = max(_psize(2.0, 6.0), 1.5)
                    r, g, b = 255, 255, 255

                    self._spawn_particle({
                        'x': x, 'y': y, 'vx': vx, 'vy': vy,
                        'size': size, 'color': (r, g, b),
                        'life': 1.0, 'max_life': 1.0
                    })

            particles_to_remove = []
            _blizzard_margin = 50
            for i, particle in enumerate(self.particles):
                particle['x'] += particle.get('vx', -3.0) * motion_mult * width_motion_scale
                particle['y'] += particle.get('vy', 2.0) * motion_mult * fall_scale

                if ivp.blizzard_particle_offscreen(
                    particle, _cw, _ch, _blizzard_margin
                ):
                    particles_to_remove.append(i)

            ivp.remove_particles_at_indices(self.particles, particles_to_remove, self.particle_pool)

            self.particles = _trim_blizzard(_pcap(120), margin=_blizzard_margin)

        elif self.particle_mode == 'fireflies':
            # Fireflies effect - floating, glowing particles
            self.particle_timer += 0.1 * motion_mult
            _cw, _ch = canvas_w, canvas_h

            # Generate new fireflies
            spawn_rate = 0.2 if self.is_playing else 0.4
            if self.particle_timer >= spawn_rate:
                self.particle_timer = 0.0
                cap_flies = _pcap(30)
                if cap_flies > 0 and len(self.particles) < cap_flies:
                    num_new = scaled_spawn(0, 1)
                    for _ in range(num_new):
                        # Spawn from edges but further in (more visible in center)
                        side = random.choice(['top', 'bottom', 'left', 'right'])
                        edge_offset = 80  # Spawn 80px from edges instead of exactly on edge
                        if side == 'top':
                            x = random.uniform(edge_offset, _cw - edge_offset)
                            y = edge_offset
                        elif side == 'bottom':
                            x = random.uniform(edge_offset, _cw - edge_offset)
                            y = _ch - edge_offset
                        elif side == 'left':
                            x = edge_offset
                            y = random.uniform(edge_offset, _ch - edge_offset)
                        else:  # right
                            x = _cw - edge_offset
                            y = random.uniform(edge_offset, _ch - edge_offset)

                        # Random velocity (slow, floating)
                        angle = random.uniform(0, 2 * math.pi)
                        speed = random.uniform(0.2, 0.6)
                        vx = speed * math.cos(angle)
                        vy = speed * math.sin(angle)

                        # Glow phase
                        glow_phase = random.uniform(0, 2 * math.pi)
                        glow_speed = random.uniform(0.05, 0.15)
                        size = _psize(4.0, 8.0)

                        # Warm yellow-green color
                        color_variation = random.uniform(0, 1)
                        if color_variation < 0.5:
                            r, g, b = 255, 255, int(150 + color_variation * 2 * 105)
                        else:
                            r, g, b = int(200 + (color_variation - 0.5) * 2 * 55), 255, 100

                        self._spawn_particle({
                            'x': x, 'y': y, 'vx': vx, 'vy': vy,
                            'life': random.uniform(3.0, 6.0), 'max_life': 5.0,
                            'size': size, 'color': (r, g, b),
                            'glow_phase': glow_phase, 'glow_speed': glow_speed
                        })

            # Update fireflies
            particles_to_remove = []
            for i, particle in enumerate(self.particles):
                particle['x'] += particle['vx'] * motion_mult
                particle['y'] += particle['vy'] * motion_mult
                particle['glow_phase'] = (particle.get('glow_phase', 0) + 
                                         particle.get('glow_speed', 0.1) * motion_mult) % (2 * math.pi)

                # Gentle random movement
                particle['vx'] += random.uniform(-0.02, 0.02)
                particle['vy'] += random.uniform(-0.02, 0.02)
                particle['vx'] = max(-0.8, min(0.8, particle['vx']))
                particle['vy'] = max(-0.8, min(0.8, particle['vy']))

                # Update life
                particle['life'] = particle.get('life', 5.0) - 0.01 * motion_mult

                # Remove if dead or out of bounds
                if particle.get('life', 0) <= 0:
                    particles_to_remove.append(i)
                elif (particle['x'] < -50 or particle['x'] > _cw + 50 or
                      particle['y'] < -50 or particle['y'] > _ch + 50):
                    particles_to_remove.append(i)

            ivp.remove_particles_at_indices(self.particles, particles_to_remove, self.particle_pool)

        elif self.particle_mode == 'bubbles':
        # Bubbles — rise from bottom; ~half pop mid-rise to recycle cap, half exit at top
            self.particle_timer += 0.1 * motion_mult
            _cw, _ch = canvas_w, canvas_h
            rise_scale = fall_scale
            off_margin = max(24, int(max(_psize(6.0, 14.0), 1.0)))
            bubble_cap = _pcap(80)

            spawn_rate = 0.15 if self.is_playing else 0.3
            if self.particle_timer >= spawn_rate:
                self.particle_timer = 0.0
                if bubble_cap > 0 and len(self.particles) < bubble_cap:
                    headroom = bubble_cap - len(self.particles)
                    if headroom > bubble_cap * 0.45:
                        num_new = min(scaled_spawn(1, 2), headroom)
                    else:
                        num_new = min(1, headroom)
                    canvas_h = max(1.0, float(_ch))
                    for _ in range(num_new):
                        x = random.uniform(0, _cw)
                        y = _ch + random.uniform(8, 28)
                        size = max(_psize(6.0, 14.0), 1.0)
                        size_ratio = min(1.0, size / 14.0)
                        depth = 0.35 + 0.65 * (1.0 - size_ratio)
                        rise_speed = (1.2 + depth * 1.4) * random.uniform(0.88, 1.12)
                        vy = -rise_speed * rise_scale
                        vx = random.uniform(-0.12, 0.12)
                        wobble_phase = random.uniform(0, 2 * math.pi)
                        wobble_speed = random.uniform(0.04, 0.10) * (1.2 - size_ratio * 0.35)
                        wobble_amplitude = random.uniform(0.25, 0.55) + size_ratio * 0.25
                        pulse_phase = random.uniform(0, 2 * math.pi)
                        pulse_speed = random.uniform(0.03, 0.07)
                        lum = random.randint(225, 255)
                        r = min(255, int(lum * random.uniform(0.94, 0.99)))
                        g = min(255, int(lum * random.uniform(0.97, 1.0)))
                        b = 255
                        reaches_top = random.random() < 0.5
                        pop_y = None
                        if not reaches_top:
                            # Pop between ~25% and ~70% of the way up the canvas
                            pop_y = canvas_h * random.uniform(0.30, 0.75)

                        self._spawn_particle({
                            'x': x, 'y': y, 'vx': vx, 'vy': vy,
                            'life': 1.0, 'max_life': 1.0,
                            'size': size, 'color': (r, g, b),
                            'wobble_phase': wobble_phase, 'wobble_speed': wobble_speed,
                            'wobble_amplitude': wobble_amplitude,
                            'pulse_phase': pulse_phase, 'pulse_speed': pulse_speed,
                            'depth': depth,
                            'reaches_top': reaches_top,
                            'pop_y': pop_y,
                            'popping': False,
                            'pop_frame': 0,
                        })

            particles_to_remove = []
            for i, particle in enumerate(self.particles):
                if particle.get('popping'):
                    particle['pop_frame'] = particle.get('pop_frame', 0) + 1
                    if particle['pop_frame'] >= 5:
                        particles_to_remove.append(i)
                    continue

                particle['wobble_phase'] = (
                    particle.get('wobble_phase', 0)
                    + particle.get('wobble_speed', 0.08) * motion_mult
                ) % (2 * math.pi)
                wobble_offset = math.sin(particle['wobble_phase']) * particle.get('wobble_amplitude', 0.5)
                particle['pulse_phase'] = (
                    particle.get('pulse_phase', 0)
                    + particle.get('pulse_speed', 0.05) * motion_mult
                ) % (2 * math.pi)

                particle['x'] += (particle.get('vx', 0) + wobble_offset) * motion_mult
                particle['y'] += particle.get('vy', -3.0) * motion_mult

                pop_y = particle.get('pop_y')
                if (
                    not particle.get('reaches_top', True)
                    and pop_y is not None
                    and particle['y'] <= pop_y
                ):
                    particle['popping'] = True
                    particle['pop_frame'] = 0
                    continue

                if particle['y'] < -off_margin:
                    particles_to_remove.append(i)
                elif particle['x'] < -off_margin or particle['x'] > _cw + off_margin:
                    particles_to_remove.append(i)

            ivp.remove_particles_at_indices(self.particles, particles_to_remove, self.particle_pool)

            self.particles = _trim_rise(bubble_cap, margin=off_margin)

        elif self.particle_mode == 'embers':
            # Embers effect - rising glowing particles (nice with music)
            # Spawn at bottom, rise up to ~1/4 screen height for fuller column
            self.particle_timer += 0.1 * motion_mult
            _cw, _ch = canvas_w, canvas_h

            # Generate new embers (higher density: more frequent spawn, more per batch, higher cap)
            spawn_rate = 0.04 if self.is_playing else 0.08
            if self.particle_timer >= spawn_rate:
                self.particle_timer = 0.0
                cap_embers = _pcap(200)
                if cap_embers > 0 and len(self.particles) < cap_embers:
                    # Spawn count scales with energy
                    extra = 2 if self.is_playing and _viz_proc_sine(self.glow_phase) > 0.62 else 0
                    num_new = scaled_spawn(2, 4 + extra)
                    for _ in range(num_new):
                        x = random.uniform(-10, _cw + 10)
                        y = _ch + 15
                        size = _psize(3.0, 7.0)
                        vy = -random.uniform(0.8, 2.2) * (7.0 / max(3.0, size))
                        vx = random.uniform(-0.35, 0.35)
                        # Longer life so embers rise to ~1/4 screen (bottom quarter filled)
                        life = random.uniform(2.5, 5.0)
                        # Flicker
                        flicker_phase = random.uniform(0, 2 * math.pi)
                        flicker_speed = random.uniform(0.10, 0.25)
                        # Warm palette
                        if random.random() < 0.6:
                            r, g, b = 255, random.randint(120, 175), 40
                        else:
                            r, g, b = 255, random.randint(170, 220), 90

                        self._spawn_particle({
                            'x': x, 'y': y, 'vx': vx, 'vy': vy,
                            'life': life, 'max_life': life,
                            'size': size, 'color': (r, g, b),
                            'flicker_phase': flicker_phase, 'flicker_speed': flicker_speed
                        })

            # Update embers
            particles_to_remove = []
            for i, p in enumerate(self.particles):
                p['x'] += p.get('vx', 0.0) * motion_mult
                p['y'] += p.get('vy', -1.0) * motion_mult
                p['flicker_phase'] = (p.get('flicker_phase', 0.0) + p.get('flicker_speed', 0.15) * motion_mult) % (2 * math.pi)
                # Gentle drift
                p['vx'] += random.uniform(-0.01, 0.01)
                p['vx'] = max(-0.6, min(0.6, p['vx']))
                p['life'] = p.get('life', 1.0) - (0.025 if self.is_playing else 0.018) * motion_mult

                if p.get('life', 0.0) <= 0.0 or p.get('y', 0.0) < -30:
                    particles_to_remove.append(i)

            ivp.remove_particles_at_indices(self.particles, particles_to_remove, self.particle_pool)

            ivp.trim_particles(self.particles, _pcap(220), self.particle_pool)

        elif self.particle_mode == 'leaves':
            # Falling leaves - gentle tumbling descent with swaying
            self.particle_timer += 0.1 * motion_mult
            _cw, _ch = canvas_w, canvas_h

            spawn_rate = 0.2 if self.is_playing else 0.4
            if self.particle_timer >= spawn_rate:
                self.particle_timer = 0.0
                num_new = scaled_spawn(1, 2) if self.is_playing else scaled_spawn(0, 1)
                for _ in range(num_new):
                    x = random.uniform(-20, _cw + 20)
                    y = -random.uniform(10, 40)
                    size = max(_psize(8.0, 18.0), 3.0)
                    # Fall speed varies by size (larger slightly slower)
                    vy = random.uniform(0.4, 0.9)
                    vx = random.uniform(-0.3, 0.1)
                    # Sway: horizontal oscillation as they fall
                    sway_phase = random.uniform(0, 2 * math.pi)
                    sway_speed = random.uniform(0.03, 0.07)
                    sway_amplitude = random.uniform(0.4, 1.0)
                    # Tumble rotation
                    rotation = random.uniform(0, 2 * math.pi)
                    rot_speed = random.uniform(-0.04, 0.04)
                    # Green palette: rich greens, lime, dark forest, occasional yellow-green
                    palette_roll = random.random()
                    if palette_roll < 0.3:
                        r, g, b = random.randint(40, 80), random.randint(160, 210), random.randint(30, 70)
                    elif palette_roll < 0.55:
                        r, g, b = random.randint(60, 110), random.randint(180, 230), random.randint(40, 90)
                    elif palette_roll < 0.75:
                        r, g, b = random.randint(20, 50), random.randint(120, 160), random.randint(20, 50)
                    elif palette_roll < 0.9:
                        r, g, b = random.randint(100, 150), random.randint(200, 240), random.randint(50, 100)
                    else:
                        r, g, b = random.randint(130, 180), random.randint(210, 245), random.randint(30, 60)
                    # Leaf shape: aspect ratio for ellipse drawing
                    aspect = random.uniform(0.4, 0.7)

                    self._spawn_particle({
                        'x': x, 'y': y, 'vx': vx, 'vy': vy,
                        'size': size, 'color': (r, g, b),
                        'sway_phase': sway_phase, 'sway_speed': sway_speed,
                        'sway_amplitude': sway_amplitude,
                        'rotation': rotation, 'rot_speed': rot_speed,
                        'aspect': aspect, 'life': 1.0, 'max_life': 1.0
                    })

            # Update leaves
            particles_to_remove = []
            for i, particle in enumerate(self.particles):
                particle['sway_phase'] = (particle.get('sway_phase', 0) +
                                         particle.get('sway_speed', 0.05) * motion_mult) % (2 * math.pi)
                sway_offset = math.sin(particle['sway_phase']) * particle.get('sway_amplitude', 0.6)
                particle['x'] += (particle.get('vx', 0) + sway_offset) * motion_mult
                particle['y'] += particle.get('vy', 0.5) * motion_mult * fall_scale
                # Tumble: rotation accelerates/decelerates with sway
                rot_mod = 1.0 + 0.5 * math.cos(particle['sway_phase'])
                particle['rotation'] = particle.get('rotation', 0) + particle.get('rot_speed', 0.02) * rot_mod * motion_mult

                if particle['y'] > _ch + 30:
                    particles_to_remove.append(i)

            ivp.remove_particles_at_indices(self.particles, particles_to_remove, self.particle_pool)

            self.particles = _trim_fall(_pcap(150))

        elif self.particle_mode == 'sparkles':
            # Sparkles - stationary shimmer points that fade in and out once
            self.particle_timer += 0.1 * motion_mult
            _cw, _ch = canvas_w, canvas_h

            spawn_rate = 0.08 if self.is_playing else 0.18
            if self.particle_timer >= spawn_rate:
                self.particle_timer = 0.0
                num_new = scaled_spawn(1, 2) if self.is_playing else scaled_spawn(0, 1)
                for _ in range(num_new):
                    x = random.uniform(10, _cw - 10)
                    y = random.uniform(10, _ch - 10)
                    size = max(_psize(4.0, 10.0), 2.0)
                    life = random.uniform(1.0, 2.5)
                    # Clean white/pale palette
                    palette_roll = random.random()
                    if palette_roll < 0.6:
                        r, g, b = 255, 255, 255
                    elif palette_roll < 0.8:
                        r, g, b = 255, 250, random.randint(200, 230)
                    else:
                        r, g, b = random.randint(220, 240), random.randint(230, 250), 255

                    self._spawn_particle({
                        'x': x, 'y': y,
                        'life': life, 'max_life': life,
                        'size': size, 'color': (r, g, b)
                    })

            particles_to_remove = []
            for i, particle in enumerate(self.particles):
                particle['life'] -= 0.03 * motion_mult
                if particle['life'] <= 0:
                    particles_to_remove.append(i)

            ivp.remove_particles_at_indices(self.particles, particles_to_remove, self.particle_pool)

            ivp.trim_particles(self.particles, _pcap(80), self.particle_pool)

        elif self.particle_mode == 'confetti':
            # Confetti effect - colorful falling squares/rectangles
            self.particle_timer += 0.1 * motion_mult
            _cw, _ch = canvas_w, canvas_h

            spawn_rate = 0.04 if self.is_playing else 0.10
            if self.particle_timer >= spawn_rate:
                self.particle_timer = 0.0
                cap_confetti = _pcap(220)
                if cap_confetti > 0 and len(self.particles) < cap_confetti:
                    num_new = scaled_spawn(2, 5) if self.is_playing else scaled_spawn(1, 3)
                    for _ in range(num_new):
                        x = random.uniform(-20, _cw + 20)
                        y = -25
                        size = _psize(4.0, 9.0)
                        vx = random.uniform(-0.9, 0.9)
                        vy = random.uniform(1.8, 3.8)
                        rotation = random.uniform(0, 360)
                        rotation_speed = random.uniform(-6.0, 6.0)
                        # Bright confetti colors
                        confetti_palette = [
                            (255, 70, 70),
                            (255, 200, 0),
                            (80, 200, 120),
                            (74, 144, 226),
                            (190, 90, 255),
                            (255, 120, 0),
                        ]
                        r, g, b = random.choice(confetti_palette)
                        self._spawn_particle({
                            'x': x, 'y': y, 'vx': vx, 'vy': vy,
                            'life': 1.0, 'max_life': 1.0,
                            'size': size, 'color': (r, g, b),
                            'rotation': rotation, 'rotation_speed': rotation_speed
                        })

            particles_to_remove = []
            for i, p in enumerate(self.particles):
                p['x'] += p.get('vx', 0.0) * motion_mult
                p['y'] += p.get('vy', 2.0) * motion_mult * fall_scale
                p['rotation'] = p.get('rotation', 0.0) + p.get('rotation_speed', 0.0) * motion_mult
                # Sway
                p['vx'] += random.uniform(-0.02, 0.02)
                p['vx'] = max(-1.4, min(1.4, p['vx']))

                if p.get('y', 0.0) > _ch + 30:
                    particles_to_remove.append(i)

            ivp.remove_particles_at_indices(self.particles, particles_to_remove, self.particle_pool)

            self.particles = _trim_fall(_pcap(260))
        self._sync_proc_variation_watch()

    def paint(self, painter: QPainter, rect: QRect, *, settings: dict, palette: dict) -> None:
        if self.viz_mode == "none" and self.particle_mode == "none":
            return

        if self.fade_in_start_time is not None:
            elapsed = time.time() - self.fade_in_start_time
            progress = min(1.0, elapsed / _VIZ_FADE_IN_SEC)
            opacity = _ease_out_cubic(progress)
            painter.setOpacity(opacity)
            if progress >= 1.0:
                self.fade_in_start_time = None

        self.fps_frame_count += 1
        current_time = time.time()
        time_diff = current_time - self.fps_last_time
        if time_diff >= 1.0:
            self.fps_current = self.fps_frame_count / time_diff
            self.fps_frame_count = 0
            self.fps_last_time = current_time
            self.fps_sample_seq += 1

        try:
            painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        except Exception:
            pass

        _reuse_color = QColor(0, 0, 0, 0)

        def _viz_set_reuse_rgb(r, g, b, a=255):
            _reuse_color.setRgb(
                max(0, min(255, int(r))),
                max(0, min(255, int(g))),
                max(0, min(255, int(b))),
                max(0, min(255, int(a))),
            )

        use_theme_viz = bool(settings.get("image_viewer_viz_use_theme_colors", True))
        theme_primary_rgb = (74, 144, 226)
        theme_secondary_rgb = (224, 224, 224)
        if use_theme_viz and palette:
            try:
                hued_hex = palette_hued_accent_for_glow_hex(palette)
                theme_primary_rgb = _viz_hex_to_rgb(hued_hex)
                theme_secondary_rgb = _viz_hex_to_rgb(_lighten_hex(hued_hex, 0.32))
            except Exception:
                pass

        if self.viz_mode == 'progress_ring':
            rect = rect
            rw, rh = rect.width(), rect.height()
            gcache = self.ring_geom_cache
            if rw != gcache['w'] or rh != gcache['h']:
                gcache['w'] = rw
                gcache['h'] = rh
                gcache['cx'] = rw / 2
                gcache['cy'] = rh / 2
                ring_margin = 20
                gcache['ring_radius'] = min(rw, rh) / 2 - ring_margin
                rr = gcache['ring_radius']
                cx, cy = gcache['cx'], gcache['cy']
                gcache['arc_rect'] = QRect(
                    int(cx - rr), int(cy - rr), int(rr * 2), int(rr * 2)
                )
            center_x = gcache['cx']
            center_y = gcache['cy']
            ring_radius = gcache['ring_radius']
            arc_rect = gcache['arc_rect']

            progress = self._playback_progress()

            BASE_RING_WIDTH = 6
            FIXED_MAIN_RING_WIDTH = 13
            RING_REACTIVE_MIN = 8
            RING_REACTIVE_MULTIPLIER = 5.0
            MAX_THICKNESS = int(BASE_RING_WIDTH * RING_REACTIVE_MULTIPLIER)
            RING_THICKNESS_RANGE = MAX_THICKNESS - RING_REACTIVE_MIN
            MAX_RING_ENERGY_CLAMP = 2.5

            effective_energy = min(MAX_RING_ENERGY_CLAMP, max(0.0, self.ring_smoothed_energy))
            bass_boost = 1.0 + min(0.28, float(self.ring_bass_energy) * 0.22)
            reactive_t = min(1.0, (effective_energy / MAX_RING_ENERGY_CLAMP) * 1.18)
            reactive_ring_width = int(
                RING_REACTIVE_MIN
                + reactive_t * RING_THICKNESS_RANGE * bass_boost * self.ring_size_mod
            )
            reactive_ring_width = min(MAX_THICKNESS, max(RING_REACTIVE_MIN, reactive_ring_width))

            MAX_GLOW_ENERGY_CLAMP = MAX_RING_ENERGY_CLAMP * 1.45
            BASE_GLOW_WIDTH = RING_REACTIVE_MIN
            max_glow_thickness = FIXED_MAIN_RING_WIDTH + 18
            GLOW_THICKNESS_RANGE = max_glow_thickness - BASE_GLOW_WIDTH

            effective_glow_energy = min(MAX_GLOW_ENERGY_CLAMP, max(0.0, self.ring_smoothed_glow_energy))
            glow_t = min(1.0, (effective_glow_energy / MAX_GLOW_ENERGY_CLAMP) * 1.12)
            glow_size_mod = 0.86 + 0.20 * self.ring_size_mod
            glow_ring_width = int(
                BASE_GLOW_WIDTH
                + glow_t * GLOW_THICKNESS_RANGE * bass_boost * glow_size_mod
            )
            glow_ring_width = min(max_glow_thickness, max(BASE_GLOW_WIDTH, glow_ring_width))

            start_angle = 90 * 16
            track_known = float(self.duration) > 0

            if progress > 0:
                glow_intensity = self.ring_pulse

                ring_primary_rgb = theme_primary_rgb
                ring_secondary_rgb = theme_secondary_rgb
                if use_theme_viz and palette:
                    try:
                        p_ring = palette or {}
                        hued_hex = palette_hued_accent_for_glow_hex(p_ring)
                        theme_key = hued_hex
                        if theme_key != self.ring_theme_cache['key']:
                            self.ring_theme_cache['key'] = theme_key
                            self.ring_theme_cache['primary'] = _viz_hex_to_rgb(hued_hex)
                            self.ring_theme_cache['secondary'] = _viz_hex_to_rgb(
                                _lighten_hex(hued_hex, 0.32)
                            )
                        ring_primary_rgb = self.ring_theme_cache['primary']
                        ring_secondary_rgb = self.ring_theme_cache['secondary']
                    except Exception:
                        pass

                if use_theme_viz:
                    r, g, b = ring_primary_rgb
                elif progress < 0.33:
                    # Blue to Cyan
                    t = progress / 0.33
                    r = int(74 + (0 - 74) * t)
                    g = int(144 + (255 - 144) * t)
                    b = int(226 + (255 - 226) * t)
                elif progress < 0.66:
                    # Cyan to Green
                    t = (progress - 0.33) / 0.33
                    r = int(0 + (0 - 0) * t)
                    g = int(255 + (200 - 255) * t)
                    b = int(255 + (0 - 255) * t)
                else:
                    # Green to Yellow
                    t = (progress - 0.66) / 0.34
                    r = int(0 + (255 - 0) * t)
                    g = int(200 + (255 - 200) * t)
                    b = int(0 + (0 - 0) * t)
                
                # Base progress color with gradient - enhance with energy and add frequency-based color shifts
                # Treble energy shifts colors cooler (more blue/cyan), bass shifts warmer (more red/yellow)
                # Much more dramatic color shifts
                treble_shift = self.ring_treble_energy * 0.4  # More dramatic shift
                bass_shift = self.ring_bass_energy * 0.5  # More dramatic shift
                
                # Adjust color based on frequency content - more dramatic changes
                r_adjusted = min(255, max(0, int(r + (bass_shift * 60) - (treble_shift * 40))))
                g_adjusted = min(255, max(0, int(g + (bass_shift * 20) + (treble_shift * 20))))
                b_adjusted = min(255, max(0, int(b - (bass_shift * 40) + (treble_shift * 60))))
                
                # Main arc: stable opacity; glow/leading edge carry the energy pulse
                base_alpha = int(220 * glow_intensity)
                base_alpha = min(255, base_alpha)
                progress_color = QColor(r_adjusted, g_adjusted, b_adjusted, base_alpha)
                
                # Draw glow effect (soft halo behind arc; capped ~1.5x ring thickness)
                glow_width = glow_ring_width  # Already calculated to expand at 4x rate
                # Make glow brightness reactive to smoothed glow energy (optimized)
                glow_energy_factor = 0.35 + (effective_glow_energy * 0.18) + (self.ring_bass_energy * 0.22)
                glow_energy_factor = min(1.05, glow_energy_factor)
                glow_alpha = int(88 * glow_intensity * glow_energy_factor)
                glow_alpha = min(255, glow_alpha)  # Clamp once
                glow_color = QColor(r_adjusted, g_adjusted, b_adjusted, glow_alpha)
                glow_pen = QPen(glow_color, glow_width)
                glow_pen.setCapStyle(Qt.PenCapStyle.RoundCap)
                painter.setPen(glow_pen)

                span_angle = int(-progress * 360 * 16)
                painter.drawArc(arc_rect, start_angle, span_angle)
                
                # Draw main progress arc - fixed stroke width
                pen = QPen(progress_color, FIXED_MAIN_RING_WIDTH)
                pen.setCapStyle(Qt.PenCapStyle.RoundCap)
                painter.setPen(pen)
                painter.drawArc(arc_rect, start_angle, span_angle)
                
                # Optional playhead cap (bright leading-edge stroke)
                show_playhead_highlight = True
                if settings:
                    show_playhead_highlight = bool(
                        settings.get(
                            "image_viewer_progress_ring_playhead_highlight", True
                        )
                    )
                if show_playhead_highlight and progress < 1.0:
                    highlight_alpha = int(255 * glow_intensity)
                    hr, hg, hb = (255, 255, 255)
                    highlight_color = QColor(hr, hg, hb, highlight_alpha)
                    highlight_width = min(
                        max(reactive_ring_width + 1, FIXED_MAIN_RING_WIDTH + 2),
                        FIXED_MAIN_RING_WIDTH + 11,
                    )
                    highlight_pen = QPen(highlight_color, highlight_width)
                    highlight_pen.setCapStyle(Qt.PenCapStyle.RoundCap)
                    painter.setPen(highlight_pen)
                    end_angle = start_angle + span_angle
                    highlight_span = 3 * 16  # Small arc (3 degrees)
                    painter.drawArc(arc_rect, end_angle, highlight_span)
            elif track_known:
                if use_theme_viz:
                    tr, tg, tb = theme_secondary_rgb
                else:
                    tr, tg, tb = 120, 120, 140
                track_pen = QPen(QColor(tr, tg, tb, 50), FIXED_MAIN_RING_WIDTH)
                track_pen.setCapStyle(Qt.PenCapStyle.RoundCap)
                painter.setPen(track_pen)
                painter.drawArc(arc_rect, start_angle, -360 * 16)

        elif self.viz_mode == 'spectrum':
            # Draw spectrum analyzer bars around the edges
            rect = rect
            width = rect.width()
            height = rect.height()
            
            # Bar parameters
            bar_width = 3
            bar_spacing = 2
            margin = 15  # Distance from edges
            max_bar_height = 80  # Maximum height for bars
            
            num_bars = len(self.spectrum_data)
            bars_per_side = num_bars // 4  # Distribute bars evenly around 4 sides
            
            # Top edge bars
            top_x_start = margin
            top_available_width = width - (margin * 2)
            top_bar_spacing = (top_available_width - (bars_per_side * bar_width)) / (bars_per_side - 1) if bars_per_side > 1 else 0
            
            for i in range(bars_per_side):
                bar_index = i
                bar_value = self.spectrum_data[bar_index]
                bar_height = int(bar_value * max_bar_height)
                
                if bar_height > 0:
                    x = int(top_x_start + i * (bar_width + top_bar_spacing))
                    y = margin
                    
                    if use_theme_viz:
                        r, g, b = theme_primary_rgb
                    else:
                        # Color gradient: low freq (red) to high freq (blue/cyan)
                        color_ratio = i / bars_per_side
                        if color_ratio < 0.33:
                            r = 255
                            g = int(100 + color_ratio * 3 * 155)
                            b = 0
                        elif color_ratio < 0.66:
                            t = (color_ratio - 0.33) / 0.33
                            r = int(255 * (1 - t))
                            g = 255
                            b = int(255 * t)
                        else:
                            t = (color_ratio - 0.66) / 0.34
                            r = 0
                            g = int(255 * (1 - t))
                            b = 255
                    
                    alpha = int(180 + bar_value * 75)
                    bar_color = QColor(r, g, b, alpha)
                    painter.fillRect(x, y, bar_width, bar_height, bar_color)
                    if bar_value > 0.7:
                        glow_alpha = int(100 * bar_value)
                        glow_color = QColor(r, g, b, glow_alpha)
                        painter.fillRect(x - 1, y, bar_width + 2, bar_height + 2, glow_color)
            
            # Bottom edge bars
            for i in range(bars_per_side):
                bar_index = bars_per_side + i
                bar_value = self.spectrum_data[bar_index]
                bar_height = int(bar_value * max_bar_height)
                
                if bar_height > 0:
                    x = int(top_x_start + i * (bar_width + top_bar_spacing))
                    y = height - margin - bar_height
                    if use_theme_viz:
                        r, g, b = theme_primary_rgb
                    else:
                        color_ratio = i / bars_per_side
                        if color_ratio < 0.33:
                            r = 255
                            g = int(100 + color_ratio * 3 * 155)
                            b = 0
                        elif color_ratio < 0.66:
                            t = (color_ratio - 0.33) / 0.33
                            r = int(255 * (1 - t))
                            g = 255
                            b = int(255 * t)
                        else:
                            t = (color_ratio - 0.66) / 0.34
                            r = 0
                            g = int(255 * (1 - t))
                            b = 255
                    alpha = int(180 + bar_value * 75)
                    bar_color = QColor(r, g, b, alpha)
                    painter.fillRect(x, y, bar_width, bar_height, bar_color)
                    if bar_value > 0.7:
                        glow_alpha = int(100 * bar_value)
                        glow_color = QColor(r, g, b, glow_alpha)
                        painter.fillRect(x - 1, y - 1, bar_width + 2, bar_height + 2, glow_color)
            
            # Left edge bars
            left_y_start = margin
            left_available_height = height - (margin * 2)
            left_bar_spacing = (left_available_height - (bars_per_side * bar_width)) / (bars_per_side - 1) if bars_per_side > 1 else 0
            
            for i in range(bars_per_side):
                bar_index = (bars_per_side * 2) + i
                bar_value = self.spectrum_data[bar_index]
                bar_height = int(bar_value * max_bar_height)
                
                if bar_height > 0:
                    x = margin
                    y = int(left_y_start + i * (bar_width + left_bar_spacing))
                    if use_theme_viz:
                        r, g, b = theme_primary_rgb
                    else:
                        color_ratio = i / bars_per_side
                        if color_ratio < 0.33:
                            r = 255
                            g = int(100 + color_ratio * 3 * 155)
                            b = 0
                        elif color_ratio < 0.66:
                            t = (color_ratio - 0.33) / 0.33
                            r = int(255 * (1 - t))
                            g = 255
                            b = int(255 * t)
                        else:
                            t = (color_ratio - 0.66) / 0.34
                            r = 0
                            g = int(255 * (1 - t))
                            b = 255
                    alpha = int(180 + bar_value * 75)
                    bar_color = QColor(r, g, b, alpha)
                    painter.fillRect(x, y, bar_height, bar_width, bar_color)
                    if bar_value > 0.7:
                        glow_alpha = int(100 * bar_value)
                        glow_color = QColor(r, g, b, glow_alpha)
                        painter.fillRect(x - 1, y - 1, bar_height + 2, bar_width + 2, glow_color)
            
            # Right edge bars
            for i in range(bars_per_side):
                bar_index = (bars_per_side * 3) + i
                bar_value = self.spectrum_data[bar_index]
                bar_height = int(bar_value * max_bar_height)
                
                if bar_height > 0:
                    x = width - margin - bar_height
                    y = int(left_y_start + i * (bar_width + left_bar_spacing))
                    if use_theme_viz:
                        r, g, b = theme_primary_rgb
                    else:
                        color_ratio = i / bars_per_side
                        if color_ratio < 0.33:
                            r = 255
                            g = int(100 + color_ratio * 3 * 155)
                            b = 0
                        elif color_ratio < 0.66:
                            t = (color_ratio - 0.33) / 0.33
                            r = int(255 * (1 - t))
                            g = 255
                            b = int(255 * t)
                        else:
                            t = (color_ratio - 0.66) / 0.34
                            r = 0
                            g = int(255 * (1 - t))
                            b = 255
                    alpha = int(180 + bar_value * 75)
                    bar_color = QColor(r, g, b, alpha)
                    painter.fillRect(x, y, bar_height, bar_width, bar_color)
                    if bar_value > 0.7:
                        glow_alpha = int(100 * bar_value)
                        glow_color = QColor(r, g, b, glow_alpha)
                        painter.fillRect(x - 1, y - 1, bar_height + 2, bar_width + 2, glow_color)
        
        elif self.viz_mode == 'radial_spectrum':
            # Draw radial spectrum bars radiating from center
            rect = rect
            center_x = rect.width() / 2
            center_y = rect.height() / 2
            
            # Calculate base radius (distance from center to start of bars)
            base_radius = min(rect.width(), rect.height()) * 0.15
            max_bar_length = min(rect.width(), rect.height()) * 0.35
            
            num_bars = len(self.radial_spectrum_data)
            
            for i in range(num_bars):
                bar_value = self.radial_spectrum_data[i]
                if bar_value <= 0:
                    continue
                
                # Calculate angle for this bar (start at top, go clockwise)
                angle = (i / num_bars) * 2 * math.pi - math.pi / 2  # Start at top (-90 degrees)
                
                # Calculate bar length
                bar_length = base_radius + (bar_value * max_bar_length)
                
                # Start and end points using trigonometry
                start_x = center_x + base_radius * math.cos(angle)
                start_y = center_y + base_radius * math.sin(angle)
                end_x = center_x + bar_length * math.cos(angle)
                end_y = center_y + bar_length * math.sin(angle)
                
                if use_theme_viz:
                    r, g, b = theme_primary_rgb
                else:
                    color_ratio = i / num_bars
                    if color_ratio < 0.33:
                        r = 255
                        g = int(100 + color_ratio * 3 * 155)
                        b = 0
                    elif color_ratio < 0.66:
                        t = (color_ratio - 0.33) / 0.33
                        r = int(255 * (1 - t))
                        g = 255
                        b = int(255 * t)
                    else:
                        t = (color_ratio - 0.66) / 0.34
                        r = 0
                        g = int(255 * (1 - t))
                        b = 255
                alpha = int(180 + bar_value * 75)
                bar_color = QColor(r, g, b, alpha)
                bar_width = 3
                pen = QPen(bar_color, bar_width)
                pen.setCapStyle(Qt.PenCapStyle.RoundCap)
                painter.setPen(pen)
                painter.drawLine(int(start_x), int(start_y), int(end_x), int(end_y))
                
                # Add glow for brighter bars
                if bar_value > 0.7:
                    glow_alpha = int(100 * bar_value)
                    glow_color = QColor(r, g, b, glow_alpha)
                    glow_pen = QPen(glow_color, bar_width + 2)
                    glow_pen.setCapStyle(Qt.PenCapStyle.RoundCap)
                    painter.setPen(glow_pen)
                    painter.drawLine(int(start_x), int(start_y), int(end_x), int(end_y))
        
        elif self.viz_mode == 'waveform':
            # Draw waveform around the edges
            rect = rect
            width = rect.width()
            height = rect.height()
            
            num_points = len(self.waveform_data)
            margin = 20
            
            # Create path for waveform
            path = QPainterPath()
            points_per_side = num_points // 4
            
            # Top edge
            top_available = width - (margin * 2)
            for i in range(points_per_side):
                x = margin + (i / (points_per_side - 1)) * top_available if points_per_side > 1 else margin
                amplitude = self.waveform_data[i] * 40  # Max amplitude 40px
                y = margin + amplitude
                if i == 0:
                    path.moveTo(x, y)
                else:
                    path.lineTo(x, y)
            
            # Right edge
            right_available = height - (margin * 2)
            for i in range(points_per_side):
                y = margin + (i / (points_per_side - 1)) * right_available if points_per_side > 1 else margin
                amplitude = self.waveform_data[points_per_side + i] * 40
                x = width - margin - amplitude
                path.lineTo(x, y)
            
            # Bottom edge
            for i in range(points_per_side):
                x = width - margin - (i / (points_per_side - 1)) * top_available if points_per_side > 1 else width - margin
                amplitude = self.waveform_data[points_per_side * 2 + i] * 40
                y = height - margin - amplitude
                path.lineTo(x, y)
            
            # Left edge
            for i in range(points_per_side):
                y = height - margin - (i / (points_per_side - 1)) * right_available if points_per_side > 1 else height - margin
                amplitude = self.waveform_data[points_per_side * 3 + i] * 40
                x = margin + amplitude
                path.lineTo(x, y)
            
            # Close path
            path.closeSubpath()
            
            progress = self._playback_progress()
            if use_theme_viz:
                r, g, b = theme_primary_rgb
            else:
                if progress < 0.33:
                    t = progress / 0.33
                    r = int(74 + (0 - 74) * t)
                    g = int(144 + (255 - 144) * t)
                    b = int(226 + (255 - 226) * t)
                elif progress < 0.66:
                    t = (progress - 0.33) / 0.33
                    r = int(0 + (0 - 0) * t)
                    g = int(255 + (200 - 255) * t)
                    b = int(255 + (0 - 255) * t)
                else:
                    t = (progress - 0.66) / 0.34
                    r = int(0 + (255 - 0) * t)
                    g = int(200 + (255 - 200) * t)
                    b = int(0 + (0 - 0) * t)
            wave_color = QColor(r, g, b, 200)
            pen = QPen(wave_color, 2)
            pen.setCapStyle(Qt.PenCapStyle.RoundCap)
            pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
            painter.setPen(pen)
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawPath(path)
            
            # Add glow effect
            glow_color = QColor(r, g, b, 80)
            glow_pen = QPen(glow_color, 4)
            glow_pen.setCapStyle(Qt.PenCapStyle.RoundCap)
            glow_pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
            painter.setPen(glow_pen)
            painter.drawPath(path)
        elif self.viz_mode == 'vu_meter':
            # Two-band VU meter (bass/treble) - taller rails, stronger glow, peak highlight
            rect = rect
            width = rect.width()
            height = rect.height()
            
            margin = 18
            bar_width = 16
            max_bar_height = int(height * 0.55)
            base_y = height - margin
            
            bass_level = float(self.vu_levels[0]) if len(self.vu_levels) > 0 else 0.0
            treble_level = float(self.vu_levels[1]) if len(self.vu_levels) > 1 else 0.0
            bass_h = int(max(0, min(max_bar_height, bass_level * max_bar_height)))
            treble_h = int(max(0, min(max_bar_height, treble_level * max_bar_height)))
            
            # Background rails (slightly brighter so they read better)
            rail_color = QColor(255, 255, 255, 50)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QBrush(rail_color))
            painter.drawRoundedRect(margin, base_y - max_bar_height, bar_width, max_bar_height, 5, 5)
            painter.drawRoundedRect(width - margin - bar_width, base_y - max_bar_height, bar_width, max_bar_height, 5, 5)
            
            # Bass (left) and Treble (right): theme accent + icon when "Use Theme Colors", else default orange/blue
            if use_theme_viz:
                br, bg, bb = theme_primary_rgb
                tr, tg, tb = theme_secondary_rgb
                bass_color = QColor(br, bg, bb, 230)
                bass_glow = QColor(br, bg, bb, 130)
                treble_color = QColor(tr, tg, tb, 230)
                treble_glow = QColor(tr, tg, tb, 130)
                bass_cap = QColor(min(255, br + 40), min(255, bg + 40), min(255, bb + 40), 255)
                treble_cap = QColor(min(255, tr + 40), min(255, tg + 40), min(255, tb + 40), 255)
            else:
                bass_color = QColor(255, 180, 60, 230)
                bass_glow = QColor(255, 160, 40, 130)
                treble_color = QColor(100, 170, 255, 230)
                treble_glow = QColor(74, 144, 226, 130)
                bass_cap = QColor(255, 220, 140, 255)
                treble_cap = QColor(180, 210, 255, 255)
            if bass_h > 0:
                painter.setBrush(QBrush(bass_glow))
                painter.drawRoundedRect(margin - 2, base_y - bass_h - 2, bar_width + 4, bass_h + 4, 6, 6)
                painter.setBrush(QBrush(bass_color))
                painter.drawRoundedRect(margin, base_y - bass_h, bar_width, bass_h, 4, 4)
                painter.setBrush(QBrush(bass_cap))
                painter.drawRoundedRect(margin, base_y - bass_h, bar_width, min(6, bass_h), 3, 3)
            if treble_h > 0:
                painter.setBrush(QBrush(treble_glow))
                painter.drawRoundedRect(width - margin - bar_width - 2, base_y - treble_h - 2, bar_width + 4, treble_h + 4, 6, 6)
                painter.setBrush(QBrush(treble_color))
                painter.drawRoundedRect(width - margin - bar_width, base_y - treble_h, bar_width, treble_h, 4, 4)
                painter.setBrush(QBrush(treble_cap))
                painter.drawRoundedRect(width - margin - bar_width, base_y - treble_h, bar_width, min(6, treble_h), 3, 3)
        if self.particle_mode == 'particles':
            # Draw particle system (original - attraction to center)
            rect = rect
            painter.setPen(Qt.PenStyle.NoPen)
            for particle in self.particles:
                life_ratio = particle.get('life', 1.0) / particle.get('max_life', 1.0)
                alpha = int(255 * life_ratio)
                r, g, b = particle.get('color', (255, 100, 0))
                _viz_set_reuse_rgb(r, g, b, alpha)
                painter.setBrush(QBrush(_reuse_color))
                size = int(particle.get('size', 3.0) * life_ratio)
                if size > 0:
                    x = int(particle.get('x', 0))
                    y = int(particle.get('y', 0))
                    painter.drawEllipse(x - size//2, y - size//2, size, size)
                    if size > 3:
                        _viz_set_reuse_rgb(r, g, b, int(alpha * 0.5))
                        painter.setBrush(QBrush(_reuse_color))
                        painter.drawEllipse(x - size, y - size, size * 2, size * 2)
        elif self.particle_mode == 'snow':
            # Draw snowflakes
            rect = rect
            for particle in self.particles:
                r, g, b = particle.get('color', (255, 255, 255))
                alpha = int(200 + 55 * (0.5 + 0.5 * math.sin(particle.get('rotation', 0))))
                _viz_set_reuse_rgb(r, g, b, alpha)
                size = int(particle.get('size', 3.0))
                x = int(particle.get('x', 0))
                y = int(particle.get('y', 0))
                rotation = particle.get('rotation', 0)
                painter.save()
                painter.translate(x, y)
                painter.rotate(math.degrees(rotation))
                painter.setBrush(QBrush(_reuse_color))
                painter.setPen(Qt.PenStyle.NoPen)
                painter.drawEllipse(-size//2, -size//2, size, size)
                if size > 2:
                    pen = QPen(_reuse_color, max(1, size // 3))
                    pen.setCapStyle(Qt.PenCapStyle.RoundCap)
                    painter.setPen(pen)
                    # Horizontal line
                    painter.drawLine(-size, 0, size, 0)
                    # Vertical line
                    painter.drawLine(0, -size, 0, size)
                    # Diagonal lines for larger flakes
                    if size > 3:
                        diag_len = int(size * 0.7)
                        painter.drawLine(-diag_len, -diag_len, diag_len, diag_len)
                        painter.drawLine(-diag_len, diag_len, diag_len, -diag_len)
                
                painter.restore()
        elif self.particle_mode == 'rain':
            # Draw rain with depth and splashes
            for particle in self.particles:
                x = int(particle.get('x', 0))
                y = int(particle.get('y', 0))
                r, g, b = particle.get('color', (180, 200, 255))
                alpha = particle.get('alpha', 180)
                
                if particle.get('splash'):
                    # Splash: small expanding ring
                    frame = particle.get('splash_frame', 0)
                    splash_radius = 2 + frame * 2
                    splash_alpha = int(alpha * (1.0 - frame / 4.0))
                    if splash_alpha > 0:
                        _viz_set_reuse_rgb(r, g, b, splash_alpha)
                        painter.setPen(QPen(_reuse_color, 1))
                        painter.setBrush(Qt.BrushStyle.NoBrush)
                        painter.drawEllipse(x - splash_radius, y - splash_radius,
                                          splash_radius * 2, splash_radius * 2)
                else:
                    # Rain streak
                    length = particle.get('length', 15.0)
                    thickness = max(1, int(particle.get('thickness', 1.0)))
                    vx = particle.get('vx', 0)
                    vy = particle.get('vy', 4.0)
                    angle = math.atan2(vy, vx)
                    end_x = x + int(length * math.cos(angle))
                    end_y = y + int(length * math.sin(angle))
                    _viz_set_reuse_rgb(r, g, b, alpha)
                    pen = QPen(_reuse_color, thickness)
                    pen.setCapStyle(Qt.PenCapStyle.RoundCap)
                    painter.setPen(pen)
                    painter.drawLine(x, y, end_x, end_y)
        elif self.particle_mode == 'blizzard':
            # Draw blizzard snowflakes as simple circles
            painter.setPen(Qt.PenStyle.NoPen)
            for particle in self.particles:
                size = max(1, int(particle.get('size', 3.0)))
                x = int(particle.get('x', 0))
                y = int(particle.get('y', 0))
                r, g, b = particle.get('color', (255, 255, 255))
                _viz_set_reuse_rgb(r, g, b, 200)
                painter.setBrush(QBrush(_reuse_color))
                painter.drawEllipse(x - size//2, y - size//2, size, size)
        elif self.particle_mode == 'fireflies':
            # Draw glowing fireflies
            rect = rect
            
            painter.setPen(Qt.PenStyle.NoPen)
            for particle in self.particles:
                r, g, b = particle.get('color', (255, 255, 150))
                glow_phase = particle.get('glow_phase', 0)
                glow_intensity = 0.4 + 0.6 * (0.5 + 0.5 * math.sin(glow_phase))
                life_ratio = particle.get('life', 5.0) / particle.get('max_life', 5.0)
                alpha = int(255 * glow_intensity * life_ratio)
                _viz_set_reuse_rgb(r, g, b, alpha)
                size = int(particle.get('size', 3.0) * glow_intensity)
                x = int(particle.get('x', 0))
                y = int(particle.get('y', 0))
                if size > 0:
                    painter.setBrush(QBrush(_reuse_color))
                    painter.drawEllipse(x - size//2, y - size//2, size, size)
                    if size > 2:
                        _viz_set_reuse_rgb(r, g, b, int(alpha * 0.3))
                        painter.setBrush(QBrush(_reuse_color))
                        painter.drawEllipse(x - size, y - size, size * 2, size * 2)
        elif self.particle_mode == 'embers':
            # Draw rising embers (brighter core + stronger glow)
            rect = rect
            
            painter.setPen(Qt.PenStyle.NoPen)
            for particle in self.particles:
                r, g, b = particle.get('color', (255, 160, 40))
                life_ratio = particle.get('life', 1.0) / max(1e-6, particle.get('max_life', 1.0))
                flicker_phase = particle.get('flicker_phase', 0.0)
                flicker = 0.75 + 0.25 * (0.5 + 0.5 * math.sin(flicker_phase))
                alpha = min(255, int(280 * life_ratio * flicker))
                _viz_set_reuse_rgb(r, g, b, alpha)
                size = int(max(1.0, particle.get('size', 5.0) * (0.75 + 0.25 * flicker)))
                x = int(particle.get('x', 0))
                y = int(particle.get('y', 0))
                painter.setBrush(QBrush(_reuse_color))
                painter.drawEllipse(x - size//2, y - size//2, size, size)
                glow_alpha = min(255, int(alpha * 0.55))
                if glow_alpha > 0:
                    _viz_set_reuse_rgb(r, g, b, glow_alpha)
                    painter.setBrush(QBrush(_reuse_color))
                    glow_size = int(size * 2.0)
                    painter.drawEllipse(x - glow_size//2, y - glow_size//2, glow_size, glow_size)
        elif self.particle_mode == 'bubbles':
            # Draw glassy rising bubbles — soft fill, rim + gleam; quick pop when mid-rise
            for particle in self.particles:
                r, g, b = particle.get('color', (245, 250, 255))
                x = int(particle.get('x', 0))
                y = int(particle.get('y', 0))
                base_size = particle.get('size', 5.0)
                depth = particle.get('depth', 0.7)
                # Soft rim toward particle color so theme tint reads on glass bubbles.
                rim_r = min(255, (int(r) + 255) // 2)
                rim_g = min(255, (int(g) + 255) // 2)
                rim_b = min(255, (int(b) + 255) // 2)

                if particle.get('popping'):
                    pop_frame = particle.get('pop_frame', 0)
                    pop_progress = pop_frame / 5.0
                    size = int(base_size * (1.0 + pop_progress * 0.55))
                    alpha = int(130 * (1.0 - pop_progress))
                    if size > 0 and alpha > 0:
                        _viz_set_reuse_rgb(rim_r, rim_g, rim_b, alpha)
                        painter.setBrush(Qt.BrushStyle.NoBrush)
                        painter.setPen(QPen(_reuse_color, max(1, int(2 * (1.0 - pop_progress * 0.5)))))
                        painter.drawEllipse(x - size // 2, y - size // 2, size, size)
                    continue

                pulse_phase = particle.get('pulse_phase', 0)
                pulse_mod = 1.0 + 0.08 * math.sin(pulse_phase)
                size = int(base_size * pulse_mod)
                if size <= 0:
                    continue

                cx = x - size // 2
                cy = y - size // 2
                fill_alpha = int(14 + 30 * depth)
                gleam_alpha = int(18 + 22 * depth)
                rim_alpha = int(55 + 75 * depth)
                highlight_alpha = int(45 + 85 * depth)

                # Outer soft halo
                if size > 4:
                    halo = size + max(2, size // 4)
                    halo_cx = x - halo // 2
                    halo_cy = y - halo // 2
                    _viz_set_reuse_rgb(rim_r, rim_g, rim_b, gleam_alpha)
                    painter.setBrush(QBrush(_reuse_color))
                    painter.setPen(Qt.PenStyle.NoPen)
                    painter.drawEllipse(halo_cx, halo_cy, halo, halo)

                # Tinted glass fill
                _viz_set_reuse_rgb(r, g, b, fill_alpha)
                painter.setBrush(QBrush(_reuse_color))
                _viz_set_reuse_rgb(rim_r, rim_g, rim_b, rim_alpha)
                painter.setPen(QPen(_reuse_color, max(1, size // 6)))
                painter.drawEllipse(cx, cy, size, size)

                # Inner gleam arc (upper-left catch light)
                if size > 5:
                    gleam_w = max(2, size // 4)
                    gleam_h = max(2, size // 5)
                    _viz_set_reuse_rgb(rim_r, rim_g, rim_b, highlight_alpha)
                    painter.setBrush(QBrush(_reuse_color))
                    painter.setPen(Qt.PenStyle.NoPen)
                    painter.drawEllipse(
                        x - size // 4,
                        y - size // 4,
                        gleam_w,
                        gleam_h,
                    )
                    # Thin crescent stroke along the top-left edge
                    crescent_alpha = int(70 + 90 * depth)
                    _viz_set_reuse_rgb(rim_r, rim_g, rim_b, crescent_alpha)
                    crescent_pen = QPen(_reuse_color, max(1, size // 10))
                    crescent_pen.setCapStyle(Qt.PenCapStyle.RoundCap)
                    painter.setPen(crescent_pen)
                    painter.setBrush(Qt.BrushStyle.NoBrush)
                    inset = max(1, size // 7)
                    painter.drawArc(
                        cx + inset,
                        cy + inset,
                        size - inset * 2,
                        size - inset * 2,
                        35 * 16,
                        110 * 16,
                    )
        elif self.particle_mode == 'leaves':
            # Draw falling leaves as rotated ellipses with a stem line
            for particle in self.particles:
                r, g, b = particle.get('color', (200, 120, 20))
                size = int(particle.get('size', 10.0))
                if size <= 0:
                    continue
                x = int(particle.get('x', 0))
                y = int(particle.get('y', 0))
                rotation = particle.get('rotation', 0)
                aspect = particle.get('aspect', 0.5)
                
                painter.save()
                painter.translate(x, y)
                painter.rotate(math.degrees(rotation))
                
                # Leaf body: filled ellipse
                w = size
                h = int(size * aspect)
                _viz_set_reuse_rgb(r, g, b, 200)
                painter.setBrush(QBrush(_reuse_color))
                _viz_set_reuse_rgb(max(0, r - 40), max(0, g - 30), max(0, b - 10), 220)
                painter.setPen(QPen(_reuse_color, 1))
                painter.drawEllipse(-w//2, -h//2, w, h)
                
                # Center vein
                _viz_set_reuse_rgb(max(0, r - 60), max(0, g - 50), max(0, b - 20), 160)
                painter.setPen(QPen(_reuse_color, 1))
                painter.drawLine(-w//4, 0, w//4, 0)
                
                painter.restore()
        
        elif self.particle_mode == 'sparkles':
            # Draw sparkles as simple cross/plus shapes that fade in and out
            for particle in self.particles:
                r, g, b = particle.get('color', (255, 255, 255))
                life_ratio = particle.get('life', 1.0) / max(particle.get('max_life', 1.0), 0.01)
                # Smooth bell curve: fade in, peak, fade out
                intensity = math.sin(life_ratio * math.pi)
                alpha = int(220 * intensity)
                if alpha <= 4:
                    continue
                
                base_size = particle.get('size', 3.0)
                size = max(1, int(base_size * intensity))
                x = int(particle.get('x', 0))
                y = int(particle.get('y', 0))
                
                # Simple 4-point cross
                _viz_set_reuse_rgb(r, g, b, alpha)
                pen_width = max(1, size // 4)
                painter.setPen(QPen(_reuse_color, pen_width))
                painter.drawLine(x - size, y, x + size, y)
                painter.drawLine(x, y - size, x, y + size)
                
                # Tiny bright center
                if size > 2:
                    _viz_set_reuse_rgb(255, 255, 255, alpha)
                    painter.setPen(Qt.PenStyle.NoPen)
                    painter.setBrush(QBrush(_reuse_color))
                    painter.drawEllipse(x - 1, y - 1, 2, 2)
        elif self.particle_mode == 'confetti':
            # Draw confetti pieces (rotated squares/rectangles)
            rect = rect
            
            _viz_set_reuse_rgb(255, 255, 255, 210)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QBrush(_reuse_color))
            for particle in self.particles:
                size = int(particle.get('size', 6.0))
                if size <= 0:
                    continue
                x = int(particle.get('x', 0))
                y = int(particle.get('y', 0))
                rotation = float(particle.get('rotation', 0.0))
                painter.save()
                painter.translate(x, y)
                painter.rotate(rotation)
                r, g, b = particle.get('color', (255, 255, 255))
                _viz_set_reuse_rgb(r, g, b, 210)
                painter.setBrush(QBrush(_reuse_color))
                painter.drawRoundedRect(QRect(-size//2, -size//2, size, size), 2, 2)
                painter.restore()


_VIZ_MODE_CHIP: dict[str, str] = {
    "progress_ring": "Ring",
    "spectrum": "Spec",
    "radial_spectrum": "Radial",
    "waveform": "Wave",
    "vu_meter": "VU",
}

_PARTICLE_MODE_CHIP: dict[str, str] = {
    "bubbles": "Bubbles",
    "rain": "Rain",
    "sparks": "Sparks",
    "confetti": "Confetti",
    "snow": "Snow",
    "fireflies": "Fireflies",
    "stars": "Stars",
}


def _status_hex_to_rgb(hex_str: str, fallback: tuple[int, int, int] = (114, 193, 242)) -> tuple[int, int, int]:
    h = (hex_str or "").strip().lstrip("#")
    if len(h) >= 6:
        try:
            return (int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16))
        except ValueError:
            pass
    return fallback


def _status_accent_rgb(palette: Optional[dict[str, Any]]) -> tuple[int, int, int]:
    if palette:
        try:
            return _status_hex_to_rgb(palette_hued_accent_for_glow_hex(palette))
        except Exception:
            pass
    return (114, 193, 242)


def _status_shader_chip_label(mode: str) -> str:
    m = (mode or "").strip().lower()
    if not m or m == "none":
        return ""
    label = m.replace("st_", "").replace("_", " ").strip().title()
    if len(label) > 12:
        label = label[:11] + "…"
    return label


def iv_status_layer_chips(
    *,
    viz_mode: str = "none",
    atmosphere_engine: str = "none",
    atmosphere_mode: str = "none",
) -> list[str]:
    """Short labels for active IV viz / atmosphere layers."""
    chips: list[str] = []
    vm = (viz_mode or "none").strip().lower()
    if vm != "none":
        chips.append(_VIZ_MODE_CHIP.get(vm, vm.replace("_", " ").title()[:10]))
    engine = (atmosphere_engine or "none").strip().lower()
    mode = (atmosphere_mode or "none").strip().lower()
    if engine in ("shader_overlay", "shader_immersive") and mode not in ("", "none"):
        label = _status_shader_chip_label(mode)
        if label:
            chips.append(label)
    elif engine == "classic" and mode not in ("", "none"):
        chips.append(_PARTICLE_MODE_CHIP.get(mode, mode.replace("_", " ").title()[:10]))
    return chips


def _status_fps_chip_color(
    fps_current: float, fps_target: int
) -> tuple[int, int, int]:
    if fps_current <= 0 or fps_target <= 0:
        return (230, 230, 230)
    ratio = fps_current / float(fps_target)
    if ratio >= 0.90:
        return (130, 235, 155)
    if ratio >= 0.72:
        return (255, 210, 90)
    return (255, 145, 145)


def _status_brighten_rgb(
    rgb: tuple[int, int, int], *, mix: float = 0.45
) -> tuple[int, int, int]:
    r, g, b = rgb
    m = max(0.0, min(1.0, float(mix)))
    return (
        min(255, int(r + (255 - r) * m)),
        min(255, int(g + (255 - g) * m)),
        min(255, int(b + (255 - b) * m)),
    )


def _status_chip_font(*, monospace: bool = False) -> QFont:
    if monospace:
        font = QFont("Cascadia Mono", 8)
        if not font.exactMatch():
            font = QFont("Consolas", 8)
        font.setStyleHint(QFont.StyleHint.Monospace)
    else:
        font = QFont("Segoe UI", 8)
    return font


def _status_uniform_chip_height() -> int:
    """Shared chip height — mono FPS labels must match UI font chips in one row."""
    from PySide6.QtGui import QFontMetrics

    pad_y = 3
    fm_ui = QFontMetrics(_status_chip_font(monospace=False))
    fm_mono = QFontMetrics(_status_chip_font(monospace=True))
    content_h = max(
        fm_ui.height(),
        fm_mono.height(),
        fm_ui.ascent() + fm_ui.descent(),
        fm_mono.ascent() + fm_mono.descent(),
    )
    return max(18, int(content_h) + pad_y * 2)


def _status_draw_chip(
    painter: QPainter,
    x: int,
    y: int,
    text: str,
    *,
    accent_rgb: tuple[int, int, int],
    text_rgb: tuple[int, int, int] = (248, 248, 248),
    monospace: bool = False,
    fill_alpha: int = 36,
    border_alpha: int = 150,
    dark_alpha: int = 210,
    chip_h: Optional[int] = None,
) -> int:
    """Draw one rounded chip; return width consumed including trailing gap."""
    if not text:
        return 0
    painter.setFont(_status_chip_font(monospace=monospace))
    fm = painter.fontMetrics()
    pad_x = 6
    chip_w = max(20, fm.horizontalAdvance(text) + pad_x * 2)
    if chip_h is None:
        chip_h = _status_uniform_chip_height()
    chip_rect = QRect(x, y, chip_w, int(chip_h))
    path = QPainterPath()
    path.addRoundedRect(chip_rect, 5, 5)
    ar, ag, ab = accent_rgb
    # Dark base so chips stay legible on light or busy cover art.
    painter.fillPath(path, QColor(8, 8, 10, max(160, min(240, int(dark_alpha)))))
    painter.fillPath(path, QColor(ar, ag, ab, max(18, min(80, int(fill_alpha)))))
    painter.setPen(QPen(QColor(ar, ag, ab, max(100, min(220, int(border_alpha)))), 1))
    painter.drawPath(path)
    tr, tg, tb = text_rgb
    painter.setPen(QColor(tr, tg, tb, 252))
    painter.drawText(
        chip_rect,
        int(Qt.AlignmentFlag.AlignCenter),
        text,
    )
    return chip_w + 4


def paint_iv_status_overlay(
    painter: QPainter,
    rect: QRect,
    *,
    settings: dict[str, Any],
    fps_current: float = 0.0,
    fps_target: int = 50,
    fps_effective_target: Optional[int] = None,
    gpu_active: bool = False,
    particle_guard_factor: float = 1.0,
    particle_res_scale: float = 1.0,
    palette: Optional[dict[str, Any]] = None,
    render_mode: str = "main",
    loading: bool = False,
    layer_chips: Optional[list[str]] = None,
    warm_pool: bool = False,
) -> None:
    """Top-left segmented status chips for IV performance overlay."""
    if not settings.get("image_viewer_status_display", False):
        return
    try:
        if rect.width() <= 0:
            return
        accent = _status_accent_rgb(palette)
        target = fps_target if fps_target in (25, 30, 50) else 50
        effective = fps_effective_target if fps_effective_target in (25, 30, 50) else target
        mode_label = "Canvas" if (render_mode or "").strip().lower() == "canvas" else "Main"

        chip_specs: list[tuple[str, dict]] = []
        chip_specs.append((mode_label, {}))
        if loading:
            chip_specs.append(("Loading", {"text_rgb": (255, 220, 130)}))
        if warm_pool:
            chip_specs.append(("Warm", {"text_rgb": (190, 225, 255)}))
        chip_specs.append(("Sim", {}))
        if gpu_active:
            chip_specs.append(("GPU", {"text_rgb": (170, 225, 255)}))

        layers = list(layer_chips or [])
        if layers:
            layer_text = "+".join(layers[:3])
            if len(layers) > 3:
                layer_text += "+"
            chip_specs.append((layer_text, {"text_rgb": _status_brighten_rgb(accent)}))

        if fps_current > 0:
            fps_text = f"{int(fps_current)}fps"
            fps_color = _status_fps_chip_color(fps_current, effective)
            chip_specs.append(
                (
                    fps_text,
                    {
                        "monospace": True,
                        "text_rgb": fps_color,
                    },
                )
            )
        if effective != target:
            chip_specs.append(
                (
                    f"→{effective}",
                    {
                        "monospace": True,
                        "text_rgb": (255, 210, 90),
                    },
                )
            )

        auto_guard_on = bool(settings.get("image_viewer_auto_particle_guard", False))
        if auto_guard_on and particle_guard_factor < 0.995:
            chip_specs.append(
                (
                    f"G{particle_guard_factor:.2f}×",
                    {
                        "monospace": True,
                        "text_rgb": (255, 210, 90),
                    },
                )
            )
        if abs(particle_res_scale - 1.0) > 0.05:
            chip_specs.append(
                (
                    f"R{particle_res_scale:.2f}×",
                    {
                        "monospace": True,
                        "text_rgb": (220, 220, 230),
                    },
                )
            )

        if not chip_specs:
            return

        uniform_h = _status_uniform_chip_height()
        row_gap = 4
        x = 8
        y = 8
        max_x = rect.width() - 8
        row_y = y
        for label, opts in chip_specs:
            chip_kwargs = {
                "accent_rgb": accent,
                "text_rgb": opts.get("text_rgb", (248, 248, 248)),
                "monospace": bool(opts.get("monospace", False)),
                "fill_alpha": int(opts.get("fill_alpha", 36)),
                "border_alpha": int(opts.get("border_alpha", 150)),
                "chip_h": uniform_h,
            }
            w = _status_draw_chip(painter, x, row_y, label, **chip_kwargs)
            if w <= 0:
                continue
            if x + w > max_x and x > 8:
                row_y += uniform_h + row_gap
                x = 8
                w = _status_draw_chip(painter, x, row_y, label, **chip_kwargs)
            x += w
    except Exception:
        pass
