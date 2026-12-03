"""Reusable QMenu behavior: selected QAction rows can toggle without closing the menu.

Mark actions with mark_menu_action_keep_open_on_trigger(action). Other rows keep default
Qt behavior (menu closes on activate). Subclass ToggleKeepOpenMenu instead of QMenu.
"""

from __future__ import annotations

from PySide6.QtWidgets import QMenu
from PySide6.QtGui import QAction, QKeyEvent, QMouseEvent
from PySide6.QtCore import Qt

KEEP_OPEN_ON_TRIGGER_PROP = "bandcampKeepOpenOnTrigger"


def mark_menu_action_keep_open_on_trigger(action: QAction) -> None:
    action.setProperty(KEEP_OPEN_ON_TRIGGER_PROP, True)


class ToggleKeepOpenMenu(QMenu):
    """QMenu that keeps the popup open when activating actions marked with KEEP_OPEN_ON_TRIGGER_PROP."""

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            act = self.actionAt(event.pos())
            if (
                act is not None
                and act.isEnabled()
                and bool(act.property(KEEP_OPEN_ON_TRIGGER_PROP))
            ):
                self._activate_keep_open_action(act)
                event.accept()
                return
        super().mouseReleaseEvent(event)

    def keyPressEvent(self, event: QKeyEvent) -> None:
        if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter, Qt.Key.Key_Space):
            act = self.activeAction()
            if (
                act is not None
                and act.isEnabled()
                and bool(act.property(KEEP_OPEN_ON_TRIGGER_PROP))
            ):
                self._activate_keep_open_action(act)
                event.accept()
                return
        super().keyPressEvent(event)

    def _activate_keep_open_action(self, action: QAction) -> None:
        # Use QAction.trigger() so Qt handles checkable state + signal emission (manual emit can
        # re-enter badly from QMenu.mouseReleaseEvent on PySide6).
        action.trigger()
