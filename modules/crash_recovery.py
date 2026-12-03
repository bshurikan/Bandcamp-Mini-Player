"""Crash recovery state, settings reset, and report sanitization (stdlib only)."""

from __future__ import annotations

import hashlib
import json
import os
import re
import sys
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional

_STATE_FILENAME = "crash_state.json"
_REPORT_MAX_BYTES = 32 * 1024
_FINGERPRINT_TAIL_LINES = 40

# Recovery dialog results (from dialog_theme.show_crash_recovery_dialog).
RECOVERY_CONTINUE = 0
RECOVERY_RESET = 1
RECOVERY_EXIT = 2

try:
    from modules.app_constants import GITHUB_URL

    GITHUB_ISSUES_URL = f"{GITHUB_URL}/issues"
except Exception:
    GITHUB_ISSUES_URL = "https://github.com/bshurikan/Bandcamp-Mini-Player/issues"


def resolve_app_root() -> Path:
    """Application root (settings.json directory)."""
    env_root = os.environ.get("BANDCAMP_PLAYER_APP_ROOT")
    if env_root:
        return Path(env_root).resolve()
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    # modules/crash_recovery.py -> app root is parent of modules/
    return Path(__file__).resolve().parent.parent


def _logs_dir(app_root: Optional[Path] = None) -> Path:
    root = app_root or resolve_app_root()
    d = root / "Logs"
    d.mkdir(parents=True, exist_ok=True)
    return d


def crash_state_path(app_root: Optional[Path] = None) -> Path:
    return _logs_dir(app_root) / _STATE_FILENAME


def _now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def _default_state() -> dict[str, Any]:
    return {
        "clean_shutdown": True,
        "last_crash": None,
        "user_response": None,
        "history": [],
    }


def read_state(app_root: Optional[Path] = None) -> dict[str, Any]:
    path = crash_state_path(app_root)
    try:
        if not path.is_file():
            return _default_state()
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
        if not isinstance(data, dict):
            return _default_state()
        out = _default_state()
        out.update(data)
        return out
    except Exception:
        return _default_state()


def write_state(app_root: Optional[Path], state: dict[str, Any]) -> None:
    path = crash_state_path(app_root)
    try:
        tmp = path.with_suffix(".tmp")
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(state, f, indent=2)
        tmp.replace(path)
    except Exception:
        pass


def normalize_traceback_text(text: str) -> str:
    if not text:
        return ""
    lines = str(text).strip().splitlines()
    tail = "\n".join(lines[-_FINGERPRINT_TAIL_LINES:])
    tail = re.sub(
        r'(?i)([A-Za-z]:\\Users\\)[^\\]+',
        r"\1<redacted>",
        tail,
    )
    tail = re.sub(
        r"(?i)/home/[^/]+",
        "/home/<redacted>",
        tail,
    )
    tail = re.sub(
        r'File "([^"]+[\\/])([^\\/"]+\.py)"',
        r'File "\2"',
        tail,
    )
    return tail


def fingerprint_traceback(text: str) -> str:
    normalized = normalize_traceback_text(text)
    return hashlib.sha256(normalized.encode("utf-8", errors="replace")).hexdigest()[:16]


def _append_history(state: dict[str, Any], entry: dict[str, Any], *, keep: int = 5) -> None:
    hist = state.get("history")
    if not isinstance(hist, list):
        hist = []
    hist.append(entry)
    state["history"] = hist[-keep:]


def record_crash(
    app_root: Optional[Path],
    *,
    phase: str,
    exc_type: Any,
    exc_value: Any,
    traceback_text: str,
    app_version: str = "",
) -> None:
    """Update crash_state.json after an unhandled exception."""
    root = app_root or resolve_app_root()
    state = read_state(root)
    fp = fingerprint_traceback(traceback_text)
    exc_name = getattr(exc_type, "__name__", str(exc_type or "Exception"))
    msg = str(exc_value or "")
    excerpt = normalize_traceback_text(traceback_text)
    if len(excerpt) > 8000:
        excerpt = excerpt[-8000:]

    last = state.get("last_crash") if isinstance(state.get("last_crash"), dict) else {}
    prev_fp = last.get("fingerprint")
    prev_count = int(last.get("consecutive_count") or 0)
    consecutive = (prev_count + 1) if prev_fp == fp else 1

    crash_entry = {
        "timestamp": _now_iso(),
        "fingerprint": fp,
        "phase": str(phase or "runtime"),
        "exception": exc_name,
        "message": msg[:500],
        "traceback_excerpt": excerpt,
        "consecutive_count": consecutive,
        "app_version": str(app_version or ""),
    }
    state["last_crash"] = crash_entry
    state["clean_shutdown"] = False
    _append_history(
        state,
        {
            "timestamp": crash_entry["timestamp"],
            "fingerprint": fp,
            "exception": exc_name,
            "phase": crash_entry["phase"],
        },
    )
    write_state(root, state)


def mark_session_started(app_root: Optional[Path] = None, app_version: str = "") -> None:
    """Mark current session as not yet cleanly shut down."""
    root = app_root or resolve_app_root()
    state = read_state(root)
    state["clean_shutdown"] = False
    if app_version:
        state["session_app_version"] = str(app_version)
    write_state(root, state)


def mark_clean_shutdown(app_root: Optional[Path] = None) -> None:
    """Mark graceful exit / stable session (resets consecutive crash counter)."""
    root = app_root or resolve_app_root()
    state = read_state(root)
    state["clean_shutdown"] = True
    last = state.get("last_crash")
    if isinstance(last, dict):
        last = dict(last)
        last["consecutive_count"] = 0
        state["last_crash"] = last
    write_state(root, state)


def record_user_response(
    app_root: Optional[Path],
    action: str,
    fingerprint: str,
) -> None:
    root = app_root or resolve_app_root()
    state = read_state(root)
    state["user_response"] = {
        "action": str(action),
        "fingerprint": str(fingerprint),
        "timestamp": _now_iso(),
    }
    write_state(root, state)


def simulate_recovery_requested() -> bool:
    return "--simulate-crash-recovery" in sys.argv


def test_crash_recovery_requested() -> bool:
    """Dev flag: trigger a real ZeroDivisionError in IV bubbles (writes crash_state.json via excepthook)."""
    return "--test-crash-recovery" in sys.argv


def write_simulated_crash_state(app_root: Optional[Path] = None, app_version: str = "") -> None:
    """Dev/test helper: fake a repeat crash loop in crash_state.json."""
    root = app_root or resolve_app_root()
    fake_tb = (
        "Traceback (most recent call last):\n"
        '  File "player_widgets.py", line 999, in spawn_bubbles\n'
        "    rate = base / count\n"
        "ZeroDivisionError: division by zero\n"
    )
    fp = fingerprint_traceback(fake_tb)
    state = read_state(root)
    state["clean_shutdown"] = False
    state["last_crash"] = {
        "timestamp": _now_iso(),
        "fingerprint": fp,
        "phase": "runtime",
        "exception": "ZeroDivisionError",
        "message": "division by zero (simulated for recovery UI test)",
        "traceback_excerpt": fake_tb,
        "consecutive_count": 1,
        "app_version": str(app_version or ""),
    }
    state["user_response"] = None
    write_state(root, state)


@dataclass(frozen=True)
class RecoveryOffer:
    should_show: bool
    fingerprint: str
    session_headline: str
    crash_summary: str
    traceback: Optional[str]
    consecutive_count: int


def evaluate_recovery_offer(app_root: Optional[Path] = None) -> RecoveryOffer:
    root = app_root or resolve_app_root()
    if simulate_recovery_requested():
        write_simulated_crash_state(root)
    state = read_state(root)
    last = state.get("last_crash")
    if not isinstance(last, dict):
        return RecoveryOffer(False, "", "", "", None, 0)

    fp = str(last.get("fingerprint") or "")
    count = int(last.get("consecutive_count") or 0)
    exc = str(last.get("exception") or "Error")
    msg = str(last.get("message") or "")

    if count < 1:
        return RecoveryOffer(False, fp, "", "", None, count)

    resp = state.get("user_response")
    if isinstance(resp, dict):
        if resp.get("action") == "dismissed" and resp.get("fingerprint") == fp:
            return RecoveryOffer(False, fp, "", "", None, count)
        if resp.get("action") == "reset" and resp.get("fingerprint") == fp:
            return RecoveryOffer(False, fp, "", "", None, count)

    if count <= 1:
        session_headline = "The app stopped unexpectedly during the last session."
    else:
        session_headline = (
            f"The app stopped unexpectedly {count} times in a row with the same error."
        )
    crash_summary = f"{exc}: {msg}".strip()
    if crash_summary.endswith(":"):
        crash_summary = exc
    traceback = str(last.get("traceback_excerpt") or "").strip() or None
    return RecoveryOffer(
        should_show=True,
        fingerprint=fp,
        session_headline=session_headline,
        crash_summary=crash_summary,
        traceback=traceback,
        consecutive_count=count,
    )


def reset_settings(app_root: Optional[Path] = None) -> tuple[bool, str]:
    """Rename settings.json and Backups/ so load_settings falls back to defaults."""
    root = app_root or resolve_app_root()
    ts = time.strftime("%Y-%m-%d_%H-%M-%S")
    moved: list[str] = []
    settings_path = root / "settings.json"
    backups_path = root / "Backups"
    try:
        if settings_path.is_file():
            dest = root / f"settings.json.broken-{ts}"
            settings_path.rename(dest)
            moved.append(dest.name)
        if backups_path.is_dir():
            dest = root / f"Backups.broken-{ts}"
            backups_path.rename(dest)
            moved.append(dest.name)
        return True, ", ".join(moved) if moved else "no settings files found (defaults will be used)"
    except Exception as e:
        return False, str(e)


def _strip_sensitive_report_lines(text: str) -> str:
    out_lines = []
    for line in text.splitlines():
        low = line.lower()
        if any(k in low for k in ("cookie:", "authorization:", "password=", "token=", "set-cookie")):
            continue
        out_lines.append(line)
    return "\n".join(out_lines)


def sanitize_crash_report(text: str) -> str:
    cleaned = normalize_traceback_text(_strip_sensitive_report_lines(text or ""))
    encoded = cleaned.encode("utf-8", errors="replace")
    if len(encoded) <= _REPORT_MAX_BYTES:
        return cleaned
    truncated = encoded[:_REPORT_MAX_BYTES].decode("utf-8", errors="replace")
    return truncated + "\n\n… (truncated)"


def build_crash_report(
    app_root: Optional[Path],
    app_version: str,
    offer: RecoveryOffer,
) -> str:
    root = app_root or resolve_app_root()
    state = read_state(root)
    last = state.get("last_crash") if isinstance(state.get("last_crash"), dict) else {}
    lines = [
        "Bandcamp Mini Player crash report",
        f"App version: {app_version}",
        f"OS: {sys.platform} {getattr(os, 'name', '')}",
        f"Crash fingerprint: {offer.fingerprint}",
        f"Phase: {last.get('phase', '')}",
        f"Exception: {last.get('exception', '')}: {last.get('message', '')}",
        f"Consecutive crashes: {offer.consecutive_count}",
        "",
        "--- traceback (paths redacted) ---",
        str(last.get("traceback_excerpt") or offer.traceback or ""),
        "",
        "Settings were not attached. If needed, manually attach settings.json.broken-* from the app folder.",
    ]
    return sanitize_crash_report("\n".join(lines))


VALID_IV_PARTICLE_MODES = frozenset({
    "none",
    "particles",
    "snow",
    "rain",
    "blizzard",
    "fireflies",
    "bubbles",
    "embers",
    "leaves",
    "sparkles",
    "confetti",
})

_IV_NUMERIC_KEYS = (
    "image_viewer_particle_count",
    "image_viewer_particle_speed",
    "image_viewer_particle_size",
    "image_viewer_particle_max_count",
    "image_viewer_viz_fps",
    "image_viewer_size",
)


def sanitize_image_viewer_settings(settings: dict) -> dict:
    """Clamp IV / particle settings to safe ranges (prevents common crash loops)."""
    if not isinstance(settings, dict):
        return settings
    mode = settings.get("image_viewer_particles", "embers")
    if mode not in VALID_IV_PARTICLE_MODES:
        settings["image_viewer_particles"] = "embers"
    for key in _IV_NUMERIC_KEYS:
        if key not in settings:
            continue
        try:
            val = int(round(float(settings[key])))
        except (TypeError, ValueError):
            val = 50
        settings[key] = max(0, min(100, val))
    return settings
