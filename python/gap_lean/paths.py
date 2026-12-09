"""Default locations (overridable by environment variables)."""

from __future__ import annotations

import os
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
LEAN_DIR = REPO_ROOT / "lean"


def lean_exe() -> Path:
    env = os.environ.get("GAP_LEAN_EXE")
    if env:
        return Path(env)
    name = "gaplean.exe" if sys.platform == "win32" else "gaplean"
    return LEAN_DIR / ".lake" / "build" / "bin" / name


def rules_dir() -> Path:
    return Path(os.environ.get("GAP_LEAN_RULES") or REPO_ROOT / "rules")


def skills_dir() -> Path:
    return Path(
        os.environ.get("GAP_LEAN_SKILLS")
        or REPO_ROOT / "vendor" / "open-robot-skills" / "skills"
    )
