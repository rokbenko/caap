"""The one example policy inside the coder's system prompt must itself work: models copy its shape,
its PARAMS and its grasp retry, so a broken example would hand every coder a broken first version."""

import pytest

from caap.prompts import coder_system, extract_policy
from caap.sandbox import check_ast


def example() -> str:
    text = coder_system(task_text="Pick up the cube and put it in the bowl.", phase="correctness", best_s=None, floor_s=None, notes_md="")
    return extract_policy(text)[0]


def test_the_example_passes_the_static_check_and_retries_a_missed_grasp():
    code = example()
    assert check_ast(code, mode="policy") == []
    assert "for attempt in range(2)" in code and "s.open_gripper()" in code


@pytest.mark.slow
def test_the_example_is_a_working_policy_in_simulation():
    from caap.sim_runner import SimSuiteRunner

    summary = SimSuiteRunner().run_suite(example(), seeds=10, version=0)
    assert summary.success >= 9, [(o.seed, o.error) for o in summary.failures][:3]
