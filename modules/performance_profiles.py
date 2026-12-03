"""App-wide performance presets (Battery saver / Balanced / Quality / Custom)."""

from __future__ import annotations

import json
import logging
from copy import deepcopy
from pathlib import Path
from typing import Any, Dict, Optional, Tuple

from modules.app_constants import (
    IMAGE_VIEWER_UI_BG_BLURRED,
    IMAGE_VIEWER_UI_BG_SOLID,
    IMAGE_VIEWER_UI_BG_TRANSPARENT,
    MINI_MICRO_PLAYER_BG_BLURRED,
    MINI_MICRO_PLAYER_BG_SOLID,
)

logger = logging.getLogger(__name__)

PROFILE_BATTERY = "battery"
PROFILE_BALANCED = "balanced"
PROFILE_QUALITY = "quality"
PROFILE_CUSTOM = "custom"

PROFILE_IDS: Tuple[str, ...] = (
    PROFILE_BATTERY,
    PROFILE_BALANCED,
    PROFILE_QUALITY,
    PROFILE_CUSTOM,
)

PROFILE_LABELS: Dict[str, str] = {
    PROFILE_BATTERY: "Battery saver",
    PROFILE_BALANCED: "Balanced",
    PROFILE_QUALITY: "Quality",
    PROFILE_CUSTOM: "Custom",
}

# Settings keys owned by performance profiles (subset applied per preset).
PERFORMANCE_PROFILE_KEYS: Tuple[str, ...] = (
    "progress_bar_effect",
    "album_track_title_marquee",
    "mini_micro_player_background",
    "chrome_style",
    "image_viewer_ui_background",
    "image_viewer_transparent_ui",
    "image_viewer_autohide_fade_when_focused",
    "image_viewer_viz_fps",
    "image_viewer_particle_max_count",
    "image_viewer_particle_count",
    "image_viewer_auto_particle_guard",
    "image_viewer_auto_fps_guard",
    "image_viewer_atmosphere_engine",
    "image_viewer_atmosphere_mode",
    "image_viewer_particles",
    "image_viewer_progress_ring_motion",
    "image_viewer_fullscreen_blurred_letterbox",
    "nano_autohide_indicator_breathing",
    "bandcamp_hq_art_in_viewer_and_lightboxes",
)

_PROFILE_PRESETS: Dict[str, Dict[str, Any]] = {
    PROFILE_BATTERY: {
        "progress_bar_effect": "off",
        "album_track_title_marquee": False,
        "mini_micro_player_background": MINI_MICRO_PLAYER_BG_SOLID,
        "chrome_style": "flat",
        "image_viewer_ui_background": IMAGE_VIEWER_UI_BG_SOLID,
        "image_viewer_transparent_ui": False,
        "image_viewer_autohide_fade_when_focused": False,
        "image_viewer_viz_fps": 30,
        "image_viewer_particle_max_count": 35,
        "image_viewer_particle_count": 35,
        "image_viewer_auto_particle_guard": True,
        "image_viewer_auto_fps_guard": True,
        "image_viewer_atmosphere_engine": "classic",
        "image_viewer_atmosphere_mode": "none",
        "image_viewer_particles": "none",
        "image_viewer_progress_ring_motion": False,
        "image_viewer_fullscreen_blurred_letterbox": False,
        "nano_autohide_indicator_breathing": "static",
        "bandcamp_hq_art_in_viewer_and_lightboxes": False,
    },
    PROFILE_BALANCED: {
        "progress_bar_effect": "gradient",
        "album_track_title_marquee": True,
        "mini_micro_player_background": MINI_MICRO_PLAYER_BG_BLURRED,
        "chrome_style": "shaded",
        "image_viewer_ui_background": IMAGE_VIEWER_UI_BG_TRANSPARENT,
        "image_viewer_transparent_ui": True,
        "image_viewer_autohide_fade_when_focused": False,
        "image_viewer_viz_fps": 40,
        "image_viewer_particle_max_count": 50,
        "image_viewer_particle_count": 50,
        "image_viewer_auto_particle_guard": False,
        "image_viewer_auto_fps_guard": False,
        "image_viewer_atmosphere_engine": "classic",
        "image_viewer_atmosphere_mode": "embers",
        "image_viewer_particles": "embers",
        "image_viewer_progress_ring_motion": True,
        "image_viewer_fullscreen_blurred_letterbox": True,
        "nano_autohide_indicator_breathing": "breathing",
        "bandcamp_hq_art_in_viewer_and_lightboxes": True,
    },
    PROFILE_QUALITY: {
        "progress_bar_effect": "pulse_gradient",
        "album_track_title_marquee": True,
        "mini_micro_player_background": MINI_MICRO_PLAYER_BG_BLURRED,
        "chrome_style": "shaded",
        "image_viewer_ui_background": IMAGE_VIEWER_UI_BG_BLURRED,
        "image_viewer_transparent_ui": True,
        "image_viewer_autohide_fade_when_focused": True,
        "image_viewer_viz_fps": 50,
        "image_viewer_particle_max_count": 50,
        "image_viewer_particle_count": 50,
        "image_viewer_auto_particle_guard": False,
        "image_viewer_auto_fps_guard": False,
        "image_viewer_atmosphere_engine": "classic",
        "image_viewer_atmosphere_mode": "embers",
        "image_viewer_particles": "embers",
        "image_viewer_progress_ring_motion": True,
        "image_viewer_fullscreen_blurred_letterbox": True,
        "nano_autohide_indicator_breathing": "breathing",
        "bandcamp_hq_art_in_viewer_and_lightboxes": True,
    },
}


def normalize_profile_id(value: Optional[str]) -> str:
    pid = str(value or "").strip().lower()
    return pid if pid in PROFILE_IDS else PROFILE_CUSTOM


def profile_preset(profile_id: str) -> Dict[str, Any]:
    return deepcopy(_PROFILE_PRESETS.get(normalize_profile_id(profile_id), {}))


def profile_combo_index(profile_id: Optional[str]) -> int:
    pid = normalize_profile_id(profile_id)
    try:
        return PROFILE_IDS.index(pid)
    except ValueError:
        return PROFILE_IDS.index(PROFILE_CUSTOM)


def _normalize_compare_value(key: str, value: Any) -> Any:
    if key in (
        "album_track_title_marquee",
        "image_viewer_auto_particle_guard",
        "image_viewer_auto_fps_guard",
        "image_viewer_progress_ring_motion",
        "image_viewer_fullscreen_blurred_letterbox",
        "image_viewer_autohide_fade_when_focused",
        "image_viewer_transparent_ui",
        "bandcamp_hq_art_in_viewer_and_lightboxes",
    ):
        return bool(value)
    if key in (
        "image_viewer_viz_fps",
        "image_viewer_particle_max_count",
        "image_viewer_particle_count",
    ):
        try:
            return int(value)
        except (TypeError, ValueError):
            return 0
    if isinstance(value, str):
        return value.strip().lower()
    return value


def settings_match_profile(settings: Optional[dict], profile_id: str) -> bool:
    preset = _PROFILE_PRESETS.get(profile_id)
    if not preset or not settings:
        return False
    for key, expected in preset.items():
        if _normalize_compare_value(key, settings.get(key)) != _normalize_compare_value(key, expected):
            return False
    return True


def infer_performance_profile(settings: Optional[dict]) -> str:
    if not settings:
        return PROFILE_BALANCED
    for pid in (PROFILE_BATTERY, PROFILE_BALANCED, PROFILE_QUALITY):
        if settings_match_profile(settings, pid):
            return pid
    return PROFILE_CUSTOM


def ensure_performance_profile_key(settings: dict) -> str:
    if "performance_profile" not in settings:
        settings["performance_profile"] = infer_performance_profile(settings)
    else:
        settings["performance_profile"] = normalize_profile_id(settings.get("performance_profile"))
    return settings["performance_profile"]


def apply_profile_to_settings(settings: dict, profile_id: str) -> dict:
    pid = normalize_profile_id(profile_id)
    if pid == PROFILE_CUSTOM:
        settings["performance_profile"] = PROFILE_CUSTOM
        return settings
    preset = profile_preset(pid)
    if not preset:
        settings["performance_profile"] = PROFILE_CUSTOM
        return settings
    settings.update(preset)
    settings["performance_profile"] = pid
    return settings


def mark_settings_custom_if_diverged(settings: dict) -> str:
    pid = normalize_profile_id(settings.get("performance_profile"))
    if pid == PROFILE_CUSTOM:
        return PROFILE_CUSTOM
    if settings_match_profile(settings, pid):
        return pid
    settings["performance_profile"] = PROFILE_CUSTOM
    return PROFILE_CUSTOM


def persist_settings_dict(settings_file: Path, settings: dict) -> bool:
    try:
        settings_file.parent.mkdir(parents=True, exist_ok=True)
        with open(settings_file, "w", encoding="utf-8") as f:
            json.dump(settings, f, indent=2, ensure_ascii=False)
        return True
    except Exception:
        logger.debug("Failed to persist performance profile settings", exc_info=True)
        return False


def apply_runtime_effects(win, *, refresh_hq_art: bool = True) -> None:
    """Apply in-memory performance-related settings to live widgets."""
    settings = getattr(win, "settings", None) or {}

    hq_before = bool(settings.get("bandcamp_hq_art_in_viewer_and_lightboxes", True))
    if refresh_hq_art:
        if hq_before and not settings.get("bandcamp_hq_art_in_viewer_and_lightboxes", True):
            if hasattr(win, "_clear_hq_cover_art_cache"):
                try:
                    win._clear_hq_cover_art_cache()
                except Exception:
                    pass
        elif not hq_before and settings.get("bandcamp_hq_art_in_viewer_and_lightboxes", True):
            if hasattr(win, "_maybe_refresh_hq_album_art"):
                try:
                    win._maybe_refresh_hq_album_art(immediate=True)
                except Exception:
                    pass

    if hasattr(win, "_apply_mini_micro_player_background_mode"):
        try:
            win._apply_mini_micro_player_background_mode()
        except Exception:
            pass

    for widget_attr in ("regular_player_widget", "mini_player_widget", "micro_player_widget"):
        w = getattr(win, widget_attr, None)
        if w and hasattr(w, "_sync_progress_effect_from_settings"):
            try:
                w._sync_progress_effect_from_settings(force_refresh=True)
            except Exception:
                pass

    nano = getattr(win, "nano_player_window", None)
    if nano and hasattr(nano, "_sync_progress_effect_from_settings"):
        try:
            nano._sync_progress_effect_from_settings(force_refresh=True)
        except Exception:
            pass
    if nano and hasattr(nano, "_sync_nano_autohide_prefs_from_settings"):
        try:
            nano._sync_nano_autohide_prefs_from_settings()
        except Exception:
            pass

    if hasattr(win, "_apply_title_marquee_setting"):
        try:
            win._apply_title_marquee_setting()
        except Exception:
            pass

    if hasattr(win, "apply_chrome_style_changed"):
        try:
            win.apply_chrome_style_changed()
        except Exception:
            pass

    iv_bg = str(settings.get("image_viewer_ui_background") or "").strip().lower()
    if iv_bg:
        settings["image_viewer_transparent_ui"] = iv_bg != IMAGE_VIEWER_UI_BG_SOLID
        if hasattr(win, "get_image_viewer_ui_background_mode"):
            try:
                if win.get_image_viewer_ui_background_mode() != iv_bg:
                    win.settings["image_viewer_ui_background"] = iv_bg
                    win.settings["image_viewer_transparent_ui"] = iv_bg != IMAGE_VIEWER_UI_BG_SOLID
                    ctrl = getattr(win, "_iv_chrome_blur_controller", None)
                    if ctrl is not None:
                        ctrl.on_mode_changed()
                    ctrls = getattr(win, "_image_viewer_controls", None) or {}
                    fn = ctrls.get("schedule_iv_chrome_repaint")
                    if callable(fn):
                        fn()
            except Exception:
                pass

    ctrls = getattr(win, "_image_viewer_controls", None) or {}
    set_atm = ctrls.get("set_atmosphere")
    if callable(set_atm):
        try:
            engine = str(settings.get("image_viewer_atmosphere_engine") or "classic").strip().lower()
            mode = str(settings.get("image_viewer_atmosphere_mode") or "none").strip().lower()
            set_atm(engine, mode, save=False)
        except Exception:
            pass
    restart_viz = ctrls.get("restart_viz_timer")
    if callable(restart_viz):
        try:
            restart_viz()
        except Exception:
            pass
    update_viz = ctrls.get("update_viz")
    if callable(update_viz):
        try:
            update_viz()
        except Exception:
            pass
