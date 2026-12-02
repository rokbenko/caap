"""Per-episode and per-LLM-call records. Every comparison in the report is built from these."""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass, field, fields
from pathlib import Path
from typing import Any, Iterator, Literal


@dataclass
class EpisodeRecord:
    """One episode of either a frozen CaaP policy or the live LLM agent baseline."""

    mode: Literal["policy", "agent"]
    backend: Literal["sim", "real"]
    success: bool
    wall_s: float  # first motion (or first turn) to the end of the episode
    llm_s: float = 0.0  # sum of LLM latencies inside the episode; always 0 for a frozen policy
    motion_s: float = 0.0  # time spent inside motion skills
    llm_calls: int = 0
    tokens_in: int = 0
    tokens_out: int = 0
    usd: float = 0.0
    version: str | None = None  # policy version such as "v5", or an agent prompt id
    model_key: str | None = None
    seed: int | None = None
    placement: str | None = None  # label of the pre-listed cube placement, shared by both modes
    refusals: list[str] = field(default_factory=list)
    recoveries: int = 0
    error: str | None = None
    notes: dict[str, Any] = field(default_factory=dict)
    # A takeover after the policy failed: SupervisorResult.to_dict() plus "trigger" and "reason". `success`
    # above stays the verdict on the POLICY ALONE, and llm_* / usd above stay 0 for a policy episode.
    supervisor: dict[str, Any] | None = None

    @property
    def rescued(self) -> bool:
        """The policy failed and the supervisor finished the task."""
        return not self.success and bool(self.supervisor and self.supervisor.get("ok"))

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "EpisodeRecord":
        known = {f.name for f in fields(cls)}
        return cls(**{k: v for k, v in data.items() if k in known})


@dataclass
class LLMRecord:
    """One line of llm.jsonl."""

    ts: float
    run_id: str
    role: str
    model_key: str
    model_id: str
    purpose: str
    tokens_in: int
    tokens_out: int
    usd: float
    latency_s: float
    reasoning_tokens: int = 0
    ok: bool = True
    error: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "LLMRecord":
        known = {f.name for f in fields(cls)}
        return cls(**{k: v for k, v in data.items() if k in known})


def append_jsonl(path: str | Path, obj: Any) -> None:
    """Append one JSON line. Accepts a dict or any object with to_dict()."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    data = obj.to_dict() if hasattr(obj, "to_dict") else obj
    with path.open("a", encoding="utf-8", newline="\n") as fh:
        fh.write(json.dumps(data, ensure_ascii=False) + "\n")


def read_jsonl(path: str | Path) -> Iterator[dict[str, Any]]:
    path = Path(path)
    if not path.exists():
        return
    with path.open(encoding="utf-8") as fh:
        for line in fh:
            line = line.strip()
            if line:
                yield json.loads(line)
