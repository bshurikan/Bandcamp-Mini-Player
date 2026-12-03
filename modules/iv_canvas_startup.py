"""IV canvas subprocess startup — production defaults are baked into code.

Bisect / dev overrides (optional):
  ``BANDCAMP_IV_STARTUP_STEP`` env or ``image_viewer_canvas_startup_step`` in settings.json
  (default safe step 2 when unset).

  Optional experimental steps 3–6 via individual settings keys or env (see below).

  ``BANDCAMP_IV_CANVAS_DEBUG`` / ``image_viewer_canvas_subprocess_debug`` for chrome_only/canvas_only.

  ``BANDCAMP_IV_CHROME_DRAG_COALESCE`` / ``image_viewer_canvas_chrome_drag_coalesce`` to disable
  strip-drag IPC coalesce (default ON).

  ``BANDCAMP_IV_CHROME_DRAG_WIN32`` / ``image_viewer_canvas_chrome_drag_win32`` to disable Win32
  HWND drag (default ON on Windows).

**Safe cumulative steps (0–2):**

  0  Baseline (reverted behavior)
  1  Subprocess spawn fix (``-m modules.iv_canvas_main``, project-root cwd)
  2  Subprocess listen-first + deferred surface init + deferred shader probe (default)

**Always-on cold-start wins (not stepped):**

  Slim cover — ``modules.iv_canvas_cover.IvCanvasCover`` in the subprocess instead of
  ``modules.widgets.ZoomableImageViewer`` (avoids importing the heavy widgets stack).

  Idle prewarm — after app startup settles, spawn a hidden canvas worker when
  ``image_viewer_canvas_subprocess`` is on (default). First IV open claims it.
  Disable with ``image_viewer_canvas_prewarm: false`` or
  ``BANDCAMP_IV_CANVAS_PREWARM=0``.

  Warm pool — on IV close, park the ready worker (``standby`` IPC) instead of
  killing it; the next open reclaims the same process. Uses the same prewarm toggle.

**Experimental (individual toggles):**

  3  ``image_viewer_canvas_startup_deferred_hole`` — hole only after IPC ready (opt-in)
  4  ``image_viewer_canvas_startup_jpeg_cover`` — JPEG cover IPC quality 92 (**default ON**;
     set ``false`` / ``BANDCAMP_IV_STARTUP_JPEG_COVER=0`` to force PNG encode)
  5  ``image_viewer_canvas_startup_connect_patience`` — 100×800ms connect retries (opt-in)
  6  ``image_viewer_canvas_startup_opacity_failsafe_8s`` — 8s opacity failsafe (opt-in)

  Note: an earlier bisect flagged steps 3–5; JPEG (4) is being re-validated as default.
"""

from __future__ import annotations

import json
import logging
import os
import sys
from pathlib import Path
from typing import Optional

logger = logging.getLogger("bandcamp.iv_canvas")

_SETTINGS_KEY = "image_viewer_canvas_startup_step"
_SAFE_MAX = 2

_OPTIONAL_KEYS = {
    3: "image_viewer_canvas_startup_deferred_hole",
    4: "image_viewer_canvas_startup_jpeg_cover",
    5: "image_viewer_canvas_startup_connect_patience",
    6: "image_viewer_canvas_startup_opacity_failsafe_8s",
}

_OPTIONAL_ENV = {
    3: "BANDCAMP_IV_STARTUP_DEFERRED_HOLE",
    4: "BANDCAMP_IV_STARTUP_JPEG_COVER",
    5: "BANDCAMP_IV_STARTUP_CONNECT_PATIENCE",
    6: "BANDCAMP_IV_STARTUP_OPACITY_FAILSAFE_8S",
}

_STEP_LABELS = {
    1: "spawn_fix",
    2: "deferred_subprocess_init",
    3: "deferred_hole",
    4: "jpeg_cover_ipc",
    5: "connect_patience",
    6: "opacity_failsafe_8s",
}

_CHROME_DRAG_KEY = "image_viewer_canvas_chrome_drag_coalesce"
_CHROME_DRAG_ENV = "BANDCAMP_IV_CHROME_DRAG_COALESCE"
_CHROME_DRAG_WIN32_KEY = "image_viewer_canvas_chrome_drag_win32"
_CHROME_DRAG_WIN32_ENV = "BANDCAMP_IV_CHROME_DRAG_WIN32"
_PREWARM_KEY = "image_viewer_canvas_prewarm"
_PREWARM_ENV = "BANDCAMP_IV_CANVAS_PREWARM"


def iv_canvas_settings_json_path() -> Path:
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent / "settings.json"
    return Path(__file__).resolve().parent.parent / "settings.json"


def _load_settings_json() -> dict:
    path = iv_canvas_settings_json_path()
    if not path.is_file():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def _clamp_safe_step(value: int) -> int:
    return max(0, min(_SAFE_MAX, int(value)))


def _clamp_optional_step(value: int) -> int:
    return max(3, min(6, int(value)))


def _raw_startup_step_value() -> Optional[int]:
    env = os.environ.get("BANDCAMP_IV_STARTUP_STEP")
    if env is not None:
        raw = str(env).strip()
        if raw:
            try:
                return int(raw)
            except ValueError:
                pass
    data = _load_settings_json()
    if _SETTINGS_KEY in data:
        try:
            return int(data[_SETTINGS_KEY])
        except (TypeError, ValueError):
            pass
    return None


def _legacy_cumulative_optional_max() -> Optional[int]:
    """Old bisect mode: startup_step 3–6 enabled optional steps cumulatively."""
    raw = _raw_startup_step_value()
    if raw is not None and raw > _SAFE_MAX:
        return _clamp_optional_step(raw)
    return None


def iv_canvas_startup_max_step() -> int:
    raw = _raw_startup_step_value()
    if raw is not None:
        return _clamp_safe_step(raw)
    return 2


def iv_canvas_startup_step_source() -> str:
    env = os.environ.get("BANDCAMP_IV_STARTUP_STEP")
    if env is not None and str(env).strip():
        try:
            int(str(env).strip())
            return "env"
        except ValueError:
            pass
    data = _load_settings_json()
    if _SETTINGS_KEY in data:
        return "settings.json"
    return "default"


def _truthy(value) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return value != 0
    return str(value or "").strip().lower() in ("1", "true", "yes", "on")


def _optional_flag_from_settings(step: int) -> Optional[bool]:
    key = _OPTIONAL_KEYS.get(step)
    if not key:
        return None
    data = _load_settings_json()
    if key not in data:
        return None
    return _truthy(data[key])


def _optional_flag_from_env(step: int) -> Optional[bool]:
    key = _OPTIONAL_ENV.get(step)
    if not key:
        return None
    raw = os.environ.get(key)
    if raw is None or not str(raw).strip():
        return None
    return _truthy(raw)


def iv_canvas_startup_step_enabled(step: int) -> bool:
    step = int(step)
    if step <= 0:
        return False
    if step <= _SAFE_MAX:
        return iv_canvas_startup_max_step() >= step
    env_flag = _optional_flag_from_env(step)
    if env_flag is not None:
        return env_flag
    settings_flag = _optional_flag_from_settings(step)
    if settings_flag is not None:
        return settings_flag
    legacy = _legacy_cumulative_optional_max()
    if legacy is not None and step <= legacy:
        return True
    # JPEG cover IPC is a baked production default (opt out via env/settings).
    if step == 4:
        return True
    return False


def iv_canvas_chrome_drag_coalesce_enabled() -> bool:
    raw = os.environ.get(_CHROME_DRAG_ENV)
    if raw is not None and str(raw).strip():
        return _truthy(raw)
    data = _load_settings_json()
    if _CHROME_DRAG_KEY in data:
        return _truthy(data[_CHROME_DRAG_KEY])
    return True


def iv_canvas_chrome_drag_win32_enabled() -> bool:
    raw = os.environ.get(_CHROME_DRAG_WIN32_ENV)
    if raw is not None and str(raw).strip():
        return _truthy(raw)
    data = _load_settings_json()
    if _CHROME_DRAG_WIN32_KEY in data:
        return _truthy(data[_CHROME_DRAG_WIN32_KEY])
    return sys.platform == "win32"


def iv_canvas_chrome_strip_drag_enabled() -> bool:
    return iv_canvas_chrome_drag_coalesce_enabled() or iv_canvas_chrome_drag_win32_enabled()


def iv_canvas_prewarm_enabled(settings: Optional[dict] = None) -> bool:
    """Idle canvas worker spawn after startup (first-IV open claim). Default on."""
    raw = os.environ.get(_PREWARM_ENV)
    if raw is not None and str(raw).strip():
        return _truthy(raw)
    if isinstance(settings, dict) and _PREWARM_KEY in settings:
        return _truthy(settings.get(_PREWARM_KEY))
    data = _load_settings_json()
    if _PREWARM_KEY in data:
        return _truthy(data[_PREWARM_KEY])
    return True


def _active_step_labels() -> list[str]:
    labels: list[str] = []
    for n in range(1, _SAFE_MAX + 1):
        if iv_canvas_startup_step_enabled(n):
            labels.append(_STEP_LABELS[n])
    for n in range(3, 7):
        if iv_canvas_startup_step_enabled(n):
            labels.append(_STEP_LABELS[n])
    return labels


def log_iv_canvas_startup_steps(*, context: str = "main") -> None:
    source = iv_canvas_startup_step_source()
    active = _active_step_labels()
    legacy = _legacy_cumulative_optional_max()
    if legacy is not None:
        logger.info(
            "IV canvas startup (%s): safe_step=%s optional_legacy_through=%s from %s -> %s",
            context,
            iv_canvas_startup_max_step(),
            legacy,
            source,
            ", ".join(active) if active else "none",
        )
    elif not active:
        logger.info("IV canvas startup (%s): baseline (from %s)", context, source)
    else:
        logger.info(
            "IV canvas startup (%s): safe_step=%s from %s -> %s",
            context,
            iv_canvas_startup_max_step(),
            source,
            ", ".join(active),
        )
    if iv_canvas_chrome_drag_coalesce_enabled():
        logger.info("IV canvas chrome drag coalesce: ON (%s)", context)
    if iv_canvas_chrome_drag_win32_enabled():
        logger.info("IV canvas chrome drag win32: ON (%s)", context)
    if iv_canvas_prewarm_enabled():
        logger.info("IV canvas idle prewarm: ON (%s)", context)


def strip_baked_iv_canvas_settings(settings: dict) -> dict:
    """Remove IV canvas keys that match baked-in production defaults."""
    if not isinstance(settings, dict):
        return settings
    try:
        step = settings.get(_SETTINGS_KEY)
        if step is not None and int(step) == 2:
            settings.pop(_SETTINGS_KEY, None)
    except (TypeError, ValueError):
        pass
    if _truthy(settings.get(_CHROME_DRAG_KEY)):
        settings.pop(_CHROME_DRAG_KEY, None)
    jpeg_key = _OPTIONAL_KEYS[4]
    if jpeg_key in settings and _truthy(settings.get(jpeg_key)):
        settings.pop(jpeg_key, None)
    win32_val = settings.get(_CHROME_DRAG_WIN32_KEY)
    if win32_val is not None and _truthy(win32_val) == (sys.platform == "win32"):
        settings.pop(_CHROME_DRAG_WIN32_KEY, None)
    debug = str(settings.get("image_viewer_canvas_subprocess_debug", "off") or "off").strip().lower()
    if debug in ("", "off"):
        settings.pop("image_viewer_canvas_subprocess_debug", None)
    return settings
