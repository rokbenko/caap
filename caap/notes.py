"""Persistent lessons (Apple AMP1+ idea, simplified): a short notes file that every run reads at the
start and appends to as it learns. At most `keep` bullet lines survive; duplicates are dropped."""

from __future__ import annotations

import re
from pathlib import Path

from caap.paths import repo_root

HEADER = "# CaaP lessons\n\nGeneral, reusable facts about this arm and setup, learned by earlier runs.\n\n"
KEEP = 40


def default_path() -> Path:
    return repo_root() / "memory" / "notes.md"


def _normalise(line: str) -> str:
    return re.sub(r"\W+", " ", line.lower()).strip()


def _bullets(text: str) -> list[str]:
    return [ln.strip() for ln in text.splitlines() if ln.strip().startswith("- ")]


def load_notes(path: str | Path | None = None) -> str:
    """The notes text for the system prompt ('' when there is none)."""
    p = Path(path) if path else default_path()
    try:
        return "\n".join(_bullets(p.read_text(encoding="utf-8")))
    except OSError:
        return ""


def add_lessons(lessons: list[str], path: str | Path | None = None, *, keep: int = KEEP) -> list[str]:
    """Append new lessons, drop duplicates (case and punctuation insensitive), keep the newest
    `keep`. Returns the bullet lines now stored."""
    p = Path(path) if path else default_path()
    existing = _bullets(p.read_text(encoding="utf-8")) if p.exists() else []
    seen = {_normalise(b) for b in existing}
    for raw in lessons:
        text = raw.strip().lstrip("-*• ").strip()
        if not text or len(text) > 300:
            continue
        key = _normalise(text)
        if key in seen:
            continue
        seen.add(key)
        existing.append(f"- {text}")
    kept = existing[-keep:]
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(HEADER + "\n".join(kept) + ("\n" if kept else ""), encoding="utf-8", newline="\n")
    return kept
