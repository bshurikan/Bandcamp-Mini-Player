#!/usr/bin/env python3
"""
Beni's Bandcamp Player — standalone enrichment helper.

Run from source:  python enrich_helper.py --db <path/to/results.sqlite>
Frozen one-file:  enrich_helper.exe --db <path/to/results.sqlite>

Headless Qt-free worker: fetch/parse Bandcamp metadata, write results.sqlite and thumbnails/.
The main GUI owns all enrich UI (badge/popup); communication is stdin JSON-lines + SQLite WAL.
"""

from __future__ import annotations

import sys

from modules.helper_main import run


def main() -> int:
    return int(run())


if __name__ == "__main__":
    raise SystemExit(main())
