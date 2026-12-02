"""FK, IK, minimum-jerk timing and the four plan refusals (no robot, no sim backend)."""

from __future__ import annotations

import math

import numpy as np
import pytest

from caap import kinematics as K
from caap.skills import DEFAULT_POSES, load_config

CFG = load_config()
LIMITS = {k: list(v) for k, v in CFG["limits"].items()}
WS = CFG["workspace"]
HOME = DEFAULT_POSES["home"]
LOOK = DEFAULT_POSES["look"]


def plan(waypoints, start=HOME, limits=LIMITS, speed_scale=0.5):
    return K.plan_waypoints(waypoints, start, limits, 120.0, speed_scale, 0.02, workspace=WS)


def test_sigma_is_minimum_jerk():
    assert K.sigma(0.0) == 0.0 and K.sigma(1.0) == pytest.approx(1.0)
    assert K.sigma(0.5) == pytest.approx(0.5)
    xs = np.linspace(0, 1, 50)
    assert np.all(np.diff([K.sigma(u) for u in xs]) >= 0)
    assert K.sigma_dot(0.5) == pytest.approx(1.875)
    assert max(K.sigma_dot(u) for u in xs) <= 1.875 + 1e-9


@pytest.mark.parametrize(
    "target",
    [
        (0.20, 0.00, 0.05, 0.0),
        (0.20, 0.06, 0.015, 20.0),
        (0.25, 0.10, 0.015, -30.0),
        (0.22, -0.08, 0.10, 0.0),
    ],
)
def test_ik_fk_round_trip(target):
    x, y, z, yaw = target
    joints, err = K.ik(x, y, z, yaw, HOME)
    assert err < 1e-3
    fx, fy, fz, fyaw = K.fk(joints)
    assert (fx, fy, fz) == pytest.approx((x, y, z), abs=2e-4)
    assert (fyaw - yaw + 180) % 360 - 180 == pytest.approx(0.0, abs=0.1)
    assert K.default().tilt_deg(joints) == pytest.approx(K.TOP_DOWN_TILT_DEG, abs=0.1)


def test_fk_accepts_dicts_and_sequences():
    as_dict = dict(zip(K.JOINTS, HOME))
    assert K.fk(as_dict) == pytest.approx(K.fk(HOME))
    assert K.fk(HOME[:5]) == pytest.approx(K.fk(HOME))


def test_plan_reaches_the_waypoint_with_min_jerk_timing():
    res, traj = plan(
        [(0.20, 0.05, 0.07, -160.0, 2.0, 0), (0.20, 0.05, 0.02, -160.0, 3.0, 1)], start=LOOK
    )
    assert res.ok, res
    assert res.duration_s == pytest.approx(3.0) and len(traj.q_deg) == 150
    assert traj.seg[0] == 0 and traj.seg[-1] == 1
    end = K.fk(traj.q_deg[-1])
    assert end[:3] == pytest.approx((0.20, 0.05, 0.02), abs=5e-4)
    assert K.fk(traj.q_deg[99])[2] == pytest.approx(0.07, abs=5e-4)  # end of segment 0
    assert traj.q_deg[-1][5] == pytest.approx(0.0)  # closed on the last waypoint
    assert 0 < traj.floor_s <= traj.duration_s


def test_too_fast_plan_is_refused_with_step_and_joint():
    ok = (0.20, 0.05, 0.07, -160.0, 2.0, 0)
    fast = (0.20, 0.05, 0.02, -160.0, 2.1, 0)  # 5 cm down in 0.1 s
    res, traj = plan([ok, fast], start=LOOK)
    assert not res.ok and traj is None
    assert res.reason == "too_fast" and res.step == 1
    assert res.joint in K.JOINTS
    assert "deg/s" in res.detail and "step 1" in res.detail


def test_workspace_refusals():
    below, _ = plan([(0.20, 0.05, 0.005, 0.0, 2.0, 0)], start=LOOK)
    assert below.reason == "workspace" and below.step == 0
    outside, _ = plan([(0.20, 0.05, 0.07, 0.0, 2.0, 0), (0.60, 0.0, 0.07, 0.0, 4.0, 0)], start=LOOK)
    assert outside.reason == "workspace" and outside.step == 1


def test_unreachable_refusal():
    res, _ = plan([(0.34, 0.24, 0.02, 0.0, 6.0, 0)], start=LOOK)  # in the box, 40 cm out
    assert res.reason == "unreachable" and res.step == 0


def test_joint_limit_refusal_names_the_joint():
    tight = dict(LIMITS, wrist_flex=[-20.0, 20.0])
    res, _ = plan([(0.20, 0.05, 0.02, -160.0, 3.0, 0)], start=LOOK, limits=tight)
    assert res.reason == "joint_limit" and res.joint == "wrist_flex"


def test_duration_must_grow_and_waypoints_are_validated():
    res, _ = plan(
        [(0.20, 0.05, 0.07, -160.0, 2.0, 0), (0.20, 0.05, 0.05, -160.0, 2.0, 0)], start=LOOK
    )
    assert res.reason == "too_fast" and res.step == 1
    with pytest.raises(ValueError):
        plan([(0.2, 0.05, 0.07)], start=LOOK)


def test_min_feasible_duration_is_the_speed_floor():
    wps = [(0.20, 0.05, 0.07, -160.0, 1.0, 0), (0.20, 0.05, 0.02, -160.0, 1.0, 0)]
    total, per = K.min_feasible_duration(wps, LOOK, LIMITS, 120.0, 1.0, 0.02, workspace=WS)
    assert total == pytest.approx(sum(per)) and total > 0.3

    def timed(scale):
        return [
            (w[0], w[1], w[2], w[3], t, w[5])
            for w, t in zip(wps, np.cumsum([p * scale for p in per]))
        ]

    assert plan(timed(1.04), start=LOOK, speed_scale=1.0)[0].ok
    assert plan(timed(0.8), start=LOOK, speed_scale=1.0)[0].reason == "too_fast"


def test_joint_map_round_trip():
    jm = K.JointMap(sign=(-1, 1, 1, 1, 1), offset_deg=(3, 0, 0, 0, 0))
    real = np.array([10.0, -20.0, 30.0, 40.0, 50.0, 60.0])
    assert jm.to_real(jm.to_sim(real)) == pytest.approx(real)
    assert math.degrees(jm.to_sim(real)[0]) == pytest.approx(-7.0)


def test_gripper_speed_is_limited_and_named():
    start, _ = K.ik(0.20, 0.05, 0.07, 0.0, HOME)  # a top-down pose; the arm then stays put
    x, y, z, yaw = K.fk(start)
    stay = plan([(x, y, z, yaw, 0.1, 1)], start=start)[0]  # close from 100 to 0 in 0.1 s
    assert stay.reason == "too_fast" and stay.joint == "gripper" and "%/s" in stay.detail
    assert plan([(x, y, z, yaw, 0.6, 1)], start=start)[0].ok


def test_yaw_period_picks_the_equivalent_yaw_with_the_least_wrist_roll():
    wp = [(0.20, 0.05, 0.07, 10.0, 2.0, 0)]
    literal = plan(wp, start=LOOK)[0]  # the jaws would have to flip by about 170 degrees
    assert literal.reason == "too_fast" and literal.joint == "wrist_roll"
    args = (LOOK, LIMITS, 120.0, 0.5, 0.02)
    res, traj = K.plan_waypoints(wp, *args, workspace=WS, yaw_period_deg=90.0)
    assert res.ok, res
    assert abs(traj.q_deg[-1][4] - LOOK[4]) < 60.0
    # regression: the nearest yaw turn needed a roll of -152.3 degrees, just past the limit
    far_left = [(0.167, 0.101, 0.07, -26.9, 2.0, 0)]
    assert K.plan_waypoints(far_left, *args, workspace=WS, yaw_period_deg=90.0)[0].ok
