"""Image viewer particle scaling helpers (resolution, user size/max, governor)."""

from __future__ import annotations

import random
from typing import Optional

REF_WIDTH = 1920
REF_HEIGHT = 1080
REF_AREA = REF_WIDTH * REF_HEIGHT
RES_SCALE_MIN = 0.85
RES_SCALE_MAX = 1.5  # fullscreen particle size/cap ceiling (subtle upscale only)
# Fullscreen canvas side anchors for particle size/count (square IV canvas ≈ min(w, h)).
FS_CANVAS_SIDE_1080 = 1080
FS_CANVAS_SIDE_2K = 1440
FS_SCALE_AT_1080 = 1.2
FS_SCALE_AT_2K = 1.5
FS_WINDOWED_REF_SIDE = 635  # IMAGE_VIEWER_MIN_SIZE; scale begins above this in fullscreen
ABSOLUTE_PARTICLE_MAX = 800

SETTING_SIZE = "image_viewer_particle_size"
SETTING_MAX = "image_viewer_particle_max_count"
SIZE_DEFAULT = 50
MAX_DEFAULT = 50


class ParticlePool:
    """Reuse particle dicts to reduce GC spikes on spawn-heavy IV modes."""

    def __init__(self, max_size: int = ABSOLUTE_PARTICLE_MAX + 200):
        self._free: list[dict] = []
        self._max_size = max(0, int(max_size))

    def acquire(self, **fields) -> dict:
        if self._free:
            p = self._free.pop()
            p.clear()
            p.update(fields)
            return p
        return dict(fields)

    def release(self, particle: Optional[dict]) -> None:
        if not particle:
            return
        if len(self._free) < self._max_size:
            particle.clear()
            self._free.append(particle)

    def release_all(self, particles) -> None:
        if not particles:
            return
        for p in particles:
            self.release(p)

    def clear(self) -> None:
        self._free.clear()


def _slider_value(settings, key: str, default: int) -> int:
    if not settings:
        return default
    try:
        return max(0, min(100, int(round(float(settings.get(key, default))))))
    except (TypeError, ValueError):
        return default


def slider_to_multiplier(slider_value: int) -> float:
    """Speed / Count / Size sliders: 0→0×, 50→1.0×, 100→2.0×."""
    try:
        v = max(0, min(100, int(round(float(slider_value)))))
    except (TypeError, ValueError):
        v = 0
    return v / 50.0


def resolution_scale(width: int, height: int, *, fullscreen: bool = False) -> float:
    """1.0 windowed; gentle fullscreen upscale (~1.2 @ 1080p, ~1.5 @ 1440p, flat above)."""
    if not fullscreen:
        return 1.0
    side = max(1, min(int(width), int(height)))
    if side <= FS_WINDOWED_REF_SIDE:
        return 1.0
    if side <= FS_CANVAS_SIDE_1080:
        t = (side - FS_WINDOWED_REF_SIDE) / float(FS_CANVAS_SIDE_1080 - FS_WINDOWED_REF_SIDE)
        return 1.0 + t * (FS_SCALE_AT_1080 - 1.0)
    if side <= FS_CANVAS_SIDE_2K:
        t = (side - FS_CANVAS_SIDE_1080) / float(FS_CANVAS_SIDE_2K - FS_CANVAS_SIDE_1080)
        scale = FS_SCALE_AT_1080 + t * (FS_SCALE_AT_2K - FS_SCALE_AT_1080)
        return min(RES_SCALE_MAX, scale)
    return min(RES_SCALE_MAX, FS_SCALE_AT_2K)


def size_multiplier(settings) -> float:
    """User size slider: 0→0×, 50→1.0×, 100→2.0× (applied on top of resolution scale)."""
    return slider_to_multiplier(_slider_value(settings, SETTING_SIZE, SIZE_DEFAULT))


def user_max_particles(settings) -> int:
    """User max-on-screen ceiling: 0→150, 50→400, 100→800."""
    v = _slider_value(settings, SETTING_MAX, MAX_DEFAULT)
    return int(150 + (v / 100.0) * 650)


def particle_cap(
    base_cap: int,
    *,
    res_scale: float,
    effective_count_mult: float,
    user_ceiling: int,
) -> int:
    """Mode baseline cap × resolution × count/guard, clamped by user max and absolute max."""
    scaled = int(base_cap * res_scale * effective_count_mult)
    return max(0, min(ABSOLUTE_PARTICLE_MAX, user_ceiling, scaled))


def remove_particles_at_indices(
    particles: list,
    indices,
    pool: Optional[ParticlePool] = None,
) -> None:
    """Remove particles by index in-place (highest index first). Avoids per-frame list rebuild."""
    if not indices or not particles:
        return
    for i in sorted(set(indices), reverse=True):
        if 0 <= i < len(particles):
            if pool is not None:
                pool.release(particles[i])
            del particles[i]


def trim_particles(
    particles: list,
    cap: int,
    pool: Optional[ParticlePool] = None,
) -> list:
    if cap > 0 and len(particles) > cap:
        if pool is not None:
            for p in particles[:-cap]:
                pool.release(p)
        del particles[: len(particles) - cap]
    return particles


def vertical_fall_scale(height: int) -> float:
    """Scale downward speed so fall time stays ~constant vs 1080p (fullscreen / tall windows)."""
    h = max(1, int(height))
    scale = h / float(REF_HEIGHT)
    return max(RES_SCALE_MIN, min(RES_SCALE_MAX, scale))


def horizontal_motion_scale(width: int) -> float:
    """Scale horizontal drift for diagonal effects (e.g. blizzard) on wide canvases."""
    w = max(1, int(width))
    scale = w / float(REF_WIDTH)
    return max(RES_SCALE_MIN, min(RES_SCALE_MAX, scale))


def particle_offscreen(
    particle: dict,
    width: int,
    height: int,
    margin: int = 50,
) -> bool:
    x = float(particle.get("x", 0))
    y = float(particle.get("y", 0))
    w = max(1, int(width))
    h = max(1, int(height))
    m = int(margin)
    return x < -m or x > w + m or y < -m or y > h + m


def trim_particles_fall_modes(
    particles: list,
    cap: int,
    width: int,
    height: int,
    *,
    margin: int = 50,
    pool: Optional[ParticlePool] = None,
) -> list:
    """When over cap, drop off-screen particles; keep in-flight ones closest to finishing their fall (largest y)."""
    if cap <= 0:
        if pool is not None:
            pool.release_all(particles)
        return []
    on_screen = []
    for p in particles:
        if particle_offscreen(p, width, height, margin):
            if pool is not None:
                pool.release(p)
        else:
            on_screen.append(p)
    if len(on_screen) <= cap:
        return on_screen
    # List order is spawn order (oldest first). [-cap:] kept newest spawns near the top and
    # deleted flakes that had almost reached the bottom — keep highest y instead.
    on_screen.sort(key=lambda p: float(p.get("y", 0)), reverse=True)
    if pool is not None:
        for p in on_screen[cap:]:
            pool.release(p)
    return on_screen[:cap]


def trim_particles_rise_modes(
    particles: list,
    cap: int,
    width: int,
    height: int,
    *,
    margin: int = 50,
    pool: Optional[ParticlePool] = None,
) -> list:
    """When over cap, drop off-screen particles; cull bottom spawns before mid-rise bubbles (smallest y)."""
    if cap <= 0:
        if pool is not None:
            pool.release_all(particles)
        return []
    on_screen = []
    for p in particles:
        if particle_offscreen(p, width, height, margin):
            if pool is not None:
                pool.release(p)
        else:
            on_screen.append(p)
    if len(on_screen) <= cap:
        return on_screen
    # Prefer keeping bubbles that have risen further (smaller y); drop fresh bottom spawns first.
    on_screen.sort(key=lambda p: float(p.get("y", 0)))
    if pool is not None:
        for p in on_screen[cap:]:
            pool.release(p)
    return on_screen[:cap]


def blizzard_particle_offscreen(
    particle: dict,
    width: int,
    height: int,
    margin: int = 50,
) -> bool:
    """Blizzard: do not despawn on left edge until the flake is near the bottom of the canvas."""
    x = float(particle.get("x", 0))
    y = float(particle.get("y", 0))
    w = max(1, int(width))
    h = max(1, int(height))
    m = int(margin)
    if y > h + m or y < -m:
        return True
    if x > w + m:
        return True
    if x < -m and y > h * 0.9:
        return True
    return False


def scaled_spawn_amount(base_lo: int, base_hi: int, mult: float) -> int:
    """Integer spawn count with fractional probability (mult includes res + count + guard)."""
    base = random.randint(base_lo, base_hi)
    target = base * mult
    n = int(target)
    if n < target and random.random() < (target - n):
        n += 1
    return max(0, n)


def rand_particle_size(lo: float, hi: float, size_scale: float) -> float:
    return random.uniform(lo * size_scale, hi * size_scale)


# --- Classic particle theme tint + cycle ---------------------------------

SETTING_CLASSIC_USE_THEME = "image_viewer_classic_use_theme_colors"
SETTING_CLASSIC_CYCLE_ENABLED = "image_viewer_classic_cycle_enabled"
SETTING_CLASSIC_CYCLE_TRIGGER = "image_viewer_classic_cycle_trigger"
SETTING_CLASSIC_CYCLE_INTERVAL_SEC = "image_viewer_classic_cycle_interval_sec"
SETTING_CLASSIC_CYCLE_ORDER = "image_viewer_classic_cycle_order"
SETTING_CLASSIC_CYCLE_MANUAL_MODE = "image_viewer_classic_cycle_manual_mode"

# Match Classic accordion modes (exclude none; "particles" is legacy / not in menu).
CLASSIC_CYCLE_MODES = (
    "snow",
    "rain",
    "blizzard",
    "fireflies",
    "embers",
    "bubbles",
    "leaves",
    "sparkles",
    "confetti",
)

# Soft tint toward album accent (weather/bubbles need enough strength to read on near-white).
_CLASSIC_THEME_TINT_STRENGTH = {
    "snow": 0.50,
    "rain": 0.52,
    "blizzard": 0.50,
    "sparkles": 0.42,
    "bubbles": 0.58,
    "leaves": 0.50,
    "fireflies": 0.60,
    "embers": 0.72,
    "confetti": 0.68,
    "particles": 0.72,
}

_classic_shuffle_bag: list[str] = []
_classic_shuffle_bag_key: str = ""


def classic_use_theme_colors(settings: Optional[dict]) -> bool:
    if not settings:
        return False
    return bool(settings.get(SETTING_CLASSIC_USE_THEME, False))


def classic_cycle_enabled(settings: Optional[dict]) -> bool:
    if not settings:
        return False
    return bool(settings.get(SETTING_CLASSIC_CYCLE_ENABLED, False))


def classic_cycle_trigger(settings: Optional[dict]) -> str:
    from modules.iv_shader_effects import CYCLE_TRIGGER_CHOICES, CYCLE_TRIGGER_TRACK

    raw = str((settings or {}).get(SETTING_CLASSIC_CYCLE_TRIGGER) or CYCLE_TRIGGER_TRACK).strip().lower()
    return raw if raw in CYCLE_TRIGGER_CHOICES else CYCLE_TRIGGER_TRACK


def classic_cycle_order(settings: Optional[dict]) -> str:
    from modules.iv_shader_effects import CYCLE_ORDER_CHOICES, CYCLE_ORDER_SEQUENTIAL

    raw = str((settings or {}).get(SETTING_CLASSIC_CYCLE_ORDER) or CYCLE_ORDER_SEQUENTIAL).strip().lower()
    return raw if raw in CYCLE_ORDER_CHOICES else CYCLE_ORDER_SEQUENTIAL


def classic_cycle_interval_sec(settings: Optional[dict]) -> int:
    from modules.iv_shader_effects import (
        SHADER_CYCLE_INTERVAL_DEFAULT_SEC,
        SHADER_CYCLE_INTERVAL_MAX_SEC,
        SHADER_CYCLE_INTERVAL_MIN_SEC,
    )

    try:
        val = int(
            (settings or {}).get(SETTING_CLASSIC_CYCLE_INTERVAL_SEC, SHADER_CYCLE_INTERVAL_DEFAULT_SEC)
        )
    except (TypeError, ValueError):
        val = SHADER_CYCLE_INTERVAL_DEFAULT_SEC
    return max(SHADER_CYCLE_INTERVAL_MIN_SEC, min(SHADER_CYCLE_INTERVAL_MAX_SEC, val))


def save_classic_cycle_manual(settings: dict, mode: str) -> None:
    mode = str(mode or "none").strip().lower()
    if mode in CLASSIC_CYCLE_MODES:
        settings[SETTING_CLASSIC_CYCLE_MANUAL_MODE] = mode


def resolve_classic_cycle_manual(settings: Optional[dict]) -> str:
    mode = str((settings or {}).get(SETTING_CLASSIC_CYCLE_MANUAL_MODE) or "none").strip().lower()
    return mode if mode in CLASSIC_CYCLE_MODES else "none"


def _pick_next_random_classic_mode(current: str) -> str:
    global _classic_shuffle_bag, _classic_shuffle_bag_key
    key = "|".join(CLASSIC_CYCLE_MODES)
    if key != _classic_shuffle_bag_key:
        _classic_shuffle_bag = []
        _classic_shuffle_bag_key = key

    def _refill() -> None:
        global _classic_shuffle_bag
        bag = list(CLASSIC_CYCLE_MODES)
        random.shuffle(bag)
        if len(bag) > 1 and bag[0] == current:
            for i in range(1, len(bag)):
                if bag[i] != current:
                    bag[0], bag[i] = bag[i], bag[0]
                    break
        _classic_shuffle_bag = bag

    if not _classic_shuffle_bag:
        _refill()
    for i, cand in enumerate(_classic_shuffle_bag):
        if cand != current:
            return _classic_shuffle_bag.pop(i)
    _refill()
    for i, cand in enumerate(_classic_shuffle_bag):
        if cand != current:
            return _classic_shuffle_bag.pop(i)
    return _classic_shuffle_bag.pop(0) if _classic_shuffle_bag else CLASSIC_CYCLE_MODES[0]


def pick_next_classic_cycle_mode(
    current_mode: str,
    *,
    order: str = "sequential",
) -> Optional[str]:
    """Next classic particle mode (never none)."""
    from modules.iv_shader_effects import CYCLE_ORDER_RANDOM

    modes = CLASSIC_CYCLE_MODES
    if not modes:
        return None
    cur = str(current_mode or "none").strip().lower()
    order = str(order or "sequential").strip().lower()
    if order == CYCLE_ORDER_RANDOM:
        return _pick_next_random_classic_mode(cur)
    if cur in modes:
        idx = modes.index(cur)
        return modes[(idx + 1) % len(modes)]
    return modes[0]


def accent_rgb_from_palette(palette: Optional[dict]) -> Optional[tuple[int, int, int]]:
    if not palette:
        return None
    try:
        from modules.utils import palette_hued_accent_for_glow_hex

        hex_str = palette_hued_accent_for_glow_hex(palette)
    except Exception:
        hex_str = (palette.get("accent") or palette.get("loading_accent") or "") if palette else ""
    h = str(hex_str or "").strip().lstrip("#")
    if len(h) < 6:
        return None
    try:
        return (int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16))
    except ValueError:
        return None


def tint_classic_particle_rgb(
    rgb: tuple,
    mode: str,
    accent_rgb: Optional[tuple[int, int, int]],
    *,
    use_theme: bool = True,
) -> tuple[int, int, int]:
    """Lerp particle RGB toward album accent; near-white sources get a stronger pull."""
    if not use_theme or not accent_rgb or not rgb:
        try:
            return (int(rgb[0]), int(rgb[1]), int(rgb[2]))
        except Exception:
            return (255, 255, 255)
    try:
        r, g, b = int(rgb[0]), int(rgb[1]), int(rgb[2])
    except Exception:
        return (255, 255, 255)
    ar, ag, ab = accent_rgb
    strength = float(_CLASSIC_THEME_TINT_STRENGTH.get(str(mode or "").strip().lower(), 0.5))
    # Near-white / low-chroma flakes wash out with a light lerp — boost pull so accent reads.
    mx, mn = max(r, g, b), min(r, g, b)
    if mx >= 200 and (mx - mn) <= 55:
        strength = min(1.0, max(strength, 0.45) * 1.2)
    strength = max(0.0, min(1.0, strength))
    if strength <= 0.0:
        return (r, g, b)
    return (
        max(0, min(255, int(round(r * (1.0 - strength) + ar * strength)))),
        max(0, min(255, int(round(g * (1.0 - strength) + ag * strength)))),
        max(0, min(255, int(round(b * (1.0 - strength) + ab * strength)))),
    )


def maybe_tint_classic_particle_color(
    rgb: tuple,
    mode: str,
    *,
    settings: Optional[dict] = None,
    palette: Optional[dict] = None,
    accent_rgb: Optional[tuple[int, int, int]] = None,
) -> tuple[int, int, int]:
    if not classic_use_theme_colors(settings):
        try:
            return (int(rgb[0]), int(rgb[1]), int(rgb[2]))
        except Exception:
            return (255, 255, 255)
    accent = accent_rgb or accent_rgb_from_palette(palette)
    return tint_classic_particle_rgb(rgb, mode, accent, use_theme=True)
