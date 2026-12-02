"""The scripted seed policy and the sim runner around it (sandbox host, SimRunner seam, CLI)."""

from __future__ import annotations

import inspect
import json

import pytest
from typer.testing import CliRunner

from caap.cli import app
from caap.events import EventBus, SimSeedDone
from caap.loop_types import SuiteSummary
from caap.paths import policies_dir
from caap.sandbox import check_ast
from caap.sim_runner import InProcessHost, SimSuiteRunner, png_bytes

SEED = (policies_dir() / "seed_policy.py").read_text(encoding="utf-8")


def test_seed_policy_passes_the_static_check_and_params_are_tunable():
    assert check_ast(SEED, "policy") == []
    namespace: dict = {}
    exec(compile(SEED, "seed_policy.py", "exec"), namespace)
    params = namespace["PARAMS"]
    for key in ("hover_z", "grasp_z", "x_off", "y_off", "lift_z", "release_z", "grip_force"):
        assert isinstance(params[key], (int, float)), key


def test_png_writer_produces_a_valid_png():
    import numpy as np

    data = png_bytes(np.zeros((4, 6, 3), dtype=np.uint8))
    assert data.startswith(b"\x89PNG\r\n\x1a\n") and data.endswith(b"IEND\xaeB`\x82")


def test_runner_implements_the_simrunner_protocol_and_fills_the_summary():
    events: list = []
    bus = EventBus([events.append], threaded=False)
    runner = SimSuiteRunner(bus=bus, host_factory=InProcessHost)
    sig = inspect.signature(runner.run_suite)  # the SimRunner protocol is not runtime-checkable
    assert list(sig.parameters) == ["policy_src", "seeds", "version"]
    assert sig.parameters["seeds"].kind is inspect.Parameter.KEYWORD_ONLY
    summary = runner.run_suite(SEED, seeds=3, version=2)
    assert isinstance(summary, SuiteSummary) and summary.total == 3 and summary.success == 3
    assert summary.version == 2 and summary.median_time_s and 8 < summary.median_time_s < 25
    assert [o.seed for o in summary.outcomes] == [0, 1, 2] and all(o.ok for o in summary.outcomes)
    first = summary.outcomes[0]
    assert first.returned == "done" and first.cube_xy and first.gripper_at_grasp is not None
    assert set(first.segments) >= {
        "detect",
        "approach",
        "grasp",
        "lift",
        "transport",
        "release",
        "home",
    }
    assert set(summary.segment_medians) >= {"grasp", "transport"} and summary.failures == []
    rec = summary.records[0]
    assert (rec.mode, rec.backend, rec.version, rec.placement) == ("policy", "sim", "v2", "seed0")
    assert rec.success and rec.wall_s > 8 and 0 < rec.motion_s <= rec.wall_s + 0.5
    assert runner.last_floor_s and 2 < runner.last_floor_s < summary.median_time_s
    # only SimSeedDone is published here: the orchestrator owns SimStarted and SimSummary
    assert [type(e) for e in events] == [SimSeedDone] * 3 and all(e.ok for e in events)


FAILING = """
PARAMS = {"x": 0.0}


def run(s):
    s.mark("detect")
    if not s.look(1.0):
        return "failed: no cube"
    s.mark("approach")
    plan = s.plan([(0.2, 0.05, 0.07, 0.0, 0.2, 0)])
    s.log(f"plan {plan}")
    return "done"
"""


def test_failures_carry_the_diagnostics_the_loop_needs():
    summary = SimSuiteRunner(host_factory=InProcessHost).run_suite(FAILING, seeds=2, version=1)
    assert summary.success == 0 and summary.median_time_s is None
    assert summary.refusals == {"too_fast@0": 2}
    out = summary.outcomes[0]
    assert not out.ok and out.failing_segment == "approach" and out.refusals == ["too_fast@0"]
    assert "returned done but the cube is not in the bowl" in (out.error or "")
    assert len(summary.failures) == 2 and summary.records[0].success is False
    assert summary.keyframe_png is None or summary.keyframe_png.startswith(b"\x89PNG")


@pytest.mark.slow
def test_seed_policy_scores_at_least_8_of_10_through_the_sandbox_host():
    runner = SimSuiteRunner()  # the real sandbox: one child process per seed
    summary = runner.run_suite(SEED, seeds=10, version=1)
    assert summary.success >= 8, [(o.seed, o.error) for o in summary.failures]
    assert summary.median_time_s < 20 and runner.last_floor_s < summary.median_time_s


def invoke(tmp_path, monkeypatch, *args):
    monkeypatch.setenv("CAAP_RUNS_DIR", str(tmp_path / "runs"))
    return CliRunner().invoke(app, ["--ui", "plain", "sim", "run", *args])


def test_cli_exits_zero_and_records_the_sim_gate(tmp_path, monkeypatch):
    path = tmp_path / "seed.py"
    path.write_text(SEED, encoding="utf-8")
    result = invoke(tmp_path, monkeypatch, str(path), "--seeds", "2", "--in-process")
    assert result.exit_code == 0, result.output
    assert "success 2/2" in result.output
    from caap.gate import is_validated

    assert is_validated(SEED)  # CAAP_RUNS_DIR is still set by the monkeypatch
    run_dirs = list((tmp_path / "runs").glob("*-sim"))
    assert len(run_dirs) == 1
    lines = (run_dirs[0] / "episodes.jsonl").read_text(encoding="utf-8").strip().splitlines()
    assert len(lines) == 2 and json.loads(lines[0])["success"] is True
    kinds = [
        json.loads(x)["type"]
        for x in (run_dirs[0] / "events.jsonl").read_text("utf-8").splitlines()
    ]
    assert kinds == ["SimStarted", "SimSeedDone", "SimSeedDone", "SimSummary"]


def test_cli_exits_one_when_the_policy_fails_and_two_for_a_missing_file(tmp_path, monkeypatch):
    path = tmp_path / "bad.py"
    path.write_text(FAILING, encoding="utf-8")
    failed = invoke(tmp_path, monkeypatch, str(path), "--seeds", "2", "--in-process", "--render")
    assert failed.exit_code == 1 and "success 0/2" in failed.output
    from caap.gate import is_validated

    assert not is_validated(FAILING)
    missing = invoke(tmp_path, monkeypatch, str(tmp_path / "nope.py"))
    assert missing.exit_code == 2
    static = tmp_path / "loop.py"
    static.write_text(
        "PARAMS = {}\n\ndef run(s):\n    while True:\n        pass\n", encoding="utf-8"
    )
    assert invoke(tmp_path, monkeypatch, str(static)).exit_code == 1


def test_record_episode_returns_frames_at_the_requested_rate():
    from caap.sim_runner import record_episode

    result, record, frames = record_episode(SEED, 1, fps=5.0, host=InProcessHost())
    assert record.success and result.returned == "done"
    if frames:  # no GL context means no frames, never an error
        expected = record.wall_s * 5.0
        assert 0.8 * expected <= len(frames) <= 1.2 * expected + 2
        assert frames[0].shape == (480, 640, 3)
