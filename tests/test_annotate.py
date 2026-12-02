"""`robot look --annotate`: the picture of what the detector sees. Synthetic frames, no hardware."""

from __future__ import annotations

import shutil

import cv2
import numpy as np
import pytest
from robot_fakes import START, FakeWristCamera, Keys, make_backend, make_follower
from test_perception import BOWL, H_TRUE, RED, Scene, table_to_px
from test_robot_cmds import ScriptedKeys, results
from typer.testing import CliRunner

from caap import paths
from caap import perception as P
from caap.backend_real import save_pose, save_yaml_keys
from caap.cli import app
from caap.commands import robot_cmds

runner = CliRunner()
LOOK = dict(START, shoulder_pan=10.0)
CHECK = dict(START, shoulder_pan=25.0)


def has_colour(img: np.ndarray, rgb: tuple[int, int, int], region=None, tol: int = 40) -> bool:
    sel = img if region is None else img[region[1] : region[3], region[0] : region[2]]
    diff = np.abs(sel.astype(int) - np.array(rgb)).sum(axis=2)
    return bool((diff < tol).any())


# ------------------------------------------------------------------------------------ the drawing
def test_annotate_frame_draws_regions_blob_markers_and_text_without_touching_the_input():
    frame = np.full((480, 640, 3), 128, np.uint8)
    original = frame.copy()
    blob = P.Blob(u=320.0, v=240.0, area_px=3600.0, rect=((320.0, 240.0), (60.0, 60.0), 20.0), solidity=1.0, fill=1.0)
    out = P.annotate_frame(
        frame,
        roi=[100, 100, 540, 380],
        polygon=[[200, 150], [440, 150], [440, 330], [200, 330]],
        blob=blob,
        markers=[(500.0, 120.0, "fixed spot")],
        lines=["LOOK detector: vision", "cube x=0.200 y=0.030"],
    )
    assert out.shape == frame.shape and out.dtype == np.uint8
    assert np.array_equal(frame, original), "the input frame is left alone"
    assert has_colour(out, (255, 220, 0), (95, 95, 545, 105)), "the spawn region is yellow"
    assert has_colour(out, (0, 220, 255), (195, 145, 445, 155)), "the bowl region is cyan"
    assert has_colour(out, (0, 255, 0), (280, 200, 360, 280)), "the detected cube is outlined in green"
    assert has_colour(out, (255, 0, 0), (300, 220, 340, 260)), "with a red cross on its centroid"
    assert has_colour(out, (255, 0, 255), (480, 100, 530, 140)), "the fixed spot is magenta"
    assert (out[10:30, 10:60] != 128).any() and out[8, 4].sum() < 40, "text on a dark strip"


def test_annotate_frame_tints_changed_pixels_red():
    frame = np.full((100, 200, 3), 120, np.uint8)
    mask = np.zeros((100, 200), np.uint8)
    mask[40:60, 80:120] = 255
    out = P.annotate_frame(frame, changed=mask)
    assert out[50, 100, 0] > out[50, 100, 2] + 40 and tuple(out[10, 10]) == (120, 120, 120)


def test_annotate_frame_works_on_a_tiny_image_with_no_decorations():
    frame = np.zeros((16, 16, 3), np.uint8)
    assert np.array_equal(P.annotate_frame(frame), frame)


# --------------------------------------------------------------------------------------- the look
def vision_perception(tmp_path, scene: Scene, **extra) -> P.Perception:
    P.save_image(tmp_path / "bg.png", scene.background())
    cfg = {"homography": H_TRUE.tolist(), "background": "bg.png", "roi": [60, 60, 580, 400], **extra}
    return P.Perception(cfg, tmp_path)


def test_annotate_look_shows_the_cube_and_its_table_position(tmp_path):
    scene = Scene(seed=41)
    per = vision_perception(tmp_path, scene)
    frame = scene.frame((0.20, 0.03, 15.0))
    image, info = P.annotate_look(frame, per, mode_text="vision (homography)", why="calib bg and calib spots are both done")
    assert info["blob"] and abs(info["x"] - 0.20) < 0.003 and abs(info["y"] - 0.03) < 0.003
    assert any(line.startswith("cube x=0.20") for line in info["lines"])
    assert not np.array_equal(image, frame)
    u, v = table_to_px(0.20, 0.03)
    assert has_colour(image, (255, 0, 0), (int(u) - 25, int(v) - 25, int(u) + 25, int(v) + 25)), "the cross is on the cube"


def test_annotate_look_says_when_nothing_is_found_or_calibrated(tmp_path):
    scene = Scene(seed=42)
    per = vision_perception(tmp_path, scene)
    _, info = P.annotate_look(scene.frame(None), per, mode_text="vision", why="")
    assert info["blob"] is False and "no cube found in the region of interest" in info["lines"]
    nothing = P.Perception({}, tmp_path)
    _, info2 = P.annotate_look(scene.frame((0.2, 0.0, 0.0)), nothing, mode_text="none", why="")
    assert info2["blob"] is False and any("run caap calib bg" in line for line in info2["lines"])
    other = P.Perception({"homography": H_TRUE.tolist(), "background": "bg.png"}, tmp_path)
    _, info3 = P.annotate_look(np.zeros((240, 320, 3), np.uint8), other, mode_text="x", why="")
    assert any("calib bg" in line for line in info3["lines"])


def test_a_background_without_a_map_reports_the_pixel_only(tmp_path):
    scene = Scene(seed=43)
    P.save_image(tmp_path / "bg.png", scene.background())
    per = P.Perception({"background": "bg.png", "roi": [60, 60, 580, 400]}, tmp_path)
    _, info = P.annotate_look(scene.frame((0.2, 0.0, 0.0)), per, mode_text="fixed spot (no vision)", why="")
    assert info["blob"] and "x" not in info and any("no map yet" in line for line in info["lines"])


def test_the_fixed_spot_is_drawn_where_the_map_puts_it(tmp_path):
    scene = Scene(seed=44)
    per = vision_perception(tmp_path, scene)
    image, info = P.annotate_look(scene.frame(None), per, mode_text="fixed spot (no vision)", why="", fixed_xy=(0.18, 0.05))
    u, v = table_to_px(0.18, 0.05)
    assert abs(info["fixed_spot_px"][0] - u) < 0.5 and abs(info["fixed_spot_px"][1] - v) < 0.5
    assert has_colour(image, (255, 0, 255), (int(u) - 25, int(v) - 25, int(u) + 25, int(v) + 25))


# -------------------------------------------------------------------------------------- the check
def bowl_perception(tmp_path, **extra) -> tuple[P.Perception, Scene]:
    scene = Scene(seed=45)
    P.save_image(tmp_path / "bowl.png", scene.background())
    return P.Perception({"bowl_background": "bowl.png", "bowl_roi": BOWL, **extra}, tmp_path), scene


def test_annotate_check_marks_the_changed_pixels_and_the_verdict(tmp_path):
    per, scene = bowl_perception(tmp_path)
    frame = scene.frame(None)
    cv2.rectangle(frame, (300, 220), (350, 270), RED, -1)
    image, info = P.annotate_check(frame, per)
    assert info["calibrated"] and info["cube_in_bowl"] is True and info["fraction"] > 0.04
    assert any("CUBE IN BOWL" in line for line in info["lines"])
    assert has_colour(image, (255, 40, 40), (300, 220, 350, 270), tol=120), "the changed pixels are tinted"
    _, empty_info = P.annotate_check(scene.frame(None), per)
    assert empty_info["cube_in_bowl"] is False and any(line.endswith("empty") for line in empty_info["lines"])


def test_annotate_check_without_an_empty_bowl_frame_says_so(tmp_path):
    _, info = P.annotate_check(np.zeros((480, 640, 3), np.uint8), P.Perception({}, tmp_path))
    assert info["calibrated"] is False and any("run caap calib bg" in line for line in info["lines"])


def test_annotate_check_with_a_frame_of_another_size_reports_it(tmp_path):
    per, _ = bowl_perception(tmp_path)
    _, info = P.annotate_check(np.zeros((240, 320, 3), np.uint8), per)
    assert any("calib bg" in line for line in info["lines"])


# --------------------------------------------------------------------------------------- the CLI
@pytest.fixture
def world(tmp_path, monkeypatch):
    class W:
        pass

    w = W()
    shutil.copytree(paths.config_dir(), tmp_path / "config")
    monkeypatch.setenv("CAAP_RUNS_DIR", str(tmp_path / "runs"))
    w.cfg, w.runs = tmp_path / "config", tmp_path / "runs"
    w.scene = Scene(seed=46)
    w.follower, w.keys, w.backends = make_follower(), Keys(), []
    w.cube = (0.2, 0.03, 10.0)
    w.in_bowl = False
    save_pose("look", LOOK, w.cfg)
    save_pose("check", CHECK, w.cfg)
    P.save_image(w.cfg / "calib" / "background.png", w.scene.background())
    P.save_image(w.cfg / "calib" / "bowl_empty.png", Scene(seed=47).background())
    save_yaml_keys(
        w.cfg / "camera.yaml",
        {
            "homography": H_TRUE.tolist(),
            "background": "calib/background.png",
            "roi": [60, 60, 580, 400],
            "bowl_background": "calib/bowl_empty.png",
            "bowl_roi": BOWL,
            "fixed_cube_xy": [0.18, 0.05],
        },
    )
    w.camera = FakeWristCamera()

    def read_latest(max_age_ms=500):
        w.camera.max_ages.append(max_age_ms)
        if abs(w.follower.positions["shoulder_pan"] - CHECK["shoulder_pan"]) < 3.0:
            frame = w.scene.frame(None)
            if w.in_bowl:
                cv2.rectangle(frame, (300, 220), (350, 270), RED, -1)
            return frame
        return w.scene.frame(w.cube)

    w.camera.read_latest = read_latest

    def factory(opts, out, *, speed_scale=None):
        backend, _, _, _ = make_backend(
            w.follower, config_dir=opts.config_dir, keys=w.keys, publish=out.event, speed_scale=speed_scale, camera_objects={"wrist": w.camera}
        )
        w.backends.append(backend)
        return backend

    monkeypatch.setattr(robot_cmds, "_make_backend", factory)
    monkeypatch.setattr(robot_cmds, "_keyboard", lambda: ScriptedKeys([]))
    yield w
    for backend in w.backends:
        backend.close(rest=False)


def run(world, *argv, json_out=False):
    args = ["--config-dir", str(world.cfg)] + (["--json"] if json_out else []) + ["--ui", "plain", *argv]
    return runner.invoke(app, args)


def test_look_annotate_saves_the_plain_and_the_annotated_frame(world):
    result = run(world, "robot", "look", "--annotate", "--yes")
    assert result.exit_code == 0, result.output
    frames = sorted((world.runs / "frames").glob("look-*.jpg"))
    assert len(frames) == 2 and any(f.name.endswith("-annotated.jpg") for f in frames)
    assert "cube x=0.2" in result.output and "yellow = spawn region" in result.output
    plain = [f for f in frames if not f.name.endswith("-annotated.jpg")][0]
    annotated = [f for f in frames if f.name.endswith("-annotated.jpg")][0]
    assert P.load_image(plain).shape == P.load_image(annotated).shape == (480, 640, 3)
    assert not np.array_equal(P.load_image(plain), P.load_image(annotated))


def test_look_annotate_json_carries_the_detector_view(world):
    result = run(world, "robot", "look", "--annotate", "--yes", json_out=True)
    final = results(result.output)[-1]
    assert final["type"] == "Result" and final["annotated"].endswith("-annotated.jpg")
    assert final["detector"]["blob"] is True and abs(final["detector"]["x"] - 0.2) < 0.004


def test_look_annotate_at_the_check_pose_shows_the_bowl_verdict(world):
    world.in_bowl = True
    result = run(world, "robot", "look", "--pose", "check", "--annotate", "--yes")
    assert result.exit_code == 0, result.output
    assert "CUBE IN BOWL" in result.output and list((world.runs / "frames").glob("check-*-annotated.jpg"))
    world.in_bowl = False
    result2 = run(world, "robot", "look", "--pose", "check", "--annotate", "--yes")
    assert "empty" in result2.output


def test_look_without_annotate_saves_one_frame_only(world):
    assert run(world, "robot", "look", "--yes").exit_code == 0
    assert len(list((world.runs / "frames").glob("*.jpg"))) == 1


def test_look_pose_option_is_checked(world):
    assert run(world, "robot", "look", "--pose", "bowl", "--yes").exit_code == 2
    (world.cfg / "poses.yaml").write_text("look:\n  shoulder_pan: 10.0\n  shoulder_lift: -80.0\n  elbow_flex: 80.0\n  wrist_flex: 10.0\n  wrist_roll: 0.0\n  gripper: 20.0\ncheck: null\n", encoding="utf-8")
    result = run(world, "robot", "look", "--pose", "check", "--yes")
    assert result.exit_code == 2 and "caap robot teach --name check" in result.output
