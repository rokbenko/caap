"""`caap run` as a whole session, with a scripted LLM and a fake sim (no key, no robot, no network)."""

import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from caap import gate
from caap.commands.common import GlobalOptions
from caap.llm import ScriptedLLM
from caap.run_session import Factories, RunArgs, execute_run, exit_code_for, parse_phases, task_facts
from caap.loop_types import RunResult
from test_orchestrator import POLICY, POLICY_V2, FakeSim, reply


@pytest.fixture
def env(tmp_path, monkeypatch):
    monkeypatch.setenv("CAAP_RUNS_DIR", str(tmp_path / "runs"))
    return tmp_path


def opts(**kw):
    return GlobalOptions(ui="plain", no_color=True, **kw)


def factories(env, llm, sim):
    return Factories(
        make_llm=lambda cfg, run_dir, bus: llm,
        make_sim=lambda cfg, run_dir, bus, speed: sim,
        notes_path=env / "notes.md",
    )


def test_a_sim_only_run_end_to_end(env, capsys):
    llm = ScriptedLLM([reply(POLICY), reply(POLICY_V2, "lower the hover")])
    sim = FakeSim([(6, 14.8), (9, 14.2)])
    code = execute_run(
        opts(),
        RunArgs(task="pick_place_bowl", phases="correctness", sim_only=True, speed_scale=0.5),
        factories(env, llm, sim),
    )
    assert code == 0
    (run_dir,) = list((env / "runs").glob("*pick_place_bowl"))
    assert (run_dir / "policy_final.py").read_text() == POLICY_V2
    events = [json.loads(line)["type"] for line in (run_dir / "events.jsonl").read_text().splitlines()]
    assert events[0] == "RunStarted" and events[-1] == "RunFinished" and "SimSummary" in events
    summary = json.loads((run_dir / "run_summary.json").read_text())
    assert summary["result"]["best_version"] == 2
    out = capsys.readouterr().out
    assert "v2" in out, "the plain renderer printed the run"
    assert gate.is_validated(POLICY_V2)


def test_an_unknown_task_is_a_usage_error(env, capsys):
    code = execute_run(opts(), RunArgs(task="no_such_task", sim_only=True), factories(env, ScriptedLLM([]), FakeSim([(10, 1.0)])))
    assert code == 2


def test_a_bad_phase_is_a_usage_error(env):
    assert execute_run(opts(), RunArgs(phases="correctness,dance", sim_only=True), Factories()) == 2


def test_missing_taught_poses_refuse_a_real_run(env, capsys):
    # config/poses.yaml has null poses in the repo: a real run must refuse, never use sim defaults
    code = execute_run(
        opts(), RunArgs(phases="correctness,real", yes=True), factories(env, ScriptedLLM([]), FakeSim([(10, 1.0)]))
    )
    assert code == 2
    assert "not taught" in capsys.readouterr().out


def test_params_only_uses_the_seed_policy(env):
    llm = ScriptedLLM(['{"hover_z": 0.05}'], repeat_last=True)
    sim = FakeSim([(6, 14.0), (10, 12.0)])
    code = execute_run(
        opts(), RunArgs(phases="correctness", sim_only=True, params_only=True), factories(env, llm, sim)
    )
    assert code == 0 or code == 1  # the seed policy text is the real one; only the flow is checked
    assert sim.calls and "def run(s)" in sim.calls[0][1]


def test_the_sim_never_gets_the_poses_taught_on_the_real_arm(tmp_path):
    """poses.yaml belongs to the real camera mount; the simulator keeps its own HOME/LOOK/CHECK, or its
    camera would miss the cube the moment the arm is taught."""
    import shutil

    from robot_fakes import START

    from caap import paths
    from caap.backend_real import save_pose
    from caap.config import load_config
    from caap.events import EventBus
    from caap.run_session import _default_make_sim

    cdir = tmp_path / "config"
    shutil.copytree(paths.config_dir(), cdir)
    for name in ("home", "look", "bowl", "check"):
        save_pose(name, dict(START, shoulder_pan=17.0), cdir)
    runner = _default_make_sim(load_config(cdir), tmp_path / "run", EventBus([], threaded=False), 0.5)
    assert runner.poses == {}
    assert runner.speed_scale == 0.5


def test_exit_codes():
    assert exit_code_for(RunResult(ok=True, run_dir="x")) == 0
    assert exit_code_for(RunResult(ok=False, run_dir="x", stopped_by="estop")) == 3
    assert exit_code_for(RunResult(ok=False, run_dir="x", stopped_by="llm")) == 4
    assert exit_code_for(RunResult(ok=False, run_dir="x", stopped_by="budget")) == 1


def test_parse_phases():
    assert parse_phases("correctness, speed") == ("correctness", "speed")
    with pytest.raises(ValueError):
        parse_phases("")


def test_task_facts_mention_the_measured_scene():
    task = SimpleNamespace(
        objects={"cube": {"size_m": 0.03}, "bowl": {"inner_xy_m": [0.12, 0.12], "wall_h_m": 0.04}},
        scene={"spawn_region": [0.15, 0.25, 0.02, 0.10]},
    )
    text = task_facts(task)
    assert "3.0 cm" in text and "12 x 12 cm" in text and "0.15..0.25" in text
