"""The supervisor contract: when help is needed, and what a takeover may and may not do."""

import pytest

from caap.events import EventBus, SupervisorFinished, SupervisorStarted, event_from_dict
from caap.records import EpisodeRecord
from caap.supervisor_types import Supervisor, SupervisorCase, SupervisorResult, describe, needs_supervisor, supervise
from caap.types import HostResult, SafetyStop


@pytest.mark.parametrize(
    "result, env_ok, expected",
    [
        (HostResult(ok=True, returned="done"), True, None),
        (HostResult(ok=True, returned="done"), False, "wrong_result"),
        (HostResult(ok=True, returned="failed: lift refused"), False, "failed"),
        (HostResult(ok=True, returned=None), False, "failed"),
        (HostResult(ok=False, error="ZeroDivisionError: division by zero"), False, "error"),
        (HostResult(ok=False, error="timed out after 40 s", timed_out=True), False, "stuck"),
        (HostResult(ok=False, timed_out=True, safety_stop=True), False, "stuck"),
        (HostResult(ok=False, error="E-STOP pressed", safety_stop=True), False, None),
    ],
)
def test_when_a_supervisor_is_needed(result, env_ok, expected):
    assert needs_supervisor(result, env_ok) == expected


def case(**kw):
    kw.setdefault("result", HostResult(ok=True, returned="failed: x"))
    return SupervisorCase(
        task_text="t", policy_src="", trigger="failed", reason="failed: x", skills=None, backend=None,
        make_host=lambda: None, succeeded=lambda: True, **kw,
    )  # fmt: skip


class Robot:
    """Not an LLM: the interface is a name and take_over()."""

    name = "a scripted supervisor"

    def __init__(self, outcome):
        self.outcome = outcome

    def take_over(self, case):
        if isinstance(self.outcome, BaseException):
            raise self.outcome
        return self.outcome


def test_anything_with_a_name_and_take_over_is_a_supervisor_and_is_reported():
    events = []
    robot = Robot(SupervisorResult(ok=True, turns=2, usd=0.01, diagnosis="the lift was too high", stopped_by="task done"))
    assert isinstance(robot, Supervisor)
    out = supervise(robot, case(bus=EventBus([events.append], threaded=False), episode=3))
    assert out.ok and out.wall_s >= 0
    started, finished = events
    assert isinstance(started, SupervisorStarted) and started.trigger == "failed" and started.episode == 3
    assert isinstance(finished, SupervisorFinished) and finished.ok and finished.diagnosis == "the lift was too high"
    assert isinstance(event_from_dict(finished.to_dict()), SupervisorFinished)


def test_a_crash_is_a_failed_rescue_and_a_safety_stop_is_passed_on():
    crashed = supervise(Robot(ValueError("boom")), case())
    assert not crashed.ok and crashed.stopped_by == "crash" and not crashed.safety_stop
    stopped = supervise(Robot(SafetyStop("E-STOP pressed")), case())
    assert not stopped.ok and stopped.safety_stop
    with pytest.raises(KeyboardInterrupt):
        supervise(Robot(KeyboardInterrupt()), case())


def test_a_rescue_never_makes_the_policy_look_better():
    record = EpisodeRecord(mode="policy", backend="sim", success=False, wall_s=6.0, supervisor={"ok": True, "usd": 0.02})
    assert record.rescued and not record.success and record.usd == 0.0 and record.llm_calls == 0
    assert EpisodeRecord.from_dict(record.to_dict()).rescued
    assert not EpisodeRecord(mode="policy", backend="sim", success=True, wall_s=6.0).rescued


def test_descriptions_are_one_short_line():
    text = describe(HostResult(ok=False, error="a\nb   c" + "x" * 400), "error")
    assert "\n" not in text and text.startswith("a b c") and len(text) <= 240
    assert "not done" in describe(HostResult(ok=True, returned="done"), "wrong_result")
