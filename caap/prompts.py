"""Prompts, feedback renderers and reply extractors. Pure functions: no I/O, no network, no clock.

Three consumers:
  * the policy coder (orchestrator): coder_system, sim_feedback, real_feedback, speed_feedback,
    static_feedback, extract_policy, params_only_prompt;
  * the vision judge: JUDGE_SYSTEM, judge_prompt, JUDGE_SCHEMA;
  * the live agent baseline: AGENT_SYSTEM, agent_system, agent_turn_text, extract_snippet.

The static rules quoted to the model mirror caap.sandbox (which rejects violations before running
and returns "line N: ..." messages); tests keep the two in sync."""

from __future__ import annotations

import ast
import re
from typing import Any, Mapping, Sequence

from caap.loop_types import BudgetInfo, SeedOutcome, SuiteSummary, TrialSummary
from caap.sandbox import MAX_SOURCE_CHARS, SAFE_BUILTIN_NAMES
from caap.skills import SKILL_NAMES, skills_docs

SEGMENTS: tuple[str, ...] = ("detect", "approach", "grasp", "lift", "transport", "release", "home")
MAX_CHANGES = 5
MAX_LESSONS = 3
TRACEBACK_LINES = 15
MAX_FAILURES_SHOWN = 4

# ---------------------------------------------------------------------------------------- coder prompt
_BUILTINS = ", ".join(n for n in SAFE_BUILTIN_NAMES if n[0].islower())

_SHAPE_EXAMPLE = '''```python
import math

PARAMS = {
    "hover_z": 0.08,    # m above the cube while approaching
    "grasp_z": 0.015,   # m, tool height when the gripper closes
    "lift_z": 0.08,     # m, carry height (a higher tip is out of joint range for a cube near the base)
    "t_approach": 1.2,  # s
    "t_descend": 0.8,
    "t_lift": 0.8,
    "t_transport": 1.5,
    "grip_force": 60.0,
    "x_off": 0.0,       # corrections for sim-to-real differences, tuned from feedback
    "y_off": 0.0,
}


def go(s, waypoints):
    """plan(), repair a refusal at most twice by giving every step more time, then execute."""
    for _ in range(3):
        plan = s.plan(waypoints)
        if plan.ok:
            return s.execute(plan)
        s.log(f"plan refused: {plan}")
        if plan.reason == "too_fast":
            waypoints = [(x, y, z, yaw, t * 1.4, g) for (x, y, z, yaw, t, g) in waypoints]
    return False


def run(s):
    s.mark("detect")
    held = False
    for attempt in range(2):  # the cube estimate is open-loop (about 5 mm off): after a miss, look again once
        if not s.look():
            return "failed: no cube in view from the look pose"
        cube = s.refine_cube(PARAMS["hover_z"])
        if cube is None:
            return "failed: refine_cube lost the cube"
        x = cube[0] + PARAMS["x_off"]
        y = cube[1] + PARAMS["y_off"]
        yaw = cube[2]
        s.mark("approach")
        if not go(s, [(x, y, PARAMS["hover_z"], yaw, PARAMS["t_approach"], 0)]):
            return "failed: approach refused"
        s.mark("grasp")
        if not go(s, [(x, y, PARAMS["grasp_z"], yaw, PARAMS["t_descend"], 0)]):
            return "failed: descent refused"
        s.close_gripper(PARAMS["grip_force"])
        if s.is_holding():
            held = True
            break
        s.open_gripper()  # closed on nothing: open, then look and detect again
    if not held:
        return "failed: the gripper closed on nothing"
    s.mark("lift")
    if not go(s, [(x, y, PARAMS["lift_z"], yaw, PARAMS["t_lift"], 1)]):
        return "failed: lift refused"
    s.mark("transport")
    bx, by = s.bowl_pose()
    if not go(s, [(bx, by, PARAMS["lift_z"], 0.0, PARAMS["t_transport"], 1)]):
        return "failed: transport refused"
    s.mark("release")
    s.open_gripper()
    s.mark("home")
    s.go_home()
    return "done" if s.cube_in_bowl() else "failed: the cube is not in the bowl"
```'''

_PHASE_TEXT = {
    "correctness": (
        "PHASE correctness (simulation): make the policy succeed on every seed first. Reliable beats "
        "fast at this stage; you will be asked to speed it up later."
    ),
    "real": (
        "PHASE real adaptation: this version already passes in simulation. The real arm differs "
        "(servo lag, calibration offsets, a grip that slips). Use the real-trial feedback; change "
        "PARAMS or logic, and keep what works."
    ),
    "speed": (
        "PHASE speed: the policy is correct. Reduce the total time per episode without losing "
        "success: shorter t_arrive_s, fewer and merged waypoints, a lower approach height, opening "
        "the gripper during the final descent over the bowl. plan() refuses plans that are too fast."
    ),
}


def coder_system(
    task_text: str,
    phase: str,
    best_s: float | None = None,
    floor_s: float | None = None,
    notes_md: str = "",
    *,
    task_facts: str = "",
) -> str:
    """System prompt of the policy coder. `best_s` is the best episode time so far and `floor_s`
    the physical floor at the arm's top speed (both seconds, None when unknown)."""
    if best_s is not None and floor_s is not None:
        speed = (
            f"The previous best is {best_s:.1f} s per episode and the physical floor at the arm's "
            f"top speed is about {floor_s:.1f} s."
        )
    elif best_s is not None:
        speed = f"The previous best is {best_s:.1f} s per episode."
    elif floor_s is not None:
        speed = f"There is no timing yet; the physical floor at the arm's top speed is about {floor_s:.1f} s."
    else:
        speed = "There is no timing yet: get it correct first, then fast."
    facts = f"\n{task_facts.strip()}" if task_facts.strip() else ""
    notes = notes_md.strip() or "(none yet)"
    phase_text = _PHASE_TEXT.get(phase, f"PHASE {phase}.")
    skill_list = ", ".join(SKILL_NAMES)
    return f"""You are a robot policy engineer. Write ONE Python file that controls a 5-DoF + gripper SO-101 arm through the Skills object `s`, and nothing else.

TASK: {task_text}{facts}
The episode counts as a success only if the cube ends inside the bowl, the gripper is open and the arm is back at HOME. The environment checks this itself; your policy only returns a status string.
Units: metres, degrees, seconds. Base frame: x forward, y left, z up. The gripper is 0 (closed) to 100 (open).
A waypoint is (x, y, z, yaw_deg, t_arrive_s, grip): t_arrive_s is cumulative from the start of the plan; grip 0 = open, 1 = closed.

SKILLS API (the only things the policy may call; `s` has no other attributes):
{skills_docs()}

RULES
1. Output exactly ONE fenced code block tagged python. It holds `PARAMS` (a dict of numbers) and `def run(s) -> str`, which returns "done" or "failed: <reason>". Return "done" only if s.cube_in_bowl() is True at the end.
2. Static rules. The file is rejected BEFORE it runs, with "line N: ..." messages, if it breaks one:
   - only `import math` (math is already imported); no other import of any kind;
   - NO `while` loops: use `for _ in range(n)` with a fixed bound;
   - no names or attributes that start with an underscore (no dunders such as __class__), except the bare loop variable `_`;
   - NO `.format()` or `.format_map()`: use f-strings;
   - no classes, `with`, `global`, `nonlocal`, `match`, `yield`, `async`;
   - no eval, exec, compile, open, getattr, setattr, type, input, os, sys, subprocess;
   - only skill names after `s.` ({skill_list});
   - available builtins: {_BUILTINS}, and the usual exception types for try/except.
3. File shape: `PARAMS = {{...}}` is a literal (numbers, or lists and dicts of numbers; no calls or expressions); `def run(s):` takes exactly one argument; module level holds only imports, constants, PARAMS and helper function definitions, nothing else executable. Keep the file under {MAX_SOURCE_CHARS} characters.
4. Keep every tunable number in PARAMS (heights, durations, grip force, x_off and y_off corrections that default to 0.0) so the speed phase can tune the policy without rewriting its logic.
5. Call s.look() before s.detect_cube(); never detect while the arm is moving. Call s.refine_cube() and grasp at its result: the first detection is only a hint.
6. s.plan() validates a path without moving. If it is refused, read .reason, .step and .joint and repair (move the target, give that step more time, change the yaw) at most TWICE, then fall back to s.move_to(...) or return "failed: <reason>".
7. If s.status() reports an error after a motion, call s.recover() once, then continue or return "failed: <reason>". Do not wrap skill calls in try/except to hide a failure: a safety stop ends the run anyway.
8. Call s.mark(segment) right BEFORE each segment starts, with these names: {", ".join(SEGMENTS)}. The timings come back to you as feedback.
9. Finish at HOME with the gripper open: end with s.go_home().
10. Before the code block write two sections in plain text:
   CHANGES: at most {MAX_CHANGES} bullets, each citing the feedback that motivated it (for the first version, your plan).
   LESSONS: at most {MAX_LESSONS} bullets of general, reusable facts about this arm and setup that are worth remembering.

SPEED: every second counts. {speed} Prefer few, smooth, timed waypoints and merge segments when that is safe.
{phase_text}

FORMAT EXAMPLE (structure and style only; the numbers are placeholders). If the user message contains a current policy, edit THAT policy instead of starting from this one:
{_SHAPE_EXAMPLE}

LESSONS SO FAR (from earlier iterations):
{notes}
"""


# ----------------------------------------------------------------------------------------- feedback
def _s(value: float | None, digits: int = 2) -> str:
    return "n/a" if value is None else f"{value:.{digits}f}s"


def _tail(text: str, lines: int = TRACEBACK_LINES, width: int = 220) -> str:
    kept = [ln.rstrip()[:width] for ln in (text or "").strip().splitlines() if ln.strip()]
    return "\n".join(kept[-lines:])


def _clip(text: str | None, width: int = 300) -> str:
    text = " ".join((text or "").split())
    return text if len(text) <= width else text[: width - 3] + "..."


def _refusals(refusals: Mapping[str, int] | Sequence[str] | None) -> str:
    if not refusals:
        return "none"
    if not isinstance(refusals, Mapping):
        counts: dict[str, int] = {}
        for item in refusals:
            counts[item] = counts.get(item, 0) + 1
        refusals = counts
    ordered = sorted(refusals.items(), key=lambda kv: (-kv[1], kv[0]))
    return ", ".join(f"{key} x{count}" if count != 1 else key for key, count in ordered)


def _segments(segments: Mapping[str, float] | None) -> str:
    if not segments:
        return "n/a"
    return ", ".join(f"{name} {_s(value)}" for name, value in segments.items())


def budget_line(budget: BudgetInfo | None) -> str:
    """The footer of every feedback message: what is left."""
    if budget is None:
        return ""
    parts = [f"iteration {budget.iteration}/{budget.max_iters}", f"real trials left {budget.real_trials_left}"]
    if budget.minutes_left is not None:
        parts.append(f"minutes to hard stop {budget.minutes_left:.0f}")
    if budget.usd_budget is not None:
        parts.append(f"spent ${budget.usd_spent:.2f} of ${budget.usd_budget:.2f}")
    elif budget.usd_spent:
        parts.append(f"spent ${budget.usd_spent:.2f}")
    return "budget: " + ", ".join(parts)


def _failure_block(outcome: SeedOutcome) -> str:
    verdict = f'returned "{_clip(outcome.returned, 120)}"' if outcome.returned else "returned nothing"
    facts = [verdict]
    if outcome.failing_segment:
        facts.append(f"failing segment={outcome.failing_segment}")
    if outcome.cube_xy is not None:
        facts.append(f"cube=({outcome.cube_xy[0]:.3f}, {outcome.cube_xy[1]:.3f}) m")
    if outcome.gripper_at_grasp is not None:
        facts.append(f"gripper@grasp={outcome.gripper_at_grasp:.1f}")
    if outcome.refusals:
        facts.append("refusals=" + _refusals(outcome.refusals))
    lines = [f"- seed {outcome.seed}: " + "; ".join(facts)]
    if outcome.error:
        lines.append(f"  error: {_clip(outcome.error)}")
    tail = _tail(outcome.traceback_tail)
    if tail:
        lines.append(f"  traceback (last {TRACEBACK_LINES} lines at most):")
        lines.extend("    " + ln for ln in tail.splitlines())
    return "\n".join(lines)


def sim_feedback(
    version: int,
    suite: SuiteSummary,
    budget: BudgetInfo | None = None,
    *,
    best_s: float | None = None,
    floor_s: float | None = None,
    has_image: bool | None = None,
) -> str:
    """Feedback after policy version `version` ran on all simulation seeds. `best_s` is the best
    time so far and `floor_s` the physical floor, both optional context for the model."""
    head = f"[SIM FEEDBACK v{version}] success={suite.success}/{suite.total} median_time={_s(suite.median_time_s)}"
    if best_s is not None:
        head += f" best_so_far={_s(best_s)}"
    if floor_s is not None:
        head += f" floor={_s(floor_s)}"
    lines = [head, f"refusals (reason@step): {_refusals(suite.refusals)}"]

    failing = list(suite.failures) or [o for o in suite.outcomes if not o.ok]
    if failing:
        shown = failing[:MAX_FAILURES_SHOWN]
        lines.append(f"failing seeds ({len(shown)} shown of {len(failing)}):")
        lines.extend(_failure_block(o) for o in shown)
    elif suite.success == suite.total and suite.total:
        lines.append("failing seeds: none")

    if suite.segment_medians:
        slowest = max(suite.segment_medians, key=suite.segment_medians.get)
        lines.append(f"segment medians: {_segments(suite.segment_medians)} (slowest: {slowest})")
    if suite.outcomes:
        wrong = [o.seed for o in suite.outcomes if (o.returned or "").startswith("done") != o.ok]
        agree = len(suite.outcomes) - len(wrong)
        extra = f" (verdict was wrong on seeds {wrong[:6]})" if wrong else ""
        lines.append(f"self-verdict agreement: {agree}/{len(suite.outcomes)}{extra}")
    if budget is not None:
        lines.append(budget_line(budget))
    if has_image is None:
        has_image = suite.keyframe_png is not None
    if has_image:
        lines.append("(attached: wrist-camera keyframe of a failing seed)")
    return "\n".join(lines)


def _yn(value: bool | None) -> str:
    return "n/a" if value is None else ("yes" if value else "no")


def real_feedback(
    version: int,
    trial: TrialSummary,
    budget: BudgetInfo | None = None,
    *,
    sim: SuiteSummary | None = None,
    best_s: float | None = None,
    floor_s: float | None = None,
    has_images: bool | None = None,
) -> str:
    """Feedback after one real-arm trial of version `version`, which already passed simulation
    (`sim` is its simulation summary, shown as a reminder of what the sim said)."""
    verdict = "success" if trial.success else "failure"
    head = (
        f"[REAL FEEDBACK v{version}] trial {trial.index}/{trial.budget}: result={verdict} "
        f"operator={trial.human or 'n/a'} vision_check={_yn(trial.vision_ok)}"
    )
    if trial.vl_success is not None or trial.vl_reason:
        head += f' vl={{success: {_yn(trial.vl_success)}, reason: "{_clip(trial.vl_reason, 160)}"}}'
    lines = [head]
    err = "n/a" if trial.track_err_deg is None else f"{trial.track_err_deg:.1f}deg"
    timing = f'self_verdict="{_clip(trial.self_verdict, 120)}" duration={_s(trial.duration_s)} max_track_err={err}'
    if best_s is not None:
        timing += f" best_so_far={_s(best_s)}"
    if floor_s is not None:
        timing += f" floor={_s(floor_s)}"
    lines.append(timing)
    if sim is not None:
        lines.append(f"sim for this version: {sim.success}/{sim.total}, median {_s(sim.median_time_s)}")
    if trial.xy_offset_cm is not None:
        offset = f"{trial.xy_offset_cm[0]:+.1f},{trial.xy_offset_cm[1]:+.1f}"
    else:
        offset = "n/a"
    grip = "n/a" if trial.gripper_at_grasp is None else f"{trial.gripper_at_grasp:.1f}"
    lines.append(
        f"gripper@grasp={grip} xy_offset_cm={offset} recoveries={trial.recoveries} "
        f"segments={{{_segments(trial.segments)}}}"
    )
    if trial.error:
        lines.append(f"error: {_clip(trial.error)}")
    tail = _tail(trial.traceback_tail)
    if tail:
        lines.append("traceback:")
        lines.extend("  " + ln for ln in tail.splitlines())
    if budget is not None:
        lines.append(budget_line(budget))
    if has_images is None:
        has_images = trial.before_png is not None or trial.after_png is not None
    if has_images:
        lines.append("(attached: before and after images of the trial)")
    if trial.success:
        lines.append("The trial succeeded. Change nothing unless the segment timings show an obvious waste.")
    else:
        lines.append(
            "Sim passed this version. Name the sim-to-real difference you suspect, then change PARAMS "
            "or logic. xy_offset_cm is observed minus commanded (x forward, y left): shift x_off and "
            "y_off by the opposite amount to cancel it."
        )
    return "\n".join(lines)


def speed_feedback(
    best_s: float,
    floor_s: float | None,
    sim_success: int,
    sim_total: int,
    real_success: int | None = None,
    real_total: int | None = None,
    vmax_deg_s: float | None = None,
    budget: BudgetInfo | None = None,
    *,
    segment_medians: Mapping[str, float] | None = None,
    rejected: str = "",
) -> str:
    """Prompt for one speed iteration. `rejected` explains why the last candidate was not accepted."""
    real = f", real {real_success}/{real_total}" if real_total else ""
    head = f"[SPEED PHASE] best={_s(best_s)}, sim {sim_success}/{sim_total}{real}."
    if floor_s is not None:
        vmax = f" (vmax={vmax_deg_s:.0f} deg/s, the hard cap)" if vmax_deg_s else ""
        head += f" The physical floor at vmax is about {_s(floor_s, 1)}{vmax}."
    lines = [head]
    if segment_medians:
        slowest = max(segment_medians, key=segment_medians.get)
        lines.append(f"segment medians: {_segments(segment_medians)} (slowest: {slowest})")
    if rejected:
        lines.append(f"last candidate rejected: {_clip(rejected)}")
    keep = f"{sim_total}/{sim_total}" if sim_success >= sim_total else f"at least {sim_success}/{sim_total}"
    lines.append(
        f"Reduce total time while keeping {keep} in sim: shorter t_arrive, merged "
        "waypoints, lower approach height, opening during the final descent over the bowl. "
        "Too-fast plans will be refused."
    )
    if budget is not None:
        lines.append(budget_line(budget))
    return "\n".join(lines)


# Substring of a caap.sandbox.check_ast message -> how to repair it.
_STATIC_HINTS: tuple[tuple[str, str], ...] = (
    ("`while`", "Replace every `while` with `for _ in range(N)` using a fixed bound N."),
    ("is not allowed (only `import math`)", "Delete the import: only `import math` exists, and math is already available."),
    ("is not allowed (only math)", "Delete the import: only `import math` exists, and math is already available."),
    ("underscore", "Do not use attributes or names that start with an underscore."),
    ("`.format()`", "Build strings with an f-string, never .format()."),
    ("`.format_map()`", "Build strings with an f-string, never .format_map()."),
    ("is not a skill", "Call only the skills listed in the API, spelled exactly as listed."),
    ("PARAMS must be", "Write PARAMS as one literal dict of numbers: no calls, no expressions, no strings."),
    ("missing `PARAMS", "Add `PARAMS = {...}` (a literal dict of numbers) at module level."),
    ("missing `def run", "Define `def run(s):` at module level."),
    ("exactly one argument", "Write the entry point as `def run(s):` with no other parameters."),
    ("module level", "Move executable statements into def run(s) or a helper function; keep only imports, constants, PARAMS and defs at module level."),
    ("module-level constants", "Module-level constants may only call math functions; compute anything else inside run(s)."),
    ("classes are not allowed", "Use plain functions instead of classes."),
    ("`with` is not allowed", "Call the skills directly instead of using `with`."),
    ("name `", "Do not use that name; stay with the allowed builtins and the skills."),
    ("syntax error", "Fix the syntax error and check the indentation."),
    ("characters; the limit", "Shorten the file: fewer helpers, no repeated blocks."),
    ("too large", "Use smaller constants."),
)


def static_feedback(errors: Sequence[str], budget: BudgetInfo | None = None) -> str:
    """Feedback when caap.sandbox.check_ast rejected the file before it ran, with how to repair."""
    items = "\n".join(f"- {e}" for e in errors[:12])
    more = f"\n(and {len(errors) - 12} more)" if len(errors) > 12 else ""
    hints: list[str] = []
    for needle, hint in _STATIC_HINTS:
        if hint not in hints and any(needle in e for e in errors):
            hints.append(hint)
    how = "\nHow to repair:\n" + "\n".join(f"- {h}" for h in hints) if hints else ""
    lines = [
        f"[STATIC CHECK] the file was rejected before it ran ({len(errors)} problem(s)):\n{items}{more}{how}",
        "Fix every item and send the complete file again: CHANGES, LESSONS, then one python block.",
    ]
    if budget is not None:
        lines.append(budget_line(budget))
    return "\n".join(lines)


def rejection_feedback(reason: str, budget: BudgetInfo | None = None) -> str:
    """Feedback when a candidate was not accepted (not faster, or it broke simulation or the gate)."""
    lines = [
        f"[REJECTED] your last candidate was not accepted: {_clip(reason, 400)}",
        "The previous accepted version stays the base. Try a smaller, safer change: one segment or "
        "a few PARAMS at a time.",
    ]
    if budget is not None:
        lines.append(budget_line(budget))
    return "\n".join(lines)


def first_request(task_text: str, seed_src: str | None = None) -> str:
    """The first user message: ask for version 1. `seed_src` is an optional reference policy."""
    lines = [
        f"Write the first version of the policy for this task: {task_text}",
        "Reply with CHANGES (your plan, at most 5 bullets), LESSONS (at most 3 general bullets), then "
        "exactly one python block holding PARAMS and def run(s). Follow the rules of the system message.",
        "Make it succeed reliably first; speed comes later.",
    ]
    if seed_src and seed_src.strip():
        lines += [
            "",
            "A reference policy follows. Start from it, keep what works and fix what does not:",
            "```python\n" + seed_src.strip() + "\n```",
        ]
    return "\n".join(lines)


NO_CODE_FEEDBACK = (
    "[FORMAT] your reply contained no python code block. Send CHANGES, LESSONS, then exactly one "
    "fenced python block holding PARAMS and def run(s)."
)


# ------------------------------------------------------------------------------------------- judge
JUDGE_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {"success": {"type": "boolean"}, "reason": {"type": "string"}},
    "required": ["success", "reason"],
    "additionalProperties": False,
}

JUDGE_SYSTEM = (
    "You are a strict, literal inspector of a robot pick-and-place attempt. You see camera images "
    "and answer with JSON only. You never guess: if the evidence is not visible, the answer is false."
)


def judge_prompt(task_text: str, *, labels: Sequence[str] = ("BEFORE", "AFTER"), note: str = "") -> str:
    """User text of the vision verdict. The images arrive in the order of `labels`."""
    order = " and ".join(f"image {i + 1} is the {label}" for i, label in enumerate(labels))
    extra = f"\n{note.strip()}" if note.strip() else ""
    return (
        f"Task: {task_text}\n"
        f"You are given {len(labels)} wrist-camera image(s): {order}.{extra}\n"
        "Decide whether the task is accomplished in the last image: the cube must be inside the bowl "
        "(not on the rim, not on the table, not still in the gripper). If the bowl or the cube is not "
        "clearly visible, answer false and say what is missing.\n"
        'Reply with ONLY a JSON object: {"success": true or false, "reason": "<one short sentence>"}'
    )


# ------------------------------------------------------------------------------------- params only
PARAMS_ONLY_SYSTEM = (
    "You tune the numeric parameters of a fixed robot policy. You cannot change its logic. "
    "Reply with ONLY a JSON object that has exactly the keys of CURRENT PARAMS and a number for each."
)


def params_schema(params: Mapping[str, Any]) -> dict[str, Any]:
    """JSON Schema for a params-only reply: the same keys as `params`, numbers only."""
    return {
        "type": "object",
        "properties": {k: {"type": "number"} for k in params},
        "required": list(params),
        "additionalProperties": False,
    }


def params_only_prompt(
    task_text: str,
    params: Mapping[str, Any],
    feedback: str = "",
    *,
    phase: str = "correctness",
    notes_md: str = "",
) -> str:
    """User text of the PARAMS-only fallback (the logic stays frozen, the model edits numbers)."""
    import json

    return (
        f"Task: {task_text}\n"
        f"{_PHASE_TEXT.get(phase, phase)}\n"
        f"CURRENT PARAMS (JSON):\n{json.dumps(dict(params), indent=2)}\n\n"
        f"FEEDBACK:\n{feedback.strip() or '(none yet)'}\n\n"
        f"LESSONS SO FAR:\n{notes_md.strip() or '(none yet)'}\n\n"
        "Change only what the feedback justifies; keep every other value. Reply with ONLY the JSON object."
    )


# --------------------------------------------------------------------------------------- live agent
AGENT_SYSTEM = """You control a 5-DoF + gripper SO-101 arm through the Skills API below. Task: {task_text}.
Each turn you see the latest wrist-camera image and the result of your last action.
Reply with ONE fenced python block of at most 6 `s.*` calls (no imports, no while loops), or FAIL: <reason>. The episode ends when the cube is in the bowl and the arm is home, or when turns or time run out.
The environment decides when the episode ends and whether it succeeded: you never declare success. Once the cube is in the bowl the environment sends the arm home itself.
Units: metres, degrees, seconds. Base frame: x forward, y left, z up. The gripper is 0 (closed) to 100 (open).
API: {skills_docstrings}
Rules: call s.look() before s.detect_cube(); a Refusal from s.plan() gives reason and step, so repair it. You have {max_turns} turns and {max_s} seconds.
Code rules: `math` is already imported; no other imports; no while loops (use `for _ in range(n)`); no names or attributes that start with an underscore; no .format() (use f-strings). Variables you define stay available on later turns. To see a value next turn, print it or call s.log(...).
Reply format: first ONE short sentence saying what you will do, then the python block between triple backticks (```python ... ```). Plain text only: no XML, no tool calls, no <invoke> tags.
"""


def agent_system(task_text: str, max_turns: int, max_s: float, notes_md: str = "") -> str:
    """System prompt of the live agent. `notes_md` (optional) is the lessons file of a CaaP run: the
    "agent with CaaP's notes" comparison row."""
    text = AGENT_SYSTEM.format(
        task_text=task_text.rstrip("."),
        skills_docstrings="\n" + skills_docs(),
        max_turns=max_turns,
        max_s=int(max_s),
    )
    if notes_md.strip():
        text += "\nLESSONS FROM EARLIER RUNS (facts about this arm and setup):\n" + notes_md.strip() + "\n"
    return text


def agent_turn_text(
    turn: int,
    max_turns: int,
    elapsed_s: float,
    max_s: float,
    history: Sequence[tuple[str, str]] = (),
    *,
    has_image: bool = True,
    history_first_turn: int = 1,
) -> str:
    """User message of one agent turn: progress, the last few (snippet, result) pairs, the image note."""
    lines = [f"Turn {turn} of {max_turns}. Time used: {elapsed_s:.0f} s of {max_s:.0f} s."]
    if history:
        lines.append("")
        lines.append("What you did so far (latest last):")
        for offset, (snippet, result) in enumerate(history):
            lines.append(f"[turn {history_first_turn + offset}] you ran:")
            lines.append("```python\n" + snippet.strip() + "\n```")
            lines.append("result: " + (result.strip() or "(no output)"))
    else:
        lines.append("This is your first turn: nothing has run yet.")
    lines.append("")
    lines.append(
        "The attached image is the current wrist-camera view."
        if has_image
        else "No camera image is available this turn."
    )
    lines.append("Reply with ONE python block, or FAIL: <reason>.")
    return "\n".join(lines)


# ----------------------------------------------------------------------------------------- extraction
_FENCE = re.compile(r"```[ \t]*([A-Za-z0-9_+.-]*)[^\n]*\n(.*?)```", re.DOTALL)
_OPEN_FENCE = re.compile(r"```[ \t]*(?:python|py|python3)[^\n]*\n", re.IGNORECASE)
_PY_TAGS = {"python", "py", "python3", "py3"}
_THINK = re.compile(r"<think(?:ing)?>.*?</think(?:ing)?>", re.DOTALL | re.IGNORECASE)
_THINK_OPEN = re.compile(r"<think(?:ing)?>", re.IGNORECASE)
_THINK_CLOSE = re.compile(r"</think(?:ing)?>", re.IGNORECASE)
# After the colon only whole `**` / `__` pairs and spaces are markup (a bold header that closes
# there); a leading `_` or backtick belongs to the text, so it is left alone.
_SECTION_COLON = re.compile(r"^[\s>#*_`]*(CHANGES|LESSONS)[\s*_`]*:(?:\*\*|__|\s)*(.*)$", re.IGNORECASE)
_SECTION_BARE = re.compile(r"^[\s>#*_`]*(CHANGES|LESSONS)[\s*_`:]*$", re.IGNORECASE)
_BULLET = re.compile(r"^\s*(?:[-*•]|\d+[.)])\s+(.*)$")
_BOLD_SPAN = re.compile(r"\*\*(?=\S)(.+?)(?<=\S)\*\*")
_CODE_SPAN = re.compile(r"`([^`\n]+)`")
_DELIMITER_UNDERSCORE = re.compile(r"(?<![A-Za-z0-9])_|_(?![A-Za-z0-9])")  # not inside a word


def _strip_think(text: str) -> str:
    text = _THINK.sub("", text or "")
    opened = _THINK_OPEN.search(text)
    if opened:
        text = text[: opened.start()]
    closes = list(_THINK_CLOSE.finditer(text))
    if closes:
        text = text[closes[-1].end() :]
    return text


def _python_blocks(text: str, *, untagged_marker: str | None) -> list[str]:
    """Bodies of the fenced blocks that hold python: tagged ones, and untagged ones that contain
    `untagged_marker` (None accepts every untagged block)."""
    blocks = [(m.group(1).lower(), m.group(2)) for m in _FENCE.finditer(text)]
    return [
        body
        for lang, body in blocks
        if lang in _PY_TAGS or (not lang and (untagged_marker is None or untagged_marker in body))
    ]


def _normalise(code: str) -> str:
    code = code.replace("\r\n", "\n").replace("\r", "\n").strip("\n")
    return code.rstrip() + "\n" if code.strip() else ""


_XML_CODE = re.compile(r'<parameter\s+name="code"\s*>(.*?)(?:</parameter>|\Z)', re.DOTALL)
_LANG_WORD = re.compile(r"^\s*(?:python3?|py)[ \t]*\n", re.IGNORECASE)
_STRAY_CLOSE = re.compile(r"(?:^|\n)[ \t]*```[ \t]*\Z")
_CODE_START = re.compile(r"^(?:import |from |PARAMS\b|def )", re.MULTILINE)
_SKILL_CALL = re.compile(r"\bs\.[a-z_]+\(")


def _parses(code: str) -> bool:
    try:
        ast.parse(code)
    except (SyntaxError, ValueError):
        return False
    return True


def _loose_code(text: str, *, prefer: str | None) -> str:
    """Code in a reply that has no usable opening fence. Seen from a live Claude endpoint: the
    opening fence swallowed (`python` then code then a closing fence, or bare code before a closing
    fence), an XML tool call (<parameter name="code">), and unfenced code."""
    body = text.strip()
    xml = _XML_CODE.search(body)
    if xml and xml.group(1).strip():
        return _normalise(xml.group(1))
    stray = _STRAY_CLOSE.search(body)
    if stray:
        body = body[: stray.start()]
    body = _LANG_WORD.sub("", body, count=1)
    if prefer:  # a whole policy: it starts at the first import, PARAMS or def line
        start = _CODE_START.search(body)
        return _normalise(body[start.start() :]) if start and prefer in body else ""
    lines = body.splitlines()  # a snippet: the longest tail of the reply that parses and calls a skill
    for first in range(min(len(lines), 12)):
        candidate = "\n".join(lines[first:])
        if re.match(r"[\s*_`]*FAIL[\s*_`]*:", candidate, re.IGNORECASE):
            return ""  # "FAIL: s.look()" parses as an annotation but is a refusal, not code
        if _SKILL_CALL.search(candidate) and _parses(candidate):
            return _normalise(candidate)
    return ""


def _code_of(text: str, *, prefer: str | None) -> str:
    """The code in a reply: the LAST python block (preferring one that contains `prefer`), an
    unterminated final block, or, failing that, code without a usable opening fence."""
    blocks = _python_blocks(text, untagged_marker=prefer)
    if blocks:
        if prefer:
            with_it = [b for b in blocks if prefer in b]
            if with_it:
                return _normalise(with_it[-1])
        return _normalise(blocks[-1])
    opens = list(_OPEN_FENCE.finditer(text))
    if opens:  # the reply was cut off before the closing fence
        return _normalise(text[opens[-1].end() :])
    return _loose_code(text, prefer=prefer)


def _clean_item(text: str, limit: int = 300) -> str:
    """Tidy one CHANGES or LESSONS bullet for the UI and for memory/notes.md.

    Markdown is removed only where it is markup: **bold** spans, a wrapper around the whole bullet
    (**x**, *x*, _x_, `x`) and the backticks of `code` spans, whose text stays. Underscores inside
    words are never touched, so identifiers such as refine_cube or too_fast survive: the lessons
    are fed back into the next prompt, and a corrupted identifier would teach the model a wrong one."""
    text = " ".join(text.split())
    previous = None
    while text != previous:
        previous = text
        for marker in ("**", "*", "`"):
            n = len(marker)
            if len(text) > 2 * n and text.startswith(marker) and text.endswith(marker) and marker not in text[n:-n]:
                text = text[n:-n].strip()
        if len(text) > 2 and text[0] == "_" == text[-1] and not text[1].isspace() and not text[-2].isspace():
            inner = text[1:-1]
            if not _DELIMITER_UNDERSCORE.search(inner):  # `_a_ and _b_` is two spans, not one wrapper
                text = inner.strip()
    text = _BOLD_SPAN.sub(r"\1", text)
    text = _CODE_SPAN.sub(r"\1", text)
    if text.count("**") == 1:  # a dangling bold marker, for example from a cut-off line
        text = text.replace("**", "").strip()
    return text.strip("` ")[:limit].strip()


def _sections(text: str) -> tuple[list[str], list[str]]:
    prose = _FENCE.sub("", text)
    prose = _OPEN_FENCE.split(prose, maxsplit=1)[0] if _OPEN_FENCE.search(prose) else prose
    found: dict[str, list[str]] = {"changes": [], "lessons": []}
    current: str | None = None
    seen_blank = False
    for line in prose.splitlines():
        header = _SECTION_COLON.match(line) or _SECTION_BARE.match(line)
        if header:
            current, seen_blank = header.group(1).lower(), False
            rest = header.group(2) if header.re is _SECTION_COLON else ""
            inline = _BULLET.match(rest)
            first = (inline.group(1) if inline else rest).strip()
            if first:
                found[current].append(first)
            continue
        if current is None:
            continue
        if not line.strip():
            seen_blank = bool(found[current])
            continue
        bullet = _BULLET.match(line)
        if bullet:
            found[current].append(bullet.group(1).strip())
            seen_blank = False
        elif seen_blank:
            current = None  # prose after a blank line ends the section
        elif not found[current]:
            found[current].append(line.strip())
        elif line[:1] in (" ", "\t"):
            found[current][-1] += " " + line.strip()
        else:
            current = None

    def clean(items: list[str], limit: int) -> list[str]:
        return [item for item in (_clean_item(i) for i in items) if item][:limit]

    return clean(found["changes"], MAX_CHANGES), clean(found["lessons"], MAX_LESSONS)


def extract_policy(text: str) -> tuple[str, list[str], list[str]]:
    """(code, changes, lessons) from a coder reply.

    Robust to think tags, several fenced blocks (the LAST python block that defines run wins), an
    unterminated final fence and missing sections. `code` is "" when the reply holds no code."""
    clean = _strip_think(text)
    code = _code_of(clean, prefer="def run")
    changes, lessons = _sections(clean)
    return code, changes, lessons


_FAIL = re.compile(r"^[\s*_`]*FAIL[\s*_`]*:(?:\*\*|__|\s)*(.*)$", re.IGNORECASE | re.MULTILINE)


def extract_snippet(text: str) -> tuple[str | None, str | None]:
    """(code, fail_reason) from an agent reply. A python block wins over a FAIL line; both are
    None when the reply holds neither."""
    clean = _strip_think(text)
    code = _code_of(clean, prefer=None)
    if code:
        return code, None
    fail = _FAIL.search(clean)
    if fail:
        return None, _clean_item(fail.group(1)) or "no reason given"
    return None, None
