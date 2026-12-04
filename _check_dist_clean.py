# -*- coding: utf-8 -*-
"""Exit 1 if dist contains runtime user data that must not ship."""
from pathlib import Path
import sys

root = Path(__file__).resolve().parent / "dist" / "Beni's Bandcamp Player"
bad = [
    "settings.json",
    "~settings.json",
    "bandcamp_session.json",
    "Playlists",
    "Logs",
    "results.sqlite",
    "Backups",
    "cover_art",
    "thumbnails",
    "webengine_storage",
]
leaked = [n for n in bad if (root / n).exists()]
print("leaked", leaked or "none")
sys.exit(1 if leaked else 0)
