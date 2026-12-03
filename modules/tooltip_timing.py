"""Global tooltip show delay (time before a tooltip appears on hover)."""

from __future__ import annotations

from PySide6.QtWidgets import QApplication, QStyle

SETTING_KEY = "tooltip_show_delay_ms"
TOOLTIP_DELAY_APP_PROP = "BandcampPlayer_tooltip_show_delay_ms"

SLIDER_STEP_MS = 50
SLIDER_MAX = 60  # 0–3000 ms
TOOLTIP_SHOW_DELAY_MAX_MS = SLIDER_MAX * SLIDER_STEP_MS
TOOLTIP_SHOW_DELAY_DEFAULT_MS = 500


def tooltip_show_delay_default_ms() -> int:
    """Default for new installs and the Settings Default button."""
    return TOOLTIP_SHOW_DELAY_DEFAULT_MS


def ms_to_slider(ms: int) -> int:
    return max(0, min(SLIDER_MAX, int(round(ms / SLIDER_STEP_MS))))


def slider_to_ms(value: int) -> int:
    return max(0, min(TOOLTIP_SHOW_DELAY_MAX_MS, int(value) * SLIDER_STEP_MS))


def tooltip_delay_label(ms: int) -> str:
    if ms <= 0:
        return "Instant"
    if ms < 1000:
        return f"{ms} ms"
    return f"{ms / 1000:.1f} s"


def resolve_tooltip_show_delay_ms(settings) -> int:
    if settings and SETTING_KEY in settings:
        try:
            return max(0, min(TOOLTIP_SHOW_DELAY_MAX_MS, int(settings[SETTING_KEY])))
        except (TypeError, ValueError):
            pass
    return tooltip_show_delay_default_ms()


def apply_tooltip_show_delay(host=None) -> None:
    """Push resolved delay onto QApplication for MenuIconTintStyle.styleHint."""
    app = QApplication.instance()
    if app is None:
        return
    settings = getattr(host, "settings", None) if host is not None else None
    if settings is None and host is None:
        settings = {}
    ms = resolve_tooltip_show_delay_ms(settings)
    app.setProperty(TOOLTIP_DELAY_APP_PROP, ms)


def style_hint_tooltip_wakeup_ms() -> int | None:
    """Value for MenuIconTintStyle.styleHint, or None to use base style."""
    app = QApplication.instance()
    if app is None:
        return None
    v = app.property(TOOLTIP_DELAY_APP_PROP)
    if v is None:
        return None
    try:
        return max(0, min(TOOLTIP_SHOW_DELAY_MAX_MS, int(v)))
    except (TypeError, ValueError):
        return None


def style_hint_tooltip_timing(hint: QStyle.StyleHint) -> int | None:
    """Override wake/fall-asleep hints so every hover uses the user's delay.

    Qt uses a short 20 ms wake delay while SH_ToolTip_FallAsleepDelay is active
    (default 2000 ms after each tooltip). Setting fall-asleep to 0 ends that window
    immediately so the next widget gets the full wake-up delay again.
    """
    ms = style_hint_tooltip_wakeup_ms()
    if ms is None:
        return None
    if hint == QStyle.StyleHint.SH_ToolTip_WakeUpDelay:
        return ms
    if hint == QStyle.StyleHint.SH_ToolTip_FallAsleepDelay:
        return 0
    return None
