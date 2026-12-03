"""Image viewer GPU shader atmospheres (overlay + immersive presets).

Renders via an offscreen OpenGL context and paints frames on a plain QWidget overlay.
This avoids embedding QOpenGLWidget in the WebEngine UI tree (which can hard-crash).
"""

from __future__ import annotations

import logging
import os
import random
import time
from pathlib import Path
from typing import Callable, Dict, List, Optional, Tuple, Union

import numpy as np

from PySide6.QtCore import Qt, QTimer, Signal, QRect
from PySide6.QtGui import QImage, QOpenGLFunctions, QPainter, QPixmap, QSurfaceFormat, QFont
from PySide6.QtOpenGL import (
    QOpenGLBuffer,
    QOpenGLFramebufferObject,
    QOpenGLFramebufferObjectFormat,
    QOpenGLShader,
    QOpenGLShaderProgram,
    QOpenGLTexture,
    QOpenGLVertexArrayObject,
)
from PySide6.QtWidgets import QWidget

logger = logging.getLogger(__name__)

SETTING_SHADER_ENABLED = "image_viewer_shader_effects_enabled"
SETTING_SHADER_RENDER_MAX_EDGE = "image_viewer_shader_render_max_edge"
SETTING_SHADER_RENDER_NATIVE = "image_viewer_shader_render_native"
SETTING_SHADER_RENDER_MAX_EDGE_WINDOWED = "image_viewer_shader_render_max_edge_windowed"
SETTING_SHADER_RENDER_NATIVE_WINDOWED = "image_viewer_shader_render_native_windowed"
SETTING_SHADER_USE_THEME_COLORS = "image_viewer_shader_use_theme_colors"
SETTING_SHADER_CYCLE_ENABLED = "image_viewer_shader_cycle_enabled"
SETTING_SHADER_CYCLE_TRIGGER = "image_viewer_shader_cycle_trigger"
SETTING_SHADER_CYCLE_INTERVAL_SEC = "image_viewer_shader_cycle_interval_sec"
SETTING_SHADER_CYCLE_POOL = "image_viewer_shader_cycle_pool"
SETTING_SHADER_CYCLE_ORDER = "image_viewer_shader_cycle_order"
SETTING_SHADER_CYCLE_MANUAL_ENGINE = "image_viewer_shader_cycle_manual_engine"
SETTING_SHADER_CYCLE_MANUAL_MODE = "image_viewer_shader_cycle_manual_mode"
SETTING_ATMOSPHERE_ENGINE = "image_viewer_atmosphere_engine"
SETTING_ATMOSPHERE_MODE = "image_viewer_atmosphere_mode"
SETTING_IV_EFFECTS_ACCORDION_OPEN = "image_viewer_effects_accordion_open"

ITEM_ENGINE_ROLE = Qt.ItemDataRole.UserRole + 1
LEGACY_PARTICLES_KEY = "image_viewer_particles"

ENGINE_NONE = "none"
ENGINE_CLASSIC = "classic"
ENGINE_SHADER_OVERLAY = "shader_overlay"
ENGINE_SHADER_IMMERSIVE = "shader_immersive"

CYCLE_TRIGGER_TRACK = "track"
CYCLE_TRIGGER_URL = "url"
CYCLE_TRIGGER_TIMER = "timer"
CYCLE_TRIGGER_CHOICES = (CYCLE_TRIGGER_TRACK, CYCLE_TRIGGER_URL, CYCLE_TRIGGER_TIMER)


def cycle_reason_matches_trigger(trigger: str, reason: str) -> bool:
    """True when an advance *reason* should fire for the user's selected *trigger*.

    "Every track" also accepts URL-load advances — a new album/page is a new
    listening context even when the in-page track number stays at 1.
    """
    trig = str(trigger or "").strip().lower()
    why = str(reason or "").strip().lower()
    if not why:
        return True
    if why == trig:
        return True
    return trig == CYCLE_TRIGGER_TRACK and why == CYCLE_TRIGGER_URL


def cycle_reason_uses_track_debounce(trigger: str, reason: str) -> bool:
    """Debounce track-identity polls and URL advances under the track trigger."""
    trig = str(trigger or "").strip().lower()
    why = str(reason or "").strip().lower()
    if why == CYCLE_TRIGGER_TRACK:
        return True
    return trig == CYCLE_TRIGGER_TRACK and why == CYCLE_TRIGGER_URL

CYCLE_POOL_ALL = "all"
CYCLE_POOL_OVERLAY = "overlay"
CYCLE_POOL_IMMERSIVE = "immersive"
CYCLE_POOL_CHOICES = (CYCLE_POOL_ALL, CYCLE_POOL_OVERLAY, CYCLE_POOL_IMMERSIVE)

CYCLE_ORDER_SEQUENTIAL = "sequential"
CYCLE_ORDER_RANDOM = "random"
CYCLE_ORDER_CHOICES = (CYCLE_ORDER_SEQUENTIAL, CYCLE_ORDER_RANDOM)

SHADER_CYCLE_INTERVAL_DEFAULT_SEC = 120
SHADER_CYCLE_INTERVAL_MIN_SEC = 10
SHADER_CYCLE_INTERVAL_MAX_SEC = 3600

# Shuffle-bag state for random cycle (avoids immediate repeats until pool is exhausted).
_cycle_shuffle_bag: List[Tuple[str, str]] = []
_cycle_shuffle_bag_key: str = ""

OVERLAY_PRESETS: Dict[str, str] = {
    # Cold & wet
    "gt_snow": "Gentle Snow",
    "st_snow": "Drifting Snow",
    "rain": "Rain on Glass",
    "st_raindrops": "Rain Drops",
    "gt_mnoise": "Mist",
    # Fire & celebration
    "gt_sparks": "Falling Embers",
    "st_sparks": "Rising Embers",
    "st_sparks_drift": "Camp Fire",
    "st_flame": "Flame",
    "st_lava_lamp": "Lava Lamp",
    "gt_fireworks": "Fireworks",
    "gt_rockets": "Rockets",
    "st_confetti": "Confetti",
    # Organic & sky
    "spores": "Spores",
    "st_fireflies": "Fireflies",
    "st_clouds": "Clouds",
    # Light & glow
    "gt_bloom": "Bloom",
    "gt_rays": "Light Rays",
    "st_electron": "Electron",
    "st_chroma_flower": "Chroma Flower",
    # Post-process (samples cover art)
    "st_rainbow": "Rainbow",
    "gt_vhs": "VHS",
    "gt_drunkard": "Drunkard",
}

IMMERSIVE_PRESETS: Dict[str, str] = {
    "nebula": "Nebula",
    "st_frostbyte": "Warp Field",
    "st_plasma_vortex": "Plasma Vortex",
    "st_dive": "Geometry Dive",
    "st_jump_man": "Jump Man",
    "st_tetrominos": "Tetrominos",
    "st_zelda": "Octoroks",
    "st_jokers": "Jokers",
    "st_tidal_wave": "Tidal Wave",
}

# IV effects menu order (theme groups — cold/wet → fire → organic → light → post → immersive).
SHADER_MENU_OVERLAY_ORDER: Tuple[str, ...] = (
    "gt_snow",
    "st_snow",
    "rain",
    "st_raindrops",
    "gt_mnoise",
    "gt_sparks",
    "st_sparks",
    "st_sparks_drift",
    "st_flame",
    "st_lava_lamp",
    "gt_fireworks",
    "gt_rockets",
    "st_confetti",
    "spores",
    "st_fireflies",
    "st_clouds",
    "gt_bloom",
    "gt_rays",
    "st_electron",
    "st_chroma_flower",
    "st_rainbow",
    "gt_vhs",
    "gt_drunkard",
)

SHADER_MENU_IMMERSIVE_ORDER: Tuple[str, ...] = (
    "nebula",
    "st_frostbyte",
    "st_plasma_vortex",
    "st_dive",
    "st_jump_man",
    "st_tetrominos",
    "st_zelda",
    "st_jokers",
    "st_tidal_wave",
)

# Short description + source (second line) for menu tooltips.
PRESET_TOOLTIPS: Dict[str, Tuple[str, str]] = {
    "spores": ("Floating spore particles.", "Shadertoy · Andrew Baldwin"),
    "rain": ("Rain streaks over the art.", "Shadertoy · BigWings"),
    "gt_snow": ("Soft, gentle falling snow.", "Ghostty · Andrew Baldwin"),
    "st_snow": ("Slow drifting snowflakes.", "Shadertoy · Emil"),
    "st_raindrops": ("Raindrops on glass.", "Shadertoy · Zavie"),
    "gt_mnoise": ("Drifting mist and fog.", "Ghostty"),
    "gt_sparks": ("Embers falling through the air.", "Ghostty · Jan Mróz"),
    "st_sparks": ("Embers rising from fire.", "Shadertoy · jaszunio15"),
    "st_sparks_drift": ("Warm campfire sparks.", "Shadertoy · sjeiti"),
    "st_flame": ("Volumetric flame over the art.", "Shadertoy · XT95 / anatole duprat"),
    "st_lava_lamp": ("Metaball lava-lamp blobs over the art.", "Shadertoy · 3sySRK"),
    "gt_fireworks": ("Bursting fireworks.", "Ghostty · BigWings"),
    "gt_rockets": ("Firework rockets with trails.", "Ghostty"),
    "st_confetti": ("Colorful falling confetti.", "Shadertoy"),
    "st_fireflies": ("Blinking fireflies.", "Shadertoy"),
    "st_clouds": ("Drifting clouds.", "Shadertoy · Jeff Symons"),
    "gt_bloom": ("Bloom glow on bright areas.", "Ghostty"),
    "gt_rays": ("Underwater light rays.", "Ghostty · Shadertoy"),
    "st_electron": ("CRT electron beam trail over the art.", "Shadertoy · 3tlXWS"),
    "st_chroma_flower": ("Spinning chroma flower ring over the art.", "Shadertoy · 4fcBR7"),
    "st_rainbow": ("Animated rainbow wash on the cover (no geometry).", "Shadertoy · wtdSR8 palette"),
    "gt_vhs": ("VHS tape look on the cover.", "Ghostty · Alex Brinsmead"),
    "gt_drunkard": ("Swimmy drunk-cam distortion.", "Ghostty · moni-dz"),
    "nebula": ("Deep starfield nebula.", "Shadertoy · Pablo Andrioli"),
    "st_frostbyte": ("Abstract warp noise field.", "Shadertoy · Frostbyte · CC BY-NC-SA 4.0"),
    "st_plasma_vortex": ("Radial plasma noise vortex.", "Shadertoy · DldfWj / WtfXRj"),
    "st_dive": ("B&W geometry dive with dust & light ring.", "Shadertoy · cst3zl / Deep4"),
    "st_jump_man": ("SMB 1-1 pixel run (loops).", "Shadertoy · XtlSD7"),
    "st_tetrominos": ("Tetris pieces assemble over the art (constant speed).", "Shadertoy · Kali · XllGDj"),
    "st_zelda": ("Overworld stroll with octoroks (loops).", "Shadertoy · hlorenzi · 4sjGD1"),
    "st_jokers": ("Balatro-style swirling paint.", "localthunk · Shadertoy · XXtBRr"),
    "st_tidal_wave": ("Grayscale fractal tidal tunnel.", "Shadertoy · sc33z4"),
}

# Migrated to none when loading saved settings.
_REMOVED_SHADER_MODES = frozenset(
    {
        "gt_starfield",
        "gt_starfield_colors",
        "gt_gradient",
        "gt_interference",
        "gt_crt",
        "gt_tft",
        "hyperspace",
        "ocean",
        "snow",
        "st_squareish",
        "gt_galaxy",
        "st_synth_canyon",
        "st_synth_ridges",
        "st_square_pulse",
        "st_tidal_wave_orig",
    }
)

# Ghostty-style GPU presets.
GT_PRESET_IDS = frozenset(
    {
        "gt_snow",
        "gt_fireworks",
        "gt_rockets",
        "gt_sparks",
        "gt_bloom",
        "gt_mnoise",
        "gt_rays",
        "gt_vhs",
        "gt_drunkard",
    }
)

# Sample cover canvas for luminance masks or post-process (never baked into overlay output).
# Sample cover canvas for luminance masks or post-process (never baked into overlay output).
ICHANNEL0_SAMPLE_PRESET_IDS = frozenset(
    {
        "gt_bloom",
        "gt_vhs",
        "gt_drunkard",
        "st_raindrops",
        # Jump Man bakes cover+CRT at shader res (8-bit aesthetic).
        "st_jump_man",
    }
)

# Full-canvas post-process — warps/filters iChannel0; paint opaque on shader layer.
POSTPROCESS_PRESET_IDS = frozenset(
    {
        "gt_vhs",
        "gt_drunkard",
        "st_jump_man",
    }
)

# Low-res effect layer blended over native full-res cover (Qt SourceOver + shader alpha).
COVER_MIX_OVERLAY_PRESET_IDS = frozenset(
    {
        "st_jokers",
        "nebula",
        "st_frostbyte",
        "st_zelda",
        "st_dive",
        "st_tetrominos",
    }
)

# Presets that remap to the theme accent when Use Theme Colors is on.
THEME_TINT_PRESET_IDS = frozenset(
    {
        "gt_snow",
        "st_snow",
        "spores",
        "rain",
        "gt_mnoise",
        "gt_sparks",
        "st_sparks",
        "st_sparks_drift",
        "st_flame",
        "st_lava_lamp",
        "gt_fireworks",
        "gt_rockets",
        "st_confetti",
        "st_fireflies",
        "st_clouds",
        "gt_bloom",
        "gt_rays",
        "st_electron",
        "st_chroma_flower",
        "st_rainbow",
        "st_dive",
        "st_tidal_wave",
        "nebula",
        "st_frostbyte",
        "st_plasma_vortex",
        "st_jokers",
        "st_tetrominos",
    }
)

# Low-res tint factor multiplied over native cover (keeps art sharp).
SHADER_MULTIPLY_PAINT_PRESET_IDS = frozenset({"st_rainbow"})

# Qt paint uses additive blend so bright overlays read as glow on cover art.
GT_ADDITIVE_PAINT_PRESET_IDS = frozenset(
    {
        "gt_snow",
        "gt_fireworks",
        "gt_rockets",
        "gt_sparks",
        "gt_bloom",
        "gt_mnoise",
        "gt_rays",
        "st_fireflies",
        "st_snow",
        "st_sparks",
        "st_sparks_drift",
        "st_flame",
        "st_electron",
        "st_chroma_flower",
        "st_dive",
        "st_plasma_vortex",
    }
)

# Fullscreen IV shaders render at reduced resolution (longest edge) then upscale on paint.
SHADER_RENDER_MAX_EDGE_DEFAULT = 800
SHADER_RENDER_MAX_EDGE_MIN = 640
SHADER_RENDER_MAX_EDGE_MAX = 3840
SHADER_RENDER_EDGE_STEP = 32
SHADER_RENDER_NATIVE_DEFAULT = False
# Windowed IV shaders are capped the same way; default cap is a no-op at the small default dialog
# size (~635px) and only kicks in once the window is enlarged beyond the cap.
SHADER_RENDER_MAX_EDGE_WINDOWED_DEFAULT = 800
SHADER_RENDER_NATIVE_WINDOWED_DEFAULT = False


def iter_shader_menu_presets(engine: str) -> List[Tuple[str, str]]:
    """Preset id and display label in IV effects menu order."""
    if engine == ENGINE_SHADER_OVERLAY:
        order = SHADER_MENU_OVERLAY_ORDER
        labels = OVERLAY_PRESETS
    elif engine == ENGINE_SHADER_IMMERSIVE:
        order = SHADER_MENU_IMMERSIVE_ORDER
        labels = IMMERSIVE_PRESETS
    else:
        return []
    return [(pid, labels[pid]) for pid in order if pid in labels]

_SHADERS_DIR = Path(__file__).resolve().parent / "shaders"

CLASSIC_PARTICLE_MODES = (
    "none",
    "snow",
    "rain",
    "blizzard",
    "fireflies",
    "embers",
    "bubbles",
    "leaves",
    "sparkles",
    "confetti",
    "particles",
)

_VERTEX_SRC = """#version 330 core
layout(location = 0) in vec2 aPos;
void main() {
    gl_Position = vec4(aPos, 0.0, 1.0);
}
"""

_VERTICES = np.array(
    [-1.0, -1.0, 1.0, -1.0, -1.0, 1.0, 1.0, 1.0],
    dtype=np.float32,
)

# PySide6 QOpenGLFunctions exposes gl* calls but not GL_* enum constants — use GLenum values.
_GL_BLEND = 0x0BE2
_GL_SRC_ALPHA = 0x0302
_GL_ONE_MINUS_SRC_ALPHA = 0x0303
_GL_FLOAT = 0x1406
_GL_COLOR_BUFFER_BIT = 0x00004000
_GL_TRIANGLE_STRIP = 0x0005
_GL_RGBA = 0x1908
_GL_UNSIGNED_BYTE = 0x1401
_GL_TEXTURE0 = 0x84C0


_UNIFORM_NAMES = (
    "iResolution",
    "iTime",
    "uEnergy",
    "uPlaying",
    "uImmersive",
    "uCoverRect",
    "uAccent",
    "uUseTheme",
)


def _uniform_location(program: QOpenGLShaderProgram, name: str) -> int:
    for candidate in (name, name.encode("ascii")):
        try:
            loc = int(program.uniformLocation(candidate))
            if loc >= 0:
                return loc
        except Exception:
            continue
    return -1


def _resolve_shader_uniforms(program: QOpenGLShaderProgram, preset: str) -> Dict[str, int]:
    uniforms: Dict[str, int] = {}
    for uname in _UNIFORM_NAMES:
        loc = _uniform_location(program, uname)
        uniforms[uname] = loc
        if loc < 0:
            logger.warning("IV shader preset %s: uniform %r not found", preset, uname)
    if preset in ICHANNEL0_SAMPLE_PRESET_IDS:
        loc = _uniform_location(program, "iChannel0")
        uniforms["iChannel0"] = loc
        if loc < 0:
            logger.warning("IV shader preset %s: uniform iChannel0 not found", preset)
    return uniforms


def _refresh_shader_uniforms(program: QOpenGLShaderProgram, uniforms: Dict[str, int]) -> None:
    for uname in _UNIFORM_NAMES:
        if uniforms.get(uname, -1) < 0:
            loc = _uniform_location(program, uname)
            if loc >= 0:
                uniforms[uname] = loc


def _gl_uniform1f(context, location: int, value: float) -> bool:
    if location < 0:
        return False
    try:
        from PySide6.QtGui import QOpenGLExtraFunctions

        extra = QOpenGLExtraFunctions(context)
        extra.initializeOpenGLFunctions()
        if hasattr(extra, "glUniform1f"):
            extra.glUniform1f(int(location), float(value))
            return True
    except Exception:
        pass
    return False


def _gl_uniform2f(context, location: int, x: float, y: float) -> bool:
    if location < 0:
        return False
    try:
        from PySide6.QtGui import QOpenGLExtraFunctions

        extra = QOpenGLExtraFunctions(context)
        extra.initializeOpenGLFunctions()
        if hasattr(extra, "glUniform2f"):
            extra.glUniform2f(int(location), float(x), float(y))
            return True
    except Exception:
        pass
    return False


def _gl_uniform3f(context, location: int, x: float, y: float, z: float) -> bool:
    if location < 0:
        return False
    try:
        from PySide6.QtGui import QOpenGLExtraFunctions

        extra = QOpenGLExtraFunctions(context)
        extra.initializeOpenGLFunctions()
        if hasattr(extra, "glUniform3f"):
            extra.glUniform3f(int(location), float(x), float(y), float(z))
            return True
    except Exception:
        pass
    return False


def _gl_uniform4f(context, location: int, x: float, y: float, z: float, w: float) -> bool:
    if location < 0:
        return False
    try:
        from PySide6.QtGui import QOpenGLExtraFunctions

        extra = QOpenGLExtraFunctions(context)
        extra.initializeOpenGLFunctions()
        if hasattr(extra, "glUniform4f"):
            extra.glUniform4f(int(location), float(x), float(y), float(z), float(w))
            return True
    except Exception:
        pass
    return False


def _apply_shader_uniforms(
    program: QOpenGLShaderProgram,
    uniforms: Dict[str, int],
    *,
    context,
    width: int,
    height: int,
    time: float,
    energy: float,
    playing: float,
    immersive: float,
    cover_rect: Tuple[float, float, float, float],
    accent: Tuple[float, float, float] = (0.29, 0.56, 0.89),
    use_theme: float = 0.0,
) -> None:
    loc = uniforms.get("iResolution", -1)
    if loc >= 0:
        if not _gl_uniform2f(context, loc, float(width), float(height)):
            program.setUniformValue(loc, float(width), float(height))
    loc = uniforms.get("iTime", -1)
    if loc >= 0:
        if not _gl_uniform1f(context, loc, float(time)):
            program.setUniformValue(loc, float(time))
    loc = uniforms.get("uEnergy", -1)
    if loc >= 0:
        if not _gl_uniform1f(context, loc, float(energy)):
            program.setUniformValue(loc, float(energy))
    loc = uniforms.get("uPlaying", -1)
    if loc >= 0:
        if not _gl_uniform1f(context, loc, float(playing)):
            program.setUniformValue(loc, float(playing))
    loc = uniforms.get("uImmersive", -1)
    if loc >= 0:
        if not _gl_uniform1f(context, loc, float(immersive)):
            program.setUniformValue(loc, float(immersive))
    loc = uniforms.get("uCoverRect", -1)
    if loc >= 0:
        cr = cover_rect
        if not _gl_uniform4f(context, loc, float(cr[0]), float(cr[1]), float(cr[2]), float(cr[3])):
            program.setUniformValue(loc, float(cr[0]), float(cr[1]), float(cr[2]), float(cr[3]))
    loc = uniforms.get("uAccent", -1)
    if loc >= 0:
        ax, ay, az = float(accent[0]), float(accent[1]), float(accent[2])
        if not _gl_uniform3f(context, loc, ax, ay, az):
            try:
                from PySide6.QtGui import QVector3D

                program.setUniformValue(loc, QVector3D(ax, ay, az))
            except Exception:
                program.setUniformValue(loc, ax, ay, az)
    loc = uniforms.get("uUseTheme", -1)
    if loc >= 0:
        if not _gl_uniform1f(context, loc, float(use_theme)):
            program.setUniformValue(loc, float(use_theme))


def _hex_to_rgb01(hex_str: str, fallback: Tuple[float, float, float] = (0.29, 0.56, 0.89)) -> Tuple[float, float, float]:
    h = (hex_str or "").strip().lstrip("#")
    if len(h) >= 6:
        try:
            return (int(h[0:2], 16) / 255.0, int(h[2:4], 16) / 255.0, int(h[4:6], 16) / 255.0)
        except ValueError:
            pass
    return fallback


def resolve_shader_theme_accent(palette: Optional[dict]) -> Tuple[float, float, float]:
    """Theme accent as 0..1 RGB for shader tinting (same picker as viz glow)."""
    try:
        from modules.utils import palette_hued_accent_for_glow_hex

        return _hex_to_rgb01(palette_hued_accent_for_glow_hex(palette or {}))
    except Exception:
        return (0.29, 0.56, 0.89)


def _set_uniform_float(program: QOpenGLShaderProgram, name: str, value: float) -> None:
    loc = _uniform_location(program, name)
    if loc >= 0:
        program.setUniformValue(loc, float(value))


def _set_uniform_vec2(program: QOpenGLShaderProgram, name: str, x: float, y: float) -> None:
    loc = _uniform_location(program, name)
    if loc >= 0:
        program.setUniformValue(loc, float(x), float(y))


def _set_uniform_vec4(
    program: QOpenGLShaderProgram, name: str, x: float, y: float, z: float, w: float
) -> None:
    loc = _uniform_location(program, name)
    if loc >= 0:
        program.setUniformValue(loc, float(x), float(y), float(z), float(w))


_COMMON_HEADER = """
uniform vec2 iResolution;
uniform float iTime;
uniform float uEnergy;
uniform float uPlaying;
uniform float uImmersive;
uniform vec4 uCoverRect;
uniform vec3 uAccent;
uniform float uUseTheme;
uniform sampler2D iChannel0;

float hash21(vec2 p) {
    p = fract(p * vec2(123.34, 456.21));
    p += dot(p, p + 34.345);
    return fract(p.x * p.y);
}

float noise(vec2 p) {
    vec2 i = floor(p);
    vec2 f = fract(p);
    f = f * f * (3.0 - 2.0 * f);
    float a = hash21(i);
    float b = hash21(i + vec2(1.0, 0.0));
    float c = hash21(i + vec2(0.0, 1.0));
    float d = hash21(i + vec2(1.0, 1.0));
    return mix(mix(a, b, f.x), mix(c, d, f.x), f.y);
}

// Qt screen space: origin top-left, y increases downward.
vec2 screenPx() {
    return vec2(gl_FragCoord.x, iResolution.y - gl_FragCoord.y);
}

vec2 screenUv() {
    return screenPx() / iResolution.xy;
}

// Shadertoy fragCoord (origin bottom-left, y increases upward).
vec2 shadertoyFragCoord() {
    return vec2(screenPx().x, iResolution.y - screenPx().y);
}

vec2 shadertoyUv() {
    return shadertoyFragCoord() / iResolution.xy;
}

// Aspect-correct coords aligned with Qt screen space (after FBO Y-flip).
vec2 aspectUv() {
    return vec2((screenUv().x - 0.5) * (iResolution.x / iResolution.y), screenUv().y);
}

float coverMask(vec2 uv) {
    if (uImmersive < 0.5) {
        return 1.0;
    }
    vec2 c = uCoverRect.xy + uCoverRect.zw * 0.5;
    vec2 halfSize = uCoverRect.zw * 0.5;
    vec2 d = abs(uv - c) - halfSize;
    float inside = 1.0 - smoothstep(0.0, 0.05, length(max(d, 0.0)) + min(max(d.x, d.y), 0.0));
    // Immersive: show everywhere; soften over cover art instead of cutting a hole.
    return mix(1.0, 0.35, inside);
}

// 1 in letterbox/pillarbox, 0 over the cover art rect (normalized 0..1 UV).
float outsideCoverRect(vec2 uv) {
    vec2 lo = uCoverRect.xy;
    vec2 hi = uCoverRect.xy + uCoverRect.zw;
    vec2 d1 = uv - lo;
    vec2 d2 = hi - uv;
    float inside = step(0.0, d1.x) * step(0.0, d1.y) * step(0.0, d2.x) * step(0.0, d2.y);
    return 1.0 - inside;
}

// Remap effect luminance onto the theme accent (no-op when uUseTheme is off).
vec3 themeTint(vec3 col) {
    if (uUseTheme < 0.5) {
        return col;
    }
    float lum = max(max(col.r, col.g), col.b);
    // Keep punchy highlights so accent reads clearly on immersive greyscale.
    return clamp(uAccent * (0.15 + 0.95 * lum), 0.0, 1.0);
}

// Write straight-alpha RGBA; rgb is zero when fully transparent.
void outputEffect(vec3 col, float alpha, vec2 uv) {
    alpha = clamp(alpha * coverMask(uv), 0.0, 1.0);
    col = themeTint(clamp(col, 0.0, 1.0));
    if (alpha < 0.004) {
        fragColor = vec4(0.0);
        return;
    }
    fragColor = vec4(col, alpha);
}

// Overlay layer without immersive cover fade (full-res art stays underneath).
void outputLayer(vec3 col, float alpha) {
    alpha = clamp(alpha, 0.0, 1.0);
    col = themeTint(max(col, vec3(0.0)));
    if (alpha < 0.004) {
        fragColor = vec4(0.0);
        return;
    }
    // Allow >1 for multiply tint factors (may still clip in 8-bit FBO).
    fragColor = vec4(min(col, vec3(1.5)), alpha);
}

// Full-canvas post-process (samples iChannel0; opaque output covers native cover).
void outputPostProcess(vec3 col, vec2 uv) {
    col = clamp(col, 0.0, 1.0);
    fragColor = vec4(col, 1.0);
}

// Ghostty-style coords (origin bottom-left, y up).
vec2 gtAspectCoord(vec2 uv) {
    vec2 px = uv * iResolution.xy;
    px.y = iResolution.y - px.y;
    return (2.0 * px - iResolution.xy) / iResolution.x;
}

mat2 rot2(float a) {
    float s = sin(a), c = cos(a);
    return mat2(c, -s, s, c);
}

float fbm(vec2 p) {
    float v = 0.0;
    float a = 0.5;
    mat2 m = mat2(1.6, 1.2, -1.2, 1.6);
    for (int i = 0; i < 5; i++) {
        v += a * noise(p);
        p = m * p + vec2(1.7, 9.2);
        a *= 0.5;
    }
    return v;
}

float playAmt() {
    return mix(0.55, 1.0, uPlaying);
}

float energyAmt() {
    return 0.55 + uEnergy * 0.45;
}
"""

# Ghostty-style header: iChannel0 = cover canvas (like terminal screen).
_COMPOSITE_HEADER = """
uniform vec2 iResolution;
uniform float iTime;
uniform float uEnergy;
uniform float uPlaying;
uniform sampler2D iChannel0;

vec2 screenPx() {
    return vec2(gl_FragCoord.x, iResolution.y - gl_FragCoord.y);
}

vec2 screenUv() {
    return screenPx() / iResolution.xy;
}

float playAmt() {
    return mix(0.55, 1.0, uPlaying);
}

float energyAmt() {
    return 0.55 + uEnergy * 0.45;
}
"""


def preset_credit(preset: str) -> Optional[str]:
    """Short tooltip: one-line description, source on the second line."""
    entry = PRESET_TOOLTIPS.get(str(preset or "").strip().lower())
    if not entry:
        return None
    desc, source = entry
    return f"{desc}\n{source}"


def _load_shader_presets() -> Dict[str, str]:
    """Load ported Shadertoy fragment bodies from modules/shaders/."""
    presets: Dict[str, str] = {}
    for preset_id in (*OVERLAY_PRESETS.keys(), *IMMERSIVE_PRESETS.keys()):
        path = _SHADERS_DIR / f"{preset_id}.frag"
        if not path.is_file():
            logger.error("IV shader preset file missing: %s", path)
            continue
        body = path.read_text(encoding="utf-8").strip()
        presets[preset_id] = _COMMON_HEADER + "\n" + body + "\n"
    return presets


_PRESET_FRAGMENTS: Dict[str, str] = _load_shader_presets()


_PRESET_COMPILE_EPOCH = 71  # confetti brighter; theme tint list expanded

_SHADER_AVAIL_CACHE: Optional[bool] = None


def shader_availability_is_cached() -> bool:
    """True after the offscreen OpenGL probe has run at least once this session."""
    return _SHADER_AVAIL_CACHE is not None


def shader_probe_recommended(settings: Optional[dict]) -> bool:
    """True when a background GL probe is worth running (GPU shaders enabled or saved)."""
    if not settings:
        return False
    if bool(settings.get(SETTING_SHADER_ENABLED, False)):
        return True
    engine = str(settings.get(SETTING_ATMOSPHERE_ENGINE) or "").strip().lower()
    if engine in (ENGINE_SHADER_OVERLAY, ENGINE_SHADER_IMMERSIVE):
        mode = str(settings.get(SETTING_ATMOSPHERE_MODE) or "none").strip().lower()
        if mode not in ("", "none"):
            return True
    return False


def schedule_shader_availability_probe(
    delay_ms: int = 0,
    *,
    settings: Optional[dict] = None,
) -> None:
    """Queue the GL probe on the Qt main thread when it may be needed (no-op if cached or unnecessary)."""
    if shader_availability_is_cached():
        return
    if settings is not None and not shader_probe_recommended(settings):
        return

    def _run() -> None:
        try:
            shader_effects_available(probe=True)
        except Exception:
            pass

    if delay_ms > 0:
        QTimer.singleShot(delay_ms, _run)
    else:
        QTimer.singleShot(0, _run)


def warm_shader_availability_probe(
    delay_ms: int = 0,
    *,
    settings: Optional[dict] = None,
) -> None:
    """Pre-warm the GL probe so opening the IV effects menu does not block on first use."""
    schedule_shader_availability_probe(delay_ms, settings=settings)


def shader_effects_available(*, probe: bool = True) -> bool:
    """Return whether IV shader atmospheres can run (offscreen OpenGL, not QOpenGLWidget).

    ``openGLModuleType()`` is unreliable on Windows (often NullLibGL until a context exists),
    so when ``probe`` is True we try the same offscreen init path used for rendering.
    """
    global _SHADER_AVAIL_CACHE
    if _SHADER_AVAIL_CACHE is not None:
        return _SHADER_AVAIL_CACHE

    if not probe:
        # Optimistic until probed — IV open / menu will call again with probe=True.
        return True

    try:
        from PySide6.QtWidgets import QApplication

        if QApplication.instance() is None:
            return True

        backend = _ShaderRenderBackend.shared()
        ok = bool(backend.ensure_ready()) and not backend.init_error()
        _SHADER_AVAIL_CACHE = ok
        if ok:
            logger.info("IV shader effects available (offscreen OpenGL probe succeeded)")
        else:
            logger.warning(
                "IV shader effects unavailable: %s",
                backend.init_error() or "offscreen OpenGL probe failed",
            )
        return ok
    except Exception as exc:
        logger.exception("IV shader availability probe failed")
        _SHADER_AVAIL_CACHE = False
        return False


def reset_shader_availability_cache() -> None:
    """Clear cached probe result (e.g. after a failed init so the user can retry)."""
    global _SHADER_AVAIL_CACHE
    _SHADER_AVAIL_CACHE = None


def shader_availability_error() -> Optional[str]:
    """Human-readable reason when ``shader_effects_available()`` is False."""
    if shader_effects_available():
        return None
    if os.environ.get("QT_OPENGL", "").strip().lower() == "software":
        return "software graphics / safe mode is enabled"
    try:
        return _ShaderRenderBackend.shared().init_error() or "offscreen OpenGL probe failed"
    except Exception:
        return "offscreen OpenGL probe failed"


def resolve_atmosphere_from_settings(settings: Optional[dict]) -> Tuple[str, str]:
    """Return (engine, mode) from settings with legacy particle key fallback."""
    if not settings:
        return ENGINE_CLASSIC, "none"
    engine = str(settings.get(SETTING_ATMOSPHERE_ENGINE) or "").strip().lower()
    mode = str(settings.get(SETTING_ATMOSPHERE_MODE) or "none").strip().lower()
    if not engine:
        legacy = str(settings.get(LEGACY_PARTICLES_KEY, "none") or "none").strip().lower()
        return ENGINE_CLASSIC, legacy or "none"
    if engine == ENGINE_NONE or not mode:
        return ENGINE_NONE, "none"
    if engine == ENGINE_SHADER_OVERLAY and mode == "snow":
        mode = "spores"
    if mode in _REMOVED_SHADER_MODES and engine in (
        ENGINE_SHADER_OVERLAY,
        ENGINE_SHADER_IMMERSIVE,
    ):
        return ENGINE_NONE, "none"
    if engine in (ENGINE_SHADER_OVERLAY, ENGINE_SHADER_IMMERSIVE):
        if not bool(settings.get(SETTING_SHADER_ENABLED, False)):
            return ENGINE_CLASSIC, str(settings.get(LEGACY_PARTICLES_KEY, "none") or "none")
        if not shader_effects_available():
            return ENGINE_CLASSIC, str(settings.get(LEGACY_PARTICLES_KEY, "none") or "none")
        if engine == ENGINE_SHADER_OVERLAY and mode not in OVERLAY_PRESETS:
            return ENGINE_NONE, "none"
        if engine == ENGINE_SHADER_IMMERSIVE and mode not in IMMERSIVE_PRESETS:
            return ENGINE_NONE, "none"
    return engine, mode


def save_atmosphere_settings(settings: dict, engine: str, mode: str) -> None:
    engine = str(engine or ENGINE_NONE).strip().lower()
    mode = str(mode or "none").strip().lower()
    settings[SETTING_ATMOSPHERE_ENGINE] = engine
    settings[SETTING_ATMOSPHERE_MODE] = mode
    if engine == ENGINE_CLASSIC:
        settings[LEGACY_PARTICLES_KEY] = mode
    elif engine in (ENGINE_SHADER_OVERLAY, ENGINE_SHADER_IMMERSIVE):
        settings[LEGACY_PARTICLES_KEY] = "none"


def shader_cycle_enabled(settings: Optional[dict]) -> bool:
    if not settings:
        return False
    return bool(settings.get(SETTING_SHADER_CYCLE_ENABLED, False))


def shader_cycle_trigger(settings: Optional[dict]) -> str:
    raw = str((settings or {}).get(SETTING_SHADER_CYCLE_TRIGGER) or CYCLE_TRIGGER_TRACK).strip().lower()
    return raw if raw in CYCLE_TRIGGER_CHOICES else CYCLE_TRIGGER_TRACK


def shader_cycle_pool(settings: Optional[dict]) -> str:
    raw = str((settings or {}).get(SETTING_SHADER_CYCLE_POOL) or CYCLE_POOL_ALL).strip().lower()
    return raw if raw in CYCLE_POOL_CHOICES else CYCLE_POOL_ALL


def shader_cycle_order(settings: Optional[dict]) -> str:
    raw = str((settings or {}).get(SETTING_SHADER_CYCLE_ORDER) or CYCLE_ORDER_SEQUENTIAL).strip().lower()
    return raw if raw in CYCLE_ORDER_CHOICES else CYCLE_ORDER_SEQUENTIAL


def shader_cycle_interval_sec(settings: Optional[dict]) -> int:
    try:
        val = int((settings or {}).get(SETTING_SHADER_CYCLE_INTERVAL_SEC, SHADER_CYCLE_INTERVAL_DEFAULT_SEC))
    except (TypeError, ValueError):
        val = SHADER_CYCLE_INTERVAL_DEFAULT_SEC
    return max(SHADER_CYCLE_INTERVAL_MIN_SEC, min(SHADER_CYCLE_INTERVAL_MAX_SEC, val))


def iter_cycle_presets(pool: str = CYCLE_POOL_ALL) -> List[Tuple[str, str]]:
    """Ordered (engine, mode) pairs for shader cycling."""
    pool = str(pool or CYCLE_POOL_ALL).strip().lower()
    out: List[Tuple[str, str]] = []
    if pool in (CYCLE_POOL_ALL, CYCLE_POOL_OVERLAY):
        for pid in SHADER_MENU_OVERLAY_ORDER:
            if pid in OVERLAY_PRESETS:
                out.append((ENGINE_SHADER_OVERLAY, pid))
    if pool in (CYCLE_POOL_ALL, CYCLE_POOL_IMMERSIVE):
        for pid in SHADER_MENU_IMMERSIVE_ORDER:
            if pid in IMMERSIVE_PRESETS:
                out.append((ENGINE_SHADER_IMMERSIVE, pid))
    return out


def _cycle_pool_bag_key(pool: str, presets: List[Tuple[str, str]]) -> str:
    return f"{pool}|{'|'.join(f'{e}:{m}' for e, m in presets)}"


def _pick_next_random_cycle_preset(
    presets: List[Tuple[str, str]],
    current: Tuple[str, str],
    *,
    pool: str,
) -> Tuple[str, str]:
    """Shuffle-bag pick: exhaust a shuffled pool before reshuffling; avoid immediate repeats."""
    global _cycle_shuffle_bag, _cycle_shuffle_bag_key
    key = _cycle_pool_bag_key(pool, presets)
    if key != _cycle_shuffle_bag_key:
        _cycle_shuffle_bag = []
        _cycle_shuffle_bag_key = key

    def _refill() -> None:
        global _cycle_shuffle_bag
        bag = list(presets)
        random.shuffle(bag)
        if len(bag) > 1 and bag[0] == current:
            for i in range(1, len(bag)):
                if bag[i] != current:
                    bag[0], bag[i] = bag[i], bag[0]
                    break
        _cycle_shuffle_bag = bag

    if not _cycle_shuffle_bag:
        _refill()

    for i, cand in enumerate(_cycle_shuffle_bag):
        if cand != current:
            return _cycle_shuffle_bag.pop(i)

    # Only current left in bag (or single-preset pool) — reshuffle.
    _refill()
    for i, cand in enumerate(_cycle_shuffle_bag):
        if cand != current:
            return _cycle_shuffle_bag.pop(i)
    return _cycle_shuffle_bag.pop(0) if _cycle_shuffle_bag else presets[0]


def pick_next_cycle_preset(
    current_engine: str,
    current_mode: str,
    *,
    pool: str = CYCLE_POOL_ALL,
    order: str = CYCLE_ORDER_SEQUENTIAL,
) -> Optional[Tuple[str, str]]:
    """Next preset in pool, different from current when possible."""
    presets = iter_cycle_presets(pool)
    if not presets:
        return None
    cur = (str(current_engine or "").strip().lower(), str(current_mode or "").strip().lower())
    order = str(order or CYCLE_ORDER_SEQUENTIAL).strip().lower()
    if order == CYCLE_ORDER_RANDOM:
        return _pick_next_random_cycle_preset(presets, cur, pool=str(pool or CYCLE_POOL_ALL))
    if cur in presets:
        idx = presets.index(cur)
        return presets[(idx + 1) % len(presets)]
    return presets[0]


def save_shader_cycle_manual(settings: dict, engine: str, mode: str) -> None:
    """Remember last intentional pick for restore when cycling is turned off."""
    engine = str(engine or ENGINE_NONE).strip().lower()
    mode = str(mode or "none").strip().lower()
    if engine in (ENGINE_SHADER_OVERLAY, ENGINE_SHADER_IMMERSIVE) and mode not in ("", "none"):
        settings[SETTING_SHADER_CYCLE_MANUAL_ENGINE] = engine
        settings[SETTING_SHADER_CYCLE_MANUAL_MODE] = mode


def resolve_shader_cycle_manual(settings: Optional[dict]) -> Tuple[str, str]:
    if not settings:
        return ENGINE_NONE, "none"
    engine = str(settings.get(SETTING_SHADER_CYCLE_MANUAL_ENGINE) or ENGINE_NONE).strip().lower()
    mode = str(settings.get(SETTING_SHADER_CYCLE_MANUAL_MODE) or "none").strip().lower()
    if engine == ENGINE_SHADER_OVERLAY and mode in OVERLAY_PRESETS:
        return engine, mode
    if engine == ENGINE_SHADER_IMMERSIVE and mode in IMMERSIVE_PRESETS:
        return engine, mode
    return ENGINE_NONE, "none"


def preset_ids_for_engine(engine: str) -> Dict[str, str]:
    if engine == ENGINE_SHADER_OVERLAY:
        return {pid: OVERLAY_PRESETS[pid] for pid in SHADER_MENU_OVERLAY_ORDER}
    if engine == ENGINE_SHADER_IMMERSIVE:
        return {pid: IMMERSIVE_PRESETS[pid] for pid in SHADER_MENU_IMMERSIVE_ORDER}
    return {}


def shader_render_max_edge(settings: Optional[dict] = None) -> int:
    """Longest-edge pixel cap for fullscreen shader rendering (0 = uncapped)."""
    if not settings:
        return SHADER_RENDER_MAX_EDGE_DEFAULT
    try:
        val = int(settings.get(SETTING_SHADER_RENDER_MAX_EDGE, SHADER_RENDER_MAX_EDGE_DEFAULT))
    except (TypeError, ValueError):
        val = SHADER_RENDER_MAX_EDGE_DEFAULT
    return max(SHADER_RENDER_MAX_EDGE_MIN, min(SHADER_RENDER_MAX_EDGE_MAX, val))


def shader_render_native(settings: Optional[dict] = None) -> bool:
    """When True, fullscreen shaders render at native display resolution."""
    if not settings:
        return SHADER_RENDER_NATIVE_DEFAULT
    raw = settings.get(SETTING_SHADER_RENDER_NATIVE, SHADER_RENDER_NATIVE_DEFAULT)
    if isinstance(raw, str):
        return raw.strip().lower() in ("1", "true", "yes", "on")
    return bool(raw)


def shader_render_max_edge_windowed(settings: Optional[dict] = None) -> int:
    """Longest-edge pixel cap for windowed (non-fullscreen) shader rendering (0 = uncapped)."""
    if not settings:
        return SHADER_RENDER_MAX_EDGE_WINDOWED_DEFAULT
    try:
        val = int(
            settings.get(
                SETTING_SHADER_RENDER_MAX_EDGE_WINDOWED,
                SHADER_RENDER_MAX_EDGE_WINDOWED_DEFAULT,
            )
        )
    except (TypeError, ValueError):
        val = SHADER_RENDER_MAX_EDGE_WINDOWED_DEFAULT
    return max(SHADER_RENDER_MAX_EDGE_MIN, min(SHADER_RENDER_MAX_EDGE_MAX, val))


def shader_render_native_windowed(settings: Optional[dict] = None) -> bool:
    """When True, windowed shaders render at native widget resolution (no cap)."""
    if not settings:
        return SHADER_RENDER_NATIVE_WINDOWED_DEFAULT
    raw = settings.get(
        SETTING_SHADER_RENDER_NATIVE_WINDOWED, SHADER_RENDER_NATIVE_WINDOWED_DEFAULT
    )
    if isinstance(raw, str):
        return raw.strip().lower() in ("1", "true", "yes", "on")
    return bool(raw)


def max_edge_to_slider(max_edge: int) -> int:
    edge = max(SHADER_RENDER_MAX_EDGE_MIN, min(SHADER_RENDER_MAX_EDGE_MAX, int(max_edge)))
    span = SHADER_RENDER_MAX_EDGE_MAX - SHADER_RENDER_MAX_EDGE_MIN
    if span <= 0:
        return 50
    return int(round((edge - SHADER_RENDER_MAX_EDGE_MIN) / span * 100))


def slider_to_max_edge(slider_val: int) -> int:
    val = max(0, min(100, int(slider_val)))
    span = SHADER_RENDER_MAX_EDGE_MAX - SHADER_RENDER_MAX_EDGE_MIN
    raw = SHADER_RENDER_MAX_EDGE_MIN + (val / 100.0) * span
    stepped = int(round(raw / SHADER_RENDER_EDGE_STEP) * SHADER_RENDER_EDGE_STEP)
    return max(SHADER_RENDER_MAX_EDGE_MIN, min(SHADER_RENDER_MAX_EDGE_MAX, stepped))


def shader_render_size(
    display_w: int,
    display_h: int,
    *,
    fullscreen: bool,
    settings: Optional[dict] = None,
) -> Tuple[int, int]:
    """Return (render_w, render_h) — may be smaller than display in fullscreen or windowed."""
    w, h = max(1, int(display_w)), max(1, int(display_h))
    if fullscreen:
        if shader_render_native(settings):
            return w, h
        max_edge = shader_render_max_edge(settings)
    else:
        if shader_render_native_windowed(settings):
            return w, h
        max_edge = shader_render_max_edge_windowed(settings)
    if max_edge <= 0:
        return w, h
    longest = max(w, h)
    if longest <= max_edge:
        return w, h
    scale = max_edge / float(longest)
    return max(1, int(round(w * scale))), max(1, int(round(h * scale)))


class _ShaderRenderBackend:
    """Shared offscreen GL context — avoids QOpenGLWidget inside the WebEngine UI tree."""

    _shared: Optional["_ShaderRenderBackend"] = None

    @classmethod
    def shared(cls) -> "_ShaderRenderBackend":
        if cls._shared is None:
            cls._shared = cls()
        return cls._shared

    def __init__(self):
        self._surface = None
        self._context = None
        self._fbo = None
        self._fbo_size = (0, 0)
        self._programs: Dict[str, Tuple[QOpenGLShaderProgram, Dict[str, int]]] = {}
        self._vao: Optional[QOpenGLVertexArrayObject] = None
        self._vbo: Optional[QOpenGLBuffer] = None
        self._gl = None
        self._gl_ready = False
        self._init_error: Optional[str] = None
        self._uniforms_logged: set = set()
        self._ichannel_tex: Optional[QOpenGLTexture] = None
        self._ichannel_tex_size: Tuple[int, int] = (0, 0)

    def init_error(self) -> Optional[str]:
        return self._init_error

    def ensure_ready(self) -> bool:
        if self._gl_ready:
            return True
        if self._init_error:
            return False
        try:
            from PySide6.QtGui import QOpenGLContext, QOffscreenSurface

            fmt = QSurfaceFormat()
            fmt.setAlphaBufferSize(8)
            fmt.setSamples(0)
            fmt.setRenderableType(QSurfaceFormat.RenderableType.OpenGL)
            fmt.setSwapBehavior(QSurfaceFormat.SwapBehavior.DoubleBuffer)
            fmt.setVersion(3, 3)
            fmt.setProfile(QSurfaceFormat.OpenGLContextProfile.CoreProfile)

            self._surface = QOffscreenSurface()
            self._surface.setFormat(fmt)
            self._surface.create()
            if not self._surface.isValid():
                raise RuntimeError("QOffscreenSurface is invalid")

            self._context = QOpenGLContext()
            self._context.setFormat(fmt)
            if not self._context.create():
                raise RuntimeError("QOpenGLContext.create() failed")
            if not self._context.makeCurrent(self._surface):
                raise RuntimeError("QOpenGLContext.makeCurrent() failed")

            self._gl = QOpenGLFunctions(self._context)
            self._gl.initializeOpenGLFunctions()
            self._gl.glEnable(_GL_BLEND)
            self._gl.glBlendFunc(_GL_SRC_ALPHA, _GL_ONE_MINUS_SRC_ALPHA)

            self._vao = QOpenGLVertexArrayObject()
            self._vbo = QOpenGLBuffer(QOpenGLBuffer.Type.VertexBuffer)
            self._vao.create()
            self._vbo.create()
            self._vao.bind()
            self._vbo.bind()
            self._vbo.allocate(_VERTICES.tobytes(), _VERTICES.nbytes)

            program = QOpenGLShaderProgram()
            if not program.addShaderFromSourceCode(QOpenGLShader.ShaderTypeBit.Vertex, _VERTEX_SRC):
                raise RuntimeError(program.log())
            program.bind()
            program.enableAttributeArray(0)
            program.setAttributeBuffer(0, _GL_FLOAT, 0, 2, 2 * 4)
            self._vao.release()
            program.release()

            self._context.doneCurrent()
            self._gl_ready = True
            logger.info("IV shader offscreen backend ready (OpenGL %s.%s)", fmt.majorVersion(), fmt.minorVersion())
        except Exception as exc:
            self._init_error = str(exc)
            self._gl_ready = False
            logger.exception("IV shader offscreen backend init failed")
            try:
                if self._context is not None:
                    self._context.doneCurrent()
            except Exception:
                pass
            return False
        return True

    def _ensure_program(self, preset: str) -> Optional[Tuple[QOpenGLShaderProgram, Dict[str, int]]]:
        if getattr(self, "_compile_epoch", None) != _PRESET_COMPILE_EPOCH:
            self._programs.clear()
            self._uniforms_logged.clear()
            self._compile_epoch = _PRESET_COMPILE_EPOCH
        if preset in self._programs:
            return self._programs[preset]
        # Read from disk on compile so .frag edits apply after epoch bump / reselect.
        path = _SHADERS_DIR / f"{preset}.frag"
        if path.is_file():
            frag_src = _COMMON_HEADER + "\n" + path.read_text(encoding="utf-8").strip() + "\n"
            _PRESET_FRAGMENTS[preset] = frag_src
        else:
            frag_src = _PRESET_FRAGMENTS.get(preset)
        if not frag_src:
            return None
        program = QOpenGLShaderProgram()
        if not program.addShaderFromSourceCode(QOpenGLShader.ShaderTypeBit.Vertex, _VERTEX_SRC):
            logger.error("IV shader vertex compile failed (%s): %s", preset, program.log())
            return None
        full_frag = "#version 330 core\nout vec4 fragColor;\n" + frag_src
        if not program.addShaderFromSourceCode(QOpenGLShader.ShaderTypeBit.Fragment, full_frag):
            log = program.log()
            logger.error("IV shader fragment compile failed (%s): %s", preset, log)
            logger.debug("IV shader fragment source head (%s): %s", preset, full_frag[:800])
            return None
        if not program.link():
            logger.error("IV shader link failed (%s): %s", preset, program.log())
            return None
        self._programs[preset] = (program, _resolve_shader_uniforms(program, preset))
        return self._programs[preset]

    def _upload_ichannel0(self, image: QImage) -> bool:
        if image.isNull():
            return False
        rgba = image.convertToFormat(QImage.Format.Format_RGBA8888)
        w, h = max(1, rgba.width()), max(1, rgba.height())
        try:
            if self._ichannel_tex is None:
                self._ichannel_tex = QOpenGLTexture(QOpenGLTexture.Target.Target2D)
                self._ichannel_tex.setMinMagFilters(
                    QOpenGLTexture.Filter.Linear, QOpenGLTexture.Filter.Linear
                )
                self._ichannel_tex.setWrapMode(QOpenGLTexture.WrapMode.ClampToEdge)
            if self._ichannel_tex_size != (w, h):
                if self._ichannel_tex.isCreated():
                    self._ichannel_tex.destroy()
                self._ichannel_tex.setSize(w, h)
                self._ichannel_tex.setFormat(QOpenGLTexture.TextureFormat.RGBA8_UNorm)
                self._ichannel_tex.allocateStorage()
                self._ichannel_tex_size = (w, h)
            self._ichannel_tex.setData(
                0,
                QOpenGLTexture.PixelFormat.RGBA,
                QOpenGLTexture.PixelType.UInt8,
                rgba.constBits(),
            )
            return True
        except Exception:
            try:
                self._ichannel_tex.setData(rgba)
                self._ichannel_tex_size = (w, h)
                return True
            except Exception:
                logger.exception("IV shader iChannel0 upload failed")
                return False

    def _bind_ichannel0(self, program: QOpenGLShaderProgram, uniforms: Dict[str, int]) -> None:
        loc = uniforms.get("iChannel0", -1)
        if loc < 0 or self._ichannel_tex is None:
            return
        self._gl.glActiveTexture(_GL_TEXTURE0)
        self._ichannel_tex.bind(0)
        program.setUniformValue(loc, 0)

    def _read_fbo_image(self, width: int, height: int) -> QImage:
        """Read FBO pixels with correct RGBA channel order (avoids toImage() tint bugs on Windows).

        PERF: this runs on the GUI thread for every shader frame (up to 50/s), so it is kept to the
        minimum number of full-image copies. The previous version made ~4 copies per frame
        (``flipud().copy()`` + ``tobytes()`` + ``QImage.copy()`` + ``convertToFormat(ARGB32)``); each
        copy of the ~929x929 canvas is several ms of memcpy/convert, which is exactly the main-thread
        budget that left no headroom for a drag-reorder. Now: one numpy flip + one ``QImage.copy()``
        to own the buffer, returned as RGBA8888 (straight alpha). ``QPainter.drawImage`` paints
        RGBA8888 with identical results, so the extra ARGB32 conversion was pure overhead.
        """
        w, h = max(1, int(width)), max(1, int(height))
        buf = np.empty((h, w, 4), dtype=np.uint8)
        self._gl.glReadPixels(0, 0, w, h, _GL_RGBA, _GL_UNSIGNED_BYTE, buf)
        buf = np.ascontiguousarray(buf[::-1])  # OpenGL origin bottom-left -> Qt top-left
        # QImage wraps `buf` without copying; .copy() makes a QImage-owned buffer so `buf` can be
        # garbage-collected safely after we return.
        image = QImage(buf.data, w, h, w * 4, QImage.Format.Format_RGBA8888)
        return image.copy()

    def _ensure_fbo(self, width: int, height: int) -> bool:
        w, h = max(1, int(width)), max(1, int(height))
        if self._fbo is not None and self._fbo_size == (w, h):
            return True
        try:
            fbo_fmt = QOpenGLFramebufferObjectFormat()
            fbo_fmt.setAttachment(QOpenGLFramebufferObject.Attachment.CombinedDepthStencil)
            self._fbo = QOpenGLFramebufferObject(w, h, fbo_fmt)
            self._fbo_size = (w, h)
            return self._fbo.isValid()
        except Exception as exc:
            self._init_error = str(exc)
            logger.exception("IV shader FBO create failed (%dx%d)", w, h)
            return False

    def render(
        self,
        preset: str,
        width: int,
        height: int,
        *,
        time: float,
        energy: float,
        playing: float,
        immersive: float,
        cover_rect: Tuple[float, float, float, float],
        backing_image: Optional[QImage] = None,
        texture_width: Optional[int] = None,
        texture_height: Optional[int] = None,
        accent: Tuple[float, float, float] = (0.29, 0.56, 0.89),
        use_theme: float = 0.0,
    ) -> QImage:
        if not self.ensure_ready():
            return QImage()
        w, h = max(1, int(width)), max(1, int(height))
        tw = max(w, max(1, int(texture_width or w)))
        th = max(h, max(1, int(texture_height or h)))
        try:
            if not self._context.makeCurrent(self._surface):
                return QImage()
            if not self._ensure_fbo(w, h):
                self._context.doneCurrent()
                return QImage()

            prog_entry = self._ensure_program(preset)
            if prog_entry is None:
                self._context.doneCurrent()
                return QImage()
            program, uniforms = prog_entry

            self._fbo.bind()
            self._gl.glViewport(0, 0, w, h)
            self._gl.glDisable(_GL_BLEND)
            self._gl.glClearColor(0.0, 0.0, 0.0, 0.0)
            self._gl.glClear(_GL_COLOR_BUFFER_BIT)

            program.bind()
            _refresh_shader_uniforms(program, uniforms)
            if preset not in self._uniforms_logged:
                missing = [n for n in _UNIFORM_NAMES if uniforms.get(n, -1) < 0]
                if missing:
                    logger.warning("IV shader preset %s missing uniforms: %s", preset, missing)
                else:
                    logger.debug(
                        "IV shader preset %s uniforms: iTime=%s iResolution=%s",
                        preset,
                        uniforms.get("iTime"),
                        uniforms.get("iResolution"),
                    )
                self._uniforms_logged.add(preset)
            _apply_shader_uniforms(
                program,
                uniforms,
                context=self._context,
                width=w,
                height=h,
                time=time,
                energy=energy,
                playing=playing,
                immersive=immersive,
                cover_rect=cover_rect,
                accent=accent,
                use_theme=use_theme,
            )
            if preset in ICHANNEL0_SAMPLE_PRESET_IDS:
                src = backing_image
                if src is None or src.isNull():
                    src = QImage(tw, th, QImage.Format.Format_RGBA8888)
                    src.fill(0)
                elif src.width() != tw or src.height() != th:
                    src = src.scaled(
                        tw,
                        th,
                        Qt.AspectRatioMode.IgnoreAspectRatio,
                        Qt.TransformationMode.SmoothTransformation,
                    )
                if self._upload_ichannel0(src):
                    _refresh_shader_uniforms(program, uniforms)
                    self._bind_ichannel0(program, uniforms)
            self._vao.bind()
            program.enableAttributeArray(0)
            self._gl.glDrawArrays(_GL_TRIANGLE_STRIP, 0, 4)
            program.disableAttributeArray(0)
            self._vao.release()
            program.release()
            self._gl.glFlush()
            image = self._read_fbo_image(w, h)
            self._fbo.release()
            self._gl.glEnable(_GL_BLEND)
            self._context.doneCurrent()
            return image
        except Exception:
            logger.exception("IV shader render failed (%s)", preset)
            try:
                self._context.doneCurrent()
            except Exception:
                pass
            return QImage()


class IVShaderEffectWidget(QWidget):
    """Transparent QWidget that paints offscreen-shader frames (WebEngine-safe)."""

    init_failed = Signal(str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        self.setAttribute(Qt.WidgetAttribute.WA_NoSystemBackground, True)
        self.setAutoFillBackground(False)
        self._backend = _ShaderRenderBackend.shared()
        self._engine = ENGINE_NONE
        self._preset = "none"
        self._time = 0.0
        self._energy = 0.55
        self._playing = 1.0
        self._cover_rect = (0.0, 0.0, 1.0, 1.0)
        self._frame: Optional[QImage] = None
        self._backing_provider: Optional[Callable[[], Optional[QImage]]] = None
        self._settings_provider: Optional[Callable[[], Optional[dict]]] = None
        self._palette_provider: Optional[Callable[[], Optional[dict]]] = None
        self._fullscreen_getter: Optional[Callable[[], bool]] = None
        self._init_error: Optional[str] = None
        self._failed_signal_sent = False
        self._render_paused = False

    def set_render_paused(self, paused: bool) -> None:
        """Skip GL renders (keep last frame stretched) — used during grip resize."""
        was = bool(self._render_paused)
        self._render_paused = bool(paused)
        if was and not self._render_paused and self.is_effect_active():
            QTimer.singleShot(0, self._render_frame)

    def ensure_animating(self) -> None:
        """Compatibility hook — animation is driven by the IV viz timer."""
        return

    def is_effect_active(self) -> bool:
        return (
            self._engine in (ENGINE_SHADER_OVERLAY, ENGINE_SHADER_IMMERSIVE)
            and self._preset in _PRESET_FRAGMENTS
            and self._preset != "none"
            and not self._init_error
        )

    def engine(self) -> str:
        return self._engine

    def preset(self) -> str:
        return self._preset

    def init_error(self) -> Optional[str]:
        return self._init_error or self._backend.init_error()

    def set_cover_rect_normalized(self, x: float, y: float, w: float, h: float) -> None:
        self._cover_rect = (x, y, w, h)

    def set_backing_image_provider(
        self, provider: Optional[Callable[[], Optional[QImage]]]
    ) -> None:
        """Callable returning the cover canvas (Ghostty iChannel0)."""
        self._backing_provider = provider

    def set_settings_provider(
        self, provider: Optional[Callable[[], Optional[dict]]]
    ) -> None:
        """Optional callable returning app settings (shader render cap, etc.)."""
        self._settings_provider = provider

    def set_palette_provider(
        self, provider: Optional[Callable[[], Optional[dict]]]
    ) -> None:
        """Optional callable returning the active theme palette dict."""
        self._palette_provider = provider

    def set_fullscreen_getter(
        self, provider: Optional[Callable[[], bool]]
    ) -> None:
        """Optional callable returning logical IV fullscreen (subprocess Win32 sync)."""
        self._fullscreen_getter = provider

    def _settings(self) -> Optional[dict]:
        if self._settings_provider is None:
            return None
        try:
            return self._settings_provider()
        except Exception:
            return None

    def _is_fullscreen(self) -> bool:
        if self._fullscreen_getter is not None:
            try:
                return bool(self._fullscreen_getter())
            except Exception:
                pass
        try:
            win = self.window()
            if win is None:
                return False
            return bool(win.windowState() & Qt.WindowState.WindowFullScreen)
        except Exception:
            return False

    def _backing_image(self) -> Optional[QImage]:
        if self._backing_provider is None:
            return None
        try:
            return self._backing_provider()
        except Exception:
            return None

    def _palette(self) -> Optional[dict]:
        if self._palette_provider is None:
            return None
        try:
            return self._palette_provider()
        except Exception:
            return None

    def _theme_tint_uniforms(self) -> Tuple[Tuple[float, float, float], float]:
        settings = self._settings() or {}
        enabled = bool(settings.get(SETTING_SHADER_USE_THEME_COLORS, False))
        accent = resolve_shader_theme_accent(self._palette())
        use_theme = 1.0 if (enabled and self._preset in THEME_TINT_PRESET_IDS) else 0.0
        return accent, use_theme

    def set_playback_state(self, *, playing: bool, energy: float) -> None:
        """No-op — IV shaders use continuous iTime; only classic viz follows playback."""
        return

    def _emit_init_failed_once(self, msg: str) -> None:
        self._init_error = msg
        reset_shader_availability_cache()
        if self._failed_signal_sent:
            return
        self._failed_signal_sent = True
        try:
            self.init_failed.emit(msg)
        except Exception:
            pass

    def _render_frame(self) -> None:
        if self._render_paused:
            return
        if not self.is_effect_active():
            return
        display_w, display_h = max(1, self.width()), max(1, self.height())
        render_w, render_h = shader_render_size(
            display_w,
            display_h,
            fullscreen=self._is_fullscreen(),
            settings=self._settings(),
        )
        immersive = 1.0 if self._engine == ENGINE_SHADER_IMMERSIVE else 0.0
        backing = self._backing_image() if self._preset in ICHANNEL0_SAMPLE_PRESET_IDS else None
        accent, use_theme = self._theme_tint_uniforms()
        image = self._backend.render(
            self._preset,
            render_w,
            render_h,
            time=self._time,
            energy=self._energy,
            playing=self._playing,
            immersive=immersive,
            cover_rect=self._cover_rect,
            backing_image=backing,
            texture_width=display_w,
            texture_height=display_h,
            accent=accent,
            use_theme=use_theme,
        )
        err = self._backend.init_error()
        if err and (image is None or image.isNull()):
            self._emit_init_failed_once(err)
            return
        if image is None or image.isNull():
            self._emit_init_failed_once(f"Shader preset produced no output ({self._preset})")
            return
        self._frame = image
        self.update()

    def advance_time(self, dt: float) -> None:
        if self._render_paused or not self.is_effect_active():
            return
        self._time += max(0.0, float(dt))
        self._render_frame()

    def set_atmosphere(self, engine: str, preset: str) -> bool:
        engine = str(engine or ENGINE_NONE).strip().lower()
        preset = str(preset or "none").strip().lower()
        if engine not in (ENGINE_SHADER_OVERLAY, ENGINE_SHADER_IMMERSIVE):
            self._engine = ENGINE_NONE
            self._preset = "none"
            self._frame = None
            self.hide()
            self.update()
            return True
        if preset not in _PRESET_FRAGMENTS:
            return False
        if (
            self._engine == engine
            and self._preset == preset
            and self.is_effect_active()
        ):
            if not self.isVisible():
                self.show()
                self.update()
            return True
        self._engine = engine
        self._preset = preset
        self._time = 0.0
        self._init_error = None
        self._failed_signal_sent = False
        self._render_frame()
        if self.is_effect_active() and self._frame is not None and not self._frame.isNull():
            self.show()
            self.update()
            return True
        if self._init_error:
            return False
        return self.is_effect_active()

    def showEvent(self, event):
        super().showEvent(event)
        QTimer.singleShot(0, self._render_frame)

    def hideEvent(self, event):
        super().hideEvent(event)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if self._render_paused:
            # Keep last frame; Qt will stretch it via paintEvent(self.rect()).
            self.update()
            return
        if self.is_effect_active():
            QTimer.singleShot(0, self._render_frame)

    def paintEvent(self, event):
        if self._frame is None or self._frame.isNull():
            return
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)
        if self._preset in POSTPROCESS_PRESET_IDS:
            painter.setCompositionMode(QPainter.CompositionMode.CompositionMode_SourceOver)
        elif self._preset in SHADER_MULTIPLY_PAINT_PRESET_IDS:
            painter.setCompositionMode(QPainter.CompositionMode.CompositionMode_Multiply)
        elif self._preset in GT_ADDITIVE_PAINT_PRESET_IDS:
            painter.setCompositionMode(QPainter.CompositionMode.CompositionMode_Plus)
        else:
            painter.setCompositionMode(QPainter.CompositionMode.CompositionMode_SourceOver)
        painter.drawImage(self.rect(), self._frame)
        painter.end()


class _NullShaderEffectWidget:
    """Inert placeholder when GL is unavailable or widget creation failed."""

    def __init__(self, parent=None, *, init_error: Optional[str] = None):
        self._parent = parent
        self._engine = ENGINE_NONE
        self._preset = "none"
        self._init_error = init_error or "OpenGL unavailable"
        self._visible = False
        self._geom = None

    def is_effect_active(self) -> bool:
        return False

    def engine(self) -> str:
        return ENGINE_NONE

    def preset(self) -> str:
        return "none"

    def init_error(self) -> Optional[str]:
        return self._init_error

    def set_cover_rect_normalized(self, *args) -> None:
        pass

    def set_backing_image_provider(self, provider) -> None:
        pass

    def set_settings_provider(self, provider) -> None:
        pass

    def set_palette_provider(self, provider) -> None:
        pass

    def set_playback_state(self, **kwargs) -> None:
        pass

    def advance_time(self, dt: float) -> None:
        pass

    def set_render_paused(self, paused: bool) -> None:
        pass

    def set_atmosphere(self, engine: str, preset: str) -> bool:
        return False

    def hide(self) -> None:
        self._visible = False

    def show(self) -> None:
        self._visible = True

    def lower(self) -> None:
        pass

    def raise_(self) -> None:
        pass

    def setGeometry(self, rect) -> None:
        self._geom = rect

    def geometry(self):
        from PySide6.QtCore import QRect

        if self._geom is not None:
            return self._geom
        return QRect()

    def parent(self):
        return self._parent

    def update(self) -> None:
        pass

    def rect(self):
        return self.geometry()

    def width(self) -> int:
        return self.geometry().width()

    def height(self) -> int:
        return self.geometry().height()

    def isVisible(self) -> bool:
        return self._visible


def create_shader_effect_widget(parent):
    if not shader_effects_available():
        return _NullShaderEffectWidget(parent)
    try:
        return IVShaderEffectWidget(parent)
    except Exception as exc:
        logger.exception("Failed to create IVShaderEffectWidget")
        return _NullShaderEffectWidget(parent, init_error=str(exc))


_IV_ACCORDION_CHEVRON_PX = 16


def _set_iv_accordion_chevron(label, expanded: bool, color_hex: str) -> None:
    """Match Settings > Themes accordion chevrons (small ei.chevron-* icons)."""
    from modules.icons import get_icon

    ch = color_hex or "#1a1a1a"
    label.setStyleSheet(
        f"QLabel {{ color: {ch}; background-color: transparent; border: none; font-weight: bold; }}"
    )
    icon = get_icon("ei.chevron-down" if expanded else "ei.chevron-right", color=ch)
    if icon:
        pm = icon.pixmap(_IV_ACCORDION_CHEVRON_PX, _IV_ACCORDION_CHEVRON_PX)
        if pm is not None and not pm.isNull():
            label.setPixmap(pm)
            label.setText("")
            label.setAlignment(Qt.AlignmentFlag.AlignCenter)
            label.setScaledContents(False)
            label.setMinimumSize(_IV_ACCORDION_CHEVRON_PX, _IV_ACCORDION_CHEVRON_PX)
            label.setMaximumSize(_IV_ACCORDION_CHEVRON_PX, _IV_ACCORDION_CHEVRON_PX)
            return
    label.setPixmap(QPixmap())
    label.setText("\u25bc" if expanded else "\u25b6")
    label.setMinimumSize(0, 0)
    label.setMaximumSize(16777215, 16777215)


def _muted_label_color(text_primary: str) -> str:
    c = str(text_primary or "#e0e0e0").strip().lstrip("#")
    if len(c) >= 6:
        r = int(c[0:2], 16)
        g = int(c[2:4], 16)
        b = int(c[4:6], 16)
        lum = (0.299 * r + 0.587 * g + 0.114 * b) / 255.0
        return "#6a6a6a" if lum > 0.5 else "#888888"
    return "#888888"


def _surface_bg(hex_color: str, lift: float) -> str:
    """Slightly lift or darken a hex background for nested panel surfaces."""
    c = str(hex_color or "#2b2b2b").strip().lstrip("#")
    if len(c) < 6:
        return str(hex_color or "#2b2b2b")
    r = int(c[0:2], 16)
    g = int(c[2:4], 16)
    b = int(c[4:6], 16)
    lum = (0.299 * r + 0.587 * g + 0.114 * b) / 255.0
    factor = 1.0 + lift if lum <= 0.5 else 1.0 - lift
    r = max(0, min(255, int(r * factor)))
    g = max(0, min(255, int(g * factor)))
    b = max(0, min(255, int(b * factor)))
    return f"#{r:02x}{g:02x}{b:02x}"


class IVAtmosphereAccordion:
    """Collapsible section header + mode list for the IV effects menu.

    Collapsed sections defer list-item population until first expand (Themes-style
    lazy build) so the Visual Effects popup can open without building both lists.
    """

    def __init__(
        self,
        title: str,
        *,
        section_id: str,
        parent,
        bg: str,
        text_primary: str,
        accent: str,
        chevron_color: str,
        bg_hover: str,
        on_select: Callable[[str, str], None],
        engine: str,
        items: List[Union[Tuple[str, str], Tuple[str, str, str]]],
        current_engine: str,
        current_mode: str,
        enabled: bool = True,
        collapsed: bool = False,
        body_widget=None,
        lazy_items: bool = True,
    ):
        from PySide6.QtWidgets import (
            QFrame,
            QHBoxLayout,
            QLabel,
            QListWidget,
            QListWidgetItem,
            QSizePolicy,
            QVBoxLayout,
            QWidget,
        )

        self.section_id = str(section_id)
        self.engine = engine
        self._on_select = on_select
        self._enabled = enabled
        self._accent = accent
        self._bg = bg
        self._chevron_color = chevron_color
        self._text_primary = text_primary
        self._text_muted = _muted_label_color(text_primary)
        self._bg_hover = bg_hover
        # Flat bg for accordion contents; headers keep a subtle lifted surface.
        self._panel_bg = bg
        self._header_bg = _surface_bg(bg, 0.13)
        self._expanded = not collapsed
        self._expand_callbacks: List[Callable[[bool], None]] = []
        self._body_widget = body_widget
        self._pending_items = list(items or [])
        self._current_engine = current_engine
        self._current_mode = current_mode
        self._items_built = False
        self.container = QWidget(parent)
        self.container.setObjectName("ivEffectsSectionPanel")
        self.container.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self.container.setSizePolicy(
            QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Maximum
        )
        layout = QVBoxLayout(self.container)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)

        self._header = QFrame(self.container)
        self._header.setObjectName("ivEffectsSectionHeader")
        header_layout = QHBoxLayout(self._header)
        header_layout.setContentsMargins(10, 8, 10, 8)
        header_layout.setSpacing(8)

        self._arrow = QLabel(self._header)
        self._arrow.setObjectName("ivEffectsSectionArrow")
        self._arrow.setCursor(Qt.CursorShape.PointingHandCursor)
        self._arrow.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self._arrow.setAutoFillBackground(False)
        _set_iv_accordion_chevron(self._arrow, self._expanded, chevron_color)

        self._title_label = QLabel(title, self._header)
        self._title_label.setObjectName("ivEffectsSectionLabel")
        self._title_label.setCursor(Qt.CursorShape.PointingHandCursor)
        self._title_label.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self._title_label.setAutoFillBackground(False)

        header_layout.addWidget(self._arrow)
        header_layout.addWidget(self._title_label)
        header_layout.addStretch()
        layout.addWidget(self._header)
        self._apply_panel_styles(enabled=enabled)

        def _toggle_expanded():
            if not self._enabled:
                return
            self.set_expanded(not self._expanded)

        def _on_header_click(event=None):
            if not self._enabled:
                return
            if event is None or event.button() == Qt.MouseButton.LeftButton:
                _toggle_expanded()

        self._header.mousePressEvent = _on_header_click
        self._arrow.mousePressEvent = _on_header_click
        self._title_label.mousePressEvent = _on_header_click

        if body_widget is not None:
            body_widget.setParent(self.container)
            body_widget.setSizePolicy(
                QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Maximum
            )
            layout.addWidget(body_widget)
            body_widget.setVisible(self._expanded)

        self.list_widget = QListWidget(self.container)
        self.list_widget.setEnabled(enabled)
        self.list_widget.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.list_widget.setSizePolicy(
            QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Maximum
        )
        list_font = QFont(self.list_widget.font())
        list_font.setPixelSize(11)
        self.list_widget.setFont(list_font)
        layout.addWidget(self.list_widget)

        self.list_widget.setVisible(self._expanded)

        def _on_item_clicked(item):
            if not self._enabled:
                return
            mode = item.data(Qt.ItemDataRole.UserRole)
            if mode is None:
                return
            item_engine = item.data(ITEM_ENGINE_ROLE)
            if item_engine is None:
                item_engine = engine
            self._on_select(str(item_engine), str(mode))

        self.list_widget.itemClicked.connect(_on_item_clicked)
        # Populate immediately when expanded (or when lazy_items is off).
        if self._expanded or not lazy_items:
            self.ensure_items_built()
        self.set_enabled(enabled)

    def _apply_panel_styles(self, *, enabled: bool) -> None:
        border_color = self._accent if enabled else self._text_muted
        label_color = self._text_primary if enabled else self._text_muted
        header_bg = self._header_bg if enabled else self._panel_bg
        if self._expanded and enabled:
            header_radius = (
                "border-top-left-radius: 5px;"
                "border-top-right-radius: 5px;"
                "border-bottom-left-radius: 0px;"
                "border-bottom-right-radius: 0px;"
            )
        else:
            header_radius = (
                "border-top-left-radius: 5px;"
                "border-top-right-radius: 5px;"
                "border-bottom-left-radius: 4px;"
                "border-bottom-right-radius: 4px;"
            )
        self.container.setStyleSheet(
            f"""
            QWidget#ivEffectsSectionPanel {{
                background-color: {self._panel_bg};
                border: 1px solid {border_color};
                border-radius: 6px;
                margin: 1px;
            }}
            """
        )
        self._header.setStyleSheet(
            f"""
            QFrame#ivEffectsSectionHeader {{
                background-color: {header_bg};
                border: none;
                {header_radius}
            }}
            QFrame#ivEffectsSectionHeader QLabel {{
                background-color: transparent;
                border: none;
            }}
            QLabel#ivEffectsSectionLabel {{
                color: {label_color};
                font-weight: bold;
                font-size: 11px;
            }}
            """
        )
        if self._body_widget is not None:
            self._body_widget.setStyleSheet(
                f"background-color: {self._panel_bg}; border: none;"
            )

        cursor = (
            Qt.CursorShape.PointingHandCursor
            if enabled
            else Qt.CursorShape.ArrowCursor
        )
        self._header.setCursor(cursor)
        self._arrow.setCursor(cursor)
        self._title_label.setCursor(cursor)

    @property
    def panel_bg(self) -> str:
        return self._panel_bg

    def add_expand_listener(self, callback: Callable[[bool], None]) -> None:
        self._expand_callbacks.append(callback)

    def is_expanded(self) -> bool:
        return self._expanded

    def ensure_items_built(self) -> None:
        """Populate the mode list on first need (expand or width measure)."""
        if self._items_built:
            return
        from PySide6.QtWidgets import QListWidgetItem

        engine = self.engine
        enabled = self._enabled
        current_engine = self._current_engine
        current_mode = self._current_mode
        for entry in self._pending_items:
            if len(entry) >= 3:
                mode, label, item_engine = entry[0], entry[1], entry[2]
            else:
                mode, label = entry[0], entry[1]
                item_engine = engine
            item = QListWidgetItem(label)
            item.setData(Qt.ItemDataRole.UserRole, mode)
            item.setData(ITEM_ENGINE_ROLE, item_engine)
            credit = preset_credit(str(mode))
            if credit:
                item.setToolTip(credit)
            if not enabled:
                item.setFlags(item.flags() & ~Qt.ItemFlag.ItemIsEnabled)
            self.list_widget.addItem(item)
            if current_engine == item_engine and current_mode == mode:
                self.list_widget.setCurrentItem(item)
        self._pending_items = []
        self._items_built = True

    def set_expanded(self, expanded: bool, *, notify: bool = True) -> None:
        if self._expanded == expanded:
            return
        if expanded:
            self.ensure_items_built()
        self._expanded = expanded
        _set_iv_accordion_chevron(self._arrow, expanded, self._chevron_color)
        if self._body_widget is not None:
            self._body_widget.setVisible(expanded)
        self.list_widget.setVisible(expanded)
        if expanded:
            self.list_widget.setMinimumHeight(0)
            self.list_widget.setMaximumHeight(16777215)
        else:
            self.list_widget.setMinimumHeight(0)
            self.list_widget.setMaximumHeight(0)
        self._apply_panel_styles(enabled=self._enabled)
        self.container.updateGeometry()
        if notify:
            for cb in self._expand_callbacks:
                cb(expanded)

    def set_enabled(self, enabled: bool) -> None:
        self._enabled = enabled
        if not enabled and self._expanded:
            self.set_expanded(False)
        self._header.setEnabled(True)
        self._apply_panel_styles(enabled=enabled)
        self.list_widget.setEnabled(enabled)
        if not self._items_built:
            return
        for row in range(self.list_widget.count()):
            item = self.list_widget.item(row)
            if item is None:
                continue
            if enabled:
                item.setFlags(item.flags() | Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsSelectable)
            else:
                item.setFlags(item.flags() & ~Qt.ItemFlag.ItemIsEnabled)


class IVAtmosphereAccordionGroup:
    """Exclusive accordion group with persisted open-section state."""

    def __init__(
        self,
        accordions: List[IVAtmosphereAccordion],
        settings: Optional[dict],
        *,
        save_settings: Optional[Callable[[], None]] = None,
    ):
        self.accordions = list(accordions)
        self.settings = settings
        self._save_settings = save_settings
        self._updating = False
        for acc in self.accordions:
            acc.add_expand_listener(lambda checked, a=acc: self._on_toggled(a, checked))

    def _on_toggled(self, source: IVAtmosphereAccordion, checked: bool) -> None:
        if self._updating:
            return
        if checked and not source._enabled:
            return
        self._updating = True
        try:
            if checked:
                for acc in self.accordions:
                    if acc is not source:
                        acc.set_expanded(False, notify=False)
                if self.settings is not None:
                    self.settings[SETTING_IV_EFFECTS_ACCORDION_OPEN] = source.section_id
            elif self.settings is not None:
                if self.settings.get(SETTING_IV_EFFECTS_ACCORDION_OPEN) == source.section_id:
                    self.settings[SETTING_IV_EFFECTS_ACCORDION_OPEN] = ""
            if self._save_settings:
                self._save_settings()
        finally:
            self._updating = False


def cover_rect_normalized_from_label(image_label) -> Tuple[float, float, float, float]:
    """Map ZoomableImageViewer cover rect to 0..1 UV space for immersive center-stage masking."""
    try:
        if image_label is None:
            return (0.0, 0.0, 1.0, 1.0)
        lw = max(1, int(image_label.width()))
        lh = max(1, int(image_label.height()))
        cover = None
        if callable(getattr(image_label, "get_cover_rect", None)):
            cover = image_label.get_cover_rect()
        if cover is None or cover.width() <= 0 or cover.height() <= 0:
            return (0.0, 0.0, 1.0, 1.0)
        return (
            cover.x() / float(lw),
            cover.y() / float(lh),
            cover.width() / float(lw),
            cover.height() / float(lh),
        )
    except Exception:
        return (0.0, 0.0, 1.0, 1.0)
