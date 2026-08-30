"""
Path resolution for sazon-screener.

All writable surfaces (skills/, memory/) can be overridden via env vars so
a deployment volume (Railway / Fly / Render) works without code changes.

Env vars:
    SKILLS_DIR      path to skills/         (default: sazon_screener/skills/)
    MEMORY_DIR      path to memory/         (default: ./memory, read by state/memory.py)

The in-repo locations are the **seed** — what fresh deploys/dev clones
start from. The env-overridden locations are the **runtime state** — what
the running agent reads and writes.
"""

from __future__ import annotations

import os
from pathlib import Path

_PKG = Path(__file__).parent.parent  # sazon_screener/

# ── Seed locations (immutable, in-repo) ──────────────────────────────
SEED_SKILLS_DIR: Path = _PKG / "skills"
SEED_MEMORY_DIR: Path = _PKG.parent / "memory"


# ── Runtime locations (env-overridable) ──────────────────────────────
def skills_dir() -> Path:
    return Path(os.getenv("SKILLS_DIR", str(SEED_SKILLS_DIR)))


def memory_dir() -> Path:
    return Path(os.getenv("MEMORY_DIR", str(SEED_MEMORY_DIR)))
