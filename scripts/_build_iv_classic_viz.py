"""Build modules/iv_classic_viz.py from player_widgets IV viz blocks."""
from __future__ import annotations

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PW = ROOT / "modules" / "player_widgets.py"
OUT = ROOT / "modules" / "iv_classic_viz.py"

# Line ranges are 1-based inclusive (from player_widgets.py).
TICK_VIZ_START, TICK_VIZ_END = 14641, 14779
TICK_PART_START, TICK_PART_END = 14855, 15521
PAINT_VIZ_START, PAINT_VIZ_END = 15602, 16137
PAINT_PART_START, PAINT_PART_END = 16140, 16441

HEADER = '''"""Shared IV classic viz + particle runtime (main IV and subprocess canvas)."""

from __future__ import annotations

import logging
import math
import random
import time
from typing import Any, Optional

from PySide6.QtCore import Qt, QRect
from PySide6.QtGui import QBrush, QColor, QPainter, QPainterPath, QPen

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
'''

TICK_FOOTER = '''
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

'''


def _read_lines(start: int, end: int) -> list[str]:
    lines = PW.read_text(encoding="utf-8").splitlines()
    return lines[start - 1 : end]


def _indent_tick_body(text: str, *, base: int = 8, src_base: int = 12) -> str:
    out_lines = []
    for line in text.splitlines():
        if not line.strip():
            out_lines.append("")
            continue
        stripped = line.lstrip()
        orig_indent = len(line) - len(stripped)
        relative = max(0, orig_indent - src_base)
        out_lines.append(" " * (base + relative) + stripped)
    return "\n".join(out_lines)


def _transform_tick_body(lines: list[str]) -> str:
    text = "\n".join(lines)
    text = re.sub(r"^\s*nonlocal[^\n]+\n", "", text, flags=re.MULTILINE)

    replacements = [
        (r"\bviz_mode\b", "self.viz_mode"),
        (r"\bparticle_mode\b", "self.particle_mode"),
        (r"\bviz_particles\b", "self.particles"),
        (r"\bviz_particle_pool\b", "self.particle_pool"),
        (r"\bviz_particle_timer\b", "self.particle_timer"),
        (r"\bviz_is_playing\b", "self.is_playing"),
        (r"\bviz_glow_phase\b", "self.glow_phase"),
        (r"\bviz_spectrum_data\b", "self.spectrum_data"),
        (r"\bviz_spectrum_phase\b", "self.spectrum_phase"),
        (r"\bviz_radial_spectrum_data\b", "self.radial_spectrum_data"),
        (r"\bviz_radial_phase\b", "self.radial_phase"),
        (r"\bviz_waveform_data\b", "self.waveform_data"),
        (r"\bviz_waveform_phase\b", "self.waveform_phase"),
        (r"\bviz_vu_levels\b", "self.vu_levels"),
        (r"\bviz_ring_energy\b", "self.ring_energy"),
        (r"\bviz_ring_bass_energy\b", "self.ring_bass_energy"),
        (r"\bviz_ring_treble_energy\b", "self.ring_treble_energy"),
        (r"\bviz_ring_smoothed_energy\b", "self.ring_smoothed_energy"),
        (r"\bviz_ring_smoothed_glow_energy\b", "self.ring_smoothed_glow_energy"),
        (r"\bviz_ring_pulse\b", "self.ring_pulse"),
        (r"\bviz_ring_size_mod\b", "self.ring_size_mod"),
        (r"\bviz_particle_guard_factor\b", "self.particle_guard_factor"),
        (r"\b_ring_procedural_band_targets\(\)", "self._ring_procedural_band_targets()"),
        (r"\b_viz_procedural_bar_energy\(", "self._procedural_bar_energy("),
        (r"\b_viz_procedural_wave_amplitude\(", "self._procedural_wave_amplitude("),
        (r"\b_viz_procedural_vu_targets\(", "self._procedural_vu_targets("),
        (r"\b_spawn_particle\(", "self._spawn_particle("),
        (r"\b_update_particle_guard_state\(\)", "self._update_particle_guard_state(settings)"),
    ]
    for pat, repl in replacements:
        text = re.sub(pat, repl, text)

    # Settings access
    text = re.sub(
        r"self\.parent_window and hasattr\(self\.parent_window, [\"']settings[\"']\)",
        "settings",
        text,
    )
    text = re.sub(
        r"self\.parent_window\.settings\.get\(",
        "settings.get(",
        text,
    )
    text = re.sub(
        r"\(\s*self\.parent_window\.settings\s+if \(self\.parent_window and hasattr\(self\.parent_window, [\"']settings[\"']\)\) else \{\}\s*\)",
        "settings",
        text,
    )
    text = re.sub(
        r"_ps = \(\s*settings\s+if \(settings\) else \{\}\s*\)",
        "_ps = settings",
        text,
    )

    text = re.sub(r"rect = viz_overlay\.rect\(\)", "_cw, _ch = canvas_w, canvas_h", text)
    text = re.sub(r"rect\.width\(\)", "_cw", text)
    text = re.sub(r"rect\.height\(\)", "_ch", text)
    text = re.sub(r"^\s*viz_overlay\.update\(\)\s*$", "", text, flags=re.MULTILINE)
    text = re.sub(r"^\s*schedule_coalesced_viz_overlay_update\(\)\s*$", "", text, flags=re.MULTILINE)
    text = re.sub(
        r"^\s*# Dev \(--test-crash-recovery\):.*?spawn_bubbles\(1\.2, 0\)\s*",
        "",
        text,
        flags=re.MULTILINE | re.DOTALL,
    )
    text = re.sub(r"\bself\.parent_window\.settings\b", "settings", text)
    text = re.sub(r"palette = \[", "confetti_palette = [", text)
    text = re.sub(r"random\.choice\(palette\)", "random.choice(confetti_palette)", text)

    return _indent_tick_body(text)


def _transform_paint_body(lines: list[str], *, is_viz: bool) -> str:
    text = "\n".join(lines)

    replacements = [
        (r"\bviz_mode\b", "self.viz_mode"),
        (r"\bparticle_mode\b", "self.particle_mode"),
        (r"\bviz_particles\b", "self.particles"),
        (r"\bviz_spectrum_data\b", "self.spectrum_data"),
        (r"\bviz_radial_spectrum_data\b", "self.radial_spectrum_data"),
        (r"\bviz_waveform_data\b", "self.waveform_data"),
        (r"\bviz_vu_levels\b", "self.vu_levels"),
        (r"\bviz_ring_smoothed_energy\b", "self.ring_smoothed_energy"),
        (r"\bviz_ring_bass_energy\b", "self.ring_bass_energy"),
        (r"\bviz_ring_treble_energy\b", "self.ring_treble_energy"),
        (r"\bviz_ring_smoothed_glow_energy\b", "self.ring_smoothed_glow_energy"),
        (r"\bviz_ring_pulse\b", "self.ring_pulse"),
        (r"\bviz_ring_size_mod\b", "self.ring_size_mod"),
        (r"\bviz_ring_geom_cache\b", "self.ring_geom_cache"),
        (r"\bviz_ring_theme_cache\b", "self.ring_theme_cache"),
        (r"\bviz_duration\b", "self.duration"),
        (r"\b_viz_playback_progress\(\)", "self._playback_progress()"),
        (r"\b_viz_hex_to_rgb\(", "_viz_hex_to_rgb("),
    ]
    for pat, repl in replacements:
        text = re.sub(pat, repl, text)

    text = re.sub(r"viz_overlay\.rect\(\)", "rect", text)
    text = re.sub(
        r"if self\.parent_window and hasattr\(self\.parent_window, [\"']settings[\"']\):",
        "if settings:",
        text,
    )
    text = re.sub(
        r"self\.parent_window\.settings\.get\(",
        "settings.get(",
        text,
    )
    text = re.sub(
        r"use_theme_viz = bool\(self\.parent_window\.settings\.get\('image_viewer_viz_use_theme_colors', True\)\) if self\.parent_window else False",
        "use_theme_viz = bool(settings.get('image_viewer_viz_use_theme_colors', True))",
        text,
    )
    text = re.sub(
        r"if use_theme_viz and self\.parent_window and hasattr\(self\.parent_window, 'get_palette'\):",
        "if use_theme_viz and palette:",
        text,
    )
    text = re.sub(
        r"p_viz = self\.parent_window\.get_palette\(\)",
        "p_viz = palette",
        text,
    )
    text = re.sub(
        r"if use_theme_viz and self\.parent_window and hasattr\(self\.parent_window, 'get_palette'\):",
        "if use_theme_viz and palette:",
        text,
    )
    text = re.sub(
        r"p_ring = self\.parent_window\.get_palette\(\) or \{\}",
        "p_ring = palette or {}",
        text,
    )
    text = re.sub(
        r"if self\.parent_window and hasattr\(self\.parent_window, [\"']settings[\"']\):",
        "if settings:",
        text,
    )

    # Strip leading elif/if viz_mode to integrate into paint - keep as elif chain
    if is_viz:
        text = re.sub(r"^            elif self\.viz_mode ==", "        elif self.viz_mode ==", text, count=1)
        text = re.sub(r"^            elif self\.viz_mode ==", "        elif self.viz_mode ==", text)
        text = re.sub(r"^            if self\.viz_mode ==", "        if self.viz_mode ==", text, count=1)
    else:
        text = re.sub(r"^            if self\.particle_mode ==", "        if self.particle_mode ==", text, count=1)
        text = re.sub(r"^            elif self\.particle_mode ==", "        elif self.particle_mode ==", text)

    # Reduce one indent level (from 12 to 8 inside paint)
    fixed = []
    for line in text.splitlines():
        if line.startswith("            "):
            fixed.append(line[4:])
        else:
            fixed.append(line)
    return "\n".join(fixed)


def main() -> None:
    tick_viz = _transform_tick_body(_read_lines(TICK_VIZ_START, TICK_VIZ_END))
    tick_part = _transform_tick_body(_read_lines(TICK_PART_START, TICK_PART_END))
    tick_preamble = '''        _now = time.time()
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

'''
    particle_preamble = '''        particle_speed_setting = settings.get("image_viewer_particle_speed", 50)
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

'''
    paint_viz = _transform_paint_body(_read_lines(PAINT_VIZ_START, PAINT_VIZ_END), is_viz=True)
    paint_part = _transform_paint_body(_read_lines(PAINT_PART_START, PAINT_PART_END), is_viz=False)

    content = (
        HEADER
        + tick_preamble
        + tick_viz
        + "\n"
        + particle_preamble
        + "\n"
        + tick_part
        + TICK_FOOTER
        + paint_viz
        + "\n"
        + paint_part
        + "\n"
    )
    OUT.write_text(content, encoding="utf-8")
    line_count = len(content.splitlines())
    print(f"Wrote {OUT} ({line_count} lines)")


if __name__ == "__main__":
    main()
