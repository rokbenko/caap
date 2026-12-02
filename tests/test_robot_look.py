"""`caap robot look` and the camera path of RealBackend, plus the bus timing in `robot status`.
Real quackd adapter over its in-memory follower; fake LeRobot-style camera objects. No hardware."""

from __future__ import annotations

import shutil

import numpy as np
import pytest
from robot_fakes import START, FakeWristCamera, Keys, make_backend, make_follower
from test_robot_cmds import ScriptedKeys, results
from typer.testing import CliRunner

from caap import paths
from caap.backend_real import save_pose
from caap.cli import app
from caap.commands import robot_cmds
from caap.perception import frame_stats, is_black_frame, load_image, save_image

runner = CliRunner()


@pytest.fixture
def arm(monkeypatch, tmp_path):
    shutil.copytree(paths.config_dir(), tmp_path / "config")
    monkeypatch.setenv("CAAP_RUNS_DIR", str(tmp_path / "runs"))

    class Holder:
        pass

    holder = Holder()
    holder.cfg = tmp_path / "config"
    holder.runs = tmp_path / "runs"
    holder.follower = make_follower()
    holder.keys = Keys()
    holder.camera = FakeWristCamera()
    holder.backends = []
    save_pose("look", dict(START, shoulder_pan=10.0, elbow_flex=60.0), holder.cfg)

    def factory(opts, out, *, speed_scale=None):
        backend, _, _, _ = make_backend(
            holder.follower,
            config_dir=opts.config_dir,
            keys=holder.keys,
            publish=out.event,
            speed_scale=speed_scale,
            camera_objects={"wrist": holder.camera},
        )
        holder.backends.append(backend)
        return backend

    monkeypatch.setattr(robot_cmds, "_make_backend", factory)
    holder.script = lambda keys: monkeypatch.setattr(robot_cmds, "_keyboard", lambda: ScriptedKeys(keys))
    holder.script([])
    yield holder
    for backend in holder.backends:
        backend.close(rest=False)


def invoke(arm, *argv, json_out=False):
    args = ["--config-dir", str(arm.cfg)] + (["--json"] if json_out else []) + ["--ui", "plain", *argv]
    return runner.invoke(app, args)


# ------------------------------------------------------------------------------- image helpers
def test_frame_stats_tell_a_black_frame_from_a_real_one():
    black = np.zeros((48, 64, 3), np.uint8)
    dark_room = np.full((48, 64, 3), 20, np.uint8)
    noisy = np.random.default_rng(1).integers(0, 255, (48, 64, 3), dtype=np.uint8)
    assert frame_stats(black).black and is_black_frame(black)
    assert not frame_stats(dark_room).black and frame_stats(dark_room).mean == 20.0
    stats = frame_stats(noisy)
    assert (stats.width, stats.height) == (64, 48) and not stats.black and 100 < stats.mean < 150
    bright_spot = black.copy()
    bright_spot[:10, :10] = 255
    assert not is_black_frame(bright_spot) or frame_stats(bright_spot).peak < 40  # a few bright pixels
    with pytest.raises(ValueError):
        frame_stats(np.zeros(5))


def test_save_and_load_image_roundtrip(tmp_path):
    frame = np.zeros((40, 60, 3), np.uint8)
    frame[:, :30] = (200, 30, 30)  # red on the left (RGB)
    for name in ("a.jpg", "b.png"):
        path = save_image(tmp_path / "sub" / name, frame)
        back = load_image(path)
        assert back.shape == frame.shape
        assert back[20, 5, 0] > 150 and back[20, 5, 2] < 80, "channel order survives (RGB in, RGB out)"
    with pytest.raises(FileNotFoundError):
        load_image(tmp_path / "missing.png")


# ----------------------------------------------------------------------------------- robot look
def test_look_moves_to_look_saves_a_frame_and_reports_its_brightness(arm):
    arm.camera.frame = np.full((72, 128, 3), 140, np.uint8)
    result = invoke(arm, "robot", "look", "--yes")
    assert result.exit_code == 0, result.output
    assert "Move to LOOK" in result.output and "128x72" in result.output
    assert "mean brightness 140 of 255" in result.output
    saved = sorted((arm.runs / "frames").glob("look-*.jpg"))
    assert len(saved) == 1 and load_image(saved[0]).shape == (72, 128, 3)
    assert any(abs(s["shoulder_pan"] - 10.0) < 1.0 and abs(s["elbow_flex"] - 60.0) < 1.0 for s in arm.follower.sends())
    assert not any(arm.follower.torque.values()), "and it went back to rest"
    # the stale bound is the configured 0.15 s, not LeRobot's 500 ms default
    assert arm.camera.max_ages and set(arm.camera.max_ages) == {150}


def test_look_json_result_has_the_path_and_the_brightness(arm):
    result = invoke(arm, "robot", "look", "--yes", json_out=True)
    assert result.exit_code == 0, result.output
    final = results(result.output)[-1]
    assert final["type"] == "Result" and final["command"] == "robot look" and final["ok"] is True
    assert (final["width"], final["height"], final["mean"], final["black"]) == (128, 72, 120.0, False)
    assert final["path"].endswith(".jpg")


def test_a_black_frame_exits_1_and_says_why(arm):
    arm.camera.frame = np.zeros((72, 128, 3), np.uint8)
    result = invoke(arm, "robot", "look", "--yes")
    assert result.exit_code == 1, result.output
    assert "BLACK FRAME" in result.output and "CAAP_CAMERA" in result.output
    assert len(list((arm.runs / "frames").glob("look-*.jpg"))) == 1, "the black frame is still saved"


def test_a_stale_camera_exits_5_and_names_the_camera(arm):
    arm.camera.stale = True
    result = invoke(arm, "robot", "look", "--yes")
    assert result.exit_code == 5, result.output
    assert "no fresh frame" in result.output and "CAAP_CAMERA" in result.output
    assert not (arm.runs / "frames").exists()


def test_a_camera_that_will_not_open_refuses_before_the_arm_is_touched(arm):
    arm.camera.fail_connect = "Could not open the camera"
    result = invoke(arm, "robot", "look", "--yes")
    assert result.exit_code == 5, result.output
    assert "did not open" in result.output
    assert not arm.follower.kinds().count("connect"), "the adapter opens the camera first: the arm stayed untouched"
    assert not arm.follower.sends()


def test_look_needs_a_taught_pose(arm):
    save_pose("look", START, arm.cfg)
    (arm.cfg / "poses.yaml").write_text("home: null\nlook: null\n", encoding="utf-8")
    result = invoke(arm, "robot", "look", "--yes")
    assert result.exit_code == 2 and "caap robot teach --name look" in result.output
    assert not arm.backends or not arm.follower.sends()


def test_look_asks_before_moving(arm):
    arm.script(["q"])
    result = invoke(arm, "robot", "look")
    assert result.exit_code == 0 and "Cancelled: nothing moved" in result.output
    assert not (arm.runs / "frames").exists()


# ------------------------------------------------------------------------------ backend capture
def test_capture_is_none_without_a_camera_and_flags_a_stale_frame(arm):
    backend, follower, _, _ = make_backend(arm.follower, config_dir=arm.cfg, camera_objects={"wrist": arm.camera})
    try:
        backend.connect()  # no camera asked for
        assert backend.capture() is None
        backend.close(rest=False)
        backend2, *_ = make_backend(make_follower(), config_dir=arm.cfg, camera_objects={"wrist": arm.camera})
        try:
            backend2.connect(camera=True)
            frame = backend2.capture()
            assert frame is not None and frame.shape == (72, 128, 3) and not backend2.safety.paused
            arm.camera.stale = True
            assert backend2.capture() is None and backend2.safety.paused
            assert "too old" in backend2.camera_error
            arm.camera.stale = False
            assert backend2.capture() is not None and not backend2.safety.paused
        finally:
            backend2.close(rest=False)
    finally:
        backend.close(rest=False)


def test_capture_fresh_waits_for_the_camera_to_recover(arm):
    backend, *_ = make_backend(arm.follower, config_dir=arm.cfg, camera_objects={"wrist": arm.camera})
    try:
        backend.connect(camera=True)
        arm.camera.stale = True
        calls = {"n": 0}
        original = arm.camera.read_latest

        def recovering(max_age_ms=500):
            calls["n"] += 1
            if calls["n"] >= 3:
                arm.camera.stale = False
            return original(max_age_ms=max_age_ms)

        arm.camera.read_latest = recovering
        assert backend.capture_fresh(settle_s=0.4, timeout_s=2.0) is not None and calls["n"] == 3
        arm.camera.read_latest = original
        arm.camera.stale = True
        assert backend.capture_fresh(timeout_s=0.3) is None
    finally:
        backend.close(rest=False)


# ------------------------------------------------------------------------------- bus timing
def test_status_prints_the_bus_timing_and_the_estimated_tick(arm):
    result = invoke(arm, "robot", "status")
    assert result.exit_code == 0, result.output
    assert "bus: one position read p50" in result.output
    assert "control tick estimated from 20 read-only cycles" in result.output
    assert "50 Hz reachable" in result.output and "dt = 20 ms" in result.output
    assert "measured with hold sends at the start of every control command" in result.output
    assert "send_action" not in arm.follower.kinds(), "estimating the tick wrote nothing"


def test_status_json_has_the_tick_numbers(arm):
    result = invoke(arm, "robot", "status", json_out=True)
    tick = results(result.output)[-1]["tick"]
    assert tick["measured"] is False and tick["samples"] == 20 and tick["dt_s"] == 0.02
    assert tick["read_p50_ms"] >= 0 and tick["nominal_hz_reached"] is True


def test_a_slow_bus_is_called_out_in_status(arm, monkeypatch):
    import time as _time

    real = _time.perf_counter
    n = {"i": 0}

    def slow():
        n["i"] += 1
        return real() + n["i"] * 0.03

    monkeypatch.setattr("caap.backend_real.time.perf_counter", slow)
    result = invoke(arm, "robot", "status")
    assert result.exit_code == 0, result.output
    assert "NOT 50 Hz" in result.output and "as long as the simulation assumes" in result.output


def test_control_commands_print_the_measured_tick(arm):
    result = invoke(arm, "robot", "jog", "--joint", "shoulder_pan", "--delta", "3", "--yes")
    assert result.exit_code == 0, result.output
    assert "control tick measured: send + read p50" in result.output and "50 Hz reachable" in result.output
