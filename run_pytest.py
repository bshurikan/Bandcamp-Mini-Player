#!/usr/bin/env python3
"""Run contract tests (avoids shell quoting issues with the project path)."""
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
rc = subprocess.call(
    [sys.executable, "-m", "pytest", "tests/", "-v"],
    cwd=str(ROOT),
)
raise SystemExit(rc)
