"""Smoke tests for crash_recovery (no Qt required)."""

import tempfile
from pathlib import Path

from modules import crash_recovery as cr


def test_fingerprint_stable():
    tb = "ZeroDivisionError\n  File player_widgets.py line 1\n    1/0\n"
    assert cr.fingerprint_traceback(tb) == cr.fingerprint_traceback(tb)


def test_sanitize_paths():
    s = cr.normalize_traceback_text(r"C:\Users\Secret\app\player_widgets.py")
    assert "<redacted>" in s


def test_reset_settings():
    td = Path(tempfile.mkdtemp())
    (td / "settings.json").write_text("{}", encoding="utf-8")
    (td / "Backups").mkdir()
    (td / "Backups" / "settings_x.json").write_text("{}", encoding="utf-8")
    ok, _msg = cr.reset_settings(td)
    assert ok
    assert not (td / "settings.json").exists()
    assert not (td / "Backups").exists()
    assert list(td.glob("settings.json.broken-*"))


def test_recovery_offer_dismissed():
    td = Path(tempfile.mkdtemp())
    cr.write_state(
        td,
        {
            "clean_shutdown": False,
            "last_crash": {
                "fingerprint": "abc",
                "consecutive_count": 1,
                "exception": "ZeroDivisionError",
                "message": "test",
                "phase": "runtime",
                "traceback_excerpt": "tb",
            },
            "user_response": None,
            "history": [],
        },
    )
    assert cr.evaluate_recovery_offer(td).should_show
    cr.record_user_response(td, "dismissed", "abc")
    assert not cr.evaluate_recovery_offer(td).should_show


if __name__ == "__main__":
    test_fingerprint_stable()
    test_sanitize_paths()
    test_reset_settings()
    test_recovery_offer_dismissed()
    print("crash_recovery smoke tests ok")
