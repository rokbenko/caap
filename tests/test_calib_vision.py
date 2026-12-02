"""`caap calib bg` and `caap calib spots` through the CLI: synthetic camera frames, the real quackd
adapter over its in-memory follower, forward kinematics replaced by the scene's ground truth plus a
little noise. No hardware."""

from __future__ import annotations

import json
import math
import shutil

import cv2
import numpy as np
import pytest
import yaml
from robot_fakes import START, FakeWristCamera, Keys, make_backend, make_follower
from test_perception import H_TRUE, PENTAGON, RED, Scene, table_to_px
from test_robot_cmds import ScriptedKeys, results
from typer.testing import CliRunner

from caap import paths
from caap.backend_real import save_pose, save_yaml_keys
from caap.cli import app
from caap.commands import robot_cmds
from caap.perception import load_image, save_image
from caap.safety import VK_SPACE

runner = CliRunner()
LOOK = dict(START, shoulder_pan=10.0)
CHECK = dict(START, shoulder_pan=25.0)
NOISE = [(0.0005, -0.0003), (-0.0004, 0.0006), (0.0003, 0.0004), (-0.0006, -0.0002), (0.0002, -0.0005)]


class World:
    """The scene, the cameras and the hidden truth of where the cube is."""

    def __init__(self, tmp_path, monkeypatch):
        shutil.copytree(paths.config_dir(), tmp_path / "config")
        self.cfg = tmp_path / "config"
        self.scene = Scene(seed=31)
        self.follower = make_follower()
        self.keys = Keys()
        self.cube: tuple[float, float, float] | None = None
        self.in_bowl = False
        self.fk_noise = list(NOISE)
        self.fk_calls = 0
        self.spot = -1
        self.camera = FakeWristCamera()
        self.camera.read_latest = self._read_latest  # type: ignore[method-assign]
        self.backends: list = []
        save_pose("look", LOOK, self.cfg)
        save_pose("check", CHECK, self.cfg)
        self.monkeypatch = monkeypatch
        monkeypatch.setattr(robot_cmds, "_make_backend", self._factory)
        monkeypatch.setattr("caap.backend_real.tcp_pose", self._fk)
        self.script([])

    # -- the fakes ----------------------------------------------------------------------------
    def _read_latest(self, max_age_ms: int = 500):
        self.camera.max_ages.append(max_age_ms)
        at_check = abs(self.follower.positions["shoulder_pan"] - CHECK["shoulder_pan"]) < 3.0
        if at_check:
            frame = self.scene.frame(None)
            if self.in_bowl:
                cv2.rectangle(frame, (280, 200), (360, 280), RED, -1)  # 80 px: 4 percent of the default bowl region
            return frame
        return self.scene.frame(self.cube)

    def _factory(self, opts, out, *, speed_scale=None):
        backend, _, _, _ = make_backend(
            self.follower,
            config_dir=opts.config_dir,
            keys=self.keys,
            publish=out.event,
            speed_scale=speed_scale,
            camera_objects={"wrist": self.camera},
        )
        self.backends.append(backend)
        return backend

    def _fk(self, joints):
        if self.cube is None:
            return (0.2, 0.0, 0.016, 0.0)
        dx, dy = self.fk_noise[self.spot % len(self.fk_noise)] if self.spot >= 0 else (0.0, 0.0)
        self.fk_calls += 1
        return (self.cube[0] + dx, self.cube[1] + dy, 0.016, 0.0)

    def script(self, keys, lines=()):
        self.monkeypatch.setattr(robot_cmds, "_keyboard", lambda: ScriptedKeys(keys, lines))

    def place(self, index: int):
        def put():
            x, y = PENTAGON[index]
            self.cube = (x, y, 10.0 * index)
            self.spot = index

        return put

    def spot_script(self, n: int = 5):
        keys = []
        for i in range(n):
            keys += [self.place(i), "\n", "+", "\n"]
        return keys

    def invoke(self, *argv, json_out=False):
        args = ["--config-dir", str(self.cfg)] + (["--json"] if json_out else []) + ["--ui", "plain", *argv]
        return runner.invoke(app, args)

    def camera_yaml(self) -> dict:
        return yaml.safe_load((self.cfg / "camera.yaml").read_text(encoding="utf-8"))

    def close(self):
        for backend in self.backends:
            backend.close(rest=False)


@pytest.fixture
def world(tmp_path, monkeypatch):
    w = World(tmp_path, monkeypatch)
    yield w
    w.close()


# ------------------------------------------------------------------------------------------ calib bg
def test_calib_bg_stores_the_empty_table_and_the_empty_bowl(world):
    result = world.invoke("calib", "bg", "--yes")
    assert result.exit_code == 0, result.output
    data = world.camera_yaml()
    assert data["background"] == "calib/background.png" and data["bowl_background"] == "calib/bowl_empty.png"
    assert data["roi"] == [32, 24, 608, 456]  # the whole frame less 5 percent
    assert data["bowl_roi"] == [[96, 72], [544, 72], [544, 408], [96, 408]]
    assert data["bowl_min_fraction"] == 0.02
    bg = load_image(world.cfg / "calib" / "background.png")
    assert bg.shape == (480, 640, 3) and abs(float(bg.mean()) - float(world.scene.background().mean())) < 3
    text = (world.cfg / "camera.yaml").read_text(encoding="utf-8")
    assert "# Written by `caap calib bg`" in text and "# 3x3, pixel -> table xy" in text
    assert "Stored the empty table: 640x480" in result.output and "Stored the empty bowl" in result.output
    assert "calib spots (MISSING)" in result.output and "Bowl check: calibrated" in result.output
    assert not any(world.follower.torque.values()), "and it went back to rest"


def test_calib_bg_takes_the_median_of_five_noisy_frames(world):
    world.invoke("calib", "bg", "--yes", "--no-bowl")
    stored = load_image(world.cfg / "calib" / "background.png").astype(float)
    truth = world.scene.base
    single = world.scene.background().astype(float)
    assert np.abs(stored - truth).mean() < np.abs(single - truth).mean(), "the median is cleaner than one frame"


def test_calib_bg_without_the_bowl(world):
    result = world.invoke("calib", "bg", "--yes", "--no-bowl")
    assert result.exit_code == 0, result.output
    data = world.camera_yaml()
    assert data["background"] and not data.get("bowl_background") and not (world.cfg / "calib" / "bowl_empty.png").exists()
    assert "no empty-bowl frame" in result.output and "inferred from the grip history" in result.output


def test_calib_bg_warns_when_check_is_not_taught(world):
    (world.cfg / "poses.yaml").write_text("home: null\nlook:\n  shoulder_pan: 10.0\n  shoulder_lift: -80.0\n  elbow_flex: 80.0\n  wrist_flex: 10.0\n  wrist_roll: 0.0\n  gripper: 20.0\ncheck: null\n", encoding="utf-8")
    result = world.invoke("calib", "bg", "--yes")
    assert result.exit_code == 0, result.output
    assert "CHECK is not taught" in result.output and "caap robot teach --name check" in result.output
    assert not world.camera_yaml().get("bowl_background")


def test_calib_bg_takes_a_bowl_rectangle(world):
    result = world.invoke("calib", "bg", "--yes", "--bowl-roi", "100,80,300,260")
    assert result.exit_code == 0, result.output
    assert world.camera_yaml()["bowl_roi"] == [[100, 80], [300, 80], [300, 260], [100, 260]]
    assert world.invoke("calib", "bg", "--yes", "--bowl-roi", "300,80,100,260").exit_code == 2


def test_calib_bg_keeps_an_edited_roi_unless_asked(world):
    save_yaml_keys(world.cfg / "camera.yaml", {"roi": [100, 100, 500, 380]})
    world.invoke("calib", "bg", "--yes", "--no-bowl")
    assert world.camera_yaml()["roi"] == [100, 100, 500, 380]
    world.invoke("calib", "bg", "--yes", "--no-bowl", "--reset-roi")
    assert world.camera_yaml()["roi"] == [32, 24, 608, 456]


def test_calib_bg_refuses_a_black_frame_and_saves_nothing(world):
    before = (world.cfg / "camera.yaml").read_text(encoding="utf-8")
    world.scene.noise = 0.0
    world.scene.base = np.zeros_like(world.scene.base)
    result = world.invoke("calib", "bg", "--yes")
    assert result.exit_code == 5 and "is black" in result.output
    assert (world.cfg / "camera.yaml").read_text(encoding="utf-8") == before
    assert not (world.cfg / "calib").exists()


def test_calib_bg_with_a_stale_camera_exits_5(world):
    world.camera.stale = True
    world.camera.read_latest = FakeWristCamera.read_latest.__get__(world.camera)
    result = world.invoke("calib", "bg", "--yes")
    assert result.exit_code == 5 and "no fresh frame" in result.output


def test_calib_bg_needs_a_taught_look_pose_and_asks_before_moving(world):
    world.script(["q"])
    result = world.invoke("calib", "bg")
    assert result.exit_code == 0 and "Cancelled: nothing moved" in result.output
    assert not (world.cfg / "calib").exists()
    (world.cfg / "poses.yaml").write_text("look: null\n", encoding="utf-8")
    assert world.invoke("calib", "bg", "--yes").exit_code == 2


def test_the_bowl_check_works_right_after_calib_bg(world):
    world.invoke("calib", "bg", "--yes")
    fresh, _, _, _ = make_backend(world.follower, config_dir=world.cfg, camera_objects={"wrist": world.camera})
    try:
        fresh.connect(camera=True)
        fresh.move_joints(CHECK)
        assert fresh.cube_in_bowl() is False and fresh.bowl_fraction < 0.01
        world.in_bowl = True
        assert fresh.cube_in_bowl() is True and fresh.bowl_fraction > 0.04
    finally:
        fresh.close(rest=False)


# --------------------------------------------------------------------------------------- calib spots
def calibrate_bg(world):
    assert world.invoke("calib", "bg", "--yes", "--no-bowl").exit_code == 0


def test_calib_spots_fits_the_map_saves_it_and_vision_takes_over(world):
    save_yaml_keys(world.cfg / "camera.yaml", {"fixed_cube_xy": [0.18, 0.05]})
    calibrate_bg(world)
    world.script(world.spot_script())
    result = world.invoke("calib", "spots")
    assert result.exit_code == 0, result.output
    assert "Leave-one-out error" in result.output and "affine map from 5 spots" in result.output
    assert "Saved the map" in result.output and "Region of interest set to" in result.output
    data = world.camera_yaml()
    H = np.array(data["homography"])
    assert H.shape == (3, 3) and list(H[2]) == [0.0, 0.0, 1.0]
    assert data["calibration"]["model"] == "affine" and data["calibration"]["spots"] == 5
    assert data["calibration"]["loo_max_mm"] < 8.0 and len(data["spots"]) == 5
    assert data["fixed_cube_xy"] == [0.18, 0.05], "the fixed spot stays as the fallback"
    assert data["roi"] != [32, 24, 608, 456] and data["roi"][2] <= 640 and data["roi"][3] <= 480

    # a fresh process: vision is active and finds a cube at a spot that was not one of the five
    world.cube = (0.21, 0.02, 12.0)
    fresh, _, _, _ = make_backend(make_follower(LOOK), config_dir=world.cfg, camera_objects={"wrist": world.camera})
    try:
        fresh.connect(camera=True)
        assert fresh.perception_mode() == "vision" and fresh.status()["perception"].startswith("vision (affine")
        det = fresh.detect_cube()
        assert det is not None and math.hypot(det.x - 0.21, det.y - 0.02) < 0.006, (det.x, det.y)
    finally:
        fresh.close(rest=False)


def test_calib_spots_refuses_to_save_above_8_mm_and_names_the_culprit(world):
    save_yaml_keys(world.cfg / "camera.yaml", {"fixed_cube_xy": [0.18, 0.05]})
    calibrate_bg(world)
    world.fk_noise = [(0.0, 0.0), (0.0, 0.0), (0.03, -0.02), (0.0, 0.0), (0.0, 0.0)]  # spot 3: jaws 3.6 cm off
    before = (world.cfg / "camera.yaml").read_text(encoding="utf-8")
    world.script(world.spot_script())
    result = world.invoke("calib", "spots")
    assert result.exit_code == 1, result.output
    assert "REFUSED" in result.output and "above 8 mm" in result.output and "Spot 3" in result.output
    assert (world.cfg / "camera.yaml").read_text(encoding="utf-8") == before, "nothing was saved"
    fresh, _, _, _ = make_backend(make_follower(LOOK), config_dir=world.cfg, camera_objects={"wrist": world.camera})
    try:
        assert fresh.perception_mode() == "fixed", "a refused calibration never replaces the fixed spot"
    finally:
        fresh.close(rest=False)


def test_calib_spots_json_result(world):
    calibrate_bg(world)
    world.script(world.spot_script())
    result = world.invoke("calib", "spots", json_out=True)
    assert result.exit_code == 0, result.output
    final = results(result.output)[-1]
    assert final["type"] == "Result" and final["command"] == "calib spots" and final["saved"] is True
    assert final["model"] == "affine" and final["loo_max_mm"] < 8.0 and len(final["spots_detail"]) == 5
    json.dumps(final)


def test_calib_spots_needs_a_background_and_a_look_pose(world):
    result = world.invoke("calib", "spots")
    assert result.exit_code == 2 and "caap calib bg" in result.output
    calibrate_bg(world)
    (world.cfg / "poses.yaml").write_text("look: null\n", encoding="utf-8")
    assert world.invoke("calib", "spots").exit_code == 2


def test_calib_spots_checks_its_arguments_before_connecting(world):
    calibrate_bg(world)
    n = len(world.backends)
    assert world.invoke("calib", "spots", "--spots", "4").exit_code == 2
    assert world.invoke("calib", "spots", "--model", "homography").exit_code == 2
    assert world.invoke("calib", "spots", "--model", "similarity").exit_code == 2
    assert len(world.backends) == n


def test_calib_spots_with_a_full_homography_and_six_spots(world):
    calibrate_bg(world)
    extra = PENTAGON + [(0.20, 0.0)]
    world.place = lambda i: (lambda: (setattr(world, "cube", (extra[i][0], extra[i][1], 5.0 * i)), setattr(world, "spot", i)))
    world.fk_noise = [(0.0002, 0.0001)] * 6
    world.script(world.spot_script(6))
    result = world.invoke("calib", "spots", "--spots", "6", "--model", "homography")
    assert result.exit_code in (0, 1), result.output
    assert "homography map from 6 spots" in result.output


def test_calib_spots_says_so_when_no_cube_is_found(world):
    calibrate_bg(world)
    world.script([lambda: setattr(world, "cube", None), "\n", "\n", "\n"])
    result = world.invoke("calib", "spots")
    assert result.exit_code == 1, result.output
    assert "No cube found" in result.output and "Still no cube found" in result.output


def test_calib_spots_q_stops_without_saving(world):
    calibrate_bg(world)
    before = (world.cfg / "camera.yaml").read_text(encoding="utf-8")
    world.script(["q"])
    result = world.invoke("calib", "spots")
    assert result.exit_code == 0 and "Stopped: nothing saved" in result.output
    assert (world.cfg / "camera.yaml").read_text(encoding="utf-8") == before


def test_space_is_the_estop_while_jogging_onto_a_cube(world):
    calibrate_bg(world)
    before = (world.cfg / "camera.yaml").read_text(encoding="utf-8")
    world.script([world.place(0), "\n", "+", lambda: world.keys.down.add(VK_SPACE), None])
    result = world.invoke("calib", "spots")
    assert result.exit_code == 3 and "E-STOP pressed" in result.output
    assert all(world.follower.torque.values())
    assert (world.cfg / "camera.yaml").read_text(encoding="utf-8") == before


def test_calib_spots_without_kinematics_asks_for_ruler_positions(world, monkeypatch):
    calibrate_bg(world)
    monkeypatch.setattr("caap.backend_real.tcp_pose", lambda joints: None)
    lines = [f"{PENTAGON[i][0] * 100:.1f} {PENTAGON[i][1] * 100:.1f}" for i in range(5)]
    world.script(world.spot_script(), lines=lines)
    result = world.invoke("calib", "spots")
    assert result.exit_code == 0, result.output
    assert "measure the cube centre with a ruler" in result.output
    assert world.camera_yaml()["calibration"]["loo_max_mm"] < 8.0
