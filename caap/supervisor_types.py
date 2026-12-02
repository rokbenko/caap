"""The supervisor contract: who takes over when a frozen policy cannot finish its episode.

A policy runs alone, with zero model calls. When it returns ``failed: ...``, raises, gets stuck, or says
``done`` although the task is not done, a SUPERVISOR may continue the SAME episode from where the arm is.
The default supervisor is an LLM (Nemotron 3.5 Super VL). Anything with a ``name`` and a ``take_over``
works: another LLM, a VLA that drives ``case.backend.set_joints()`` through the safety layer, a script.

Rules every caller keeps:

* ``EpisodeRecord.success`` stays the verdict on the POLICY ALONE. A rescue is recorded next to it in
  ``EpisodeRecord.supervisor`` and never makes a policy look better than it is.
* The environment decides whether the task is done (``case.succeeded``), never the supervisor.
* After an e-stop, Ctrl-C or any other safety stop nobody continues. Only a policy that ran out of time
  ("stuck") may be taken over, and on the real arm only after a person pressed a key.
"""

from __future__ import annotations

import time
from dataclasses import asdict, dataclass, field
from typing import Any, Callable, Literal, Protocol, runtime_checkable

from caap.events import EventBus, SupervisorFinished, SupervisorStarted
from caap.types import HostResult, SafetyStop

Trigger = Literal["failed", "error", "stuck", "wrong_result"]
"""failed: the policy returned ``failed: <reason>`` (or nothing). error: it raised, or the sandbox died.
stuck: it ran out of time. wrong_result: it returned ``done`` but the environment says the task is not done."""

MAX_TURNS = 8
MAX_S = 180.0


@dataclass
class SupervisorCase:
    """Everything a supervisor needs for ONE takeover. The arm is exactly where the policy left it."""

    task_text: str
    policy_src: str
    trigger: Trigger
    reason: str  # one line, for people and for the prompt
    result: HostResult  # what the policy returned, its error, traceback tail, log, marks and refusals
    skills: Any  # a FRESH caap.skills.Skills that holds where the arm is: the only motion API for code
    backend: Any  # capture() for pictures. A VLA may call set_joints(): the real one sits behind safety.py
    make_host: Callable[[], Any]  # a new caap.policy_host.PolicyHost, for supervisors that write code
    succeeded: Callable[[], bool]  # the environment's verdict (may move the arm to look)
    episode: int = 0
    max_turns: int = MAX_TURNS
    max_s: float = MAX_S
    bus: EventBus | None = None


@dataclass
class SupervisorResult:
    ok: bool  # case.succeeded() was True at the end
    diagnosis: str = ""  # why the policy failed, in the supervisor's words, one sentence
    turns: int = 0
    llm_calls: int = 0
    tokens_in: int = 0
    tokens_out: int = 0
    usd: float = 0.0
    llm_s: float = 0.0
    motion_s: float = 0.0
    wall_s: float = 0.0
    stopped_by: str = ""  # "task done" | "gave up" | "turn limit" | "time limit" | "safety stop" | "llm error" | "crash"
    safety_stop: bool = False  # the caller must hold the arm and end the run
    model_key: str | None = None
    turn_log: list[dict[str, Any]] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@runtime_checkable
class Supervisor(Protocol):
    name: str  # shown to the operator, for example "Nemotron 3.5 Super VL via Nebius Token Factory"

    def take_over(self, case: SupervisorCase) -> SupervisorResult: ...


def needs_supervisor(result: HostResult, env_ok: bool) -> Trigger | None:
    """Why this episode needs help, or None. A safety stop that is not a timeout never does: a person or
    the safety layer stopped the arm, and nothing may continue on its own."""
    if result.timed_out:
        return "stuck"
    if result.safety_stop:
        return None
    if result.error:
        return "error"
    if result.returned != "done":
        return "failed"
    return None if env_ok else "wrong_result"


def describe(result: HostResult, trigger: Trigger) -> str:
    """One line for the operator, the event stream and the supervisor's prompt."""
    if trigger == "stuck":
        text = f"the policy ran out of time ({result.error or 'timeout'})"
    elif trigger == "error":
        text = result.error or "the policy crashed"
    elif trigger == "wrong_result":
        text = "the policy returned done, but the task is not done"
    else:
        text = result.returned or "the policy returned nothing"
    text = " ".join(str(text).split())
    return text if len(text) <= 240 else text[:237] + "..."


def supervise(supervisor: Supervisor, case: SupervisorCase) -> SupervisorResult:
    """Run one takeover with its events and clocks. Never raises except KeyboardInterrupt: a supervisor
    that crashes is a failed rescue, and a safety stop comes back as ``safety_stop=True``."""
    started = time.monotonic()
    if case.bus is not None:
        case.bus.publish(
            SupervisorStarted(
                episode=case.episode, trigger=case.trigger, reason=case.reason, supervisor=supervisor.name,
                max_turns=case.max_turns, max_s=case.max_s,
            )  # fmt: skip
        )
    try:
        outcome = supervisor.take_over(case)
    except SafetyStop as stop:
        outcome = SupervisorResult(ok=False, stopped_by="safety stop", safety_stop=True, diagnosis=str(stop))
    except Exception as exc:  # noqa: BLE001 - a broken supervisor must not lose the episode or the arm
        outcome = SupervisorResult(ok=False, stopped_by="crash", diagnosis=f"{type(exc).__name__}: {exc}")
    if outcome.wall_s <= 0:
        outcome.wall_s = round(time.monotonic() - started, 3)
    if case.bus is not None:
        case.bus.publish(
            SupervisorFinished(
                episode=case.episode, ok=outcome.ok, turns=outcome.turns, wall_s=outcome.wall_s, usd=outcome.usd,
                diagnosis=outcome.diagnosis, stopped_by=outcome.stopped_by,
            )  # fmt: skip
        )
    return outcome
