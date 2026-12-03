"""Bandcamp in-app login hardening (CAPTCHA experiments).

Settings key ``login_captcha_hardening``:
  - ``off`` — legacy login (hardcoded Chrome/120 UA, DOM poll, full profile scripts)
  - ``A``   — Bundle A: aligned UA + Client Hints + auth-only WebGL/zoom/canvas
  - ``AB``  — (experimental) Bundle A + B: pause profile scripts, cookie-store poll

``login_zoom_factor`` (optional, default ``0.75``): WebEngine zoom during login when
Bundle A is active. Matches the player’s usual 75% zoom so the login form fits the window.

``login_allow_fraud_recaptcha`` (optional, default ``on``): interceptor — allow
reCAPTCHA Enterprise on album/track pages so ``fraud_js`` can complete before login. See
``modules/interceptor.py``; restart required.
"""
from __future__ import annotations

import logging
import sys
from dataclasses import dataclass
from typing import Callable, Optional

from PySide6.QtCore import QTimer, QUrl
from PySide6.QtWebEngineCore import QWebEngineSettings

logger = logging.getLogger(__name__)

VALID_MODES = frozenset({"off", "A", "AB"})
LOGIN_PROFILE_SCRIPT_NAMES = frozenset(
    {
        "BandcampPlayerVolumeEarly",
        "BandcampPlayLimitBypass",
        "BandcampCookieAccept",
    }
)

LEGACY_DESKTOP_LOGIN_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
)

_MOBILE_PLAYER_UA = (
    "Mozilla/5.0 (iPhone; CPU iPhone OS 14_0 like Mac OS X) "
    "AppleWebKit/605.1.15 (KHTML, like Gecko) Version/14.0 Mobile/15E148 Safari/604.1"
)


def normalize_login_captcha_hardening_mode(settings: dict) -> str:
    raw = str((settings or {}).get("login_captcha_hardening", "A") or "A").strip()
    upper = raw.upper().replace(" ", "").replace("_", "").replace("-", "")
    if upper in ("OFF", "0", "FALSE", "NO"):
        return "off"
    if upper in ("AB", "A+B", "APLUSB", "BUNDLEAB", "BUNDLEB"):
        return "AB"
    if upper in ("A", "BUNDLEA"):
        return "A"
    if raw.lower() == "off":
        return "off"
    logger.warning(
        "[Login] Unrecognized login_captcha_hardening=%r; using A (valid: off, A, AB)",
        raw,
    )
    return "A"


def bundle_a_enabled(mode: str) -> bool:
    return mode in ("A", "AB")


def bundle_b_enabled(mode: str) -> bool:
    return mode == "AB"


def login_auth_zoom_factor(settings: dict) -> float:
    """Zoom factor for the login WebView when Bundle A is active (default 0.75)."""
    try:
        raw = (settings or {}).get("login_zoom_factor")
        if raw is None:
            return 0.75
        zoom = float(raw)
        return max(0.5, min(1.25, zoom))
    except Exception:
        return 0.75


def chromium_version_string() -> str:
    try:
        from PySide6.QtWebEngineCore import qWebEngineChromiumVersion

        ver = str(qWebEngineChromiumVersion() or "").strip()
        if ver:
            return ver
    except Exception:
        pass
    return "120.0.0.0"


def build_desktop_login_user_agent(chromium_version: Optional[str] = None) -> str:
    ver = (chromium_version or chromium_version_string()).strip()
    if sys.platform == "darwin":
        platform_token = "Macintosh; Intel Mac OS X 10_15_7"
    elif sys.platform == "win32":
        platform_token = "Windows NT 10.0; Win64; x64"
    else:
        platform_token = "X11; Linux x86_64"
    return (
        f"Mozilla/5.0 ({platform_token}) "
        f"AppleWebKit/537.36 (KHTML, like Gecko) "
        f"Chrome/{ver} Safari/537.36"
    )


def _web_attr(name: str):
    return getattr(QWebEngineSettings.WebAttribute, name, None)


def _read_web_attr(settings: QWebEngineSettings, attr_name: str) -> Optional[bool]:
    attr = _web_attr(attr_name)
    if attr is None:
        return None
    try:
        return bool(settings.testAttribute(attr))
    except Exception:
        return None


def _set_web_attr(settings: QWebEngineSettings, attr_name: str, value: bool) -> None:
    attr = _web_attr(attr_name)
    if attr is None:
        return
    try:
        settings.setAttribute(attr, bool(value))
    except Exception:
        pass


@dataclass
class LoginAuthSnapshot:
    zoom_factor: float = 1.0
    webgl_enabled: Optional[bool] = None
    canvas_readback_enabled: Optional[bool] = None
    accelerated_2d_canvas_enabled: Optional[bool] = None


def apply_desktop_login_client_hints(profile, chromium_version: Optional[str] = None) -> None:
    ver = (chromium_version or chromium_version_string()).strip()
    try:
        hints = profile.clientHints()
    except AttributeError:
        return
    except Exception as exc:
        logger.debug("[Login] clientHints unavailable: %s", exc)
        return
    try:
        hints.setIsMobile(False)
        hints.setFullVersion(ver)
        if sys.platform == "win32":
            hints.setPlatform("Windows")
            hints.setPlatformVersion("15.0.0")
            hints.setArch("x86")
            hints.setBitness("64")
        elif sys.platform == "darwin":
            hints.setPlatform("macOS")
            hints.setPlatformVersion("14.0.0")
            hints.setArch("arm")
            hints.setBitness("64")
        else:
            hints.setPlatform("Linux")
            hints.setPlatformVersion("6.0.0")
            hints.setArch("x86")
            hints.setBitness("64")
        if hasattr(hints, "setFullVersionList"):
            try:
                hints.setFullVersionList(
                    {
                        "Chromium": ver,
                        "Google Chrome": ver,
                        "Not_A Brand": "24.0.0.0",
                    }
                )
            except Exception:
                pass
    except Exception as exc:
        logger.debug("[Login] Could not apply desktop client hints: %s", exc)


def restore_player_client_hints(profile) -> None:
    try:
        hints = profile.clientHints()
    except AttributeError:
        return
    except Exception:
        return
    try:
        hints.resetAll()
        hints.setIsMobile(True)
    except Exception as exc:
        logger.debug("[Login] Could not restore mobile client hints: %s", exc)


def apply_login_bundle_a(
    profile,
    page_settings: QWebEngineSettings,
    web_view,
    *,
    chromium_version: Optional[str] = None,
    login_zoom_factor: float = 0.75,
) -> LoginAuthSnapshot:
    ver = chromium_version or chromium_version_string()
    profile.setHttpUserAgent(build_desktop_login_user_agent(ver))
    apply_desktop_login_client_hints(profile, ver)

    snap = LoginAuthSnapshot(zoom_factor=float(web_view.zoomFactor() or 0.75))
    snap.webgl_enabled = _read_web_attr(page_settings, "WebGLEnabled")
    snap.canvas_readback_enabled = _read_web_attr(page_settings, "ReadingFromCanvasEnabled")
    snap.accelerated_2d_canvas_enabled = _read_web_attr(page_settings, "Accelerated2dCanvasEnabled")

    auth_zoom = max(0.5, min(1.25, float(login_zoom_factor or 0.75)))
    try:
        web_view.setZoomFactor(auth_zoom)
    except Exception:
        pass
    _set_web_attr(page_settings, "WebGLEnabled", True)
    _set_web_attr(page_settings, "ReadingFromCanvasEnabled", True)
    _set_web_attr(page_settings, "Accelerated2dCanvasEnabled", True)
    logger.info("[Login] Bundle A applied (Chromium %s, zoom=%s, WebGL on)", ver, auth_zoom)
    return snap


def restore_login_bundle_a(
    profile,
    page_settings: QWebEngineSettings,
    web_view,
    snapshot: LoginAuthSnapshot,
) -> None:
    try:
        web_view.setZoomFactor(float(snapshot.zoom_factor or 0.75))
    except Exception:
        pass
    if snapshot.webgl_enabled is not None:
        _set_web_attr(page_settings, "WebGLEnabled", snapshot.webgl_enabled)
    if snapshot.canvas_readback_enabled is not None:
        _set_web_attr(page_settings, "ReadingFromCanvasEnabled", snapshot.canvas_readback_enabled)
    if snapshot.accelerated_2d_canvas_enabled is not None:
        _set_web_attr(page_settings, "Accelerated2dCanvasEnabled", snapshot.accelerated_2d_canvas_enabled)
    restore_player_client_hints(profile)
    logger.info("[Login] Bundle A auth profile settings restored")


def mobile_player_user_agent() -> str:
    return _MOBILE_PLAYER_UA


def remove_login_profile_scripts(profile, script_names=frozenset(LOGIN_PROFILE_SCRIPT_NAMES)) -> list[str]:
    removed: list[str] = []
    try:
        collection = profile.scripts()
        for existing in list(collection.toList()):
            name = existing.name()
            if name in script_names:
                collection.remove(existing)
                removed.append(name)
    except Exception as exc:
        logger.debug("[Login] Could not pause profile scripts: %s", exc)
    if removed:
        logger.info("[Login] Paused profile scripts for auth page: %s", ", ".join(removed))
    return removed


def _qnetwork_cookie_name_value(cookie) -> tuple[str, str]:
    try:
        from modules.playlist import _fan_qnetwork_cookie_field_bytes

        nb = cookie.name()
        vb = cookie.value()
        n = _fan_qnetwork_cookie_field_bytes(nb).decode("latin-1", errors="replace") if nb is not None else ""
        v = _fan_qnetwork_cookie_field_bytes(vb).decode("latin-1", errors="replace") if vb is not None else ""
        return n, v
    except Exception:
        return "", ""


def bandcamp_js_logged_in_from_cookies(cookies) -> bool:
    for c in cookies or []:
        name, value = _qnetwork_cookie_name_value(c)
        if name == "js_logged_in" and value == "1":
            return True
    return False


def fetch_bandcamp_cookies_sync(profile, wait_ms: int = 1500) -> list:
    try:
        from modules.playlist import _fan_get_cookies_for_url_sync

        store = profile.cookieStore()
        return _fan_get_cookies_for_url_sync(store, QUrl("https://bandcamp.com/"), wait_ms)
    except Exception:
        return []


class LoginCookieSuccessPoller:
    """Watch profile cookie jar for ``js_logged_in=1`` (Kamp-style), with URL-based cancel."""

    def __init__(
        self,
        *,
        parent,
        profile,
        web_view,
        on_success: Callable[[], None],
        on_cancel: Callable[[], None],
        url_looks_like_post_login_redirect: Callable[[str], bool],
        max_polls: int = 150,
        interval_ms: int = 1000,
    ) -> None:
        self._parent = parent
        self._profile = profile
        self._web_view = web_view
        self._on_success = on_success
        self._on_cancel = on_cancel
        self._url_redirect = url_looks_like_post_login_redirect
        self._max_polls = max_polls
        self._interval_ms = interval_ms
        self._poll_count = 0
        self._saw_post_login_redirect = False
        self._timer: Optional[QTimer] = None
        self._cookie_conn = None

    def start(self) -> None:
        self.stop()
        self._poll_count = 0
        self._saw_post_login_redirect = False
        store = self._profile.cookieStore()
        try:
            self._cookie_conn = lambda _cookie: self._check_now()
            store.cookieAdded.connect(self._cookie_conn)
        except Exception:
            self._cookie_conn = None
        self._timer = QTimer(self._parent)
        self._timer.timeout.connect(self._tick)
        self._timer.start(self._interval_ms)
        self._tick()

    def stop(self) -> None:
        if self._timer is not None:
            try:
                self._timer.stop()
            except Exception:
                pass
            self._timer = None
        if self._cookie_conn is not None:
            try:
                self._profile.cookieStore().cookieAdded.disconnect(self._cookie_conn)
            except Exception:
                pass
            self._cookie_conn = None

    def _current_url(self) -> str:
        try:
            return (self._web_view.url().toString() or "").strip()
        except Exception:
            return ""

    def _mark_post_login_redirect(self) -> None:
        self._saw_post_login_redirect = True
        try:
            setattr(self._parent, "_login_saw_post_login_redirect", True)
        except Exception:
            pass

    def _tick(self) -> None:
        self._poll_count += 1
        if self._poll_count > self._max_polls:
            self.stop()
            if self._saw_post_login_redirect:
                self._on_success()
            else:
                self._on_cancel()
            return
        self._check_now()

    def _check_now(self) -> None:
        cookies = fetch_bandcamp_cookies_sync(self._profile, wait_ms=400)
        if bandcamp_js_logged_in_from_cookies(cookies):
            self.stop()
            self._on_success()
            return
        url = self._current_url().lower()
        if "login_confirmed" in url:
            self.stop()
            self._on_success()
            return
        if "bandcamp.com/login" in url:
            return
        if self._url_redirect(self._current_url()):
            self._mark_post_login_redirect()
            self.stop()
            self._on_success()
            return
        if self._saw_post_login_redirect:
            # Post-login navigation (e.g. discover) — wait for js_logged_in cookie or poll timeout.
            return
        if url and "bandcamp.com" in url:
            self.stop()
            self._on_cancel()
