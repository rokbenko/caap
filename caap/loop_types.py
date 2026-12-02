"""Data exchanged by the orchestrator loop, the sim runner, the real runner and the prompts.
Frozen contract (add fields freely, never rename). Plain dataclasses, no behaviour."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Protocol

from caap.records import EpisodeRecord


@dataclass
class SeedOutcome:
    """One sim episode of one policy version."""

    seed: int
    ok: bool  # the policy returned "done" AND the environment confirms the cube is in the bowl
    time_s: float | None = None  # first motion to home, motion only
    returned: str | None = None  # what run(s) returned, e.g. "failed: no cube"
    error: str | None = None
    traceback_tail: str = ""
    segments: dict[str, float] = field(default_factory=dict)  # s.mark() segment -> seconds
    refusals: list[str] = field(default_factory=list)  # "too_fast@3"
    cube_xy: tuple[float, float] | None = None
    gripper_at_grasp: float | None = None
    failing_segment: str | None = None


@dataclass
class SuiteSummary:
    """All seeds of one policy version in sim. Produced by the sim runner (S2)."""

    version: int
    success: int
    total: int
    median_time_s: float | None = None
    refusals: dict[str, int] = field(default_factory=dict)  # "too_fast@3" -> count over seeds
    segment_medians: dict[str, float] = field(default_factory=dict)
    failures: list[SeedOutcome] = field(default_factory=list)  # the worst few, with tracebacks
    outcomes: list[SeedOutcome] = field(default_factory=list)
    keyframe_png: bytes | None = None  # wrist-cam image of a failing seed, for vision models
    records: list[EpisodeRecord] = field(default_factory=list)


@dataclass
class TrialSummary:
    """One real trial of one policy version. Produced by the real runner (S3 + M)."""

    version: int
    index: int
    budget: int
    success: bool  # the operator's y/n if given, else the deterministic bowl check
    human: str | None = None  # "y" | "n" | None
    vision_ok: bool | None = None  # the deterministic in-bowl check
    vl_success: bool | None = None  # the VL judge's verdict (advisory)
    vl_reason: str | None = None
    self_verdict: str | None = None  # what run(s) returned
    duration_s: float | None = None
    track_err_deg: float | None = None
    xy_offset_cm: tuple[float, float] | None = None
    gripper_at_grasp: float | None = None
    recoveries: int = 0
    segments: dict[str, float] = field(default_factory=dict)
    error: str | None = None
    traceback_tail: str = ""
    before_png: bytes | None = None
    after_png: bytes | None = None
    record: EpisodeRecord | None = None


@dataclass
class BudgetInfo:
    """The footer appended to every feedback message so the model knows what is left."""

    iteration: int
    max_iters: int
    real_trials_left: int = 0
    minutes_left: float | None = None
    usd_spent: float = 0.0
    usd_budget: float | None = None


class OperatorQuit(Exception):
    """The operator pressed q at a prompt: end the run cleanly (not a failure, not a safety stop)."""


class SimRunner(Protocol):
    def run_suite(self, policy_src: str, *, seeds: int, version: int) -> SuiteSummary: ...


class RealRunner(Protocol):
    def run_trial(
        self, policy_src: str, *, version: int, index: int, budget: int
    ) -> TrialSummary: ...


@dataclass
class RunResult:
    ok: bool
    run_dir: str
    policy_path: str | None = None
    best_version: int | None = None
    first_time_s: float | None = None
    best_time_s: float | None = None
    stopped_by: str = ""  # "" | "deadline" | "budget" | "llm" | "estop" | "max_iters"
    totals: dict[str, Any] = field(default_factory=dict)
    message: str = ""
