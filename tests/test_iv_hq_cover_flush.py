"""IV HQ cover flush must not clear pending while HQ tier is still loading."""

from __future__ import annotations

from types import SimpleNamespace

import pytest


@pytest.fixture(scope="module")
def _qapp():
    from PySide6.QtWidgets import QApplication

    app = QApplication.instance()
    if app is None:
        try:
            app = QApplication([])
        except Exception as exc:
            pytest.skip(f"cannot create QApplication: {exc}")
    return app


def test_flush_keeps_pending_when_hq_tier_not_ready_yet(_qapp):
    from PySide6.QtCore import QObject
    from PySide6.QtGui import QPixmap

    from modules.iv_canvas_offload import (
        _flush_pending_iv_hq_cover_push,
        _iv_album_hq_tier_available,
    )

    mobile = QPixmap(700, 700)
    mobile.fill(1)
    host = QObject()
    host._iv_pending_hq_cover_after_load = True
    host._iv_hq_flush_attempts = 0
    host._iv_hq_cover_flush_timer = None
    host._last_cover_push_key = None
    host._last_cover_delivered_logical_key = None
    host._cover_delivery_pending_logical = None
    host.active = True
    dlg = SimpleNamespace(
        _iv_canvas_offload_active=True,
        _image_viewer_showing_artist=False,
        _iv_closing=False,
    )
    pw = SimpleNamespace(
        _current_cover_art_url="https://f4.bcbits.com/img/a2466680073_5.jpg",
        _current_cover_art_page_url="https://marisaanderson.bandcamp.com/album/the-anthology-of-unamerican-folk-music",
        _iv_navigation_target_url=None,
        _url_we_are_loading=None,
        is_loading=False,
        _cover_art_cache={
            "https://f4.bcbits.com/img/a2466680073_5.jpg": mobile,
        },
        settings={"bandcamp_hq_art_in_viewer_and_lightboxes": True},
        _iv_canvas_host=host,
        _image_viewer_dialog=dlg,
    )
    pw.hq_album_pixmap_for_image_viewer = lambda: None  # type: ignore[attr-defined]

    assert _iv_album_hq_tier_available(pw)
    _flush_pending_iv_hq_cover_push(pw, dlg)
    assert host._iv_pending_hq_cover_after_load is True
    assert host._iv_hq_flush_attempts == 1


def test_flush_clears_pending_when_hq_loaded_but_not_larger(_qapp):
    from PySide6.QtCore import QObject
    from PySide6.QtGui import QPixmap

    from modules.iv_canvas_offload import _flush_pending_iv_hq_cover_push

    mobile = QPixmap(700, 700)
    mobile.fill(1)
    hq = QPixmap(700, 700)
    hq.fill(2)
    host = QObject()
    host._iv_pending_hq_cover_after_load = True
    host._iv_hq_flush_attempts = 0
    host._iv_hq_cover_flush_timer = None
    host._last_cover_push_key = None
    host._last_cover_delivered_logical_key = None
    host._cover_delivery_pending_logical = None
    host.active = True
    dlg = SimpleNamespace(
        _iv_canvas_offload_active=True,
        _image_viewer_showing_artist=False,
        _iv_closing=False,
    )
    pw = SimpleNamespace(
        _current_cover_art_url="https://f4.bcbits.com/img/a2466680073_5.jpg",
        _current_cover_art_page_url="https://marisaanderson.bandcamp.com/album/the-anthology-of-unamerican-folk-music",
        _iv_navigation_target_url=None,
        _url_we_are_loading=None,
        is_loading=False,
        _cover_art_cache={
            "https://f4.bcbits.com/img/a2466680073_5.jpg": mobile,
        },
        settings={"bandcamp_hq_art_in_viewer_and_lightboxes": True},
        _iv_canvas_host=host,
        _image_viewer_dialog=dlg,
    )
    pw.hq_album_pixmap_for_image_viewer = lambda: hq  # type: ignore[attr-defined]

    _flush_pending_iv_hq_cover_push(pw, dlg)
    assert host._iv_pending_hq_cover_after_load is False
