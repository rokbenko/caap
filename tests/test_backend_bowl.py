"""cube_in_bowl() on the real arm: inferred from the grip history (held, then released over the bowl).
RealBackend over the REAL quackd adapter and its in-memory follower; no hardware, no camera."""

from __future__ import annotations

import shutil

import pytest
from robot_fakes import START, make_backend, make_follower

from caap import paths
from caap.backend_real import gripper_holding, save_pose
from caap.events import Notice

OBJECT_AT = {"shoulder_pan": 0.0, "shoulder_lift": -80.0, "elbow_flex": 80.0}


@pytest.fixture
def cfg(tmp_path):
    shutil.copytree(paths.config_dir(), tmp_path / "config")
    return tmp_path / "config"


@pytest.fixture
def rig():
    made = []

    def build(**kw):
        backend, follower, keys, clock = make_backend(**kw)
        made.append(backend)
        return backend, follower, keys, clock

    yield build
    for backend in made:
        backend.close(rest=False)


def grasp(backend):
    for _ in range(8):  # open wide first: the fake's jaws only stop on an object when closing past it
        backend.set_joints(dict(START, gripper=90.0))
    for _ in range(12):
        backend.set_joints(dict(START, gripper=0.0))
    assert backend.is_holding() is True


def release(backend):
    for _ in range(30):
        backend.set_joints(dict(START, gripper=90.0))


def test_gripper_holding_needs_a_closed_command_and_a_stopped_lagging_jaw():
    assert gripper_holding(opening=30.0, goal=5.0)  # commanded shut, stopped on something
    assert not gripper_holding(opening=5.0, goal=5.0)  # closed on nothing
    assert not gripper_holding(opening=30.0, goal=60.0)  # commanded open
    assert not gripper_holding(opening=95.0, goal=5.0)  # still wide open
    assert not gripper_holding(opening=3.0, goal=0.0)  # fully shut


def test_without_a_grasp_the_cube_is_not_in_the_bowl_and_the_notice_comes_once(rig, cfg):
    events: list = []
    backend, *_ = rig(config_dir=cfg, events=events)
    save_pose("bowl", START, cfg)
    backend.connect()
    assert backend.cube_in_bowl() is False
    assert backend.cube_in_bowl() is False
    said = [e for e in events if isinstance(e, Notice) and "inferred from the grip history" in e.message]
    assert len(said) == 1 and "y/n" in said[0].message


def test_held_then_released_over_the_taught_bowl_counts(rig, cfg):
    backend, *_ = rig(follower=make_follower(object_at=OBJECT_AT), config_dir=cfg)
    save_pose("bowl", START, cfg)  # the arm stays at START in this test: that spot IS the bowl
    backend.connect()
    backend.reset(seed=1)
    grasp(backend)
    assert backend.cube_in_bowl() is False, "still carrying it: not in the bowl yet"
    release(backend)
    assert backend.cube_in_bowl() is True


def test_released_far_from_the_bowl_does_not_count(rig, cfg):
    backend, *_ = rig(follower=make_follower(object_at=OBJECT_AT), config_dir=cfg)
    save_pose("bowl", dict(START, shoulder_pan=40.0), cfg)  # the bowl is somewhere else
    backend.connect()
    backend.reset(seed=1)
    grasp(backend)
    release(backend)
    assert backend.cube_in_bowl() is False


def test_a_new_trial_forgets_the_last_release(rig, cfg):
    backend, *_ = rig(follower=make_follower(object_at=OBJECT_AT), config_dir=cfg)
    save_pose("bowl", START, cfg)
    backend.connect()
    backend.reset(seed=1)
    grasp(backend)
    release(backend)
    assert backend.cube_in_bowl() is True
    backend.reset(seed=2)
    assert backend.cube_in_bowl() is False


def test_a_cube_lost_on_the_way_is_not_counted_when_the_jaws_open_later(rig, cfg):
    backend, *_ = rig(config_dir=cfg)
    save_pose("bowl", START, cfg)
    backend.connect()
    backend.reset(seed=1)
    carry = {"gripper": 5.0}
    held = {"gripper": 30.0}  # the jaws stopped on the cube
    for _ in range(5):
        backend._track_grip(carry, held)
    assert backend._held_seen and backend._holding_prev
    for _ in range(5):  # the cube slipped out: the jaws now close on nothing
        backend._track_grip(carry, {"gripper": 5.0})
    backend._track_grip({"gripper": 40.0}, {"gripper": 12.0})  # the jaws open over the bowl
    assert backend._release_xy is None
    assert backend.cube_in_bowl() is False


def test_the_release_point_is_where_the_jaws_started_to_open(rig, cfg, monkeypatch):
    backend, *_ = rig(config_dir=cfg)
    save_pose("bowl", START, cfg)
    backend.connect()
    backend.reset(seed=1)
    monkeypatch.setattr("caap.backend_real.tcp_pose", lambda joints: (0.2, -0.08, 0.1, 0.0))
    for _ in range(3):
        backend._track_grip({"gripper": 5.0}, {"gripper": 30.0})
    assert backend._release_xy is None, "carrying: no release yet"
    monkeypatch.setattr("caap.backend_real.tcp_pose", lambda joints: (0.25, 0.1, 0.1, 0.0))
    backend._track_grip({"gripper": 26.0}, {"gripper": 30.0})  # the goal rose past 25: opening
    assert backend._release_xy == (0.25, 0.1)
    monkeypatch.setattr("caap.backend_real.tcp_pose", lambda joints: (0.9, 0.9, 0.1, 0.0))
    backend._track_grip({"gripper": 60.0}, {"gripper": 45.0})  # later ticks do not move the point
    assert backend._release_xy == (0.25, 0.1)


def test_bad_input_to_the_tracker_never_raises(rig, cfg):
    backend, *_ = rig(config_dir=cfg)
    backend._track_grip({}, {})
    backend._track_grip({"gripper": "x"}, {"gripper": None})
    backend._track_grip({"gripper": 1.0}, None)
    assert backend.cube_in_bowl() is False
