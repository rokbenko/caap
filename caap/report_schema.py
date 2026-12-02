"""The single source of truth behind the README table, the hosted site, the slides, the playground
and the submission text: one report.json. Every number anyone shows must come from here
(claim guard). Frozen contract: add fields freely, never rename or remove them."""

from __future__ import annotations

import dataclasses
import json
import types
import typing
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

SCHEMA_VERSION = 1


@dataclass
class ModelInfo:
    key: str
    id: str
    provider: str
    open_weights: bool
    role: str  # "coder, judge, agent" ...
    price_in: float | None = None  # USD per 1M tokens
    price_out: float | None = None


@dataclass
class VersionSummary:
    version: int
    phase: str  # "correctness" | "real" | "speed"
    sim_success: int = 0
    sim_total: int = 0
    median_time_s: float | None = None
    refusals: dict[str, int] = field(default_factory=dict)
    changes: list[str] = field(default_factory=list)
    real_success: int | None = None
    real_total: int | None = None
    accepted: bool = True
    usd: float = 0.0


@dataclass
class Synthesis:
    """What it cost to produce the policy (one-time)."""

    minutes: float = 0.0
    iterations: int = 0
    sim_runs: int = 0
    real_trials: int = 0
    llm_calls: int = 0
    tokens_in: int = 0
    tokens_out: int = 0
    usd: float = 0.0
    versions: list[VersionSummary] = field(default_factory=list)


@dataclass
class PolicySummary:
    path: str = ""
    sim_success: int = 0
    sim_total: int = 0
    real_success: int = 0
    real_total: int = 0
    median_time_s: float | None = None  # per successful episode, motion only
    first_time_s: float | None = None  # the first correct version's time
    floor_s: float | None = None  # physical floor at vmax
    llm_calls: int = 0  # at run time: always 0
    usd_per_episode: float = 0.0


@dataclass
class AgentSummary:
    """The live LLM agent baseline (same model, same Skills, same safety layer)."""

    model_key: str = ""
    backend: str = "sim"
    episodes: int = 0
    successes: int = 0
    median_wall_s: float | None = None
    median_llm_s: float | None = None
    median_motion_s: float | None = None
    calls_per_episode: float | None = None
    tokens_in_per_episode: float | None = None
    tokens_out_per_episode: float | None = None
    usd_per_episode: float | None = None
    rows: list[dict[str, Any]] = field(default_factory=list)  # EpisodeRecord dicts


@dataclass
class Comparison:
    speedup: float | None = None  # agent median wall / policy median wall
    breakeven_episodes_time: float | None = None
    breakeven_episodes_usd: float | None = None
    cost_per_1000_agent: float | None = None
    cost_per_1000_caap: float | None = None  # synthesis only
    projection: list[dict[str, Any]] = field(default_factory=list)  # label as projection!


@dataclass
class BenchRow:
    model_key: str
    open_weights: bool
    runs: int = 0
    passed: int = 0
    median_iters: float | None = None
    median_minutes: float | None = None
    usd_per_policy: float | None = None
    median_latency_s: float | None = None
    final_sim_success_median: float | None = None
    final_cycle_s_median: float | None = None
    reasoning: str | None = None
    notes: str = ""


@dataclass
class Bench:
    rows: list[BenchRow] = field(default_factory=list)
    seed_policy: dict[str, Any] | None = None  # the no-model row: success, total, cycle_s
    protocol: dict[str, Any] = field(default_factory=dict)  # seeds, iterations, prompt hash, commit


@dataclass
class Assets:
    run_dir: str = ""
    videos: dict[str, str] = field(default_factory=dict)  # name -> relative path
    images: dict[str, str] = field(default_factory=dict)
    terminal_svg: str | None = None
    events_jsonl: str | None = None


@dataclass
class SupervisorSummary:
    """Takeovers after the frozen policy could not finish an episode. The policy's own numbers never
    include a rescue: `policy_success` of `episodes` is what the policy did ALONE."""

    model_key: str = ""
    backend: str = "sim"
    episodes: int = 0
    policy_success: int = 0
    takeovers: int = 0
    rescued: int = 0
    median_s: float | None = None  # wall time of one takeover
    usd_per_takeover: float | None = None
    usd_per_episode: float | None = None  # spread over every episode: what it really costs at run time
    calls_per_takeover: float | None = None
    triggers: dict[str, int] = field(default_factory=dict)  # failed, error, stuck, wrong_result
    rows: list[dict[str, Any]] = field(default_factory=list)  # placement, trigger, reason, diagnosis, ok, turns ...


@dataclass
class ReportData:
    schema: int = SCHEMA_VERSION
    generated_at: str = ""
    illustrative: bool = False  # True only for fixtures; the site shows a banner
    task: dict[str, Any] = field(default_factory=dict)
    models: list[ModelInfo] = field(default_factory=list)
    synthesis: Synthesis = field(default_factory=Synthesis)
    policy: PolicySummary = field(default_factory=PolicySummary)
    agent: AgentSummary | None = None
    compare: Comparison | None = None
    bench: Bench | None = None
    supervisor: SupervisorSummary | None = None  # None: no episode was taken over
    assets: Assets = field(default_factory=Assets)
    notes: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return dataclasses.asdict(self)

    def save(self, path: str | Path) -> None:
        path = Path(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(
            json.dumps(self.to_dict(), indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
        )

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "ReportData":
        return _build(cls, data)

    @classmethod
    def load(cls, path: str | Path) -> "ReportData":
        return cls.from_dict(json.loads(Path(path).read_text(encoding="utf-8")))


def _build(tp: Any, data: Any) -> Any:
    """Tolerant recursive loader: unknown keys are ignored, missing keys keep their defaults."""
    if data is None:
        return None
    origin = typing.get_origin(tp)
    if origin in (typing.Union, types.UnionType):
        args = [a for a in typing.get_args(tp) if a is not type(None)]
        return _build(args[0], data) if len(args) == 1 else data
    if origin is list:
        (inner,) = typing.get_args(tp) or (Any,)
        return [_build(inner, x) for x in data]
    if origin is tuple:
        return tuple(data)
    if origin is dict:
        return dict(data)
    if dataclasses.is_dataclass(tp) and isinstance(data, dict):
        hints = typing.get_type_hints(tp)
        kwargs = {
            f.name: _build(hints[f.name], data[f.name])
            for f in dataclasses.fields(tp)
            if f.name in data
        }
        return tp(**kwargs)
    return data
