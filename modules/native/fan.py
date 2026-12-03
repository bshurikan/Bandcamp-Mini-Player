"""Browser-free Bandcamp fan actions: account state, wishlist, follow, mailing-list opt-in, logout.

Mirrors Bandcamp's own web client: read state from the server-rendered release page, then POST form
data to ``/<endpoint>`` on the page origin with a per-endpoint ``crumb``. A stale or missing crumb is
answered with ``{"error": "invalid_crumb", "crumb": "<fresh>"}`` and the request is retried.

Session cookies live in a small JSON file written by the login window (``SessionStore``), so no
browser is needed after sign-in. Cookies Bandcamp refreshes in responses are merged back into it.
"""

from __future__ import annotations

import base64
import html as html_module
import json
import logging
import re
import threading
import time
from collections import OrderedDict
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Optional
from urllib.parse import urlsplit

from PySide6.QtCore import QObject, Signal

from modules.bandcamp_http import (
    bandcamp_http_impersonation_available,
    bandcamp_request,
    is_bandcamp_client_challenge,
)
from modules.bandcamp_tralbum_prefetch import fan_state_from_desktop_html
from modules.native import dpapi

logger = logging.getLogger(__name__)


def _http(method: str, url: str, *, headers=None, data=None, timeout=15, allow_redirects: bool = True):
    """Bandcamp HTTP via pinned TLS profiles (shared with playlist/tralbum fetches).

    Never use the generic ``impersonate=\"chrome\"`` alias here — Bandcamp challenge-walls it
    about an hour after WebEngine login, which made native fan look \"logged out\" while the
    DPAPI session file was still valid.
    """
    return bandcamp_request(
        method,
        url,
        headers=headers or {},
        data=data,
        timeout=timeout,
        allow_redirects=allow_redirects,
    )


def _raise_if_client_challenge(resp, url: str) -> None:
    body = getattr(resp, "content", None)
    if body is None:
        text = getattr(resp, "text", None)
        if isinstance(text, str):
            body = text.encode("utf-8", errors="ignore")
    if is_bandcamp_client_challenge(body):
        logger.warning(
            "[NativeFan] Client Challenge for %s (%s bytes) — session cookies kept; not treating as logout",
            (url or "")[:80],
            len(body) if body is not None else 0,
        )
        raise FanActionError(
            "Bandcamp temporarily blocked this request (Client Challenge); "
            "your login is still saved — try again in a moment"
        )


def resolve_session_store_path(preferred: Path, *legacy_dirs: Path) -> Path:
    """Prefer AppData (or other non-synced) path; migrate/recover from install-dir or Syncthing conflicted copies."""
    preferred = Path(preferred)
    candidates: list[Path] = []
    if preferred.is_file():
        candidates.append(preferred)
    for folder in (preferred.parent, *legacy_dirs):
        folder = Path(folder) if folder else None
        if folder is None:
            continue
        direct = folder / "bandcamp_session.json"
        if direct.is_file() and direct not in candidates:
            candidates.append(direct)
        try:
            for p in sorted(folder.glob("bandcamp_session*conflicted*.json"), key=lambda x: x.stat().st_mtime, reverse=True):
                if p not in candidates:
                    candidates.append(p)
        except OSError:
            pass

    def _rows_look_signed_in(path: Path) -> bool:
        try:
            probe = SessionStore(path)
            pairs = {r.get("name"): r.get("value") for r in probe.rows() if r.get("name")}
            return pairs.get("js_logged_in") == "1" or bool(pairs.get("identity"))
        except Exception:
            return False

    chosen = next((p for p in candidates if _rows_look_signed_in(p)), None)
    if chosen is None and candidates:
        chosen = candidates[0]
    if chosen is None:
        return preferred
    if chosen.resolve() != preferred.resolve():
        try:
            preferred.parent.mkdir(parents=True, exist_ok=True)
            preferred.write_bytes(chosen.read_bytes())
            logger.info("[NativeFan] migrated session cookies %s -> %s", chosen.name, preferred)
        except OSError as exc:
            logger.warning("[NativeFan] could not migrate session to %s: %s", preferred, exc)
            return chosen
    return preferred


# Durable Bandcamp auth cookies. ``identity`` is the long-lived credential (same as
# other Bandcamp tools); ``js_logged_in`` is a shorter browser flag and may expire first.
_AUTH_COOKIE_NAMES = frozenset({"identity", "js_logged_in"})


def _normalize_cookie_rows(rows: list) -> list[dict]:
    """Drop junk rows; treat missing/0 expiry as session cookies we persist ourselves."""
    out: list[dict] = []
    for r in rows or []:
        if not isinstance(r, dict) or not r.get("name"):
            continue
        row = dict(r)
        domain = str(row.get("domain") or "bandcamp.com")
        if "bandcamp.com" not in domain:
            continue
        exp = row.get("expirationDate")
        if exp is not None:
            try:
                exp_f = float(exp)
            except (TypeError, ValueError):
                exp_f = None
            # Invalid / non-positive → no expiry in *our* store (survive app restarts).
            row["expirationDate"] = int(exp_f) if exp_f and exp_f > 0 else None
        out.append(row)
    return out


class SessionStore:
    """Bandcamp session cookies as JSON rows (same row format as the WebEngine auth backup).

    On Windows the rows are DPAPI-encrypted (``{"version": 2, "dpapi": <base64>}``); a plain
    version-1 file from an older build is read once and rewritten encrypted.

    Prefer storing this under AppData (not the install folder) so Syncthing/cloud sync cannot
    rename the file into ``bandcamp_session [conflicted].json`` and break persistence.

    Longevity: we keep cookies until Bandcamp's own ``expirationDate`` passes (or the user
    logs out). Session cookies with no expiry are persisted across app launches on purpose —
    that is how ``identity`` stays signed in for a long time, the same way browser “remember
    me” works when the value is saved outside a tab session."""

    def __init__(self, path: Path) -> None:
        self.path = Path(path)
        self._lock = threading.Lock()
        logger.info("[NativeFan] session store path=%s exists=%s", self.path, self.path.is_file())

    def rows(self) -> list[dict]:
        with self._lock:
            try:
                payload = json.loads(self.path.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                return []
        if not isinstance(payload, dict):
            return []
        if "dpapi" in payload:
            plain = dpapi.unprotect(base64.b64decode(payload["dpapi"] or ""))
            try:
                payload = json.loads(plain.decode("utf-8")) if plain else {}
            except ValueError:
                payload = {}
            rows = payload.get("cookies") if isinstance(payload, dict) else None
        else:
            rows = payload.get("cookies")
            if rows and dpapi.available():
                self.save(rows)
        return _normalize_cookie_rows(rows or [])

    def save(self, rows: list[dict]) -> int:
        rows = _normalize_cookie_rows(rows)
        body = json.dumps({"saved_at": time.time(), "cookies": rows})
        sealed = dpapi.protect(body.encode("utf-8"))
        if sealed is not None:
            text = json.dumps({"version": 2, "dpapi": base64.b64encode(sealed).decode("ascii")})
        else:
            text = json.dumps({"version": 1, **json.loads(body)}, indent=1)
        with self._lock:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.path.with_suffix(".tmp")
            tmp.write_text(text, encoding="utf-8")
            tmp.replace(self.path)
        identity = next((r for r in rows if r.get("name") == "identity" and r.get("value")), None)
        if identity is not None:
            exp = identity.get("expirationDate")
            if isinstance(exp, (int, float)) and exp > 0:
                days = max(0.0, (float(exp) - time.time()) / 86400.0)
                logger.info(
                    "[NativeFan] saved %d session cookie(s) to %s (identity expires in ~%.0f day(s))",
                    len(rows),
                    self.path,
                    days,
                )
            else:
                logger.info(
                    "[NativeFan] saved %d session cookie(s) to %s (identity has no expiry — kept until logout)",
                    len(rows),
                    self.path,
                )
        else:
            logger.info("[NativeFan] saved %d session cookie(s) to %s", len(rows), self.path)
        return len(rows)

    def clear(self) -> None:
        with self._lock:
            try:
                self.path.unlink()
            except FileNotFoundError:
                pass

    def cookie_header(self) -> Optional[str]:
        """Build Cookie header for Bandcamp HTTP calls.

        ``identity`` alone is enough (other Bandcamp tools work that way). Short-lived
        ``js_logged_in`` may expire first; we still send a valid ``identity``.

        Client-side ``expirationDate`` on ``identity`` is not trusted for drop decisions —
        Chromium/session capture often stamps a short Max-Age that is wrong for desktop
        persistence. We keep sending ``identity`` until explicit logout or Bandcamp clears it.
        """
        now = time.time()
        pairs: dict[str, str] = {}
        identity_ok = False
        for r in self.rows():
            name = str(r.get("name") or "")
            val = str(r.get("value") or "")
            if not name:
                continue
            exp = r.get("expirationDate")
            # Challenge-pass cookies are browser-fingerprint-bound; don't send them on native HTTP.
            if name.startswith("_fs_ch_") or name.startswith("fs_ch_"):
                continue
            if isinstance(exp, (int, float)) and 0 < exp < now:
                if name == "identity" and val.strip():
                    # Keep durable auth cookie; server will reject if truly dead.
                    pass
                else:
                    continue
            pairs[name] = val
            if name == "identity" and val.strip():
                identity_ok = True
        if pairs.get("js_logged_in") != "1" and not identity_ok:
            return None
        return "; ".join(f"{k}={v}" for k, v in pairs.items())

    def has_identity(self) -> bool:
        """True when a non-empty identity cookie is stored (logged-in credential present)."""
        try:
            for r in self.rows():
                if r.get("name") == "identity" and str(r.get("value") or "").strip():
                    return True
        except Exception:
            return False
        return False

    def merge_response_cookies(self, response) -> None:
        """Update session cookies from an HTTP response.

        Never let a transient anonymous/partial Set-Cookie wipe ``identity`` /
        ``js_logged_in``. Accept rotations and *longer* expiries so Bandcamp can
        renew a long-lived session. Explicit logout clears the store separately.
        """
        try:
            fresh = [c for c in response.cookies.jar if "bandcamp.com" in (c.domain or "")]
        except Exception:
            return
        if not fresh:
            return
        rows = {(r["name"], r.get("domain")): r for r in self.rows()}
        if not rows:
            return
        now = time.time()
        changed = False
        for c in fresh:
            # Challenge cookies are fingerprint-bound and short-lived; persisting them makes
            # native HTTP look authenticated for ~1h then fail once they expire. Skip them.
            cname = str(c.name or "")
            if cname.startswith("_fs_ch_") or cname.startswith("fs_ch_"):
                continue
            key = next(((n, d) for (n, d) in rows if n == c.name), (c.name, c.domain))
            row = rows.get(
                key,
                {
                    "name": c.name,
                    "domain": c.domain,
                    "path": c.path or "/",
                    "secure": bool(c.secure),
                    "httpOnly": False,
                },
            )
            new_val = c.value or ""
            existing_val = str(row.get("value") or "")
            new_exp = int(c.expires) if c.expires else None
            old_exp = row.get("expirationDate")
            if c.name in _AUTH_COOKIE_NAMES and existing_val:
                # Drop empty / cleared auth cookies from page responses.
                if not new_val.strip():
                    continue
                if c.name == "js_logged_in" and new_val != "1" and existing_val == "1":
                    continue
                # Ignore near-immediate expiry that would make cookie_header() drop the session.
                if new_exp and 0 < float(new_exp) < now + 60:
                    continue
                # Same value with a meaningfully shorter expiry → keep the longer one.
                if (
                    new_val == existing_val
                    and isinstance(old_exp, (int, float))
                    and old_exp > 0
                    and new_exp
                    and new_exp < float(old_exp) - 60
                ):
                    continue
            row["value"] = new_val
            if new_exp and new_exp > 0:
                # Prefer the later expiry when refreshing the same cookie.
                if isinstance(old_exp, (int, float)) and old_exp > new_exp and new_val == existing_val:
                    pass
                else:
                    row["expirationDate"] = new_exp
            # else: keep existing expirationDate (session Set-Cookie must not erase Max-Age)
            rows[key] = row
            changed = True
        if changed:
            self.save(list(rows.values()))


def _attr_json(html_text: str, attr: str, must_contain: str = "") -> Optional[dict]:
    for m in re.finditer(rf'\b{re.escape(attr)}=(["\'])([\s\S]*?)\1', html_text or ""):
        raw = html_module.unescape(m.group(2)).strip()
        if must_contain and must_contain not in raw:
            continue
        try:
            data = json.loads(raw)
        except json.JSONDecodeError:
            continue
        if isinstance(data, dict):
            return data
    return None


def _origin(page_url: str) -> str:
    parts = urlsplit(page_url or "")
    host = (parts.hostname or "").lower()
    if host == "bandcamp.com" or host.endswith(".bandcamp.com"):
        return f"https://{host}"
    return "https://bandcamp.com"  # custom domains post to the bandcamp.com site root


@dataclass
class FanContext:
    page_url: str
    origin: str
    state: dict
    fan_id: Optional[int] = None
    band_id: Optional[int] = None
    band_name: str = ""
    item_id: Optional[int] = None
    item_type: str = ""
    crumbs: dict = field(default_factory=dict)


def parse_fan_context(html_text: str, page_url: str) -> FanContext:
    state = fan_state_from_desktop_html(html_text) or {
        "logged_in": False,
        "username": None,
        "user_pic_url": None,
        "collection_url": None,
        "following": False,
        "wishlisted": False,
        "purchased": False,
    }
    blob = _attr_json(html_text, "data-blob", must_contain="identities") or {}
    fan = (blob.get("identities") or {}).get("fan") or {}
    if fan.get("id") and not state.get("logged_in"):
        state["logged_in"] = True
    if not state.get("username") and fan.get("name"):
        state["username"] = str(fan["name"]).strip()
    tralbum = _attr_json(html_text, "data-tralbum") or {}
    band = _attr_json(html_text, "data-band") or {}
    item_type = str(tralbum.get("item_type") or "")[:1]  # "album" -> "a", "track" -> "t"
    ctx = FanContext(
        page_url=page_url,
        origin=_origin(page_url),
        state=state,
        fan_id=fan.get("id"),
        band_id=band.get("id") or (tralbum.get("current") or {}).get("band_id"),
        band_name=str(band.get("name") or tralbum.get("artist") or ""),
        item_id=tralbum.get("id"),
        item_type=item_type,
        crumbs=_attr_json(html_text, "data-crumbs") or {},
    )
    return ctx


class FanActionError(Exception):
    pass


class NativeFanClient(QObject):
    """All network work runs on worker threads; callbacks are invoked on the GUI thread."""

    _deliver = Signal(object, object)

    def __init__(self, session: SessionStore, profile_getter: Callable[[], object],
                 parent: Optional[QObject] = None) -> None:
        super().__init__(parent)
        self.session = session
        self._profile_getter = profile_getter
        self._contexts: dict[str, FanContext] = {}
        self._pages: OrderedDict[str, str] = OrderedDict()
        self._pages_lock = threading.Lock()
        self._fetch_locks: dict[str, threading.Lock] = {}
        self._fetched_at: dict[str, float] = {}
        self._outbox: dict[tuple, tuple] = {}
        self._outbox_inflight: dict[tuple, bool] = {}
        self._deliver.connect(lambda cb, value: cb(value))

    @staticmethod
    def available() -> bool:
        return bandcamp_http_impersonation_available()

    @staticmethod
    def _key(url: str) -> str:
        return (url or "").strip().split("#")[0].split("?")[0].rstrip("/").lower()

    def context(self, url: str) -> Optional[FanContext]:
        return self._contexts.get(self._key(url))

    def forget(self) -> None:
        self._contexts.clear()
        self._fetched_at.clear()
        with self._pages_lock:
            self._pages.clear()

    # ------------------------------------------------------------------ plumbing

    def _with_cookie_header(self, url: str, fn: Callable[[Optional[str]], None]) -> None:
        header = self.session.cookie_header()
        if header:
            fn(header)
            return
        profile = self._profile_getter()
        if profile is None:
            fn(None)
            return
        from modules.playlist import _fan_bandcamp_cookie_header_from_profile_async

        _fan_bandcamp_cookie_header_from_profile_async(profile, url, lambda header, _cookies: fn(header))

    def _spawn(self, work: Callable[[], object], callback: Callable[[object], None], name: str) -> None:
        def run():
            try:
                result = work()
            except Exception as exc:
                logger.warning("[NativeFan] %s failed: %s", name, exc)
                result = exc
            self._deliver.emit(callback, result)

        threading.Thread(target=run, name=f"native-fan-{name}", daemon=True).start()

    def _fetch_lock(self, key: str) -> threading.Lock:
        with self._pages_lock:
            return self._fetch_locks.setdefault(key, threading.Lock())

    def _fetch_context(self, url: str, cookie_header: Optional[str]) -> FanContext:
        with self._fetch_lock(self._key(url)):
            return self._fetch_context_locked(url, cookie_header)

    def _cached_page_or_fetch(self, url: str, cookie_header: Optional[str]) -> tuple[str, bool]:
        key = self._key(url)
        with self._fetch_lock(key):
            html_text = self._pages.get(key)
            if html_text is not None:
                return html_text, True
            self._fetch_context_locked(url, cookie_header)
            return self._pages.get(key) or "", False

    def _recent_context(self, url: str, cookie_header: Optional[str], max_age_s: float = 5.0) -> FanContext:
        """Fresh enough page state: reuse a fetch from the last few seconds (album load fires several callers)."""
        key = self._key(url)
        with self._fetch_lock(key):
            ctx = self._contexts.get(key)
            if ctx is not None and time.monotonic() - self._fetched_at.get(key, 0.0) < max_age_s:
                return ctx
            return self._fetch_context_locked(url, cookie_header)

    def _fetch_context_locked(self, url: str, cookie_header: Optional[str]) -> FanContext:
        headers = {"Cookie": cookie_header} if cookie_header else {}
        resp = _http("GET", url, headers=headers, timeout=15)
        _raise_if_client_challenge(resp, url)
        if cookie_header:
            self.session.merge_response_cookies(resp)
        if resp.status_code >= 400:
            raise FanActionError(f"HTTP {resp.status_code} for {url}")
        ctx = parse_fan_context(resp.text, url)
        key = self._key(url)
        self._contexts[key] = ctx
        self._fetched_at[key] = time.monotonic()
        with self._pages_lock:
            self._pages[key] = resp.text
            self._pages.move_to_end(key)
            while len(self._pages) > 4:
                self._pages.popitem(last=False)
        return ctx

    def _post(self, ctx: FanContext, endpoint: str, fields: dict, cookie_header: str) -> dict:
        url = f"{ctx.origin}/{endpoint}"
        headers = {
            "Cookie": cookie_header,
            "Accept": "application/json, text/javascript, */*; q=0.01",
            "X-Requested-With": "XMLHttpRequest",
            "Origin": ctx.origin,
            "Referer": ctx.page_url,
        }
        for _attempt in range(3):
            data = {k: str(v) for k, v in fields.items() if v is not None}
            data["crumb"] = ctx.crumbs.get(endpoint, "")
            resp = _http("POST", url, data=data, headers=headers, timeout=15)
            _raise_if_client_challenge(resp, url)
            self.session.merge_response_cookies(resp)
            try:
                body = resp.json()
            except Exception:
                raise FanActionError(f"{endpoint}: HTTP {resp.status_code}, non-JSON response")
            if isinstance(body, dict) and body.get("error") == "invalid_crumb" and body.get("crumb"):
                ctx.crumbs[endpoint] = body["crumb"]
                continue
            if resp.status_code >= 400 or (isinstance(body, dict) and (body.get("error") or body.get("error_message"))):
                logger.warning("[NativeFan] %s rejected (HTTP %s): %s", endpoint, resp.status_code, str(body)[:300])
                message = body.get("error_message") if isinstance(body, dict) else None
                if not isinstance(message, str) or not message.strip():
                    message = "Bandcamp rejected the request (try signing in again)"
                raise FanActionError(message)
            return body if isinstance(body, dict) else {"ok": True}
        raise FanActionError(f"{endpoint}: crumb refresh did not converge")

    def _action(self, url: str, name: str, work: Callable[[FanContext, str], object], callback) -> None:
        def with_header(header: Optional[str]) -> None:
            if not header:
                callback(FanActionError("not signed in"))
                return

            def job():
                ctx = self.context(url) or self._fetch_context(url, header)
                if not ctx.fan_id:
                    ctx = self._fetch_context(url, header)
                if not ctx.fan_id:
                    raise FanActionError("not signed in (no fan id on page)")
                return work(ctx, header)

            self._spawn(job, callback, name)

        self._with_cookie_header(url, with_header)

    # ------------------------------------------------------------------ public API

    def touch_session(self, callback: Optional[Callable[[object], None]] = None) -> None:
        """Soft-refresh cookies against Bandcamp (startup / keep-alive).

        Lets Bandcamp rotate or extend ``identity`` Max-Age across app launches without
        requiring a re-login. callback receives ``{"ok": bool, "logged_in": bool, ...}``.
        """

        def job():
            header = self.session.cookie_header()
            if not header:
                return {"ok": False, "logged_in": False, "reason": "no_session"}
            # Prefer a release-ish host that usually embeds data-fan; homepage often omits it.
            touch_url = "https://bandcamp.com/"
            try:
                resp = _http(
                    "GET",
                    touch_url,
                    headers={"Cookie": header, "Accept": "text/html,application/xhtml+xml"},
                    timeout=20,
                )
            except Exception as exc:
                logger.warning("[NativeFan] session touch request failed: %s", exc)
                still = self.session.has_identity()
                return {
                    "ok": still,
                    "logged_in": still,
                    "reason": "touch_request_failed",
                    "error": str(exc),
                }
            challenged = False
            try:
                _raise_if_client_challenge(resp, touch_url)
            except FanActionError:
                challenged = True
            if not challenged:
                self.session.merge_response_cookies(resp)
            still = self.session.cookie_header() is not None
            logged_in = False
            username = None
            if not challenged:
                try:
                    ctx = parse_fan_context(resp.text or "", touch_url)
                    logged_in = bool(ctx.state.get("logged_in") or ctx.fan_id)
                    username = ctx.state.get("username")
                except Exception:
                    logged_in = False
            # Homepage often omits data-fan even when identity cookies are valid — don't
            # treat that as logout while the session file still has credentials.
            if still and not logged_in and self.session.has_identity():
                logged_in = True
            logger.info(
                "[NativeFan] session touch: http=%s ok=%s logged_in=%s user=%s challenged=%s",
                getattr(resp, "status_code", "?"),
                still,
                logged_in,
                username or "?",
                challenged,
            )
            return {
                "ok": still,
                "logged_in": bool(logged_in and still),
                "username": username,
                "status_code": getattr(resp, "status_code", None),
                "challenged": challenged,
            }

        self._spawn(job, callback or (lambda _r: None), "session-touch")

    def fetch_state(self, url: str, callback: Callable[[object], None]) -> None:
        """callback(state dict | Exception). Page state is at most a few seconds old."""

        def with_header(header: Optional[str]) -> None:
            self._spawn(lambda: dict(self._recent_context(url, header).state), deliver, "state")

        def deliver(result):
            if isinstance(result, dict):
                if result.get("logged_in"):
                    result.update(self.pending_changes(url))
                elif self.session.has_identity() and self.session.cookie_header():
                    # Page HTML can lag / omit fan blobs; cookies still mean signed in.
                    held = dict(result)
                    held["logged_in"] = True
                    held["_held_session"] = True
                    held.update(self.pending_changes(url))
                    callback(held)
                    return
            callback(result)

        self._with_cookie_header(url, with_header)

    def pending_changes(self, url: str) -> dict:
        """Queued or in-flight toggles for ``url`` as state keys, so a refresh doesn't undo a tap."""
        names = {"wishlist": "wishlisted", "follow": "following"}
        key = self._key(url)
        out = {names[kind]: value for (kind, k), value in self._outbox_inflight.items() if k == key}
        out.update({names[kind]: value for (kind, k), (value, _cb) in self._outbox.items() if k == key})
        return out

    def page_extras(self, url: str, callback: Callable[[object], None]) -> None:
        """callback({"bio": dict | None, "supporters_html": str | None} | Exception).

        Reuses the page fetched for fan state when it is still cached."""
        from modules.native.page_extras import artist_bio_from_html, supporters_html_from_html

        def with_header(header: Optional[str]) -> None:
            def job():
                html_text, cached = self._cached_page_or_fetch(url, header)
                extras = {"bio": artist_bio_from_html(html_text), "supporters_html": supporters_html_from_html(html_text)}
                logger.info("[NativeFan] page extras for %s (cached page=%s): bio=%s supporters=%s", url, cached,
                            bool(extras["bio"]), bool(extras["supporters_html"]))
                return extras

            self._spawn(job, callback, "page-extras")

        if self._key(url) in self._pages:
            with_header(None)
        else:
            self._with_cookie_header(url, with_header)

    def verify_session_rows(self, rows: list[dict], url: str, callback: Callable[[object], None]) -> None:
        """Check candidate cookie rows against Bandcamp; on success save them. callback(state | Exception)."""
        # One value per cookie name (last wins) so we don't send conflicting duplicates to Bandcamp.
        by_name: dict[str, str] = {}
        for r in rows:
            name = r.get("name")
            if not name:
                continue
            by_name[str(name)] = str(r.get("value") or "")
        header = "; ".join(f"{k}={v}" for k, v in by_name.items())

        def job():
            if not header:
                raise FanActionError("no Bandcamp cookies")
            if by_name.get("js_logged_in") != "1" and "identity" not in by_name:
                raise FanActionError("not signed in (missing session cookies)")
            # Prefer the album/track URL (data-fan). If that page doesn't report logged_in, try homepage
            # data-blob identities as a second opinion before failing.
            targets = []
            primary = (url or "").strip() or "https://bandcamp.com"
            targets.append(primary)
            if "bandcamp.com" not in primary.lower() or primary.rstrip("/").lower() == "https://bandcamp.com":
                pass
            else:
                targets.append("https://bandcamp.com")
            last_err = FanActionError("not signed in")
            ctx = None
            for target in targets:
                try:
                    ctx = self._fetch_context(target, header)
                except Exception as exc:
                    last_err = FanActionError(str(exc))
                    continue
                if ctx.state.get("logged_in") or ctx.fan_id:
                    if not ctx.state.get("logged_in"):
                        ctx.state["logged_in"] = True
                    self.session.save(rows)
                    logger.info(
                        "[NativeFan] verify ok via %s (fan_id=%s username=%s cookies=%d)",
                        target[:80],
                        ctx.fan_id,
                        ctx.state.get("username") or "?",
                        len(by_name),
                    )
                    return dict(ctx.state)
                last_err = FanActionError("not signed in")
            raise last_err

        self._spawn(job, callback, "verify")

    def queue_toggle(self, kind: str, url: str, value: bool, callback: Callable[[object], None]) -> None:
        """Outbox for wishlist / follow taps: one request in flight per album and kind; taps made
        meanwhile collapse to the latest wanted value. callback gets the final result only."""
        setter = {"wishlist": self.set_wishlisted, "follow": self.set_following}[kind]
        key = (kind, self._key(url))
        self._outbox[key] = (value, callback)
        if key not in self._outbox_inflight:
            self._outbox_send(key, url, setter)

    def _outbox_send(self, key: tuple, url: str, setter) -> None:
        value, callback = self._outbox.pop(key)
        self._outbox_inflight[key] = value

        def done(result):
            sent = self._outbox_inflight.pop(key, None)
            pending = self._outbox.get(key)
            if pending is not None:
                if pending[0] == sent and not isinstance(result, Exception):
                    self._outbox.pop(key)
                    pending[1](result)
                else:
                    self._outbox_send(key, url, setter)
                return
            callback(result)

        setter(url, value, done)

    def set_wishlisted(self, url: str, wishlisted: bool, callback) -> None:
        """callback(new state dict | Exception)."""

        def work(ctx: FanContext, header: str):
            if ctx.state.get("purchased"):
                raise FanActionError("already purchased")
            endpoint = "collect_item_cb" if wishlisted else "uncollect_item_cb"
            self._post(ctx, endpoint, {
                "fan_id": ctx.fan_id,
                "item_id": ctx.item_id,
                "item_type": ctx.item_type,
                "band_id": ctx.band_id,
            }, header)
            ctx.state["wishlisted"] = wishlisted
            return dict(ctx.state)

        self._action(url, "wishlist", work, callback)

    def set_following(self, url: str, following: bool, callback) -> None:
        """callback((new state dict, mailing_list_info | None) | Exception)."""

        def work(ctx: FanContext, header: str):
            body = self._post(ctx, "fan_follow_band_cb", {
                "fan_id": ctx.fan_id,
                "band_id": ctx.band_id,
                "action": "follow" if following else "unfollow",
            }, header)
            now = bool(body.get("is_following", following))
            ctx.state["following"] = now
            info = body.get("mailing_list_info") if now else None
            return dict(ctx.state), (info if isinstance(info, dict) else None)

        self._action(url, "follow", work, callback)

    def join_mailing_list(self, url: str, callback=None) -> None:
        def work(ctx: FanContext, header: str):
            return self._post(ctx, "band_follow_email_opt_in_cb", {"band_id": ctx.band_id}, header)

        self._action(url, "mailing-list", work, callback or (lambda _r: None))

    def server_logout(self, callback: Callable[[object], None]) -> None:
        """End the Bandcamp session server-side (best effort); the caller wipes local cookies."""

        def with_header(header: Optional[str]) -> None:
            def job():
                if header:
                    try:
                        _http(
                            "GET",
                            "https://bandcamp.com/logout?from=menubar",
                            headers={"Cookie": header},
                            timeout=15,
                            allow_redirects=False,
                        )
                    except Exception as exc:
                        logger.warning("[NativeFan] server logout request failed: %s", exc)
                self.session.clear()
                self.forget()
                return True

            self._spawn(job, callback, "logout")

        self._with_cookie_header("https://bandcamp.com", with_header)
