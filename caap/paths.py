"""Where things live. Repo-relative so git worktrees work; override with env vars."""

from __future__ import annotations

import os
from datetime import datetime
from pathlib import Path


def repo_root() -> Path:
    """Directory that contains the `caap` package (the worktree root in development)."""
    return Path(__file__).resolve().parent.parent


def config_dir() -> Path:
    return Path(os.environ.get("CAAP_CONFIG_DIR") or repo_root() / "config")


def runs_dir() -> Path:
    return Path(os.environ.get("CAAP_RUNS_DIR") or repo_root() / "runs")


def policies_dir() -> Path:
    return repo_root() / "policies"


def assets_dir() -> Path:
    return repo_root() / "assets"


def fixtures_dir() -> Path:
    return repo_root() / "fixtures"


def new_run_dir(prefix: str = "") -> Path:
    """Create runs/<YYYYmmdd-HHMMSS>[-prefix]. No colons in the name (Windows)."""
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    path = runs_dir() / (f"{stamp}-{prefix}" if prefix else stamp)
    path.mkdir(parents=True, exist_ok=True)
    return path
