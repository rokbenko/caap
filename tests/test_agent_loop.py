import json
import sys
from dataclasses import dataclass, field
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest
from typer.testing import CliRunner

from caap import agent_loop
from caap.agent_loop import (
    NO_CODE_RESULT,
    Stack,
    StackUnavailable,
    build_real_stack,
    real_refusal,
    run_agent_episode,
    run_baseline,
    summarize,
)
from caap.cli import app
from caap.commands import agent_cmds
from caap.events import AgentTurn, EpisodeDone, EventBus, Notice, OperatorPrompt, PhaseStarted, RunFinished, RunStarted
from caap.llm import LLMError, ScriptedLLM, detect_mime
from caap.prompts import agent_system
from caap.records import EpisodeRecord, read_jsonl
from caap.types import HostResult, LLMResult

FENCE = "`" * 3
TASK = "Pick up the cube and put it in the bowl."


def block(code: str, prose: str = "Next step.") -> str:
    return f"{prose}\n{FENCE}python\n{code}\n{FENCE}\n"


def reply(text: str, latency: float = 2.0, tin: int = 1000, tout: int = 100, usd: float = 0.01) -> LLMResult:
    return LLMResult(text, tin, tout, usd, latency, "scripted", "scripted-1", reasoning_tokens=7)


# ----------------------------------------------------------------------------------------- fakes
@dataclass
class Step:
    """What one snippet does in the fake world."""

    motion_s: float = 1.0
    skill_log: list[str] = field(default_factory=list)
    printed: list[str] = field(default_factory=list)
    returned: str | None = None
    refusals: list[str] = field(default_factory=list)
    ok: bool = True
    error: str | None = None
    traceback: str = ""
    in_bowl: bool = False
    safety_stop: bool = False
    timed_out: bool = False


class FakeBackend:
    def __init__(self, name="sim", frames=None):
        self.name = name
        self.t = 0.0
        self.in_bowl = False
        self.frames = frames
        self.captures = 0
        self.resets: list[int | None] = []
        self.home_joints = None  # not set: "the backend cannot tell where home is"
        del self.home_joints

    def now(self):
        return self.t

    def capture(self):
        self.captures += 1
        return None if self.frames is None else self.frames[min(self.captures - 1, len(self.frames) - 1)]

    def cube_in_bowl(self):
        return self.in_bowl

    def reset(self, seed=None):
        self.resets.append(seed)
        self.in_bowl = False

    def close(self):
        pass


class FakeSkills:
    """Cumulative telemetry, like caap.skills.Skills."""

    def __init__(self, backend, home_s=1.5, fail_home=None):
        self.backend, self.home_s, self.fail_home = backend, home_s, fail_home
        self.motion_s = 0.0
        self.log: list[str] = []
        self.refusals: list[str] = []
        self.homed = 0

    def telemetry(self):
        return {"motion_s": self.motion_s, "log": list(self.log), "refusals": list(self.refusals), "recoveries": 0}

    def go_home(self):
        self.homed += 1
        if self.fail_home:
            self.motion_s += 0.5
            self.backend.t += 0.5
            raise self.fail_home
        self.motion_s += self.home_s
        self.backend.t += self.home_s


class FakeSkillsNoTelemetry:
    def __init__(self, backend):
        self.backend = backend
        self.homed = 0

    def go_home(self):
        self.homed += 1
        self.backend.t += 1.0


class FakeHost:
    """A scripted PolicyHost: start / exec_snippet / stop, one Step per snippet."""

    def __init__(self, skills, backend, steps):
        self.skills, self.backend, self.steps = skills, backend, list(steps)
        self.started = self.stopped = 0
        self.snippets: list[str] = []
        self.timeouts: list[float | None] = []

    def start(self, skills):
        self.started += 1
        self.skills = skills  # like PolicyHost: the skills arrive here, not in the constructor

    def stop(self):
        self.stopped += 1

    def exec_snippet(self, code, *, timeout_s=None):
        self.snippets.append(code)
        self.timeouts.append(timeout_s)
        step = self.steps.pop(0) if self.steps else Step()
        self.backend.t += step.motion_s
        if hasattr(self.skills, "log"):
            self.skills.motion_s += step.motion_s
            self.skills.log += step.skill_log
            self.skills.refusals += step.refusals
        if step.in_bowl:
            self.backend.in_bowl = True
        log = list(getattr(self.skills, "log", [])) + step.printed
        return HostResult(
            ok=step.ok, returned=step.returned, error=step.error, traceback_tail=step.traceback, log=log,
            refusals=list(getattr(self.skills, "refusals", [])), safety_stop=step.safety_stop,
            timed_out=step.timed_out,
        )  # fmt: skip


class World:
    """One fake episode: a backend, skills, a host and a bus that collects events."""

    def __init__(self, steps, *, backend_name="sim", frames=None, skills_cls=FakeSkills, **skills_kw):
        self.backend = FakeBackend(backend_name, frames)
        self.skills = skills_cls(self.backend, **skills_kw)
        self.host = FakeHost(self.skills, self.backend, steps)
        self.events: list = []
        self.bus = EventBus([self.events.append], threaded=False)

    def run(self, llm, **kw):
        kw.setdefault("bus", self.bus)
        return run_agent_episode(llm, self.host, self.skills, self.backend, **kw)

    def of(self, cls):
        return [e for e in self.events if isinstance(e, cls)]


# ------------------------------------------------------------------------------------ the episode
def test_success_is_decided_by_the_environment_and_the_arm_is_sent_home():
    world = World([Step(motion_s=3.0), Step(motion_s=4.0, in_bowl=True)], skills_cls=FakeSkills, home_s=1.5)
    llm = ScriptedLLM([reply(block("s.look()")), reply(block("s.open_gripper()"), latency=3.0, tin=2000, tout=200, usd=0.02)])
    rec = world.run(llm, max_turns=10, episode=3, placement="seed4", seed=4, model_key="claude_sonnet")

    assert isinstance(rec, EpisodeRecord) and rec.mode == "agent" and rec.backend == "sim"
    assert rec.success and rec.error is None
    assert rec.llm_calls == 2 and rec.llm_s == 5.0
    assert rec.motion_s == 3.0 + 4.0 + 1.5, "the final trip home counts as motion"
    assert rec.wall_s == rec.llm_s + rec.motion_s == 13.5
    assert (rec.tokens_in, rec.tokens_out) == (3000, 300) and rec.usd == pytest.approx(0.03)
    assert (rec.model_key, rec.seed, rec.placement) == ("claude_sonnet", 4, "seed4")
    assert rec.version.startswith("agent-") and len(rec.version) == len("agent-") + 8
    assert rec.notes["turns"] == 2 and rec.notes["stopped_by"] == "cube in bowl"
    assert rec.notes["reasoning_tokens"] == 14 and rec.notes["motion_source"] == "telemetry"
    assert world.skills.homed == 1 and world.host.started == 1 and world.host.stopped == 1
    assert EpisodeRecord.from_dict(json.loads(json.dumps(rec.to_dict()))) == rec


def test_events_per_turn_and_at_the_end():
    world = World([Step(motion_s=2.0, printed=["hello"]), Step(in_bowl=True)])
    rec = world.run(ScriptedLLM([reply(block("print('hello')"), latency=1.5), reply(block("s.open_gripper()"))]), episode=2)
    turns = world.of(AgentTurn)
    assert [(t.episode, t.turn) for t in turns] == [(2, 1), (2, 2)]
    assert turns[0].llm_s == 1.5 and turns[0].motion_s == 2.0 and turns[0].snippet == "print('hello')\n"
    assert "hello" in turns[0].result
    (done,) = world.of(EpisodeDone)
    assert done.record == rec.to_dict()
    assert [e.kind for e in world.events] == ["AgentTurn", "AgentTurn", "EpisodeDone"]


def test_a_model_that_claims_success_gets_nothing():
    world = World([Step()] * 3)
    reply_text = block("s.look()", prose="The cube is in the bowl. The task is done and successful!")
    rec = world.run(ScriptedLLM([reply(reply_text)] * 3), max_turns=3)
    assert not rec.success and rec.llm_calls == 3 and world.skills.homed == 0
    assert rec.error == "the cube was not in the bowl after 3 turns" and rec.notes["stopped_by"] == "turn limit"
    assert rec.wall_s == rec.llm_s + rec.motion_s == 6.0 + 3.0


def test_wall_cap_ends_the_episode_between_turns():
    world = World([Step(motion_s=10.0)] * 5)
    rec = world.run(ScriptedLLM([reply(block("s.look()"), latency=70.0)] * 5), max_turns=10, wall_cap_s=150.0)
    assert not rec.success and rec.notes["stopped_by"] == "wall cap"
    assert rec.llm_calls == 2, "80 s after turn 1, 160 s after turn 2: the cap stops turn 3"
    assert "wall cap of 150 s" in rec.error


def test_fail_reply_ends_the_episode_early_and_is_not_a_success():
    world = World([])
    rec = world.run(ScriptedLLM([reply("I cannot see the cube.\nFAIL: the cube is outside the workspace")]))
    assert not rec.success and rec.llm_calls == 1 and world.host.snippets == []
    assert rec.error == "agent gave up: the cube is outside the workspace"
    assert rec.notes["stopped_by"] == "agent gave up"
    (turn,) = world.of(AgentTurn)
    assert turn.snippet == "FAIL: the cube is outside the workspace" and world.host.stopped == 1


def test_a_reply_without_code_costs_a_turn_and_tells_the_model_the_format():
    world = World([Step(in_bowl=True)])
    llm = ScriptedLLM([reply("Let me think about it."), reply(block("s.look()"))])
    rec = world.run(llm)
    assert rec.success and rec.notes["turns"] == 2
    second_user = llm.calls[1]["messages"][1]["content"]
    assert NO_CODE_RESULT in second_user and "Let me think about it." in second_user
    assert len(world.host.snippets) == 1, "nothing was executed for the empty turn"


def test_prompt_content_system_history_and_images():
    frame = np.full((6, 8, 3), 120, dtype=np.uint8)
    world = World([Step(motion_s=3.0, skill_log=["[t=3.00s] look: cube at (0.214, 0.045) yaw 13.8"], returned="[0.21, 0.04]", refusals=["too_fast@0"]), Step()], frames=[frame])
    llm = ScriptedLLM([reply(block("x = s.look()\nx")), reply(block("s.go_home()"))])
    world.run(llm, max_turns=2, wall_cap_s=100.0, task_text=TASK)
    first, second = llm.calls
    assert first["role"] == "agent" and first["purpose"] == "agent"
    system = first["messages"][0]
    assert system == {"role": "system", "content": agent_system(TASK, 2, 100.0)}
    assert "You have 2 turns and 100 seconds." in system["content"]
    assert "This is your first turn" in first["messages"][1]["content"]
    assert len(first["images"]) == 1 and detect_mime(first["images"][0]) in ("image/jpeg", "image/png")
    user = second["messages"][1]["content"]
    assert user.startswith("Turn 2 of 2. Time used: 5 s of 100 s.")
    assert "[turn 1] you ran:\n```python\nx = s.look()\nx\n```" in user
    assert "value: [0.21, 0.04]" in user and "look: cube at (0.214, 0.045) yaw 13.8" in user
    assert "plan refusals this turn (reason@step): too_fast@0" in user and "robot time this turn: 3.0 s" in user
    assert "The attached image is the current wrist-camera view." in user


def test_no_camera_means_no_image_and_a_note():
    world = World([Step(), Step(in_bowl=True)], frames=None)
    llm = ScriptedLLM([reply(block("s.look()")), reply(block("s.look()"))])
    rec = world.run(llm)
    assert all(c["images"] == [] for c in llm.calls) and rec.notes["images_sent"] == 0
    assert "No camera image is available this turn." in llm.calls[0]["messages"][1]["content"]
    assert world.backend.captures == 2


def test_a_crashing_camera_is_not_fatal():
    world = World([Step(in_bowl=True)])
    world.backend.capture = lambda: (_ for _ in ()).throw(RuntimeError("no GL"))
    rec = world.run(ScriptedLLM([reply(block("s.look()"))]))
    assert rec.success and rec.notes["images_sent"] == 0


def test_history_keeps_only_the_last_three_pairs_and_one_image():
    frames = [np.full((4, 4, 3), i * 10, dtype=np.uint8) for i in range(6)]
    steps = [Step(printed=[f"marker-{i}"]) for i in range(1, 7)]
    world = World(steps, frames=frames)
    llm = ScriptedLLM([reply(block(f"print('marker-{i}')")) for i in range(1, 7)])
    world.run(llm, max_turns=6)
    last = llm.calls[5]["messages"][1]["content"]
    assert "[turn 3] you ran:" in last and "[turn 5] you ran:" in last
    assert "[turn 2] you ran:" not in last and "marker-2" not in last and "marker-1" not in last
    assert all(len(c["images"]) == 1 for c in llm.calls), "an image per turn, none carried over in the history"
    assert len(llm.calls[5]["messages"]) == 2, "system plus one user message: the history is text"


def test_errors_and_static_rejections_come_back_to_the_model():
    steps = [
        Step(ok=False, error="ZeroDivisionError: division by zero", traceback="line 1, in <snippet>: x = 1 / 0\nZeroDivisionError: division by zero"),
        Step(ok=False, error="static check failed", traceback="line 2: `while` loops are not allowed; use `for _ in range(n)`"),
        Step(ok=False, timed_out=True, error="timed out after 40.0 s"),
    ]
    world = World(steps)
    llm = ScriptedLLM([reply(block("x = 1 / 0")), reply(block("while True:\n    pass")), reply(block("s.look()"))])
    world.run(llm, max_turns=3)
    second = llm.calls[1]["messages"][1]["content"]
    assert "ERROR: ZeroDivisionError: division by zero" in second and "line 1, in <snippet>: x = 1 / 0" in second
    third = llm.calls[2]["messages"][1]["content"]
    assert "REJECTED before running (fix it and resend):\nline 2: `while` loops are not allowed" in third


def test_timeout_message():
    world = World([Step(ok=False, timed_out=True, error="timed out after 40.0 s")])
    llm = ScriptedLLM([reply(block("s.look()")), reply(block("s.look()"))])
    world.run(llm, max_turns=2)
    assert "TIMED OUT: timed out after 40.0 s" in llm.calls[1]["messages"][1]["content"]


def test_a_safety_stop_ends_the_episode():
    world = World([Step(ok=False, safety_stop=True, error="SafetyStop: tracking error")])
    rec = world.run(ScriptedLLM([reply(block("s.look()"))] * 3))
    assert not rec.success and rec.error == "safety stop" and rec.llm_calls == 1
    assert world.skills.homed == 0 and world.host.stopped == 1


def test_llm_failure_ends_the_episode_and_is_recorded():
    world = World([])
    rec = world.run(ScriptedLLM([LLMError("no model answered: nemotron: HTTP 500")]))
    assert not rec.success and rec.error.startswith("LLM failure: no model answered") and rec.llm_calls == 0
    assert rec.notes["stopped_by"] == "llm error" and world.host.stopped == 1


def test_going_home_can_fail_and_the_failure_is_the_environments_verdict():
    world = World([Step(in_bowl=True)], fail_home=RuntimeError("servo overload"))
    rec = world.run(ScriptedLLM([reply(block("s.open_gripper()"))]))
    assert not rec.success and "could not send the arm home: RuntimeError: servo overload" in rec.error
    assert rec.motion_s == 1.0 + 0.5, "the partial trip home is still robot time"


def test_the_arm_must_actually_be_home_when_the_backend_can_tell():
    world = World([Step(in_bowl=True)])
    world.backend.home_joints = [0.0, -60.0, 25.0, 85.0, -75.0, 100.0]
    world.backend.get_joints = lambda: {"shoulder_pan": 40.0, "shoulder_lift": -60.0, "elbow_flex": 25.0, "wrist_flex": 85.0, "wrist_roll": -75.0, "gripper": 100.0}
    rec = world.run(ScriptedLLM([reply(block("s.open_gripper()"))]))
    assert not rec.success and "did not reach home" in rec.error
    world.backend.get_joints = lambda: dict(zip(["shoulder_pan", "shoulder_lift", "elbow_flex", "wrist_flex", "wrist_roll", "gripper"], world.backend.home_joints))
    world2 = World([Step(in_bowl=True)])
    world2.backend.home_joints = world.backend.home_joints
    world2.backend.get_joints = world.backend.get_joints
    assert world2.run(ScriptedLLM([reply(block("s.open_gripper()"))])).success


def test_the_cube_leaving_the_bowl_while_homing_is_a_failure():
    world = World([Step(in_bowl=True)])
    original = world.skills.go_home

    def knock_it_out():
        original()
        world.backend.in_bowl = False

    world.skills.go_home = knock_it_out
    rec = world.run(ScriptedLLM([reply(block("s.open_gripper()"))]))
    assert not rec.success and "left the bowl" in rec.error


def test_motion_is_the_delta_of_cumulative_telemetry():
    world = World([Step(motion_s=2.0), Step(motion_s=3.0), Step(motion_s=0.0)])
    world.skills.motion_s = 100.0  # a Skills object that already moved: only the deltas count
    rec = world.run(ScriptedLLM([reply(block("s.look()"))] * 3), max_turns=3)
    assert rec.motion_s == 5.0
    turns = [t.motion_s for t in world.of(AgentTurn)]
    assert turns == [2.0, 3.0, 0.0]


def test_motion_falls_back_to_the_backend_clock_and_then_to_wall_time():
    world = World([Step(motion_s=2.5), Step(in_bowl=True, motion_s=1.5)], skills_cls=FakeSkillsNoTelemetry)
    rec = world.run(ScriptedLLM([reply(block("s.look()"))] * 2))
    assert rec.notes["motion_source"] == "backend" and rec.motion_s == 2.5 + 1.5 + 1.0 and rec.success

    ticks = iter(range(0, 1000, 5))
    world = World([Step(in_bowl=True, motion_s=0.0)], skills_cls=FakeSkillsNoTelemetry)
    del FakeBackend.now  # a backend with no clock at all
    try:
        rec = run_agent_episode(ScriptedLLM([reply(block("s.look()"))]), world.host, world.skills, world.backend, clock=lambda: next(ticks))
    finally:
        FakeBackend.now = lambda self: self.t
    assert rec.notes["motion_source"] == "wall" and rec.motion_s > 0


def test_refusals_are_reported_per_turn_and_totalled_in_the_record():
    world = World([Step(refusals=["too_fast@3"]), Step(refusals=["unreachable@1"])])
    llm = ScriptedLLM([reply(block("s.look()"))] * 2)
    rec = world.run(llm, max_turns=2)
    assert rec.refusals == ["too_fast@3", "unreachable@1"]
    second = llm.calls[1]["messages"][1]["content"]
    assert "too_fast@3" in second and "unreachable@1" not in second
    assert "unreachable@1" in world.of(AgentTurn)[1].result and "too_fast@3" not in world.of(AgentTurn)[1].result


def test_log_lines_are_not_repeated_between_turns():
    steps = [Step(skill_log=["[t=1.00s] look: cube at (0.2, 0.05)"]), Step(skill_log=["[t=2.00s] close_gripper: opening 18.9"])]
    world = World(steps)
    llm = ScriptedLLM([reply(block("s.look()"))] * 3)
    world.run(llm, max_turns=3)
    third = llm.calls[2]["messages"][1]["content"]
    first_result = third.split("[turn 1] you ran:")[1].split("[turn 2] you ran:")[0]
    second_result = third.split("[turn 2] you ran:")[1]
    assert "look: cube" in first_result and "close_gripper" not in first_result
    assert "close_gripper" in second_result and "look: cube" not in second_result


def test_real_backend_uses_the_clock_for_wall_time_and_the_cap():
    now = [1000.0]

    def clock():
        now[0] += 20.0
        return now[0]

    world = World([Step(motion_s=1.0)] * 10, backend_name="real")
    rec = world.run(ScriptedLLM([reply(block("s.look()"))] * 10), max_turns=10, wall_cap_s=100.0, clock=clock)
    assert rec.backend == "real" and rec.notes["stopped_by"] == "wall cap"
    assert rec.wall_s > 0 and rec.wall_s != rec.llm_s + rec.motion_s, "real wall time is the clock, not a sum"


def test_exec_timeout_is_passed_to_the_host_and_a_host_crash_is_survived():
    world = World([Step()])
    world.run(ScriptedLLM([reply(block("s.look()"))]), max_turns=1, exec_timeout_s=12.0)
    assert world.host.timeouts == [12.0]

    class Crashing(FakeHost):
        def exec_snippet(self, code, *, timeout_s=None):
            raise OSError("pipe closed")

    world = World([])
    world.host = Crashing(world.skills, world.backend, [])
    llm = ScriptedLLM([reply(block("s.look()")), reply(block("s.look()"))])
    rec = world.run(llm, max_turns=2)
    assert not rec.success and "sandbox error: OSError: pipe closed" in llm.calls[1]["messages"][1]["content"]


def test_the_host_is_stopped_even_when_something_blows_up():
    world = World([])

    class Exploding(ScriptedLLM):
        def chat(self, *a, **k):
            raise KeyboardInterrupt

    with pytest.raises(KeyboardInterrupt):
        world.run(Exploding([]))
    assert world.host.stopped == 1


# ------------------------------------------------------------------------------- the baseline run
def make_stack(episode_steps, *, name="sim", home_s=1.0, before=None):
    backend = FakeBackend(name)
    return Stack(
        name=name,
        backend=backend,
        make_skills=lambda: FakeSkills(backend, home_s=home_s),
        make_host=lambda: FakeHost(None, backend, episode_steps()),
        before_episode=before,
    )


def test_run_baseline_runs_episodes_writes_jsonl_and_publishes(tmp_path):
    events = []
    bus = EventBus([events.append], threaded=False)
    stack = make_stack(lambda: [Step(motion_s=2.0, in_bowl=True)])
    llm = ScriptedLLM([reply(block("s.look()"))], repeat_last=True)
    result = run_baseline(
        llm, stack, episodes=3, max_turns=5, wall_cap_s=100.0, bus=bus, run_dir=tmp_path,
        model_key="nemotron_super_vl_nebius", model_text="Nemotron 3.5 Super VL via Nebius Token Factory",
        seed_start=7, task_text=TASK,
    )  # fmt: skip
    assert result.successes == 3 and len(result.records) == 3 and result.stopped_by == ""
    assert stack.backend.resets == [7, 8, 9]
    rows = [EpisodeRecord.from_dict(r) for r in read_jsonl(tmp_path / "episodes.jsonl")]
    assert [(r.seed, r.placement, r.model_key) for r in rows] == [(7, "seed7", "nemotron_super_vl_nebius"), (8, "seed8", "nemotron_super_vl_nebius"), (9, "seed9", "nemotron_super_vl_nebius")]
    assert [e.kind for e in events][:2] == ["RunStarted", "PhaseStarted"] and events[-1].kind == "RunFinished"
    started = events[0]
    assert isinstance(started, RunStarted) and started.coder == "Nemotron 3.5 Super VL via Nebius Token Factory" and started.sim_only
    assert events[1].name == "agent" and isinstance(events[1], PhaseStarted)
    assert [e.episode for e in events if isinstance(e, AgentTurn)] == [1, 2, 3], "episodes are numbered from 1"
    finished = events[-1]
    assert isinstance(finished, RunFinished) and finished.ok and finished.totals["sim_success"] == 3 and finished.totals["episodes"] == 3
    assert finished.totals["usd"] == pytest.approx(0.03) and finished.totals["median_time_s"] == rows[0].wall_s
    assert "3/3 episodes succeeded" in finished.message


def test_run_baseline_stops_when_the_budget_is_spent(tmp_path):
    events = []
    spent = [0.0]
    stack = make_stack(lambda: [Step(in_bowl=True)])

    class Spender(ScriptedLLM):
        def chat(self, *a, **k):
            spent[0] += 1.0
            return super().chat(*a, **k)

    llm = Spender([reply(block("s.look()"))], repeat_last=True)
    result = run_baseline(llm, stack, episodes=10, bus=EventBus([events.append], threaded=False), run_dir=tmp_path, budget_usd=2.0, usd_spent=lambda: spent[0])
    assert len(result.records) == 2 and result.stopped_by == "budget"
    assert any(isinstance(e, Notice) and "budget" in e.message for e in events)
    assert not events[-1].ok


def test_run_baseline_gives_up_after_repeated_llm_failures(tmp_path):
    events = []
    stack = make_stack(lambda: [])
    llm = ScriptedLLM([LLMError("boom")], repeat_last=True)
    result = run_baseline(llm, stack, episodes=10, bus=EventBus([events.append], threaded=False), run_dir=tmp_path, max_llm_failures=2)
    assert len(result.records) == 2 and result.stopped_by == "llm"
    assert any(isinstance(e, Notice) and e.level == "error" for e in events)


def test_run_baseline_warns_once_when_there_is_no_camera(tmp_path):
    events = []
    stack = make_stack(lambda: [Step(in_bowl=True)])
    run_baseline(ScriptedLLM([reply(block("s.look()"))], repeat_last=True), stack, episodes=2, bus=EventBus([events.append], threaded=False), run_dir=tmp_path)
    assert [e.message for e in events if isinstance(e, Notice)] == ["no camera image was available: the agent steers from detections only"]


def test_real_episodes_wait_for_the_operator_and_do_not_reset_a_seed(tmp_path):
    asked = []
    stack = make_stack(lambda: [Step(in_bowl=True)], name="real", before=lambda i, n: asked.append((i, n)))
    result = run_baseline(ScriptedLLM([reply(block("s.look()"))], repeat_last=True), stack, episodes=2, run_dir=tmp_path)
    assert asked == [(1, 2), (2, 2)] and stack.backend.resets == [None, None]
    assert [(r.backend, r.seed, r.placement) for r in result.records] == [("real", None, "placement1"), ("real", None, "placement2")]


def test_summarize_uses_medians_of_the_successful_episodes():
    def rec(ok, wall, llm_s, usd):
        return EpisodeRecord(mode="agent", backend="sim", success=ok, wall_s=wall, llm_s=llm_s, motion_s=wall - llm_s, llm_calls=3, tokens_in=100, tokens_out=10, usd=usd)

    totals = summarize([rec(True, 100, 80, 0.1), rec(True, 120, 90, 0.2), rec(False, 150, 140, 0.3), rec(True, 200, 100, 0.1)])
    assert totals["episodes"] == 4 and totals["successes"] == 3 and totals["sim_success"] == 3 and totals["sim_total"] == 4
    assert totals["median_time_s"] == 120 and totals["median_llm_s"] == 90 and totals["median_motion_s"] == 30
    assert totals["llm_calls"] == 12 and totals["usd"] == pytest.approx(0.7)
    empty = summarize([])
    assert empty["median_time_s"] is None and empty["episodes"] == 0


# ------------------------------------------------------------------------------------- the real arm
def test_real_refusal_needs_a_terminal():
    assert "stdin is not a terminal" in real_refusal(SimpleNamespace(isatty=lambda: False))
    assert real_refusal(SimpleNamespace(isatty=lambda: True)) is None
    assert real_refusal(SimpleNamespace()) is not None, "no isatty at all: refuse"


def test_build_real_stack_connects_with_the_camera_and_prompts_the_operator(monkeypatch):
    from caap.safety import SafetyConfig

    calls = {}

    class FakeHardwareError(RuntimeError):
        pass

    class FakeReal:
        name = "real"

        def __init__(self, **kwargs):
            calls["init"] = kwargs
            self.safety = SimpleNamespace(config=SafetyConfig())

        def require_taught_poses(self):
            calls["poses_checked_before_connect"] = "connect" not in calls
            return {}

        def taught_bowl_xy(self):
            return 0.31, -0.12

        def connect(self, **kwargs):
            calls["connect"] = kwargs
            calls["timeout_at_connect"] = self.safety.config.episode_timeout_s

        def close(self):
            calls["closed"] = True

    monkeypatch.setitem(
        sys.modules, "caap.backend_real", SimpleNamespace(RealBackend=FakeReal, HardwareError=FakeHardwareError)
    )
    seen = {}
    monkeypatch.setattr("caap.skills.Skills", lambda backend, **kw: seen.update(kw) or "skills")
    events, asked = [], []
    bus = EventBus([events.append], threaded=False)
    stack = build_real_stack(0.4, None, bus, ask=lambda text: asked.append(text) or "", episode_timeout_s=180.0)
    assert calls["poses_checked_before_connect"] is True, "the arm is not energised for a missing pose"
    assert stack.make_skills() == "skills"
    assert seen["config"]["scene"]["bowl_xy"] == [0.31, -0.12], "the BOWL pose that was taught, not the sim's"
    assert stack.name == "real" and calls["connect"] == {"camera": True} and calls["init"]["speed_scale"] == 0.4
    assert stack.backend.safety.config.episode_timeout_s == 180.0, "the 40 s CaaP watchdog would trip an agent episode"
    assert calls["timeout_at_connect"] == 180.0, "raised before the backend connects"
    assert stack.backend.safety.config.vmax_deg_s == SafetyConfig().vmax_deg_s, "nothing else about safety changes"
    stack.before_episode(2, 5)
    assert "episode 2/5" in asked[0] and any(isinstance(e, OperatorPrompt) for e in events)
    stack.close()
    assert calls["closed"]


def test_the_real_stack_refuses_before_connecting_when_a_pose_is_not_taught(monkeypatch):
    from caap.safety import SafetyConfig

    calls = {}

    class FakeHardwareError(RuntimeError):
        pass

    class FakeReal:
        def __init__(self, **kwargs):
            self.safety = SimpleNamespace(config=SafetyConfig())

        def require_taught_poses(self):
            raise FakeHardwareError("pose(s) not taught yet: look. Teach them first: caap robot teach --name look")

        def connect(self, **kwargs):
            calls["connect"] = True

    monkeypatch.setitem(
        sys.modules, "caap.backend_real", SimpleNamespace(RealBackend=FakeReal, HardwareError=FakeHardwareError)
    )
    with pytest.raises(StackUnavailable, match="caap robot teach --name look"):
        build_real_stack(0.5, None, None)
    assert "connect" not in calls


def test_the_sim_stack_does_not_use_the_poses_taught_on_the_real_arm(monkeypatch, tmp_path):
    import shutil

    from robot_fakes import START

    from caap import paths
    from caap.backend_real import save_pose

    cdir = tmp_path / "config"
    shutil.copytree(paths.config_dir(), cdir)
    for name in ("home", "look", "bowl", "check"):
        save_pose(name, dict(START, shoulder_pan=17.0), cdir)
    seen = {}
    monkeypatch.setattr(
        "caap.backend_sim.SimBackend",
        lambda config, poses=None: seen.update(poses=poses) or SimpleNamespace(close=lambda: None),
    )
    stack = agent_loop.build_sim_stack(0.5, cdir)
    stack.close()
    assert seen["poses"] == {}, "the simulator keeps its own HOME/LOOK/CHECK"


def test_a_missing_stack_is_a_clear_error(monkeypatch):
    monkeypatch.setitem(sys.modules, "caap.backend_sim", None)
    with pytest.raises(StackUnavailable, match="simulation stack is not available"):
        agent_loop.build_sim_stack()


# --------------------------------------------------------------------------------------- the CLI
runner = CliRunner()
NO_KEYS = {k: "" for k in ("NEBIUS_API_KEY", "NVIDIA_API_KEY", "ANTHROPIC_API_KEY", "OPENAI_API_KEY")}


def cli_env(tmp_path):
    return {**NO_KEYS, "CAAP_RUNS_DIR": str(tmp_path / "runs"), **{f"CAAP_{r}": "" for r in ("CODER", "AGENT", "FALLBACK")}}


def run_dirs(tmp_path):
    return sorted((tmp_path / "runs").glob("*-agent"))


def test_the_real_arm_is_refused_without_a_terminal_before_anything_is_built(tmp_path, monkeypatch):
    monkeypatch.setattr(agent_cmds, "_build_stack", lambda *a, **k: pytest.fail("a stack was built"))
    monkeypatch.setattr(agent_cmds, "_make_llm", lambda *a, **k: pytest.fail("an LLM was built"))
    result = runner.invoke(app, ["baseline", "agent", "--backend", "real", "--episodes", "1"], env=cli_env(tmp_path))
    assert result.exit_code == 3
    assert "Refusing to drive the real arm" in result.output and "interactive terminal" in result.output
    assert not (tmp_path / "runs").exists(), "no run directory is even created"


@pytest.mark.parametrize(
    "args",
    [["--backend", "mars"], ["--episodes", "0"], ["--max-turns", "0"], ["--wall-cap", "0"], ["--speed-scale", "2"], ["--model", "nope"]],
)
def test_usage_errors_exit_2(tmp_path, args):
    result = runner.invoke(app, ["baseline", "agent", *args], env=cli_env(tmp_path))
    assert result.exit_code == 2, result.output


def fake_stack_factory():
    return lambda name, speed_scale, config_dir, bus, wall_cap: make_stack(
        lambda: [Step(motion_s=2.0), Step(motion_s=3.0, in_bowl=True)]
    )


def test_baseline_agent_cli_with_a_scripted_model(tmp_path, monkeypatch):
    llm = ScriptedLLM([reply(block("s.look()"))], repeat_last=True)
    monkeypatch.setattr(agent_cmds, "_make_llm", lambda cfg, run_dir, bus: llm)
    monkeypatch.setattr(agent_cmds, "_build_stack", fake_stack_factory())
    result = runner.invoke(app, ["--ui", "plain", "baseline", "agent", "--episodes", "2", "--model", "claude_sonnet"], env=cli_env(tmp_path))
    assert result.exit_code == 0, result.output
    (run_dir,) = run_dirs(tmp_path)
    rows = list(read_jsonl(run_dir / "episodes.jsonl"))
    assert len(rows) == 2 and all(r["mode"] == "agent" and r["success"] for r in rows)
    assert {r["model_key"] for r in rows} == {"claude_sonnet"}, "the --model flag picked the agent model"
    assert (run_dir / "events.jsonl").exists()
    assert "episode done" in result.output and "agent episode 1 turn 1" in result.output
    assert "2/2 episodes succeeded" in result.output


def test_the_operator_path_builds_the_real_stack_with_a_watchdog_that_outlasts_the_wall_cap(tmp_path, monkeypatch):
    """A terminal is present (faked), so the refusal steps aside; the stack itself is a fake arm."""
    seen = {}
    asked = []

    def build(name, speed_scale, config_dir, bus, wall_cap):
        seen.update(name=name, speed_scale=speed_scale, wall_cap=wall_cap)
        return make_stack(lambda: [Step(in_bowl=True)], name="real", before=lambda i, n: asked.append((i, n)))

    monkeypatch.setattr(agent_loop, "real_refusal", lambda stdin=None: None)
    monkeypatch.setattr(agent_cmds, "_build_stack", build)
    monkeypatch.setattr(agent_cmds, "_make_llm", lambda cfg, run_dir, bus: ScriptedLLM([reply(block("s.look()"))], repeat_last=True))
    result = runner.invoke(
        app, ["--ui", "plain", "baseline", "agent", "--backend", "real", "--episodes", "2", "--wall-cap", "100", "--speed-scale", "0.4"],
        env=cli_env(tmp_path),
    )  # fmt: skip
    assert result.exit_code == 0, result.output
    assert seen == {"name": "real", "speed_scale": 0.4, "wall_cap": 100.0}
    assert asked == [(1, 2), (2, 2)], "the operator resets the cube before every episode"
    (run_dir,) = run_dirs(tmp_path)
    assert [r["backend"] for r in read_jsonl(run_dir / "episodes.jsonl")] == ["real", "real"]


def test_notes_become_part_of_the_system_prompt_and_change_the_prompt_id(tmp_path, monkeypatch):
    notes = tmp_path / "notes.md"
    notes.write_text("- refine_cube hovers first; grasp at its result\n- close the gripper slowly\n", encoding="utf-8")
    llm = ScriptedLLM([reply(block("s.look()"))], repeat_last=True)
    monkeypatch.setattr(agent_cmds, "_make_llm", lambda cfg, run_dir, bus: llm)
    monkeypatch.setattr(agent_cmds, "_build_stack", fake_stack_factory())
    base = runner.invoke(app, ["--ui", "plain", "baseline", "agent", "--episodes", "1"], env=cli_env(tmp_path))
    with_notes = runner.invoke(
        app, ["--ui", "plain", "baseline", "agent", "--episodes", "1", "--notes", str(notes)], env=cli_env(tmp_path)
    )
    assert base.exit_code == with_notes.exit_code == 0
    plain_system, noted_system = llm.calls[0]["messages"][0]["content"], next(
        c["messages"][0]["content"] for c in llm.calls[1:] if "LESSONS FROM EARLIER RUNS" in c["messages"][0]["content"]
    )
    assert "LESSONS FROM EARLIER RUNS" not in plain_system
    assert noted_system.startswith(plain_system) and "- refine_cube hovers first; grasp at its result" in noted_system
    rows = [r for d in run_dirs(tmp_path) for r in read_jsonl(d / "episodes.jsonl")]
    assert len({r["version"] for r in rows}) == 2, "the prompt id tells the rows apart"
    assert sorted(r["notes"]["notes_used"] for r in rows) == [False, True]
    assert runner.invoke(app, ["baseline", "agent", "--notes", str(tmp_path / "nope.md")], env=cli_env(tmp_path)).exit_code == 2


def test_baseline_agent_cli_json_lines(tmp_path, monkeypatch):
    monkeypatch.setattr(agent_cmds, "_make_llm", lambda cfg, run_dir, bus: ScriptedLLM([reply(block("s.look()"))], repeat_last=True))
    monkeypatch.setattr(agent_cmds, "_build_stack", fake_stack_factory())
    result = runner.invoke(app, ["--json", "baseline", "agent", "--episodes", "1"], env=cli_env(tmp_path))
    assert result.exit_code == 0, result.output
    kinds = [json.loads(line)["type"] for line in result.stdout.splitlines() if line.startswith("{")]
    assert kinds[0] == "RunStarted" and "AgentTurn" in kinds and "EpisodeDone" in kinds and kinds[-1] == "RunFinished"


def test_baseline_agent_cli_exit_4_when_the_llm_keeps_failing(tmp_path, monkeypatch):
    monkeypatch.setattr(agent_cmds, "_make_llm", lambda cfg, run_dir, bus: ScriptedLLM([LLMError("down")], repeat_last=True))
    monkeypatch.setattr(agent_cmds, "_build_stack", fake_stack_factory())
    result = runner.invoke(app, ["--ui", "plain", "baseline", "agent", "--episodes", "5"], env=cli_env(tmp_path))
    assert result.exit_code == 4
    (run_dir,) = run_dirs(tmp_path)
    assert len(list(read_jsonl(run_dir / "episodes.jsonl"))) == 2


def test_baseline_agent_cli_reports_a_missing_stack(tmp_path, monkeypatch):
    def missing(*a, **k):
        raise StackUnavailable("the simulation stack is not available (No module named 'caap.backend_sim')")

    monkeypatch.setattr(agent_cmds, "_build_stack", missing)
    monkeypatch.setattr(agent_cmds, "_make_llm", lambda *a, **k: ScriptedLLM([]))
    result = runner.invoke(app, ["--ui", "plain", "baseline", "agent", "--episodes", "1"], env=cli_env(tmp_path))
    assert result.exit_code == 2 and "simulation stack is not available" in result.output


# ---------------------------------------------------------------- the real simulation, end to end
sim = pytest.mark.skipif(
    not (Path(__file__).resolve().parent.parent / "assets" / "so101").is_dir(), reason="assets/so101 is not merged"
)

SOLVE = [
    block("ok = s.look(1.2)\ncube = s.detect_cube()\nprint(ok, cube)\ncube"),
    block(
        "x, y, yaw = cube\n"
        "p = s.plan([(x, y, 0.07, yaw, 2.0, 0)])\nprint(p)\ns.execute(p)\n"
        "p2 = s.plan([(x, y, 0.016, yaw, 1.4, 0)])\nprint(p2)\ns.execute(p2)\n"
        "print(s.close_gripper(60.0), s.is_holding())"
    ),
    block(
        "bx, by = s.bowl_pose()\n"
        "for wp in [(x, y, 0.09, yaw, 1.6, 1), (bx, by, 0.09, yaw, 2.2, 1), (bx, by, 0.07, yaw, 1.0, 1)]:\n"
        "    p = s.plan([wp])\n    print(p)\n    s.execute(p)\n"
        "s.open_gripper()"
    ),
]


@sim
def test_a_scripted_agent_solves_the_task_in_the_real_simulation():
    stack = agent_loop.build_sim_stack()
    try:
        stack.backend.reset(0)
        llm = ScriptedLLM([reply(t) for t in SOLVE])
        events = []
        rec = run_agent_episode(
            llm, stack.make_host(), stack.make_skills(), stack.backend, max_turns=6, episode=1,
            seed=0, placement="seed0", bus=EventBus([events.append], threaded=False),
        )  # fmt: skip
        assert rec.success, rec
        assert rec.notes["turns"] == 3 and rec.notes["motion_source"] == "telemetry" and rec.llm_calls == 3
        assert 8.0 < rec.motion_s < 30.0, "robot seconds, not compute seconds"
        assert rec.wall_s == pytest.approx(rec.llm_s + rec.motion_s)
        assert stack.backend.cube_in_bowl()
        second = llm.calls[1]["messages"][1]["content"]
        assert "look: cube at" in second and "value: [" in second, "the model sees the skills' log and the value"
        assert [t.turn for t in events if isinstance(t, AgentTurn)] == [1, 2, 3]
    finally:
        stack.close()


@sim
def test_the_real_sandbox_rejects_a_bad_snippet_and_the_agent_can_recover():
    stack = agent_loop.build_sim_stack()
    try:
        stack.backend.reset(1)
        llm = ScriptedLLM([reply(block("while True:\n    s.look()")), reply(block("import os\nos.system('x')")), reply("FAIL: giving up")])
        rec = run_agent_episode(llm, stack.make_host(), stack.make_skills(), stack.backend, max_turns=5)
        assert not rec.success and rec.notes["stopped_by"] == "agent gave up"
        second = llm.calls[1]["messages"][1]["content"]
        assert "REJECTED before running" in second and "`while` loops are not allowed" in second
        third = llm.calls[2]["messages"][1]["content"]
        assert "`import os` is not allowed" in third
        assert rec.motion_s == 0.0
    finally:
        stack.close()


@sim
def test_baseline_agent_cli_runs_the_real_stack_with_the_stub_model(tmp_path):
    """No network: the stub model answers FAIL, so every episode ends on turn 1, but the whole stack
    (SimBackend, Skills, sandbox host, renderer, run directory) is real."""
    result = runner.invoke(
        app, ["--ui", "plain", "baseline", "agent", "--episodes", "2", "--model", "stub"], env=cli_env(tmp_path)
    )
    assert result.exit_code == 0, result.output
    (run_dir,) = run_dirs(tmp_path)
    rows = list(read_jsonl(run_dir / "episodes.jsonl"))
    assert [r["seed"] for r in rows] == [0, 1] and all(not r["success"] for r in rows)
    assert all(r["error"].startswith("agent gave up: the stub model cannot control the arm") for r in rows)
    assert all(r["model_key"] == "stub" and r["notes"]["images_sent"] == 1 for r in rows)
