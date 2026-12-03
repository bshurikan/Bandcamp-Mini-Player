"""IV URL-load overlay: dim + Bandcamp spinner/text (canvas subprocess + optional chrome)."""

from __future__ import annotations

from pathlib import Path
from typing import Optional

from PySide6.QtCore import (
    Qt,
    QObject,
    Signal,
    Property,
    QPropertyAnimation,
    QEasingCurve,
    QRect,
)
from PySide6.QtGui import (
    QPixmap,
    QPainter,
    QColor,
    QBrush,
    QPen,
    QConicalGradient,
)
from PySide6.QtWidgets import QWidget

# Match image_viewer_loading_overlay in player_widgets (semi-transparent dim).
IV_URL_LOAD_OVERLAY_ALPHA = 180


def _bandcamp_logo_pixmap() -> Optional[QPixmap]:
    logo_path = (
        Path(__file__).resolve().parent.parent
        / "Logo"
        / "bandcamp-button-circle-line-aqua-128.png"
    )
    if not logo_path.is_file():
        return None
    pm = QPixmap(str(logo_path))
    if pm.isNull():
        return None
    return pm.scaled(
        50,
        50,
        Qt.AspectRatioMode.KeepAspectRatio,
        Qt.TransformationMode.SmoothTransformation,
    )


class _LoadingAnimationProps(QObject):
    rotation_angle_changed = Signal(float)
    pulse_opacity_changed = Signal(float)

    def __init__(self) -> None:
        super().__init__()
        self._rotation_angle = 0.0
        self._pulse_opacity = 1.0

    def get_rotation_angle(self) -> float:
        return self._rotation_angle

    def set_rotation_angle(self, value: float) -> None:
        self._rotation_angle = float(value)
        self.rotation_angle_changed.emit(self._rotation_angle)

    def get_pulse_opacity(self) -> float:
        return self._pulse_opacity

    def set_pulse_opacity(self, value: float) -> None:
        self._pulse_opacity = float(value)
        self.pulse_opacity_changed.emit(self._pulse_opacity)

    rotation_angle = Property(float, get_rotation_angle, set_rotation_angle)
    pulse_opacity = Property(float, get_pulse_opacity, set_pulse_opacity)


class IvUrlLoadingOverlay(QWidget):
    """Full IV URL-load overlay: dim layer + spinner, logo, Loading… text, and dots."""

    def __init__(self, parent: QWidget | None = None, *, draw_dim: bool = True) -> None:
        super().__init__(parent)
        self._draw_dim = bool(draw_dim)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, False)
        self.setAutoFillBackground(False)
        self.hide()

        self._logo_pixmap = _bandcamp_logo_pixmap()
        self._props = _LoadingAnimationProps()
        self._props.rotation_angle_changed.connect(self.update)
        self._props.pulse_opacity_changed.connect(self.update)

        self._rotation_animation = QPropertyAnimation(self._props, b"rotation_angle")
        self._rotation_animation.setDuration(1500)
        self._rotation_animation.setStartValue(360)
        self._rotation_animation.setEndValue(0)
        self._rotation_animation.setLoopCount(-1)
        self._rotation_animation.setEasingCurve(QEasingCurve.Type.Linear)

        self._pulse_animation = QPropertyAnimation(self._props, b"pulse_opacity")
        self._pulse_animation.setDuration(1500)
        self._pulse_animation.setStartValue(0.4)
        self._pulse_animation.setEndValue(1.0)
        self._pulse_animation.setLoopCount(1)
        self._pulse_animation.setEasingCurve(QEasingCurve.Type.InOutSine)

        self._pulse_animation_reverse = QPropertyAnimation(self._props, b"pulse_opacity")
        self._pulse_animation_reverse.setDuration(1500)
        self._pulse_animation_reverse.setStartValue(1.0)
        self._pulse_animation_reverse.setEndValue(0.4)
        self._pulse_animation_reverse.setLoopCount(1)
        self._pulse_animation_reverse.setEasingCurve(QEasingCurve.Type.InOutSine)

        self._pulse_animation.finished.connect(self._pulse_animation_reverse.start)
        self._pulse_animation_reverse.finished.connect(self._pulse_animation.start)

        self._rotation_animation.valueChanged.connect(self.update)
        self._pulse_animation.valueChanged.connect(self.update)
        self._pulse_animation_reverse.valueChanged.connect(self.update)

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        parent = self.parentWidget()
        if parent is not None and self.geometry() != parent.rect():
            self.setGeometry(parent.rect())

    def paintEvent(self, event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)

        if self._draw_dim:
            painter.setBrush(QBrush(QColor(0, 0, 0, IV_URL_LOAD_OVERLAY_ALPHA)))
            painter.setPen(QPen(QColor(255, 255, 255, 30), 1))
            painter.drawRect(self.rect())

        center_x = self.width() / 2
        center_y = self.height() / 2
        loader_radius = 30
        loader_width = 4
        loader_center_y = center_y - 15

        pen = QPen()
        pen.setWidth(loader_width)
        pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        conical_gradient = QConicalGradient(
            center_x, loader_center_y, self._props._rotation_angle
        )
        conical_gradient.setColorAt(0.0, QColor(29, 160, 195))
        conical_gradient.setColorAt(0.25, QColor(20, 140, 175))
        conical_gradient.setColorAt(0.5, QColor(15, 120, 155))
        conical_gradient.setColorAt(0.75, QColor(20, 140, 175))
        conical_gradient.setColorAt(1.0, QColor(29, 160, 195))
        pen.setBrush(conical_gradient)
        painter.setPen(pen)

        loader_rect = QRect(
            int(center_x - loader_radius),
            int(loader_center_y - loader_radius),
            int(loader_radius * 2),
            int(loader_radius * 2),
        )
        start_angle = int(self._props._rotation_angle * 16)
        span_angle = int(270 * 16)
        painter.drawArc(loader_rect, start_angle, span_angle)

        logo = self._logo_pixmap
        if logo is not None and not logo.isNull():
            logo_x = int(center_x - logo.width() / 2)
            logo_y = int(loader_center_y - logo.height() / 2)
            painter.drawPixmap(logo_x, logo_y, logo)

        text_color = QColor(220, 220, 220)
        text_color.setAlphaF(self._props._pulse_opacity)
        painter.setPen(text_color)
        font = painter.font()
        font.setPointSize(14)
        font.setBold(True)
        painter.setFont(font)

        text = "Loading..."
        font_metrics = painter.fontMetrics()
        text_rect = font_metrics.boundingRect(text)
        text_x = int(center_x - text_rect.width() / 2)
        text_y = int(loader_center_y + loader_radius + 20 + font_metrics.ascent())
        painter.drawText(text_x, text_y, text)

        dot_radius = 4
        dot_spacing = 12
        dots_start_x = center_x - (dot_spacing * 1.5)
        dots_y = text_y + font_metrics.descent() + 8

        for i in range(3):
            dot_x = dots_start_x + (i * dot_spacing)
            dot_opacity = max(0.3, self._props._pulse_opacity - (i * 0.2))
            base_color = QColor(29, 160, 195)
            dot_brightness = 1.0 + (i * 0.15)
            dot_color = QColor(
                min(255, int(base_color.red() * dot_brightness)),
                min(255, int(base_color.green() * dot_brightness)),
                min(255, int(base_color.blue() * dot_brightness)),
            )
            dot_color.setAlphaF(dot_opacity)
            painter.setBrush(QBrush(dot_color))
            painter.setPen(Qt.PenStyle.NoPen)
            painter.drawEllipse(
                int(dot_x - dot_radius),
                int(dots_y - dot_radius),
                dot_radius * 2,
                dot_radius * 2,
            )

        painter.end()

    def _start_animations(self) -> None:
        if self._rotation_animation.state() != QPropertyAnimation.State.Running:
            self._rotation_animation.start()
        if self._pulse_animation.state() != QPropertyAnimation.State.Running:
            self._pulse_animation.start()
        if self._pulse_animation_reverse.state() == QPropertyAnimation.State.Running:
            self._pulse_animation_reverse.stop()

    def _stop_animations(self) -> None:
        self._rotation_animation.stop()
        self._pulse_animation.stop()
        self._pulse_animation_reverse.stop()

    def show_loading(self) -> None:
        parent = self.parentWidget()
        if parent is not None:
            self.setGeometry(parent.rect())
        self.show()
        self.raise_()
        self._start_animations()

    def hide_loading(self) -> None:
        self._stop_animations()
        self.hide()
