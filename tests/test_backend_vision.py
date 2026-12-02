"""RealBackend with the vision detector and the bowl check, on synthetic camera frames.

The real quackd adapter runs over its in-memory follower; the wrist camera is a fake object that
returns frames rendered by tests/test_perception.py's Scene. No hardware."""

from __future__ import annotations

import math
import shutil

import cv2
import numpy as np
import pytest
from robot_fakes import START, FakeWristCamera, make_backend
from test_perception import BOWL, H_TRUE, RED, Scene

from caap import paths
from caap.backend_real import save_pose, save_yaml_keys
from caap.perception import save_image

CHECK = dict(START, shoulder_pan=12.0)


@pytest.fixture
def rig():
    made = []

    def build(follower=None, **kw):
        backend, f, keys, clock = make_backend(follower, **kw)
        made.append(backend)
        return backend, f

    yield build
    for backend in made:
        backend.close(rest=False)


@pytest.fixture
def world(tmp_path):
    """A config dir with LOOK and CHECK taught, an empty-table frame, an empty-bowl frame and the
    homography: everything vision needs. ``world.camera`` serves frames of ``world.scene``."""

    class World:
        pass

    w = World()
    w.cfg = tmp_path / "config"
    shutil.copytree(paths.config_dir(), w.cfg)
    w.scene = Scene(seed=21)
    save_pose("look", START, w.cfg)
    save_pose("check", CHECK, w.cfg)
    save_image(w.cfg / "calib" / "background.png", w.scene.background())
    save_image(w.cfg / "calib" / "bowl_empty.png", Scene(seed=22).background())
    save_yaml_keys(
        w.cfg / "camera.yaml",
        {
            "homography": H_TRUE.tolist(),
            "background": "calib/background.png",
            "roi": [60, 60, 580, 400],
            "bowl_background": "calib/bowl_empty.png",
            "bowl_roi": BOWL,
            "calibration": {"model": "affine", "spots": 5, "loo_max_mm": 3.2},
            "fixed_cube_xy": [0.18, 0.05],
        },
    )
    w.camera = FakeWristCamera(frame=w.scene.frame(None))
    return w


def connect(rig, world, **kw):
    backend, follower = rig(config_dir=world.cfg, camera_objects={"wrist": world.camera}, **kw)
    backend.connect(camera=True)
    return backend, follower


# ---------------------------------------------------------------------- which detector is active
def test_vision_is_active_only_when_calib_bg_and_calib_spots_are_both_done(rig, world):
    backend, _ = connect(rig, world)
    assert backend.perception_mode() == "vision"
    status = backend.status()
    assert status["perception"] == "vision (affine, leave-one-out max 3.2 mm over 5 spots)"
    assert status["perception_why"] == "calib bg and calib spots are both done"
    assert status["bowl_check"] == "calibrated"


def test_a_half_calibrated_vision_never_replaces_the_fixed_spot(rig, world):
    # calib spots done, calib bg never run: the homography alone must not take over
    save_yaml_keys(world.cfg / "camera.yaml", {"background": None})
    backend, _ = connect(rig, world)
    assert backend.perception_mode() == "fixed"
    assert backend.status()["perception"] == "fixed spot (no vision)"
    why = backend.status()["perception_why"]
    assert "calib bg (MISSING)" in why and "calib spots (done)" in why and "fixed spot is used" in why
    det = backend.detect_cube()
    assert (det.x, det.y, det.conf) == (0.18, 0.05, 0.5)


def test_calib_bg_without_calib_spots_also_keeps_the_fixed_spot(rig, world):
    save_yaml_keys(world.cfg / "camera.yaml", {"homography": None})
    backend, _ = connect(rig, world)
    assert backend.perception_mode() == "fixed"
    assert "calib spots (MISSING)" in backend.status()["perception_why"]
    assert backend.detect_cube().conf == 0.5


def test_a_background_file_that_is_gone_counts_as_missing(rig, world):
    (world.cfg / "calib" / "background.png").unlink()
    backend, _ = connect(rig, world)
    assert backend.perception_mode() == "fixed"
    assert "calib bg (MISSING)" in backend.perception_why()


def test_nothing_calibrated_and_no_fixed_spot_detects_nothing_and_says_so(rig, world):
    save_yaml_keys(world.cfg / "camera.yaml", {"homography": None, "background": None, "fixed_cube_xy": None})
    backend, _ = connect(rig, world)
    assert backend.perception_mode() == "none"
    assert backend.status()["perception"].startswith("none")
    assert "no fixed spot is taught" in backend.perception_why()
    assert backend.detect_cube() is None and "no fixed spot" in backend.detect_note


# --------------------------------------------------------------------------------- vision detect
def test_vision_detects_the_cube_at_the_look_pose(rig, world):
    backend, _ = connect(rig, world)
    world.camera.frame = world.scene.frame((0.20, 0.03, 15.0))
    det = backend.detect_cube()
    assert det is not None and math.hypot(det.x - 0.20, det.y - 0.03) < 0.003
    assert abs(((det.yaw_deg - 15.0) + 45.0) % 90.0 - 45.0) < 3.0 and det.conf > 0.7
    assert backend.last_look_frame is not None
    assert backend.refine_cube(0.05) == det, "refine is the open-loop estimate"
    assert max(world.camera.max_ages) == 150, "frames must be younger than camera.stale_after_s"


def test_vision_is_valid_only_at_the_look_pose(rig, world):
    backend, _ = connect(rig, world)
    world.camera.frame = world.scene.frame((0.20, 0.03, 0.0))
    backend.move_joints(dict(START, shoulder_pan=25.0))
    assert backend.detect_cube() is None and "not at the LOOK pose" in backend.detect_note
    backend.move_joints(START)
    assert backend.detect_cube() is not None


def test_no_cube_is_none_and_never_the_fixed_spot(rig, world):
    backend, _ = connect(rig, world)
    world.camera.frame = world.scene.frame(None)
    assert backend.detect_cube() is None
    assert "no cube found" in backend.detect_note
    assert backend.refine_cube(0.05) is None


def test_vision_needs_the_camera_and_a_fresh_frame(rig, world):
    backend, _ = rig(config_dir=world.cfg, camera_objects={"wrist": world.camera})
    backend.connect()  # no camera asked for
    assert backend.detect_cube() is None and "camera is not open" in backend.detect_note
    backend.close(rest=False)
    backend2, _ = connect(rig, world)
    world.camera.frame = world.scene.frame((0.2, 0.0, 0.0))
    world.camera.stale = True
    assert backend2.detect_cube() is None and "no fresh camera frame" in backend2.detect_note
    world.camera.stale = False
    assert backend2.detect_cube() is not None


def test_a_background_of_another_size_is_reported_not_raised(rig, world):
    backend, _ = connect(rig, world)
    world.camera.frame = np.zeros((240, 320, 3), np.uint8)
    assert backend.detect_cube() is None and "calib bg" in backend.detect_note


# ---------------------------------------------------------------------------------- the bowl check
def _with_cube_in_bowl(scene: Scene) -> np.ndarray:
    frame = scene.frame(None)
    cv2.rectangle(frame, (280, 200), (360, 280), RED, -1)  # 80 px: about 4 percent of the bowl region
    return frame


def test_the_bowl_check_sees_the_cube_at_the_check_pose(rig, world):
    backend, _ = connect(rig, world)
    backend.move_joints(CHECK)
    world.camera.frame = _with_cube_in_bowl(world.scene)
    assert backend.cube_in_bowl() is True and backend.bowl_fraction > 0.04
    assert backend.last_check_frame is not None
    world.camera.frame = world.scene.frame(None)
    assert backend.cube_in_bowl() is False and backend.bowl_fraction < 0.01


def test_the_bowl_check_is_false_when_it_cannot_tell(rig, world):
    backend, _ = connect(rig, world)
    world.camera.frame = _with_cube_in_bowl(world.scene)
    assert backend.cube_in_bowl() is False and "not at the CHECK pose" in backend.bowl_note
    backend.move_joints(CHECK)
    world.camera.stale = True
    assert backend.cube_in_bowl() is False and "no fresh camera frame" in backend.bowl_note
    world.camera.stale = False
    assert backend.cube_in_bowl() is True


def test_the_bowl_check_without_an_empty_bowl_frame_says_to_run_calib_bg(rig, world):
    save_yaml_keys(world.cfg / "camera.yaml", {"bowl_background": None, "bowl_roi": None})
    backend, _ = connect(rig, world)
    backend.move_joints(CHECK)
    world.camera.frame = _with_cube_in_bowl(world.scene)
    assert backend.cube_in_bowl() is False and "run caap calib bg" in backend.bowl_note
    text = backend.status()["bowl_check"]
    assert text.startswith("no empty-bowl frame") and "inferred from the grip history" in text


def test_the_bowl_check_needs_an_open_camera(rig, world):
    backend, _ = rig(config_dir=world.cfg, camera_objects={"wrist": world.camera})
    backend.connect()
    backend.move_joints(CHECK)
    assert backend.cube_in_bowl() is False and "camera is not open" in backend.bowl_note


def test_the_bowl_check_works_in_fixed_spot_mode_too(rig, world):
    save_yaml_keys(world.cfg / "camera.yaml", {"homography": None})  # vision off, bowl reference kept
    backend, _ = connect(rig, world)
    assert backend.perception_mode() == "fixed"
    backend.move_joints(CHECK)
    world.camera.frame = _with_cube_in_bowl(world.scene)
    assert backend.cube_in_bowl() is True


# ------------------------------------------------- the camera decides when it can, the history otherwise
def test_the_camera_verdict_wins_over_the_grip_history(rig, world):
    from caap.events import Notice

    events: list = []
    backend, _ = connect(rig, world, events=events)
    backend._held_seen = True  # the history says: held, then released over the bowl
    backend.move_joints(CHECK)
    world.camera.frame = world.scene.frame(None)  # but the camera sees an empty bowl
    assert backend.cube_in_bowl() is False
    assert not [e for e in events if isinstance(e, Notice) and "grip history" in e.message]
    world.camera.frame = _with_cube_in_bowl(world.scene)
    assert backend.cube_in_bowl() is True


def test_the_history_takes_over_when_the_camera_cannot_tell_and_says_why(rig, world, monkeypatch):
    from caap.events import Notice

    events: list = []
    backend, _ = connect(rig, world, events=events)
    backend._held_seen = True
    backend._release_xy = (0.22, -0.08)
    monkeypatch.setattr(type(backend), "taught_bowl_xy", lambda self: (0.22, -0.08))
    world.camera.stale = True  # the bowl frame exists but the camera has nothing fresh
    backend.move_joints(CHECK)
    assert backend.cube_in_bowl() is True, "released over the bowl: the history says yes"
    assert "no fresh camera frame" in backend.bowl_note
    said = [e for e in events if isinstance(e, Notice) and "inferred from the grip history" in e.message]
    assert len(said) == 1 and "no fresh camera frame" in said[0].message
    backend.cube_in_bowl()
    assert len([e for e in events if isinstance(e, Notice) and "grip history" in e.message]) == 1, "once"


def test_without_an_empty_bowl_frame_the_history_decides(rig, world, monkeypatch):
    save_yaml_keys(world.cfg / "camera.yaml", {"bowl_background": None, "bowl_roi": None})
    backend, _ = connect(rig, world)
    backend._held_seen = True
    backend._release_xy = (0.22, -0.08)
    monkeypatch.setattr(type(backend), "taught_bowl_xy", lambda self: (0.22, -0.08))
    assert backend.cube_in_bowl() is True and "run caap calib bg" in backend.bowl_note


def test_the_bowl_threshold_comes_from_camera_yaml(rig, world):
    save_yaml_keys(world.cfg / "camera.yaml", {"bowl_min_fraction": 0.5})
    backend, _ = connect(rig, world)
    backend.move_joints(CHECK)
    world.camera.frame = _with_cube_in_bowl(world.scene)
    assert backend.cube_in_bowl() is False, "a cube covers far less than half the bowl region"
    assert backend.bowl_fraction > 0.01
