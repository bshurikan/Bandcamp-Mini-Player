"""Bandcamp URL request interceptor for WebEngine. Requires PySide6.
Blocks analytics, tracking, third-party scripts/iframes/media, and non-essential resources
to reduce memory and improve load; player only needs Bandcamp/bcbits resources.

Optional first-party RAM toggles (Settings > Advanced, ``interceptor_fp_*`` keys): block
images, fonts, prefetch, favicon/ping, and/or disable ``AutoLoadImages`` independently.
Legacy ``interceptor_player_only_test`` enables all of them when granular keys are absent.

Optional ``block_sales_feed`` (Settings > Advanced): blocks first-party Bandcamp
recent-sales feed polling endpoints (XHR/fetch/websocket) to reduce long-session
memory churn; requires app restart.

Note: Not all image bytes go through as ResourceType.Image (XHR/blob, cache, CDNs with odd paths).
The main window also sets ``AutoLoadImages=False`` when this mode is on (see player_window).

The player webview uses Bandcamp's **mobile** site (m.bandcamp.com); sales-feed endpoints may differ
from desktop. When tuning heuristics, use DevTools → Network and share blocked or missed URLs.

Third-party policy (memory-first): telemetry and payment SDKs are blocked on album pages. On
``bandcamp.com/login`` and ``/logout``, Sentry/GTM/reCAPTCHA/googleapis are allowed so auth works;
Stripe stays blocked. reCAPTCHA off-login uses ``firstPartyUrl`` when ``initiator()`` is empty.

Optional ``login_allow_fraud_recaptcha`` (Settings > Advanced, default off, restart required): when on,
also allow reCAPTCHA Enterprise on ``*.bandcamp.com`` album/track pages so Bandcamp ``fraud_js`` can
finish (invisible warmup before in-app login). Off restores blocking on album pages (lower RAM).

In-app purchases are not supported."""
import logging
import re
from dataclasses import dataclass
from typing import Any, Mapping
from urllib.parse import urlparse

from PySide6.QtWebEngineCore import QWebEngineUrlRequestInterceptor, QWebEngineUrlRequestInfo

from modules.utils import is_bandcamp_first_party_request_url

logger = logging.getLogger(__name__)

# Granular first-party RAM savings (Settings > Advanced). Each requires app restart.
PLAYER_ONLY_FP_SETTING_KEYS = (
    "interceptor_fp_disable_auto_load_images",
    "interceptor_fp_block_image_urls",
    "interceptor_fp_block_image_resource_type",
    "interceptor_fp_block_fonts",
    "interceptor_fp_block_prefetch",
    "interceptor_fp_block_favicon_ping",
)

# Tested on current Bandcamp mobile pages (2026): keep AutoLoadImages on and do not block
# first-party Image resource type; other first-party blocks are OK for playback/metadata.
PLAYER_ONLY_FP_BANDCAMP_SAFE: dict[str, bool] = {
    "interceptor_fp_disable_auto_load_images": False,
    "interceptor_fp_block_image_urls": True,
    "interceptor_fp_block_image_resource_type": False,
    "interceptor_fp_block_fonts": True,
    "interceptor_fp_block_prefetch": True,
    "interceptor_fp_block_favicon_ping": True,
}


@dataclass(frozen=True)
class PlayerOnlyFirstPartyFlags:
    """Resolved first-party RAM settings for interceptor + AutoLoadImages."""

    disable_auto_load_images: bool = False
    block_image_urls: bool = False
    block_image_resource_type: bool = False
    block_fonts: bool = False
    block_prefetch: bool = False
    block_favicon_ping: bool = False

    @property
    def any_interceptor_block(self) -> bool:
        return (
            self.block_image_urls
            or self.block_image_resource_type
            or self.block_fonts
            or self.block_prefetch
            or self.block_favicon_ping
        )

    @property
    def any_enabled(self) -> bool:
        return self.disable_auto_load_images or self.any_interceptor_block


def _player_only_fp_key_present(settings: Mapping[str, Any]) -> bool:
    return any(k in settings for k in PLAYER_ONLY_FP_SETTING_KEYS)


def apply_player_only_fp_bandcamp_safe_to_settings(settings: dict) -> None:
    """Apply the tested Bandcamp-safe first-party RAM preset."""
    if not isinstance(settings, dict):
        return
    for key, value in PLAYER_ONLY_FP_BANDCAMP_SAFE.items():
        settings[key] = bool(value)
    sync_legacy_player_only_master(settings)


def player_only_fp_is_bandcamp_safe(settings: Mapping[str, Any]) -> bool:
    return all(
        _player_only_fp_setting_bool(settings, key)
        == bool(PLAYER_ONLY_FP_BANDCAMP_SAFE.get(key, False))
        for key in PLAYER_ONLY_FP_SETTING_KEYS
    )


def migrate_player_only_settings(settings: dict) -> None:
    """Expand legacy ``interceptor_player_only_test`` into granular keys once."""
    if not isinstance(settings, dict):
        return
    if _player_only_fp_key_present(settings):
        return
    legacy = settings.get("interceptor_player_only_test")
    if legacy is None:
        return
    if bool(legacy):
        apply_player_only_fp_bandcamp_safe_to_settings(settings)
    else:
        for key in PLAYER_ONLY_FP_SETTING_KEYS:
            settings[key] = False
        sync_legacy_player_only_master(settings)


def apply_player_only_fp_setting_defaults(settings: dict) -> None:
    """Default granular first-party flags to the Bandcamp-safe preset when unset."""
    if not isinstance(settings, dict):
        return
    migrate_player_only_settings(settings)
    for key in PLAYER_ONLY_FP_SETTING_KEYS:
        if key not in settings:
            settings[key] = bool(PLAYER_ONLY_FP_BANDCAMP_SAFE.get(key, False))
    sync_legacy_player_only_master(settings)


def sync_legacy_player_only_master(settings: dict) -> None:
    """Keep deprecated master key in sync for older builds and quick logging."""
    if not isinstance(settings, dict):
        return
    settings["interceptor_player_only_test"] = player_only_fp_any_enabled(settings)


def player_only_fp_any_enabled(settings: Mapping[str, Any]) -> bool:
    if isinstance(settings, dict):
        migrate_player_only_settings(settings)
    return any(bool(settings.get(k, False)) for k in PLAYER_ONLY_FP_SETTING_KEYS)


def _player_only_fp_setting_bool(settings: Mapping[str, Any], key: str) -> bool:
    if key in settings:
        return bool(settings.get(key))
    return bool(PLAYER_ONLY_FP_BANDCAMP_SAFE.get(key, False))


def player_only_flags_from_settings(settings: Mapping[str, Any]) -> PlayerOnlyFirstPartyFlags:
    if isinstance(settings, dict):
        migrate_player_only_settings(settings)
    return PlayerOnlyFirstPartyFlags(
        disable_auto_load_images=_player_only_fp_setting_bool(
            settings, "interceptor_fp_disable_auto_load_images"
        ),
        block_image_urls=_player_only_fp_setting_bool(
            settings, "interceptor_fp_block_image_urls"
        ),
        block_image_resource_type=_player_only_fp_setting_bool(
            settings, "interceptor_fp_block_image_resource_type"
        ),
        block_fonts=_player_only_fp_setting_bool(settings, "interceptor_fp_block_fonts"),
        block_prefetch=_player_only_fp_setting_bool(settings, "interceptor_fp_block_prefetch"),
        block_favicon_ping=_player_only_fp_setting_bool(
            settings, "interceptor_fp_block_favicon_ping"
        ),
    )

# Qt 6 WebEngine uses ResourceTypeMainFrame, ResourceTypeSubFrame, … on the ResourceType enum.
# Older docs/bindings used MainFrame, SubFrame, … — resolve whichever exists.
_RT = QWebEngineUrlRequestInfo.ResourceType


def _rt(*names: str):
    for n in names:
        v = getattr(_RT, n, None)
        if v is not None:
            return v
    return None


# Cached enum values (module load resolves once per process)
_RT_MAIN_FRAME = _rt("ResourceTypeMainFrame", "MainFrame")
_RT_SUB_FRAME = _rt("ResourceTypeSubFrame", "SubFrame")
_RT_STYLESHEET = _rt("ResourceTypeStylesheet", "Stylesheet")
_RT_SCRIPT = _rt("ResourceTypeScript", "Script")
_RT_IMAGE = _rt("ResourceTypeImage", "Image")
_RT_FONT = _rt("ResourceTypeFontResource", "FontResource")
_RT_XHR = _rt("ResourceTypeXhr", "Xhr")
_RT_FETCH = _rt("ResourceTypeFetch", "Fetch")
_RT_MEDIA = _rt("ResourceTypeMedia", "Media")
_RT_PREFETCH = _rt("ResourceTypePrefetch", "Prefetch")
_RT_FAVICON = _rt("ResourceTypeFavicon", "Favicon")
_RT_PING = _rt("ResourceTypePing", "Ping")
_RT_WEBSOCKET = _rt("ResourceTypeWebSocket", "WebSocket")
_RT_WORKER = _rt("ResourceTypeWorker", "Worker")
_RT_SHARED_WORKER = _rt("ResourceTypeSharedWorker", "SharedWorker")
_RT_SERVICE_WORKER = _rt("ResourceTypeServiceWorker", "ServiceWorker")
_RT_OBJECT = _rt("ResourceTypeObject", "Object")
_RT_PLUGIN_RESOURCE = _rt("ResourceTypePluginResource", "PluginResource")

# Third-party URLs to block on every page (telemetry, payments, ads). Login page included.
# reCAPTCHA hosts are *not* listed here — handled by _third_party_recaptcha_policy.
_ALWAYS_BLOCK_SUBSTRINGS = (
    "sentry.io",
    "ingest.sentry",
    "sentry-cdn.com",
    "stripe.com",
    "stripe.network",
    "stripecdn.com",
    "js.stripe",
    "google-analytics.com",
    "googletagmanager.com",
    "doubleclick.net",
    "googlesyndication.com",
    "googleadservices.com",
    "pagead2.googlesyndication",
    "facebook.com",
    "facebook.net",
    "scorecardresearch.com",
    "hotjar.com",
    "segment.io",
    "segment.com",
    "mixpanel.com",
    "fullstory.com",
    "crazyegg.com",
    "clarity.ms",
    "criteo.com",
    "outbrain.com",
    "taboola.com",
    "adsystem.com",
    "ads.taboola",
    "amazon-adsystem.com",
    "reddit.com",
    "redditmedia.com",
    "pinterest.com",
    "tiktok.com",
    "quantserve.com",
    "adservice.google",
)

# Bandcamp image CDN is typically f1…f9.bcbits.com (not used for audio streams).
_F_DIGIT_BCBITS_IMG_HOST = re.compile(r"^https?://f[0-9]+\.bcbits\.com/", re.IGNORECASE)


def _is_first_party(url: str) -> bool:
    """True if the *request host* is Bandcamp, bcbits, or a companion label domain (see utils).

    Delegates to :func:`modules.utils.is_bandcamp_first_party_request_url` so main-frame
    navigation allowlist and interceptor policy stay aligned.
    """
    return is_bandcamp_first_party_request_url(url)


def _is_chromium_devtools_url(url: str) -> bool:
    """True if this request is for the embedded WebEngine DevTools / Chrome inspector UI.

    DevTools loads from ``devtools://``, ``chrome-devtools://``, and related ``chrome://`` URLs.
    Those are not first-party Bandcamp hosts; without an explicit allow, the interceptor blocks
    their scripts/stylesheets and the inspector window stays blank (black).
    """
    try:
        scheme = (urlparse(url).scheme or "").lower()
        if scheme in ("devtools", "chrome-devtools", "chrome", "edge"):
            return True
    except Exception:
        pass
    return False


def _player_only_first_party_url_is_probably_audio(url: str) -> bool:
    """Do not block streaming/download URLs mistaken for images."""
    u = url.lower()
    if any(
        s in u
        for s in (
            "/stream/",
            "/download/",
            "/api/audio/",
            "format=mp3",
            "format=flac",
            ".mp3",
            ".m4a",
            ".ogg",
            ".flac",
            ".wav",
            ".opus",
        )
    ):
        return True
    return False


def _player_only_first_party_url_should_block_image(url: str) -> bool:
    """
    Chromium often reports ResourceType other than Image for <img> and CSS images.
    Use URL shape for bcbits/bandcamp (Qt docs suggest URL is more reliable than resourceType).
    """
    if _player_only_first_party_url_is_probably_audio(url):
        return False
    u = url.lower()
    if _F_DIGIT_BCBITS_IMG_HOST.match(u) and not _player_only_first_party_url_is_probably_audio(u):
        return True
    if "bcbits.com" in u and "/img/" in u:
        return True
    if "img.bcbits.com" in u:
        return True
    path = u.split("#")[0].split("?")[0]
    if path.endswith((".jpg", ".jpeg", ".png", ".webp", ".gif", ".svg", ".ico", ".avif")):
        if "bandcamp.com" in u or "bcbits.com" in u:
            return True
    if "bcbits.com" in u and any(seg in u for seg in ("/art/", "/artwork", "/thumbnail", "/cover", "/image/")):
        return True
    return False


def _player_only_first_party_url_should_block_font(url: str) -> bool:
    u = url.lower()
    path = u.split("#")[0].split("?")[0]
    if path.endswith((".woff", ".woff2", ".ttf", ".otf")):
        if "bandcamp.com" in u or "bcbits.com" in u:
            return True
    return False


def _player_only_first_party_url_should_block_by_heuristic(url: str) -> bool:
    """Image + font URL heuristics (used when all bundled blocks are on)."""
    return _player_only_first_party_url_should_block_image(url) or _player_only_first_party_url_should_block_font(
        url
    )


def _resource_type_label(resource_type) -> str:
    """Readable name for request resource type (logging)."""
    try:
        for name in dir(_RT):
            if name.startswith("_"):
                continue
            if getattr(_RT, name, None) == resource_type:
                return name
    except Exception:
        pass
    return str(resource_type)


def _sales_feed_log_key(url: str) -> str:
    """Host + path for deduplicating INFO logs (query strings often change per poll)."""
    try:
        p = urlparse(url)
        return f"{p.netloc}{p.path}".lower()
    except Exception:
        return url.lower()[:256]


def _get_first_party_url_string(info: QWebEngineUrlRequestInfo) -> str:
    """Page URL for the request (Qt); critical when ``initiator()`` is empty (e.g. login XHR)."""
    try:
        if hasattr(info, "firstPartyUrl"):
            u = info.firstPartyUrl()
            if u is not None and not u.isEmpty():
                s = u.toString()
                if s:
                    return s
    except Exception:
        pass
    return ""


def _get_initiator_url_string(info: QWebEngineUrlRequestInfo) -> str:
    """Origin that initiated the request (Qt 5.15+), else Referer header."""
    try:
        if hasattr(info, "initiator"):
            u = info.initiator()
            if u is not None and not u.isEmpty():
                s = u.toString()
                if s:
                    return s
    except Exception:
        pass
    try:
        if hasattr(info, "httpHeader"):
            ref = info.httpHeader(b"Referer")
            if ref:
                return bytes(ref).decode("utf-8", errors="replace")
    except Exception:
        pass
    return ""


def _auth_context_page_urls(info: QWebEngineUrlRequestInfo) -> list:
    """Distinct URLs describing top-level page context (first party URL + initiator/referer)."""
    seen = set()
    out = []
    for s in (_get_first_party_url_string(info), _get_initiator_url_string(info)):
        if s and s not in seen:
            seen.add(s)
            out.append(s)
    return out


def _is_bandcamp_login_url(url: str) -> bool:
    """True for bandcamp.com /login or /logout (main webview auth uses https://bandcamp.com/login)."""
    u = (url or "").lower()
    if "bandcamp.com" not in u:
        return False
    try:
        path = urlparse(u).path or ""
    except Exception:
        path = ""
    path = path.rstrip("/").lower()
    if path == "/login" or path.startswith("/login/"):
        return True
    if path == "/logout" or path.startswith("/logout/"):
        return True
    return False


def login_allow_fraud_recaptcha_from_settings(settings: Mapping[str, Any]) -> bool:
    """Allow fraud_js reCAPTCHA on album/track pages (default off — high RAM cost)."""
    if not settings:
        return False
    raw = settings.get("login_allow_fraud_recaptcha")
    if raw is None:
        return False
    return bool(raw)


def _is_bandcamp_fraud_warmup_page_url(url: str) -> bool:
    """True on Bandcamp album/track playback pages (not login/logout) where fraud_js may run."""
    if not url or not is_bandcamp_first_party_request_url(url):
        return False
    if _is_bandcamp_login_url(url):
        return False
    u = url.lower()
    return "/album/" in u or "/track/" in u


def _auth_page_chain_allows(info: QWebEngineUrlRequestInfo) -> bool:
    """True if the request is in the context of the desktop login or logout page."""
    for u in _auth_context_page_urls(info):
        if _is_bandcamp_login_url(u):
            return True
    return False


def _player_only_auth_surface_exempt(info: QWebEngineUrlRequestInfo) -> bool:
    """Whether to skip player_only first-party image/font blocking (login captcha).

    Uses **firstPartyUrl** (document) first. Initiator/referer alone is **not** enough: a stale
    Referer to ``/login`` on album/track subresources would otherwise skip blocking site-wide.
    If firstPartyUrl is empty (rare), fall back to initiator matching login/logout.
    """
    fp = _get_first_party_url_string(info)
    if fp:
        return _is_bandcamp_login_url(fp)
    init = _get_initiator_url_string(info)
    return bool(init and _is_bandcamp_login_url(init))


def is_bandcamp_auth_page_url(url: str) -> bool:
    """True for bandcamp.com /login or /logout (used to exempt auth from player_only image blocking)."""
    return _is_bandcamp_login_url(url)


def _is_stripe_payment_url(url: str) -> bool:
    u = (url or "").lower()
    return any(x in u for x in ("stripe.com", "stripe.network", "stripecdn.com", "js.stripe"))


def _login_logout_third_party_allowed(url: str) -> bool:
    """Third-party URLs required for Bandcamp login/logout (Sentry, GTM, GA, reCAPTCHA, Google static)."""
    u = (url or "").lower()
    if any(
        s in u
        for s in (
            "sentry.io",
            "ingest.sentry",
            "sentry-cdn.com",
            "googletagmanager.com",
            "google-analytics.com",
            "recaptcha.net",
            "googleapis.com",
        )
    ):
        return True
    if "google.com" in u and "recaptcha" in u:
        return True
    if "gstatic.com" in u:
        return True
    return False


def _is_recaptcha_supplier_initiator(init: str) -> bool:
    """Initiator is already inside the reCAPTCHA / Google load tree (nested subresource)."""
    il = (init or "").lower()
    if "recaptcha.net" in il:
        return True
    if "google.com" in il and "recaptcha" in il:
        return True
    if "gstatic.com" in il:
        return True
    return False


def _is_recaptcha_related_third_party(url: str) -> bool:
    """Third-party URLs that belong to reCAPTCHA / Google static (gated by initiator chain)."""
    u = (url or "").lower()
    if "recaptcha.net" in u:
        return True
    if "google.com" in u and "recaptcha" in u:
        return True
    if "gstatic.com" in u:
        return True
    return False


def _recaptcha_chain_allows(
    info: QWebEngineUrlRequestInfo,
    request_url: str,
    *,
    allow_fraud_recaptcha: bool = False,
) -> tuple[bool, str]:
    """
    Allow reCAPTCHA-related third-party from bandcamp.com/login|logout, optional album/track
    fraud warmup, or nested reCAPTCHA requests. Uses firstPartyUrl when initiator is empty.

    Returns (allowed, reason_tag) where reason_tag is ``login``, ``fraud_warmup``, ``nested``, or ````.
    """
    rq = (request_url or "").lower()
    for init in _auth_context_page_urls(info):
        if not init:
            continue
        if _is_bandcamp_login_url(init):
            if "recaptcha.net" in rq:
                return True, "login"
            if "google.com" in rq and "recaptcha" in rq:
                return True, "login"
            if "gstatic.com" in rq and "recaptcha" in rq:
                return True, "login"
            return False, ""
        if allow_fraud_recaptcha and _is_bandcamp_fraud_warmup_page_url(init):
            if "recaptcha.net" in rq:
                return True, "fraud_warmup"
            if "google.com" in rq and "recaptcha" in rq:
                return True, "fraud_warmup"
            # reCAPTCHA iframe loads fonts.gstatic.com/roboto (no "recaptcha" in path); initiator is often empty in Qt.
            if "gstatic.com" in rq:
                return True, "fraud_warmup"
            return False, ""
        if _is_recaptcha_supplier_initiator(init):
            if "gstatic.com" in rq:
                return True, "nested"
            if "google.com" in rq and "recaptcha" in rq:
                return True, "nested"
            if "recaptcha.net" in rq:
                return True, "nested"
            return False, ""
    return False, ""


class BandcampResourceInterceptor(QWebEngineUrlRequestInterceptor):
    """Block unnecessary Bandcamp page resources to save memory and speed; allow player essentials."""

    _SALES_FEED_INFO_UNIQUE_CAP = 50
    _SALES_FEED_INFO_SUMMARY_EVERY = 200

    def __init__(
        self,
        player_only_test: bool = False,
        block_sales_feed: bool = False,
        *,
        player_only_fp: PlayerOnlyFirstPartyFlags | None = None,
        allow_fraud_recaptcha: bool = False,
    ):
        super().__init__()
        if player_only_fp is not None:
            self._fp = player_only_fp
        elif player_only_test:
            self._fp = PlayerOnlyFirstPartyFlags(
                disable_auto_load_images=True,
                block_image_urls=True,
                block_image_resource_type=True,
                block_fonts=True,
                block_prefetch=True,
                block_favicon_ping=True,
            )
        else:
            self._fp = PlayerOnlyFirstPartyFlags()
        # Deprecated alias: any interceptor-side first-party block active.
        self._player_only_test = self._fp.any_interceptor_block
        self._block_sales_feed = bool(block_sales_feed)
        self._allow_fraud_recaptcha = bool(allow_fraud_recaptcha)
        self._sales_feed_block_total = 0
        self._sales_feed_logged_keys = set()

    # Domains/path patterns to block (analytics, ads, tracking, social).
    # Note: googleapis.com / gstatic.com are handled explicitly above (reCAPTCHA gating + googleapis block).
    _BLOCK_DOMAINS = [
        "google-analytics.com", "googletagmanager.com",
        "facebook.com", "facebook.net", "connect.facebook", "meta.com",
        "twitter.com", "twimg.com", "doubleclick.net", "googlesyndication.com",
        "scorecardresearch.com", "quantserve.com", "adservice.google",
        "reddit.com", "redditmedia.com", "pinterest.com", "tiktok.com",
        "hotjar.com", "segment.io", "segment.com", "mixpanel.com", "fullstory.com",
        "crazyegg.com", "clarity.ms", "criteo.com", "outbrain.com", "taboola.com",
        "adsystem.com", "ads.taboola", "amazon-adsystem.com", "bing.com/ads",
        "snap.licdn.com", "linkedin.com/sensor", "ads.linkedin",
        "analytics", "tracking", "pixel.", "beacon", "trk.", "gtag", "ga.js", "gtm",
        "fbevents", "fbq", "collect/v1", "googleadservices", "pagead2.",
    ]

    def _player_only_should_block_first_party(self, url: str, resource_type) -> bool:
        """True = block this first-party request (granular RAM toggles)."""
        for safe_rt in (_RT_SCRIPT, _RT_STYLESHEET, _RT_XHR, _RT_FETCH, _RT_MEDIA):
            if safe_rt is not None and resource_type == safe_rt:
                return False
        fp = self._fp
        if fp.block_image_urls and _player_only_first_party_url_should_block_image(url):
            return True
        if fp.block_fonts and _player_only_first_party_url_should_block_font(url):
            return True
        if fp.block_image_resource_type and _RT_IMAGE is not None and resource_type == _RT_IMAGE:
            return True
        if fp.block_fonts and _RT_FONT is not None and resource_type == _RT_FONT:
            return True
        if fp.block_prefetch and _RT_PREFETCH is not None and resource_type == _RT_PREFETCH:
            return True
        if fp.block_favicon_ping and _RT_FAVICON is not None and resource_type == _RT_FAVICON:
            return True
        if fp.block_favicon_ping and _RT_PING is not None and resource_type == _RT_PING:
            return True
        return False

    @staticmethod
    def _is_sales_feed_request(url: str) -> bool:
        """Heuristic match for Bandcamp first-party recent-sales feed endpoints (mobile + desktop)."""
        u = url.lower()
        if "bandcamp.com" not in u and "bcbits.com" not in u:
            return False
        # Avoid matching unrelated "feed" substrings (e.g. "feedback") — use explicit tokens/paths.
        markers = (
            "salesfeed",
            "sales_feed",
            "recent_sales",
            "live_sales",
            "recent-sales",
            "/feed/sales",
            "sales/feed",
            "/api/sales",
            "/api/tralbum/sales",
            "tralbum_sales",
        )
        if any(m in u for m in markers):
            return True
        # "…/feed/…" under bandcamp often backs live widgets; still require "sales" nearby in path/query.
        if "/feed/" in u and "sales" in u:
            return True
        return False

    def interceptRequest(self, info: QWebEngineUrlRequestInfo):
        """Intercept and block unnecessary resources while allowing essential player functionality."""
        url = info.requestUrl().toString().lower()
        resource_type = info.resourceType()

        # DevTools (F12) uses devtools:// / chrome-devtools:// — not bandcamp.com; allow all of it.
        if _is_chromium_devtools_url(url):
            return

        # Always allow main document
        if _RT_MAIN_FRAME is not None and resource_type == _RT_MAIN_FRAME:
            return

        # bandcamp.com/login|logout: allow telemetry/analytics/reCAPTCHA Google stack; first-party (e.g. /api/tracker).
        # Before player_only so auth XHR and captcha-related loads are not stripped.
        if _auth_page_chain_allows(info):
            if _is_stripe_payment_url(url):
                logger.debug("interceptor block (stripe on auth page): %s", url)
                info.block(True)
                return
            if _is_first_party(url):
                return
            if _login_logout_third_party_allowed(url):
                return
            # Other third-party on auth pages falls through (still block ads/social, etc.)

        # Experimental: first-party "player only" — block images, fonts, prefetch, favicon, ping; allow JS/CSS/media/XHR/…
        # Skip on login/logout document only (see _player_only_auth_surface_exempt — not initiator-only).
        if self._fp.any_interceptor_block and _is_first_party(url):
            if not _player_only_auth_surface_exempt(info):
                if self._player_only_should_block_first_party(url, resource_type):
                    info.block(True)
            return

        # Experimental: block first-party sales-feed polling traffic (known long-session churn source).
        if self._block_sales_feed and _is_first_party(url):
            sales_feed_types = set()
            if _RT_XHR is not None:
                sales_feed_types.add(_RT_XHR)
            if _RT_FETCH is not None:
                sales_feed_types.add(_RT_FETCH)
            if _RT_WEBSOCKET is not None:
                sales_feed_types.add(_RT_WEBSOCKET)
            if resource_type in sales_feed_types and self._is_sales_feed_request(url):
                self._log_sales_feed_block(info, resource_type)
                info.block(True)
                return

        # Allow all Bandcamp-owned resources (player, audio, cover art, layout)
        if _is_first_party(url):
            return

        # Third-party: block telemetry & payments always; gate reCAPTCHA to bandcamp.com/login chain only.
        if not _is_first_party(url):
            if any(s in url for s in _ALWAYS_BLOCK_SUBSTRINGS):
                logger.debug("interceptor block (telemetry/payment): %s", url)
                info.block(True)
                return
            if _is_recaptcha_related_third_party(url):
                allowed, reason = _recaptcha_chain_allows(
                    info,
                    info.requestUrl().toString(),
                    allow_fraud_recaptcha=self._allow_fraud_recaptcha,
                )
                if allowed:
                    if reason == "fraud_warmup":
                        logger.debug("interceptor allow (recaptcha fraud-warmup): %s", url)
                    elif reason == "login":
                        logger.debug("interceptor allow (recaptcha login): %s", url)
                    elif reason == "nested":
                        logger.debug("interceptor allow (recaptcha nested): %s", url)
                    return
                logger.debug("interceptor block (recaptcha off-login): %s", url)
                info.block(True)
                return
            if "googleapis.com" in url:
                logger.debug("interceptor block (googleapis): %s", url)
                info.block(True)
                return

        # Block known analytics/ads/tracking domains and path patterns
        if any(d in url for d in self._BLOCK_DOMAINS):
            info.block(True)
            return

        # Block all third-party iframes (embeds, ads, social widgets)
        if _RT_SUB_FRAME is not None and resource_type == _RT_SUB_FRAME:
            info.block(True)
            return

        # Block social / share widgets and embeds
        if any(p in url for p in ["/share", "/embed", "social", "widget", "facebook.com/plugins", "twitter.com/intent"]):
            info.block(True)
            return

        # Block third-party fonts (use system fonts; saves decode/font cache memory)
        if _RT_FONT is not None and resource_type == _RT_FONT:
            info.block(True)
            return

        # Block all third-party images (only Bandcamp/bcbits needed for cover art and UI)
        if _RT_IMAGE is not None and resource_type == _RT_IMAGE:
            info.block(True)
            return

        # Block all third-party stylesheets (only Bandcamp/bcbits needed)
        if _RT_STYLESHEET is not None and resource_type == _RT_STYLESHEET:
            info.block(True)
            return

        # Block all third-party scripts (only Bandcamp/bcbits needed for player)
        if _RT_SCRIPT is not None and resource_type == _RT_SCRIPT:
            info.block(True)
            return

        # Block all third-party XHR/fetch (only Bandcamp/bcbits APIs needed)
        if _RT_XHR is not None and resource_type == _RT_XHR:
            info.block(True)
            return
        if _RT_FETCH is not None and resource_type == _RT_FETCH:
            info.block(True)
            return

        # Block third-party media (video embeds, etc.); Bandcamp/bcbits audio allowed above
        if _RT_MEDIA is not None and resource_type == _RT_MEDIA:
            info.block(True)
            return

        # Block third-party Ping (tracking/analytics pings)
        if _RT_PING is not None and resource_type == _RT_PING:
            info.block(True)
            return

        # Block third-party Prefetch (reduces unnecessary preloads)
        if _RT_PREFETCH is not None and resource_type == _RT_PREFETCH:
            info.block(True)
            return

        # Block third-party Favicon (not needed for player)
        if _RT_FAVICON is not None and resource_type == _RT_FAVICON:
            info.block(True)
            return

        # Block third-party WebSockets (often used for analytics/live tracking)
        if _RT_WEBSOCKET is not None and resource_type == _RT_WEBSOCKET:
            info.block(True)
            return

        # Block third-party workers (service/dedicated/shared) to limit JS heap
        for rt in (_RT_WORKER, _RT_SHARED_WORKER, _RT_SERVICE_WORKER):
            if rt is not None and resource_type == rt:
                info.block(True)
                return

        # Block third-party Object/PluginResource (embeds)
        for rt in (_RT_OBJECT, _RT_PLUGIN_RESOURCE):
            if rt is not None and resource_type == rt:
                info.block(True)
                return

    def _log_sales_feed_block(self, info: QWebEngineUrlRequestInfo, resource_type) -> None:
        """Lightweight: DEBUG every block; INFO first N unique host+path; periodic summary."""
        full_url = info.requestUrl().toString()
        rtype = _resource_type_label(resource_type)
        self._sales_feed_block_total += 1
        logger.debug(
            "sales_feed block #%s type=%s url=%s",
            self._sales_feed_block_total,
            rtype,
            full_url,
        )
        key = _sales_feed_log_key(full_url)
        if key not in self._sales_feed_logged_keys and len(self._sales_feed_logged_keys) < self._SALES_FEED_INFO_UNIQUE_CAP:
            self._sales_feed_logged_keys.add(key)
            logger.info(
                "[sales-feed] blocked request (unique %s/%s) type=%s url=%s",
                len(self._sales_feed_logged_keys),
                self._SALES_FEED_INFO_UNIQUE_CAP,
                rtype,
                full_url,
            )
        elif (
            self._sales_feed_block_total > 0
            and self._sales_feed_block_total % self._SALES_FEED_INFO_SUMMARY_EVERY == 0
        ):
            logger.info(
                "[sales-feed] blocked %s requests this session; %s distinct URLs logged at INFO (see DEBUG for each URL)",
                self._sales_feed_block_total,
                min(len(self._sales_feed_logged_keys), self._SALES_FEED_INFO_UNIQUE_CAP),
            )
