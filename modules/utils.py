"""Pure helpers: text/color normalization and sanitize_filename. No Qt."""

import logging
import os
import threading
import time
import html as html_module
import json
import re
import urllib.error
import urllib.request
from typing import List, Optional
from urllib.parse import urlparse, urljoin, urlunparse

logger = logging.getLogger(__name__)


def env_debug_enabled():
    """True only when DEBUG is explicitly 1/true/yes/on. DEBUG=0, unset, or other values => off."""
    v = (os.environ.get("DEBUG") or "").strip().lower()
    return v in ("1", "true", "yes", "on")


def env_light_debug_enabled():
    """True when LIGHT_DEBUG is explicitly enabled (for reduced-noise debug runs)."""
    v = (os.environ.get("LIGHT_DEBUG") or "").strip().lower()
    return v in ("1", "true", "yes", "on")


_ALBUM_NAV_PLACEHOLDER_LABELS = frozenset({
    "",
    "album",
    "albumlist",
    "tracklist",
    "track",
    "loading track…",
    "loading track...",
    "loading…",
    "loading...",
})


def album_nav_info_icon_eligible(target) -> bool:
    """True when the album nav row shows a loaded page (info icon even without About/Credits HTML)."""
    if getattr(target, "_album_track_buttons_loading", False):
        return False
    btn = getattr(target, "album_menu_btn", None)
    if btn is None:
        return False
    try:
        label = re.sub(r"\s+", " ", (btn.text() or "").strip())
    except RuntimeError:
        return False
    if not label:
        return False
    return label.lower() not in _ALBUM_NAV_PLACEHOLDER_LABELS


def sync_album_header_from_playback_result(target, result):
    """Update ``target._current_album_header`` from playback poller JS (album, artist, releaseDate)."""
    if not result or not isinstance(result, dict):
        return
    title = _normalize_album_display_text((result.get("album") or "").strip()) or None
    artist_raw = (result.get("artist") or "").strip()
    artist = re.sub(r"^by\s+", "", artist_raw, flags=re.I).strip() if artist_raw else ""
    artist = _normalize_album_display_text(artist) or (artist if artist else None)
    release = (result.get("releaseDate") or "").strip() or None
    target._current_album_header = {
        "title": title,
        "artist": artist,
        "release_date": release,
    }


def _normalize_album_display_text(text):
    """Normalize album/display text for UI: single line, strip Bandcamp pre-order label."""
    if not text or not isinstance(text, str):
        return (text or '').strip()
    s = re.sub(r'\s+', ' ', text.strip()).strip()
    # Strip Bandcamp pre-order label (appears in .tralbum-name on pre-order pages)
    s = re.sub(r'\s+PRE-?ORDER\s+', ' ', s, flags=re.I).strip()
    return s


def _sanitize_track_button_text(track_str):
    """Normalize track string for track list button: single line, strip time junk (e.g. pre-release pages show ':UU' or '/ 00:01')."""
    if not track_str or not isinstance(track_str, str):
        return None
    s = track_str.replace('\n', ' ').replace('\r', ' ').strip()
    # Bandcamp bcTruncate can append literal "..." to visible title text
    s = re.sub(r"\s*\.{3}\s*$", "", s).strip()
    s = re.sub(r"\s*…\s*$", "", s).strip()
    if not s:
        return None
    # Reject duration-like strings (must contain : or / as in timestamps), not numeric titles like "2517"
    time_only = re.match(r"^[\d:\s/\-\.]+$", s) and (":" in s or "/" in s)
    if time_only or '/ 00:' in s or s in (':UU', ':00', '0:00', '00:00', '00:01'):
        return None
    if len(s) <= 3 and ':' in s:
        return None
    return re.sub(r'\s+', ' ', s).strip() or None


def _hex_luminance(hex_str):
    """Relative luminance of #RRGGBB (0=dark, 1=light)."""
    if not hex_str or len(hex_str) < 6:
        return 0.0
    hex_str = hex_str.lstrip("#")[:6]
    try:
        r = int(hex_str[0:2], 16) / 255.0
        g = int(hex_str[2:4], 16) / 255.0
        b = int(hex_str[4:6], 16) / 255.0
    except ValueError:
        return 0.0
    r = r / 12.92 if r <= 0.03928 else ((r + 0.055) / 1.055) ** 2.4
    g = g / 12.92 if g <= 0.03928 else ((g + 0.055) / 1.055) ** 2.4
    b = b / 12.92 if b <= 0.03928 else ((b + 0.055) / 1.055) ** 2.4
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def rgba_css(hex_str, alpha):
    """``rgba(r, g, b, a)`` QSS color from #RRGGBB and alpha 0..1."""
    h = (hex_str or "").lstrip("#")[:6]
    try:
        r, g, b = int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16)
    except ValueError:
        r, g, b = 128, 128, 128
    return f"rgba({r}, {g}, {b}, {max(0, min(255, int(round(alpha * 255))))})"


def soft_button_states_qss(text_hex, accent_hex, radius=6):
    """Hover/pressed/checked QPushButton rules: soft translucent fills (house style).

    Hover fill must still paint when the button is focused, checked, or pressed — older
    accent-outline stacks wiped hover under those states. Transparent 1px border keeps
    geometry stable vs the old outline look; keyboard ring owns the 2px accent border.
    """
    hover = rgba_css(text_hex, 0.10)
    press = rgba_css(text_hex, 0.18)
    checked = rgba_css(accent_hex, 0.20)
    checked_hover = rgba_css(accent_hex, 0.30)
    checked_press = rgba_css(accent_hex, 0.36)
    b = f"border: 1px solid transparent; border-radius: {radius}px;"
    return f"""
            QPushButton:hover {{ background-color: {hover}; {b} }}
            QPushButton:focus:hover {{ background-color: {hover}; {b} }}
            QPushButton:hover:focus {{ background-color: {hover}; {b} }}
            QPushButton:hover:focus[keyboardFocus="true"] {{ background-color: {hover}; }}
            QPushButton:pressed {{ background-color: {press}; {b} }}
            QPushButton:pressed:hover {{ background-color: {press}; {b} }}
            QPushButton:checked {{ color: {accent_hex}; background-color: {checked}; {b} }}
            QPushButton:checked:hover {{ color: {accent_hex}; background-color: {checked_hover}; {b} }}
            QPushButton:checked:pressed {{ color: {accent_hex}; background-color: {checked_press}; {b} }}
            QPushButton:checked:focus {{ color: {accent_hex}; background-color: {checked}; {b} outline: none; }}
            QPushButton:checked:focus:hover {{ color: {accent_hex}; background-color: {checked_hover}; {b} outline: none; }}
            QPushButton:checked:hover:focus {{ color: {accent_hex}; background-color: {checked_hover}; {b} outline: none; }}
            QPushButton:checked:focus[keyboardFocus="true"] {{ color: {accent_hex}; background-color: {checked}; outline: none; }}
            QPushButton:checked:hover:focus[keyboardFocus="true"] {{ color: {accent_hex}; background-color: {checked_hover}; outline: none; }}
    """


def soft_checkable_tab_qss(text_hex, accent_hex, radius=6):
    """Stronger selected fill for Albums/Tracks-style tabs (readable without accent outline)."""
    idle_hover = rgba_css(text_hex, 0.10)
    checked = rgba_css(accent_hex, 0.28)
    checked_hover = rgba_css(accent_hex, 0.38)
    b = f"border: 1px solid transparent; border-radius: {radius}px;"
    return f"""
            QPushButton:hover {{ background-color: {idle_hover}; {b} }}
            QPushButton:focus:hover {{ background-color: {idle_hover}; {b} }}
            QPushButton:hover:focus[keyboardFocus="true"] {{ background-color: {idle_hover}; }}
            QPushButton:checked {{ color: {accent_hex}; background-color: {checked}; {b} }}
            QPushButton:checked:hover {{ color: {accent_hex}; background-color: {checked_hover}; {b} }}
            QPushButton:checked:focus {{ color: {accent_hex}; background-color: {checked}; {b} outline: none; }}
            QPushButton:checked:focus:hover {{ color: {accent_hex}; background-color: {checked_hover}; {b} outline: none; }}
            QPushButton:checked:focus[keyboardFocus="true"] {{ color: {accent_hex}; background-color: {checked}; outline: none; }}
            QPushButton:checked:hover:focus[keyboardFocus="true"] {{ color: {accent_hex}; background-color: {checked_hover}; outline: none; }}
    """


def soft_icon_button_qss(text_hex, accent_hex, *, radius=3, font_size=14, padding="2px"):
    """Leaf icon-button sheet using house soft fills (replaces accent-outline hover)."""
    return (
        f"""
            QPushButton {{
                background-color: transparent;
                color: {text_hex};
                border: none;
                font-size: {font_size}px;
                padding: {padding};
                outline: none;
            }}
            QPushButton:focus:unchecked {{ outline: none; border: none; }}
            QPushButton:pressed {{ outline: none; }}
        """
        + soft_button_states_qss(text_hex, accent_hex, radius=radius)
    )


def is_hex_achromatic_or_grey(hex_str):
    """True if color reads as black, white, or grey (low chroma). Prefer hued accents for glows and progress fills."""
    if not hex_str or len(hex_str.strip("#")[:6]) < 6:
        return True
    h = hex_str.lstrip("#")[:6]
    try:
        r = int(h[0:2], 16) / 255.0
        g = int(h[2:4], 16) / 255.0
        b = int(h[4:6], 16) / 255.0
    except ValueError:
        return True
    chroma = max(r, g, b) - min(r, g, b)
    if chroma >= 0.12:
        return False
    return True


def _hex_chroma_value(hex_str):
    """0..1 RGB spread; higher = more saturated (used to pick the most colorful palette swatch)."""
    if not hex_str or len(hex_str.strip("#")[:6]) < 6:
        return 0.0
    h = hex_str.lstrip("#")[:6]
    try:
        r = int(h[0:2], 16) / 255.0
        g = int(h[2:4], 16) / 255.0
        b = int(h[4:6], 16) / 255.0
    except ValueError:
        return 0.0
    return max(r, g, b) - min(r, g, b)


def _best_neutral_grey_hex(*hexes):
    """Among achromatic swatches, prefer mid grey over pure black/white."""
    best_hex = None
    best_dist = 999.0
    for candidate in hexes:
        if not candidate or not is_hex_achromatic_or_grey(candidate):
            continue
        lum = _hex_luminance(candidate)
        if lum <= 0.12 or lum >= 0.88:
            continue
        dist = abs(lum - 0.5)
        if dist < best_dist:
            best_dist = dist
            best_hex = candidate
    return best_hex


def palette_hued_accent_for_glow_hex(palette):
    """Most chromatic palette swatch for glows (nano autohide sliver, image viewer viz).

    Not used for progress bars — those use palette ``accent`` for contrast on ``bg_main``.

    Tiered pick (not global max-chroma — avoids ``loading_accent`` #1da0c3 beating real accents):
    1. accent / accent_hover (UI accent)
    2. text_primary / icon_default
    3. bg_main / bg_raised (inverted album themes: yellow bg, black accent/text)
    4. Achromatic-only: prefer mid grey over pure black/white
    """
    if not palette or not isinstance(palette, dict):
        return "#4a90e2"
    accent = palette.get("accent") or "#4a90e2"
    text_primary = palette.get("text_primary") or "#e0e0e0"
    icon_default = palette.get("icon_default") or text_primary

    def _best_chromatic(*hexes):
        best_hex = None
        best_chroma = -1.0
        for candidate in hexes:
            if not candidate:
                continue
            if is_hex_achromatic_or_grey(candidate):
                continue
            chroma = _hex_chroma_value(candidate)
            if chroma > best_chroma:
                best_chroma = chroma
                best_hex = candidate
        return best_hex

    picked = _best_chromatic(accent, palette.get("accent_hover"))
    if picked:
        return picked
    picked = _best_chromatic(text_primary, icon_default)
    if picked:
        return picked
    picked = _best_chromatic(palette.get("bg_main"), palette.get("bg_raised"))
    if picked:
        return picked
    achromatic_candidates = (
        accent,
        palette.get("accent_hover"),
        text_primary,
        icon_default,
        palette.get("text_secondary"),
        palette.get("bg_main"),
        palette.get("bg_raised"),
        palette.get("border"),
    )
    picked = _best_neutral_grey_hex(*achromatic_candidates)
    if picked:
        return picked
    for candidate in achromatic_candidates:
        if candidate and is_hex_achromatic_or_grey(candidate):
            return candidate
    return accent


def chrome_style_is_shaded(settings):
    """True if app chrome should use subtle gradients (Settings → Themes → Style: Shaded).

    settings: player settings dict or None. Unknown values default to shaded for backward compatibility.
    """
    if not settings or not isinstance(settings, dict):
        return True
    v = str(settings.get("chrome_style", "shaded") or "shaded").strip().lower()
    return v != "flat"


def _lighten_hex(hex_str, factor=0.12):
    """Return a hex color slightly lighter than hex_str by blending with white. factor in 0..1 (e.g. 0.12 = 12%% white)."""
    if not hex_str or len(hex_str) < 6:
        return hex_str or "#2b2b2b"
    hex_str = hex_str.lstrip("#")[:6]
    try:
        r = int(hex_str[0:2], 16)
        g = int(hex_str[2:4], 16)
        b = int(hex_str[4:6], 16)
    except ValueError:
        return "#" + hex_str
    f = max(0.0, min(1.0, factor))
    r = int(r + (255 - r) * f)
    g = int(g + (255 - g) * f)
    b = int(b + (255 - b) * f)
    return f"#{r:02x}{g:02x}{b:02x}"


def _darken_hex(hex_str, factor=0.12):
    """Return a hex color slightly darker than hex_str by blending with black. factor in 0..1 (e.g. 0.12 = 12%% black)."""
    if not hex_str or len(hex_str) < 6:
        return hex_str or "#2b2b2b"
    hex_str = hex_str.lstrip("#")[:6]
    try:
        r = int(hex_str[0:2], 16)
        g = int(hex_str[2:4], 16)
        b = int(hex_str[4:6], 16)
    except ValueError:
        return "#" + hex_str
    f = max(0.0, min(1.0, factor))
    r = int(r * (1 - f))
    g = int(g * (1 - f))
    b = int(b * (1 - f))
    return f"#{r:02x}{g:02x}{b:02x}"


def _mix_hex_linear(a_hex, b_hex, t):
    """Linear RGB mix from a_hex toward b_hex; t in [0, 1]."""
    a_hex = (a_hex or "#000000").lstrip("#")[:6]
    b_hex = (b_hex or "#ffffff").lstrip("#")[:6]
    if len(a_hex) != 6 or len(b_hex) != 6:
        return f"#{a_hex}" if len(a_hex) == 6 else "#2b2b2b"
    t = max(0.0, min(1.0, float(t)))

    def _rgb(h):
        return int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16)

    try:
        ar, ag, ab = _rgb(a_hex)
        br2, g2, b2 = _rgb(b_hex)
    except ValueError:
        return f"#{a_hex}"
    r = int(ar + (br2 - ar) * t)
    g = int(ag + (g2 - ag) * t)
    b = int(ab + (b2 - ab) * t)
    return f"#{r:02x}{g:02x}{b:02x}"


def _volume_slider_track_readable(track_hex, fill_hex, popup_bg_hex, *, min_vs_fill=0.16, min_vs_popup=0.09):
    """True when unfilled track contrasts with both accent fill and popup surface."""
    tl = _hex_luminance(track_hex)
    return (
        abs(_hex_luminance(fill_hex) - tl) >= min_vs_fill
        and abs(_hex_luminance(popup_bg_hex) - tl) >= min_vs_popup
    )


def _volume_slider_track_tint(popup_bg_hex, fill_hex, mix_t, *, is_light_popup=False):
    """Blend popup shell toward accent (keeps hue); light popups nudge darker so fill still reads on top."""
    tb = _mix_hex_linear(popup_bg_hex, fill_hex, mix_t)
    if is_light_popup:
        tb = _darken_hex(tb, 0.06)
    return tb


def ensure_volume_slider_track_contrast(
    track_bg,
    fill_hex,
    popup_bg_hex,
    *,
    text_hex=None,
    min_vs_fill=0.16,
    min_vs_popup=0.09,
    max_steps=12,
):
    """Pick a popup→accent mix for the unfilled track (tinted, not grey); never changes fill."""
    _ = track_bg  # legacy arg; volume track is always derived from popup + accent
    popup_bg_hex = (popup_bg_hex or "#2b2b2b").strip()
    fill_hex = (fill_hex or "#4a90e2").strip()
    is_light_popup = _hex_luminance(popup_bg_hex) > 0.5
    if abs(_hex_luminance(fill_hex) - _hex_luminance(popup_bg_hex)) < 0.06:
        hint = (text_hex or "").strip()
        if hint and abs(_hex_luminance(hint) - _hex_luminance(popup_bg_hex)) >= min_vs_popup:
            tb = _mix_hex_linear(popup_bg_hex, hint, 0.38 if is_light_popup else 0.26)
            if _volume_slider_track_readable(
                tb, fill_hex, popup_bg_hex, min_vs_fill=min_vs_fill, min_vs_popup=min_vs_popup
            ):
                return tb
        return _darken_hex(popup_bg_hex, 0.16 if is_light_popup else 0.12)
    if is_light_popup:
        mix_values = [0.18, 0.24, 0.30, 0.36, 0.42, 0.50]
    else:
        mix_values = [0.10, 0.14, 0.18, 0.22, 0.26, 0.30, 0.34, 0.38, 0.42]
    mix_values = mix_values[: max(1, int(max_steps))]

    best_tinted = None
    for t in mix_values:
        tb = _volume_slider_track_tint(popup_bg_hex, fill_hex, t, is_light_popup=is_light_popup)
        if _volume_slider_track_readable(
            tb, fill_hex, popup_bg_hex, min_vs_fill=min_vs_fill, min_vs_popup=min_vs_popup
        ):
            return tb
        best_tinted = tb

    # Last resort: strongest accent tint that still separates from fill (prefer color over grey lift).
    for t in reversed(mix_values):
        tb = _volume_slider_track_tint(popup_bg_hex, fill_hex, t, is_light_popup=is_light_popup)
        if abs(_hex_luminance(fill_hex) - _hex_luminance(tb)) >= min_vs_fill * 0.85:
            return tb
    return best_tinted or _volume_slider_track_tint(
        popup_bg_hex, fill_hex, mix_values[len(mix_values) // 2], is_light_popup=is_light_popup
    )


def volume_popup_surface_colors(palette):
    """Background, text, and slider colors for the volume popup with readable contrast on light themes."""
    if not palette or not isinstance(palette, dict):
        palette = {}
    bg_main = (palette.get("bg_main") or "#2b2b2b").strip()
    text_primary = (palette.get("text_primary") or "#e0e0e0").strip()
    accent = (palette.get("accent") or "#4a90e2").strip()
    is_light = _hex_luminance(bg_main) > 0.5
    if is_light:
        bg_lum = _hex_luminance(bg_main)
        # Bright album/native shells (e.g. yellow #EED021): match popup to bg_main, not #f5f5f5.
        if bg_lum >= 0.62:
            popup_bg = bg_main
        else:
            popup_bg = _lighten_hex(bg_main, 0.10)
            if _hex_luminance(popup_bg) < 0.88:
                popup_bg = _lighten_hex(popup_bg, 0.12)
            if _hex_luminance(popup_bg) < 0.82:
                popup_bg = "#f5f5f5"
    else:
        popup_bg = bg_main
    bg_lum = _hex_luminance(popup_bg)
    if abs(_hex_luminance(text_primary) - bg_lum) < 0.38:
        text = "#1a1a1e" if bg_lum > 0.5 else "#f0f0f0"
    else:
        text = text_primary
    fill = accent
    track_bg = ensure_volume_slider_track_contrast(None, fill, popup_bg, text_hex=text_primary)
    return {
        "popup_bg": popup_bg,
        "text": text,
        "track_bg": track_bg,
        "fill": fill,
        "border": accent,
    }


def progress_bar_groove_background(bg_hex, accent_hex=None):
    """Unfilled horizontal progress track: same as pre-contrast-fix backup (±0.12 from bg_main).

    For very dark backgrounds only, blend slightly toward the theme accent before a small lift so the
    groove stays on-palette (avoids flat neutral grey from heavy white-blend on near-black).
    """
    bg = (bg_hex or "#2b2b2b").strip()
    lum = _hex_luminance(bg)
    if lum > 0.5:
        return _darken_hex(bg, 0.12)
    groove = _lighten_hex(bg, 0.12)
    if lum <= 0.10:
        acc = (accent_hex or "").strip().lstrip("#")[:6]
        if len(acc) == 6:
            try:
                mixed = _mix_hex_linear(bg, f"#{acc}", 0.18)
                groove = _lighten_hex(mixed, 0.06)
            except Exception:
                pass
    return groove


def _contrasting_border(bg_hex, border_hex, border_strong_hex=None, threshold_hex="#2b2b2b"):
    """Return a border color that contrasts with bg. If bg is dark (luminance <= threshold),
    use #4a4a4a so the outline is visible against black/dark backgrounds (e.g. #111211); otherwise return border_hex."""
    if not bg_hex or not border_hex:
        return border_hex or "#3a3a3a"
    bg_lum = _hex_luminance(bg_hex)
    thresh_lum = _hex_luminance(threshold_hex)
    if bg_lum <= thresh_lum:
        return "#4a4a4a"
    return border_hex


def _themed_panel_outline(bg_hex):
    """Hairline outline color from the surface background (same rule as nano frame and regular-mode frame overlay).

    Popups used ``palette['border']`` + ``_contrasting_border``, which pinned dark UIs to #4a4a4a and ignored
    album-derived ``bg_main``. This follows ``bg_main`` so light/dark/custom/album themes all shift the rim."""
    bg = (bg_hex or "#2b2b2b").strip()
    if not bg:
        bg = "#2b2b2b"
    return _darken_hex(bg, 0.12) if _hex_luminance(bg) > 0.5 else _lighten_hex(bg, 0.22)


# Bounded "grow on truncation" page-scan ceiling. Normal Bandcamp pages carry their design colors
# well within the first ~500 KB, so the common case scans that slice. Pathological pages (e.g. a
# multi-megabyte "Zalgo" description) can push the color blob past it, so we allow scanning up to this
# hard ceiling — bounded, so a runaway page can't make the regex pass unbounded.
_PALETTE_SCAN_PRIMARY = 500000
_PALETTE_SCAN_HARD = 4 * 1024 * 1024


def read_http_body_capped(response, primary_cap, hard_cap):
    """Read an HTTP response body up to ``primary_cap``; if more remains, keep reading up to ``hard_cap``.

    Returns ``(data: bytes, truncated: bool)`` where ``truncated`` is True only when the body was
    longer than ``hard_cap`` and had to be cut off.

    The common case (body smaller than ``primary_cap``) costs one bulk read plus a 1-byte EOF probe,
    so normal loads behave exactly as before. Only when a stream still has data past ``primary_cap``
    do we grow the read, and even then the total is hard-bounded so a single response can never consume
    unbounded memory.
    """
    chunk = response.read(primary_cap)
    probe = response.read(1)
    if not probe:
        return chunk, False
    parts = [chunk, probe]
    total = len(chunk) + len(probe)
    remaining = hard_cap - total
    if remaining > 0:
        grown = response.read(remaining)
        parts.append(grown)
        total += len(grown)
    truncated = bool(response.read(1))
    return b"".join(parts), truncated


def album_palette_is_usable(palette: Optional[dict]) -> bool:
    """False for unusable samples (e.g. all-black) that would black-out the player chrome."""
    if not isinstance(palette, dict) or not palette:
        return False
    bg = (palette.get("bg_main") or "").strip().upper()
    text = (palette.get("text_primary") or "").strip().upper()
    accent = (palette.get("accent") or "").strip().upper()
    if not bg:
        return False
    # Need at least one contrasting foreground signal
    fg_candidates = [c for c in (text, accent) if c and c != bg]
    if not fg_candidates:
        return False
    # Reject near-identical / invisible combos (bg==text, or every channel the same hex)
    vals = [v for v in (bg, text, accent) if v]
    if len(vals) >= 2 and len(set(vals)) == 1:
        return False
    if text and text == bg:
        return False
    # Contrast: relative luminance delta must be perceptible
    for fg in fg_candidates:
        if abs(_hex_luminance(bg) - _hex_luminance(fg)) >= 0.18:
            return True
    return False


def palette_from_bandcamp_data_design(design: dict) -> Optional[dict]:
    """Build a minimal album palette from Bandcamp ``data-design`` JSON (style#custom-design-rules-style).

    Prefer ``link_color`` for accent, but when link is white/near-white (common on dark pages),
    use ``secondary_text_color`` instead (e.g. GOJII accent #FFAD24 with link #FFFFFF).
    """
    if not isinstance(design, dict) or not design:
        return None

    def _hex6(val) -> Optional[str]:
        if val is None:
            return None
        if isinstance(val, (int, float)):
            # Bandcamp occasionally stores 0xRRGGBB as int
            try:
                iv = int(val)
                if 0 <= iv <= 0xFFFFFF:
                    return f"#{iv:06X}"
            except (TypeError, ValueError):
                return None
            return None
        if not isinstance(val, str):
            return None
        h = val.strip().lstrip("#")[:6]
        if len(h) == 6 and all(c in "0123456789aAbBcCdDeEfF" for c in h):
            return "#" + h.upper()
        return None

    out = {}
    for keys, out_key in (
        (("body_color", "bg_color"), "bg_main"),
        (("text_color",), "text_primary"),
    ):
        for k in keys:
            hx = _hex6(design.get(k) or design.get(k.replace("_", "-")))
            if hx:
                out[out_key] = hx
                break
    if "text_primary" in out:
        out["icon_default"] = out["text_primary"]

    link = _hex6(design.get("link_color") or design.get("link-color"))
    secondary = _hex6(
        design.get("secondary_text_color") or design.get("secondary-text-color")
    )
    text = out.get("text_primary") or ""
    bg = out.get("bg_main") or ""
    accent = None
    if link and link != bg and link != text:
        # Near-white / very light links are poor accents on themed pages
        if _hex_luminance(link) < 0.92:
            accent = link
    if accent is None and secondary and secondary != bg and secondary != text:
        accent = secondary
    if accent is None and link and link != bg:
        accent = link
    if accent:
        out["accent"] = accent

    if not out:
        return None
    return out if album_palette_is_usable(out) else None


def _rgb_to_hsl(r: int, g: int, b: int):
    """RGB 0..255 → HSL (H in 0..360, S/L in 0..1)."""
    rf, gf, bf = r / 255.0, g / 255.0, b / 255.0
    mx, mn = max(rf, gf, bf), min(rf, gf, bf)
    l = (mx + mn) / 2.0
    if mx - mn < 1e-9:
        return 0.0, 0.0, l
    d = mx - mn
    s = d / (2.0 - mx - mn) if l > 0.5 else d / (mx + mn)
    if mx == rf:
        h = ((gf - bf) / d) + (6.0 if gf < bf else 0.0)
    elif mx == gf:
        h = ((bf - rf) / d) + 2.0
    else:
        h = ((rf - gf) / d) + 4.0
    return (h / 6.0) * 360.0, s, l


def _hsl_to_rgb(h: float, s: float, l: float):
    """HSL (H 0..360, S/L 0..1) → RGB ints 0..255."""
    h = h % 360.0
    s = max(0.0, min(1.0, s))
    l = max(0.0, min(1.0, l))
    if s < 1e-9:
        v = int(round(l * 255.0))
        return v, v, v

    def _hue2rgb(p, q, t):
        if t < 0.0:
            t += 1.0
        if t > 1.0:
            t -= 1.0
        if t < 1.0 / 6.0:
            return p + (q - p) * 6.0 * t
        if t < 0.5:
            return q
        if t < 2.0 / 3.0:
            return p + (q - p) * (2.0 / 3.0 - t) * 6.0
        return p

    q = l * (1.0 + s) if l < 0.5 else l + s - l * s
    p = 2.0 * l - q
    hk = h / 360.0
    r = _hue2rgb(p, q, hk + 1.0 / 3.0)
    g = _hue2rgb(p, q, hk)
    b = _hue2rgb(p, q, hk - 1.0 / 3.0)
    return (
        int(max(0, min(255, round(r * 255.0)))),
        int(max(0, min(255, round(g * 255.0)))),
        int(max(0, min(255, round(b * 255.0)))),
    )


def _hsl_to_hex(h: float, s: float, l: float) -> str:
    r, g, b = _hsl_to_rgb(h, s, l)
    return f"#{r:02X}{g:02X}{b:02X}"


def _hue_distance_deg(a: float, b: float) -> float:
    d = abs((a % 360.0) - (b % 360.0))
    return d if d <= 180.0 else 360.0 - d


def _contrast_ratio_hex(a: str, b: str) -> float:
    la, lb = _hex_luminance(a), _hex_luminance(b)
    lighter, darker = max(la, lb), min(la, lb)
    return (lighter + 0.05) / (darker + 0.05)


def palette_from_rgb_samples(samples, mode: str = "dark") -> Optional[dict]:
    """Design a Bandcamp-like album palette (bg / text / accent) from cover-art RGB samples.

    ``mode`` is ``\"dark\"`` (default; calm dark chrome like Dark Themes / curated Album CSS)
    or ``\"light\"`` (soft tinted chrome like Light Themes: #e8f4f8 / #1e1e1e / rich accent).
    """
    mode_l = (mode or "dark").strip().lower()
    light = mode_l == "light"
    if not samples:
        return None
    try:
        pts = []
        for item in samples:
            if not item or len(item) < 3:
                continue
            r, g, b = int(item[0]), int(item[1]), int(item[2])
            pts.append(
                (
                    max(0, min(255, r)),
                    max(0, min(255, g)),
                    max(0, min(255, b)),
                )
            )
    except (TypeError, ValueError):
        return None
    if len(pts) < 16:
        return None

    # Hue bins of chromatic pixels (skip near-black / near-white / gray noise)
    bins = {}  # bin -> [w_sum, h_sum, s_sum, l_sum, count]
    for r, g, b in pts:
        h, s, l = _rgb_to_hsl(r, g, b)
        if l < 0.05 or l > 0.93 or s < 0.08:
            continue
        # Prefer mid-luminance character colors slightly; still keep dark shadow hues for bg
        w = (0.35 + s) * (0.55 + (1.0 - abs(l - 0.42)))
        bi = int(h / 15.0) % 24
        acc = bins.get(bi)
        if acc is None:
            bins[bi] = [w, h * w, s * w, l * w, 1]
        else:
            acc[0] += w
            acc[1] += h * w
            acc[2] += s * w
            acc[3] += l * w
            acc[4] += 1

    clusters = []
    for bi, (w_sum, h_sum, s_sum, l_sum, count) in bins.items():
        if w_sum <= 0 or count < 2:
            continue
        clusters.append(
            {
                "h": (h_sum / w_sum) % 360.0,
                "s": max(0.0, min(1.0, s_sum / w_sum)),
                "l": max(0.0, min(1.0, l_sum / w_sum)),
                "w": w_sum,
                "n": count,
            }
        )
    if not clusters:
        if light:
            out = {
                "bg_main": "#F0F4F6",
                "text_primary": "#1E1E1E",
                "icon_default": "#1E1E1E",
                "accent": "#0077BE",
            }
        else:
            out = {
                "bg_main": "#1A1A1A",
                "text_primary": "#D0D0D0",
                "icon_default": "#D0D0D0",
                "accent": "#6A9FD8",
            }
        return out if album_palette_is_usable(out) else None

    def _accent_score(c, bg_h_ref):
        dist = _hue_distance_deg(c["h"], bg_h_ref)
        hue_bonus = 0.35 if dist >= 28.0 else (0.1 if dist >= 14.0 else -0.25)
        mid = 1.0 - abs(c["l"] - 0.52)
        return c["w"] * (0.4 + c["s"]) * (0.55 + mid) + hue_bonus * c["w"]

    if light:
        # --- Light Themes style: hue-tinted wash bg (Ocean #e8f4f8, Honey #faf8ec, Forest #e8f4e8),
        # near-black text, deeper mid accent. Variety comes from hue + sat, not flat gray. ---
        # Prefer the cover's character hue (weight × saturation), not only "light" pixels.
        bg_src = max(clusters, key=lambda c: c["w"] * (0.45 + c["s"]))
        bg_h = bg_src["h"]
        # Keep a readable tint: Light Themes sit roughly S≈0.15–0.45 at high L
        bg_s = max(0.12, min(0.48, 0.14 + bg_src["s"] * 0.42))
        # Slightly deeper wash when the source color is vivid (matches #e8… vs #fa…)
        bg_l = max(0.87, min(0.96, 0.945 - min(0.06, bg_src["s"] * 0.08)))
        bg_hex = _hsl_to_hex(bg_h, bg_s, bg_l)

        accent_candidates = sorted(
            clusters, key=lambda c: _accent_score(c, bg_h), reverse=True
        )
        accent_src = accent_candidates[0]
        for c in accent_candidates:
            # Prefer a distinct accent when available; same-family is fine (Ocean blue-on-blue)
            if _hue_distance_deg(c["h"], bg_h) >= 18.0 or c["s"] >= max(0.40, bg_src["s"]):
                accent_src = c
                break
        accent_h = accent_src["h"]
        # Light Themes accents are deeper (e.g. #0077BE, #a08020), not neon pastels
        accent_s = max(0.48, min(0.82, max(accent_src["s"], 0.50)))
        accent_l = max(0.30, min(0.48, accent_src["l"] if 0.28 <= accent_src["l"] <= 0.50 else 0.40))
        if accent_s > 0.70:
            accent_l = min(accent_l, 0.40)
        accent_hex = _hsl_to_hex(accent_h, accent_s, accent_l)

        # Soft dark text with a hint of bg hue (not pure #000)
        text_h = bg_h
        text_s = max(0.04, min(0.18, bg_s * 0.45))
        text_l = 0.12
        text_hex = _hsl_to_hex(text_h, text_s, text_l)

        guard = 0
        while _contrast_ratio_hex(text_hex, bg_hex) < 4.5 and guard < 12:
            text_l = max(0.06, text_l - 0.02)
            text_hex = _hsl_to_hex(text_h, text_s, text_l)
            guard += 1
        guard = 0
        while _contrast_ratio_hex(accent_hex, bg_hex) < 3.0 and guard < 12:
            accent_l = max(0.22, accent_l - 0.03)
            accent_hex = _hsl_to_hex(accent_h, accent_s, accent_l)
            guard += 1
        # If accent collapsed into the wash, push it deeper
        if _hue_distance_deg(accent_h, bg_h) < 20.0 and abs(accent_l - bg_l) < 0.35:
            accent_l = max(0.28, min(0.42, accent_l - 0.06))
            accent_s = min(0.88, accent_s + 0.06)
            accent_hex = _hsl_to_hex(accent_h, accent_s, accent_l)
    else:
        # --- Dark Themes / Album CSS style ---
        darkish = [c for c in clusters if c["l"] < 0.48]
        if darkish:
            bg_src = max(darkish, key=lambda c: c["w"] * (1.15 - c["l"]))
        else:
            bg_src = min(clusters, key=lambda c: c["l"])
        bg_h = bg_src["h"]
        bg_s = max(0.14, min(0.42, bg_src["s"] * 0.42))
        # Target L ~0.12–0.18 (matches Themes/Album: #15373f, #283030, #1e2d3f)
        bg_l = max(
            0.10,
            min(
                0.18,
                bg_src["l"] * 0.45 if bg_src["l"] > 0.22 else max(0.10, bg_src["l"] * 0.85),
            ),
        )
        bg_hex = _hsl_to_hex(bg_h, bg_s, bg_l)

        accent_candidates = sorted(
            clusters, key=lambda c: _accent_score(c, bg_h), reverse=True
        )
        accent_src = accent_candidates[0]
        for c in accent_candidates:
            if _hue_distance_deg(c["h"], bg_h) >= 18.0 or c["s"] >= bg_src["s"] + 0.12:
                accent_src = c
                break
        accent_h = accent_src["h"]
        accent_s = max(0.55, min(0.92, max(accent_src["s"], 0.55) * 1.05))
        accent_l = max(
            0.48,
            min(0.68, accent_src["l"] if 0.35 <= accent_src["l"] <= 0.75 else 0.58),
        )
        accent_hex = _hsl_to_hex(accent_h, accent_s, accent_l)

        text_src = None
        for c in accent_candidates[1:6]:
            if _hue_distance_deg(c["h"], accent_h) >= 22.0 and c["s"] >= 0.18:
                text_src = c
                break
        if text_src is not None:
            text_h = text_src["h"]
            text_s = max(0.18, min(0.55, text_src["s"] * 0.55))
            text_l = max(0.72, min(0.88, 0.78 + (0.08 if text_src["l"] < 0.5 else 0.0)))
        else:
            text_h = accent_h
            text_s = max(0.16, min(0.42, accent_s * 0.38))
            text_l = 0.80
        text_hex = _hsl_to_hex(text_h, text_s, text_l)

        guard = 0
        while _contrast_ratio_hex(text_hex, bg_hex) < 4.5 and guard < 12:
            text_l = min(0.92, text_l + 0.03)
            text_s = max(0.08, text_s * 0.92)
            text_hex = _hsl_to_hex(text_h, text_s, text_l)
            guard += 1
        guard = 0
        while _contrast_ratio_hex(accent_hex, bg_hex) < 3.0 and guard < 12:
            accent_l = min(0.78, accent_l + 0.03)
            accent_hex = _hsl_to_hex(accent_h, accent_s, accent_l)
            guard += 1
        if _hue_distance_deg(accent_h, text_h) < 12.0 and abs(accent_l - text_l) < 0.12:
            accent_l = max(0.45, min(0.62, accent_l - 0.08))
            accent_s = min(0.95, accent_s + 0.08)
            accent_hex = _hsl_to_hex(accent_h, accent_s, accent_l)

    out = {
        "bg_main": bg_hex,
        "text_primary": text_hex,
        "icon_default": text_hex,
        "accent": accent_hex,
    }
    return out if album_palette_is_usable(out) else None


def _parse_album_colors_from_html(html):
    """Parse desktop Bandcamp HTML for page background, text (#pgBd color), and accent (link).
    Targets Bandcamp's theme: body/#pgBd background, #pgBd color for text_primary, #name-section a or .secondaryText for accent.
    Prefer the <style id="custom-design-rules-style"> block (artist theme in body); else the first block containing #pgBd.
    Falls back to data-design JSON on that style tag (body_color, text_color, link_color) when the block is late in the page."""
    if not html or not isinstance(html, str):
        return None
    # Scan the first ~500 KB on normal pages; widen up to the hard ceiling for oversized pages so a
    # late color blob (pushed down by a giant description) is still reachable, without ever scanning
    # an unbounded amount of text.
    search_limit = _PALETTE_SCAN_PRIMARY
    if len(html) > _PALETTE_SCAN_PRIMARY:
        search_limit = min(len(html), _PALETTE_SCAN_HARD)
    head = html[:search_limit]
    out = {}
    hex_suffix = r'(?=[\s;"\',;}\)]|$)'
    design = {}  # From data-design JSON; used as fallback when CSS rules aren't in the fetched slice

    # 0) Parse data-design attribute (e.g. data-design="{&quot;body_color&quot;:&quot;262626&quot;,...}") as fallback.
    data_design_match = re.search(
        r'\bdata-design\s*=\s*["\']([^"\']+)["\']',
        head,
        re.IGNORECASE,
    )
    if data_design_match:
        try:
            raw = data_design_match.group(1)
            decoded = html_module.unescape(raw)
            obj = json.loads(decoded)
            if isinstance(obj, dict):
                parsed_design = palette_from_bandcamp_data_design(obj)
                if parsed_design:
                    design.update(parsed_design)
        except (json.JSONDecodeError, TypeError, ValueError):
            pass

    # 1) Prefer the artist theme block: <style id="custom-design-rules-style"> (contains #pgBd { background: #12311E; color: #B3D2DF; }).
    # It lives in the body inside #pgBd; using it avoids picking head/default CSS (banner yellow, wrong purple, etc.).
    css_slice = head
    artist_style = re.search(
        r'<style[^>]*\sid=["\']custom-design-rules-style["\'][^>]*>(.*?)</style>',
        head,
        re.IGNORECASE | re.DOTALL,
    )
    if artist_style:
        css_slice = artist_style.group(0)  # full <style>...</style> for slice

    # 2) Resolve bg_main from #pgBd { ... background: #hex } in css_slice (artist or first #pgBd block).
    pgbd_bg_match = re.search(
        r'#pgBd\s*\{[^}]*?background[^#]*#([0-9a-fA-F]{6})' + hex_suffix,
        css_slice,
        re.IGNORECASE | re.DOTALL,
    )
    if pgbd_bg_match:
        out["bg_main"] = "#" + pgbd_bg_match.group(1).upper()

    # --- Background: if we didn't get bg from #pgBd rule above, try patterns in css_slice ---
    if "bg_main" not in out:
        pgbd_rule_pos = re.search(r'#pgBd\s*\{', head, re.IGNORECASE)
        if pgbd_rule_pos:
            start = pgbd_rule_pos.start()
            style_end = head.find("</style>", start)
            if style_end != -1:
                style_start = head.rfind("<style", 0, style_end)
                if style_start != -1:
                    css_slice = head[style_start:style_end]
        for pattern in (
            r'#pgBd\s*\{[^}]*?background[^#]*#([0-9a-fA-F]{6})' + hex_suffix,
            r'body\s*\{[^}]*?background[^#]*#([0-9a-fA-F]{6})' + hex_suffix,
        ):
            m = re.search(pattern, css_slice, re.IGNORECASE | re.DOTALL)
            if m:
                cand = "#" + m.group(1).upper()
                if _hex_luminance(cand) < 0.85:
                    out["bg_main"] = cand
                    break
                # Reject very bright (e.g. banner #FFF300); fall through to next
        if "bg_main" not in out:
            m = re.search(r'background(?:-color)?\s*:\s*#([0-9a-fA-F]{6})' + hex_suffix, css_slice, re.IGNORECASE)
            if m:
                cand = "#" + m.group(1).upper()
                if _hex_luminance(cand) < 0.85:
                    out["bg_main"] = cand
    # Bandcamp banner yellow - never use as content background
    _BANNER_YELLOW = "#FFF300"
    if "bg_main" not in out:
        # Inline style on body (search head slice)
        m = re.search(
            r'<body[^>]*\sstyle\s*=\s*["\'][^"\']*?background[^"\']*?#([0-9a-fA-F]{6})' + hex_suffix,
            head,
            re.IGNORECASE | re.DOTALL,
        )
        if m:
            cand = "#" + m.group(1).upper()
            if cand != _BANNER_YELLOW and _hex_luminance(cand) < 0.85:
                out["bg_main"] = cand
    if "bg_main" not in out:
        # Heuristic: darkest hex only inside <style>...</style> (avoid picking meta e.g. msapplication-TileColor #603cba)
        style_blocks = re.findall(r'<style[^>]*>(.*?)</style>', head, re.IGNORECASE | re.DOTALL)
        search_heuristic = "".join(style_blocks)[:50000] if style_blocks else ""
        all_hex = re.findall(r'#([0-9a-fA-F]{6})' + hex_suffix, search_heuristic) if search_heuristic else []
        bg_candidates = []
        for h in all_hex:
            hex_val = "#" + h.upper()
            if hex_val == _BANNER_YELLOW or _hex_luminance(hex_val) > 0.9:
                continue
            bg_candidates.append((_hex_luminance(hex_val), hex_val))
        if bg_candidates:
            bg_candidates.sort(key=lambda x: x[0])
            out["bg_main"] = bg_candidates[0][1]

    # --- Text primary: #pgBd { color: #hex } (main content text, e.g. #BEC0F8) ---
    # IMPORTANT: do not match `background-color` — `(?<!-)color` avoids that false positive,
    # which previously turned black backgrounds into all-black text/accent palettes.
    _CSS_COLOR_PROP = r'(?<!-)(?<!background-)color\s*:\s*#'
    pgbd_color = re.search(
        r'#pgBd\s*\{[^}]*?' + _CSS_COLOR_PROP + r'([0-9a-fA-F]{6})' + hex_suffix,
        css_slice,
        re.IGNORECASE | re.DOTALL,
    )
    if pgbd_color:
        text_hex = "#" + pgbd_color.group(1).upper()
        if text_hex != out.get("bg_main", ""):
            out["text_primary"] = text_hex
            out["icon_default"] = text_hex  # Icons match text

    # --- Accent: link color is the artist accent (data-design link_color / a.custom-color).
    # Do NOT prefer .secondaryText first — on many pages that is muted gray (#8C8C8C), while
    # link_color is the real purple/teal/etc. accent (e.g. Cadence Hira #8200E6).
    bg_hex = out.get("bg_main", "")
    text_hex = out.get("text_primary", "")
    for pattern in (
        r'a\.custom-color[^{]*\{[^}]*?' + _CSS_COLOR_PROP + r'([0-9a-fA-F]{6})' + hex_suffix,
        r'\.custom-link-color[^{]*\{[^}]*?' + _CSS_COLOR_PROP + r'([0-9a-fA-F]{6})' + hex_suffix,
        r'#name-section\s+a\s*\{[^}]*?' + _CSS_COLOR_PROP + r'([0-9a-fA-F]{6})' + hex_suffix,
        r'#name-section\s+a\s*(?:,[^\{]*)?\s*\{[^}]*?' + _CSS_COLOR_PROP + r'([0-9a-fA-F]{6})' + hex_suffix,
        r'\.secondaryText\s*\{[^}]*?' + _CSS_COLOR_PROP + r'([0-9a-fA-F]{6})' + hex_suffix,
    ):
        m = re.search(pattern, css_slice, re.IGNORECASE | re.DOTALL)
        if m:
            hex_val = "#" + m.group(1).upper()
            if hex_val != bg_hex and hex_val != text_hex:
                out["accent"] = hex_val
                break
    if "accent" not in out and pgbd_color:
        hex_val = "#" + pgbd_color.group(1).upper()
        if hex_val != bg_hex:
            out["accent"] = hex_val
    if "accent" not in out:
        # Any color: #hex in CSS that isn't bg/text (within slice only); skip background-color
        for m in re.finditer(
            r'(?<!-)(?<!background-)color\s*:\s*#([0-9a-fA-F]{6})' + hex_suffix,
            css_slice,
            re.IGNORECASE,
        ):
            hex_val = "#" + m.group(1).upper()
            if hex_val != bg_hex and hex_val != text_hex:
                out["accent"] = hex_val
                break
    if "accent" not in out and out.get("bg_main"):
        # Heuristic: medium-luminance hex different from bg (within slice)
        all_hex = re.findall(r'#([0-9a-fA-F]{6})' + hex_suffix, css_slice[:50000])
        seen = {out["bg_main"], text_hex}
        for h in all_hex:
            hex_val = "#" + h.upper()
            if hex_val in seen:
                continue
            seen.add(hex_val)
            lum = _hex_luminance(hex_val)
            if 0.2 < lum < 0.95:
                out["accent"] = hex_val
                break

    # data-design JSON: fill gaps; prefer design accent when CSS missed / picked gray secondary
    for key in ("bg_main", "text_primary", "icon_default"):
        if key not in out and design.get(key):
            out[key] = design[key]
    if design.get("accent"):
        # Override CSS accent when it matches muted secondary gray or is missing
        css_accent = out.get("accent")
        design_accent = design["accent"]
        if not css_accent or css_accent == out.get("text_primary") or (
            css_accent and _hex_luminance(css_accent) < 0.35 and design_accent != css_accent
        ):
            out["accent"] = design_accent
        elif css_accent == design.get("text_primary"):
            out["accent"] = design_accent
        else:
            # Prefer design accent (link/secondary logic) over first CSS color hit
            out["accent"] = design_accent

    if not out:
        return None
    return out if album_palette_is_usable(out) else None


def sanitize_filename(name):
    """Sanitize a filename by removing invalid characters"""
    # Remove invalid characters for Windows/Linux/Mac
    # Invalid: < > : " / \ | ? * and control characters
    invalid_chars = r'[<>:"/\\|?*\x00-\x1f]'
    sanitized = re.sub(invalid_chars, '', name)
    # Remove leading/trailing spaces and dots (Windows doesn't allow these)
    sanitized = sanitized.strip(' .')
    # Replace multiple spaces with single space
    sanitized = re.sub(r'\s+', ' ', sanitized)
    # If empty after sanitization, use default name
    if not sanitized:
        sanitized = "playlist"
    # Limit length to 255 characters (common filesystem limit)
    if len(sanitized) > 255:
        sanitized = sanitized[:255]
    return sanitized


def normalize_bandcamp_page_url(
    url,
    *,
    lowercase: bool = False,
    strip_fragment: bool = True,
    strip_query: bool = True,
) -> str:
    """Normalize Bandcamp page URLs for cache keys and equality (album theme, tracklist, thumbnails).

    Follows the same order as ``themes._normalize_url_for_album_match``: upgrade http→https,
    optionally drop fragment and query, trim slashes. Used across the app so matching keys stay consistent.

    Args:
        url: Raw URL string (or any value coerced with ``str()``).
        lowercase: If True, fold to lowercase (typical for dedupe and tracklist cache keys).
        strip_fragment: If False, keep ``#...`` (rare; use with ``strip_query`` for sidebar-style URLs).
        strip_query: If False, keep ``?...`` (used with ``strip_fragment=False`` for loose sidebar matching).
    """
    if url is None:
        return ""
    if not isinstance(url, str):
        url = str(url)
    u = url.strip()
    if not u:
        return ""
    if len(u) >= 7 and u[:7].lower() == "http://":
        u = "https://" + u[7:]
    if strip_fragment:
        u = u.split("#")[0].rstrip("/") or u
    else:
        u = u.rstrip("/") or u
    if strip_query and "?" in u:
        u = u.split("?")[0].rstrip("/") or u
    if lowercase:
        u = u.lower()
    return u


def coerce_bandcamp_url_string(data):
    """Normalize playlist/album row data to a single URL string (Qt-free; shared by GUI + helper).

    Album list items store the URL in UserRole as str. Internal drags from the track list can
    mistakenly copy the whole track dict into UserRole; JSON bugs can nest url inside url.

    NOTE: This is the canonical implementation. ``modules.playlist._coerce_bandcamp_url_string`` is
    kept as a thin re-export for backward compatibility; both the GUI and the background helper must
    coerce identically so normalized match keys agree across the process boundary.
    """
    if data is None:
        return None
    if isinstance(data, str):
        s = data.strip()
        return s if s else None
    if isinstance(data, dict):
        u = data.get("url")
        if isinstance(u, str) and u.strip():
            return u.strip()
        if isinstance(u, dict):
            inner = u.get("url")
            if isinstance(inner, str) and inner.strip():
                return inner.strip()
        return None
    return None


def canonical_bandcamp_match_url(u) -> str:
    """Canonical normalized URL key for duplicate/match comparison (strip query+fragment, https, lower).

    Single source of truth shared by the GUI (``PlaylistManager.get_normalized_url_for_match``) and the
    background helper, so both compute byte-identical join keys for the results store. Pure / Qt-free.
    """
    s = coerce_bandcamp_url_string(u) or ""
    if not s:
        return ""
    return normalize_bandcamp_page_url(s, lowercase=True, strip_fragment=True, strip_query=True)


# Label storefront / marketing hosts Bandcamp may main-frame navigate to (e.g. footnotes: ftnts.bandcamp.com → ftnts.com).
# Keep in sync with request interception: :func:`is_bandcamp_first_party_request_url`.
BANDCAMP_COMPANION_PAGE_HOSTS = frozenset({"ftnts.com"})


def normalize_request_host_from_netloc(netloc: str) -> str:
    """Lowercase hostname from URL netloc: no port, no userinfo, no leading ``www.``."""
    host = (netloc or "").lower()
    if not host:
        return ""
    if "@" in host:
        host = host.split("@", 1)[-1]
    if host.startswith("["):
        end = host.find("]")
        if end == -1:
            return ""
        host = host[1:end]
    else:
        if ":" in host:
            host = host.rsplit(":", 1)[0]
    if not host:
        return ""
    if host.startswith("www."):
        host = host[4:]
    return host


def is_bandcamp_first_party_request_url(url: str) -> bool:
    """True if *request* URL host is Bandcamp, bcbits, or a known companion label domain.

    Uses the request URL's host only (not substrings in the query string), so telemetry
    payloads that mention ``bandcamp.com`` are not treated as first-party.
    """
    if not url or not isinstance(url, str):
        return False
    try:
        p = urlparse(url.strip())
    except Exception:
        return False
    host = normalize_request_host_from_netloc(p.netloc or "")
    if not host:
        return False
    if host == "bandcamp.com" or host.endswith(".bandcamp.com"):
        return True
    if host == "bcbits.com" or host.endswith(".bcbits.com"):
        return True
    if host in BANDCAMP_COMPANION_PAGE_HOSTS:
        return True
    for label in BANDCAMP_COMPANION_PAGE_HOSTS:
        if host.endswith("." + label):
            return True
    return False


# Bandcamp album/art assets on ``*.bcbits.com/img/…`` use trailing ``_<n>`` format tokens; ``_1`` is a common large tier.
_BC_BCBITS_ALBUM_ART_URL_RE = re.compile(
    r"^(https?://[^/]+)(/img/)([aA]?\d+)_(\d+)\.(jpg|jpeg|png)(\?[^#]*)?(#.*)?$",
    re.IGNORECASE,
)
_BANDCAMP_BCBITS_ALBUM_IMG_FORMAT_RANK = frozenset(
    {2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 13, 14, 15, 16, 17, 20, 21, 25, 26, 27, 28, 29, 30, 31, 32, 33, 34, 35, 36, 37, 38, 39, 40, 41, 42, 43, 44, 45, 46, 47, 48, 49, 50, 51, 52, 53, 54, 55, 56, 57, 58, 59, 60, 61, 62, 63, 64, 65, 66, 67, 68, 69, 70, 71, 72, 73, 74, 75, 76, 77, 78, 79, 80, 81, 82, 83, 84, 85, 86, 87, 88, 89, 90, 91, 92, 93, 94, 95, 96, 97, 98, 99, 100}
)

# Album HQ disk/RAM cap for image viewer + popup lightboxes (not the regular player strip).
HQ_ALBUM_VIEWER_MAX_PIXEL_DIM = 1920


def bandcamp_bcbits_art_token_from_url(url: str) -> str | None:
    """Return the ``a…`` art id token from a Bandcamp ``bcbits.com/img/…`` URL, or None."""
    if not url or not isinstance(url, str):
        return None
    s = url.strip().split("#")[0]
    m = _BC_BCBITS_ALBUM_ART_URL_RE.match(s)
    if not m:
        return None
    return (m.group(3) or "").lower() or None


def bandcamp_cover_art_urls_match(url_a: str, url_b: str) -> bool:
    """True when two cover URLs refer to the same Bandcamp art asset."""
    ta = bandcamp_bcbits_art_token_from_url(url_a)
    tb = bandcamp_bcbits_art_token_from_url(url_b)
    if ta and tb:
        return ta == tb
    a = (url_a or "").split("?")[0].strip().lower()
    b = (url_b or "").split("?")[0].strip().lower()
    return bool(a and a == b)


def bandcamp_cover_dimensions_likely_package_mockup(width: int, height: int) -> bool:
    """True when image aspect ratio looks like a wide merchandise/product mockup, not square album art."""
    try:
        w = int(width)
        h = int(height)
    except (TypeError, ValueError):
        return False
    if w <= 0 or h <= 0:
        return False
    ratio = float(w) / float(h)
    return ratio > 1.22 or ratio < 0.82


def prefer_bandcamp_bcbits_album_art_high_res_url(url: str) -> str:
    """Prefer largest known Bandcamp ``bcbits.com/img/…`` album-art token when URL uses a smaller official format.

    Mobile pages often serve smaller ``_<n>`` tokens; format ``1`` is a typical large desktop tier (~1500px long edge).
    URLs whose trailing ``_<n>`` is not a known album format are returned unchanged.
    """
    if not url or not isinstance(url, str):
        return url or ""
    s = url.strip()
    if not s:
        return s
    low = s.lower()
    if "bcbits.com" not in low or "/img/" not in low:
        return s
    m = _BC_BCBITS_ALBUM_ART_URL_RE.match(s)
    if not m:
        return s
    try:
        fmt = int(m.group(4))
    except ValueError:
        return s
    if fmt not in _BANDCAMP_BCBITS_ALBUM_IMG_FORMAT_RANK:
        return s
    if fmt == 1:
        return s
    host = m.group(1)
    mid = m.group(2) + m.group(3)
    ext = (m.group(5) or "jpg").lower()
    if ext == "jpeg":
        ext = "jpg"
    tail = (m.group(6) or "") + (m.group(7) or "")
    return f"{host}{mid}_1.{ext}{tail}"


def bandcamp_bcbits_album_art_url_with_format(url: str, fmt: int) -> str:
    """Rewrite a Bandcamp ``bcbits.com/img/…`` album-art URL to a specific ``_<n>`` format token.

    Same art id, different size tier. Used to request a small cover (e.g. 160px ``_7``) when the
    target is only an 18px playlist thumbnail — far cheaper to download and decode than the default
    700px tier. URLs that aren't recognizable bcbits album art are returned unchanged.
    """
    if not url or not isinstance(url, str):
        return url or ""
    s = url.strip()
    if not s:
        return s
    low = s.lower()
    if "bcbits.com" not in low or "/img/" not in low:
        return s
    m = _BC_BCBITS_ALBUM_ART_URL_RE.match(s)
    if not m:
        return s
    host = m.group(1)
    mid = m.group(2) + m.group(3)
    ext = (m.group(5) or "jpg").lower()
    if ext == "jpeg":
        ext = "jpg"
    tail = (m.group(6) or "") + (m.group(7) or "")
    return f"{host}{mid}_{int(fmt)}.{ext}{tail}"


def is_allowed_webview_main_frame_url(url_str: str) -> bool:
    """True if the embedded player may keep this main-frame navigation (http/https only)."""
    if not url_str or not isinstance(url_str, str):
        return False
    u = url_str.strip()
    if not u:
        return False
    try:
        p = urlparse(u)
    except Exception:
        return False
    if (p.scheme or "").lower() not in ("http", "https"):
        return False
    return is_bandcamp_first_party_request_url(u)


def is_bandcamp_album_or_track_url(url) -> bool:
    """True if *url* is a Bandcamp album or track page the player can load (path contains ``/album/`` or ``/track/``).

    Rejects artist homepages, ``/yum`` (code redemption), merch-only pages, and other
    ``*.bandcamp.com`` paths that are not album or track releases.
    """
    if url is None:
        return False
    if not isinstance(url, str):
        url = str(url)
    u = url.strip()
    if not u:
        return False
    if "bandcamp.com" not in u.lower():
        return False
    base = u.split("#")[0].split("?")[0]
    low = base.lower()
    return "/album/" in low or "/track/" in low


def is_bandcamp_artist_music_page_url(url) -> bool:
    """True for an artist subdomain Bandcamp catalog URL (path ``/music``).

    Example: ``https://artist.bandcamp.com/music``
    """
    if url is None:
        return False
    if not isinstance(url, str):
        url = str(url)
    u = url.strip()
    if not u:
        return False
    if "bandcamp.com" not in u.lower():
        return False
    base = u.split("#")[0].split("?")[0].rstrip("/").lower()
    if not base.endswith("/music"):
        return False
    try:
        p = urlparse(u if u.startswith(("http://", "https://")) else "https://" + u)
    except Exception:
        return False
    host = normalize_request_host_from_netloc(p.netloc or "")
    if not host or not host.endswith(".bandcamp.com"):
        return False
    if host in ("bandcamp.com", "www.bandcamp.com"):
        return False
    return True


def normalize_bandcamp_artist_music_page_url(url: str) -> Optional[str]:
    """Return canonical ``https://<subdomain>.bandcamp.com/music`` or None."""
    if not url or not isinstance(url, str):
        return None
    u = url.strip()
    if not u.startswith(("http://", "https://")):
        u = "https://" + u
    u = normalize_bandcamp_page_url(
        u, lowercase=False, strip_fragment=True, strip_query=True
    ) or u
    u = u.rstrip("/")
    if not is_bandcamp_artist_music_page_url(u):
        return None
    try:
        p = urlparse(u)
        host = (p.hostname or "").lower()
        if not host:
            return None
        return f"https://{host}/music"
    except Exception:
        return None


_BC_FETCH_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/122.0.0.0 Safari/537.36"
)


def fetch_bandcamp_page_html(url: str, timeout: float = 10.0) -> str:
    """GET *url* and return decoded HTML (best-effort UTF-8). Raises on network/HTTP errors.

    Routed through the shared Bandcamp request pacer (token bucket + rate-limit cooldown) so these
    blocking page fetches - artist-thumb bio lookups, catalog/recommendation scraping, import
    expansion - share the global request budget with the tralbum/enrichment pipelines instead of
    bursting past it and tripping Bandcamp's cumulative-volume 429. A 429 here feeds the shared
    cooldown so every pipeline backs off together, and an in-progress app shutdown short-circuits the
    fetch (raises) so worker threads on this path unwind promptly on close.
    """
    if not url or not isinstance(url, str):
        raise ValueError("empty url")
    shutting_down = False
    try:
        from modules.bandcamp_tralbum_prefetch import (
            bandcamp_acquire_request_slot,
            bandcamp_network_shutdown_requested,
            bandcamp_rate_limit_sleep_if_needed,
        )

        bandcamp_rate_limit_sleep_if_needed()
        bandcamp_acquire_request_slot()
        shutting_down = bool(bandcamp_network_shutdown_requested())
    except Exception:
        shutting_down = False  # pacer unavailable: fall through to a plain fetch
    if shutting_down:
        raise RuntimeError("Bandcamp network shutdown in progress")
    req = urllib.request.Request(
        url.strip(),
        headers={"User-Agent": _BC_FETCH_UA},
    )
    from modules.bandcamp_http import bandcamp_urlopen

    try:
        with bandcamp_urlopen(req, timeout=timeout) as response:
            return response.read().decode("utf-8", errors="ignore")
    except urllib.error.HTTPError as e:
        if getattr(e, "code", None) == 429:
            try:
                from modules.bandcamp_tralbum_prefetch import bandcamp_note_rate_limit

                bandcamp_note_rate_limit(
                    code=429, retry_after=_http_error_retry_after_seconds(e)
                )
            except Exception:
                pass
        raise


def canonicalize_bandcamp_release_url_from_catalog_html(url: str) -> str:
    """Rewrite mistaken ``…/music/track/…`` / ``…/music/album/…`` paths to site-root releases.

    The catalog page often links with ``/track/…`` (root-relative). Joining that to a base URL
    whose path is ``/music`` using string concatenation yields invalid ``…/music/track/…``;
    ``urljoin`` fixes that at resolve time, and this function fixes any absolute URLs that
    still contain the extra ``/music`` segment.
    """
    if not url or not isinstance(url, str):
        return url or ""
    u = url.strip()
    if "bandcamp.com" not in u.lower():
        return u.rstrip("/")
    if not u.startswith(("http://", "https://")):
        u = "https://" + u
    try:
        p = urlparse(u)
        path = p.path or ""
    except Exception:
        return u.rstrip("/")
    pl = path.lower()
    new_path = path
    if pl.startswith("/music/track/"):
        new_path = "/track/" + path[len("/music/track/") :]
    elif pl.startswith("/music/album/"):
        new_path = "/album/" + path[len("/music/album/") :]
    if new_path == path:
        return u.rstrip("/")
    out = urlunparse(
        (p.scheme, p.netloc, new_path, p.params, p.query, p.fragment)
    )
    return out.rstrip("/")


def _bandcamp_resolve_href_to_release_url(base: str, href: str) -> Optional[str]:
    """Resolve *href* against *base* (artist root or ``/music`` page) and canonicalize."""
    if not href or not isinstance(href, str):
        return None
    h = href.strip()
    if not h:
        return None
    b = (base or "").strip()
    if not b.startswith(("http://", "https://")):
        b = "https://" + b
    b = b.rstrip("/") + "/"
    try:
        joined = urljoin(b, h)
    except Exception:
        return None
    if not joined or not joined.startswith(("http://", "https://")):
        return None
    return canonicalize_bandcamp_release_url_from_catalog_html(joined)


def bandcamp_catalog_release_urls_from_html(
    html: str,
    base_url: str,
    *,
    restrict_host: Optional[str] = None,
) -> List[str]:
    """Collect ``/album/`` and ``/track/`` links from Bandcamp HTML (homepage or ``/music``).

    If *restrict_host* is set (lowercase hostname, no port), only URLs on that host are kept.
    """
    if not html:
        return []
    base = (base_url or "").rstrip("/")
    try:
        base_p = urlparse(base if base.startswith("http") else "https://" + base)
        base_host = normalize_request_host_from_netloc(base_p.netloc or "")
    except Exception:
        base_host = ""
    want_host = (restrict_host or base_host or "").lower()

    album_urls: List[str] = []

    def _host_ok(full_url: str) -> bool:
        if not want_host:
            return True
        try:
            h = normalize_request_host_from_netloc(urlparse(full_url).netloc or "")
        except Exception:
            return False
        return h.lower() == want_host

    href_pattern = r'href=["\']([^"\']*(?:/album/|/track/)[^"\']*)["\']'
    for match in re.finditer(href_pattern, html, re.IGNORECASE):
        href = match.group(1)
        lowhref = href.lower().split("?")[0].split("#")[0]
        if any(
            skip in lowhref
            for skip in ("/merch", "/about", "/contact", "/shows", "/follow")
        ):
            continue
        # Skip catalog index links like ``/music``, but keep ``/music/track/…`` (normalized later).
        if "/music" in lowhref and "/music/track/" not in lowhref and "/music/album/" not in lowhref:
            continue
        full_url = _bandcamp_resolve_href_to_release_url(base, href)
        if not full_url:
            continue
        full_url = canonicalize_bandcamp_release_url_from_catalog_html(full_url)
        low = full_url.lower()
        if "bandcamp.com" not in low or ("/album/" not in low and "/track/" not in low):
            continue
        if not _host_ok(full_url):
            continue
        if full_url not in album_urls:
            album_urls.append(full_url)

    data_item_pattern = r'data-item-url=["\']([^"\']+)["\']'
    for match in re.finditer(data_item_pattern, html, re.IGNORECASE):
        item_url = match.group(1)
        resolved = _bandcamp_resolve_href_to_release_url(base, item_url)
        if not resolved:
            continue
        item_url = canonicalize_bandcamp_release_url_from_catalog_html(resolved)
        low = item_url.lower()
        if "bandcamp.com" not in low or ("/album/" not in low and "/track/" not in low):
            continue
        if not _host_ok(item_url):
            continue
        if item_url not in album_urls:
            album_urls.append(item_url)

    item_row_pattern = r'<a[^>]*href=["\']([^"\']*(?:/album/|/track/)[^"\']*)["\'][^>]*>'
    for match in re.finditer(item_row_pattern, html, re.IGNORECASE):
        href = match.group(1)
        lowhref = href.lower().split("?")[0].split("#")[0]
        if any(skip in lowhref for skip in ("/merch", "/about", "/contact", "/shows")):
            continue
        if "/music" in lowhref and "/music/track/" not in lowhref and "/music/album/" not in lowhref:
            continue
        full_url = _bandcamp_resolve_href_to_release_url(base, href)
        if not full_url:
            continue
        full_url = canonicalize_bandcamp_release_url_from_catalog_html(full_url)
        low = full_url.lower()
        if "bandcamp.com" not in low or ("/album/" not in low and "/track/" not in low):
            continue
        if not _host_ok(full_url):
            continue
        if full_url not in album_urls:
            album_urls.append(full_url)

    seen: set[str] = set()
    unique: List[str] = []
    for u in album_urls:
        key = u.lower().rstrip("/")
        if key not in seen:
            seen.add(key)
            unique.append(u)
    return unique


def _hub_data_client_items_blob_to_release_urls(
    blob: str,
    root: str,
    want_host: str,
) -> List[str]:
    """Parse one ``data-client-items`` JSON array (Bandcamp hub / discography rows)."""
    out: List[str] = []

    def _host_ok(u: str) -> bool:
        if not want_host:
            return True
        try:
            h = normalize_request_host_from_netloc(urlparse(u).netloc or "")
        except Exception:
            return False
        return h.lower() == want_host

    try:
        data = json.loads(html_module.unescape(blob))
    except json.JSONDecodeError:
        return out
    if isinstance(data, dict):
        data = data.get("items") or data.get("data") or data.get("releases") or []
    if not isinstance(data, list) or not data:
        return out
    head = [x for x in data[:40] if isinstance(x, dict)]
    if not head:
        return out
    if not any("page_url" in x or "pageUrl" in x for x in head):
        return out
    for item in data:
        if not isinstance(item, dict):
            continue
        t = (item.get("type") or "").strip().lower()
        if t and t not in ("album", "track"):
            continue
        u = item.get("page_url") or item.get("pageUrl")
        if not u or not isinstance(u, str):
            continue
        u = u.strip()
        if not u.startswith(("http://", "https://")):
            u = urljoin(root + "/", u)
        u = canonicalize_bandcamp_release_url_from_catalog_html(u)
        if not is_bandcamp_album_or_track_url(u):
            continue
        if not _host_ok(u):
            continue
        if u not in out:
            out.append(u)
    return out


def _iter_data_client_items_attribute_json_blobs(html: str):
    """Yield raw JSON strings from ``data-client-items`` (handles ``'[{...}]'`` with inner ``\"``)."""
    if not html:
        return
    n = len(html)
    for m in re.finditer(r"data-client-items\s*=", html, re.I):
        i = m.end()
        while i < n and html[i] in " \t\r\n":
            i += 1
        if i >= n:
            continue
        q = html[i]
        if q not in '"\'':
            continue
        i += 1
        start = i
        if q == "'":
            while i < n and html[i] != "'":
                i += 1
            if i >= n:
                continue
            yield html[start:i]
            continue
        # Double-quoted: Bandcamp encodes JSON quotes as ``&quot;`` so the next raw ``"`` ends the attr.
        while i < n and html[i] != '"':
            i += 1
        if i >= n:
            continue
        yield html[start:i]


def bandcamp_music_embedded_data_client_items_release_urls(
    html: str,
    site_root: str,
    *,
    restrict_host: Optional[str] = None,
) -> List[str]:
    """All hub-shaped ``data-client-items`` JSON blobs (``ol``, ``#music-grid``, etc.).

    `patrickkfkan/bandcamp-fetch` reads ``ol[data-client-items]``; yt-dlp targets
    ``#music-grid``. Bandcamp may ship **more than one** blob; the grid div is often only the
    first lazy slice (~24 releases) while another blob or raw anchors carry the rest.
    """
    out: List[str] = []
    if not html or not site_root:
        return out
    root = site_root.strip().rstrip("/")
    if not root.startswith(("http://", "https://")):
        root = "https://" + root
    want = (restrict_host or "").lower()
    seen: set[str] = set()

    for raw_blob in _iter_data_client_items_attribute_json_blobs(html):
        for u in _hub_data_client_items_blob_to_release_urls(raw_blob, root, want):
            k = u.lower().rstrip("/")
            if k not in seen:
                seen.add(k)
                out.append(u)

    for pat in (
        r'<div\b[^>]*\bid\s*=\s*["\']music-grid["\'][^>]*\bdata-client-items\s*=\s*["\']([^"\']+)["\']',
        r'<div\b[^>]*\bdata-client-items\s*=\s*["\']([^"\']+)["\'][^>]*\bid\s*=\s*["\']music-grid["\']',
    ):
        mm = re.search(pat, html, re.I | re.DOTALL)
        if not mm:
            continue
        for u in _hub_data_client_items_blob_to_release_urls(mm.group(1), root, want):
            k = u.lower().rstrip("/")
            if k not in seen:
                seen.add(k)
                out.append(u)

    for href in re.findall(
        r'<li\b[^>]*\bdata-item-id\s*=\s*["\'][^"\']+["\'][^>]*>\s*<a\s+[^>]*\bhref\s*=\s*["\']([^"\']+)["\']',
        html,
        re.I | re.DOTALL,
    ):
        if "/merch" in href.lower():
            continue
        u = _bandcamp_resolve_href_to_release_url(root + "/music", href)
        if not u:
            continue
        u = canonicalize_bandcamp_release_url_from_catalog_html(u)
        if not is_bandcamp_album_or_track_url(u):
            continue
        try:
            h = normalize_request_host_from_netloc(urlparse(u).netloc or "")
        except Exception:
            continue
        if want and h.lower() != want:
            continue
        k = u.lower().rstrip("/")
        if k not in seen:
            seen.add(k)
            out.append(u)
    return out


def bandcamp_music_page_anchor_release_urls(
    html: str,
    site_root: str,
    *,
    restrict_host: Optional[str] = None,
) -> List[str]:
    """Every ``href`` pointing at this host's ``/album/`` or ``/track/`` (DiscographyParser / cheerio)."""
    out: List[str] = []
    if not html or not site_root:
        return out
    root = site_root.strip().rstrip("/")
    if not root.startswith(("http://", "https://")):
        root = "https://" + root
    want = (restrict_host or "").lower()

    def _host_ok(u: str) -> bool:
        if not want:
            return True
        try:
            h = normalize_request_host_from_netloc(urlparse(u).netloc or "")
        except Exception:
            return False
        return h.lower() == want

    seen: set[str] = set()
    for m in re.finditer(r'\bhref\s*=\s*["\']([^"\']+)["\']', html, re.I):
        href = (m.group(1) or "").strip()
        if not href or href.startswith("#") or "javascript:" in href.lower():
            continue
        if "/merch/" in href.lower():
            continue
        low = href.lower()
        if "/music" in low and "/music/track/" not in low and "/music/album/" not in low:
            continue
        if href.startswith("/"):
            if not re.match(r"^/(album|track)/", href, re.I):
                continue
            u = urljoin(root + "/", href)
        elif ".bandcamp.com" in low and ("/album/" in low or "/track/" in low):
            u = href.split("#")[0].split("?")[0]
        else:
            continue
        u = canonicalize_bandcamp_release_url_from_catalog_html(u)
        if not is_bandcamp_album_or_track_url(u):
            continue
        if not _host_ok(u):
            continue
        k = u.lower().rstrip("/")
        if k in seen:
            continue
        seen.add(k)
        out.append(u)
    return out


def fetch_bandcamp_music_catalog_release_urls(
    music_page_url: str, timeout: float = 10.0
) -> List[str]:
    """Fetch an artist ``/music`` page and return same-host album/track URLs."""
    nu = normalize_bandcamp_artist_music_page_url(music_page_url)
    if not nu:
        nu = (music_page_url or "").strip().rstrip("/") + "/music"
    try:
        p = urlparse(nu if nu.startswith("http") else "https://" + nu)
        host = normalize_request_host_from_netloc(p.netloc or "")
    except Exception:
        return []
    if not host:
        return []
    try:
        html = fetch_bandcamp_page_html(nu, timeout=timeout)
    except Exception:
        return []
    site_root = f"https://{host}"
    want_host = host.lower()
    from_anchors = bandcamp_music_page_anchor_release_urls(
        html, site_root, restrict_host=want_host
    )
    from_embedded = bandcamp_music_embedded_data_client_items_release_urls(
        html, site_root, restrict_host=want_host
    )
    from_html = bandcamp_catalog_release_urls_from_html(
        html, nu, restrict_host=want_host
    )
    seen: set[str] = set()
    merged: List[str] = []
    # Anchors first (document order), then JSON hubs, then regex scraper (fills odd embeds).
    for u in from_anchors + from_embedded + from_html:
        key = u.lower().rstrip("/")
        if key not in seen:
            seen.add(key)
            merged.append(u)
    return merged


def html_slice_bandcamp_recommendations_container(html: str) -> str:
    """Return HTML inside ``#recommendations_container`` (empty string if not found)."""
    if not html:
        return ""
    m = re.search(
        r'<div\b[^>]*\bid\s*=\s*["\']recommendations_container["\'][^>]*>',
        html,
        re.I | re.DOTALL,
    )
    if not m:
        return ""
    start = m.start()
    i = m.end()
    depth = 1
    n = len(html)
    while i < n and depth > 0:
        mo = re.search(r"<div\b", html[i:n], re.I)
        mc = re.search(r"</div\s*>", html[i:n], re.I)
        if not mc:
            return html[start:n]
        rel_o = mo.start() if mo else n + 1
        rel_c = mc.start()
        if mo is not None and rel_o < rel_c:
            depth += 1
            i += mo.end()
        else:
            depth -= 1
            i += mc.end()
    return html[start:i]


def bandcamp_recommendation_release_urls_from_html(html: str) -> List[str]:
    """Parse ``#recommendations_container`` for ``recommended-album`` ``a.album-link`` hrefs."""
    frag = html_slice_bandcamp_recommendations_container(html)
    if not frag:
        return []
    out: List[str] = []
    seen: set[str] = set()
    # ``<a class="album-link" href="...">`` inside recommended-album list items
    pat = re.compile(
        r'<a\b[^>]*\bclass\s*=\s*["\'][^"\']*\balbum-link\b[^"\']*["\'][^>]*\bhref\s*=\s*["\']([^"\']+)["\']',
        re.I | re.DOTALL,
    )
    for m in pat.finditer(frag):
        href = (m.group(1) or "").strip()
        if not href:
            continue
        if href.startswith("/"):
            continue
        if "bandcamp.com" not in href.lower():
            continue
        low = href.lower().split("#")[0].split("?")[0]
        if "/album/" not in low and "/track/" not in low:
            continue
        u = href.split("#")[0].split("?")[0].rstrip("/")
        key = u.lower()
        if key in seen:
            continue
        seen.add(key)
        out.append(u)
    return out


def fetch_bandcamp_recommendation_release_urls(page_url: str, timeout: float = 10.0) -> List[str]:
    """GET a Bandcamp release or catalog page and return ``If you like…`` recommendation album URLs."""
    if not page_url or not isinstance(page_url, str):
        return []
    u = page_url.strip()
    if not u.startswith(("http://", "https://")):
        u = "https://" + u
    u = normalize_bandcamp_page_url(
        u, lowercase=False, strip_fragment=True, strip_query=False
    ) or u
    try:
        html = fetch_bandcamp_page_html(u, timeout=timeout)
    except Exception:
        return []
    return bandcamp_recommendation_release_urls_from_html(html)


def bandcamp_expand_import_url_to_releases(url: str) -> List[str]:
    """Expand a paste/drop URL into zero or more release URLs (``/music`` → catalog)."""
    if not url or not isinstance(url, str):
        return []
    u = url.strip()
    if not u.startswith(("http://", "https://")):
        u = "https://" + u
    u = normalize_bandcamp_page_url(
        u, lowercase=False, strip_fragment=True, strip_query=True
    ) or u
    u = u.rstrip("/")
    if is_bandcamp_artist_music_page_url(u):
        nu = normalize_bandcamp_artist_music_page_url(u)
        if not nu:
            return []
        got = fetch_bandcamp_music_catalog_release_urls(nu)
        return got
    if is_bandcamp_album_or_track_url(u):
        return [u]
    return []


def is_bandcamp_main_site_fan_nav_url(url) -> bool:
    """True for ``bandcamp.com`` / ``www.bandcamp.com`` URLs used by fan/login/logout flows (not artist subdomains).

    Covers ``/logout``, ``/login``, ``/login_confirmed``, and single-segment fan collection paths like
    ``/cameronedmunds`` (post-logout redirect). Artist sites stay on ``*.bandcamp.com`` and still require
    ``/album/`` or ``/track/`` via :func:`is_bandcamp_album_or_track_url`.
    """
    if url is None:
        return False
    if not isinstance(url, str):
        url = str(url)
    u = url.strip()
    if not u:
        return False
    if "bandcamp.com" not in u.lower():
        return False
    try:
        p = urlparse(u)
    except Exception:
        return False
    host = (p.netloc or "").lower().split(":")[0]
    if host not in ("bandcamp.com", "www.bandcamp.com"):
        return False
    path = (p.path or "").strip()
    if path.startswith("/"):
        path = path[1:]
    segments = [s for s in path.split("/") if s]
    if not segments:
        return False
    first = segments[0].lower()
    # Known fan/auth paths on the main site
    if first in (
        "logout",
        "login",
        "login_confirmed",
        "signup",
    ):
        return True
    # Fan collection: https://bandcamp.com/username (one segment; not reserved site sections)
    reserved = {
        "album",
        "track",
        "discover",
        "music",
        "community",
        "help",
        "terms",
        "privacy",
        "yum",
        "merch",
        "search",
        "about",
        "jobs",
        "press",
        "daily",
        "radio",
        "newsletter",
        "store",
        "clubs",
        "gift-cards",
        "editorial",
        "android",
        "ios",
        "developers",
        "cookie",
        "settings",
    }
    if len(segments) == 1 and first not in reserved:
        return True
    return False


def is_bandcamp_url_allowed_in_player(url) -> bool:
    """Main webview may load album/track pages or main-site fan/login/logout URLs."""
    return is_bandcamp_album_or_track_url(url) or is_bandcamp_main_site_fan_nav_url(url)


def normalize_bandcamp_url_loose(url):
    """Strip, trim trailing slash, http→https, lowercase. Query and fragment are preserved.

    Used for playlist sidebar widget URL comparison and ordered playlist diff where
    ``get_url_path_without_query`` handles ``?from=`` fallbacks separately.

    Returns:
        None if *url* is falsy, else the normalized string.
    """
    if not url:
        return None
    u = (url or "").strip().rstrip("/")
    if len(u) >= 7 and u[:7].lower() == "http://":
        u = "https://" + u[7:]
    return u.lower()


def _http_error_retry_after_seconds(exc: urllib.error.HTTPError) -> Optional[float]:
    """Parse ``Retry-After`` (delay in seconds) from a response when present."""
    try:
        h = exc.headers
        if not h:
            return None
        ra = h.get("Retry-After")
        if ra is None:
            return None
        # First token only (value can be comma-separated in theory).
        tok = str(ra).strip().split(",", 1)[0].strip()
        sec = float(tok)
        if sec >= 0:
            return min(sec, 300.0)
    except (TypeError, ValueError, AttributeError):
        pass
    return None


try:
    import requests as _requests
except ImportError:
    _requests = None

_redirect_thread_local = threading.local()


def _redirect_requests_session(user_agent: str):
    if _requests is None:
        return None
    sess = getattr(_redirect_thread_local, "session", None)
    if sess is None:
        sess = _requests.Session()
        _redirect_thread_local.session = sess
    sess.headers["User-Agent"] = user_agent
    return sess


def _http_redirect_final_url_requests(
    url: str,
    *,
    timeout: float,
    user_agent: str,
    max_429_retries: int,
    outcome: Optional[dict] = None,
) -> Optional[str]:
    """Follow redirects via requests (connection reuse per thread)."""
    session = _redirect_requests_session(user_agent)
    if session is None:
        return None

    def _sleep_backoff_429(resp, backoff_cap: list[float]) -> None:
        ra = None
        try:
            ra_hdr = resp.headers.get("Retry-After")
            if ra_hdr:
                ra = float(ra_hdr)
        except (TypeError, ValueError):
            ra = None
        if ra is not None:
            delay = min(max(ra, 0.5), 120.0)
        else:
            delay = min(max(backoff_cap[0], 0.5), 90.0)
            backoff_cap[0] = min(backoff_cap[0] * 1.75, 90.0)
        time.sleep(delay)

    for method in ("head", "get"):
        backoff = [2.0]
        for attempt in range(max_429_retries + 1):
            try:
                if method == "head":
                    resp = session.head(url, allow_redirects=True, timeout=timeout)
                else:
                    resp = session.get(url, allow_redirects=True, timeout=timeout, stream=True)
                    try:
                        resp.close()
                    except Exception:
                        pass
                if resp.status_code == 429 and attempt < max_429_retries:
                    logger.debug(
                        "URL resolution requests %s got HTTP 429 (attempt %s/%s); backing off",
                        method,
                        attempt + 1,
                        max_429_retries + 1,
                    )
                    _sleep_backoff_429(resp, backoff)
                    continue
                if resp.status_code == 429:
                    if outcome is not None:
                        outcome["rate_limited"] = True
                resp.raise_for_status()
                return resp.url
            except _requests.HTTPError as e:
                if getattr(e.response, "status_code", None) == 429 and outcome is not None:
                    outcome["rate_limited"] = True
                if method == "head":
                    break
                logger.debug("URL resolution requests GET failed after retries: %s", e)
                return None
            except Exception as e:
                if method == "head":
                    break
                logger.debug("URL resolution requests failed: %s", e)
                return None
    return None


def _http_redirect_final_url(
    url,
    *,
    timeout: float = 5.0,
    user_agent=None,
    max_429_retries: int = 8,
    outcome: Optional[dict] = None,
):
    """Follow http(s) redirects and return the final URL, or ``None`` on failure."""
    if not url or not isinstance(url, str):
        return None
    url = url.strip()
    url_lower = url.lower()
    if not (url_lower.startswith("http://") or url_lower.startswith("https://")):
        return None
    if len(url) > 400 or any(
        x in url_lower
        for x in (
            "googleusercontent.com",
            "google.com/meips/",
            "squarespace-cdn.com",
            "content-type=image",
            "format=750w",
            ".jpg",
            ".jpeg",
            ".png",
            ".gif",
            ".webp",
        )
    ):
        return None
    ua = (
        user_agent
        if isinstance(user_agent, str) and user_agent.strip()
        else "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"
    )

    via_requests = _http_redirect_final_url_requests(
        url,
        timeout=timeout,
        user_agent=ua,
        max_429_retries=max_429_retries,
        outcome=outcome,
    )
    if via_requests:
        return via_requests

    def _open_and_final(req: urllib.request.Request) -> str:
        with urllib.request.urlopen(req, timeout=timeout) as response:
            return response.geturl()

    def _sleep_backoff_429(exc: urllib.error.HTTPError, backoff_cap: list[float]) -> None:
        ra = _http_error_retry_after_seconds(exc)
        if ra is not None:
            delay = min(max(ra, 0.5), 120.0)
        else:
            delay = min(max(backoff_cap[0], 0.5), 90.0)
            backoff_cap[0] = min(backoff_cap[0] * 1.75, 90.0)
        time.sleep(delay)

    def _resolve_with_retries(method: str) -> str:
        backoff = [2.0]
        for attempt in range(max_429_retries + 1):
            try:
                req = urllib.request.Request(url, method=method)
                req.add_header("User-Agent", ua)
                return _open_and_final(req)
            except urllib.error.HTTPError as e:
                if e.code == 429 and attempt < max_429_retries:
                    logger.debug(
                        "URL resolution %s got HTTP 429 (attempt %s/%s); backing off",
                        method,
                        attempt + 1,
                        max_429_retries + 1,
                    )
                    _sleep_backoff_429(e, backoff)
                    continue
                if e.code == 429 and outcome is not None:
                    outcome["rate_limited"] = True
                raise

    try:
        return _resolve_with_retries("HEAD")
    except urllib.error.HTTPError:
        try:
            return _resolve_with_retries("GET")
        except urllib.error.HTTPError as e:
            logger.debug("URL resolution GET failed after retries: %s", e)
            return None
        except Exception as e:
            logger.debug("URL resolution GET failed: %s", e)
            return None
    except (urllib.error.URLError, TimeoutError, OSError) as e:
        logger.debug("URL resolution failed (network): %s", e)
        return None
    except Exception as e:
        logger.warning("URL resolution failed (unexpected): %s", e)
        return None


def resolve_bandcamp_page_redirect(
    url,
    *,
    timeout: float = 5.0,
    user_agent=None,
    max_429_retries: int = 8,
):
    """Return the canonical Bandcamp album/track URL when *url* redirects to a different slug.

    Artists sometimes rename album slugs (e.g. ``/album/uu014`` → ``/album/no-lighter-ep-uu014``).
    Returns ``None`` when there is no redirect, resolution fails, or the final page is not an
    album/track URL.
    """
    if not is_bandcamp_album_or_track_url(url):
        return None
    start_key = normalize_bandcamp_page_url(
        url, lowercase=True, strip_query=True, strip_fragment=True
    )
    if not start_key:
        return None
    final = _http_redirect_final_url(
        url.strip(),
        timeout=timeout,
        user_agent=user_agent,
        max_429_retries=max_429_retries,
    )
    if not final or not is_bandcamp_album_or_track_url(final):
        return None
    final_key = normalize_bandcamp_page_url(
        final, lowercase=True, strip_query=True, strip_fragment=True
    )
    if not final_key or final_key == start_key:
        return None
    return (
        normalize_bandcamp_page_url(final, lowercase=False, strip_query=True, strip_fragment=True)
        or final.strip()
    )


def resolve_http_url_redirects_to_bandcamp(
    url,
    *,
    timeout: float = 5.0,
    user_agent=None,
    max_429_retries: int = 8,
    use_cache: bool = True,
    outcome: Optional[dict] = None,
):
    """Follow http(s) redirects and return the final URL if it lands on ``*.bandcamp.com``.

    Bandcamp labels often use vanity domains (e.g. ``halleylabs.com/album/...``) that 302 to
    ``*.bandcamp.com``. If *url* already contains ``bandcamp.com``, it is returned unchanged.
    Returns ``None`` if resolution fails or the chain does not end on Bandcamp.

    Successful vanity resolutions are persisted in ``bandcamp_vanity_redirect_cache.json`` when
    *use_cache* is True (default).

    HTTP 429 responses are retried with ``Retry-After`` when provided, otherwise exponential backoff,
    up to *max_429_retries* extra attempts per request method (HEAD and GET each have their own budget).
    """
    if not url or not isinstance(url, str):
        return None
    url = url.strip()
    url_lower = url.lower()
    if "bandcamp.com" in url_lower:
        return url
    if use_cache:
        try:
            from modules.bandcamp_vanity_cache import get_cached_vanity_redirect

            cached = get_cached_vanity_redirect(url)
            if cached:
                return cached
        except Exception:
            logger.debug("vanity redirect cache lookup failed", exc_info=True)
    final_url = _http_redirect_final_url(
        url,
        timeout=timeout,
        user_agent=user_agent,
        max_429_retries=max_429_retries,
        outcome=outcome,
    )
    if final_url and "bandcamp.com" in final_url.lower():
        if use_cache:
            try:
                from modules.bandcamp_vanity_cache import (
                    flush_vanity_cache,
                    remember_vanity_redirect,
                )

                remember_vanity_redirect(url, final_url)
                flush_vanity_cache()
            except Exception:
                logger.debug("vanity redirect cache store failed", exc_info=True)
        return final_url
    return None
