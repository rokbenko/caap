"""RealTrialRunner with a fake arm, fake skills and a fake host: every verdict path, no hardware."""

from types import SimpleNamespace

import numpy as np
import pytest

from caap.llm import ScriptedLLM
from caap.loop_types import OperatorQuit
from caap.real_runner import RealTrialRunner, missing_poses
from caap.types import HostResult, SafetyStop


class FakeBackend:
    def __init__(self):
        self.moves = []
        self.resets = []
        self.clock_ended = 0
        self.safety = SimpleNamespace(max_track_err_deg=3.2, end_episode=self._end)
        self.xy_offset_cm = (0.4, -0.2)
        self.gripper_at_grasp = 12.0

    def _end(self):
        self.clock_ended += 1

    def go_to_pose(self, name, **kw):
        self.moves.append(name)

    def reset(self, seed=None):
        self.resets.append(seed)

    def capture(self):
        return np.zeros((8, 8, 3), dtype=np.uint8)


class FakeSkills:
    def __init__(self, in_bowl=True):
        self.in_bowl = in_bowl
        self.home_calls = 0

    def telemetry(self):
        return {"wall_s": 9.5, "motion_s": 9.5, "recoveries": 1, "grasp_opening": 14.0, "marks": {"grasp": 3.0}}

    def cube_in_bowl(self):
        return self.in_bowl

    def go_home(self):
        self.home_calls += 1


class FakeHost:
    def __init__(self, result):
        self.result = result
        self.calls = []

    def run_policy(self, src, skills, timeout_s=None):
        self.calls.append((src, timeout_s))
        return self.result


class Prompts:
    JUDGE_SCHEMA = {"type": "object"}

    def judge_prompt(self, task_text, **kw):
        return f"judge: {task_text}"


def scripted_ask(*answers):
    seen = []
    answers = list(answers)

    def ask(keys, message):
        seen.append((list(keys), message))
        return answers.pop(0) if answers else None

    ask.seen = seen
    return ask


def runner(backend, skills, host, ask, **kw):
    return RealTrialRunner(
        backend,
        make_skills=lambda b: skills,
        make_host=lambda: host,
        ask=ask,
        encode=lambda frame: b"PNG",
        sleep=lambda s: None,
        **kw,
    )


OK = HostResult(ok=True, returned="done", marks={"approach": 1.0, "grasp": 3.0}, wall_s=10.0)


def test_a_successful_trial_reports_everything():
    backend, skills, host = FakeBackend(), FakeSkills(), FakeHost(OK)
    ask = scripted_ask("r", "y")
    trial = runner(backend, skills, host, ask).run_trial("SRC", version=3, index=2, budget=5)
    assert trial.success and trial.human == "y" and trial.vision_ok is True
    assert trial.duration_s == 9.5 and trial.track_err_deg == 3.2 and trial.xy_offset_cm == (0.4, -0.2)
    assert trial.gripper_at_grasp == 14.0 and trial.recoveries == 1 and trial.self_verdict == "done"
    assert trial.before_png == b"PNG" and trial.after_png == b"PNG"
    assert trial.record.mode == "policy" and trial.record.backend == "real" and trial.record.version == "v3"
    assert backend.moves == ["look"] and backend.resets == [2], "BEFORE picture first, then the clock starts"
    assert backend.clock_ended == 1 and skills.home_calls == 1
    assert host.calls == [("SRC", 40.0)]
    assert ask.seen[0][0] == ["r", "q"] and "Trial 2/5" in ask.seen[0][1]
    assert ask.seen[1][0] == ["y", "n", "enter"]


def test_the_operator_overrides_the_camera():
    backend, skills = FakeBackend(), FakeSkills(in_bowl=True)
    trial = runner(backend, skills, FakeHost(OK), scripted_ask("r", "n")).run_trial("S", version=1, index=1, budget=1)
    assert trial.vision_ok is True and trial.human == "n" and not trial.success


def test_enter_accepts_the_camera_verdict():
    for in_bowl in (True, False):
        trial = runner(FakeBackend(), FakeSkills(in_bowl), FakeHost(OK), scripted_ask("r", "enter")).run_trial(
            "S", version=1, index=1, budget=1
        )
        assert trial.human is None and trial.success is in_bowl


def test_no_console_falls_back_to_the_camera():
    trial = runner(FakeBackend(), FakeSkills(True), FakeHost(OK), scripted_ask("r", None)).run_trial(
        "S", version=1, index=1, budget=1
    )
    assert trial.success and trial.human is None


def test_q_ends_the_run_before_anything_moves():
    backend = FakeBackend()
    with pytest.raises(OperatorQuit):
        runner(backend, FakeSkills(), FakeHost(OK), scripted_ask("q")).run_trial("S", version=1, index=1, budget=1)
    assert backend.moves == [] and backend.resets == []


def test_a_safety_stop_during_the_policy_is_raised_not_scored():
    stopped = HostResult(ok=False, error="tracking error", safety_stop=True)
    backend = FakeBackend()
    with pytest.raises(SafetyStop):
        runner(backend, FakeSkills(), FakeHost(stopped), scripted_ask("r")).run_trial("S", version=1, index=1, budget=1)
    assert backend.clock_ended == 1


def test_the_vision_judge_is_advisory_and_recorded():
    llm = ScriptedLLM(['{"success": true, "reason": "the cube sits in the bowl"}'])
    trial = runner(
        FakeBackend(), FakeSkills(), FakeHost(OK), scripted_ask("r", "enter"), llm=llm, prompts=Prompts(), task_text="t"
    ).run_trial("S", version=1, index=1, budget=1)
    assert trial.vl_success is True and "bowl" in trial.vl_reason
    assert llm.calls[0]["purpose"] == "judge" and len(llm.calls[0]["images"]) == 2


def test_an_unreachable_judge_does_not_stop_the_trial():
    llm = ScriptedLLM([RuntimeError("down")])
    trial = runner(
        FakeBackend(), FakeSkills(), FakeHost(OK), scripted_ask("r", "y"), llm=llm, prompts=Prompts(), task_text="t"
    ).run_trial("S", version=1, index=1, budget=1)
    assert trial.success and trial.vl_success is None


def test_missing_poses_lists_what_was_not_taught():
    assert missing_poses({"home": [0] * 6, "look": None, "bowl": [0] * 6}) == ["look", "check"]
    assert missing_poses(None) == ["home", "look", "bowl", "check"]
    assert missing_poses({n: [0] * 6 for n in ("home", "look", "bowl", "check")}) == []
