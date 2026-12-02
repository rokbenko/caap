"""Takeovers in the real simulation and the real sandbox host. The model is scripted: no network.

Every policy here fails in its own way, and the supervisor continues the same episode from where the arm is.
The policy's own numbers, the exit code and the sim gate must never notice."""

import json

import pytest
from test_agent_loop import block, reply
from typer.testing import CliRunner

from caap import paths
from caap.cli import app
from caap.commands import sim_cmds
from caap.events import EventBus
from caap.gate import is_validated
from caap.llm import ScriptedLLM
from caap.records import EpisodeRecord, read_jsonl
from caap.sim_runner import InProcessHost, SimSuiteRunner, SupervisorPlan, rescue_line, rescue_summary, run_episode
from caap.supervisor import LLMSupervisor
from caap.supervisor_types import SupervisorResult
from caap.types import SafetyStop

pytestmark = pytest.mark.skipif(not (paths.assets_dir() / "so101").is_dir(), reason="assets/so101 is not merged")

GRASP = """
import math

PARAMS = {"hover_z": 0.07, "grasp_z": 0.016}


def grasp(s):
    s.mark("detect")
    if not s.look(1.2):
        return False
    x, y, yaw = s.detect_cube()
    s.mark("grasp")
    for z, t in ((PARAMS["hover_z"], 2.0), (PARAMS["grasp_z"], 1.4)):
        plan = s.plan([(x, y, z, yaw, t, 0)])
        if not plan.ok or not s.execute(plan):
            return False
    s.close_gripper(60.0)
    return s.is_holding()


"""
GIVES_UP_HOLDING = GRASP + 'def run(s):\n    return "failed: holding the cube, what now?" if grasp(s) else "failed: no grasp"\n'
CRASHES_HOLDING = GRASP + 'def run(s):\n    held = grasp(s)\n    s.mark("lift")\n    return "done" if 1 / (0 if held else 1) else ""\n'
GETS_STUCK_HOLDING = GRASP + (
    'def run(s):\n    grasp(s)\n    s.mark("lift")\n    x, y, _z, yaw = s.tcp()\n'
    '    for i in range(200):\n        s.move_to(x, y, 0.05 + 0.02 * (i % 2), yaw, 1.0)\n    return "done"\n'
)
DOES_NOTHING = 'PARAMS = {"x": 0.0}\n\n\ndef run(s):\n    s.mark("detect")\n    return "done"\n'

CARRY = (
    "x, y, z, yaw = s.tcp()\nbx, by = s.bowl_pose()\n"
    "for wp in [(x, y, 0.09, yaw, 1.6, 1), (bx, by, 0.09, yaw, 2.4, 1), (bx, by, 0.07, yaw, 1.0, 1)]:\n"
    "    p = s.plan([wp])\n    print(p)\n    s.execute(p)\n"
    "s.open_gripper()"
)
PICK = [
    "ok = s.look(1.2)\ncube = s.detect_cube()\nprint(ok, cube)",
    "x, y, yaw = cube\nfor z, t in ((0.07, 2.0), (0.016, 1.4)):\n    s.execute(s.plan([(x, y, z, yaw, t, 0)]))\nprint(s.close_gripper(60.0), s.is_holding())",
]


def scripted(*snippets, why="DIAGNOSIS: the policy stopped with the cube in the gripper.", latency=5.0):
    texts = [block(code, prose=why if i == 0 else "Next.") for i, code in enumerate(snippets)]
    llm = ScriptedLLM([reply(t, latency=latency) for t in texts])
    return LLMSupervisor(llm, name="Scripted", model_key="scripted"), llm


def run(policy, supervisor, seeds=(0,), **kw):
    events = []
    plan = SupervisorPlan(supervisor, **{k: kw.pop(k) for k in ("max_turns", "max_s") if k in kw}) if supervisor else None
    runner = SimSuiteRunner(bus=EventBus([events.append], threaded=False), speed_scale=0.5, supervisor=plan, **kw)
    return runner.run_suite(policy, seeds=list(seeds), version=1), events


@pytest.mark.parametrize(
    "policy, trigger, reason, kw",
    [
        (GIVES_UP_HOLDING, "failed", "failed: holding the cube", {}),
        (CRASHES_HOLDING, "error", "ZeroDivisionError", {}),
        (GETS_STUCK_HOLDING, "stuck", "ran out of time", {"timeout_s": 12.0}),
    ],
)
def test_the_supervisor_finishes_what_the_policy_left_in_the_gripper(policy, trigger, reason, kw):
    supervisor, llm = scripted(CARRY)
    summary, events = run(policy, supervisor, **kw)
    record = summary.records[0]
    taken = record.supervisor
    assert taken["ok"] and record.rescued, taken
    assert taken["trigger"] == trigger and reason in taken["reason"] and taken["turns"] == 1
    assert taken["stopped_by"] == "task done" and taken["diagnosis"].startswith("the policy stopped") and taken["name"] == "Scripted"
    assert taken["motion_s"] > 4 and taken["wall_s"] == pytest.approx(taken["llm_s"] + taken["motion_s"])
    first = llm.calls[0]["messages"][1]["content"]
    assert "s.is_holding() is True" in first, "the cube was still in the gripper: nothing was reset"
    assert "close_gripper: opening" in first and policy.strip() in first and "segment `" in first
    # the verdict on the policy does not move
    assert not record.success and summary.success == 0 and not summary.outcomes[0].ok and record.usd == 0 and record.llm_calls == 0
    assert [e.kind for e in events] == ["SimSeedDone", "SupervisorStarted", "AgentTurn", "SupervisorFinished"]
    assert events[0].ok is False and events[-1].ok is True
    assert EpisodeRecord.from_dict(json.loads(json.dumps(record.to_dict()))).rescued


def test_a_policy_that_only_says_done_is_rescued_from_the_start():
    supervisor, llm = scripted(*PICK, CARRY, why="DIAGNOSIS: the policy returned done without touching the cube.")
    summary, _ = run(DOES_NOTHING, supervisor)
    taken = summary.records[0].supervisor
    assert taken["ok"] and taken["trigger"] == "wrong_result" and taken["turns"] == 3 and summary.success == 0
    assert "look: cube at" in llm.calls[1]["messages"][1]["content"] and len(llm.calls[0]["images"]) in (0, 1)
    assert "the policy returned done but the cube is not in the bowl" in summary.records[0].error


def test_the_turn_limit_and_the_time_limit_in_simulated_time():
    supervisor, llm = scripted(*["s.look()"] * 9)
    taken = run(DOES_NOTHING, supervisor, max_turns=2)[0].records[0].supervisor
    assert not taken["ok"] and taken["stopped_by"] == "turn limit" and taken["turns"] == len(llm.calls) == 2
    supervisor, llm = scripted(*["for _ in range(30):\n    s.look()\n    s.go_home()"] * 9, latency=1.0)
    taken = run(DOES_NOTHING, supervisor, max_s=20.0)[0].records[0].supervisor
    assert not taken["ok"] and taken["stopped_by"] == "time limit" and 20.0 <= taken["wall_s"] < 25.0, "robot time counts, not compute time"
    assert "EpisodeTimeout" in taken["turn_log"][0]["result"]


def test_garbage_giving_up_and_a_released_cube_are_failed_rescues():
    llm = ScriptedLLM([reply("hello"), reply("FAIL: I cannot see the cube")])
    taken = run(DOES_NOTHING, LLMSupervisor(llm, name="Scripted"))[0].records[0].supervisor
    assert not taken["ok"] and taken["stopped_by"] == "gave up" and taken["turns"] == 2
    supervisor, _ = scripted("s.open_gripper()\ns.go_home()")  # drops the cube where it was and goes home
    summary, _ = run(GIVES_UP_HOLDING, supervisor, max_turns=1)
    record = summary.records[0]
    assert not record.supervisor["ok"] and not record.rescued and record.supervisor["stopped_by"] == "turn limit"


class Plugin:
    """Not an LLM: it drives the backend itself, like a VLA would."""

    name = "a joint-space plug-in"

    def __init__(self, outcome=None):
        self.outcome, self.seen = outcome, None

    def take_over(self, case):
        self.seen = case
        if isinstance(self.outcome, BaseException):
            raise self.outcome
        joints = case.backend.get_joints()
        for _ in range(5):
            case.backend.set_joints(joints)
        return self.outcome or SupervisorResult(ok=True, turns=1, stopped_by="task done")


def test_a_supervisor_that_is_not_a_language_model_and_one_that_lies():
    plugin = Plugin()
    taken = run(DOES_NOTHING, plugin)[0].records[0].supervisor
    assert plugin.seen.trigger == "wrong_result" and plugin.seen.skills.telemetry()["motion_s"] == 0
    assert not taken["ok"] and taken["stopped_by"] == "not done", "it claimed success, the simulator says no"


def test_after_a_safety_stop_nobody_takes_over_and_a_stop_during_a_takeover_is_final():
    taken = run(DOES_NOTHING, Plugin(SafetyStop("E-STOP pressed")))[0].records[0].supervisor
    assert taken["safety_stop"] and not taken["ok"] and taken["stopped_by"] == "safety stop"

    from caap.backend_sim import SimBackend, sim_poses
    from caap.skills import load_config

    cfg = load_config()
    backend = SimBackend(cfg, sim_poses(cfg))
    moved = backend.set_joints

    def stop_after_a_while(target):
        if backend.now() > 1.0:
            raise SafetyStop("E-STOP pressed")
        return moved(target)

    backend.set_joints = stop_after_a_while
    nobody = Plugin()
    try:
        result, record = run_episode(GIVES_UP_HOLDING, backend, 0, config=cfg, host=InProcessHost(), supervisor=SupervisorPlan(nobody))
    finally:
        backend.close()
    assert result.safety_stop and not record.success and record.supervisor is None and nobody.seen is None


def test_the_policys_own_numbers_are_identical_with_and_without_a_supervisor():
    def strip(summary):
        rows = [{k: v for k, v in r.to_dict().items() if k != "supervisor"} for r in summary.records]
        for row in rows:
            row["notes"].pop("host_wall_s")  # compute time
        return rows, summary.success, summary.total, summary.median_time_s, summary.refusals, summary.segment_medians, summary.outcomes

    alone, _ = run(GIVES_UP_HOLDING, None, seeds=(0, 1), host_factory=InProcessHost)
    supervisor, _ = scripted(CARRY, CARRY)
    helped, _ = run(GIVES_UP_HOLDING, supervisor, seeds=(0, 1), host_factory=InProcessHost)
    assert strip(alone) == strip(helped)
    assert [r.supervisor for r in alone.records] == [None, None] and all(r.rescued for r in helped.records)


def test_a_good_policy_never_meets_its_supervisor():
    seed_policy = (paths.policies_dir() / "seed_policy.py").read_text(encoding="utf-8")
    nobody = Plugin()
    summary, events = run(seed_policy, nobody, host_factory=InProcessHost)
    assert summary.success == 1 and nobody.seen is None and summary.records[0].supervisor is None
    assert [e.kind for e in events] == ["SimSeedDone"]
    assert rescue_line(summary.records) == "policy alone 1/1, the supervisor was not called"


def test_the_summary_line():
    def rec(ok, sup=None):
        return EpisodeRecord(mode="policy", backend="sim", success=ok, wall_s=6.0, supervisor=sup)

    one = {"ok": True, "turns": 4, "wall_s": 41.2, "usd": 0.0123, "llm_calls": 4}
    assert rescue_line([rec(True)] * 9 + [rec(False, one)]) == "policy alone 9/10, with supervisor 10/10 (rescued 1 of 1, 4 turns, 41 s, $0.012)"
    data = rescue_summary([rec(True), rec(False, one), rec(False, {**one, "ok": False}), rec(False)])
    assert (data["policy_success"], data["with_supervisor"], data["takeovers"], data["rescued"], data["episodes"]) == (1, 2, 2, 1, 4)
    assert data["turns"] == 8 and data["usd"] == pytest.approx(0.0246)


# ------------------------------------------------------------------------------------------------ the CLI
@pytest.fixture
def cli(tmp_path, monkeypatch):
    for name in ("NEBIUS_API_KEY", "NVIDIA_API_KEY", "ANTHROPIC_API_KEY", "OPENAI_API_KEY", "CAAP_SUPERVISOR", "CAAP_FALLBACK"):
        monkeypatch.setenv(name, "")
    monkeypatch.setenv("CAAP_RUNS_DIR", str(tmp_path / "runs"))
    path = tmp_path / "policy.py"
    path.write_text(GIVES_UP_HOLDING, encoding="utf-8")

    def invoke(*args, options=("--ui", "plain")):
        return CliRunner().invoke(app, [*options, "sim", "run", str(path), "--seeds", "1", "--speed-scale", "0.5", *args])

    invoke.runs = lambda: sorted((tmp_path / "runs").glob("*-sim"))
    return invoke


def test_cli_rescues_but_scores_and_gates_the_policy_alone(cli, monkeypatch):
    llm = scripted(CARRY)[1]
    built = []
    monkeypatch.setenv("NEBIUS_API_KEY", "not-a-real-key")
    monkeypatch.setattr(sim_cmds, "_make_llm", lambda cfg, run_dir, bus: built.append((cfg, run_dir)) or llm)
    result = cli("--supervisor", "auto", "--supervisor-turns", "5")
    assert result.exit_code == 1, "a rescued policy still failed\n" + result.output
    assert "success 0/1" in result.output and "policy alone 0/1, with supervisor 1/1 (rescued 1 of 1, 1 turn, " in result.output
    assert "supervisor takes over" in result.output.lower() or "SupervisorStarted" in result.output, "a takeover is shown live"
    assert "(the supervisor finished it in 1 turn)" in result.output
    assert not is_validated(GIVES_UP_HOLDING), "the sim gate is the policy alone"
    (run_dir,) = cli.runs()
    assert built[0][1] == run_dir and built[0][0].resolve_role("supervisor") == "nemotron_super_vl_nebius"
    (row,) = list(read_jsonl(run_dir / "episodes.jsonl"))
    assert row["success"] is False and row["supervisor"]["ok"] is True and row["supervisor"]["turn_log"][0]["snippet"].startswith("x, y, z, yaw")
    kinds = [e["type"] for e in read_jsonl(run_dir / "events.jsonl")]
    assert kinds == ["SimStarted", "SimSeedDone", "SupervisorStarted", "AgentTurn", "SupervisorFinished", "SimSummary", "Notice"]


def test_cli_with_a_plug_in_and_json_lines(cli, tmp_path, monkeypatch):
    monkeypatch.syspath_prepend(str(tmp_path))
    (tmp_path / "caap_test_vla.py").write_text(
        "from caap.supervisor_types import SupervisorResult\n\n\nclass Vla:\n    name = 'my VLA'\n\n    def __init__(self, cfg):\n        pass\n\n"
        "    def take_over(self, case):\n        return SupervisorResult(ok=True, turns=1, diagnosis='nothing to do')\n",
        encoding="utf-8",
    )
    result = cli("--supervisor", "caap_test_vla:Vla", options=("--json",))
    assert result.exit_code == 1, result.output
    events = [json.loads(line) for line in result.output.splitlines() if line.startswith("{")]
    assert [e["type"] for e in events if e["type"].startswith("Supervisor")] == ["SupervisorStarted", "SupervisorFinished"]
    assert events[-1]["type"] == "Notice" and events[-1]["message"].startswith("policy alone 0/1, with supervisor 0/1 (rescued 0 of 1")


@pytest.mark.parametrize("spec, text", [("auto", "NEBIUS_API_KEY is not set"), ("nemotron", "unknown supervisor"), ("no_such_module:x", "cannot load")])
def test_cli_refuses_a_supervisor_it_cannot_have(cli, spec, text):
    result = cli("--supervisor", spec)
    assert result.exit_code == 2 and text in " ".join(result.output.split()) and cli.runs() == [], "no run starts"


def test_cli_default_is_no_supervisor(cli, monkeypatch):
    monkeypatch.setenv("NEBIUS_API_KEY", "not-a-real-key")
    monkeypatch.setattr(sim_cmds, "_make_llm", lambda *a: pytest.fail("sim run measures the policy"))
    result = cli("--in-process")
    assert result.exit_code == 1 and "supervisor" not in result.output.lower()
    assert next(read_jsonl(cli.runs()[0] / "episodes.jsonl"))["supervisor"] is None
