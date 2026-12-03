"""IV viz + particles for the canvas subprocess."""

from __future__ import annotations

import logging
import time
from typing import Any, Callable, Optional

from PySide6.QtCore import Qt, QTimer, QRect
from PySide6.QtGui import QPainter

from modules import image_viewer_particles as ivp
from modules import iv_shader_effects as ivs
from modules.iv_classic_viz import IvClassicVizRuntime, iv_status_layer_chips, paint_iv_status_overlay

logger = logging.getLogger("bandcamp.iv_canvas")

_VIZ_FPS_TO_INTERVAL = {50: 20, 30: 33, 25: 40}


class IvCanvasVizEngine:
    def __init__(
        self,
        surface,
        cover_label,
        *,
        settings_getter: Callable[[], dict[str, Any]],
    ) -> None:
        self._surface = surface
        self._cover = cover_label
        self._settings_getter = settings_getter
        self._playback_getter: Callable[[], dict[str, Any]] = lambda: {}
        self._loading_getter: Callable[[], bool] = lambda: False
        self._palette_getter: Callable[[], dict[str, Any]] = lambda: {}

        from PySide6.QtWidgets import QWidget

        self._overlay = QWidget(surface)
        self._overlay.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self._overlay.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        self._overlay.setAutoFillBackground(False)
        self._overlay.hide()

        self._status_overlay = QWidget(surface)
        self._status_overlay.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self._status_overlay.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        self._status_overlay.setAutoFillBackground(False)
        self._status_overlay.hide()
        self._status_overlay.paintEvent = self._paint_status_overlay

        self._status_fps_frame_count = 0
        self._status_fps_last_time = time.time()
        self._status_fps_current = 0.0

        self._shader_widget = None
        self._classic = IvClassicVizRuntime()
        self._atmosphere_engine = ivs.ENGINE_NONE
        self._atmosphere_mode = "none"
        self._viz_mode = "none"
        self._particle_mode = "none"
        self._classic_use_theme = False
        self._shader_resize_paused = False

        self._timer = QTimer(surface)
        try:
            self._timer.setTimerType(Qt.TimerType.PreciseTimer)
        except Exception:
            pass
        self._timer.timeout.connect(self._tick)
        self._overlay.paintEvent = self._paint_overlay

    def set_playback_getter(self, fn: Callable[[], dict[str, Any]]) -> None:
        self._playback_getter = fn

    def set_loading_getter(self, fn: Callable[[], bool]) -> None:
        self._loading_getter = fn

    def set_palette_getter(self, fn: Callable[[], dict[str, Any]]) -> None:
        self._palette_getter = fn

    def _is_logical_fullscreen(self) -> bool:
        try:
            if hasattr(self._surface, "is_logical_fullscreen"):
                return bool(self._surface.is_logical_fullscreen())
        except Exception:
            pass
        try:
            return bool(self._surface.windowState() & Qt.WindowState.WindowFullScreen)
        except Exception:
            return False

    def apply_settings(self, settings: dict[str, Any]) -> None:
        old_engine = self._atmosphere_engine
        old_mode = self._atmosphere_mode
        old_viz = self._viz_mode
        old_particle = self._particle_mode
        old_theme = bool(getattr(self, "_classic_use_theme", False))
        self._viz_mode = str(settings.get("image_viewer_visualization", "none") or "none")
        engine, mode = ivs.resolve_atmosphere_from_settings(settings)
        self._atmosphere_engine = engine
        self._atmosphere_mode = mode
        if engine == ivs.ENGINE_CLASSIC:
            particle_mode = mode if mode else "none"
        else:
            particle_mode = "none"
        self._particle_mode = particle_mode
        self._classic.set_modes(self._viz_mode, particle_mode)
        new_theme = ivp.classic_use_theme_colors(settings)
        self._classic_use_theme = new_theme
        if new_theme != old_theme:
            try:
                self._classic.reset_particles()
            except Exception:
                pass
        layers_changed = (
            self._atmosphere_engine != old_engine
            or self._atmosphere_mode != old_mode
            or self._viz_mode != old_viz
            or self._particle_mode != old_particle
        )
        if layers_changed:
            self._sync_layers()
        else:
            self.raise_layers()
        self._sync_status_layer()
        self._restart_timer()
        if self._shader_widget is not None and self._shader_widget.is_effect_active():
            try:
                self._shader_widget._render_frame()
            except Exception:
                pass

    def on_resized(self) -> None:
        rect = self._canvas_rect()
        if rect.width() < 8 or rect.height() < 8:
            return
        self._overlay.setGeometry(rect)
        self._status_overlay.setGeometry(rect)
        if self._shader_widget is not None:
            self._shader_widget.setGeometry(rect)
            try:
                self._shader_widget.set_cover_rect_normalized(
                    *ivs.cover_rect_normalized_from_label(self._cover)
                )
            except Exception:
                pass
            if (
                not self._shader_resize_paused
                and self._shader_widget.is_effect_active()
            ):
                try:
                    self._shader_widget._render_frame()
                except Exception:
                    pass
        self.raise_layers()

    def set_shader_resize_paused(self, paused: bool) -> None:
        """Freeze shader GL work during grip resize; keep last frame stretched."""
        paused = bool(paused)
        if bool(self._shader_resize_paused) == paused:
            return
        self._shader_resize_paused = paused
        sw = self._shader_widget
        if sw is not None and hasattr(sw, "set_render_paused"):
            try:
                sw.set_render_paused(paused)
            except Exception:
                pass
        if not paused and sw is not None and sw.is_effect_active():
            try:
                sw._render_frame()
            except Exception:
                pass

    def on_playback_changed(self) -> None:
        pb = self._playback_getter() or {}
        self._classic.sync_playback(
            float(pb.get("current_time", 0) or 0),
            float(pb.get("duration", 0) or 0),
            bool(pb.get("playing", False)),
        )

    def on_loading_changed(self) -> None:
        if self._loading_getter():
            self.hide_for_loading()
        elif getattr(self._surface, "_cover_loaded", False):
            self.show_after_loading()
        else:
            self._timer.stop()

    def hide_for_loading(self) -> None:
        """Hide and freeze viz/shader/particles during URL load."""
        if self._shader_resize_paused:
            self.set_shader_resize_paused(False)
        self._classic.reset_playback_progress()
        self._timer.stop()
        if self._shader_widget is not None:
            try:
                self._shader_widget.hide()
            except Exception:
                pass
        try:
            self._overlay.hide()
        except Exception:
            pass
        try:
            self._status_overlay.hide()
        except Exception:
            pass

    def show_after_loading(self) -> None:
        """Restore viz layers after URL load (preserve shader iTime — preset unchanged)."""
        self._classic.reset_playback_progress()
        self._classic.fade_in_start_time = time.time()
        if self._particle_mode != "none" or self._viz_mode != "none":
            try:
                self._overlay.show()
            except Exception:
                pass
        self._sync_status_layer()
        if self._shader_wanted() and self._shader_widget is not None:
            try:
                self._shader_widget.show()
            except Exception:
                pass
        self.raise_layers()
        self._restart_timer()

    def ensure_animating(self) -> None:
        if self._loading_getter():
            return
        self._restart_timer()

    def raise_layers(self) -> None:
        """Keep effect layers above the cover label (matches main IV per-frame raise)."""
        if self._loading_getter():
            return
        try:
            self._cover.lower()
        except Exception:
            pass
        if self._shader_wanted() and self._shader_widget is not None:
            try:
                self._shader_widget.show()
                self._shader_widget.raise_()
            except Exception:
                pass
        if self._particle_mode != "none" or self._viz_mode != "none":
            try:
                self._overlay.show()
                self._overlay.raise_()
            except Exception:
                pass
        self._sync_status_layer()
        if self._status_display_enabled():
            try:
                self._status_overlay.show()
                self._status_overlay.raise_()
            except Exception:
                pass

    def _status_display_enabled(self) -> bool:
        return bool(self._settings().get("image_viewer_status_display", False))

    def _sync_status_layer(self) -> None:
        if self._loading_getter():
            return
        try:
            if self._status_display_enabled():
                self._status_overlay.setGeometry(self._canvas_rect())
                self._status_overlay.show()
            else:
                self._status_overlay.hide()
        except Exception:
            pass

    def _gpu_status_active(self) -> bool:
        if not self._shader_wanted() or self._shader_widget is None:
            return False
        try:
            if self._shader_widget.is_effect_active():
                return bool(ivs.shader_effects_available(probe=False))
        except Exception:
            pass
        return False

    def _effective_status_fps(self) -> float:
        if self._viz_mode != "none" or self._particle_mode != "none":
            return float(self._classic.fps_current or 0.0)
        return float(self._status_fps_current or 0.0)

    def _update_status_fps_counter(self) -> None:
        self._status_fps_frame_count += 1
        now = time.time()
        diff = now - self._status_fps_last_time
        if diff >= 1.0:
            self._status_fps_current = self._status_fps_frame_count / diff
            self._status_fps_frame_count = 0
            self._status_fps_last_time = now

    def _status_overlay_context(self) -> dict[str, Any]:
        settings = self._settings()
        target = self._user_fps()
        return {
            "settings": settings,
            "fps_current": self._effective_status_fps(),
            "fps_target": target,
            "fps_effective_target": target,
            "gpu_active": self._gpu_status_active(),
            "particle_guard_factor": float(self._classic.particle_guard_factor),
            "particle_res_scale": float(self._classic.particle_res_scale),
            "palette": self._palette(),
            "render_mode": "canvas",
            "loading": bool(self._loading_getter()),
            "layer_chips": iv_status_layer_chips(
                viz_mode=self._viz_mode,
                atmosphere_engine=self._atmosphere_engine,
                atmosphere_mode=self._atmosphere_mode,
            ),
            "warm_pool": False,
        }

    def _paint_status_overlay(self, event) -> None:
        if not self._status_display_enabled():
            return
        painter = QPainter(self._status_overlay)
        try:
            painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
            paint_iv_status_overlay(
                painter,
                self._status_overlay.rect(),
                **self._status_overlay_context(),
            )
        finally:
            painter.end()

    def _canvas_rect(self) -> QRect:
        return self._surface.rect()

    def _settings(self) -> dict[str, Any]:
        return self._settings_getter() or {}

    def _palette(self) -> dict[str, Any]:
        return self._palette_getter() or {}

    def _user_fps(self) -> int:
        try:
            fps = int(self._settings().get("image_viewer_viz_fps", 50))
        except (TypeError, ValueError):
            fps = 50
        return fps if fps in (25, 30, 50) else 50

    def _interval_ms(self) -> int:
        return _VIZ_FPS_TO_INTERVAL[self._user_fps()]

    def _restart_timer(self) -> None:
        if self._loading_getter():
            self._timer.stop()
            return
        if not getattr(self._surface, "_cover_loaded", False):
            self._timer.stop()
            return
        if not self._any_layer_active():
            self._timer.stop()
            return
        if not self._timer.isActive():
            self._timer.start(self._interval_ms())
        else:
            self._timer.setInterval(self._interval_ms())

    def _any_layer_active(self) -> bool:
        if self._status_display_enabled():
            return True
        if self._viz_mode != "none":
            return True
        if self._particle_mode != "none":
            return True
        if self._shader_wanted():
            return True
        return False

    def _shader_wanted(self) -> bool:
        return self._atmosphere_engine in (
            ivs.ENGINE_SHADER_OVERLAY,
            ivs.ENGINE_SHADER_IMMERSIVE,
        ) and self._atmosphere_mode not in ("", "none")

    def _ensure_shader(self):
        if self._shader_widget is not None:
            if hasattr(self._shader_widget, "set_palette_provider"):
                try:
                    self._shader_widget.set_palette_provider(lambda: self._palette())
                except Exception:
                    pass
            return self._shader_widget
        rect = self._canvas_rect()
        if rect.width() < 8 or rect.height() < 8:
            return None
        try:
            sw = ivs.create_shader_effect_widget(self._surface)
            if sw.__class__.__name__ == "_NullShaderEffectWidget":
                logger.warning("IV canvas subprocess: OpenGL shader unavailable")
                return None
            self._shader_widget = sw
            sw.setGeometry(rect)
            if hasattr(sw, "set_backing_image_provider"):

                def _backing_image():
                    try:
                        pm = self._cover.pixmap()
                        if pm is not None and not pm.isNull():
                            return pm.toImage()
                    except Exception:
                        pass
                    return None

                sw.set_backing_image_provider(_backing_image)
            if hasattr(sw, "set_settings_provider"):
                sw.set_settings_provider(lambda: self._settings())
            if hasattr(sw, "set_palette_provider"):
                sw.set_palette_provider(lambda: self._palette())
            if hasattr(sw, "set_fullscreen_getter"):
                sw.set_fullscreen_getter(self._is_logical_fullscreen)
            try:
                sw.set_cover_rect_normalized(
                    *ivs.cover_rect_normalized_from_label(self._cover)
                )
            except Exception:
                pass
            sw.set_atmosphere(self._atmosphere_engine, self._atmosphere_mode)
            if self._shader_resize_paused and hasattr(sw, "set_render_paused"):
                try:
                    sw.set_render_paused(True)
                except Exception:
                    pass
            return sw
        except Exception as exc:
            logger.debug("shader widget create failed: %s", exc)
            return None

    def _sync_layers(self) -> None:
        if self._loading_getter():
            self.hide_for_loading()
            return
        if self._canvas_rect().width() < 8 or self._canvas_rect().height() < 8:
            return
        shader_on = self._shader_wanted()
        classic_on = self._particle_mode != "none"
        viz_on = self._viz_mode != "none"

        if shader_on:
            sw = self._ensure_shader()
            if sw is not None:
                sw.set_atmosphere(self._atmosphere_engine, self._atmosphere_mode)
                if hasattr(sw, "ensure_animating"):
                    sw.ensure_animating()
        elif self._shader_widget is not None:
            try:
                self._shader_widget.set_atmosphere(ivs.ENGINE_NONE, "none")
                self._shader_widget.hide()
            except Exception:
                pass

        if classic_on or viz_on:
            self._overlay.show()
        else:
            self._overlay.hide()

        self.raise_layers()

        if not shader_on and not classic_on and not viz_on and not self._status_display_enabled():
            self._timer.stop()

    def _tick(self) -> None:
        if self._loading_getter():
            return
        rect = self._canvas_rect()
        w, h = rect.width(), rect.height()
        if w < 8 or h < 8:
            self.raise_layers()
            return

        interval_ms = float(self._interval_ms())
        settings = self._settings()
        palette = self._palette()
        fullscreen = self._is_logical_fullscreen()

        if self._status_display_enabled():
            self._update_status_fps_counter()
            try:
                self._status_overlay.update()
            except Exception:
                pass

        if (
            self._shader_wanted()
            and self._shader_widget is not None
            and not self._shader_resize_paused
        ):
            try:
                elapsed_sec = max(0.0, interval_ms / 1000.0)
                self._shader_widget.advance_time(elapsed_sec)
            except Exception:
                pass

        if self._viz_mode != "none" or self._particle_mode != "none":
            self._classic.tick(
                settings=settings,
                palette=palette,
                canvas_w=w,
                canvas_h=h,
                fullscreen=fullscreen,
                interval_ms=interval_ms,
            )
            self._overlay.update()

        self.raise_layers()

    def _paint_overlay(self, event) -> None:
        if self._viz_mode == "none" and self._particle_mode == "none":
            return
        painter = QPainter(self._overlay)
        try:
            painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
            self._classic.paint(
                painter,
                self._overlay.rect(),
                settings=self._settings(),
                palette=self._palette(),
            )
        finally:
            painter.end()
