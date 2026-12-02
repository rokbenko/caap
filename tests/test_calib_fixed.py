"""`caap calib fixed`: teach ONE cube spot without vision (the floor rung), through the CLI, over the
real quackd adapter and its in-memory follower. No hardware."""

from __future__ import annotations

import json
import shutil

import pytest
import yaml
from robot_fakes import START, Keys, make_backend, make_follower
from test_robot_cmds import ScriptedKeys, results
from typer.testing import CliRunner

from caap import paths
from caap.backend_real import save_pose
from caap.cli import app
from caap.commands import robot_cmds
from caap.safety import VK_SPACE
from caap.types import JOINTS

runner = CliRunner()


@pytest.fixture
def arm(monkeypatch, tmp_path):
    shutil.copytree(paths.config_dir(), tmp_path / "config")

    class Holder:
        pass

    holder = Holder()
    holder.cfg = tmp_path / "config"
    holder.follower = make_follower()
    holder.keys = Keys()
    holder.backends = []

    def factory(opts, out, *, speed_scale=None):
        backend, _, _, _ = make_backend(
            holder.follower, config_dir=opts.config_dir, keys=holder.keys, publish=out.event, speed_scale=speed_scale
        )
        holder.backends.append(backend)
        return backend

    monkeypatch.setattr(robot_cmds, "_make_backend", factory)
    holder.script = lambda keys, lines=(): monkeypatch.setattr(
        robot_cmds, "_keyboard", lambda: ScriptedKeys(keys, lines)
    )
    holder.tcp = lambda value: monkeypatch.setattr("caap.backend_real.tcp_pose", lambda joints: value)
    holder.tcp((0.213, 0.041, 0.016, 7.0))
    yield holder
    for backend in holder.backends:
        backend.close(rest=False)


def invoke(arm, *argv, json_out=False):
    args = ["--config-dir", str(arm.cfg)] + (["--json"] if json_out else []) + ["--ui", "plain", *argv]
    return runner.invoke(app, args)


def camera(arm) -> dict:
    return yaml.safe_load((arm.cfg / "camera.yaml").read_text(encoding="utf-8"))


def test_calib_fixed_records_the_forward_kinematics_xy_and_switches_perception_on(arm):
    save_pose("look", START, arm.cfg)
    arm.script(["l", "3", "+", "\n"])
    result = invoke(arm, "calib", "fixed")
    assert result.exit_code == 0, result.output
    assert "FIXED cube spot (no vision)" in result.output and "Going to LOOK" in result.output
    assert "Forward kinematics: jaw pocket at x 0.2130 m, y 0.0410 m, height 0.0160 m" in result.output
    data = camera(arm)
    assert data["fixed_cube_xy"] == [0.213, 0.041]
    assert data["fixed_cube_yaw_deg"] == 0.0 and data["fixed_cube_z_m"] == 0.016
    assert set(data["fixed_cube_joints"]) == set(JOINTS)
    assert data["homography"] is None  # the other keys and their comments are untouched
    text = (arm.cfg / "camera.yaml").read_text(encoding="utf-8")
    assert "# Written by `caap calib bg`" in text and "# 3x3, pixel -> table xy" in text
    assert "Perception is now: fixed spot (no vision)" in result.output
    assert not any(arm.follower.torque.values()), "and the command ended at rest"

    # a fresh process: at the LOOK pose detect_cube() returns the spot with conf 0.5
    fresh, follower, _, _ = make_backend(make_follower(), config_dir=arm.cfg)
    try:
        fresh.connect()
        det = fresh.detect_cube()
        assert (det.x, det.y, det.yaw_deg, det.conf) == (0.213, 0.041, 0.0, 0.5)
        assert fresh.status()["perception"] == "fixed spot (no vision)"
    finally:
        fresh.close(rest=False)


def test_a_jaw_pocket_far_above_the_table_asks_for_a_second_enter(arm):
    arm.tcp((0.2, 0.0, 0.12, 0.0))
    arm.script(["\n", "\n"])
    result = invoke(arm, "calib", "fixed")
    assert result.exit_code == 0, result.output
    assert "12 cm above the table" in result.output and "Press Enter again to record it anyway" in result.output
    assert camera(arm)["fixed_cube_xy"] == [0.2, 0.0]


def test_a_jog_key_re_arms_the_height_check(arm):
    arm.tcp((0.2, 0.0, 0.12, 0.0))
    arm.script(["\n", "+", "\n", "\n"])
    result = invoke(arm, "calib", "fixed")
    assert result.exit_code == 0, result.output
    assert result.output.count("Press Enter again to record it anyway") == 2


def test_without_kinematics_the_operator_types_a_ruler_measurement(arm):
    arm.tcp(None)
    arm.script(["\n"], lines=["21.5 4.0"])
    result = invoke(arm, "calib", "fixed")
    assert result.exit_code == 0, result.output
    assert "measure the cube centre with a ruler" in result.output
    data = camera(arm)
    assert data["fixed_cube_xy"] == [0.215, 0.04] and data["fixed_cube_z_m"] is None


def test_unusable_typed_input_saves_nothing(arm):
    arm.tcp(None)
    before = (arm.cfg / "camera.yaml").read_text(encoding="utf-8")
    arm.script(["\n"], lines=["abc", "1 2 3", "500 0"])
    result = invoke(arm, "calib", "fixed")
    assert result.exit_code == 2, result.output
    assert "nothing saved" in result.output
    assert (arm.cfg / "camera.yaml").read_text(encoding="utf-8") == before


def test_q_quits_without_saving(arm):
    before = (arm.cfg / "camera.yaml").read_text(encoding="utf-8")
    arm.script(["2", "+", "q"])
    result = invoke(arm, "calib", "fixed")
    assert result.exit_code == 0 and "Quit without saving" in result.output
    assert (arm.cfg / "camera.yaml").read_text(encoding="utf-8") == before


def test_space_is_the_estop_while_teaching_the_spot(arm):
    before = (arm.cfg / "camera.yaml").read_text(encoding="utf-8")
    arm.script(["1", lambda: arm.keys.down.add(VK_SPACE), None])
    result = invoke(arm, "calib", "fixed")
    assert result.exit_code == 3 and "E-STOP pressed" in result.output
    assert all(arm.follower.torque.values())
    assert (arm.cfg / "camera.yaml").read_text(encoding="utf-8") == before


def test_a_missing_look_pose_is_a_warning_not_an_error(arm):
    arm.script(["\n"])
    result = invoke(arm, "calib", "fixed")
    assert result.exit_code == 0
    assert "LOOK is not taught yet" in result.output and "caap robot teach --name look" in result.output


def test_json_result_carries_the_spot(arm):
    arm.script(["\n"])
    result = invoke(arm, "calib", "fixed", json_out=True)
    assert result.exit_code == 0, result.output
    final = results(result.output)[-1]
    assert final["type"] == "Result" and final["command"] == "calib fixed" and final["ok"] is True
    assert final["fixed_cube_xy"] == [0.213, 0.041]
    json.dumps(final)


def test_status_prints_the_perception_line(arm):
    (arm.cfg / "camera.yaml").write_text("fixed_cube_xy: [0.2, 0.05]\n", encoding="utf-8")
    result = invoke(arm, "robot", "status")
    assert result.exit_code == 0, result.output
    assert "perception: fixed spot (no vision)" in result.output
    result2 = invoke(arm, "robot", "status", json_out=True)
    assert results(result2.output)[-1]["perception"] == "fixed spot (no vision)"
