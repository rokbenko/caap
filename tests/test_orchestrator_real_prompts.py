"""The loop driven with the REAL prompts module (caap.prompts), so a signature drift between the
orchestrator and the prompt renderers fails here and not on the arm."""

import pytest

import caap.prompts as real_prompts
from caap.events import EventBus
from caap.llm import ScriptedLLM
from caap.orchestrator import LoopDeps, LoopOptions, run_loop
from test_orchestrator import POLICY, POLICY_V2, FakeReal, FakeSim, reply  # same directory


@pytest.fixture
def env(tmp_path, monkeypatch):
    monkeypatch.setenv("CAAP_RUNS_DIR", str(tmp_path / "runs"))
    return tmp_path


def test_full_loop_with_the_real_prompts(env):
    events = []
    llm = ScriptedLLM(
        [reply(POLICY), reply(POLICY_V2, "lower the hover"), reply(POLICY_V2.replace("0.05", "0.04"), "faster")]
    )
    deps = LoopDeps(
        llm=llm,
        sim=FakeSim([(6, 14.8), (10, 13.0), (10, 9.0)]),
        run_dir=env / "run",
        bus=EventBus([events.append], threaded=False),
        prompts=real_prompts,
        real=FakeReal([True, True]),
        notes_path=env / "notes.md",
        sleep=lambda s: None,
    )
    opt = LoopOptions(task_name="pick_place_bowl", task_text="Pick up the cube and put it in the bowl.", speed_iters=1)
    result = run_loop(opt, deps)
    assert result.ok and result.best_version == 3
    # what the model saw: a system prompt with the API and rules, the task, then real feedback text
    first = llm.calls[0]["messages"]
    assert first[0]["role"] == "system" and "s.look" in first[0]["content"]
    second = llm.calls[1]["messages"]
    assert "6/10" in second[-1]["content"], "the sim result is in the feedback"
    assert result.totals["iterations"] == 3
