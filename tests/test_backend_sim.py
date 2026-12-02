"""SimBackend: determinism, servo lag, geometric grasp, detection, rendering."""

from __future__ import annotations

import numpy as np
import pytest

from caap import kinematics as K
from caap.backend_base import RobotBackend
from caap.backend_sim import SimBackend
from caap.skills import DEFAULT_POSES, load_config

LOOK = dict(zip(K.JOINTS, DEFAULT_POSES["look"]))
HOME = dict(zip(K.JOINTS, DEFAULT_POSES["home"]))


@pytest.fixture(scope="module")
def sim():
    backend = SimBackend()
    yield backend
    backend.close()


def settle(sim, target, ticks=150):
    for _ in range(ticks):
        sim.set_joints(target)


def move_tcp(sim, x, y, z, yaw, ticks=200):
    seed = np.array([sim.get_joints()[j] for j in K.JOINTS])
    joints, err = K.ik(x, y, z, yaw, seed)
    assert err < 1e-3
    settle(sim, dict(zip(K.JOINTS, joints), gripper=sim.get_joints()["gripper"]), ticks)


def test_implements_the_backend_protocol(sim):
    assert isinstance(sim, RobotBackend) and sim.name == "sim" and sim.dt == 0.02


def test_reset_is_deterministic_per_seed_and_inside_the_spawn_region(sim):
    a = sim.reset(7)
    b = sim.reset(7)
    c = sim.reset(8)
    assert a == b and a.cube_xy != c.cube_xy
    xmin, xmax, ymin, ymax = a.spawn_region
    for seed in range(20):
        x, y = sim.reset(seed).cube_xy
        assert xmin <= x <= xmax and ymin <= y <= ymax
    assert sim.reset(3).bowl_xy == tuple(load_config()["scene"]["bowl_xy"])
    home = sim.get_joints()
    assert home["gripper"] == pytest.approx(HOME["gripper"], abs=0.5)
    assert home["shoulder_lift"] == pytest.approx(HOME["shoulder_lift"], abs=0.1)


def test_servo_lag_is_first_order(sim):
    sim.reset(0)
    start = sim.get_joints()["shoulder_pan"]
    target = dict(sim.get_joints(), shoulder_pan=start + 20.0)
    obs = [sim.set_joints(target)["shoulder_pan"] - start for _ in range(50)]
    # tau 0.08 s: roughly 63% of the step after 4 ticks (0.08 s), converged after 1 s
    assert 8.0 < obs[3] < 16.0
    assert obs[-1] == pytest.approx(20.0, abs=0.3)
    assert sim.now() == pytest.approx(50 * 0.02)


def test_detect_cube_only_at_the_look_pose(sim):
    sim.reset(5)
    assert sim.detect_cube() is None  # at home
    settle(sim, LOOK)
    det = sim.detect_cube()
    truth = sim.truth()["cube_xyz"]
    assert det is not None and np.hypot(det.x - truth[0], det.y - truth[1]) < 0.02
    assert -45.0 <= det.yaw_deg < 45.0 and det.u is not None
    # refine_cube is never better than detect_cube (the real camera rides on the arm)
    assert sim.refine_cube(0.05) == det


def test_detection_is_reproducible_per_seed(sim):
    sim.reset(11)
    settle(sim, LOOK)
    first = sim.detect_cube()
    sim.reset(11)
    settle(sim, LOOK)
    assert sim.detect_cube() == first


def test_geometric_grasp_attaches_and_releases(sim):
    sim.reset(2)
    x, y, _ = sim.truth()["cube_xyz"]
    yaw = sim.truth()["cube_yaw_deg"]
    settle(sim, dict(sim.get_joints(), gripper=100.0), 30)
    move_tcp(sim, x, y, 0.07, yaw)
    move_tcp(sim, x, y, 0.016, yaw)
    assert not sim.is_holding()
    settle(sim, dict(sim.get_joints(), gripper=0.0), 40)  # close on the cube
    assert sim.is_holding() and sim.truth()["attached"]
    hold = sim.get_joints()["gripper"]
    assert hold == pytest.approx(sim.truth()["hold_pct"], abs=2.0)  # the jaws stop on the cube
    move_tcp(sim, x, y, 0.08, yaw)
    assert sim.truth()["cube_xyz"][2] > 0.05  # it came along
    settle(sim, dict(sim.get_joints(), gripper=100.0), 80)  # open: release
    assert not sim.is_holding()
    assert sim.truth()["cube_xyz"][2] == pytest.approx(0.015, abs=0.003)  # fell back to the table


def test_a_miss_closes_on_nothing(sim):
    sim.reset(4)
    x, y, _ = sim.truth()["cube_xyz"]
    settle(sim, dict(sim.get_joints(), gripper=100.0), 30)
    move_tcp(sim, x + 0.03, y, 0.016, sim.truth()["cube_yaw_deg"])  # 3 cm off the cube
    settle(sim, dict(sim.get_joints(), gripper=0.0), 40)
    assert not sim.is_holding() and sim.get_joints()["gripper"] < 5.0


def test_a_released_cube_rests_in_the_bowl(sim):
    sim.reset(6)
    x, y, _ = sim.truth()["cube_xyz"]
    yaw = sim.truth()["cube_yaw_deg"]
    settle(sim, dict(sim.get_joints(), gripper=100.0), 30)
    move_tcp(sim, x, y, 0.07, yaw)
    move_tcp(sim, x, y, 0.016, yaw)
    settle(sim, dict(sim.get_joints(), gripper=0.0), 40)
    assert sim.is_holding() and not sim.cube_in_bowl()
    bx, by = sim.bowl_xy
    move_tcp(sim, x, y, 0.09, yaw)
    move_tcp(sim, bx, by, 0.09, yaw, 300)
    move_tcp(sim, bx, by, 0.07, yaw)
    settle(sim, dict(sim.get_joints(), gripper=100.0), 150)
    cube = sim.truth()["cube_xyz"]
    assert sim.cube_in_bowl() and 0.015 < cube[2] < 0.03  # resting on the bowl floor


def test_capture_never_raises(sim):
    sim.reset(1)
    frame = sim.capture()
    assert frame is None or (frame.shape == (480, 640, 3) and frame.dtype == np.uint8)


def test_status(sim):
    sim.reset(1)
    st = sim.status()
    assert st["ok"] is True and st["errors"] == [] and "track_err_deg" in st
