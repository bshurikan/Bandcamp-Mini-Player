"""Hidden stand-in for the main ``QWebEngineView`` when native playback is active.

The window's load lifecycle (overlay, theme, deferred tracklist/cover work, autoplay plan) is driven by
``loadStarted`` / ``loadFinished`` / ``urlChanged`` and ``url()``. This widget keeps that contract while
the release is resolved by the native engine instead of rendered by Chromium. Page scripts are answered
by the bridge: a few shared extract scripts map to native data, everything else completes with ``None``.
"""

from __future__ import annotations

import logging
from typing import Any, Callable, Optional

from PySide6.QtCore import QObject, QTimer, QUrl, Signal
from PySide6.QtWidgets import QWidget

logger = logging.getLogger(__name__)


class _Inert:
    """Absorbs WebEngine-only configuration calls (profile/settings/actions)."""

    def __getattr__(self, _name: str) -> Callable[..., Any]:
        return lambda *a, **k: None

    def __bool__(self) -> bool:
        return False


class NativePage(QObject):
    loadStarted = Signal()
    loadProgress = Signal(int)
    loadFinished = Signal(bool)
    urlChanged = Signal(QUrl)
    titleChanged = Signal(str)
    renderProcessTerminated = Signal(int, int)

    def __init__(self, view: "NativeWebView") -> None:
        super().__init__(view)
        self._view = view
        self._loading = False

    def runJavaScript(self, script: str, *args) -> None:
        callback = None
        if args and callable(args[-1]):
            callback = args[-1]
        result = self._view.script_handler(script) if self._view.script_handler else None
        if callback is not None:
            QTimer.singleShot(0, lambda r=result, cb=callback: _safe_call(cb, r))

    native_run_javascript = runJavaScript

    def isLoading(self) -> bool:
        return self._loading

    def url(self) -> QUrl:
        return self._view.url()

    def title(self) -> str:
        return self._view.title()

    def profile(self) -> _Inert:
        return _Inert()

    def settings(self) -> _Inert:
        return _Inert()

    def action(self, *_a) -> None:
        return None

    def setDevToolsPage(self, *_a) -> None:
        pass

    def triggerAction(self, *_a) -> None:
        pass


def _safe_call(cb: Callable, result: Any) -> None:
    try:
        cb(result)
    except RuntimeError:
        pass
    except Exception:
        logger.debug("[Native] page script callback failed", exc_info=True)


class NativeWebView(QWidget):
    """Zero-size hidden widget exposing the subset of ``QWebEngineView`` the window uses."""

    def __init__(self, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.setFixedSize(0, 0)
        self._url = QUrl()
        self._title = ""
        self._zoom = 1.0
        self._page = NativePage(self)
        self.script_handler: Optional[Callable[[str], Any]] = None
        self.navigate_handler: Optional[Callable[[str], None]] = None
        self.stop_handler: Optional[Callable[[], None]] = None

    # -- QWebEngineView surface -------------------------------------------------

    def page(self) -> NativePage:
        return self._page

    def setPage(self, _page) -> None:
        pass

    def url(self) -> QUrl:
        return QUrl(self._url)

    def title(self) -> str:
        return self._title

    def setUrl(self, url) -> None:
        qurl = url if isinstance(url, QUrl) else QUrl(str(url))
        self._url = QUrl(qurl)
        self._page._loading = True
        self._page.urlChanged.emit(QUrl(qurl))
        self._page.loadStarted.emit()
        if self.navigate_handler:
            self.navigate_handler(qurl.toString())

    load = setUrl

    def reload(self) -> None:
        if not self._url.isEmpty():
            self.setUrl(self._url)

    def stop(self) -> None:
        if self.stop_handler:
            self.stop_handler()

    def setZoomFactor(self, factor: float) -> None:
        self._zoom = float(factor)

    def zoomFactor(self) -> float:
        return self._zoom

    # -- bridge callbacks -------------------------------------------------------

    def finish_load(self, ok: bool, title: str = "") -> None:
        self._page._loading = False
        if title:
            self._title = title
            self._page.titleChanged.emit(title)
        if ok:
            self._page.loadProgress.emit(100)
        self._page.loadFinished.emit(bool(ok))
