"""Taught poses, the bowl position, the fixed cube spot and the YAML patching behind them.
RealBackend over the REAL quackd adapter and its in-memory follower; no hardware."""

from __future__ import annotations

import shutil

import pytest
import yaml
from robot_fakes import REST, START, make_backend

from caap import paths
from caap.backend_real import (
    HardwareError,
    load_poses,
    patch_yaml_text,
    require_taught_poses,
    save_pose,
    save_yaml_keys,
)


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


@pytest.fixture
def cfg(tmp_path):
    shutil.copytree(paths.config_dir(), tmp_path / "config")
    return tmp_path / "config"


# ------------------------------------------------------------------------------- yaml patching
def test_patch_yaml_text_replaces_a_block_and_keeps_comments_and_neighbours():
    text = (
        "# top\nhome: null  # first\nlook:   # the look pose\n  shoulder_pan: 1.0\n  gripper: 5.0\n"
        "bowl: [1, 2]\n"
    )
    out = patch_yaml_text(text, "look", {"shoulder_pan": 2.5, "gripper": 7.0}, block=True)
    assert out == (
        "# top\nhome: null  # first\nlook:   # the look pose\n  shoulder_pan: 2.5\n  gripper: 7.0\n"
        "bowl: [1, 2]\n"
    )
    assert "look:\n  a: 1\nbowl" in patch_yaml_text("look: [1, 2]\nbowl: [1, 2]\n", "look", {"a": 1}, block=True)
    assert patch_yaml_text("look:\n  a: 1\n  b: 2\nbowl: 3\n", "look", [1.5, 2.5]) == "look: [1.5, 2.5]\nbowl: 3\n"
    assert patch_yaml_text("a: 1\n", "b", [0.1, 0.2]).endswith("b: [0.1, 0.2]\n")
    assert "\r" not in patch_yaml_text("a: 1\r\nb: 2\r\n", "a", 3)


def test_save_yaml_keys_patches_camera_yaml_in_place(tmp_path):
    path = tmp_path / "camera.yaml"
    path.write_text(
        "# Written by calib\nhomography: null       # 3x3\nbackground: null\nroi: null  # [u0, v0, u1, v1]\n",
        encoding="utf-8",
    )
    save_yaml_keys(
        path,
        {"fixed_cube_xy": [0.2013, 0.0412], "roi": [10, 20, 600, 400], "affine": [[1.0, 0.0, 0.5], [0.0, 1.0, 0.1]]},
    )
    text = path.read_text(encoding="utf-8")
    data = yaml.safe_load(text)
    assert data["fixed_cube_xy"] == [0.2013, 0.0412] and data["roi"] == [10, 20, 600, 400]
    assert data["affine"] == [[1.0, 0.0, 0.5], [0.0, 1.0, 0.1]] and data["homography"] is None
    assert "# Written by calib" in text and "# 3x3" in text and "# [u0, v0, u1, v1]" in text
    assert not list(tmp_path.glob("*.tmp"))


def test_save_pose_replaces_a_block_written_by_another_writer(tmp_path):
    path = tmp_path / "poses.yaml"
    path.write_text(
        "look:\n  shoulder_pan: 1.0\n  shoulder_lift: 2.0\n  elbow_flex: 3.0\n  wrist_flex: 4.0\n"
        "  wrist_roll: 5.0\n  gripper: 6.0\nbowl: null\n",
        encoding="utf-8",
    )
    save_pose("look", START, tmp_path)
    save_pose("home", REST, tmp_path)
    poses = load_poses(tmp_path)
    assert poses["look"] == START and poses["home"] == REST and poses["bowl"] is None
    assert path.read_text(encoding="utf-8").count("look:") == 1


# --------------------------------------------------------------- taught poses, bowl, fixed spot
def test_require_taught_poses_names_the_exact_commands(tmp_path):
    save_pose("home", START, tmp_path)
    with pytest.raises(HardwareError) as e:
        require_taught_poses(("home", "look", "bowl", "check"), config_dir=tmp_path)
    message = str(e.value)
    assert e.value.exit_code == 2
    assert "caap robot teach --name look" in message and "caap robot teach --name bowl" in message
    assert "caap robot teach --name check" in message and "--name home" not in message
    assert require_taught_poses(("home",), config_dir=tmp_path) == {"home": START}


def test_backend_require_taught_poses_rereads_the_file(rig, cfg):
    backend, *_ = rig(config_dir=cfg)
    with pytest.raises(HardwareError):
        backend.require_taught_poses()
    for name in ("home", "look", "bowl", "check"):
        save_pose(name, START, cfg)  # taught by another process meanwhile
    assert set(backend.require_taught_poses()) == {"home", "look", "bowl", "check"}


def test_taught_bowl_xy_is_forward_kinematics_of_the_bowl_pose(rig, cfg, monkeypatch):
    backend, *_ = rig(config_dir=cfg)
    with pytest.raises(HardwareError) as e:
        backend.taught_bowl_xy()
    assert "caap robot teach --name bowl" in str(e.value)
    save_pose("bowl", dict(START, shoulder_pan=25.0), cfg)
    seen = {}

    def fake_tcp(joints):
        seen.update(joints)
        return (0.21234567, -0.0812345, 0.1, 0.0)

    monkeypatch.setattr("caap.backend_real.tcp_pose", fake_tcp)
    assert backend.taught_bowl_xy() == (0.2123, -0.0812)
    assert seen["shoulder_pan"] == 25.0
    monkeypatch.setattr("caap.backend_real.tcp_pose", lambda joints: None)
    with pytest.raises(HardwareError):
        backend.taught_bowl_xy()


def test_tcp_pose_uses_the_real_kinematics():
    from caap.backend_real import tcp_pose

    tcp = tcp_pose(
        {"shoulder_pan": 0.0, "shoulder_lift": -60.0, "elbow_flex": 25.0, "wrist_flex": 85.0, "wrist_roll": -75.0, "gripper": 100.0}
    )
    assert tcp is not None and all(isinstance(v, float) for v in tcp)
    assert tcp[0] > 0.0  # in front of the base


def _camera(cfg, text):
    (cfg / "camera.yaml").write_text(text, encoding="utf-8")
    save_pose("look", START, cfg)


def test_fixed_spot_is_detected_only_at_the_look_pose_with_conf_half(rig, cfg):
    _camera(cfg, "homography: null\nbackground: null\nfixed_cube_xy: [0.2, 0.05]\n")
    backend, follower, *_ = rig(config_dir=cfg)
    backend.connect()
    assert backend.perception_mode() == "fixed"
    det = backend.detect_cube()  # the follower starts at the LOOK pose (START)
    assert (det.x, det.y, det.yaw_deg, det.conf) == (0.2, 0.05, 0.0, 0.5) and det.u is None
    assert backend.refine_cube(0.05) == det, "refine is the open-loop estimate"
    backend.move_joints(dict(START, shoulder_pan=30.0))
    assert backend.detect_cube() is None, "valid only at the LOOK pose"
    backend.move_joints(START)
    assert backend.detect_cube() == det


def test_the_fixed_spot_yaw_can_be_edited(rig, cfg):
    _camera(cfg, "fixed_cube_xy: [0.2, 0.05]\nfixed_cube_yaw_deg: 12.0\n")
    backend, *_ = rig(config_dir=cfg)
    backend.connect()
    assert backend.detect_cube().yaw_deg == 12.0


def test_no_taught_look_pose_means_no_detection(rig, cfg):
    (cfg / "camera.yaml").write_text("fixed_cube_xy: [0.2, 0.05]\n", encoding="utf-8")
    backend, *_ = rig(config_dir=cfg)
    backend.connect()
    assert backend.detect_cube() is None


def test_status_says_what_detects_the_cube(rig, cfg, tmp_path):
    _camera(cfg, "fixed_cube_xy: [0.2, 0.05]\n")
    backend, *_ = rig(config_dir=cfg)
    backend.connect()
    assert backend.status()["perception"] == "fixed spot (no vision)"
    backend.close(rest=False)
    other = tmp_path / "other"
    shutil.copytree(paths.config_dir(), other)
    save_pose("look", START, other)
    backend2, *_ = rig(config_dir=other)
    backend2.connect()
    assert backend2.status()["perception"].startswith("none")
    assert backend2.detect_cube() is None


def test_vision_takes_over_once_the_affine_map_exists(rig, cfg):
    _camera(
        cfg,
        "fixed_cube_xy: [0.2, 0.05]\naffine: [[0.0003, 0.0, 0.1], [0.0, 0.0003, -0.1]]\n"
        "calibration: {residual_mm: 2.5}\n",
    )
    backend, *_ = rig(config_dir=cfg)
    assert backend.perception_mode() == "vision"
    assert backend.perception_text() == "vision (affine, residual 2.5 mm)"
