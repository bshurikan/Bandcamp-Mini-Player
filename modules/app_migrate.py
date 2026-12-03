"""One-shot migration of user data after the Bandcamp Mini Player rebrand."""

from __future__ import annotations

import logging
import os
import shutil
from pathlib import Path

from modules.app_constants import (
    APP_DISPLAY_NAME,
    APP_DISPLAY_NAME_LEGACY,
    APP_LOCK_DIR_NAME,
    APP_LOCK_DIR_NAME_LEGACY,
    APP_ORGANIZATION_NAME,
)

logger = logging.getLogger(__name__)

# Marker written into the new AppData folder after a successful copy.
_MIGRATE_MARKER = ".migrated_from_legacy_display_name"


def _copy_tree_missing(src: Path, dst: Path) -> int:
    """Copy ``src`` → ``dst``, skipping files that already exist at the destination."""
    if not src.is_dir():
        return 0
    copied = 0
    dst.mkdir(parents=True, exist_ok=True)
    for root, _dirs, files in os.walk(src):
        rel = Path(root).relative_to(src)
        target_dir = dst / rel
        target_dir.mkdir(parents=True, exist_ok=True)
        for name in files:
            s = Path(root) / name
            d = target_dir / name
            if d.exists():
                continue
            try:
                shutil.copy2(s, d)
                copied += 1
            except Exception:
                logger.debug("AppData migrate skip %s → %s", s, d, exc_info=True)
    return copied


def _qt_org_app_dir(base: Path, app_name: str) -> Path:
    return base / APP_ORGANIZATION_NAME / app_name


def migrate_user_data_dirs() -> None:
    """
    Move Qt AppData (session, fan state, auth backups, cache) from the legacy
    display-name folders into the Bandcamp Mini Player folders.

    Safe to call every launch: no-ops when already migrated or when nothing
    exists under the legacy name. Never deletes the legacy tree (rollback-friendly).
    """
    try:
        if os.name == "nt":
            roaming = Path(os.environ.get("APPDATA") or (Path.home() / "AppData" / "Roaming"))
            local = Path(os.environ.get("LOCALAPPDATA") or (Path.home() / "AppData" / "Local"))
        else:
            # Match Qt defaults roughly for future non-Windows ports.
            roaming = Path(os.environ.get("XDG_CONFIG_HOME") or (Path.home() / ".config"))
            local = Path(os.environ.get("XDG_CACHE_HOME") or (Path.home() / ".cache"))

        pairs = (
            (_qt_org_app_dir(roaming, APP_DISPLAY_NAME_LEGACY), _qt_org_app_dir(roaming, APP_DISPLAY_NAME)),
            (_qt_org_app_dir(local, APP_DISPLAY_NAME_LEGACY), _qt_org_app_dir(local, APP_DISPLAY_NAME)),
        )

        for src, dst in pairs:
            if not src.is_dir():
                continue
            marker = dst / _MIGRATE_MARKER
            if marker.exists():
                continue
            # Also treat "new folder already has session/fan state" as migrated.
            if (dst / "bandcamp_session.json").exists() or (dst / "fan_account_state.json").exists():
                try:
                    dst.mkdir(parents=True, exist_ok=True)
                    marker.write_text(f"from:{src}\n", encoding="utf-8")
                except Exception:
                    pass
                continue
            n = _copy_tree_missing(src, dst)
            try:
                dst.mkdir(parents=True, exist_ok=True)
                marker.write_text(f"from:{src}\ncopied:{n}\n", encoding="utf-8")
            except Exception:
                pass
            if n:
                logger.info("Migrated %s AppData file(s) %s → %s", n, src, dst)

        # Single-instance lock folder rename (top-level %APPDATA%\<name>).
        lock_src = roaming / APP_LOCK_DIR_NAME_LEGACY
        lock_dst = roaming / APP_LOCK_DIR_NAME
        if lock_src.is_dir() and lock_src.resolve() != lock_dst.resolve():
            lock_dst.mkdir(parents=True, exist_ok=True)
            for child in lock_src.iterdir():
                target = lock_dst / child.name
                if target.exists():
                    continue
                try:
                    if child.is_file():
                        shutil.copy2(child, target)
                except Exception:
                    logger.debug("Lock-dir migrate skip %s", child, exc_info=True)
    except Exception:
        logger.warning("User-data migration failed (non-fatal)", exc_info=True)
