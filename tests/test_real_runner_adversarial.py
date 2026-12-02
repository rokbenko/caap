"""RealTrialRunner when things go wrong: no console, no camera, a policy that raises or hangs, a stop
during the moves after the policy. Fake arm and skills; the sandbox host is the real one where the
test is about the child process. No hardware."""

from types import SimpleNamespace

import numpy as np
import pytest
from test_real_runner import OK, FakeBackend, FakeHost, FakeSkills, Prompts, runner, scripted_ask

from caap.llm import ScriptedLLM
from caap.loop_types import OperatorQuit
from caap.policy_host import PolicyHost
from caap.real_runner import RealTrialRunner
from caap.safety import SafetyTrip
from caap.types import HostResult, SafetyStop

GOOD = 'PARAMS = {}\n\ndef run(s):\n    return "done"\n'
RAISES = "PARAMS = {}\n\ndef run(s):\n    return 1 / 0\n"
HANGS = "PARAMS = {}\n\ndef run(s):\n    for _ in range(100000):\n        for _ in range(100000):\n            pass\n"


class Camera(FakeBackend):
    """A fake arm whose camera returns the scripted frames, one per capture (None = no frame)."""

    def __init__(self, *frames):
        super().__init__()
        self.frames = list(frames)

    def capture(self):
        return self.frames.pop(0) if self.frames else None


FRAME = np.zeros((8, 8, 3), dtype=np.uint8)


class LabelPrompts(Prompts):
    def __init__(self):
        self.labels = []

    def judge_prompt(self, task_text, **kw):
        self.labels.append(kw.get("labels"))
        return f"judge: {task_text}"


def judged(backend, ask):
    llm = ScriptedLLM(['{"success": true, "reason": "the cube sits in the bowl"}'])
    prompts = LabelPrompts()
    trial = runner(backend, FakeSkills(), FakeHost(OK), ask, llm=llm, prompts=prompts, task_text="t").run_trial(
        "S", version=1, index=1, budget=1
    )
    return trial, llm, prompts


# --------------------------------------------------------------------------------- the operator
def test_without_a_console_no_trial_starts():
    backend, host = FakeBackend(), FakeHost(OK)
    with pytest.raises(OperatorQuit) as quit_:  # ask() returns None when there is nobody to press r
        runner(backend, FakeSkills(), host, scripted_ask(None)).run_trial("S", version=1, index=1, budget=1)
    assert "a person must press r for every real trial" in str(quit_.value)
    assert backend.moves == [] and backend.resets == [] and host.calls == [], "nothing moved without the r key"


def test_ctrl_c_at_the_verdict_prompt_reaches_the_session():
    def ask(keys, message):
        if "y" in keys:
            raise KeyboardInterrupt
        return "r"

    skills = FakeSkills()
    with pytest.raises(KeyboardInterrupt):
        runner(FakeBackend(), skills, FakeHost(OK), ask).run_trial("S", version=1, index=1, budget=1)
    assert skills.home_calls == 1, "the arm was already home when the operator was asked"


# ----------------------------------------------------------------------------------- the camera
def test_no_camera_at_all_skips_the_judge_and_the_operator_decides():
    trial, llm, _ = judged(Camera(None, None), scripted_ask("r", "y"))
    assert llm.calls == [], "nothing to look at: the judge is not called"
    assert trial.success and trial.human == "y" and trial.vl_success is None
    assert trial.before_png is None and trial.after_png is None


def test_the_judge_never_judges_a_trial_from_its_before_picture_alone():
    trial, llm, _ = judged(Camera(FRAME, None), scripted_ask("r", "n"))
    assert llm.calls == [], "the BEFORE picture cannot say where the cube ended up"
    assert trial.vl_success is None and not trial.success


def test_the_judge_is_told_when_it_gets_the_after_picture_only():
    trial, llm, prompts = judged(Camera(None, FRAME), scripted_ask("r", "enter"))
    assert len(llm.calls) == 1 and len(llm.calls[0]["images"]) == 1
    assert prompts.labels == [("AFTER",)]
    assert trial.vl_success is True


def test_a_frame_that_cannot_be_encoded_is_treated_as_no_frame():
    def encode(frame):
        raise ValueError("not an image")

    trial = RealTrialRunner(
        FakeBackend(), make_skills=lambda b: FakeSkills(), make_host=lambda: FakeHost(OK),
        ask=scripted_ask("r", "y"), encode=encode, sleep=lambda s: None,
    ).run_trial("S", version=1, index=1, budget=1)  # fmt: skip
    assert trial.success and trial.before_png is None and trial.after_png is None


# ------------------------------------------------------------------------------- what is reported
def test_a_gripper_that_closed_on_nothing_is_reported_as_zero_not_as_unknown():
    class Empty(FakeSkills):
        def telemetry(self):
            return {"wall_s": 5.0, "motion_s": 5.0, "grasp_opening": 0.0}

    backend = FakeBackend()
    backend.gripper_at_grasp = None
    trial = runner(backend, Empty(), FakeHost(OK), scripted_ask("r", "n")).run_trial("S", version=1, index=1, budget=1)
    assert trial.gripper_at_grasp == 0.0


def test_a_trial_without_telemetry_still_produces_a_record():
    class Bare:
        def cube_in_bowl(self):
            return False

        def go_home(self):
            pass

    failed = HostResult(ok=False, error="sandbox process exited", wall_s=0.3)
    trial = runner(FakeBackend(), Bare(), FakeHost(failed), scripted_ask("r", None)).run_trial(
        "S", version=2, index=1, budget=3
    )
    assert not trial.success and trial.human is None and trial.error == "sandbox process exited"
    assert trial.duration_s == 0.3 and trial.segments == {} and trial.self_verdict is None
    assert trial.record.success is False and trial.record.error == "sandbox process exited"


# -------------------------------------------------------------------------------------- stops
def test_the_latched_trip_is_what_ends_the_run_with_its_reason():
    class Stopped(FakeSkills):  # execute() swallowed the stop and the policy returned normally
        def telemetry(self):
            return {"wall_s": 3.0, "safety_stop": True}

    backend = FakeBackend()
    backend.safety.stopped = SafetyTrip("E-STOP pressed: holding the pose", "estop")
    host = FakeHost(HostResult(ok=True, returned="failed: transport refused"))
    with pytest.raises(SafetyStop) as caught:
        runner(backend, Stopped(), host, scripted_ask("r")).run_trial("S", version=1, index=1, budget=1)
    assert "E-STOP pressed" in str(caught.value) and getattr(caught.value, "reason", "") == "estop"
    assert backend.clock_ended == 1


@pytest.mark.parametrize("where", ["cube_in_bowl", "go_home"])
def test_a_stop_during_the_moves_after_the_policy_ends_the_run_before_any_verdict(where):
    class Stops(FakeSkills):
        def cube_in_bowl(self):
            if where == "cube_in_bowl":
                raise SafetyStop("tracking error")
            return True

        def go_home(self):
            raise SafetyStop("E-STOP pressed")

    llm = ScriptedLLM([])
    ask = scripted_ask("r", "y")
    with pytest.raises(SafetyStop):
        runner(FakeBackend(), Stops(), FakeHost(OK), ask, llm=llm, prompts=Prompts(), task_text="t").run_trial(
            "S", version=1, index=1, budget=1
        )
    assert llm.calls == [] and len(ask.seen) == 1, "no judge call and no verdict prompt after a stop"


def test_a_failed_bowl_check_does_not_lose_the_trial():
    class Broken(FakeSkills):
        def cube_in_bowl(self):
            raise RuntimeError("check pose refused")

    skills = Broken()
    trial = runner(FakeBackend(), skills, FakeHost(OK), scripted_ask("r", "y")).run_trial(
        "S", version=1, index=1, budget=1
    )
    assert trial.success and trial.vision_ok is None and "bowl check failed" in trial.error
    assert skills.home_calls == 1, "the arm still went home"


# ------------------------------------------------------------------- the real sandbox child process
def real_host_runner(backend, skills, ask, **kw):
    hosts = []

    def make_host():
        hosts.append(PolicyHost(timeout_s=20))
        return hosts[-1]

    made = RealTrialRunner(
        backend, make_skills=lambda b: skills, make_host=make_host, ask=ask,
        encode=lambda frame: b"PNG", sleep=lambda s: None, **kw,
    )  # fmt: skip
    return made, hosts


def test_a_policy_that_raises_is_a_failed_trial_and_the_next_trial_works():
    backend, skills = FakeBackend(), FakeSkills(in_bowl=False)
    trials, hosts = real_host_runner(backend, skills, scripted_ask("r", "enter", "r", "y"))
    first = trials.run_trial(RAISES, version=1, index=1, budget=2)
    assert not first.success and "ZeroDivisionError" in first.error
    assert "line 4" in first.traceback_tail, "the model gets the line of its own code"
    assert first.record.success is False and skills.home_calls == 1 and backend.clock_ended == 1
    second = trials.run_trial(GOOD, version=2, index=2, budget=2)
    assert second.success and second.self_verdict == "done" and second.error is None
    assert all(host._proc is None for host in hosts), "every child was reaped"
    assert backend.resets == [1, 2] and backend.clock_ended == 2


def test_a_hanging_policy_is_killed_and_the_next_trial_still_works():
    backend, skills = FakeBackend(), FakeSkills(in_bowl=False)
    trials, hosts = real_host_runner(backend, skills, scripted_ask("r", "n", "r", "y"), timeout_s=1.5)
    first = trials.run_trial(HANGS, version=1, index=1, budget=2)
    assert not first.success and "timed out" in first.error
    assert hosts[0]._proc is None, "the child was killed and reaped"
    assert skills.home_calls == 1 and backend.clock_ended == 1, "the clock stopped and the arm went home"
    second = trials.run_trial(GOOD, version=1, index=2, budget=2)
    assert second.success and second.error is None and skills.home_calls == 2


def test_the_runner_uses_the_episode_time_it_was_given():
    host = FakeHost(OK)
    runner(FakeBackend(), FakeSkills(), host, scripted_ask("r", "y"), timeout_s=25.0).run_trial(
        "S", version=1, index=1, budget=1
    )
    assert host.calls == [("S", 25.0)]


def test_fake_namespace_backend_without_a_safety_layer_still_runs():
    backend = FakeBackend()
    backend.safety = SimpleNamespace()  # no end_episode, no max_track_err_deg
    trial = runner(backend, FakeSkills(), FakeHost(OK), scripted_ask("r", "y")).run_trial(
        "S", version=1, index=1, budget=1
    )
    assert trial.success and trial.track_err_deg is None
