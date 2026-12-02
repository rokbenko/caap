"""Skills over the sim backend and over fakes: semantics, refusals, safety, telemetry."""

from __future__ import annotations

import subprocess
import sys

import pytest

from caap import kinematics as K
from caap.backend_sim import SimBackend, sim_poses
from caap.skills import DEFAULT_POSES, SKILL_NAMES, Skills, load_config
from caap.types import JOINTS, PlanResult, SafetyStop

CFG = load_config()
POSES = sim_poses(CFG)  # the sim keeps its own poses; poses.yaml is for the real arm


@pytest.fixture(scope="module")
def sim():
    backend = SimBackend(CFG, POSES)
    yield backend
    backend.close()


def make(sim, seed=0, **kw):
    sim.reset(seed)
    return Skills(sim, K.default(), CFG, POSES, **kw)


def test_skills_module_stays_import_light():
    code = (
        "import sys, caap.skills; "
        "print([m for m in ('numpy', 'mujoco', 'yaml') if m in sys.modules])"
    )
    out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=True)
    assert out.stdout.strip() == "[]"  # the sandbox child imports this module for every episode


def test_look_finds_the_cube_and_detect_returns_a_tuple(sim):
    s = make(sim, 3)
    assert s.detect_cube() is None
    assert s.look(1.2) is True
    x, y, yaw = s.detect_cube()
    truth = sim.truth()["cube_xyz"]
    assert abs(x - truth[0]) < 0.02 and abs(y - truth[1]) < 0.02 and -45 <= yaw < 45
    assert 0 <= s.gripper() <= 100 and len(s.tcp()) == 4


def test_plan_accepts_json_lists_and_execute_reaches_the_target(sim):
    s = make(sim, 1)
    assert s.look(1.2)
    x, y, yaw = s.detect_cube()
    plan = s.plan([[x, y, 0.07, yaw, 2.0, 0]])  # a list, as the sandbox delivers it
    assert plan.ok and plan.id > 0
    assert s.execute(plan) is True
    tx, ty, tz, _ = s.tcp()
    assert (tx, ty, tz) == pytest.approx((x, y, 0.07), abs=0.004)


def test_a_too_fast_plan_is_refused_without_moving(sim):
    s = make(sim, 1)
    assert s.look(1.2)
    before = s.tcp()
    plan = s.plan([(0.20, 0.05, 0.07, 0.0, 2.0, 0), (0.20, -0.08, 0.07, 0.0, 2.1, 0)])
    assert not plan.ok and plan.reason == "too_fast" and plan.step == 1 and plan.joint in JOINTS
    assert s.execute(plan) is False
    assert s.tcp() == pytest.approx(before)
    assert s.telemetry()["refusals"] == ["too_fast@1"]
    assert s.move_to(0.20, -0.08, 0.07, 0.0, 0.1) is False
    assert s.tcp() == pytest.approx(before)


def test_stale_plan_is_not_executed(sim):
    s = make(sim, 1)
    s.look(1.2)
    plan = s.plan([(0.20, 0.05, 0.12, 0.0, 3.0, 0)])
    assert plan.ok
    s.go_home(1.5)
    assert s.execute(plan) is False


def test_gripper_skills(sim):
    s = make(sim, 2)
    s.look(1.2)
    x, y, yaw = s.detect_cube()
    assert s.move_to(x, y, 0.07, yaw, 2.0)
    assert s.move_to(x, y, 0.016, yaw, 1.2)
    opening = s.close_gripper(60.0, 0.4)
    assert s.is_holding() or opening < 5.0  # a >8 mm detection error closes on air
    s.open_gripper(100.0, 0.3)
    assert s.gripper() == pytest.approx(100.0, abs=3.0) and not s.is_holding()


def test_go_home_and_cube_in_bowl_use_the_taught_or_default_poses(sim):
    s = make(sim, 0)
    s.look(1.2)
    s.go_home(1.5)
    home = POSES.get("home") or DEFAULT_POSES["home"]
    obs = sim.get_joints()
    assert max(abs(obs[j] - home[i]) for i, j in enumerate(JOINTS[:5])) < 1.5
    # checked from home: it visits the check pose and comes back, so the episode still ends at home
    t0 = sim.now()
    assert s.cube_in_bowl() is False
    assert sim.now() - t0 > 2.0
    obs = sim.get_joints()
    assert max(abs(obs[j] - home[i]) for i, j in enumerate(JOINTS[:5])) < 1.5


def test_cube_in_bowl_from_elsewhere_stays_at_the_check_pose(sim):
    s = make(sim, 0)
    s.look(1.2)
    assert s.cube_in_bowl() is False
    check = POSES.get("check") or DEFAULT_POSES["check"]
    obs = sim.get_joints()
    assert max(abs(obs[j] - check[i]) for i, j in enumerate(JOINTS[:5])) < 1.5


def test_log_mark_status_recover_and_telemetry(sim):
    s = make(sim, 0)
    s.mark("detect")
    s.look(1.0)
    s.mark("approach")
    s.log("hello")
    assert s.status()["ok"] is True and s.status()["errors"] == []
    assert s.recover() is True
    tel = s.telemetry()
    assert set(tel["marks"]) == {"detect", "approach"} and tel["marks"]["approach"] > 1.0
    assert any("hello" in line for line in tel["log"])
    assert tel["recoveries"] == 1 and tel["motion_s"] > 2.0
    assert tel["wall_s"] >= tel["motion_s"] - 0.1
    assert 0 < tel["floor_s"] < tel["motion_s"]
    assert "telemetry" not in SKILL_NAMES


class FakeBackend:
    """Just enough RobotBackend to test the safety paths."""

    name, dt = "fake", 0.02

    def __init__(self, clamp_at=None):
        self.q = dict(zip(JOINTS, DEFAULT_POSES["look"]))
        self.t, self.n, self.clamp_at = 0.0, 0, clamp_at

    def get_joints(self):
        return dict(self.q)

    def set_joints(self, target):
        self.n += 1
        self.q, self.t = dict(target), self.t + self.dt
        return dict(self.q)

    def now(self):
        return self.t

    def detect_cube(self):
        return None

    def is_holding(self):
        return False

    def cube_in_bowl(self):
        return False

    def status(self):
        out = {"ok": True, "errors": []}
        if self.clamp_at is not None:
            out["clamped"] = self.n >= self.clamp_at
        return out


class StopAfter:
    def __init__(self, n):
        self.n, self.count = n, 0

    def check(self, target):
        self.count += 1
        if self.count > self.n:
            raise SafetyStop("test stop")


def test_safety_stop_makes_execute_false_then_latches():
    s = Skills(FakeBackend(), K.default(), CFG, POSES, safety=StopAfter(5))
    plan = s.plan([(0.20, 0.05, 0.12, 0.0, 2.0, 0)])
    assert plan.ok
    assert s.execute(plan) is False
    assert s.telemetry()["safety_stop"] is True
    with pytest.raises(SafetyStop):
        s.go_home(1.0)


def test_a_clamped_step_fails_execute_when_the_backend_reports_it():
    s = Skills(FakeBackend(clamp_at=10), K.default(), CFG, POSES)
    plan = s.plan([(0.20, 0.05, 0.12, 0.0, 2.0, 0)])
    assert s.execute(plan) is False
    assert any("clamped" in line for line in s.telemetry()["log"])


def test_unknown_or_refused_plans_are_not_executed():
    s = Skills(FakeBackend(), K.default(), CFG, POSES)
    assert s.execute(PlanResult(ok=False, reason="too_fast", step=0)) is False
    assert s.execute(PlanResult(ok=True, id=999)) is False
    assert s.backend.n == 0  # nothing was sent


def test_the_sim_ignores_poses_taught_on_the_real_arm_by_default(tmp_path):
    taught = dict(CFG, sim=dict(CFG["sim"], use_taught_poses=False))
    assert sim_poses(taught) == {}


def test_a_planned_move_keeps_squeezing_a_held_cube(sim):
    """On a real arm the cube holds the jaws open: the command says 1, the sensor says 30. A plan that starts at
    the sensor value lets go of the squeeze at the very moment the lift begins."""
    skills = make(sim)
    assert skills.move_to(0.20, 0.0, 0.06, 0.0, 2.0)
    skills._last_cmd = [*skills._last_cmd[:5], 1.0]
    held = [float(v) for v in skills._observed()]
    held[5] = 30.0
    skills._observed = lambda: list(held)
    plan = skills.plan([(0.20, 0.0, 0.10, 0.0, 2.0, 1)])
    assert plan.ok, plan
    assert max(float(q[5]) for q in skills._plans[plan.id].q_deg) <= 1.0

    skills._last_cmd = [*skills._last_cmd[:5], 90.0]  # jaws commanded open: what is observed is the truth
    plan = skills.plan([(0.20, 0.0, 0.10, 0.0, 2.0, 1)])
    assert plan.ok and float(skills._plans[plan.id].start_deg[5]) == 30.0
