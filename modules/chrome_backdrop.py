"""Frame chrome strips (title bar, nav, player section) with flat or shaded fill via PlayerWindow."""
from PySide6.QtWidgets import QWidget
from PySide6.QtGui import QPainter


class ChromeBackdropWidget(QWidget):
    """Paints bg_main or a vertical shaded gradient; delegates to PlayerWindow.paint_main_chrome_backdrop."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setAutoFillBackground(False)

    def _resolve_player_window_for_chrome(self):
        w = self.window()
        if w and hasattr(w, "paint_main_chrome_backdrop"):
            return w
        p = self.parent()
        depth = 0
        while p is not None and depth < 32:
            if hasattr(p, "_get_parent_window_for_playlist"):
                pw = p._get_parent_window_for_playlist()
                if pw and hasattr(pw, "paint_main_chrome_backdrop"):
                    return pw
                return None
            p = p.parent()
            depth += 1
        return None

    def paintEvent(self, event):
        if self.property("chrome_backdrop_suspended") is True:
            super().paintEvent(event)
            return
        pw = self._resolve_player_window_for_chrome()
        painter = QPainter(self)
        r = self.rect()
        if pw is not None:
            try:
                pw.paint_main_chrome_backdrop(painter, self, r)
            except Exception:
                pass
        painter.end()
        super().paintEvent(event)
