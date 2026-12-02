"""Jog from the recorded rest pose, and no dip into the table on the way back to it.

The fake arm has the calibrated travel and the recorded rest pose of the real arm-01. Its rest pose lies
OUTSIDE the safe band with the shoulder and the elbow (a folded arm does), and from cube height the adapter's
fold takes the jaws about 1.7 cm below the height they rest at. Heights come from the kinematic model."""

from __future__ import annotations

import shutil

import pytest
from quackd_lerobot.arms import ARMS, ROBOT_TYPE
from quackd_lerobot.mock import MOCK_RANGES, MockClock
from quackd_lerobot.sim.follower import SimFollowerConfig
from robot_fakes import FakeClock, Keys, LoggedFollower, make_config
from typer.testing import CliRunner

from caap import paths
from caap.backend_real import RealBackend, save_pose, tcp_pose
from caap.cli import app
from caap.commands import robot_cmds
from caap.events import Notice
from caap.kinematics import ik
from caap.types import JOINTS

REST = {"shoulder_pan": -5.7, "shoulder_lift": -100.9, "elbow_flex": 96.4, "wrist_flex": 79.2, "wrist_roll": 0.7, "gripper": 2.5}
TRAVEL = {**MOCK_RANGES, "shoulder_lift": (-100.8, 100.8), "elbow_flex": (-96.8, 96.8)}
HOME = {"shoulder_pan": 0.0, "shoulder_lift": -60.0, "elbow_flex": 25.0, "wrist_flex": 85.0, "wrist_roll": 0.0, "gripper": 94.0}
LOOK = {"shoulder_pan": -19.0, "shoulder_lift": -61.0, "elbow_flex": 22.0, "wrist_flex": 87.0, "wrist_roll": 0.0, "gripper": 94.0}
REST_Z = tcp_pose(REST)[2]


def at_cube(x=0.20, y=0.0, gripper=60.0):
    solution = ik(x, y, 0.015, 0.0, [LOOK[j] for j in JOINTS])
    joints = solution[0] if isinstance(solution, tuple) else solution
    pose = dict(joints) if isinstance(joints, dict) else dict(zip(JOINTS, joints))
    return {**{j: float(v) for j, v in pose.items()}, "gripper": gripper}


def heights(path):
    """The model height of the jaws everywhere the arm has been."""
    return [tcp_pose(pose)[2] for pose in path]


@pytest.fixture
def world(tmp_path, monkeypatch):
    class World:
        cfg = tmp_path / "config"
        events: list = []
        made: list = []

        def arm(self, pose, *, taught=("home", "look"), **kw):
            for name in taught:
                save_pose(name, {"home": HOME, "look": LOOK}[name], self.cfg)
            config = SimFollowerConfig(disable_torque_on_disconnect=False, max_relative_target=10.0, port="COM9", id="arm-01")
            follower = LoggedFollower(
                config, travel=TRAVEL, pose=dict(pose), object_at=None, near_deg=10.0, grip_deg=30.0,
                temperature_c=30.0, motor_ids=ARMS[ROBOT_TYPE].motor_ids,
            )  # fmt: skip
            clock, keys, send, path = FakeClock(), Keys(), follower.send_action, []

            def send_and_note_where_it_is(action):
                sent = send(action)
                path.append({j: float(follower.positions[j]) for j in JOINTS})
                return sent

            follower.send_action = send_and_note_where_it_is
            self.keys, self.path = keys, path

            def build(publish=self.events.append, speed_scale=None):
                backend = RealBackend(
                    config=make_config(self.cfg, rest_pose=dict(REST)), robot=follower, key_state=keys, use_windows_keys=False,
                    install_sigint=False, clock=clock, sleep=clock.sleep, adapter_clock=MockClock(), connect_pause_s=0.0,
                    publish=publish, **({"speed_scale": speed_scale} if speed_scale else {}),
                )  # fmt: skip
                self.made.append(backend)
                return backend

            monkeypatch.setattr(robot_cmds, "_make_backend", lambda opts, out, *, speed_scale=None: build(out.event, speed_scale))
            return build, follower

    shutil.copytree(paths.config_dir(), World.cfg)
    holder = World()
    holder.events, holder.made = [], []
    yield holder
    for backend in holder.made:
        backend.close(rest=False)


def jog(world, joint, delta):
    argv = ["--config-dir", str(world.cfg), "--ui", "plain", "robot", "jog", "--joint", joint, "--delta", str(delta), "--yes"]
    return CliRunner().invoke(app, argv)


# ---------------------------------------------------------------------------------------- jog
def test_the_first_jog_starts_at_the_recorded_rest_pose(world):
    _, follower = world.arm(REST)
    result = jog(world, "shoulder_pan", 3)
    assert result.exit_code == 0, result.output
    sends = follower.sends()
    assert max(s["shoulder_pan"] for s in sends if "shoulder_pan" in s) == pytest.approx(-2.7, abs=0.2)
    for joint, rests_at in (("shoulder_lift", -100.9), ("elbow_flex", 96.4)):
        assert all(abs(s[joint] - rests_at) <= 0.3 for s in sends if joint in s), f"{joint} must not move"
    assert "rise" not in world.made[-1].sequence, "a small jog at rest must not send the arm up"
    assert not any(follower.torque.values()), "and it ends at rest, released"


def test_a_folded_joint_may_come_back_in_and_never_go_further_out(world):
    world.arm(REST)
    out = jog(world, "shoulder_lift", -3)
    assert out.exit_code == 2 and "outside the safe range" in out.output
    assert jog(world, "shoulder_lift", 10).exit_code == 0


def test_other_joints_are_still_checked(world):
    _, follower = world.arm(dict(REST, shoulder_pan=93.0))
    result = jog(world, "shoulder_pan", 10)
    assert result.exit_code == 2 and "shoulder_pan" in result.output and "shoulder_lift" not in result.output.split("outside")[0].splitlines()[-1]


# --------------------------------------------------------------------------------------- rest
def test_without_the_rise_the_fold_goes_into_the_table(world):
    """The reason for all this: the adapter's own fold from cube height, and the estimate that foresees it."""
    build, follower = world.arm(at_cube())
    backend = build()
    backend.connect()
    foreseen = backend._lowest(dict(follower.positions), REST, in_step=False)
    backend._rise_before_the_fold = lambda: None
    world.path.clear()
    backend.rest()
    lowest = min(heights(world.path))
    assert lowest < REST_Z - 0.012, "more than a centimetre below the height it rests at"
    assert foreseen == pytest.approx(lowest, abs=0.004)


@pytest.mark.parametrize("xy", [(0.20, 0.0), (0.24, 0.0), (0.18, 0.04), (0.22, 0.05)])
def test_from_cube_height_the_arm_goes_up_first(world, xy):
    build, follower = world.arm(at_cube(*xy))
    backend = build()
    backend.connect()
    world.path.clear()
    backend.close(rest=True)
    assert "rise" in backend.sequence and backend.sequence.index("rise") < backend.sequence.index("rest")
    z = heights(world.path)
    assert min(z) >= REST_Z - 0.006, "never below the height it rests at"
    assert max(z) > 0.12, "it went up to HOME"
    top = z.index(max(z))
    assert all(abs(p["gripper"] - 60.0) < 0.5 for p in world.path[: top + 1]), "the jaws stay as they are on the way up"
    assert not any(follower.torque.values()), "and the arm ends at rest, released"
    assert any(isinstance(e, Notice) and "going up to HOME first" in e.message for e in world.events)


def test_look_is_used_when_home_is_not_taught(world):
    build, _ = world.arm(at_cube(), taught=("look",))
    backend = build()
    backend.connect()
    backend.close(rest=True)
    assert any(isinstance(e, Notice) and "going up to LOOK first" in e.message for e in world.events)


def test_with_nothing_taught_all_joints_fold_in_step(world):
    build, follower = world.arm(at_cube(), taught=())
    backend = build()
    backend.connect()
    world.path.clear()
    backend.close(rest=True)
    assert min(heights(world.path)) >= REST_Z - 0.006
    assert any(isinstance(e, Notice) and "in step" in e.message for e in world.events)
    assert not any(follower.torque.values())


@pytest.mark.parametrize("pose", [HOME, LOOK, REST, dict(REST, shoulder_pan=20.0)])
def test_from_everywhere_else_the_fold_is_what_it_was(world, pose):
    build, follower = world.arm(pose)
    backend = build()
    backend.connect()
    backend.close(rest=True)
    assert "rise" not in backend.sequence and "rest" in backend.sequence
    assert not any(follower.torque.values())


def test_the_rise_is_not_part_of_an_episode_that_ran_too_long(world):
    """Ctrl-C in the middle of a trial: the 40 s of the episode may be over before the arm is home."""
    build, follower = world.arm(at_cube())
    backend = build()
    backend.connect()
    backend.safety.start_episode()
    backend._clock.t += 60.0
    backend.close(rest=True)
    assert backend.safety.stopped is None and "rise" in backend.sequence
    assert not any(follower.torque.values())


def test_esc_during_the_rise_holds_the_arm(world):
    from caap.safety import VK_ESCAPE

    build, follower = world.arm(at_cube())
    backend = build()
    backend.connect()
    original, count = follower.send_action, {"n": 0}

    def press(action):
        count["n"] += 1
        if count["n"] == 20:
            world.keys.down.add(VK_ESCAPE)
        return original(action)

    follower.send_action = press
    backend.close(rest=True)
    assert backend.safety.stopped is not None and backend.safety.stopped.reason == "estop"
    assert "rest" not in backend.sequence, "no fold after a stop"
    assert all(follower.torque.values()), "an e-stop never limps the arm"
