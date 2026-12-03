"""Tests for IV fullscreen letterbox scaling (Win32 logical fullscreen)."""

from __future__ import annotations

from unittest.mock import MagicMock

from PySide6.QtCore import Qt, QSize

from modules.widgets import ZoomableImageViewer


def _make_viewer(*, label_wh: tuple[int, int], pixmap_wh: tuple[int, int] = (2000, 2000)):
    viewer = ZoomableImageViewer.__new__(ZoomableImageViewer)
    viewer._dialog_ref = None
    viewer._screen_ref = None
    viewer._fit_contain = False
    pm = MagicMock()
    pm.isNull.return_value = False
    pm.width.return_value = pixmap_wh[0]
    pm.height.return_value = pixmap_wh[1]
    pm.size.return_value = QSize(*pixmap_wh)
    viewer._original_pixmap = pm
    viewer.size = MagicMock(return_value=QSize(*label_wh))
    return viewer


def test_logical_fullscreen_uses_letterbox_scale_not_cover():
    viewer = _make_viewer(label_wh=(1920, 1080))
    dlg = MagicMock()
    dlg.windowState.return_value = Qt.WindowState.WindowNoState
    dlg._fullscreen = True
    dlg.width.return_value = 1920
    dlg.height.return_value = 1080
    viewer._dialog_ref = dlg

    viewer._calculate_fill_zoom()

    scale_x = 1920 / 2000
    scale_y = 1080 / 2000
    assert viewer._base_zoom_factor == scale_y


def test_windowed_uses_cover_scale():
    viewer = _make_viewer(label_wh=(635, 635))
    dlg = MagicMock()
    dlg.windowState.return_value = Qt.WindowState.WindowNoState
    dlg._fullscreen = False
    viewer._dialog_ref = dlg

    viewer._calculate_fill_zoom()

    scale_x = 635 / 2000
    scale_y = 635 / 2000
    assert viewer._base_zoom_factor == max(scale_x, scale_y)


def test_qt_fullscreen_still_detected():
    viewer = _make_viewer(label_wh=(1920, 1080))
    dlg = MagicMock()
    dlg.windowState.return_value = Qt.WindowState.WindowFullScreen
    viewer._dialog_ref = dlg

    assert viewer._is_viewer_fullscreen() is True


def test_apply_cover_transform_recalculates_zoom_in_fullscreen(monkeypatch):
    from modules.iv_canvas_surface import IvCanvasSurface

    surface = IvCanvasSurface.__new__(IvCanvasSurface)
    surface._fullscreen = False
    surface._settings = {}
    surface._viz = MagicMock()

    cover = MagicMock()
    cover._base_zoom_factor = 0.3175  # stale windowed cover zoom
    cover._zoom_factor = 0.3175
    cover._min_zoom = 0.3175
    cover._fit_contain = False
    cover._pan_offset = MagicMock()
    cover.rect = MagicMock(return_value=MagicMock())
    surface.cover = cover
    surface.width = MagicMock(return_value=1920)
    surface.height = MagicMock(return_value=1080)
    surface.rect = MagicMock(
        return_value=MagicMock(
            width=MagicMock(return_value=1920),
            height=MagicMock(return_value=1080),
        )
    )

    def _calc():
        cover._base_zoom_factor = 0.54

    cover._calculate_fill_zoom = _calc
    cover._update_display = MagicMock()

    surface.apply_cover_transform(
        {
            "fullscreen": True,
            "zoom": 0.3175,
            "base_zoom": 0.3175,
            "w": 635,
            "h": 635,
        }
    )

    assert surface._fullscreen is True
    assert cover._zoom_factor == 0.54
    assert cover._base_zoom_factor == 0.54
    cover.setGeometry.assert_called_once()
    cover.resize.assert_not_called()
