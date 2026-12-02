"""`caap.hwcheck.check_hardware()`: the read-only rows of `caap doctor`. Every probe is replaced, so no
port, no camera and no arm is touched."""

from __future__ import annotations

import json
import shutil
import time

import numpy as np
import pytest
from robot_fakes import START

from caap import hwcheck, paths
from caap.backend_real import save_pose, save_yaml_keys
from caap.types import JOINTS, CheckResult


@pytest.fixture
def env(tmp_path, monkeypatch):
    """A config dir, an empty quackd registry and an empty LeRobot calibration folder."""
    shutil.copytree(paths.config_dir(), tmp_path / "config")
    (tmp_path / "registry").mkdir()
    (tmp_path / "calibration").mkdir()
    monkeypatch.setenv("QUACKD_REGISTRY_DIR", str(tmp_path / "registry"))
    monkeypatch.setenv("HF_LEROBOT_CALIBRATION", str(tmp_path / "calibration"))
    monkeypatch.setenv("CAAP_ROBOT_PORT", "COM3")
    monkeypatch.delenv("CAAP_CAMERA", raising=False)
    monkeypatch.delenv("CAAP_ROBOT_ID", raising=False)
    # RealConfig.load() reads the repo's .env (the arm's real port, keys): never inside a test
    monkeypatch.setattr("dotenv.load_dotenv", lambda *args, **kwargs: False)

    class Env:
        cfg = tmp_path / "config"
        registry = tmp_path / "registry"
        calibration = tmp_path / "calibration"

    return Env()


def good_registry(env):
    (env.registry / "robots.json").write_text(
        json.dumps({"version": 1, "robots": {"arm-01": {"address": "COM3", "rest_pose": {j: 1.0 for j in JOINTS}}}}),
        encoding="utf-8",
    )


def good_calibration(env):
    path = env.calibration / "robots" / "so_follower"
    path.mkdir(parents=True)
    (path / "arm-01.json").write_text(json.dumps({j: {"id": i + 1} for i, j in enumerate(JOINTS)}), encoding="utf-8")


def camera_returning(width=1280, height=720, level=120, fps=30.0):
    def probe(url):
        probe.url = url
        return {"frame": np.full((height, width, 3), level, np.uint8), "fps": fps}

    return probe


def rows(env, **kw) -> dict[str, CheckResult]:
    kw.setdefault("list_ports", lambda: [("COM3", "USB-SERIAL CH340")])
    kw.setdefault("open_serial", lambda port: None)
    kw.setdefault("open_camera", camera_returning())
    result = hwcheck.check_hardware(config_dir=env.cfg, **kw)
    assert all(isinstance(r, CheckResult) and r.group == "Robot and camera" for r in result)
    return {r.name: r for r in result}


# ---------------------------------------------------------------------------------------- the port
def test_everything_ready_is_all_pass_or_a_clear_warning(env):
    good_registry(env)
    good_calibration(env)
    for name in ("home", "look", "bowl", "check"):
        save_pose(name, START, env.cfg)
    got = rows(env)
    assert got["Serial port"].status == "pass" and "free" in got["Serial port"].detail
    assert got["Arm registry"].status == "pass" and got["Calibration file"].status == "pass"
    assert got["Taught poses"].status == "pass" and got["Kinematics"].status == "pass"
    assert got["Camera"].status == "pass" and "1280x720" in got["Camera"].detail and "30 fps" in got["Camera"].detail
    assert got["Perception"].status == "warn"
    assert got["Bowl check"].status == "warn"
    assert not [r for r in got.values() if r.status == "fail"]


def test_a_missing_port_names_what_is_present(env):
    got = rows(env, list_ports=lambda: [("COM4", "x"), ("COM9", "y")])
    row = got["Serial port"]
    assert row.status == "fail" and "COM3" in row.detail and "COM4, COM9" in row.detail
    assert "CAAP_ROBOT_PORT" in row.hint


def test_no_configured_port_is_a_failure_with_the_fix(env, monkeypatch):
    monkeypatch.delenv("CAAP_ROBOT_PORT")
    got = rows(env)
    assert got["Serial port"].status == "fail" and "CAAP_ROBOT_PORT" in got["Serial port"].hint


def test_a_busy_port_is_a_warning_that_points_at_killpy(env):
    def busy(port):
        raise PermissionError(13, "Access is denied.")

    row = rows(env, open_serial=busy)["Serial port"]
    assert row.status == "warn" and "cannot be opened" in row.detail and "killpy" in row.hint


def test_without_touch_nothing_is_opened(env):
    calls = []
    got = rows(env, touch=False, open_serial=lambda p: calls.append(p), open_camera=lambda u: calls.append(u))
    assert calls == [] and got["Serial port"].detail.endswith("not opened")
    assert got["Camera"].status == "warn" and "not opened" in got["Camera"].detail


def test_a_failing_port_listing_is_a_row_not_a_crash(env):
    def boom():
        raise OSError("no serial")

    assert rows(env, list_ports=boom)["Serial port"].status == "warn"


# ------------------------------------------------------------------------ registry and calibration
def test_registry_rows(env):
    assert rows(env)["Arm registry"].status == "warn"
    good_registry(env)
    assert rows(env)["Arm registry"].status == "pass"


def test_calibration_file_rows(env):
    got = rows(env)["Calibration file"]
    assert got.status == "fail" and "lerobot-calibrate" in got.hint and "--robot.id=arm-01" in got.hint
    good_calibration(env)
    assert rows(env)["Calibration file"].status == "pass"
    (env.calibration / "robots" / "so_follower" / "arm-01.json").write_text("{not json", encoding="utf-8")
    assert rows(env)["Calibration file"].status == "fail"
    (env.calibration / "robots" / "so_follower" / "arm-01.json").write_text(json.dumps({"shoulder_pan": {}}), encoding="utf-8")
    assert "lacks" in rows(env)["Calibration file"].detail


def test_calibration_path_follows_lerobots_environment(monkeypatch, tmp_path):
    monkeypatch.delenv("HF_LEROBOT_CALIBRATION", raising=False)
    monkeypatch.setenv("HF_LEROBOT_HOME", str(tmp_path / "home"))
    assert hwcheck.calibration_path("arm-01") == tmp_path / "home" / "calibration" / "robots" / "so_follower" / "arm-01.json"
    monkeypatch.delenv("HF_LEROBOT_HOME")
    monkeypatch.setenv("HF_HOME", str(tmp_path / "hf"))
    assert hwcheck.calibration_path("x") == tmp_path / "hf" / "lerobot" / "calibration" / "robots" / "so_follower" / "x.json"


# ---------------------------------------------------------------------------------------- poses
def test_poses_row_lists_the_missing_ones_and_the_commands(env):
    save_pose("home", START, env.cfg)
    row = rows(env)["Taught poses"]
    assert row.status == "warn" and row.detail == "missing: look, bowl, check"
    assert "caap robot teach --name look" in row.hint and "--name home" not in row.hint


# --------------------------------------------------------------------------------------- camera
def test_camera_rows(env):
    assert rows(env, open_camera=camera_returning(level=0))["Camera"].status == "fail"
    black = rows(env, open_camera=camera_returning(level=0))["Camera"]
    assert "BLACK" in black.detail and "CAAP_CAMERA" in black.hint
    wrong = rows(env, open_camera=camera_returning(width=640, height=480))["Camera"]
    assert wrong.status == "warn" and "640x480" in wrong.detail and "1280x720" in wrong.detail
    slow = rows(env, open_camera=camera_returning(fps=4.0))["Camera"]
    assert slow.status == "warn" and "MJPG" in slow.hint
    unknown = rows(env, open_camera=camera_returning(fps=None))["Camera"]
    assert unknown.status == "pass" and "fps" not in unknown.detail
    nothing = rows(env, open_camera=lambda url: {"frame": None, "fps": None})["Camera"]
    assert nothing.status == "fail" and "no frame" in nothing.detail


def test_camera_that_will_not_open_is_a_failure_with_the_fix(env):
    def refuse(url):
        raise ConnectionError("OpenCVCamera(0) could not be opened\nsecond line")

    row = rows(env, open_camera=refuse)["Camera"]
    assert row.status == "fail" and "did not open" in row.detail and "second line" not in row.detail
    assert "CAAP_CAMERA" in row.hint


def test_a_camera_that_hangs_does_not_hang_the_doctor(env, monkeypatch):
    monkeypatch.setattr(hwcheck, "CAMERA_OPEN_TIMEOUT_S", 0.2)
    started = time.monotonic()
    row = rows(env, open_camera=lambda url: time.sleep(3.0))["Camera"]
    assert time.monotonic() - started < 2.0
    assert row.status == "fail" and "did not finish" in row.detail


def test_the_camera_url_asks_for_the_arm_camera(env):
    probe = camera_returning()
    rows(env, open_camera=probe)
    assert probe.url.startswith("opencv://0?") and "backend=dshow" in probe.url and "fourcc=MJPG" in probe.url


# --------------------------------------------------------------------- perception and bowl rows
def test_perception_and_bowl_rows_say_which_detector_and_why(env):
    got = rows(env)
    assert got["Perception"].status == "warn" and "no fixed spot" in got["Perception"].detail
    assert "calib fixed" in got["Perception"].hint
    save_yaml_keys(env.cfg / "camera.yaml", {"fixed_cube_xy": [0.2, 0.05]})
    fixed = rows(env)["Perception"]
    assert fixed.status == "warn" and fixed.detail.startswith("fixed spot (no vision):")
    assert "calib bg (MISSING)" in fixed.detail and "calib spots (MISSING)" in fixed.detail
    assert "calib spots" in fixed.hint


def test_vision_ready_and_the_empty_bowl_are_passes(env):
    from caap.perception import save_image

    img = np.full((72, 128, 3), 100, np.uint8)
    save_image(env.cfg / "calib" / "background.png", img)
    save_image(env.cfg / "calib" / "bowl_empty.png", img)
    save_yaml_keys(
        env.cfg / "camera.yaml",
        {
            "homography": [[1, 0, 0], [0, 1, 0], [0, 0, 1]],
            "background": "calib/background.png",
            "bowl_background": "calib/bowl_empty.png",
            "bowl_roi": [[10, 10], [60, 10], [60, 50], [10, 50]],
        },
    )
    got = rows(env)
    assert got["Perception"].status == "pass" and got["Perception"].detail.startswith("vision")
    assert "both done" in got["Perception"].detail
    assert got["Bowl check"].status == "pass"


# ------------------------------------------------------------------------- robustness, doctor
def test_the_adapter_pin_row(env, monkeypatch):
    assert rows(env)["quackd adapter"].status in ("pass", "warn")
    monkeypatch.setattr(hwcheck, "version", lambda name: "9.9.9")
    row = rows(env)["quackd adapter"]
    assert row.status == "warn" and "9.9.9" in row.detail and "==0.34.0" in row.hint


def test_the_doctor_accepts_these_rows(env, monkeypatch):
    from caap import doctor

    def probe():
        return hwcheck.check_hardware(
            config_dir=env.cfg,
            list_ports=lambda: [("COM3", "x")],
            open_serial=lambda p: None,
            open_camera=camera_returning(),
        )

    results = doctor.run_checks(offline=True, hardware=probe)
    robot = [r for r in results if r.group == "Robot and camera"]
    assert {"Serial port", "Camera", "Taught poses", "Perception"} <= {r.name for r in robot}
    assert all(r.status in ("pass", "warn", "fail") for r in robot)


def test_never_raises_when_the_import_of_the_real_code_breaks(monkeypatch, env):
    import builtins

    real_import = builtins.__import__

    def broken(name, *args, **kwargs):
        if name == "caap.backend_real":
            raise ImportError("no numpy today")
        return real_import(name, *args, **kwargs)

    monkeypatch.setattr(builtins, "__import__", broken)
    result = hwcheck.check_hardware(config_dir=env.cfg)
    assert len(result) == 1 and result[0].status == "fail" and "cannot import" in result[0].detail
