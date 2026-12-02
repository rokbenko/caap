"""The sim gate: a policy may touch the real arm only if its exact text passed the sim threshold.
`caap sim run` and the orchestrator call mark_validated(); `caap real run` calls is_validated()."""

from __future__ import annotations

import hashlib
import json
import time
from pathlib import Path
from typing import Any

from caap.paths import runs_dir


def policy_hash(src: str) -> str:
    """sha256 of the policy text with CRLF and CR normalised to LF (git may change line endings)
    and without a leading byte-order mark (an editor may add one; it is not part of the policy)."""
    text = src.removeprefix("\ufeff").replace("\r\n", "\n").replace("\r", "\n")
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _store() -> Path:
    return runs_dir() / "validated.json"


def _load() -> dict[str, Any]:
    path = _store()
    if not path.exists():
        return {}
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError:
        return {}


def mark_validated(
    src: str,
    *,
    success: int,
    total: int,
    median_time_s: float | None = None,
    source: str = "",
) -> str:
    """Record that this exact policy text scored success/total in sim. Returns its hash."""
    digest = policy_hash(src)
    data = _load()
    data[digest] = {
        "success": success,
        "total": total,
        "median_time_s": median_time_s,
        "source": source,
        "ts": time.time(),
    }
    path = _store()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
    return digest


def is_validated(src: str, *, min_fraction: float = 0.9) -> bool:
    entry = _load().get(policy_hash(src))
    return bool(entry) and entry["total"] > 0 and entry["success"] >= min_fraction * entry["total"]
