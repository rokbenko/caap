"""`caap robot status|home|jog|teach` through the CLI, over the REAL quackd adapter and its in-memory
follower. No hardware, no serial port. The backend and the keyboard are the two seams."""

from __future__ import annotations

import json
import shutil

import pytest
from robot_fakes import REST, START, Keys, make_backend, make_follower
from typer.testing import CliRunner

from caap import paths
from caap.backend_real import load_poses, save_pose
from caap.cli import app
from caap.commands import robot_cmds
from caap.safety import VK_SPACE
from caap.types import JOINTS

runner = CliRunner()
BODY = [j for j in JOINTS if j != "gripper"]


class ScriptedKeys:
    """Console keys from a script. A callable entry runs when reached and yields no key (a tick)."""

    interactive = True

    def __init__(self, script, lines=()):
        self.script = list(script)
        self.lines = list(lines)

    def read_line(self, prompt=""):
        if not self.lines:
            raise EOFError("no typed line scripted")
        return self.lines.pop(0)

    def read(self, timeout=None):
        if not self.script:
            raise EOFError("script ended")
        item = self.script.pop(0)
        if callable(item):
            item()
            return None
        return item

    def wait_enter(self):
        pass


@pytest.fixture
def cfg(tmp_path):
    shutil.copytree(paths.config_dir(), tmp_path / "config")
    return tmp_path / "config"


@pytest.fixture
def arm(monkeypatch, cfg):
    """A fake arm behind the real adapter; ``arm.follower`` / ``arm.keys`` / ``arm.backends``."""

    class Arm:
        follower = make_follower()
        keys = Keys()
        backends: list = []

    holder = Arm()
    holder.follower = make_follower()
    holder.keys = Keys()
    holder.backends = []

    def factory(opts, out, *, speed_scale=None):
        backend, _, _, _ = make_backend(
            holder.follower,
            config_dir=opts.config_dir,
            keys=holder.keys,
            publish=out.event,
            speed_scale=speed_scale,
        )
        holder.backends.append(backend)
        return backend

    monkeypatch.setattr(robot_cmds, "_make_backend", factory)
    holder.script = lambda keys, lines=(): monkeypatch.setattr(
        robot_cmds, "_keyboard", lambda: ScriptedKeys(keys, lines)
    )
    holder.cfg = cfg
    holder.script([])
    yield holder
    for backend in holder.backends:
        backend.close(rest=False)


def invoke(arm, *argv, json_out=False):
    args = ["--config-dir", str(arm.cfg)] + (["--json"] if json_out else []) + ["--ui", "plain", *argv]
    return runner.invoke(app, args)


def results(output: str) -> list[dict]:
    rows = []
    for line in output.splitlines():
        line = line.strip()
        if line.startswith("{"):
            rows.append(json.loads(line))
    return rows


# ------------------------------------------------------------------------------------- status
def test_status_is_read_only_and_says_so(arm):
    result = invoke(arm, "robot", "status")
    assert result.exit_code == 0, result.output
    assert "Nothing will move and no torque changes" in result.output
    assert "Status OK" in result.output and "shoulder_pan" in result.output
    kinds = arm.follower.kinds()
    assert "connect" not in kinds and "send_action" not in kinds
    assert "bus.enable_torque" not in kinds and "bus.disable_torque" not in kinds
    assert arm.follower.log[-1] == ("bus.disconnect", ((), {"disable_torque": False}))
    assert all(arm.follower.torque.values())


def test_status_json_is_one_result_with_the_joints(arm):
    result = invoke(arm, "robot", "status", json_out=True)
    assert result.exit_code == 0, result.output
    rows = results(result.output)
    assert all("type" in r for r in rows)
    final = rows[-1]
    assert final["type"] == "Result" and final["command"] == "robot status" and final["ok"] is True
    assert final["joints"]["elbow_flex"] == pytest.approx(80.0, abs=0.1)
    assert final["torque"] is True and final["errors"] == []


def test_status_exits_1_when_a_check_fails(arm):
    arm.follower.temperature["wrist_flex"] = 80.0
    result = invoke(arm, "robot", "status")
    assert result.exit_code == 1
    assert "hot joints: wrist_flex" in result.output


def test_status_reports_a_missing_arm_with_exit_5(arm):
    def refuse():
        raise ConnectionError("Could not connect on port 'COM9'")

    arm.follower.bus.connect = lambda handshake=True: refuse()
    result = invoke(arm, "robot", "status")
    assert result.exit_code == 5, result.output
    assert "could not connect" in result.output.lower()


# --------------------------------------------------------------------------------------- home
def test_home_needs_a_taught_pose(arm):
    result = invoke(arm, "robot", "home", "--yes")
    assert result.exit_code == 2
    assert "caap robot teach --name home" in result.output
    assert not arm.follower.sends(), "the arm was never touched"


def test_home_prints_what_will_move_moves_then_returns_to_rest(arm):
    home = dict(START, shoulder_pan=20.0, wrist_flex=30.0)
    save_pose("home", home, arm.cfg)
    result = invoke(arm, "robot", "home", "--yes")
    assert result.exit_code == 0, result.output
    assert "Move to HOME" in result.output and "E-stop: press Esc or Space" in result.output
    sends = arm.follower.sends()
    assert any(abs(s["shoulder_pan"] - 20.0) < 1.0 and abs(s["wrist_flex"] - 30.0) < 1.0 for s in sends)
    assert arm.follower.positions["shoulder_lift"] == pytest.approx(REST["shoulder_lift"], abs=5.1)
    assert not any(arm.follower.torque.values()), "ends at rest, where the adapter lets go"
    assert "Returning to the rest pose" in result.output


def test_home_asks_before_moving_and_q_cancels(arm):
    save_pose("home", dict(START, shoulder_pan=20.0), arm.cfg)
    arm.script(["q"])
    result = invoke(arm, "robot", "home")
    assert result.exit_code == 0
    assert "Cancelled: nothing moved" in result.output
    assert all(abs(s["shoulder_pan"] - 20.0) > 1.0 for s in arm.follower.sends()), "never went to HOME"


def test_home_refuses_a_pose_outside_the_safe_range(arm):
    save_pose("home", dict(START, wrist_roll=179.0), arm.cfg)
    result = invoke(arm, "robot", "home", "--yes")
    assert result.exit_code == 2
    assert "outside the safe range" in result.output and "caap robot teach --name home" in result.output
    assert all(abs(s["wrist_roll"]) < 1.0 for s in arm.follower.sends()), "never went towards the bad pose"


def test_home_speed_scale_is_validated(arm):
    assert invoke(arm, "robot", "home", "--speed-scale", "1.5").exit_code == 2
    assert invoke(arm, "robot", "home", "--speed-scale", "0").exit_code == 2


# ---------------------------------------------------------------------------------------- jog
def test_jog_moves_one_joint_with_the_estop_armed_then_rests(arm):
    result = invoke(arm, "robot", "jog", "--joint", "shoulder_pan", "--delta", "3", "--yes")
    assert result.exit_code == 0, result.output
    assert "Jog shoulder_pan by +3" in result.output and "Only shoulder_pan will move" not in result.output
    jogged = [s for s in arm.follower.sends() if abs(s["shoulder_pan"] - 3.0) < 0.2]
    assert jogged and all(abs(s["elbow_flex"] - START["elbow_flex"]) < 1e-6 for s in jogged)
    assert arm.backends[0].sequence[:3] == ["install_estop", "connect", "hold"]
    assert not any(arm.follower.torque.values())


def test_jog_json_has_the_plan_and_a_result(arm):
    result = invoke(arm, "robot", "jog", "--joint", "wrist_roll", "--delta", "-5", "--yes", json_out=True)
    assert result.exit_code == 0, result.output
    final = results(result.output)[-1]
    assert final["type"] == "Result" and final["command"] == "robot jog" and final["ok"] is True
    assert final["joint"] == "wrist_roll" and final["after"] == pytest.approx(-5.0, abs=0.3)
    assert {r["joint"] for r in final["plan"]} == set(JOINTS)


def test_jog_refuses_bad_arguments_before_connecting(arm):
    for argv in (
        ["--joint", "elbow", "--delta", "3"],
        ["--joint", "shoulder_pan", "--delta", "0"],
        ["--joint", "shoulder_pan", "--delta", "45"],
        ["--joint", "gripper", "--delta", "60"],
    ):
        result = invoke(arm, "robot", "jog", *argv, "--yes")
        assert result.exit_code == 2, argv
    assert not arm.backends, "nothing was built, nothing connected"


def test_jog_refuses_to_leave_the_safe_range(arm):
    arm.follower.positions["shoulder_pan"] = 93.0
    result = invoke(arm, "robot", "jog", "--joint", "shoulder_pan", "--delta", "10", "--yes")
    assert result.exit_code == 2
    assert "outside the safe range" in result.output


def test_estop_during_a_jog_holds_where_it_stopped_and_exits_3(arm):
    original = arm.follower.send_action
    count = {"n": 0}

    def press_after_120_ticks(action):
        count["n"] += 1
        if count["n"] == 9 + 120:  # past the connect hold, the 8 measurement sends and 120 jog ticks
            arm.keys.down.add(VK_SPACE)
        return original(action)

    arm.follower.send_action = press_after_120_ticks
    result = invoke(arm, "robot", "jog", "--joint", "shoulder_pan", "--delta", "25", "--yes", "--duration", "6")
    assert result.exit_code == 3, result.output
    assert "E-STOP pressed" in result.output
    assert "held where it stopped" in result.output and "torque stays on" in result.output
    assert all(arm.follower.torque.values()), "an e-stop never limps the arm"
    assert arm.follower.log[-1] == ("disconnect", False)
    assert arm.follower.positions["shoulder_pan"] > 0.5 and arm.follower.positions["shoulder_lift"] == START["shoulder_lift"]
    held = dict(arm.follower.positions)
    assert arm.follower.sends()[-1] == {j: held[j] for j in BODY}


def test_ctrl_c_during_a_jog_holds_then_rests_and_exits_130(arm):
    original = arm.follower.send_action
    count = {"n": 0}

    def flag_ctrl_c(action):
        count["n"] += 1
        if count["n"] == 9 + 120:
            arm.backends[0].safety.interrupt()
        return original(action)

    arm.follower.send_action = flag_ctrl_c
    result = invoke(arm, "robot", "jog", "--joint", "shoulder_pan", "--delta", "25", "--yes", "--duration", "6")
    assert result.exit_code == 130, result.output
    assert "returning to the rest pose" in result.output.lower()
    assert arm.follower.positions["shoulder_lift"] == pytest.approx(REST["shoulder_lift"], abs=5.1)
    assert not any(arm.follower.torque.values()), "after Ctrl-C the arm went home and rested"


# --------------------------------------------------------------------------------------- teach
def test_teach_jogs_by_key_and_saves_the_pose(arm):
    arm.script(["3", "+", "+", "]", "-", "p", "\n"])
    result = invoke(arm, "robot", "teach", "--name", "look")
    assert result.exit_code == 0, result.output
    assert "Teaching LOOK" in result.output and "Saved LOOK" in result.output
    pose = load_poses(arm.cfg)["look"]
    # elbow_flex: 80 +2 +2 (step 2) then ] -> 5, then - -> -5 : 79.0
    assert pose["elbow_flex"] == pytest.approx(79.0, abs=0.3)
    assert pose["shoulder_pan"] == pytest.approx(START["shoulder_pan"], abs=0.3)
    assert "# camera looks down" in (arm.cfg / "poses.yaml").read_text(encoding="utf-8")
    assert not any(arm.follower.torque.values()), "and it returned to rest"
    assert all(s["elbow_flex"] <= 80.0 + 4.1 for s in arm.follower.sends()[:40])


def test_teach_never_limps_the_arm_while_teaching(arm):
    torque_while = []
    original = arm.follower.send_action

    def watch(action):
        torque_while.append(all(arm.follower.torque.values()))
        return original(action)

    arm.follower.send_action = watch
    arm.script(["1", "+", "\n"])
    result = invoke(arm, "robot", "teach", "--name", "home")
    assert result.exit_code == 0, result.output
    assert torque_while and all(torque_while)
    assert "bus.disable_torque" not in arm.follower.kinds()[: arm.follower.kinds().index("disconnect")]


def test_teach_q_quits_without_saving(arm):
    arm.script(["1", "+", "q"])
    result = invoke(arm, "robot", "teach", "--name", "bowl")
    assert result.exit_code == 0
    assert "Quit without saving" in result.output
    assert load_poses(arm.cfg)["bowl"] is None


def test_teach_goes_to_a_taught_pose_and_warns_about_an_untaught_one(arm):
    save_pose("home", dict(START, shoulder_pan=15.0), arm.cfg)
    arm.script(["l", "h", "\n"])
    result = invoke(arm, "robot", "teach", "--name", "check")
    assert result.exit_code == 0, result.output
    assert "LOOK is not taught yet" in result.output and "Going to HOME" in result.output
    assert load_poses(arm.cfg)["check"]["shoulder_pan"] == pytest.approx(15.0, abs=0.5)


def test_teach_stops_at_the_safe_limit_and_says_so(arm):
    arm.follower.positions["shoulder_pan"] = 94.0
    arm.script(["1", "20", "+", "\n"])  # a bad key "20" is ignored; + jogs from 94 towards 95
    result = invoke(arm, "robot", "teach", "--name", "look")
    assert result.exit_code == 0, result.output
    assert load_poses(arm.cfg)["look"]["shoulder_pan"] <= 95.0 + 0.1


def test_space_while_idle_in_teach_is_an_estop(arm):
    arm.script(["1", lambda: arm.keys.down.add(VK_SPACE), None, None])
    result = invoke(arm, "robot", "teach", "--name", "look")
    assert result.exit_code == 3, result.output
    assert "E-STOP pressed" in result.output
    assert all(arm.follower.torque.values())
    assert load_poses(arm.cfg)["look"] is None


def test_teach_rejects_an_unknown_pose_name_before_connecting(arm):
    result = invoke(arm, "robot", "teach", "--name", "table")
    assert result.exit_code == 2 and not arm.backends


def test_freedrive_is_gone_and_points_at_teach(arm):
    result = invoke(arm, "robot", "freedrive", "--name", "home")
    assert result.exit_code == 2
    assert "caap robot teach --name home" in result.output and not arm.backends


def test_calibration_commands_check_their_preconditions_before_connecting(arm):
    for argv in (["calib", "bg", "--yes"], ["calib", "spots"]):
        assert invoke(arm, *argv).exit_code == 2, argv  # LOOK is not taught in this fresh config
    assert not arm.follower.log, "nothing was connected"


def test_help_lists_the_commands():
    out = runner.invoke(app, ["robot", "--help"]).output
    for name in ("status", "home", "jog", "teach", "look"):
        assert name in out
    calib = runner.invoke(app, ["calib", "--help"]).output
    for name in ("bg", "spots", "fixed"):
        assert name in calib
    assert "freedrive" not in out  # hidden
