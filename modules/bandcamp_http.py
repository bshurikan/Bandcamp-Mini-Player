"""``urllib.request.urlopen``-compatible Bandcamp HTTP with browser TLS impersonation.

Bandcamp fingerprints the TLS handshake of Python's OpenSSL clients (urllib / requests) and answers
them with a "Client Challenge" page - on release pages *and* the JSON APIs - while real browsers,
curl and Windows' own HTTP stack pass. ``curl_cffi`` presents a browser handshake, so background
fetches (playlist thumbnails/metadata, tralbum API, imports) get real data again.

The generic ``chrome`` alias tracks the newest Chrome profile and is often challenge-walled; we
prefer pinned profiles that currently pass and rotate if a response looks like the interstitial.

``bandcamp_urlopen`` keeps urllib's contract so call sites only swap the opener: it returns a
response with ``read`` / ``status`` / ``getcode`` / ``geturl`` / ``headers`` and raises
``urllib.error.HTTPError`` (status >= 400) or ``urllib.error.URLError`` (network failure).
Falls back to plain urllib when ``curl_cffi`` is not installed.
"""

from __future__ import annotations

import io
import logging
import threading
import urllib.error
import urllib.request
from email.message import Message
from typing import Optional

logger = logging.getLogger(__name__)

try:
    from curl_cffi import requests as _cffi_requests
except Exception:  # pragma: no cover - optional dependency
    _cffi_requests = None

# Newest ``chrome`` alias is frequently Client-Challenge-walled. Prefer pinned profiles that
# still receive real Bandcamp HTML/JSON; order is try-first → fallbacks.
_IMPERSONATE_CANDIDATES = (
    "chrome136",
    "chrome120",
    "chrome119",
    "safari18_0",
    "firefox135",
    "safari17_0",
)
_IMPERSONATE = _IMPERSONATE_CANDIDATES[0]
_thread_local = threading.local()
_profile_lock = threading.Lock()
_active_impersonate = _IMPERSONATE


def bandcamp_http_impersonation_available() -> bool:
    return _cffi_requests is not None


def _is_client_challenge(body: bytes) -> bool:
    if not body or len(body) > 20_000:
        return False
    head = body[:4096]
    return b"Client Challenge" in head or b"/_fs-ch-" in head


def is_bandcamp_client_challenge(body) -> bool:
    """True when *body* looks like Bandcamp's TLS Client Challenge interstitial."""
    if body is None:
        return False
    if isinstance(body, str):
        body = body.encode("utf-8", errors="ignore")
    if not isinstance(body, (bytes, bytearray)):
        return False
    return _is_client_challenge(bytes(body))


def bandcamp_request(
    method: str,
    url: str,
    *,
    timeout=None,
    allow_redirects: bool = True,
    headers=None,
    data=None,
    stream: bool = False,
):
    """curl_cffi request with the same pinned-profile Client Challenge rotation as ``bandcamp_urlopen``.

    Used by native fan HTTP (wishlist/follow/state) so it does not fall back to the walled
    generic ``impersonate=\"chrome\"`` alias.
    """
    if _cffi_requests is None:
        raise RuntimeError("curl_cffi is not available")
    return _request_with_fallback(
        method,
        url,
        timeout=timeout,
        allow_redirects=allow_redirects,
        headers=headers,
        data=data,
        stream=stream,
    )


def _session(impersonate: Optional[str] = None):
    # curl handles are not thread-safe: one session per worker thread (connection reuse within it).
    want = impersonate or _active_impersonate
    session = getattr(_thread_local, "session", None)
    current = getattr(_thread_local, "impersonate", None)
    if session is None or current != want:
        session = _cffi_requests.Session(impersonate=want)
        _thread_local.session = session
        _thread_local.impersonate = want
    return session


def _adopt_impersonate(name: str) -> None:
    global _active_impersonate
    with _profile_lock:
        if _active_impersonate != name:
            logger.info("Bandcamp HTTP impersonate profile -> %s", name)
        _active_impersonate = name


def _request_with_fallback(method: str, url: str, *, timeout=None, allow_redirects=True, headers=None, data=None, stream=False):
    """Issue a curl_cffi request; on Client Challenge HTML, retry with the next TLS profile."""
    last_exc: Optional[BaseException] = None
    # Start from the known-good profile, then walk the rest of the candidate list.
    start = _active_impersonate
    ordered = [start] + [p for p in _IMPERSONATE_CANDIDATES if p != start]
    for profile in ordered:
        try:
            resp = _session(profile).request(
                method,
                url,
                headers=headers or {},
                data=data,
                timeout=timeout,
                allow_redirects=allow_redirects,
                stream=stream,
            )
        except Exception as e:
            last_exc = e
            logger.debug("impersonate %s failed for %s: %s", profile, url[:80], e)
            continue
        if stream:
            # Streaming responses can't be sniffed without consuming; assume profile is fine.
            _adopt_impersonate(profile)
            return resp
        body = resp.content if hasattr(resp, "content") else b""
        if resp.status_code == 200 and _is_client_challenge(body) and allow_redirects:
            logger.debug(
                "Client Challenge with impersonate=%s for %s (%s bytes); trying next profile",
                profile,
                url[:80],
                len(body),
            )
            continue
        _adopt_impersonate(profile)
        return resp
    if last_exc is not None:
        raise last_exc
    # Last response was still a challenge (or empty candidate list) — return it for callers to handle.
    return resp  # type: ignore[name-defined]


def _message_from_headers(headers) -> Message:
    msg = Message()
    try:
        for key, value in headers.items():
            msg[key] = value
    except Exception:
        pass
    return msg


class _Response:
    def __init__(self, url: str, status: int, headers: Message, body: bytes) -> None:
        self.url = url
        self.status = status
        self.headers = headers
        self._body = io.BytesIO(body)

    def read(self, amt: Optional[int] = -1) -> bytes:
        return self._body.read(-1 if amt is None else amt)

    def getcode(self) -> int:
        return self.status

    def geturl(self) -> str:
        return self.url

    def info(self) -> Message:
        return self.headers

    def close(self) -> None:
        self._body.close()

    def __enter__(self):
        return self

    def __exit__(self, *_exc) -> None:
        self.close()


def bandcamp_resolve_redirect(url: str, timeout: float = 10.0) -> str:
    """Return the ``Location`` of a single redirect hop (e.g. ``stream_redirect`` -> bcbits CDN).

    Media backends use their own TLS stack, which Bandcamp may challenge-wall; the CDN target is not.
    Returns *url* unchanged when it does not redirect or the request fails.
    """
    if _cffi_requests is None or not url:
        return url
    try:
        resp = _request_with_fallback("GET", url, allow_redirects=False, timeout=timeout)
    except Exception as e:
        logger.debug("redirect resolve failed for %s: %s", url[:80], e)
        return url
    location = resp.headers.get("Location")
    if resp.status_code in (301, 302, 303, 307, 308) and location:
        return location
    return url


def bandcamp_urlopen(req: urllib.request.Request, timeout: Optional[float] = None):
    """Drop-in for ``urllib.request.urlopen(req, timeout=...)`` on Bandcamp URLs."""
    if _cffi_requests is None:
        return urllib.request.urlopen(req, timeout=timeout)
    # The impersonation profile supplies a User-Agent matching its TLS fingerprint; a mismatched
    # hand-written Chrome UA is itself a bot signal, so drop the caller's.
    headers = {k: v for k, v in req.header_items() if k.lower() != "user-agent"}
    try:
        resp = _request_with_fallback(
            req.get_method(),
            req.full_url,
            headers=headers,
            data=req.data,
            timeout=timeout,
            allow_redirects=True,
        )
    except Exception as e:
        raise urllib.error.URLError(e) from e
    msg = _message_from_headers(resp.headers)
    if resp.status_code >= 400:
        raise urllib.error.HTTPError(
            str(resp.url), resp.status_code, getattr(resp, "reason", "") or "", msg, io.BytesIO(resp.content)
        )
    return _Response(str(resp.url), resp.status_code, msg, resp.content)
