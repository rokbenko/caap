import json

import pytest

from caap import prompts
from caap.loop_types import BudgetInfo, SeedOutcome, SuiteSummary, TrialSummary
from caap.prompts import (
    AGENT_SYSTEM,
    JUDGE_SCHEMA,
    agent_system,
    agent_turn_text,
    coder_system,
    extract_policy,
    extract_snippet,
    first_request,
    judge_prompt,
    params_only_prompt,
    params_schema,
    real_feedback,
    rejection_feedback,
    sim_feedback,
    speed_feedback,
    static_feedback,
)
from caap.sandbox import MAX_SOURCE_CHARS, check_ast
from caap.skills import SKILL_NAMES

TASK = "Pick up the cube and put it in the bowl."
GOOD_POLICY = 'PARAMS = {"a": 1.0}\n\n\ndef run(s):\n    s.mark("detect")\n    return "done"\n'


def system(**kw) -> str:
    args = dict(task_text=TASK, phase="correctness", best_s=None, floor_s=None, notes_md="")
    args.update(kw)
    return coder_system(**args)


# ------------------------------------------------------------------------------------ coder system
def test_system_prompt_states_the_rules_the_sandbox_enforces():
    text = system()
    for must in (
        TASK,
        "ONE fenced code block",
        "PARAMS",
        "def run(s)",
        '"done" or "failed: <reason>"',
        "only `import math`",
        "NO `while` loops",
        "for _ in range(n)",
        "NO `.format()`",
        "f-strings",
        "underscore",
        "eval, exec",
        "exactly one argument",
        "s.look() before s.detect_cube()",
        "s.refine_cube()",
        "at most TWICE",
        "s.recover() once",
        "s.mark(segment)",
        "CHANGES:",
        "LESSONS:",
        f"{MAX_SOURCE_CHARS} characters",
        "Units: metres, degrees, seconds",
    ):
        assert must in text, must
    for segment in ("detect", "approach", "grasp", "lift", "transport", "release", "home"):
        assert segment in text
    for name in SKILL_NAMES:
        assert f"s.{name}(" in text, f"skill docs are missing {name}"


def test_system_prompt_lists_only_builtins_the_sandbox_provides():
    from caap.sandbox import SAFE_BUILTIN_NAMES

    text = system()
    line = next(ln for ln in text.splitlines() if "available builtins:" in ln)
    for name in SAFE_BUILTIN_NAMES:
        if name[0].islower():
            assert name in line
    for missing in ("map", "filter", "next", "iter", "repr", "format", "getattr", "type"):
        assert f" {missing}," not in line, f"{missing} is not available in the sandbox"


def test_the_example_in_the_prompt_is_a_valid_policy():
    code, changes, lessons = extract_policy(system())
    assert code.startswith("import math") and "def run(s)" in code
    assert check_ast(code, mode="policy") == []
    assert (changes, lessons) == ([], []) or all(isinstance(x, str) for x in changes + lessons)


def test_speed_sentence_uses_best_and_floor_and_never_mentions_a_human():
    both = system(best_s=12.34, floor_s=5.0)
    assert "previous best is 12.3 s" in both and "about 5.0 s" in both
    assert "no timing yet" in system()
    assert "previous best is 9.0 s per episode." in system(best_s=9.0)
    assert "physical floor" in system(floor_s=4.2)
    for text in (both, system(phase="speed"), system(phase="real")):
        assert "teleop" not in text.lower() and "human" not in text.lower()


def test_phases_and_notes():
    assert "PHASE correctness" in system(phase="correctness")
    assert "PHASE real adaptation" in system(phase="real")
    assert "PHASE speed" in system(phase="speed")
    assert "PHASE exotic." in system(phase="exotic")
    notes = "- approach from above\n- close slowly"
    assert notes in system(notes_md=notes)
    assert "(none yet)" in system(notes_md="  ")
    assert "cube is 3 cm" in system(task_facts="The cube is 3 cm wide.")


# ---------------------------------------------------------------------------------------- feedback
def traceback(n: int) -> str:
    return "\n".join(f"line {i}, in run: step_{i}()" for i in range(1, n + 1)) + "\nZeroDivisionError: division by zero"


def suite() -> SuiteSummary:
    fails = [
        SeedOutcome(
            seed=4, ok=False, returned="failed: no cube", error="static", traceback_tail=traceback(30),
            refusals=["too_fast@3"], cube_xy=(0.21, 0.05), gripper_at_grasp=3.1, failing_segment="grasp",
        ),
        SeedOutcome(seed=7, ok=False, returned="done", error=None),
    ]  # fmt: skip
    outcomes = [SeedOutcome(seed=i, ok=True, time_s=14.0, returned="done") for i in range(8)] + fails
    return SuiteSummary(
        version=3, success=8, total=10, median_time_s=14.82, refusals={"too_fast@3": 2, "unreachable@5": 1},
        segment_medians={"detect": 1.2, "approach": 2.1, "grasp": 4.4}, failures=fails, outcomes=outcomes,
        keyframe_png=b"png",
    )  # fmt: skip


def test_sim_feedback_renders_the_structured_summary():
    text = sim_feedback(
        3, suite(), BudgetInfo(iteration=3, max_iters=8, real_trials_left=5, minutes_left=214.2, usd_spent=0.314, usd_budget=10),
        best_s=12.1, floor_s=5.0,
    )  # fmt: skip
    assert text.startswith("[SIM FEEDBACK v3] success=8/10 median_time=14.82s best_so_far=12.10s floor=5.00s")
    assert "refusals (reason@step): too_fast@3 x2, unreachable@5" in text
    assert "failing seeds (2 shown of 2):" in text
    assert '- seed 4: returned "failed: no cube"; failing segment=grasp; cube=(0.210, 0.050) m; gripper@grasp=3.1' in text
    assert "ZeroDivisionError: division by zero" in text and "step_17()" in text and "step_30()" in text
    assert "step_16()" not in text, "only the last 15 traceback lines are shown"
    assert "segment medians: detect 1.20s, approach 2.10s, grasp 4.40s (slowest: grasp)" in text
    assert "self-verdict agreement: 9/10 (verdict was wrong on seeds [7])" in text
    assert "budget: iteration 3/8, real trials left 5, minutes to hard stop 214, spent $0.31 of $10.00" in text
    assert text.rstrip().endswith("(attached: wrist-camera keyframe of a failing seed)")


def test_sim_feedback_without_failures_or_budget():
    ok = SuiteSummary(version=1, success=10, total=10, median_time_s=9.5)
    text = sim_feedback(1, ok)
    assert "success=10/10" in text and "failing seeds: none" in text and "budget:" not in text
    assert "refusals (reason@step): none" in text and "attached" not in text and "best_so_far" not in text


def test_sim_feedback_caps_the_failure_list():
    many = [SeedOutcome(seed=i, ok=False, returned="failed: x") for i in range(9)]
    text = sim_feedback(2, SuiteSummary(version=2, success=1, total=10, failures=many))
    assert "failing seeds (4 shown of 9):" in text and text.count("- seed ") == 4


def test_real_feedback_renders_the_trial():
    trial = TrialSummary(
        version=4, index=2, budget=5, success=False, human="n", vision_ok=False, vl_success=False,
        vl_reason="the cube is on the rim", self_verdict="done", duration_s=9.714, track_err_deg=4.23,
        xy_offset_cm=(0.44, -0.2), gripper_at_grasp=12.0, recoveries=1,
        segments={"detect": 1.1, "grasp": 2.5}, before_png=b"a", after_png=b"b",
    )  # fmt: skip
    sim = SuiteSummary(version=4, success=10, total=10, median_time_s=9.5)
    text = real_feedback(
        4, trial, BudgetInfo(iteration=2, max_iters=8, real_trials_left=3), sim=sim, best_s=9.0, floor_s=5.0
    )
    assert text.startswith("[REAL FEEDBACK v4] trial 2/5: result=failure operator=n vision_check=no")
    assert 'vl={success: no, reason: "the cube is on the rim"}' in text
    assert 'self_verdict="done" duration=9.71s max_track_err=4.2deg best_so_far=9.00s floor=5.00s' in text
    assert "sim for this version: 10/10, median 9.50s" in text
    assert "gripper@grasp=12.0 xy_offset_cm=+0.4,-0.2 recoveries=1 segments={detect 1.10s, grasp 2.50s}" in text
    assert "(attached: before and after images of the trial)" in text
    assert "Sim passed this version. Name the sim-to-real difference you suspect" in text
    assert "observed minus commanded" in text and "budget: iteration 2/8, real trials left 3" in text


def test_real_feedback_success_and_missing_data():
    text = real_feedback(1, TrialSummary(version=1, index=1, budget=5, success=True, human="y"))
    assert "result=success operator=y vision_check=n/a" in text
    assert "xy_offset_cm=n/a" in text and "max_track_err=n/a" in text and "attached" not in text
    assert "sim for this version" not in text
    assert "The trial succeeded" in text and "Sim passed this version" not in text


def test_speed_feedback():
    text = speed_feedback(
        8.421, 5.0, 10, 10, 2, 2, 120.0, BudgetInfo(iteration=1, max_iters=2, real_trials_left=0),
        segment_medians={"approach": 2.0, "transport": 3.1}, rejected="v6 failed seed 3",
    )  # fmt: skip
    assert text.startswith("[SPEED PHASE] best=8.42s, sim 10/10, real 2/2.")
    assert "physical floor at vmax is about 5.0s (vmax=120 deg/s, the hard cap)" in text
    assert "(slowest: transport)" in text and "last candidate rejected: v6 failed seed 3" in text
    assert "Reduce total time while keeping 10/10 in sim" in text and "Too-fast plans will be refused." in text
    assert text.rstrip().endswith("budget: iteration 1/2, real trials left 0")
    plain = speed_feedback(9.0, None, 9, 10, 0, 0, 120.0, None)
    assert "real" not in plain.split("\n")[0] and "floor" not in plain.split("\n")[0]


def test_static_feedback_lists_the_sandbox_messages_and_how_to_repair():
    errors = check_ast("PARAMS = {}\ndef run(s):\n    while True:\n        pass\n    return '{}'.format(1)\n")
    text = static_feedback(errors, BudgetInfo(iteration=2, max_iters=8))
    assert text.startswith("[STATIC CHECK] the file was rejected before it ran (2 problem(s)):")
    assert "- line 3: `while` loops are not allowed" in text and "send the complete file again" in text
    assert "How to repair:" in text and "Replace every `while` with `for _ in range(N)`" in text
    assert "f-string, never .format()" in text and text.count("How to repair:") == 1
    assert text.rstrip().endswith("budget: iteration 2/8, real trials left 0")
    assert "and 3 more" in static_feedback([f"line {i}: x" for i in range(15)], None)
    assert "How to repair" not in static_feedback(["line 1: something odd"], None)


def test_every_sandbox_message_gets_a_repair_hint():
    broken = {
        "import os\nPARAMS = {}\ndef run(s):\n    return 'done'\n": "only `import math`",
        "PARAMS = {}\ndef run(s):\n    return s.__class__\n": "underscore",
        "PARAMS = {}\ndef run(s):\n    s.fly()\n    return 'done'\n": "skills listed",
        "PARAMS = {'a': 'x'}\ndef run(s):\n    return 'done'\n": "literal dict of numbers",
        "def run(s):\n    return 'done'\n": "Add `PARAMS",
        "PARAMS = {}\n": "Define `def run(s):`",
        "PARAMS = {}\nprint(1)\ndef run(s):\n    return 'done'\n": "Move executable statements",
        "PARAMS = {}\ndef run(s, t):\n    return 'done'\n": "no other parameters",
        "PARAMS = {}\ndef run(s):\n    eval('1')\n    return 'done'\n": "allowed builtins",
        "PARAMS = {}\ndef run(s):\n    class A: pass\n    return 'done'\n": "instead of classes",
        "PARAMS = {}\ndef run(s:\n": "syntax error",
        "PARAMS = {}\nX = int('3')\ndef run(s):\n    return 'done'\n": "only call math",
    }
    for src, expect in broken.items():
        errors = check_ast(src)
        assert errors, src
        assert expect in static_feedback(errors), (src, errors)


def test_rejection_and_first_request():
    text = rejection_feedback("v6 was not faster (9.1 s vs best 8.4 s)", BudgetInfo(iteration=4, max_iters=8))
    assert text.startswith("[REJECTED] your last candidate was not accepted: v6 was not faster")
    assert "smaller, safer change" in text and "budget: iteration 4/8" in text
    first = first_request(TASK)
    assert TASK in first and "CHANGES" in first and "LESSONS" in first and "reference policy" not in first
    seeded = first_request(TASK, GOOD_POLICY)
    assert "reference policy follows" in seeded and "def run(s):" in seeded
    assert extract_policy(seeded)[0] == GOOD_POLICY


def test_the_signatures_the_orchestrator_calls():
    """Keep in step with the call sites in caap/orchestrator.py (M)."""
    budget = BudgetInfo(iteration=1, max_iters=8, real_trials_left=5, minutes_left=200.0)
    trial = TrialSummary(version=1, index=1, budget=5, success=False)
    ok = SuiteSummary(version=1, success=9, total=10)
    assert coder_system(task_text=TASK, phase="correctness", best_s=None, floor_s=None, notes_md="")
    assert sim_feedback(1, ok, budget, best_s=None, floor_s=None)
    assert real_feedback(1, trial, budget, sim=ok, best_s=None, floor_s=None)
    assert speed_feedback(8.0, None, 10, 10, 2, 2, 120.0, budget)
    assert static_feedback(["line 1: x"], budget) and rejection_feedback("no", budget)
    assert isinstance(first_request(TASK), str) and judge_prompt(TASK) and params_only_prompt(TASK, {"a": 1.0})


def test_nothing_mentions_a_teleoperator_or_a_ratio():
    import re

    budget = BudgetInfo(iteration=1, max_iters=8)
    texts = [
        system(best_s=10, floor_s=5), system(phase="speed"), system(phase="real"),
        sim_feedback(1, suite(), budget, best_s=9.0), speed_feedback(8, 5.0, 10, 10, 2, 2, 120.0, budget),
        real_feedback(1, TrialSummary(version=1, index=1, budget=5, success=False, human="n"), budget),
        static_feedback(["line 1: x"], budget), rejection_feedback("slower", budget), first_request(TASK),
        AGENT_SYSTEM, agent_system(TASK, 10, 150), judge_prompt(TASK), params_only_prompt(TASK, {"a": 1}),
        prompts.NO_CODE_FEEDBACK, prompts.JUDGE_SYSTEM, prompts.PARAMS_ONLY_SYSTEM,
    ]  # fmt: skip
    for text in texts:
        assert not re.search(r"teleop|\bratio\b|\bhuman\b", text, re.IGNORECASE), text[:200]


# ------------------------------------------------------------------------- judge and params-only
def test_judge_prompt_and_schema():
    text = judge_prompt(TASK)
    assert TASK in text and "image 1 is the BEFORE and image 2 is the AFTER" in text
    assert '{"success": true or false, "reason"' in text and "inside the bowl" in text
    assert JUDGE_SCHEMA["required"] == ["success", "reason"]
    assert JUDGE_SCHEMA["properties"]["success"] == {"type": "boolean"} and JUDGE_SCHEMA["additionalProperties"] is False
    assert "image 1 is the CHECK" in judge_prompt(TASK, labels=("CHECK",)) and "extra hint" in judge_prompt(TASK, note="extra hint")


def test_params_only():
    params = {"hover_z": 0.08, "t_approach": 1.2}
    text = params_only_prompt(TASK, params, "success=3/10", phase="speed", notes_md="- note")
    assert json.dumps(params, indent=2) in text and "success=3/10" in text and "- note" in text
    assert "PHASE speed" in text and "Reply with ONLY the JSON object" in text
    schema = params_schema(params)
    assert schema["required"] == ["hover_z", "t_approach"] and schema["additionalProperties"] is False
    assert schema["properties"]["hover_z"] == {"type": "number"}


# ---------------------------------------------------------------------------------------- the agent
def test_agent_system_follows_appendix_c():
    text = agent_system("Pick up the cube and put it in the bowl.", 10, 150)
    for must in (
        "Task: Pick up the cube and put it in the bowl.\n",
        "latest wrist-camera image and the result of your last action",
        "ONE fenced python block of at most 6 `s.*` calls (no imports, no while loops), or FAIL: <reason>",
        "you never declare success",
        "sends the arm home itself",
        "Units: metres, degrees, seconds. Base frame: x forward, y left, z up.",
        "call s.look() before s.detect_cube()",
        "You have 10 turns and 150 seconds.",
        "s.refine_cube(",
        # measured on a live Claude endpoint: without this note 3 of 8 replies were XML tool calls
        # and the rest lost their opening fence; with it all 8 were clean, ~135 tokens each
        "Reply format: first ONE short sentence saying what you will do, then the python block",
        "no XML, no tool calls",
    ):
        assert must in text, must
    assert "{" not in text.split("API:")[0], "no unfilled placeholders"
    for name in SKILL_NAMES:
        assert f"s.{name}(" in text


def test_agent_system_can_carry_the_caap_notes():
    plain = agent_system(TASK, 10, 150)
    noted = agent_system(TASK, 10, 150, notes_md="  - refine_cube hovers first\n- too_fast needs more time \n")
    assert noted.startswith(plain) and "LESSONS FROM EARLIER RUNS" in noted
    assert noted.endswith("- refine_cube hovers first\n- too_fast needs more time\n"), "identifiers and bullets untouched"
    assert agent_system(TASK, 10, 150, notes_md="   \n") == plain


def test_agent_turn_text_keeps_the_history_and_the_image_note():
    history = [("s.look()", "ok: True"), ("x = s.detect_cube()\nx", "(0.2, 0.01, 10.0)")]
    text = agent_turn_text(3, 10, 41.7, 150, history, has_image=True, history_first_turn=1)
    assert text.startswith("Turn 3 of 10. Time used: 42 s of 150 s.")
    assert "[turn 1] you ran:\n```python\ns.look()\n```\nresult: ok: True" in text
    assert "[turn 2] you ran:" in text and "(0.2, 0.01, 10.0)" in text
    assert "The attached image is the current wrist-camera view." in text
    first = agent_turn_text(1, 10, 0, 150, [], has_image=False)
    assert "first turn" in first and "No camera image is available this turn." in first


def test_extract_snippet():
    assert extract_snippet("Let me look.\n```python\ns.look()\n```") == ("s.look()\n", None)
    assert extract_snippet("```\ns.look()\n```")[0] == "s.look()\n", "an untagged fence is fine for a snippet"
    assert extract_snippet("<think>FAIL: no</think>```python\nx = 1\n```") == ("x = 1\n", None)
    assert extract_snippet("I cannot reach it.\nFAIL: the cube is outside the workspace") == (
        None, "the cube is outside the workspace",
    )  # fmt: skip
    assert extract_snippet("**FAIL:** nothing to do") == (None, "nothing to do")
    assert extract_snippet("hello there") == (None, None)
    assert extract_snippet("```python\ns.look()\n```\nThe task is done and successful!")[1] is None


# ----------------------------------------------------------------------------------- extract_policy
def reply(sections: str = "CHANGES:\n- a\n- b\nLESSONS:\n- c\n", code: str = GOOD_POLICY) -> str:
    return f"{sections}\n```python\n{code}```\n"


def test_extract_basic():
    code, changes, lessons = extract_policy(reply())
    assert code == GOOD_POLICY and changes == ["a", "b"] and lessons == ["c"]
    assert check_ast(code) == []


def test_extract_takes_the_last_python_block_that_defines_run():
    text = (
        "CHANGES:\n- first idea\nLESSONS:\n- l\n```python\nPARAMS = {}\ndef run(s):\n    return 'old'\n```\n"
        "Actually, better:\n```python\nPARAMS = {}\ndef run(s):\n    return 'new'\n```\n"
        "Usage example:\n```python\nprint('hello')\n```\n"
    )
    code, *_ = extract_policy(text)
    assert "return 'new'" in code and "old" not in code and "hello" not in code


def test_extract_ignores_think_tags_and_other_languages():
    text = (
        "<think>```python\nPARAMS = {}\ndef run(s):\n    return 'thought'\n```\nCHANGES:\n- fake</think>\n"
        "CHANGES:\n- real change\nLESSONS:\n- real lesson\n"
        "```json\n{\"a\": 1}\n```\n```python\nPARAMS = {}\ndef run(s):\n    return 'done'\n```\n"
    )
    code, changes, lessons = extract_policy(text)
    assert "return 'done'" in code and "thought" not in code
    assert changes == ["real change"] and lessons == ["real lesson"]
    assert extract_policy("<think>still thinking about CHANGES: x ```python\ndef run(s)")[0] == ""


def test_extract_unterminated_and_untagged_blocks():
    cut = "CHANGES:\n- x\n```python\nPARAMS = {}\ndef run(s):\n    return 'done'\n"
    code, changes, _ = extract_policy(cut)
    assert code.endswith("return 'done'\n") and changes == ["x"]
    untagged = "```\nPARAMS = {}\ndef run(s):\n    return 'done'\n```"
    assert extract_policy(untagged)[0].startswith("PARAMS")
    bare = "Here it is:\nimport math\nPARAMS = {}\ndef run(s):\n    return 'done'\n"
    assert extract_policy(bare)[0].startswith("import math")


def test_extract_missing_sections_and_missing_code():
    code, changes, lessons = extract_policy(f"```python\n{GOOD_POLICY}```")
    assert code == GOOD_POLICY and changes == [] and lessons == []
    assert extract_policy("I would rather not.") == ("", [], [])
    assert extract_policy("") == ("", [], [])
    assert extract_policy("CHANGES:\n- only prose") == ("", ["only prose"], [])


@pytest.mark.parametrize(
    "header_c, header_l",
    [
        ("CHANGES:", "LESSONS:"),
        ("**CHANGES:**", "**LESSONS:**"),
        ("## CHANGES", "## LESSONS"),
        ("Changes:", "Lessons:"),
        ("### **Changes**", "### **Lessons**"),
    ],
)
def test_extract_header_styles(header_c, header_l):
    text = reply(f"{header_c}\n- one\n- two\n\n{header_l}\n- three\n")
    _, changes, lessons = extract_policy(text)
    assert changes == ["one", "two"] and lessons == ["three"]


def test_extract_bullet_styles_caps_and_inline_text():
    text = reply(
        "CHANGES: fixed the descent\n"
        "* star bullet\n"
        "1. numbered\n"
        "2) paren numbered\n"
        "• dot bullet\n"
        "- sixth is cut\n"
        "- seventh is cut\n"
        "LESSONS:\n- l1\n- l2\n- l3\n- l4\n"
    )
    _, changes, lessons = extract_policy(text)
    assert changes == ["fixed the descent", "star bullet", "numbered", "paren numbered", "dot bullet"]
    assert lessons == ["l1", "l2", "l3"]


def test_extract_wrapped_bullets_free_text_and_stray_prose():
    text = (
        "Here is my answer.\nChanges were made to the descent, as you asked.\n\n"
        "CHANGES:\n- first line\n  continues here\n- second\n\nSome closing prose that is not a lesson.\n"
        "LESSONS:\nclose gently\n"
        f"```python\n{GOOD_POLICY}```"
    )
    _, changes, lessons = extract_policy(text)
    assert changes == ["first line continues here", "second"]
    assert lessons == ["close gently"]


def test_extract_sections_after_the_code_and_crlf():
    text = f"```python\n{GOOD_POLICY}```\nCHANGES:\n- later\nLESSONS:\n- also later\n".replace("\n", "\r\n")
    code, changes, lessons = extract_policy(text)
    assert code == GOOD_POLICY and "\r" not in code
    assert changes == ["later"] and lessons == ["also later"]


def test_extract_strips_markdown_from_items():
    _, changes, _ = extract_policy(reply("CHANGES:\n- **Slowed** the `lift` by 20%\n"))
    assert changes == ["Slowed the lift by 20%"]


def test_extract_keeps_identifiers_in_bullets():
    """Regression: every underscore in a bullet used to be stripped (refine_cube -> refinecube),
    which corrupted the UI, memory/notes.md and, through the notes, the next system prompt."""
    sections = (
        "CHANGES:\n"
        "- `refine_cube` returns None when the cube leaves view; too_fast refusals need more time\n"
        "- Call `s.move_to(x, y, z)` before `s.close_gripper()`, then check is_holding\n"
        "LESSONS:\n"
        "- cube_in_bowl moves the arm to the check pose, so call it last\n"
    )
    _, changes, lessons = extract_policy(reply(sections))
    assert changes == [
        "refine_cube returns None when the cube leaves view; too_fast refusals need more time",
        "Call s.move_to(x, y, z) before s.close_gripper(), then check is_holding",
    ]
    assert lessons == ["cube_in_bowl moves the arm to the check pose, so call it last"]


IDENTIFIERS = ["refine_cube", "cube_in_bowl", "too_fast", "move_to", "is_holding", "go_home", "t_arrive_s", "x_off"]
STYLES = ["{}", "`{}`", "**{}**", "_{}_", "*{}*", "**{} fix**", "_use {} first_", "See {} now", "`{}` and {}"]


@pytest.mark.parametrize("ident", IDENTIFIERS)
@pytest.mark.parametrize("style", STYLES)
def test_no_identifier_is_corrupted_by_any_markdown_style(ident, style):
    bullet = style.replace("{}", ident)
    _, changes, lessons = extract_policy(reply(f"CHANGES:\n- {bullet}\nLESSONS:\n- {bullet}\n"))
    for item in (changes[0], lessons[0]):
        assert ident in item, (bullet, item)
        assert "*" not in item and "`" not in item, item
        assert item.count("_") == ident.count("_") * style.count("{}"), f"underscores must survive exactly: {item!r}"


def test_inline_text_after_the_header_keeps_its_leading_identifier_markup():
    for header in ("CHANGES:", "**CHANGES:**", "## CHANGES:", "**CHANGES**:"):
        _, changes, _ = extract_policy(reply(f"{header} `refine_cube` was refused twice\nLESSONS:\n- x\n"))
        assert changes == ["refine_cube was refused twice"], header
    _, changes, _ = extract_policy(reply("**CHANGES:** _use refine_cube_\nLESSONS:\n- x\n"))
    assert changes == ["use refine_cube"]


@pytest.mark.parametrize(
    "raw, clean",
    [
        ("**Slowed the lift**", "Slowed the lift"),
        ("_use refine_cube first_", "use refine_cube first"),
        ("**Fix:** lowered the descent", "Fix: lowered the descent"),
        ("`s.move_to` was refused", "s.move_to was refused"),
        ("fixed the descent`", "fixed the descent"),
        ("**bold** and **more**", "bold and more"),
        ("**cut off bold", "cut off bold"),
        ("**`refine_cube` first**", "refine_cube first"),
        # ambiguous markup is left alone rather than guessed at
        ("_private_ and _other_", "_private_ and _other_"),
        ("x ** 2 and y ** 3 stay", "x ** 2 and y ** 3 stay"),
        ("2 * 3 and 4 * 5", "2 * 3 and 4 * 5"),
        ("__init__ is banned", "__init__ is banned"),
        ("*a* and *b*", "*a* and *b*"),
    ],
)
def test_emphasis_is_removed_only_where_it_is_markup(raw, clean):
    _, changes, _ = extract_policy(reply(f"CHANGES:\n- {raw}\nLESSONS:\n- l\n"))
    assert changes == [clean]


SWALLOWED = "`" * 3  # a closing fence with no opening one


@pytest.mark.parametrize(
    "text, expected",
    [
        # observed from a live Claude endpoint: the opening fence is missing
        (f"ok = s.look()\nd = s.detect_cube()\nprint(ok, d)\n{SWALLOWED}", "ok = s.look()\nd = s.detect_cube()\nprint(ok, d)\n"),
        (f'python\ns.mark("detect")\nok = s.look()\n{SWALLOWED}', 's.mark("detect")\nok = s.look()\n'),
        (f"Looking first.\n\ns.look()\nprint(1)\n{SWALLOWED}", "s.look()\nprint(1)\n"),
        # observed: an XML tool call instead of a fenced block, repeated and cut off
        ('<invoke name="python">\n<parameter name="code">s.look()\nprint(2)\n</parameter>\n</invoke>\n<invoke name="python">\n<parameter name="code">s.look()', "s.look()\nprint(2)\n"),
        ('<invoke name="python">\n<parameter name="code">s.look()\nx = 1', "s.look()\nx = 1\n"),
        # unfenced code
        ("s.look()\nprint(3)", "s.look()\nprint(3)\n"),
    ],
)
def test_extract_snippet_survives_a_swallowed_opening_fence(text, expected):
    assert extract_snippet(text) == (expected, None)


def test_extract_snippet_does_not_mistake_prose_or_a_refusal_for_code():
    assert extract_snippet("I will call s.look() next and then detect the cube.") == (None, None)
    assert extract_snippet("FAIL: s.look()") == (None, "s.look()")
    assert extract_snippet("The cube is red.\nFAIL: cannot reach it") == (None, "cannot reach it")
    assert extract_snippet("Hello") == (None, None)
    assert extract_snippet(SWALLOWED) == (None, None)


def test_extract_policy_survives_a_swallowed_opening_fence():
    code, changes, lessons = extract_policy(f"python\n{GOOD_POLICY}{SWALLOWED}")
    assert code == GOOD_POLICY and (changes, lessons) == ([], [])
    text = f"CHANGES:\n- plan\nLESSONS:\n- l\n\n{GOOD_POLICY}{SWALLOWED}"
    code, changes, lessons = extract_policy(text)
    assert code == GOOD_POLICY and changes == ["plan"] and lessons == ["l"]
    assert check_ast(code) == []


def test_fail_reasons_keep_identifiers():
    assert extract_snippet("FAIL: refine_cube lost the cube") == (None, "refine_cube lost the cube")
    assert extract_snippet("**FAIL:** `cube_in_bowl` stayed false") == (None, "cube_in_bowl stayed false")
    assert extract_snippet("**FAIL: no cube in view**") == (None, "no cube in view")
    assert extract_snippet("FAIL:") == (None, "no reason given")
