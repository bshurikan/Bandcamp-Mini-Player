"""Stand-alone Bandcamp sign-in window for native playback mode.

The only place a browser is still needed: Bandcamp's login form (reCAPTCHA, 2FA, email confirmation).
QtWebEngine is imported lazily when the window opens. Once Bandcamp confirms the captured cookies belong
to a signed-in fan, they are saved to the native session file and the window closes itself.

A themed loading overlay covers the first blank Chromium paint. After load we inject only a slim
themed scrollbar (no cookie-banner auto-click — that never worked and was dropped).
"""

from __future__ import annotations

import json
import logging
from typing import Optional

from PySide6.QtCore import QTimer, QUrl, Qt, Signal
from PySide6.QtWidgets import QDialog, QLabel, QVBoxLayout, QWidget

logger = logging.getLogger(__name__)

LOGIN_URL = "https://bandcamp.com/login"


def _palette_from_parent(parent) -> dict:
    try:
        if parent is not None and hasattr(parent, "get_palette"):
            p = parent.get_palette()
            if isinstance(p, dict) and p:
                return dict(p)
    except Exception:
        pass
    return {
        "bg_main": "#2b2b2b",
        "text_primary": "#e0e0e0",
        "text_secondary": "#b0b0b0",
        "accent": "#4a90e2",
        "border": "#3a3a3a",
        "bg_hover": "#3a3a3a",
    }


class NativeLoginWindow(QDialog):
    loggedIn = Signal()

    def __init__(self, profile, settings: dict, fan_client, verify_url: str, parent=None) -> None:
        super().__init__(parent)
        from PySide6.QtWebEngineCore import QWebEnginePage
        from PySide6.QtWebEngineWidgets import QWebEngineView

        from modules.login_captcha_hardening import (
            LEGACY_DESKTOP_LOGIN_UA,
            apply_login_bundle_a,
            bundle_a_enabled,
            login_auth_zoom_factor,
            normalize_login_captcha_hardening_mode,
        )

        self.setWindowTitle("Sign in to Bandcamp")
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose, True)
        self.resize(420, 560)
        self._profile = profile
        self._fan = fan_client
        self._verify_url = verify_url
        self._palette = _palette_from_parent(parent)
        self._saved_ua = profile.httpUserAgent()
        self._succeeded = False
        self._finished = False
        self._checking = False
        self._form_ready = False

        self._root = QWidget(self)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(self._root)
        root_layout = QVBoxLayout(self._root)
        root_layout.setContentsMargins(0, 0, 0, 0)

        self.view = QWebEngineView(self._root)
        self.page = QWebEnginePage(profile, self.view)
        self.view.setPage(self.page)
        root_layout.addWidget(self.view)

        bg = self._palette.get("bg_main", "#2b2b2b")
        fg = self._palette.get("text_primary", "#e0e0e0")
        muted = self._palette.get("text_secondary", "#b0b0b0")
        accent = self._palette.get("accent", "#4a90e2")
        self.setStyleSheet(f"QDialog {{ background-color: {bg}; }}")
        self._overlay = QLabel(self._root)
        self._overlay.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._overlay.setText(
            f'<div style="color:{fg};font-size:15px;font-weight:600;">Signing in to Bandcamp</div>'
            f'<div style="color:{muted};font-size:12px;margin-top:8px;">Preparing a secure sign-in form…</div>'
            f'<div style="color:{accent};font-size:11px;margin-top:18px;">● ● ●</div>'
        )
        self._overlay.setStyleSheet(
            f"QLabel {{ background-color: {bg}; color: {fg}; border: none; padding: 24px; }}"
        )
        self._overlay.raise_()

        mode = normalize_login_captcha_hardening_mode(settings or {})
        if bundle_a_enabled(mode):
            apply_login_bundle_a(
                profile,
                self.page.settings(),
                self.view,
                login_zoom_factor=login_auth_zoom_factor(settings or {}),
            )
        else:
            profile.setHttpUserAgent(LEGACY_DESKTOP_LOGIN_UA)

        self._check_timer = QTimer(self)
        self._check_timer.setSingleShot(True)
        self._check_timer.timeout.connect(self._check_signed_in)
        # Cookies Bandcamp sets while this window is open. The profile's persisted cookies are often not
        # exportable through Qt, so a session created here is the one we can reliably hand to HTTP.
        self._seen: dict[tuple, dict] = {}
        self._reset_stage = ""
        self._handoff = False  # True once js_logged_in lands: cover the post-login redirect and finish ASAP
        self._handoff_retries = 0
        self._identity_wait_ticks = 0
        self._store = profile.cookieStore()
        self._store.cookieAdded.connect(self._on_cookie_added)
        self._store.cookieRemoved.connect(self._on_cookie_removed)
        self.page.loadFinished.connect(self._on_load_finished)
        self.page.urlChanged.connect(self._on_url_changed)
        # A navigation started in the same tick the lazily-created profile comes up can stall on a
        # blank page (a manual refresh fixes it), so load once the window is shown and retry if stuck.
        self._first_load_done = False
        self._load_attempts = 0
        # Start signed out: a leftover browser session can't be exported and would force a logout detour.
        self._store.deleteAllCookies()
        QTimer.singleShot(250, self._start_first_load)
        logger.info("[NativeLogin] opened %s (captcha hardening=%s)", LOGIN_URL, mode)

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        if getattr(self, "_overlay", None) is not None:
            self._overlay.setGeometry(self._root.rect())

    def showEvent(self, event) -> None:
        super().showEvent(event)
        if getattr(self, "_overlay", None) is not None:
            self._overlay.setGeometry(self._root.rect())
            self._overlay.raise_()

    def _start_first_load(self) -> None:
        if self._finished or self._first_load_done:
            return
        self._load_attempts += 1
        if self._load_attempts > 1:
            logger.info("[NativeLogin] sign-in page stalled; reloading (attempt %d)", self._load_attempts)
        self.view.load(QUrl(LOGIN_URL))
        if self._load_attempts < 4:
            QTimer.singleShot(2500 if self._load_attempts == 1 else 8000, self._start_first_load)

    def _page_ready_js(self) -> str:
        """Inject themed scrollbar CSS and report when the login form is ready."""
        p = self._palette
        bg = p.get("bg_main", "#2b2b2b")
        handle = p.get("accent") or p.get("scroll_handle") or "#4a90e2"
        handle_hover = p.get("accent_hover") or handle
        css = (
            f"::-webkit-scrollbar{{width:12px;height:12px;}}"
            f"::-webkit-scrollbar-track{{background:{bg};}}"
            f"::-webkit-scrollbar-thumb{{background:{handle};border-radius:3px;"
            f"border-style:solid;border-color:{bg};"
            f"border-width:2px 4px 2px 3px;background-clip:padding-box;}}"
            f"::-webkit-scrollbar-thumb:hover{{background:{handle_hover};"
            f"border-width:2px 2px 2px 2px;border-radius:4px;background-clip:padding-box;}}"
            f"::-webkit-scrollbar-thumb:active{{background:{handle};"
            f"border-width:2px 2px 2px 2px;border-radius:4px;background-clip:padding-box;}}"
            f"::-webkit-scrollbar-corner{{background:{bg};}}"
        )
        css_js = json.dumps(css)
        return f"""
(function() {{
  var el = document.getElementById('beni-native-login-theme');
  if (!el) {{
    el = document.createElement('style');
    el.id = 'beni-native-login-theme';
    (document.head || document.documentElement).appendChild(el);
  }}
  el.textContent = {css_js};
  return !!(document.querySelector('input[type=password], input[name=password]')
    || document.querySelector('form[action*="login"] button, button[type=submit]'));
}})();
"""

    def _reveal_form(self) -> None:
        if self._form_ready or self._finished or self._handoff:
            return
        self._form_ready = True
        try:
            self._overlay.hide()
        except RuntimeError:
            pass

    def _show_handoff_overlay(self) -> None:
        """Cover Bandcamp's post-login redirect so we can close as soon as cookies verify."""
        if self._finished:
            return
        bg = self._palette.get("bg_main", "#2b2b2b")
        fg = self._palette.get("text_primary", "#e0e0e0")
        muted = self._palette.get("text_secondary", "#b0b0b0")
        accent = self._palette.get("accent", "#4a90e2")
        try:
            self._overlay.setText(
                f'<div style="color:{fg};font-size:15px;font-weight:600;">Signed in</div>'
                f'<div style="color:{muted};font-size:12px;margin-top:8px;">Finishing up…</div>'
                f'<div style="color:{accent};font-size:11px;margin-top:18px;">● ● ●</div>'
            )
            self._overlay.setStyleSheet(
                f"QLabel {{ background-color: {bg}; color: {fg}; border: none; padding: 24px; }}"
            )
            self._overlay.setGeometry(self._root.rect())
            self._overlay.show()
            self._overlay.raise_()
        except RuntimeError:
            pass

    def _begin_success_handoff(self) -> None:
        """js_logged_in is present: hide the post-login page and verify once the session cookie lands."""
        if self._finished or self._reset_stage == "logout":
            return
        if not self._handoff:
            self._handoff = True
            self._identity_wait_ticks = 0
            self._handoff_retries = 0
            self._show_handoff_overlay()
            logger.info("[NativeLogin] sign-in cookie seen; waiting for session cookies then verifying")
            # Don't keep loading Bandcamp's post-login redirect under the overlay.
            try:
                self.view.stop()
            except RuntimeError:
                pass
        self._schedule_verify_when_ready()

    def _has_session_cookies(self) -> bool:
        """True when we have both the JS flag and the HttpOnly identity cookie Bandcamp needs for HTTP."""
        logged = False
        identity = False
        for row in self._seen.values():
            name = row.get("name")
            if name == "js_logged_in" and row.get("value") == "1":
                logged = True
            elif name == "identity" and (row.get("value") or "").strip():
                identity = True
        return logged and identity

    def _schedule_verify_when_ready(self) -> None:
        if self._finished or not self._handoff:
            return
        if self._has_session_cookies():
            # Brief settle after identity so sibling cookies (client_id, etc.) can arrive too.
            self._check_timer.start(400)
            return
        self._identity_wait_ticks += 1
        if self._identity_wait_ticks <= 40:  # ~8s
            QTimer.singleShot(200, self._schedule_verify_when_ready)
            return
        logger.warning("[NativeLogin] identity cookie not observed yet; verifying with cookies we have")
        self._check_timer.start(100)

    def _apply_page_polish(self) -> None:
        """Apply scrollbar theme and drop the loading overlay once the login form is ready."""
        if self._finished or self._handoff or self._reset_stage == "logout":
            return

        def on_ready(ready) -> None:
            if ready:
                self._reveal_form()
            else:
                QTimer.singleShot(400, self._apply_page_polish)

        try:
            self.page.runJavaScript(self._page_ready_js(), on_ready)
        except RuntimeError:
            pass

    @staticmethod
    def _row(cookie) -> Optional[dict]:
        from modules.playlist import _fan_qnetwork_cookie_to_json_dict

        try:
            row = _fan_qnetwork_cookie_to_json_dict(cookie)
        except Exception:
            return None
        if "bandcamp.com" not in (row.get("domain") or "") or not row.get("name"):
            return None
        return row

    def _on_cookie_added(self, cookie) -> None:
        row = self._row(cookie)
        if row is None or self._finished:
            return
        self._seen[(row["name"], row.get("domain"), row.get("path"))] = row
        if row["name"] == "js_logged_in" and row.get("value") == "1":
            self._begin_success_handoff()
        elif self._handoff and row["name"] == "identity" and (row.get("value") or "").strip():
            # Identity often arrives after js_logged_in — kick verify as soon as we have it.
            self._schedule_verify_when_ready()

    def _on_cookie_removed(self, cookie) -> None:
        # During handoff never drop captured session cookies — Bandcamp redirects / our own
        # stop() can emit removals that would otherwise erase the session we are about to save.
        if self._handoff or self._finished:
            return
        row = self._row(cookie)
        if row is not None:
            self._seen.pop((row["name"], row.get("domain"), row.get("path")), None)

    def _on_url_changed(self, qurl) -> None:
        if self._finished or self._reset_stage == "logout" or self._handoff:
            return
        url = (qurl.toString() if qurl is not None else "") or ""
        low = url.lower()
        if "bandcamp.com" not in low:
            return
        # Left /login (or landed on login_confirmed): cover redirect and verify ASAP.
        if "/login" not in low or "login_confirmed" in low:
            if any(k[0] == "js_logged_in" and (self._seen[k].get("value") == "1") for k in self._seen):
                self._begin_success_handoff()

    def _on_load_finished(self, _ok: bool) -> None:
        self._first_load_done = True
        if self._finished:
            return
        if self._reset_stage == "logout":
            self._reset_stage = "login"
            self.view.load(QUrl(LOGIN_URL))
            return
        if self._handoff:
            return
        self._apply_page_polish()
        for delay in (300, 800, 1600):
            QTimer.singleShot(delay, self._apply_page_polish)
        self._check_timer.start(300)

    def _restart_sign_in(self) -> None:
        """Rare fallback: browser looks signed in but we never captured exportable cookies."""
        if self._reset_stage or self._finished or self._handoff:
            # Never logout during handoff — that is what wiped the fresh session and broke re-login.
            return
        logger.info("[NativeLogin] browser session not exportable; signing out so a fresh sign-in can be captured")
        self._reset_stage = "logout"
        self._form_ready = False
        try:
            self._overlay.show()
            self._overlay.raise_()
        except RuntimeError:
            pass
        self.setWindowTitle("Sign in to Bandcamp - please sign in once more")
        self.view.load(QUrl("https://bandcamp.com/logout?from=menubar"))

    def _handoff_give_up(self, reason: str) -> None:
        """Keep the window open with a clear message — do not destroy the browser session."""
        logger.warning("[NativeLogin] handoff give up: %s", reason)
        bg = self._palette.get("bg_main", "#2b2b2b")
        fg = self._palette.get("text_primary", "#e0e0e0")
        muted = self._palette.get("text_secondary", "#b0b0b0")
        try:
            self._overlay.setText(
                f'<div style="color:{fg};font-size:15px;font-weight:600;">Couldn’t confirm sign-in</div>'
                f'<div style="color:{muted};font-size:12px;margin-top:8px;">Close this window and try Login again.</div>'
            )
            self._overlay.setStyleSheet(
                f"QLabel {{ background-color: {bg}; color: {fg}; border: none; padding: 24px; }}"
            )
            self._overlay.show()
            self._overlay.raise_()
        except RuntimeError:
            pass

    def _check_signed_in(self) -> None:
        """Export the profile's Bandcamp cookies; finish if they carry a signed-in session."""
        if self._finished or self._checking:
            return
        from modules.playlist import _fan_collect_bandcamp_qnetwork_cookies_async

        self._checking = True

        def on_cookies(cookies) -> None:
            self._checking = False
            if self._finished:
                return
            merged: dict[tuple, dict] = {}
            for c in cookies or []:
                row = self._row(c)
                if row is not None:
                    merged[(row["name"], row.get("domain"), row.get("path"))] = row
            # Live cookies from this window win — they are what Bandcamp just set.
            merged.update(self._seen)
            rows = list(merged.values())
            if not rows:
                if self._handoff:
                    self._handoff_retries += 1
                    if self._handoff_retries <= 15:
                        QTimer.singleShot(400, self._check_signed_in)
                    else:
                        self._handoff_give_up("no cookies captured")
                return
            names = sorted({(r.get("name") or "") for r in rows})
            logger.info(
                "[NativeLogin] verifying with %d cookie(s): %s (identity=%s)",
                len(rows),
                ", ".join(n for n in names if n)[:200],
                "yes" if any(r.get("name") == "identity" and r.get("value") for r in rows) else "no",
            )
            # Album/track pages expose data-fan reliably; homepage often does not.
            verify_url = (self._verify_url or "").strip() or "https://bandcamp.com"
            self._checking = True
            self._fan.verify_session_rows(rows, verify_url, lambda result, n=len(rows): on_verified(result, n))

        def on_verified(result, count) -> None:
            self._checking = False
            if self._finished:
                return
            if not isinstance(result, dict):
                logger.info("[NativeLogin] not signed in yet (%s)", result)
                if self._handoff:
                    self._handoff_retries += 1
                    if self._handoff_retries <= 15:
                        QTimer.singleShot(500, self._check_signed_in)
                        return
                    self._handoff_give_up(str(result))
                    return
                if not self._reset_stage:
                    self.page.runJavaScript(
                        "document.cookie.indexOf('js_logged_in=1') >= 0",
                        lambda browser_signed_in: browser_signed_in and self._restart_sign_in(),
                    )
                return
            logger.info("[NativeLogin] signed in as %s; saved %d Bandcamp session cookie(s)",
                        result.get("username") or "?", count)
            self._succeeded = True
            self.accept()

        _fan_collect_bandcamp_qnetwork_cookies_async(self._profile, "https://bandcamp.com", on_cookies)

    def done(self, result: int) -> None:
        if not self._finished:
            self._finished = True
            try:
                self._store.cookieAdded.disconnect(self._on_cookie_added)
                self._store.cookieRemoved.disconnect(self._on_cookie_removed)
            except (RuntimeError, TypeError):
                pass
            try:
                self._profile.setHttpUserAgent(self._saved_ua)
            except RuntimeError:
                pass
            try:
                self.view.setPage(None)
                self.page.deleteLater()
            except RuntimeError:
                pass
            if self._succeeded:
                self.loggedIn.emit()
        super().done(result)


def open_login_window(profile, settings: dict, fan_client, verify_url: str, parent=None) -> Optional[NativeLoginWindow]:
    if profile is None:
        return None
    win = NativeLoginWindow(profile, settings, fan_client, verify_url, parent)
    win.show()
    win.raise_()
    win.activateWindow()
    return win
