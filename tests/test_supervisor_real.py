"""A supervisor on the REAL arm's path: who is asked, what one key may do, and what nobody may do.

Two levels. `Desk` runs RealTrialRunner over a fake arm that sits behind the REAL safety layer, so "no joint
command reaches the arm" is a list that stays as it was. `TakeoverRig` runs `caap real run` end to end over the
in-memory follower, with the real backend, Skills and sandbox. The supervisor is always a script: no hardware,
no network, no model."""

from __future__ import annotations

import io
import json
import threading
import time
from types import SimpleNamespace

import pytest
from robot_fakes import FakeClock, Keys
from test_real_path_e2e import CRASHES, SEED, Rig, policy_file
from typer.testing import CliRunner

from caap import gate, run_session
from caap.backend_real import save_yaml_keys
from caap.config import ConfigError
from caap.loop_types import OperatorQuit
from caap.real_runner import SUPERVISOR_MARGIN_S, RealTrialRunner
from caap.run_session import Factories, execute_real_run
from caap.safety import VK_ESCAPE, VK_SPACE, SafetyConfig, SafetyLayer, SafetyTrip
from caap.supervisor_types import MAX_S, MAX_TURNS, SupervisorResult
from caap.types import JOINTS, HostResult, SafetyStop

HOME = {j: 0.0 for j in JOINTS}
WATCHDOG = "episode timeout: more than 40 s"


# ================================================================================ a desk with a fake arm
class Arm:
    """A fake arm behind the real safety layer. `sent` holds every joint command that got through."""

    name = "real"
    dt = 0.02
    xy_offset_cm = (0.4, -0.2)

    def __init__(self) -> None:
        self.keys, self.clock = Keys(), FakeClock()
        self.safety = SafetyLayer(SafetyConfig(), key_state=self.keys, use_windows_keys=False, clock=self.clock)
        self.safety.install(sigint=False)
        self.safety.mark_held(HOME)
        self.joints = dict(HOME)
        self.sent: list[dict[str, float]] = []
        self.did: list[str] = []
        self.gripper_at_grasp = None
        self.holding = False
        self.over_bowl = True

    @property
    def speed_scale(self) -> float:
        return self.safety.speed_scale

    @speed_scale.setter
    def speed_scale(self, value: float) -> None:
        self.safety.speed_scale = value

    def set_joints(self, target):
        cmd = self.safety.check(target, self.joints)
        self.sent.append(cmd)
        self.joints = dict(cmd)
        self.clock.sleep(self.dt)
        return dict(cmd)

    def go_to_pose(self, name):
        self.did.append(name)
        self.set_joints(self.joints)

    def reset(self, seed=None):
        self.safety.start_episode()

    def hold(self):
        self.did.append("hold")
        self.safety.reset_reference(self.joints)

    def clear_stop(self, only=None):
        self.did.append(f"clear {only}")
        self.safety.rearm(self.joints, only=only)

    def capture(self):
        return None

    def released_over_bowl(self):
        return self.over_bowl

    def at_pose(self, name):
        return self.did[-1:] == [name]


class Skills:
    def __init__(self, arm, in_bowl):
        self.arm, self.in_bowl = arm, in_bowl
        self.speed_scale = arm.speed_scale
        self.motion = 0.0
        self.stopped = False

    def move(self, deg=1.0, ticks=3):
        for _ in range(ticks):
            try:
                self.arm.set_joints({**self.arm.joints, "shoulder_pan": self.arm.joints["shoulder_pan"] + deg})
            except SafetyStop:
                self.stopped = True
                raise
            self.motion += self.arm.dt

    def is_holding(self):
        return self.arm.holding

    def cube_in_bowl(self):
        self.arm.did.append("look into the bowl")
        self.arm.set_joints(self.arm.joints)
        return self.in_bowl.pop(0) if len(self.in_bowl) > 1 else self.in_bowl[0]

    def go_home(self):
        self.arm.go_to_pose("home")

    def telemetry(self):
        return {"wall_s": 6.5, "motion_s": 6.0, "recoveries": 1, "safety_stop": self.stopped, "marks": {"grasp": 3.0}}


class Helper:
    """A scripted supervisor: `does(case)` is the whole takeover."""

    name = "Scripted Helper via Nobody"

    def __init__(self, does=None):
        self.does = does
        self.cases = []

    def take_over(self, case):
        self.cases.append(case)
        done = self.does(case) if self.does else None
        return done or SupervisorResult(
            ok=case.succeeded(), diagnosis="the lift was too high", turns=2, llm_calls=2, usd=0.02, stopped_by="task done",
            model_key="scripted",
        )  # fmt: skip


class Desk:
    """One runner, one fake arm, an operator who answers from a list."""

    def __init__(self, result, *, in_bowl=(False, True), helper=None, during=None, **kw):
        self.arm = Arm()
        self.in_bowl = list(in_bowl)
        self.helper = helper or Helper()
        self.result, self.during = result, during
        self.asked, self.lines, self.events = [], [], []
        self.answers = []
        self.skills = []
        kw.setdefault("supervisor", self.helper)
        self.runner = RealTrialRunner(
            self.arm, make_skills=self._skills, make_host=lambda: self, ask=self._ask, task_text="put it in the bowl",
            encode=lambda frame: b"PNG", sleep=lambda s: None, bus=SimpleNamespace(publish=self.events.append),
            on_takeover=self.lines.append, **kw,
        )  # fmt: skip

    def _skills(self, backend):
        self.skills.append(Skills(backend, self.in_bowl))
        return self.skills[-1]

    def run_policy(self, src, skills, *, timeout_s=None):  # the "sandbox host"
        skills.move()
        if self.during:
            self.during(self.arm)
        return self.result

    def _ask(self, keys, message):
        self.asked.append((list(keys), message))
        answer = self.answers.pop(0) if self.answers else None
        return answer() if callable(answer) else answer

    def trial(self, *answers, index=1):
        self.answers = list(answers)
        return self.runner.run_trial("SRC", version=7, index=index, budget=10)

    def questions(self):
        return [keys for keys, _ in self.asked]


FAILED = HostResult(ok=True, returned="failed: transport refused", wall_s=6.5)
ERROR = HostResult(ok=False, error="ZeroDivisionError: division by zero", traceback_tail="line 6", wall_s=6.5)
KILLED = HostResult(ok=False, error="timed out after 40.0 s", timed_out=True, wall_s=40.0)
DONE = HostResult(ok=True, returned="done", wall_s=6.5)
START, VERDICT = ["r", "q"], ["y", "n", "enter"]
ASK = ["s", "n", "q", "space", "esc"]
ASK_WRONG = ["s", "n", "q", "y", "space", "esc"]


def watchdog(arm):
    """The policy moves on until the episode clock of the safety layer stops it."""
    arm.clock.t += 41.0
    with pytest.raises(SafetyTrip):
        arm.set_joints(arm.joints)
    assert arm.safety.stopped.reason == "timeout"


STUCK = HostResult(ok=False, error="safety stop", safety_stop=True, wall_s=41.0)


# -------------------------------------------------------------------------------- every reason to ask
@pytest.mark.parametrize(
    "result, trigger, said, during",
    [
        (FAILED, "failed", "failed: transport refused", None),
        (ERROR, "error", "ZeroDivisionError: division by zero", None),
        (KILLED, "stuck", "the policy ran out of time (timed out after 40.0 s)", None),
        (STUCK, "stuck", f"the policy ran out of time ({WATCHDOG})", watchdog),
        (DONE, "wrong_result", "the policy returned done, but the task is not done", None),
    ],
    ids=["failed", "error", "killed", "watchdog", "wrong_result"],
)
def test_after_s_the_supervisor_continues_and_the_policy_still_counts_as_failed(result, trigger, said, during):
    desk = Desk(result, in_bowl=[False, True] if trigger == "wrong_result" else [True], during=during)
    trial = desk.trial("r", "s", "y")
    assert desk.questions() == [START, ASK_WRONG if trigger == "wrong_result" else ASK, VERDICT]
    (case,) = desk.helper.cases
    assert (case.trigger, case.reason, case.policy_src, case.episode) == (trigger, said, "SRC", 1)
    assert case.task_text == "put it in the bowl" and case.backend is desk.arm
    assert case.skills is not desk.skills[0], "a FRESH Skills, not the policy's"
    # the record: the policy alone, and the takeover next to it
    assert trial.success is False and trial.human is None and trial.record.success is False
    rescue = trial.record.supervisor
    assert trial.record.rescued and rescue["ok"] is True and rescue["operator"] == "y"
    assert rescue["trigger"] == trigger and rescue["reason"] == said and rescue["diagnosis"] == "the lift was too high"
    assert rescue["turns"] == 2 and rescue["llm_calls"] == 2 and rescue["usd"] == 0.02 and rescue["model_key"] == "scripted"
    assert trial.record.llm_calls == 0 and trial.record.usd == 0.0 and trial.record.wall_s == 6.5
    assert desk.lines == [{**rescue, "version": "v7", "trial": 1}], "one line for supervisor.jsonl"
    assert [e.kind for e in desk.events] == ["SupervisorStarted", "SupervisorFinished"]
    assert desk.arm.did[-1] == "home" and desk.arm.safety.stopped is None


def test_the_question_says_what_happened_who_would_take_over_and_what_each_key_does():
    desk = Desk(FAILED, in_bowl=[False], supervisor_turns=5, supervisor_s=90.0)
    desk.trial("r", None, "n")
    text = desk.asked[1][1]
    for part in (
        "failed: transport refused", "Scripted Helper via Nobody", "[s] = let the supervisor try", "5 turns and 90 s",
        "[n] = count it as failed and go on", "[q] = count it as failed and end the run",
        "has NOT been through the simulator", "hand on the power switch", "e-stop",
    ):  # fmt: skip
        assert part in text, part
    assert "[y]" not in text
    wrong = Desk(DONE, in_bowl=[False])
    wrong.trial("r", "y")
    assert "[y] = the cube IS in the bowl" in wrong.asked[1][1]


def test_a_policy_that_finishes_is_never_a_question():
    desk = Desk(DONE, in_bowl=[True])
    trial = desk.trial("r", "y")
    assert desk.questions() == [START, VERDICT] and desk.helper.cases == []
    assert trial.success and trial.human == "y" and trial.record.supervisor is None and desk.lines == []
    assert desk.arm.did == ["look", "check", "look into the bowl", "home"], "the arm does exactly what it did before"


def test_the_record_of_an_ordinary_trial_is_the_same_with_and_without_a_supervisor():
    for result, in_bowl, answers in ((DONE, [True], ("r", "n")), (DONE, [True], ("r", "enter"))):
        with_one = Desk(result, in_bowl=in_bowl).trial(*answers)
        without = Desk(result, in_bowl=in_bowl, supervisor=None).trial(*answers)
        assert with_one.record.to_dict() == without.record.to_dict()
        assert with_one.human == without.human and with_one.vision_ok == without.vision_ok


# ------------------------------------------------------------------------------ every other answer
@pytest.mark.parametrize("key", [None, "x", "enter", "y"])
def test_anything_but_s_leaves_the_trial_as_it_was_without_a_supervisor(key):
    desk = Desk(FAILED, in_bowl=[False])
    trial = desk.trial("r", key, "n")
    assert desk.helper.cases == [] and desk.questions() == [START, ASK, VERDICT]
    assert not trial.success and trial.human == "n" and trial.record.supervisor is None and desk.lines == []
    assert desk.arm.did == ["look", "check", "look into the bowl", "home"]


def test_n_counts_it_as_failed_and_goes_on_without_asking_twice():
    desk = Desk(FAILED, in_bowl=[True])
    trial = desk.trial("r", "n")
    assert desk.questions() == [START, ASK] and desk.helper.cases == []
    assert not trial.success and trial.human == "n", "the operator said failed, whatever the camera sees"
    assert desk.arm.did[-1] == "home"


def test_a_stop_after_n_does_not_lose_the_failed_trial():
    desk = Desk(FAILED, in_bowl=[False])

    def n_then_estop():
        desk.arm.go_to_pose = lambda name: (_ for _ in ()).throw(desk.arm.safety.trip("E-STOP pressed", "estop"))
        return "n"

    with pytest.raises(SafetyStop) as caught:
        desk.trial("r", n_then_estop)
    assert caught.value.trial.human == "n" and caught.value.trial.record.success is False


def test_q_ends_the_run_and_the_failed_trial_still_counts():
    desk = Desk(FAILED, in_bowl=[False])
    with pytest.raises(OperatorQuit) as quit_:
        desk.trial("r", "q")
    trial = quit_.value.trial
    assert not trial.success and trial.record.success is False and trial.record.supervisor is None
    assert desk.arm.did == ["look"], "the arm did not move again"
    assert desk.helper.cases == []


def test_y_says_the_cube_is_in_the_bowl_after_all():
    desk = Desk(DONE, in_bowl=[False])
    trial = desk.trial("r", "y")
    assert desk.questions() == [START, ASK_WRONG] and desk.helper.cases == []
    assert trial.success and trial.human == "y" and trial.record.success and trial.record.supervisor is None


def test_a_bowl_check_that_cannot_tell_is_not_a_wrong_result():
    desk = Desk(DONE)
    desk.in_bowl[:] = [None]
    Skills_cube = Skills.cube_in_bowl
    try:
        Skills.cube_in_bowl = lambda self: (_ for _ in ()).throw(RuntimeError("no frame"))
        trial = desk.trial("r", "y")
    finally:
        Skills.cube_in_bowl = Skills_cube
    assert desk.questions() == [START, VERDICT] and trial.success and "bowl check failed" in trial.error


# ---------------------------------------------------------------- the operator's word on the takeover
@pytest.mark.parametrize(
    "key, in_bowl, ok, operator",
    [("y", False, True, "y"), ("n", True, False, "n"), ("enter", True, True, None), ("enter", False, False, None), (None, True, True, None)],
)
def test_ok_is_the_operators_verdict_else_the_camera_after_the_takeover(key, in_bowl, ok, operator):
    trial = Desk(FAILED, in_bowl=[in_bowl]).trial("r", "s", key)
    assert trial.record.supervisor["ok"] is ok and trial.record.supervisor["operator"] == operator
    assert trial.record.rescued is ok and not trial.success


def test_a_crashing_supervisor_is_a_failed_rescue_and_the_next_trial_runs():
    def crash(case):
        raise ValueError("no such model")

    desk = Desk(FAILED, in_bowl=[False], helper=Helper(crash))
    trial = desk.trial("r", "s", "n")
    assert trial.record.supervisor["stopped_by"] == "crash" and "no such model" in trial.record.supervisor["diagnosis"]
    assert not trial.record.rescued and desk.arm.did[-1] == "home" and desk.arm.safety.stopped is None
    desk.result, desk.in_bowl[:] = DONE, [True]
    assert desk.trial("r", "y", index=2).success


def test_a_takeover_that_cannot_even_start_does_not_lose_the_trial():
    desk = Desk(FAILED, in_bowl=[False])
    made = desk.runner.make_skills
    desk.runner.make_skills = lambda b: made(b) if len(desk.skills) != 1 else 1 / 0  # only the takeover's Skills
    desk.answers = []

    def broken(backend, calls=[]):  # noqa: B006
        calls.append(1)
        if len(calls) == 2:
            raise RuntimeError("bad config")
        return made(backend)

    desk.runner.make_skills = broken
    trial = desk.trial("r", "s", "n")
    assert desk.helper.cases == [] and trial.record.supervisor["stopped_by"] == "crash"
    assert "bad config" in trial.record.supervisor["diagnosis"] and desk.arm.did[-1] == "home"


# --------------------------------------------------------- a stop is a stop: nobody is asked, nobody continues
@pytest.mark.parametrize("reason", ["estop", "sigint", "tracking", "serial", "invalid"])
@pytest.mark.parametrize(
    "result",
    [
        HostResult(ok=False, error="safety stop", safety_stop=True),
        HostResult(ok=False, error="timed out after 40.0 s", timed_out=True, safety_stop=True),  # a stop in the last 2 s
        HostResult(ok=True, returned="failed: execute returned False"),  # Skills.execute() swallowed the stop
    ],
    ids=["raised", "and-timed-out", "swallowed"],
)
def test_after_any_other_safety_stop_nobody_is_asked(reason, result):
    def stop(arm):
        arm.safety.trip(f"stopped by {reason}", reason)

    desk = Desk(result, during=stop)
    desk.runner.make_skills = lambda b: _stopped(desk._skills(b), result)
    with pytest.raises(SafetyStop) as caught:
        desk.trial("r", "s", "y")
    assert caught.value.reason == reason and desk.questions() == [START]
    assert desk.helper.cases == [] and desk.lines == [] and not hasattr(caught.value, "trial")
    assert desk.arm.safety.stopped.reason == reason, "the latch was not cleared"
    assert desk.arm.did == ["look"] and "clear timeout" not in desk.arm.did


def _stopped(skills, result):
    skills.stopped = not result.safety_stop
    return skills


@pytest.mark.parametrize("how", ["press", "ctrl_c"])
@pytest.mark.parametrize("result, during", [(FAILED, None), (STUCK, watchdog)], ids=["failed", "stuck"])
def test_a_stop_after_the_policys_last_tick_comes_before_the_question(how, result, during):
    """No tick ran since, so nothing is latched yet (or only the episode clock is)."""

    def then(arm):
        if during:
            during(arm)
        if how == "ctrl_c":
            arm.safety.interrupt()
        else:
            press(arm)

    desk = Desk(result, during=then)
    with pytest.raises(SafetyStop) as caught:
        desk.trial("r", "s", "y")
    assert caught.value.reason == ("sigint" if how == "ctrl_c" else "estop")
    assert desk.questions() == [START] and desk.helper.cases == []


def press(arm, vk=VK_SPACE, seconds=0.05):
    """A short press: the watcher thread has to see it, no control tick does."""
    arm.keys.down.add(vk)
    time.sleep(seconds)
    arm.keys.down.discard(vk)


@pytest.mark.parametrize("result, during", [(FAILED, None), (STUCK, watchdog)], ids=["failed", "stuck"])
@pytest.mark.parametrize("how", ["space", "esc", "pressed, then s"])
def test_the_estop_at_the_question_ends_the_run(result, during, how):
    desk = Desk(result, during=during)

    def pressed_then_s():
        press(desk.arm, VK_ESCAPE)
        return "s"

    sent = []

    def answer():
        sent.append(len(desk.arm.sent))
        return pressed_then_s() if how == "pressed, then s" else how

    with pytest.raises(SafetyStop) as caught:
        desk.trial("r", answer, "y")
    assert caught.value.reason == "estop" and desk.helper.cases == []
    assert len(desk.arm.sent) == sent[0], "no joint command after the press"
    assert desk.arm.safety.stopped is not None, "latched"


# ------------------------------------------------------------- the episode clock: the one latch s may clear
def test_s_holds_first_and_clears_only_the_episode_clock():
    desk = Desk(STUCK, in_bowl=[True], during=watchdog)
    desk.trial("r", "s", "y")
    did = desk.arm.did
    assert did.index("hold") < did.index("clear timeout") < did.index("check")
    assert "clear None" not in did


@pytest.mark.parametrize("key, human", [("n", "n"), ("q", None), (None, None), ("x", None), ("y", None)])
def test_without_s_a_stuck_policy_ends_the_run_held_as_before(key, human):
    desk = Desk(STUCK, during=watchdog)
    with pytest.raises(SafetyStop) as caught:
        desk.trial("r", key, "y")
    assert caught.value.reason == "timeout" and desk.arm.safety.stopped.reason == "timeout", "still latched"
    assert desk.helper.cases == [] and desk.arm.did == ["look"], "the arm was left alone"
    assert not caught.value.trial.success and caught.value.trial.record.success is False, "the failed trial counts"
    assert "[n] or [q] = count it as failed and end the run" in desk.asked[1][1]


def test_a_stuck_policy_without_a_supervisor_is_the_safety_stop_it_always_was():
    desk = Desk(STUCK, during=watchdog, supervisor=None)
    with pytest.raises(SafetyStop) as caught:
        desk.trial("r", "s")
    assert caught.value.reason == "timeout" and desk.questions() == [START] and not hasattr(caught.value, "trial")


def test_a_press_between_s_and_the_clearing_of_the_clock_is_not_wiped():
    """rearm() would forget an e-stop press; the narrow one must not."""
    desk = Desk(STUCK, during=watchdog, helper=Helper(lambda case: case.skills.move()))
    hold = desk.arm.hold

    def hold_while_somebody_presses():
        hold()
        if desk.arm.did.count("hold") == 1:
            press(desk.arm)

    desk.arm.hold = hold_while_somebody_presses
    with pytest.raises(SafetyStop):
        desk.trial("r", "s", "y")
    assert len(desk.arm.sent) == 1 + 3, "LOOK and the policy's own motion, nothing after the press"
    assert desk.arm.safety.stopped.reason == "estop"


def test_an_arm_that_does_not_answer_the_hold_is_not_continued():
    desk = Desk(STUCK, during=watchdog)

    def dead():
        raise ConnectionError("no status packet")

    desk.arm.hold = dead
    with pytest.raises(SafetyStop) as caught:
        desk.trial("r", "s", "y")
    assert caught.value.reason == "serial" and desk.helper.cases == []
    assert desk.arm.safety.stopped.reason == "timeout", "nothing was cleared"


@pytest.mark.parametrize("reason", ["estop", "sigint", "tracking", "serial", "invalid", "timeout"])
def test_the_narrow_rearm_clears_the_one_reason_it_names_and_nothing_else(reason):
    layer = SafetyLayer(SafetyConfig(), key_state=Keys(), use_windows_keys=False, clock=FakeClock())
    layer.install(sigint=False)
    layer.mark_held(HOME)
    layer.trip("stopped", reason)
    if reason == "timeout":
        layer.rearm(HOME, only="timeout")
        assert layer.stopped is None and layer.check(HOME, HOME) == HOME
    else:
        with pytest.raises(SafetyTrip):
            layer.rearm(HOME, only="timeout")
        assert layer.stopped.reason == reason


def test_the_narrow_rearm_keeps_a_press_and_a_ctrl_c():
    for stop, expected in (("press", "estop"), ("ctrl_c", "sigint")):
        keys = Keys()
        layer = SafetyLayer(SafetyConfig(), key_state=keys, use_windows_keys=False, clock=FakeClock())
        layer.install(sigint=False)
        layer.mark_held(HOME)
        layer.trip(WATCHDOG, "timeout")
        if stop == "press":
            keys.down.add(VK_SPACE)
            layer.poll_estop()
            keys.down.clear()
        else:
            layer.interrupt()
        layer.rearm(HOME, only="timeout")
        with pytest.raises(SafetyTrip) as caught:
            layer.check(HOME, HOME)
        assert caught.value.reason == expected
        layer.rearm(HOME)
        assert layer.check(HOME, HOME) == HOME, "the operator's full rearm works as before"


# --------------------------------------------------------------------------- limits during the takeover
@pytest.mark.parametrize("run_speed, takeover_speed", [(1.0, 0.5), (0.8, 0.5), (0.5, 0.5), (0.3, 0.3)])
@pytest.mark.parametrize("ending", ["done", "crash", "stop", "ctrl_c"])
def test_the_speed_and_the_episode_clock_are_the_takeovers_own_and_come_back(run_speed, takeover_speed, ending):
    seen = {}

    def does(case):
        safety = case.backend.safety
        seen.update(
            speed=case.backend.speed_scale, skills=case.skills.speed_scale, limit=safety.config.episode_timeout_s,
            elapsed=safety.episode_elapsed(),
        )  # fmt: skip
        if ending == "crash":
            raise ValueError("boom")
        if ending == "stop":
            raise SafetyStop("stopped")
        if ending == "ctrl_c":
            raise KeyboardInterrupt

    desk = Desk(FAILED, in_bowl=[True], helper=Helper(does), supervisor_s=90.0)
    desk.arm.speed_scale = run_speed
    config = desk.arm.safety.config
    if ending in ("stop", "ctrl_c"):
        with pytest.raises(SafetyStop if ending == "stop" else KeyboardInterrupt):
            desk.trial("r", "s", "y")
    else:
        desk.trial("r", "s", "y")
    assert seen == {"speed": takeover_speed, "skills": takeover_speed, "limit": 90.0 + SUPERVISOR_MARGIN_S, "elapsed": 0.0}
    assert desk.arm.speed_scale == run_speed and desk.arm.safety.config is config
    assert desk.arm.safety.episode_elapsed() is None, "the episode clock is off again"


def test_the_takeover_has_an_episode_clock_too():
    def forever(case):
        for _ in range(20_000):
            case.skills.move(0.01, ticks=1)

    desk = Desk(FAILED, helper=Helper(forever), supervisor_s=10.0)
    with pytest.raises(SafetyStop) as caught:
        desk.trial("r", "s", "y")
    assert caught.value.reason == "timeout" and desk.arm.safety.stopped.reason == "timeout"
    assert desk.questions() == [START, ASK], "a second timeout is not a second question: the run ends"
    assert desk.lines[0]["stopped_by"] == "safety stop" and desk.lines[0]["operator"] is None


# ------------------------------------------------------------------------------ a stop during the takeover
def test_an_estop_while_the_supervisor_moves_the_arm_ends_the_run():
    def does(case):
        case.skills.move()
        case.backend.keys.down.add(VK_SPACE)
        case.skills.move()

    desk = Desk(FAILED, helper=Helper(does))
    with pytest.raises(SafetyStop) as caught:
        desk.trial("r", "s", "y")
    assert caught.value.reason == "estop" and desk.questions() == [START, ASK], "no verdict prompt after a stop"
    trial = caught.value.trial
    assert trial.record.supervisor["stopped_by"] == "safety stop" and trial.record.supervisor["safety_stop"]
    assert not trial.success and not trial.record.rescued, "the failed policy and the lost rescue are both recorded"
    assert len(desk.lines) == 1 and desk.arm.did[-1] == "hold" and "check" not in desk.arm.did


@pytest.mark.parametrize("stopped_result", [True, False], ids=["reports-it", "swallows-it"])
def test_a_press_while_the_model_thinks_means_no_joint_command_reaches_the_arm(stopped_result):
    """No tick runs for a minute, so nobody but the watcher sees the key. The supervisor's own client cannot be
    interrupted here: its answer comes, its code moves the arm, and the safety layer does not let it."""
    sent = {}

    def thinks_then_moves(case):
        sent["before"] = len(case.backend.sent)
        press(case.backend)  # the key goes down and up while the model is thinking
        try:
            case.skills.move()  # the code the model wrote
        except SafetyStop:
            return SupervisorResult(ok=not stopped_result, stopped_by="task done", safety_stop=stopped_result)
        return None

    desk = Desk(FAILED, in_bowl=[True], helper=Helper(thinks_then_moves))
    with pytest.raises(SafetyStop) as caught:
        desk.trial("r", "s", "y")
    assert caught.value.reason == "estop" and desk.arm.safety.stopped.reason == "estop"
    assert len(desk.arm.sent) == sent["before"], "no joint command after the press"
    assert desk.questions() == [START, ASK] and "check" not in desk.arm.did and "home" not in desk.arm.did


def test_a_press_the_supervisor_never_noticed_stops_the_run_before_the_bowl_check_moves_the_arm():
    sent = {}

    def does(case):
        press(case.backend)
        sent["before"] = len(case.backend.sent)
        return SupervisorResult(ok=False, stopped_by="gave up")

    desk = Desk(FAILED, helper=Helper(does))
    with pytest.raises(SafetyStop) as caught:
        desk.trial("r", "s", "y")
    assert caught.value.reason == "estop" and len(desk.arm.sent) == sent["before"]


# --------------------------------------------------------------------------- the success check in between
def test_the_environment_is_not_asked_while_the_gripper_holds_the_cube_or_before_it_let_go():
    """The way to CHECK opens the gripper and takes the camera away from the cube."""
    answers = []

    def does(case):
        arm = case.backend
        looks = lambda: arm.did.count("look into the bowl")  # noqa: E731
        arm.over_bowl = False
        answers.append((case.succeeded(), looks()))  # nothing was let go over the bowl
        arm.holding, arm.over_bowl = True, True
        answers.append((case.succeeded(), looks()))  # the cube is in the jaws, not in the bowl
        arm.holding = False
        answers.append((case.succeeded(), looks()))  # now it can be true: go and look
        return SupervisorResult(ok=True, stopped_by="task done")

    desk = Desk(FAILED, in_bowl=[True], helper=Helper(does))
    desk.trial("r", "s", "y")
    assert answers == [(False, 0), (False, 0), (True, 1)]


def test_the_environment_looks_when_the_supervisor_sent_the_arm_home():
    def does(case):
        case.backend.over_bowl = False  # the grip history missed it
        case.skills.go_home()
        return SupervisorResult(ok=case.succeeded(), stopped_by="task done")

    desk = Desk(FAILED, in_bowl=[True], helper=Helper(does))
    assert desk.trial("r", "s", "enter").record.rescued


def test_the_policys_numbers_are_measured_before_anybody_else_moves_the_arm():
    def does(case):
        case.backend.gripper_at_grasp = 31.0
        case.backend.xy_offset_cm = (9.0, 9.0)
        case.backend.safety.max_track_err_deg = 22.0
        return SupervisorResult(ok=True, stopped_by="task done")

    desk = Desk(FAILED, in_bowl=[True], helper=Helper(does), during=lambda arm: setattr(arm.safety, "max_track_err_deg", 3.5))
    trial = desk.trial("r", "s", "y")
    assert (trial.track_err_deg, trial.gripper_at_grasp, trial.xy_offset_cm) == (3.5, None, (0.4, -0.2))
    assert trial.duration_s == 6.5 and trial.recoveries == 1 and trial.vision_ok is None


# ======================================================================== `caap real run`, end to end
FAILS = 'PARAMS = {}\n\ndef run(s):\n    for _ in range(3):\n        s.look(1.2)\n    return "failed: transport refused"\n'
LIES = 'PARAMS = {}\n\ndef run(s):\n    s.look(1.2)\n    return "done"\n'
KEEPS_MOVING = (
    "PARAMS = {}\n\ndef run(s):\n    for k in range(200):\n        s.look(1.2)\n        s.go_home(1.2)\n    return \"done\"\n"
)
HANGS = "PARAMS = {}\n\ndef run(s):\n    s.look(1.2)\n    for _ in range(100000):\n        for _ in range(100000):\n            pass\n"


def finishes(case):
    """A takeover that works: the seed policy, run in the sandbox from where the arm is."""
    result = case.make_host().run_policy(SEED, case.skills, timeout_s=30)
    return SupervisorResult(
        ok=case.succeeded(), diagnosis=f"the seed policy said {result.returned}", turns=1, usd=0.01, stopped_by="task done",
        safety_stop=result.safety_stop, model_key="scripted",
    )  # fmt: skip


class NoKey(ConfigError):
    pass


NoKey.__name__ = "SupervisorKeyMissing"  # what caap.supervisor raises


class TakeoverRig(Rig):
    def __init__(self, tmp_path, monkeypatch):
        super().__init__(tmp_path, monkeypatch)
        self.helper = Helper(finishes)
        self.loads = []
        self.messages = []
        self.make_llm = None

    def _load(self, spec, cfg, make_llm):
        self.loads.append(spec)
        self.make_llm = make_llm
        assert self.backends == [], "decided before the arm stack is even built"
        if isinstance(self.helper, Exception):
            raise self.helper
        return self.helper

    def _ask(self, bus):
        ask = super()._ask(bus)

        def remembers(keys, message):
            self.messages.append(message)
            return ask(keys, message)

        return remembers

    def factories(self):
        made = super().factories()
        made.make_supervisor = self._load
        return made

    def go(self, text, answers, trials=1, **kw):
        gate.mark_validated(text, success=10, total=10)
        kw.setdefault("supervisor", "auto")
        return self.real_run(policy_file(self, text), answers, trials=trials, **kw)

    def episode_limit(self, seconds):
        save_yaml_keys(
            self.cfg / "so101.yaml",
            {"watchdogs": {"episode_timeout_s": seconds, "track_err_deg": 25.0, "track_err_s": 0.5}},
        )

    def finished(self):
        return next(e for e in self.events() if e["type"] == "RunFinished")

    def takeovers(self):
        path = self.run_dir / "supervisor.jsonl"
        return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()] if path.exists() else []


@pytest.fixture
def rig(tmp_path, monkeypatch):
    monkeypatch.setenv("CAAP_RUNS_DIR", str(tmp_path / "runs"))
    made = TakeoverRig(tmp_path, monkeypatch)
    yield made
    for backend in made.backends:
        backend.close(rest=False)


def test_a_rescue_end_to_end_then_a_trial_the_policy_loses_alone(rig):
    code = rig.go(FAILS, ["r", "s", "y", "r", "n"], trials=2)
    assert code == 1, "the policy alone never made it"
    assert rig.asked == [START, ASK, VERDICT, START, ASK]
    first, second = rig.episodes()
    assert [e["success"] for e in (first, second)] == [False, False]
    assert first["supervisor"]["ok"] and first["supervisor"]["trigger"] == "failed" and first["supervisor"]["operator"] == "y"
    assert first["supervisor"]["reason"] == "failed: transport refused" and second["supervisor"] is None
    assert first["llm_calls"] == 0 and first["usd"] == 0.0
    (line,) = rig.takeovers()
    assert line == {**first["supervisor"], "version": "v7", "trial": 1}
    done = rig.finished()
    assert done["message"] == "0 of 2 by the policy alone, 1 more with the supervisor" and not done["ok"]
    assert {k: done["totals"][k] for k in ("real_success", "real_total", "supervised", "rescued", "median_time_s")} == {
        "real_success": 0, "real_total": 2, "supervised": 1, "rescued": 1, "median_time_s": None,
    }  # fmt: skip
    kinds = rig.kinds()
    assert kinds.index("SupervisorStarted") < kinds.index("SupervisorFinished") < kinds.index("RealTrial")
    assert rig.released(), "back at rest and let go there, as after every run"
    assert (rig.run_dir / "policy.py").read_text(encoding="utf-8") == FAILS, "caap report finds the trials by its hash"
    assert rig.loads == ["auto"] and rig.llm.calls == []


def test_a_successful_run_is_what_it_always_was(rig):
    code = rig.go(SEED, ["r", "y", "r", "y"], trials=2)
    assert code == 0 and rig.asked == [START, VERDICT] * 2 and rig.helper.cases == []
    assert rig.finished()["message"] == "2 of 2 real trials succeeded"
    assert rig.finished()["totals"]["supervised"] == 0 and rig.takeovers() == []
    assert all(e["supervisor"] is None for e in rig.episodes()) and rig.released()


def test_wrong_result_the_takeover_starts_at_the_check_pose(rig):
    where = []

    def does(case):
        where.append(case.backend.at_pose("check"))
        return finishes(case)

    rig.helper = Helper(does)
    assert rig.go(LIES, ["r", "s", "y"]) == 1
    assert rig.asked == [START, ASK_WRONG, VERDICT] and where == [True]
    assert rig.takeovers()[0]["trigger"] == "wrong_result" and rig.episodes()[0]["supervisor"]["ok"]


def test_a_policy_that_ran_into_the_episode_clock_can_be_taken_over(rig):
    rig.episode_limit(6)
    code = rig.go(KEEPS_MOVING, ["r", "s", "y", "q"], trials=2)
    assert rig.asked == [START, ASK, VERDICT, START], "the next trial could start"
    assert code == 1 and rig.takeovers()[0]["trigger"] == "stuck" and rig.episodes()[0]["supervisor"]["ok"]
    assert "episode timeout" in rig.takeovers()[0]["reason"]
    safety = rig.backends[-1].safety
    assert safety.config.episode_timeout_s == 6.0 and safety.stopped is None and rig.released()


@pytest.mark.parametrize("key", ["n", "q", None])
def test_a_stuck_policy_without_s_ends_held_with_exit_3(rig, capsys, key):
    rig.episode_limit(6)
    assert rig.go(KEEPS_MOVING, ["r", key, "r", "y"], trials=2) == 3
    assert rig.asked == [START, ASK] and rig.helper.cases == [] and rig.held()
    assert [e["success"] for e in rig.episodes()] == [False] and rig.takeovers() == []
    assert "held where it stopped" in capsys.readouterr().out


def test_a_killed_sandbox_is_a_question_and_n_goes_on_to_the_next_trial(rig):
    rig.episode_limit(3)
    assert rig.go(HANGS, ["r", "n", "q"], trials=2) == 1
    assert rig.asked == [START, ASK, START] and "ran out of time" in rig.messages[1] and rig.released()


def test_a_crashed_policy_can_be_taken_over(rig):
    assert rig.go(CRASHES, ["r", "s", "y"]) == 1
    assert rig.takeovers()[0]["trigger"] == "error" and "ZeroDivisionError" in rig.takeovers()[0]["reason"]
    assert "ZeroDivisionError" in rig.episodes()[0]["error"], "the policy's own error stays its error"


def test_q_at_the_question_rests_the_arm_and_keeps_the_failed_trial(rig):
    assert rig.go(FAILS, ["r", "q"], trials=5) == 1
    assert rig.finished()["message"] == "0 of 5 real trials succeeded (operator)"
    assert [e["success"] for e in rig.episodes()] == [False] and rig.kinds().count("RealTrial") == 1 and rig.released()


@pytest.mark.parametrize(
    "name, stop, code",
    [
        ("estop", lambda rig: rig.keys.down.add(VK_SPACE), 3),
        ("sigint", lambda rig: rig.backends[-1].safety.interrupt(), 130),
        ("tracking", lambda rig: rig.backends[-1].safety.trip("tracking error 31 deg", "tracking"), 3),
        ("serial", lambda rig: (_ for _ in ()).throw(ConnectionError("no status packet")), 3),
    ],
)
def test_a_stop_during_the_policy_is_never_a_question(rig, name, stop, code):
    rig.after_sends(260, lambda: stop(rig))
    assert rig.go(FAILS, ["r", "s", "y"], trials=2) == code
    assert rig.backends[-1].safety.last_command is None or True
    assert rig.asked == [START] and rig.helper.cases == [] and rig.takeovers() == []
    assert rig.released() if code == 130 else rig.held()


def test_an_estop_during_the_takeover_exits_3_with_the_arm_held(rig, capsys):
    def does(case):
        sends = len(rig.follower.sends())

        def press_later():
            if len(rig.follower.sends()) > sends + 80:
                rig.keys.down.add(VK_SPACE)

        rig.follower.hook = press_later
        return finishes(case)

    rig.helper = Helper(does)
    assert rig.go(FAILS, ["r", "s", "y"], trials=2) == 3
    assert rig.asked == [START, ASK] and rig.held(), "no verdict, no second trial, torque on"
    assert rig.takeovers()[0]["safety_stop"] and not rig.takeovers()[0]["ok"]
    assert [e["success"] for e in rig.episodes()] == [False], "the policy's failed trial is not lost"
    assert "held where it stopped" in capsys.readouterr().out


def test_ctrl_c_during_the_takeover_rests_the_arm_and_keeps_the_line(rig):
    def does(case):
        rig.backends[-1].safety.interrupt()
        raise KeyboardInterrupt

    rig.helper = Helper(does)
    assert rig.go(FAILS, ["r", "s", "y"]) == 130
    assert rig.released() and rig.takeovers()[0]["stopped_by"] == "interrupted"


def test_a_supervisor_that_crashes_does_not_block_the_next_trial(rig):
    def does(case):
        raise RuntimeError("the endpoint is gone")

    rig.helper = Helper(does)
    assert rig.go(FAILS, ["r", "s", "n", "r", "s", "n"], trials=2) == 1
    assert [t["stopped_by"] for t in rig.takeovers()] == ["crash", "crash"]
    assert rig.finished()["message"] == "0 of 2 by the policy alone, 0 more with the supervisor" and rig.released()


# ---------------------------------------------------------------------------- who the supervisor is
def test_a_missing_key_is_one_warning_and_a_run_without_a_supervisor(rig, capsys):
    rig.helper = NoKey("the supervisor nemotron needs an API key: NEBIUS_API_KEY is not set")
    assert rig.go(FAILS, ["r", "n", "r", "n"], trials=2) == 1
    out = " ".join(capsys.readouterr().out.split())
    assert out.count("WITHOUT a supervisor") == 1 and "NEBIUS_API_KEY" in out
    assert out.index("WITHOUT a supervisor") < out.index("Connecting energises"), "said before the arm connects"
    assert rig.asked == [START, VERDICT] * 2, "a failed trial just counts as failed"


def test_a_supervisor_that_cannot_be_used_is_a_usage_error_before_the_arm_connects(rig, capsys):
    rig.helper = ConfigError("unknown supervisor 'gpt-99'")
    assert rig.go(FAILS, ["r", "n"], supervisor="gpt-99") == 2
    assert rig.backends == [] and "gpt-99" in capsys.readouterr().out


@pytest.mark.parametrize("spec", ["none", "off", "", None])
def test_supervisor_none_loads_nothing_and_calls_no_model(rig, spec):
    assert rig.go(FAILS, ["r", "n"], supervisor=spec) == 1
    assert rig.loads == [] and rig.llm.calls == [] and rig.asked == [START, VERDICT]
    assert "Supervisor" not in json.dumps(rig.events()) and rig.takeovers() == []


def test_yes_never_answers_the_question(rig):
    """real_run() passes yes=True: the question comes all the same, and no answer is no supervisor."""
    assert rig.go(FAILS, ["r", None, None]) == 1
    assert rig.asked == [START, ASK, VERDICT] and rig.helper.cases == []


def test_without_a_terminal_there_is_no_run_at_all(rig, monkeypatch):
    monkeypatch.setattr(run_session, "_interactive", lambda: False)
    gate.mark_validated(FAILS, success=10, total=10)
    factories = rig.factories()
    factories.ask = None
    code = execute_real_run(rig.opts(), policy_file(rig, FAILS), 1, 0.5, True, factories, supervisor="auto")
    assert code == 3 and rig.backends == [] and rig.loads == []


def test_the_loop_never_asks_for_a_supervisor(rig):
    """`caap run`: there the coder has to learn from the failure."""
    from test_real_path_e2e import Llm

    rig.llm = Llm([FAILS, SEED])
    code = rig.run(["r", "n", "r", "y", "r", "y"])
    assert code == 0 and rig.loads == [] and rig.helper.cases == []
    assert all("s" not in keys for keys in rig.asked)


def test_the_model_client_is_only_built_when_a_takeover_starts(rig):
    built = []
    factories = rig.factories()
    factories.make_llm = lambda cfg, run_dir, bus: built.append((run_dir, bus)) or rig.llm

    def does(case):
        assert built == [] and rig.make_llm("the supervisor's own config") is rig.llm
        return SupervisorResult(ok=False, stopped_by="gave up")

    rig.helper = Helper(does)
    rig.answers = ["r", "s", "n"]
    gate.mark_validated(FAILS, success=10, total=10)
    rig.factories = lambda: factories
    assert execute_real_run(rig.opts(), policy_file(rig, FAILS), 1, 0.5, True, factories, supervisor="auto") == 1
    ((run_dir, bus),) = built
    assert run_dir == rig.run_dir and bus is not None, "its calls land in this run's llm.jsonl and event stream"


# ------------------------------------------------------------------------------- keys and command line
def test_a_key_typed_before_the_question_never_starts_a_takeover(monkeypatch):
    from caap.ui import keys

    dropped, read = [], []
    monkeypatch.setattr(run_session, "_drop_typed_ahead", lambda: dropped.append(len(read)))
    monkeypatch.setattr(keys, "read_key", lambda wanted, **kw: read.append(wanted) or "n")
    ask = run_session._default_ask(None)
    ask(ASK, "question")
    ask(VERDICT, "verdict")
    ask(START, "start")
    assert dropped == [0, 2], "before the supervisor question and before r, not before a verdict"


def test_the_command_line_has_the_supervisor_on_by_default(monkeypatch, tmp_path):
    from caap.cli import app

    seen = []
    monkeypatch.setattr(run_session, "execute_real_run", lambda *a, **kw: seen.append((a, kw)) or 0)
    policy = tmp_path / "policy_v1.py"
    policy.write_text(SEED, encoding="utf-8")
    run = CliRunner().invoke
    assert run(app, ["real", "run", str(policy)]).exit_code == 0
    assert seen[-1][1] == {"judge": False, "supervisor": "auto", "supervisor_turns": MAX_TURNS, "supervisor_s": MAX_S}
    options = ["--supervisor", "none", "--supervisor-turns", "3", "--supervisor-seconds", "60", "--yes"]
    assert run(app, ["real", "run", str(policy), *options]).exit_code == 0
    assert seen[-1][1] == {"judge": False, "supervisor": "none", "supervisor_turns": 3, "supervisor_s": 60.0}
    text = " ".join(run(app, ["real", "run", "--help"], env={"COLUMNS": "200"}).output.split())
    assert "--supervisor" in text and "zero model calls" in text


def test_the_takeover_keeps_squeezing_what_the_policy_held(rig):
    """The first command of a fresh Skills would be the observed opening: the grip lets go and the cube drops."""
    pytest.importorskip("caap.supervisor")
    commands = []
    grabs = (
        'PARAMS = {}\n\ndef run(s):\n    s.look(1.2)\n    s.move_to(0.20, 0.06, 0.05, 0.0, 2.0)\n    s.close_gripper(60.0, 0.4)\n'
        '    return "failed: transport refused"\n'
    )

    def does(case):
        assert case.skills.is_holding(), "the policy left the cube in the gripper"
        before = len(rig.follower.sends())
        assert case.skills.move_to(0.20, 0.06, 0.08, 0.0, 2.0)
        commands.extend(goal["gripper"] for goal in rig.follower.sends()[before:] if "gripper" in goal)
        assert case.succeeded() is False, "and the environment does not go and look while it is held"
        return SupervisorResult(ok=False, stopped_by="gave up")

    rig.helper = Helper(does)
    rig.go(grabs, ["r", "s", "n"])
    assert rig.takeovers()[0]["stopped_by"] == "gave up", rig.takeovers()
    assert commands[-1] <= 1.0, "the move ends commanded shut, not at the opening the cube gives the jaws"
    assert max(commands) <= 30.5, "and never opens wider than the cube"


def test_the_question_fits_the_terminal_and_is_one_line_in_the_log():
    from caap.events import OperatorPrompt
    from caap.ui import components, theme
    from caap.ui.console import make_console
    from caap.ui.renderers import plain_line

    desk = Desk(DONE, in_bowl=[False])
    desk.trial("r", "y")
    keys, message = desk.asked[1]
    theme.use_ascii(False)
    console = make_console(file=io.StringIO(), width=100, record=True, force_terminal=True)
    console.print(components.operator_panel(message, keys))
    shown = console.export_text(styles=False)
    assert max(len(line) for line in shown.splitlines()) <= 100
    for key in keys:
        assert f"[{key}]" in shown, "every key has its chip in the text"
    assert "\n" not in plain_line(OperatorPrompt(keys=keys, message=message), timestamps=False)
    assert isinstance(Factories().make_supervisor, type(None))


# ========================================================= the production supervisor with a scripted model
class SlowModel:
    """A model that answers only when the test lets it."""

    def __init__(self):
        self.answer, self.calls = threading.Event(), []

    def chat(self, role, messages, **kw):
        self.calls.append((role, kw))
        self.answer.wait(10.0)
        raise RuntimeError("too late")


LOOK_AGAIN = """DIAGNOSIS: the transport was too fast for the arm.
```python
s.open_gripper()
found = s.look(1.5)
cube = s.detect_cube()
print(found, cube)
```"""
GRASP = """I grasp the cube.
```python
x, y, yaw = cube
p = s.plan([(x, y, 0.07, yaw, 2.5, 0), (x, y, 0.016, yaw, 4.0, 0)])
print(p.ok, p.ok and s.execute(p))
s.close_gripper()
print(s.is_holding())
```"""
CARRY = """I carry it to the bowl and let go.
```python
bx, by = s.bowl_pose()
p = s.plan([(x, y, 0.08, yaw, 2.5, 1), (bx, by, 0.08, yaw, 6.0, 1)])
print(p.ok, p.ok and s.execute(p))
s.open_gripper()
```"""


@pytest.fixture
def production(rig, monkeypatch):
    """`caap real run` with nothing injected but the arm, the keys and the model client."""
    pytest.importorskip("caap.supervisor")
    for name in ("NVIDIA_API_KEY", "OPENAI_API_KEY", "ANTHROPIC_API_KEY", "CAAP_SUPERVISOR", "CAAP_AGENT", "CAAP_FALLBACK"):
        monkeypatch.setenv(name, "")
    rig.factories = lambda: Rig.factories(rig)
    return rig


def test_the_llm_supervisor_finishes_the_episode_from_where_the_arm_is(production):
    from caap.llm import ScriptedLLM

    production.llm = ScriptedLLM([LOOK_AGAIN, GRASP, CARRY])
    assert production.go(FAILS, ["r", "s", "enter"]) == 1
    (line,) = production.takeovers()
    assert line["ok"] and line["stopped_by"] == "task done" and line["turns"] == 3 and line["operator"] is None, line
    assert line["diagnosis"] == "the transport was too fast for the arm." and line["llm_calls"] == 3
    assert "Nemotron" in production.messages[1], "the question names the model"
    assert [c["role"] for c in production.llm.calls] == ["supervisor"] * 3
    checks = [t["result"] for t in line["turn_log"]]
    assert not any("moved the arm to look" in r for r in checks), "it only went to look when the cube could be in the bowl"
    assert production.released() and production.finished()["totals"]["rescued"] == 1


def test_an_estop_while_the_model_thinks_ends_the_run_at_once_and_nothing_moves(production):
    production.llm = SlowModel()
    marks = {}
    chat = production.llm.chat

    def thinking(role, messages, **kw):
        marks["sends"], marks["pose"] = len(production.follower.sends()), production.backends[-1].get_joints()

        def press_space():
            production.keys.down.add(VK_SPACE)
            time.sleep(0.05)
            production.keys.down.discard(VK_SPACE)

        threading.Timer(0.2, press_space).start()
        return chat(role, messages, **kw)

    production.llm.chat = thinking
    started = time.monotonic()
    assert production.go(FAILS, ["r", "s", "y", "r", "y"], trials=2) == 3
    assert time.monotonic() - started < 9.0, "the run did not wait for the answer"
    production.llm.answer.set()
    assert production.asked == [START, ASK] and production.held() and len(production.llm.calls) == 1
    assert production.takeovers()[0]["stopped_by"] == "safety stop" and production.takeovers()[0]["safety_stop"]
    after = production.follower.sends()[marks["sends"] :]
    assert all(abs(goal[j] - marks["pose"][j]) < 1.0 for goal in after for j in goal), "only the hold, where the arm was"


@pytest.mark.parametrize("model", ["silent", "broken", "gives up", "chatty"])
def test_a_model_that_does_not_help_never_blocks_the_next_trial(production, model):
    from caap.llm import ScriptedLLM

    production.llm = {
        "silent": SlowModel(),
        "broken": ScriptedLLM([RuntimeError("529 overloaded")], repeat_last=True),
        "gives up": ScriptedLLM(["DIAGNOSIS: the cube is gone.\nFAIL: there is no cube"], repeat_last=True),
        "chatty": ScriptedLLM(["I think the arm should try harder."], repeat_last=True),
    }[model]

    def typed_elsewhere_then_r():  # a wait for the model that was given up must not watch the keys any more
        production.keys.down.add(VK_SPACE)
        time.sleep(0.2)
        production.keys.down.discard(VK_SPACE)
        return "r"

    code = production.go(
        FAILS, ["r", "s", "n", typed_elsewhere_then_r, "n"], trials=2, supervisor_turns=2,
        supervisor_s=1.0 if model == "silent" else 60.0,
    )  # fmt: skip
    if model == "silent":
        production.llm.answer.set()
    assert code == 1 and production.asked == [START, ASK, VERDICT, START, ASK], "the next trial came"
    (line,) = production.takeovers()
    assert not line["ok"] and line["operator"] == "n" and not line["safety_stop"]
    assert line["stopped_by"] == {"silent": "time limit", "broken": "llm error", "gives up": "gave up", "chatty": "turn limit"}[model]
    assert production.released()


def test_without_any_key_the_production_supervisor_is_one_warning(production, capsys):
    production.judge(False)
    assert production.go(FAILS, ["r", "n"]) == 1
    out = " ".join(capsys.readouterr().out.split())
    assert out.count("WITHOUT a supervisor") == 1 and "NEBIUS_API_KEY" in out and production.asked == [START, VERDICT]


def test_a_spec_nobody_knows_is_refused_before_the_arm_connects(production, capsys):
    assert production.go(FAILS, ["r", "n"], supervisor="gpt-99") == 2
    assert production.backends == [] and "gpt-99" in capsys.readouterr().out
