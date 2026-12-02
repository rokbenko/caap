"""The one example policy inside the coder's system prompt shows the file format. It must be valid, and it
must NOT pass the simulation gate by itself: a prompt that already holds the answer would make every
passing run meaningless (on 2 Dec 2026 a well-meant fix did exactly that for half an hour)."""

import pytest

from caap.orchestrator import LoopOptions
from caap.prompts import coder_system, extract_policy
from caap.sandbox import check_ast


def example() -> str:
    text = coder_system(
        task_text="Pick up the cube and put it in the bowl.", phase="correctness", best_s=None, floor_s=None, notes_md=""
    )
    return extract_policy(text)[0]


def test_the_example_passes_the_static_check():
    assert check_ast(example(), mode="policy") == []


@pytest.mark.slow
def test_the_example_alone_does_not_pass_the_simulation_gate():
    from caap.sim_runner import SimSuiteRunner

    gate = LoopOptions(task_name="t", task_text="t", seeds=10).sim_pass
    summary = SimSuiteRunner(speed_scale=0.5).run_suite(example(), seeds=10, version=0)
    assert summary.success < gate, f"the prompt's example scores {summary.success}/10: the loop would prove nothing"
