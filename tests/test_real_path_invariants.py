"""Invariants of the real-arm path of the loop, with a scripted LLM, a fake sim and a scripted arm.

However the loop ends (e-stop, operator quit, deadline, Ctrl-C, a crash in a trial):
  * policy_final.py and run_summary.json are written and RunFinished is emitted exactly once;
  * the final policy is one that survived the arm whenever any version did;
  * an e-stop exits 3, whatever the simulator said about the policy."""

from datetime import datetime, timedelta

import pytest
from test_orchestrator import POLICY, POLICY_V2, FakePrompts, FakeSim, reply

import caap.prompts as real_prompts
from caap.events import EventBus
from caap.llm import ScriptedLLM
from caap.loop_types import BudgetInfo, OperatorQuit, RunResult, TrialSummary
from caap.orchestrator import LoopDeps, LoopOptions, run_loop
from caap.run_session import exit_code_for
from caap.types import SafetyStop

POLICY_V3 = POLICY.replace("0.06", "0.04")


class ScriptedArm:
    """outcomes: True / False for a trial's verdict, or an exception (instance) to raise instead."""

    def __init__(self, outcomes):
        self.outcomes = list(outcomes)
        self.calls = []

    def run_trial(self, policy_src, *, version, index, budget):
        self.calls.append((version, index))
        item = self.outcomes.pop(0) if self.outcomes else True
        if isinstance(item, BaseException):
            raise item
        return TrialSummary(
            version=version, index=index, budget=budget, success=item, human="y" if item else "n", duration_s=9.0
        )


@pytest.fixture
def env(tmp_path, monkeypatch):
    monkeypatch.setenv("CAAP_RUNS_DIR", str(tmp_path / "runs"))
    return tmp_path


def make(env, responses, sim, real, *, prompts=None, deps_extra=None, **options):
    events = []
    llm = ScriptedLLM(responses)
    deps = LoopDeps(
        llm=llm,
        sim=sim if not isinstance(sim, list) else FakeSim(sim),
        run_dir=env / "run",
        bus=EventBus([events.append], threaded=False),
        prompts=prompts or FakePrompts(),
        real=real,
        notes_path=env / "notes.md",
        sleep=lambda s: None,
        **(deps_extra or {}),
    )
    opt = LoopOptions(task_name="pick_place_bowl", task_text="put the cube in the bowl", **options)
    return opt, deps, events, llm


def finished(events):
    return [e for e in events if e.kind == "RunFinished"]


def final_policy(env):
    return (env / "run" / "policy_final.py").read_text(encoding="utf-8")


# ------------------------------------------------------------------------------------ exit codes
def test_an_estop_exits_3_even_though_the_policy_passed_sim(env):
    arm = ScriptedArm([SafetyStop("E-STOP pressed: holding the pose")])
    opt, deps, events, llm = make(env, [reply(POLICY)], [(10, 12.0)], arm, phases=("correctness", "real"))
    result = run_loop(opt, deps)
    assert result.stopped_by == "estop"
    assert exit_code_for(result) == 3, "a stop on the arm is never exit 0"
    assert len(llm.calls) == 1, "no LLM call after the stop"
    assert final_policy(env) == POLICY and len(finished(events)) == 1


def test_exit_codes_for_every_way_the_loop_stops():
    def code(ok, stopped_by):
        return exit_code_for(RunResult(ok=ok, run_dir="x", stopped_by=stopped_by))

    assert code(True, "") == 0 and code(True, "operator") == 0 and code(True, "deadline") == 0
    assert code(True, "estop") == 3 and code(False, "estop") == 3
    assert code(False, "llm") == 4 and code(False, "budget") == 1
    assert code(True, "error") == 1 and code(False, "error") == 1, "a crash in the loop is never exit 0"


# ----------------------------------------------------------------- the final policy survived the arm
def speed_setup(env, arm_outcomes, **kw):
    """v1 passes sim and wins twice on the arm; v2 is accepted as faster by the simulator."""
    arm = ScriptedArm(arm_outcomes)
    opt, deps, events, llm = make(
        env,
        [reply(POLICY), reply(POLICY_V2, "faster")],
        [(10, 14.0), (10, 9.0)],
        arm,
        phases=("correctness", "real", "speed"),
        speed_iters=1,
        **kw,
    )
    return arm, opt, deps, events


@pytest.mark.parametrize(
    "stop, reason",
    [(SafetyStop("space pressed"), "estop"), (OperatorQuit("q"), "operator")],
)
def test_a_stop_while_confirming_the_faster_version_keeps_the_one_the_arm_validated(env, stop, reason):
    arm, opt, deps, events = speed_setup(env, [True, True, stop])
    result = run_loop(opt, deps)
    assert arm.calls == [(1, 1), (1, 2), (2, 1)], "v2 was on the arm when the run stopped"
    assert result.stopped_by == reason
    assert result.best_version == 1, "v2 never survived the arm: the final policy is v1, which did"
    assert final_policy(env) == POLICY and len(finished(events)) == 1


def test_a_deadline_before_the_confirmation_keeps_the_arm_validated_version(env):
    deadline = datetime(2026, 12, 2, 14, 0)
    now = {"t": deadline - timedelta(minutes=30)}

    class SlowSim(FakeSim):
        def run_suite(self, policy_src, *, seeds, version):
            if version == 2:  # the speed candidate's simulation runs past the deadline
                now["t"] = deadline + timedelta(minutes=1)
            return super().run_suite(policy_src, seeds=seeds, version=version)

    arm = ScriptedArm([True, True])
    opt, deps, events, _ = make(
        env,
        [reply(POLICY), reply(POLICY_V2, "faster")],
        SlowSim([(10, 14.0), (10, 9.0)]),
        arm,
        phases=("correctness", "real", "speed"),
        speed_iters=1,
        deadline=deadline,
        deps_extra={"now": lambda: now["t"]},
    )
    result = run_loop(opt, deps)
    assert result.stopped_by == "deadline" and arm.calls == [(1, 1), (1, 2)]
    assert result.best_version == 1 and final_policy(env) == POLICY


def test_without_a_speed_phase_the_final_policy_is_the_last_one_that_survived_the_arm(env):
    # v1 succeeds, then fails; v2 re-passes sim and fails the last trial: v1 is the one that worked
    arm = ScriptedArm([True, False, False])
    opt, deps, events, _ = make(
        env,
        [reply(POLICY), reply(POLICY_V2, "fix the offset")],
        [(9, 14.0), (10, 13.0)],
        arm,
        phases=("correctness", "real"),
        real_trials=3,
        polish_iters=0,
    )
    result = run_loop(opt, deps)
    assert arm.calls == [(1, 1), (1, 2), (2, 3)]
    assert result.best_version == 1 and final_policy(env) == POLICY


def test_a_version_that_never_reached_the_arm_stays_final_when_nothing_survived_it(env):
    # nothing worked on the arm at all: the sim-passing best is still what the run hands over
    arm = ScriptedArm([False, False])
    opt, deps, _, _ = make(
        env,
        [reply(POLICY), reply(POLICY_V2, "fix")],
        [(9, 14.0), (10, 13.0)],
        arm,
        phases=("correctness", "real"),
        real_trials=2,
        polish_iters=0,
    )
    result = run_loop(opt, deps)
    assert result.best_version == 2 and final_policy(env) == POLICY_V2


# --------------------------------------------------------------- always finished, exactly once
def test_ctrl_c_at_the_operator_prompt_still_writes_the_final_policy(env):
    arm = ScriptedArm([True, KeyboardInterrupt()])
    opt, deps, events, _ = make(env, [reply(POLICY)], [(10, 12.0)], arm, phases=("correctness", "real"))
    with pytest.raises(KeyboardInterrupt):  # the session maps it to exit 130 and rests the arm
        run_loop(opt, deps)
    assert final_policy(env) == POLICY
    assert (env / "run" / "run_summary.json").exists()
    assert len(finished(events)) == 1


def test_a_crash_inside_a_trial_still_finishes_the_run(env):
    arm = ScriptedArm([True, RuntimeError("the serial port vanished")])
    opt, deps, events, llm = make(env, [reply(POLICY)], [(10, 12.0)], arm, phases=("correctness", "real"))
    result = run_loop(opt, deps)
    assert result.stopped_by == "error" and exit_code_for(result) == 1
    assert final_policy(env) == POLICY and (env / "run" / "run_summary.json").exists()
    assert len(finished(events)) == 1
    assert any(e.kind == "Notice" and "serial port vanished" in e.message for e in events)
    assert len(llm.calls) == 1


def test_operator_quit_is_a_clean_stop_with_the_best_policy_written(env):
    arm = ScriptedArm([False, OperatorQuit("the operator ended the run")])
    opt, deps, events, _ = make(
        env,
        [reply(POLICY), reply(POLICY_V2, "fix")],
        [(9, 14.0), (10, 13.0)],
        arm,
        phases=("correctness", "real", "speed"),
        polish_iters=0,
    )
    result = run_loop(opt, deps)
    assert result.stopped_by == "operator" and exit_code_for(result) == 0
    assert result.best_version == 2 and final_policy(env) == POLICY_V2
    assert len(finished(events)) == 1 and not any(e.kind == "SpeedCandidate" for e in events)


def test_a_revision_never_reaches_the_arm_before_it_repasses_sim(env):
    # after the failed trial the first two revisions fail sim: only v4, which passes, gets a trial
    arm = ScriptedArm([False, True, True])
    opt, deps, _, _ = make(
        env,
        [reply(POLICY), reply(POLICY_V2, "a"), reply(POLICY_V3, "b"), reply(POLICY.replace("0.06", "0.03"), "c")],
        [(9, 14.0), (5, 13.0), (8, 13.0), (9, 13.0)],
        arm,
        phases=("correctness", "real"),
        polish_iters=0,
    )
    result = run_loop(opt, deps)
    assert [v for v, _ in arm.calls] == [1, 4, 4], "v2 and v3 failed sim and never touched the arm"
    assert result.best_version == 4


# --------------------------------------------------------------------- feedback on an empty trial
def test_real_feedback_is_safe_for_a_trial_that_produced_no_data():
    empty = TrialSummary(version=3, index=2, budget=5, success=False)
    text = real_prompts.real_feedback(3, empty, BudgetInfo(iteration=2, max_iters=8))
    assert "trial 2/5" in text and "result=failure" in text and "n/a" in text
    aborted = TrialSummary(
        version=3, index=2, budget=5, success=False, error="timed out after 40.0 s", traceback_tail="",
        segments={"detect": 0.0}, vl_reason="no images to judge", gripper_at_grasp=0.0,
    )  # fmt: skip
    text = real_prompts.real_feedback(3, aborted, None, sim=None, best_s=None, floor_s=None)
    assert "timed out" in text and "gripper@grasp=0.0" in text and "no images to judge" in text
    assert "[SPEED PHASE]" in real_prompts.speed_feedback(0.0, None, 0, 10, 0, 0, None, None)


def test_the_loop_survives_a_failed_trial_without_any_data_with_the_real_prompts(env):
    class EmptyTrials:
        calls = 0

        def run_trial(self, policy_src, *, version, index, budget):
            self.calls += 1
            ok = self.calls > 1
            return TrialSummary(version=version, index=index, budget=budget, success=ok)

    opt, deps, events, llm = make(
        env,
        [reply(POLICY), reply(POLICY_V2, "fix")],
        [(9, 14.0), (10, 13.0)],
        EmptyTrials(),
        prompts=real_prompts,
        phases=("correctness", "real"),
        polish_iters=0,
    )
    result = run_loop(opt, deps)
    assert result.ok and result.stopped_by == "" and result.best_version == 2
    assert "[REAL FEEDBACK v1]" in llm.calls[1]["messages"][-1]["content"]


# ------------------------------------------------------------------------------ rates and units
def test_the_floor_and_the_speed_cap_told_to_the_model_are_the_ones_the_run_enforces(env):
    class Sim(FakeSim):
        last_floor_s = 4.0  # measured at vmax (speed scale 1.0)

    seen = {}

    class Prompts(FakePrompts):
        def coder_system(self, **kw):
            seen["floor"] = kw["floor_s"]
            return super().coder_system(**kw)

        def speed_feedback(self, best_s, floor_s, sim_success, sim_total, real_success, real_total, vmax, budget):
            seen["speed"] = (floor_s, vmax)
            return "SPEED"

    opt, deps, _, _ = make(
        env,
        [reply(POLICY), reply(POLICY_V2, "faster")],
        Sim([(10, 14.0), (10, 9.0)]),
        None,
        prompts=Prompts(),
        phases=("correctness", "speed"),
        speed_iters=1,
        speed_scale=0.5,
        vmax_deg_s=120.0,
    )
    run_loop(opt, deps)
    assert seen["speed"] == (8.0, 60.0), "at speed scale 0.5 plan() allows 60 deg/s: the floor is 8 s"
    assert seen["floor"] == 8.0


def test_the_speed_phase_starts_from_a_version_that_worked_on_the_arm(env):
    # v1 works once, then fails; its revision v2 re-passes sim and fails the last trial. Speeding up
    # v2 would tune (and then run on the arm, faster) a version the arm has only ever failed.
    arm = ScriptedArm([True, False, False, True])
    opt, deps, events, llm = make(
        env,
        [reply(POLICY), reply(POLICY_V2, "fix the offset"), reply(POLICY_V3, "faster")],
        [(10, 14.0), (10, 13.0), (10, 9.0)],
        arm,
        phases=("correctness", "real", "speed"),
        real_trials=3,
        speed_iters=1,
    )
    result = run_loop(opt, deps)
    speed_request = llm.calls[2]["messages"]
    assert '"hover_z": 0.06' in speed_request[-2]["content"], "the model is asked to speed up v1, not v2"
    assert speed_request[-1]["content"].startswith("SPEED best=14.0")
    assert arm.calls == [(1, 1), (1, 2), (2, 3), (3, 1)], "the faster v3 is then confirmed on the arm"
    assert result.best_version == 3 and final_policy(env) == POLICY_V3
