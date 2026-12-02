"""Shared, frozen types. Field names and signatures here are a contract between sessions:
change them only through the main session (M), then tell everyone."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Literal, Protocol, Sequence

JOINTS: tuple[str, ...] = (
    "shoulder_pan",
    "shoulder_lift",
    "elbow_flex",
    "wrist_flex",
    "wrist_roll",
    "gripper",
)
"""Joint order. Arm joints are in degrees; the gripper is 0 (closed) to 100 (open)."""

Arm = dict[str, float]
"""joint name -> value (degrees; gripper 0-100)."""

RefusalReason = Literal["unreachable", "too_fast", "joint_limit", "workspace"]


class SafetyStop(Exception):
    """Raised by the safety layer on e-stop, watchdog trip or limit violation."""


@dataclass(frozen=True)
class Detection:
    """A cube detection in the robot base frame (metres, x forward, y left)."""

    x: float
    y: float
    yaw_deg: float
    conf: float = 1.0
    u: float | None = None  # pixel coordinates in the source image, when known
    v: float | None = None


@dataclass(frozen=True)
class PlanResult:
    """Returned by Skills.plan(). Policies check `.ok`; on refusal read reason, step and joint."""

    ok: bool
    id: int = -1  # opaque handle for Skills.execute()
    duration_s: float = 0.0
    reason: RefusalReason | None = None
    step: int | None = None  # waypoint index that failed
    joint: str | None = None
    detail: str = ""

    def __str__(self) -> str:
        if self.ok:
            return f"plan ok ({self.duration_s:.2f} s)"
        where = f" at step {self.step}" if self.step is not None else ""
        joint = f" ({self.joint})" if self.joint else ""
        extra = f": {self.detail}" if self.detail else ""
        return f"refused {self.reason}{where}{joint}{extra}"


@dataclass
class HostResult:
    """Outcome of running a policy (or one agent snippet) inside the sandbox host."""

    ok: bool  # ran to completion: no exception, no timeout, no safety stop
    returned: str | None = None  # the policy's return value: "done" or "failed: <reason>"
    error: str | None = None
    traceback_tail: str = ""
    log: list[str] = field(default_factory=list)
    marks: dict[str, float] = field(default_factory=dict)  # segment -> seconds since start
    refusals: list[str] = field(default_factory=list)  # e.g. "too_fast@3"
    wall_s: float = 0.0
    timed_out: bool = False
    safety_stop: bool = False


@dataclass(frozen=True)
class SceneInfo:
    seed: int | None
    bowl_xy: tuple[float, float]
    spawn_region: tuple[float, float, float, float]  # xmin, xmax, ymin, ymax in metres
    cube_xy: tuple[float, float] | None = None  # privileged ground truth; sim only


@dataclass(frozen=True)
class CheckResult:
    """One row of `caap doctor`. Produced by doctor (S1) and hardware checks (S3), rendered by ui (S5)."""

    group: str  # "System" | "Robot and camera" | "Models and keys" | "Simulation"
    name: str
    status: Literal["pass", "warn", "fail"]
    detail: str = ""
    hint: str = ""  # the next step to fix it


@dataclass(frozen=True)
class LLMResult:
    text: str
    tokens_in: int
    tokens_out: int
    usd: float
    latency_s: float
    model_key: str
    model_id: str = ""
    reasoning_tokens: int = 0
    finish_reason: str | None = None


class LLMClient(Protocol):
    """What the orchestrator, the live agent and the judge need from the LLM layer."""

    def chat(
        self,
        role: str,  # "coder" | "judge" | "fast" | "agent"
        messages: list[dict[str, Any]],
        images: Sequence[bytes] = (),
        purpose: str = "code",
        json_schema: dict[str, Any] | None = None,
        max_tokens: int = 8000,
    ) -> LLMResult: ...
