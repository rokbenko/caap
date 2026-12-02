"""Sandbox: static allow-list plus the subprocess host. These tests spawn real child processes."""

import time

import pytest

from caap.policy_host import PolicyHost
from caap.sandbox import check_ast
from caap.types import PlanResult, SafetyStop

GOOD = """
import math
PARAMS = {"hover_z": 0.06, "t": [1.0, 0.8]}

def helper(s, x):
    s.mark("approach")
    return s.move_to(x, 0.0, PARAMS["hover_z"], 0.0, PARAMS["t"][0])

def run(s):
    s.mark("detect")
    if not s.look():
        return "failed: no cube"
    x, y, yaw = s.detect_cube()
    s.log(f"cube at {x:.3f}")
    helper(s, x)
    plan = s.plan([(x, y, 0.05, 0.0, 1.0, 0), (x, y, 0.02, 0.0, 1.5, 1)])
    if not plan.ok:
        return f"failed: {plan.reason}@{plan.step}"
    s.execute(plan)
    return "done" if s.cube_in_bowl() else "failed: not in bowl"
"""


class FakeSkills:
    def __init__(self, fail_move=False):
        self.calls = []
        self.marks = {}
        self.logs = []
        self.fail_move = fail_move

    def look(self, duration=1.0):
        return True

    def detect_cube(self):
        return (0.2, 0.01, 10.0)

    def move_to(self, x, y, z, yaw_deg=0.0, duration=1.0):
        if self.fail_move:
            raise SafetyStop("tracking error")
        self.calls.append(("move_to", round(x, 3)))
        return True

    def plan(self, waypoints):
        assert all(len(w) == 6 for w in waypoints)
        if len(waypoints) > 2:
            return PlanResult(ok=False, reason="too_fast", step=2, joint="shoulder_lift")
        return PlanResult(ok=True, id=7, duration_s=2.5)

    def execute(self, plan):
        assert isinstance(plan, PlanResult) and plan.id == 7
        self.calls.append(("execute", plan.id))
        return True

    def cube_in_bowl(self):
        return True

    def mark(self, segment):
        self.marks[segment] = 0.1

    def log(self, msg):
        self.logs.append(msg)

    def telemetry(self):
        return {"marks": self.marks, "log": self.logs, "refusals": []}


def test_good_policy_passes_static_check():
    assert check_ast(GOOD) == []


@pytest.mark.parametrize(
    "src, fragment",
    [
        ("PARAMS = {}\ndef run(s):\n    while True:\n        pass\n", "while"),
        ("import os\nPARAMS = {}\ndef run(s):\n    return 'done'\n", "import os"),
        ("PARAMS = {}\ndef run(s):\n    x = s.__class__\n    return 'done'\n", "underscore"),
        ("PARAMS = {}\ndef run(s):\n    eval('1')\n    return 'done'\n", "eval"),
        ("PARAMS = {}\ndef run(s):\n    open('x')\n    return 'done'\n", "open"),
        ("PARAMS = {}\ndef run(s):\n    s.backend\n    return 'done'\n", "not a skill"),
        ("PARAMS = {}\ndef run(s):\n    return '{0.__class__}'.format(s)\n", "f-string"),
        ("PARAMS = {'a': 'text'}\ndef run(s):\n    return 'done'\n", "numbers"),
        ("def run(s):\n    return 'done'\n", "PARAMS"),
        ("PARAMS = {}\n", "run"),
        ("PARAMS = {}\nprint('hi')\ndef run(s):\n    return 'done'\n", "module level"),
        ("PARAMS = {}\ndef run(s):\n    return 2 ** 1000\n", "exponent"),
        ("PARAMS = {}\ndef run(s):\n    class A: pass\n    return 'done'\n", "classes"),
        ("PARAMS = {}\ndef run(s, t):\n    return 'done'\n", "exactly one"),
    ],
)
def test_static_rejections(src, fragment):
    errors = check_ast(src)
    assert errors and any(fragment in e for e in errors), errors


def test_snippet_mode_allows_statements_but_not_dunders():
    assert check_ast("s.look()\nx = s.detect_cube()\nx", mode="snippet") == []
    assert check_ast("s.__dict__", mode="snippet")


def test_policy_runs_in_the_sandbox():
    skills = FakeSkills()
    result = PolicyHost(timeout_s=20).run_policy(GOOD, skills)
    assert result.ok, result
    assert result.returned == "done"
    assert ("move_to", 0.2) in skills.calls and ("execute", 7) in skills.calls
    assert "approach" in result.marks and any("cube at" in line for line in result.log)


def test_refusal_is_visible_to_the_policy():
    src = (
        "PARAMS = {}\n"
        "def run(s):\n"
        "    p = s.plan([(0,0,0,0,1,0), (0,0,0,0,2,0), (0,0,0,0,3,0)])\n"
        "    return 'done' if p.ok else f'failed: {p.reason}@{p.step} {p.joint}'\n"
    )
    result = PolicyHost(timeout_s=20).run_policy(src, FakeSkills())
    assert result.ok and result.returned == "failed: too_fast@2 shoulder_lift"


def test_exception_reports_the_policy_source_line():
    src = "PARAMS = {}\ndef run(s):\n    x = 1 / 0\n    return 'done'\n"
    result = PolicyHost(timeout_s=20).run_policy(src, FakeSkills())
    assert not result.ok
    assert "ZeroDivisionError" in (result.error or "")
    assert "x = 1 / 0" in result.traceback_tail


def test_timeout_kills_the_child():
    src = "PARAMS = {}\ndef run(s):\n    for i in range(10 ** 12):\n        pass\n    return 'done'\n"
    t0 = time.monotonic()
    result = PolicyHost(timeout_s=1.5).run_policy(src, FakeSkills())
    assert result.timed_out and not result.ok
    assert time.monotonic() - t0 < 6


def test_safety_stop_is_reported_and_latches():
    src = (
        "PARAMS = {}\n"
        "def run(s):\n"
        "    try:\n"
        "        s.move_to(0.2, 0.0, 0.1)\n"
        "    except Exception:\n"
        "        pass\n"
        "    s.move_to(0.2, 0.0, 0.1)\n"
        "    return 'done'\n"
    )
    skills = FakeSkills(fail_move=True)
    result = PolicyHost(timeout_s=20).run_policy(src, skills)
    assert result.safety_stop and not result.ok
    assert skills.calls == [], "no motion after the stop"


def test_print_is_captured_not_protocol():
    src = "PARAMS = {}\ndef run(s):\n    print('hello')\n    return 'done'\n"
    result = PolicyHost(timeout_s=20).run_policy(src, FakeSkills())
    assert result.ok and result.returned == "done" and "hello" in result.log


def test_snippet_mode_keeps_one_namespace():
    host = PolicyHost(timeout_s=20)
    host.start(FakeSkills())
    try:
        first = host.exec_snippet("x = 3")
        second = host.exec_snippet("x + 1")
        assert first.ok and second.ok and second.returned == "4"
        bad = host.exec_snippet("s.look()\nundefined_name")
        assert not bad.ok and "NameError" in (bad.error or "")
        again = host.exec_snippet("x * 2")
        assert again.returned == "6", "the namespace survives an error"
    finally:
        host.stop()
