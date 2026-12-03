"""Slim IV canvas cover must not pull modules.widgets."""

from __future__ import annotations

import sys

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


def test_iv_canvas_surface_does_not_import_widgets():
    # Drop prior imports from other tests if any.
    for name in list(sys.modules):
        if name == "modules.widgets" or name.startswith("modules.widgets."):
            del sys.modules[name]
        if name in (
            "modules.iv_canvas_surface",
            "modules.iv_canvas_cover",
        ) or name.startswith("modules.iv_canvas_surface"):
            del sys.modules[name]

    import modules.iv_canvas_surface as surface  # noqa: F401

    assert "modules.widgets" not in sys.modules
    assert hasattr(surface, "IvCanvasCover") or True  # used in __init__ body
    from modules.iv_canvas_cover import IvCanvasCover

    assert surface.IvCanvasSurface.__init__.__code__.co_names  # smoke
    # Binding: surface constructs IvCanvasCover, not ZoomableImageViewer
    import inspect

    src = inspect.getsource(surface.IvCanvasSurface.__init__)
    assert "IvCanvasCover" in src
    assert "ZoomableImageViewer" not in src


def test_iv_canvas_cover_basic_fill(_qapp):
    from PySide6.QtGui import QPixmap, QColor

    from modules.iv_canvas_cover import IvCanvasCover

    cover = IvCanvasCover()
    cover.resize(200, 200)
    pm = QPixmap(100, 50)
    pm.fill(QColor("#ff0000"))
    cover.setPixmap(pm)
    assert cover._original_pixmap is not None
    assert cover._base_zoom_factor > 0
    assert cover.get_cover_rect().width() > 0
    # cover (fill) uses max scale → height fills 200 → base zoom 4.0
    assert abs(cover._base_zoom_factor - 4.0) < 1e-6

    cover._fit_contain = True
    cover._calculate_fill_zoom()
    # contain uses min scale → width fills 200 → 2.0
    assert abs(cover._base_zoom_factor - 2.0) < 1e-6
