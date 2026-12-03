"""Tests for gated IV canvas startup steps."""

from __future__ import annotations

import json
import os

import pytest

from modules import iv_canvas_startup as startup


@pytest.mark.parametrize(
    ("env", "settings_step", "expected", "source"),
    [
        ("3", None, 2, "env"),
        ("", 2, 2, "settings.json"),
        (None, 4, 2, "settings.json"),
        ("0", 6, 0, "env"),
        ("nope", 5, 2, "settings.json"),
        (None, None, 2, "default"),
    ],
)
def test_iv_canvas_startup_max_step_sources(tmp_path, monkeypatch, env, settings_step, expected, source):
    settings_path = tmp_path / "settings.json"
    payload = {}
    if settings_step is not None:
        payload["image_viewer_canvas_startup_step"] = settings_step
    settings_path.write_text(json.dumps(payload), encoding="utf-8")
    monkeypatch.setattr(startup, "iv_canvas_settings_json_path", lambda: settings_path)
    if env is None:
        monkeypatch.delenv("BANDCAMP_IV_STARTUP_STEP", raising=False)
    else:
        monkeypatch.setenv("BANDCAMP_IV_STARTUP_STEP", env)
    assert startup.iv_canvas_startup_max_step() == expected
    assert startup.iv_canvas_startup_step_source() == source


@pytest.mark.parametrize(
    ("env", "step", "enabled"),
    [
        ("0", 1, False),
        ("1", 1, True),
        ("1", 2, False),
        ("2", 2, True),
        ("3", 2, True),
        ("3", 3, True),
        ("3", 4, True),  # JPEG cover IPC defaults ON even when legacy max is 3
        ("6", 6, True),
    ],
)
def test_iv_canvas_startup_step_enabled_legacy_env(tmp_path, monkeypatch, env, step, enabled):
    settings_path = tmp_path / "settings.json"
    settings_path.write_text("{}", encoding="utf-8")
    monkeypatch.setattr(startup, "iv_canvas_settings_json_path", lambda: settings_path)
    monkeypatch.setenv("BANDCAMP_IV_STARTUP_STEP", env)
    assert startup.iv_canvas_startup_step_enabled(step) is enabled


def test_optional_step_individual_settings(tmp_path, monkeypatch):
    settings_path = tmp_path / "settings.json"
    settings_path.write_text(
        json.dumps(
            {
                "image_viewer_canvas_startup_step": 2,
                "image_viewer_canvas_startup_opacity_failsafe_8s": True,
            }
        ),
        encoding="utf-8",
    )
    monkeypatch.setattr(startup, "iv_canvas_settings_json_path", lambda: settings_path)
    monkeypatch.delenv("BANDCAMP_IV_STARTUP_STEP", raising=False)
    monkeypatch.delenv("BANDCAMP_IV_STARTUP_OPACITY_FAILSAFE_8S", raising=False)
    monkeypatch.delenv("BANDCAMP_IV_STARTUP_JPEG_COVER", raising=False)
    assert startup.iv_canvas_startup_step_enabled(6) is True
    assert startup.iv_canvas_startup_step_enabled(3) is False
    assert startup.iv_canvas_startup_step_enabled(4) is True


def test_jpeg_cover_ipc_default_on_and_env_off(tmp_path, monkeypatch):
    settings_path = tmp_path / "settings.json"
    settings_path.write_text("{}", encoding="utf-8")
    monkeypatch.setattr(startup, "iv_canvas_settings_json_path", lambda: settings_path)
    monkeypatch.delenv("BANDCAMP_IV_STARTUP_STEP", raising=False)
    monkeypatch.delenv("BANDCAMP_IV_STARTUP_JPEG_COVER", raising=False)
    assert startup.iv_canvas_startup_step_enabled(4) is True
    monkeypatch.setenv("BANDCAMP_IV_STARTUP_JPEG_COVER", "0")
    assert startup.iv_canvas_startup_step_enabled(4) is False


def test_chrome_drag_coalesce_settings(tmp_path, monkeypatch):
    settings_path = tmp_path / "settings.json"
    settings_path.write_text(
        json.dumps({"image_viewer_canvas_chrome_drag_coalesce": True}),
        encoding="utf-8",
    )
    monkeypatch.setattr(startup, "iv_canvas_settings_json_path", lambda: settings_path)
    monkeypatch.delenv("BANDCAMP_IV_CHROME_DRAG_COALESCE", raising=False)
    assert startup.iv_canvas_chrome_drag_coalesce_enabled() is True


def test_chrome_drag_coalesce_env(monkeypatch):
    monkeypatch.setenv("BANDCAMP_IV_CHROME_DRAG_COALESCE", "1")
    assert startup.iv_canvas_chrome_drag_coalesce_enabled() is True


def test_chrome_drag_win32_settings(tmp_path, monkeypatch):
    settings_path = tmp_path / "settings.json"
    settings_path.write_text(
        json.dumps({"image_viewer_canvas_chrome_drag_win32": True}),
        encoding="utf-8",
    )
    monkeypatch.setattr(startup, "iv_canvas_settings_json_path", lambda: settings_path)
    monkeypatch.delenv("BANDCAMP_IV_CHROME_DRAG_WIN32", raising=False)
    assert startup.iv_canvas_chrome_drag_win32_enabled() is True
    assert startup.iv_canvas_chrome_strip_drag_enabled() is True


def test_iv_canvas_prewarm_default_on(tmp_path, monkeypatch):
    settings_path = tmp_path / "settings.json"
    settings_path.write_text("{}", encoding="utf-8")
    monkeypatch.setattr(startup, "iv_canvas_settings_json_path", lambda: settings_path)
    monkeypatch.delenv("BANDCAMP_IV_CANVAS_PREWARM", raising=False)
    assert startup.iv_canvas_prewarm_enabled() is True
    assert startup.iv_canvas_prewarm_enabled({}) is True


def test_iv_canvas_prewarm_settings_and_env(tmp_path, monkeypatch):
    settings_path = tmp_path / "settings.json"
    settings_path.write_text(
        json.dumps({"image_viewer_canvas_prewarm": False}),
        encoding="utf-8",
    )
    monkeypatch.setattr(startup, "iv_canvas_settings_json_path", lambda: settings_path)
    monkeypatch.delenv("BANDCAMP_IV_CANVAS_PREWARM", raising=False)
    assert startup.iv_canvas_prewarm_enabled() is False
    assert startup.iv_canvas_prewarm_enabled({"image_viewer_canvas_prewarm": True}) is True
    monkeypatch.setenv("BANDCAMP_IV_CANVAS_PREWARM", "0")
    assert startup.iv_canvas_prewarm_enabled({"image_viewer_canvas_prewarm": True}) is False
