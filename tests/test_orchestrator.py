"""The synthesis loop, end to end, with a scripted LLM, a fake sim and a fake arm."""

import re
from datetime import datetime, timedelta

import pytest

from caap import gate
from caap.events import EventBus, SpeedCandidate, StaticCheck
from caap.llm import ScriptedLLM
from caap.loop_types import SeedOutcome, SuiteSummary, TrialSummary
from caap.orchestrator import LoopDeps, LoopOptions, parse_deadline, run_loop
from caap.types import LLMResult, SafetyStop

POLICY = 'PARAMS = {"hover_z": 0.06}\n\ndef run(s):\n    s.mark("detect")\n    return "done"\n'
POLICY_V2 = POLICY.replace("0.06", "0.05")
BAD = "PARAMS = {}\n\ndef run(s):\n    while True:\n        pass\n"


def reply(code=POLICY, change="tweak", lesson="close slowly"):
    return f"CHANGES:\n- {change}\nLESSONS:\n- {lesson}\n```python\n{code}```\n"


class FakePrompts:
    JUDGE_SCHEMA = {}

    def first_request(self, task_text):
        return f"TASK {task_text}"

    def coder_system(self, **kw):
        return "SYSTEM " + kw["phase"]

    def sim_feedback(self, version, suite, budget, **kw):
        return f"SIM v{version} {suite.success}/{suite.total} iter {budget.iteration}/{budget.max_iters}"

    def real_feedback(self, version, trial, budget, **kw):
        return f"REAL v{version} ok={trial.success}"

    def speed_feedback(self, best_s, floor_s, sim_success, sim_total, real_success, real_total, vmax, budget):
        return f"SPEED best={best_s}"

    def static_feedback(self, errors, budget):
        return "STATIC " + " | ".join(errors)

    def rejection_feedback(self, reason, budget):
        return "REJECT " + reason

    def extract_policy(self, text):
        blocks = re.findall(r"```python\n(.*?)```", text, re.S)
        code = blocks[-1] if blocks else ""
        changes = re.findall(r"^- (.*)$", text.split("LESSONS:")[0], re.M) if "CHANGES:" in text else []
        lessons = re.findall(r"^- (.*)$", text.split("LESSONS:")[1].split("```")[0], re.M) if "LESSONS:" in text else []
        return code, changes, lessons


class FakeSim:
    """plan: (success, median_time_s) per call; the last entry repeats."""

    def __init__(self, plan):
        self.plan = plan
        self.calls = []

    def run_suite(self, policy_src, *, seeds, version):
        self.calls.append((version, policy_src))
        success, t = self.plan[min(len(self.calls) - 1, len(self.plan) - 1)]
        failed = success < seeds
        return SuiteSummary(
            version=version,
            success=success,
            total=seeds,
            median_time_s=t,
            refusals={"too_fast@3": 2} if failed else {},
            failures=[SeedOutcome(seed=1, ok=False, returned="failed: x")] if failed else [],
        )


class FakeReal:
    def __init__(self, outcomes):
        self.outcomes = list(outcomes)
        self.calls = []

    def run_trial(self, policy_src, *, version, index, budget):
        self.calls.append((version, index))
        ok = self.outcomes.pop(0) if self.outcomes else True
        return TrialSummary(version=version, index=index, budget=budget, success=ok, human="y" if ok else "n", duration_s=9.0)


@pytest.fixture
def env(tmp_path, monkeypatch):
    monkeypatch.setenv("CAAP_RUNS_DIR", str(tmp_path / "runs"))
    return tmp_path


def make(env, responses, sim_plan, *, real=None, llm=None, options=None, deps_extra=None):
    events = []
    llm = llm or ScriptedLLM(responses)
    deps = LoopDeps(
        llm=llm,
        sim=FakeSim(sim_plan),
        run_dir=env / "run",
        bus=EventBus([events.append], threaded=False),
        prompts=FakePrompts(),
        real=real,
        notes_path=env / "notes.md",
        sleep=lambda s: None,
        **(deps_extra or {}),
    )
    opt = LoopOptions(task_name="pick_place_bowl", task_text="put the cube in the bowl", **(options or {}))
    return opt, deps, events, llm


def kinds(events):
    return [e.kind for e in events]


def test_correctness_converges_and_feeds_the_failure_back(env):
    opt, deps, events, llm = make(
        env, [reply(POLICY), reply(POLICY_V2, "lower the hover")], [(6, 14.8), (9, 14.2)],
        options={"phases": ("correctness",)},
    )
    result = run_loop(opt, deps)
    assert result.ok and result.best_version == 2 and result.first_time_s == 14.2
    assert (env / "run" / "policy_v1.py").read_text() == POLICY
    assert (env / "run" / "policy_final.py").read_text() == POLICY_V2
    assert (env / "run" / "feedback_v1.json").exists() and (env / "run" / "run_summary.json").exists()
    # the second request carries the first exchange: assistant text, then the sim feedback
    second = llm.calls[1]["messages"]
    assert second[-2]["role"] == "assistant" and second[-1]["content"].startswith("SIM v1 6/10")
    assert gate.is_validated(POLICY_V2) and not gate.is_validated(POLICY)
    diff_event = [e for e in events if e.kind == "CodeProposed"][1]
    assert "-" in diff_event.diff and "0.05" in diff_event.diff
    assert kinds(events)[0] == "RunStarted" and kinds(events)[-1] == "RunFinished"
    assert "close slowly" in (env / "notes.md").read_text()


def test_static_repair_does_not_consume_a_version(env):
    opt, deps, events, llm = make(
        env, [reply(BAD), reply(POLICY)], [(10, 12.0)], options={"phases": ("correctness",)}
    )
    result = run_loop(opt, deps)
    assert result.ok and result.totals["iterations"] == 1
    checks = [e for e in events if isinstance(e, StaticCheck)]
    assert [c.ok for c in checks] == [False, True]
    assert "while" in checks[0].errors[0]
    assert llm.calls[1]["messages"][-1]["content"].startswith("STATIC")


def test_gives_up_when_nothing_passes(env):
    replies = [reply(POLICY, f"try {i}") for i in range(3)] + ["{}"] * 3  # then PARAMS-only fallback
    opt, deps, events, _ = make(
        env, replies, [(3, 20.0)], options={"phases": ("correctness",), "max_iters": 3}
    )
    result = run_loop(opt, deps)
    assert not result.ok and result.policy_path is None
    assert any(e.kind == "Notice" and "PARAMS-only" in e.message for e in events)
    assert kinds(events)[-1] == "RunFinished"


def test_real_revision_must_repass_sim_before_the_next_trial(env):
    real = FakeReal([False, True, True])
    opt, deps, events, _ = make(
        env, [reply(POLICY), reply(POLICY_V2, "fix the offset")], [(9, 14.0), (10, 13.0)],
        real=real, options={"phases": ("correctness", "real"), "polish_iters": 0},
    )
    result = run_loop(opt, deps)
    assert result.ok
    assert real.calls == [(1, 1), (2, 2), (2, 3)], "v1 fails, v2 passes sim then wins twice"
    assert len(deps.sim.calls) == 2, "the revision was re-tested in sim"
    trials = [e for e in events if e.kind == "RealTrial"]
    assert [t.success for t in trials] == [False, True, True]


def test_sim_only_never_touches_the_arm(env):
    real = FakeReal([True])
    opt, deps, _, _ = make(
        env, [reply()], [(10, 12.0)], real=real,
        options={"phases": ("correctness", "real"), "sim_only": True},
    )
    assert run_loop(opt, deps).ok and real.calls == []


def test_speed_accepts_faster_and_rejects_slower(env):
    opt, deps, events, _ = make(
        env,
        [reply(POLICY), reply(POLICY_V2, "faster"), reply(POLICY.replace("0.06", "0.07"), "slower")],
        [(10, 14.0), (10, 9.0), (10, 15.0)],
        options={"phases": ("correctness", "speed"), "speed_iters": 2},
    )
    result = run_loop(opt, deps)
    assert result.ok and result.best_version == 2 and result.best_time_s == 9.0
    verdicts = [(e.version, e.accepted) for e in events if isinstance(e, SpeedCandidate)]
    assert verdicts == [(2, True), (3, False)]


def test_speed_candidate_must_hold_the_sim_threshold(env):
    opt, deps, events, _ = make(
        env, [reply(POLICY), reply(POLICY_V2)], [(10, 14.0), (9, 7.0)],
        options={"phases": ("correctness", "speed"), "speed_iters": 1},
    )
    result = run_loop(opt, deps)
    assert result.best_version == 1, "9/10 is not enough for the speed gate"
    (candidate,) = [e for e in events if isinstance(e, SpeedCandidate)]
    assert not candidate.accepted and "below" in candidate.reason


def test_faster_version_is_reverted_if_it_fails_on_the_arm(env):
    real = FakeReal([True, True, False, False])
    opt, deps, events, _ = make(
        env,
        [reply(POLICY), reply(POLICY_V2, "faster"), reply(POLICY.replace("0.06", "0.04"), "faster still")],
        [(10, 14.0), (10, 9.0), (10, 8.0)],
        real=real,
        options={"phases": ("correctness", "real", "speed"), "speed_iters": 2},
    )
    result = run_loop(opt, deps)
    assert result.best_version == 1, "v3 failed twice on the arm: back to the version that worked"
    assert real.calls[-2:] == [(3, 1), (3, 2)]
    reverted = [e for e in events if isinstance(e, SpeedCandidate) and not e.accepted]
    assert reverted and "real arm" in reverted[-1].reason


def test_budget_stops_the_run(env):
    class Costly:
        spent = 0.0

        def chat(self, role, messages, images=(), purpose="code", json_schema=None, max_tokens=None):
            self.spent += 5.0
            return LLMResult(text=reply(), tokens_in=10, tokens_out=10, usd=5.0, latency_s=0.1, model_key="x")

        def totals(self):
            return {"usd": self.spent, "calls": 1, "tokens_in": 10, "tokens_out": 10}

    opt, deps, _, _ = make(
        env, [], [(3, 20.0)], llm=Costly(), options={"phases": ("correctness",), "budget_usd": 3.0}
    )
    result = run_loop(opt, deps)
    assert not result.ok and result.stopped_by == "budget"


def test_three_llm_failures_stop_the_run(env):
    opt, deps, _, _ = make(env, [RuntimeError("down")] * 3, [(10, 1.0)], options={"phases": ("correctness",)})
    result = run_loop(opt, deps)
    assert not result.ok and result.stopped_by == "llm"


def test_deadline_stops_immediately(env):
    deadline = datetime(2026, 12, 2, 14, 0)
    opt, deps, _, llm = make(
        env, [reply()], [(10, 1.0)],
        options={"phases": ("correctness",), "deadline": deadline},
        deps_extra={"now": lambda: deadline + timedelta(minutes=1)},
    )
    result = run_loop(opt, deps)
    assert result.stopped_by == "deadline" and llm.calls == []


def test_safety_stop_on_the_arm_ends_the_run(env):
    class Estop:
        def run_trial(self, *a, **k):
            raise SafetyStop("space pressed")

    opt, deps, _, _ = make(
        env, [reply()], [(10, 12.0)], real=Estop(), options={"phases": ("correctness", "real")}
    )
    result = run_loop(opt, deps)
    assert result.stopped_by == "estop" and result.best_version == 1


def test_params_only_mode_edits_only_params(env):
    opt, deps, events, _ = make(
        env, ['{"hover_z": 0.05}'], [(6, 14.0), (9, 13.0)],
        options={"phases": ("correctness",), "params_only": True, "seed_source": POLICY},
    )
    result = run_loop(opt, deps)
    assert result.ok and result.best_version == 2
    final = (env / "run" / "policy_final.py").read_text()
    assert "0.05" in final and 'return "done"' in final


def test_parse_deadline():
    now = datetime(2026, 12, 2, 9, 30)
    assert parse_deadline("14:00", now) == datetime(2026, 12, 2, 14, 0)
    assert parse_deadline(None, now) is None


# ------------------------------------------------------------------ polish: every seed, not just the gate
def test_correctness_polishes_to_every_seed_after_the_gate_is_passed(env):
    opt, deps, events, _ = make(
        env, [reply(POLICY), reply(POLICY_V2, "fix seed 6")], [(9, 14.8), (10, 14.2)],
        options={"phases": ("correctness",)},
    )
    result = run_loop(opt, deps)
    assert result.ok and result.best_version == 2, "9 of 10 passes the gate; 10 of 10 is what the arm gets"
    assert len(deps.sim.calls) == 2 and result.first_time_s == 14.8, "the report's 'before' is the first pass"
    assert (env / "run" / "policy_final.py").read_text() == POLICY_V2


def test_polish_zero_keeps_the_old_behaviour(env):
    opt, deps, _, _ = make(
        env, [reply(POLICY), reply(POLICY_V2)], [(9, 14.8), (10, 14.2)],
        options={"phases": ("correctness",), "polish_iters": 0},
    )
    result = run_loop(opt, deps)
    assert result.best_version == 1 and len(deps.sim.calls) == 1


def test_polish_that_gets_worse_keeps_the_version_that_passed_and_revises_that_one(env):
    v3 = POLICY.replace("0.06", "0.04")
    opt, deps, _, llm = make(
        env, [reply(POLICY), reply(POLICY_V2, "worse"), reply(v3, "still worse")],
        [(9, 14.0), (5, 13.0), (7, 12.0)],
        options={"phases": ("correctness",)},
    )
    result = run_loop(opt, deps)
    assert result.ok and result.best_version == 1 and len(deps.sim.calls) == 3
    third_request = llm.calls[2]["messages"]
    assert third_request[-1]["content"].startswith("SIM v1 9/10"), "revise the version that stands, with ITS failures"
    assert (env / "run" / "policy_final.py").read_text() == POLICY


def test_polish_stops_quietly_when_the_model_stops_answering_but_the_passing_version_stands(env):
    opt, deps, events, _ = make(
        env, [reply(POLICY)], [(9, 14.0)],  # one reply only: the polish call then fails three times in a row
        options={"phases": ("correctness",)},
    )
    result = run_loop(opt, deps)
    assert result.ok and result.best_version == 1, "stopped while polishing: v1 stands"
    assert any(e.kind == "Notice" and "stopped while polishing" in e.message for e in events)


def test_speed_accepts_a_candidate_as_reliable_as_a_9_of_10_base(env):
    opt, deps, events, _ = make(
        env, [reply(POLICY), reply(POLICY_V2, "faster")], [(9, 14.0), (9, 11.0)],
        options={"phases": ("correctness", "speed"), "speed_iters": 1, "polish_iters": 0},
    )
    result = run_loop(opt, deps)
    assert result.best_version == 2 and result.best_time_s == 11.0
    assert [e.accepted for e in events if isinstance(e, SpeedCandidate)] == [True]


def test_speed_rejects_a_candidate_less_reliable_than_the_base(env):
    opt, deps, events, _ = make(
        env, [reply(POLICY), reply(POLICY_V2, "faster but flaky")], [(9, 14.0), (8, 11.0)],
        options={"phases": ("correctness", "speed"), "speed_iters": 1, "polish_iters": 0},
    )
    result = run_loop(opt, deps)
    assert result.best_version == 1
    rejected = [e for e in events if isinstance(e, SpeedCandidate)]
    assert [e.accepted for e in rejected] == [False] and "below the 9 required" in rejected[0].reason
