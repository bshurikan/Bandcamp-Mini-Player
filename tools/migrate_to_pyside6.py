#!/usr/bin/env python3
"""One-shot PyQt6 -> PySide6 migration for source files (not dist/ backups)."""
from __future__ import annotations

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
MODULES = ROOT / "modules"

TARGETS: list[Path] = [ROOT / "bandcamp_pl_gui.py"]
TARGETS.extend(sorted(MODULES.glob("*.py")))
TARGETS.extend(
    [
        ROOT / "launcher.spec",
        ROOT / "tools" / "bundle_qt_snapshot.py",
        ROOT / "strip_webengine_locales.py",
    ]
)


def migrate_text(text: str, *, is_python: bool) -> str:
    if is_python:
        text = text.replace("pyqtProperty", "Property")
        text = text.replace("pyqtSignal", "Signal")
        text = text.replace("pyqtSlot", "Slot")
        text = re.sub(
            r"from PyQt6 import sip(?: as _pyqt_sip)?\n",
            "from modules.qt_compat import is_qobject_deleted\n",
            text,
        )
        text = re.sub(
            r"from PyQt6 import sip\n(\s+)if sip\.isdeleted",
            r"from modules.qt_compat import is_qobject_deleted\n\1if is_qobject_deleted",
            text,
        )
        text = text.replace("sip.isdeleted(", "is_qobject_deleted(")
        text = text.replace("_pyqt_sip.isdeleted(", "is_qobject_deleted(")
        text = re.sub(
            r"return not _pyqt_sip\.isdeleted\(obj\)",
            "return not is_qobject_deleted(obj)",
            text,
        )
        # keyboard_focus had inverted logic via _pyqt_sip - replace whole helper pattern
        text = re.sub(
            r"if _pyqt_sip is None:\s*\n\s*return True\s*\n\s*try:\s*\n\s*return not _pyqt_sip\.isdeleted\(obj\)",
            "try:\n        return not is_qobject_deleted(obj)",
            text,
        )
        text = text.replace("PYQT_VERSION_STR", "PYSIDE_VERSION_STR")
        text = text.replace("PyQt6", "PySide6")
        text = text.replace("PySide66", "PySide6")  # guard double-replace edge cases
    else:
        text = text.replace("PyQt6", "PySide6")
    return text


def main() -> None:
    changed = 0
    for path in TARGETS:
        if not path.is_file() or path.name == "qt_compat.py":
            continue
        original = path.read_text(encoding="utf-8")
        updated = migrate_text(original, is_python=path.suffix == ".py")
        if updated != original:
            path.write_text(updated, encoding="utf-8")
            print(f"updated: {path.relative_to(ROOT)}")
            changed += 1
    print(f"done ({changed} files)")


if __name__ == "__main__":
    main()
