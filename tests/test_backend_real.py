"""RealBackend over the REAL quackd adapter (LeRobotReal) and quackd's in-memory follower.

The follower is a fake LeRobot robot; the adapter code under test is the real one. The tests assert
the ORDER of operations: e-stop installed, connect(calibrate=False), hold, then nothing until the
first explicit command; torque only released at rest; read-only status writes nothing.
No hardware, no serial port, no camera."""

from __future__ import annotations

import pytest
from robot_fakes import REST, START, SlowMockClock, make_backend, make_config, make_follower

from caap.backend_real import (
    HardwareError,
    RealBackend,
    load_poses,
    read_registry,
    save_pose,
)
from caap.events import Notice
from caap.safety import VK_ESCAPE, VK_SPACE, SafetyTrip
from caap.types import JOINTS, SafetyStop

BODY = [j for j in JOINTS if j != "gripper"]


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


# ---------------------------------------------------------------------------------------- connect
def test_connect_order_estop_then_connect_then_hold_then_nothing(rig):
    backend, follower, _, _ = rig()
    backend.connect()
    # what quackd's adapter asked of LeRobot, in order: connect(calibrate=False) first
    assert follower.log[0] == ("connect", False)
    kinds = follower.kinds()
    first_send = kinds.index("send_action")
    assert "get_observation" in kinds[:first_send], "read the present position BEFORE writing the goal"
    hold = follower.sends()[0]
    assert hold == {j: START[j] for j in BODY}, "the first goal is the present position of the body joints"
    # the backend's own order: the e-stop is installed before the arm is touched
    assert backend.sequence[:3] == ["install_estop", "connect", "hold"]
    assert backend.safety.installed and backend.safety.held
    # no motion before the first explicit command: every send so far equals the present pose
    assert all(send == {j: START[j] for j in send} for send in follower.sends())
    assert follower.positions == START


def test_connect_never_calibrates_and_keeps_torque_on_disconnect_off(rig):
    backend, follower, _, _ = rig()
    backend.connect()
    assert follower.log[0] == ("connect", False)  # calibrate=False: the default would call input()
    assert follower.config.disable_torque_on_disconnect is False
    assert follower.config.max_relative_target == 10.0  # LeRobot's per-send backstop
    assert all(follower.torque.values())


def test_connect_measures_the_tick_and_exposes_it(rig):
    backend, *_ = rig()
    assert backend.dt == 0.02  # nominal until measured
    backend.connect()
    assert backend.dt >= 0.02 and backend.dt == backend.safety.dt
    assert backend.tick_stats["samples"] == 8
    assert {"dt_s", "send_plus_read_p50_ms", "send_plus_read_p90_ms"} <= set(backend.tick_stats)


def test_a_slow_bus_lengthens_dt_and_says_so(rig, monkeypatch):
    events: list = []
    backend, follower, _, _ = rig(events=events)
    import time as _time

    real = _time.perf_counter
    ticks = {"n": 0}

    def slow() -> float:  # every call to perf_counter inside the measurement advances 30 ms
        ticks["n"] += 1
        return real() + ticks["n"] * 0.03

    monkeypatch.setattr("caap.backend_real.time.perf_counter", slow)
    backend.connect()
    assert backend.dt > 0.02
    assert any(isinstance(e, Notice) and "not 50 Hz" in e.message for e in events)
    assert backend.safety.dt == backend.dt  # the speed cap follows the real tick


def test_connect_failure_is_a_hardware_error_with_exit_code_5(rig):
    backend, follower, _, _ = rig()

    def refuse(calibrate: bool = True) -> None:
        follower.log.append(("connect", calibrate))
        raise ConnectionError("Could not connect on port 'COM9'. Make sure you are using the correct port.")

    follower.connect = refuse
    with pytest.raises(HardwareError) as e:
        backend.connect()
    assert e.value.exit_code == 5 and "COM9" in str(e.value)
    assert follower.kinds().count("connect") == 3  # the adapter's own retries
    assert not follower.sends(), "nothing was written to an arm that never connected"
    assert not backend.connected


def test_no_port_is_a_usage_error_before_anything_is_opened(monkeypatch):
    monkeypatch.delenv("CAAP_ROBOT_PORT", raising=False)
    monkeypatch.setenv("QUACKD_REGISTRY_DIR", "Z:/nowhere")
    cfg = make_config(port=None)
    cfg.port = None
    backend = RealBackend(config=cfg, use_windows_keys=False, install_sigint=False)
    with pytest.raises(HardwareError) as e:
        backend.connect()
    assert e.value.exit_code == 2 and "CAAP_ROBOT_PORT" in str(e.value)


# ------------------------------------------------------------------------------------------ ticks
def test_set_joints_is_one_paced_tick_and_returns_the_observation(rig):
    backend, follower, _, clock = rig()
    backend.connect()
    t0 = clock()
    obs = backend.set_joints(dict(START, shoulder_pan=1.0))
    assert set(obs) == set(JOINTS)
    assert obs["shoulder_pan"] == pytest.approx(1.0)
    assert clock() - t0 == pytest.approx(backend.dt, abs=0.011)  # paced to the tick
    assert follower.sends()[-1]["shoulder_pan"] == pytest.approx(1.0)


def test_set_joints_is_rate_limited_by_the_speed_scale(rig):
    backend, follower, _, _ = rig(speed_scale=0.5)
    backend.connect()
    obs = backend.set_joints(dict(START, shoulder_pan=40.0))
    cap = backend.safety.step_cap("shoulder_pan")
    assert obs["shoulder_pan"] == pytest.approx(cap)
    assert cap == pytest.approx(1.8)
    backend.speed_scale = 1.0
    obs2 = backend.set_joints(dict(START, shoulder_pan=40.0))
    assert obs2["shoulder_pan"] - obs["shoulder_pan"] == pytest.approx(2.4)


def test_nothing_is_sent_when_the_safety_layer_refuses(rig):
    backend, follower, _, _ = rig()
    backend.connect()
    sends = len(follower.sends())
    with pytest.raises(SafetyStop):
        backend.set_joints(dict(START, wrist_roll=float("nan")))
    # the refusal is followed by a hold (the present position), never by the bad target
    assert all(send == {j: START[j] for j in send} for send in follower.sends()[sends:])


def test_move_joints_arrives_in_minimum_jerk_steps(rig):
    backend, follower, _, clock = rig(speed_scale=0.5)
    backend.connect()
    target = dict(START, shoulder_pan=30.0, elbow_flex=60.0)
    seen: list[float] = []
    final = backend.move_joints(target, on_tick=lambda o: seen.append(o["shoulder_pan"]))
    assert final["shoulder_pan"] == pytest.approx(30.0, abs=0.5)
    assert final["elbow_flex"] == pytest.approx(60.0, abs=0.5)
    steps = [b - a for a, b in zip(seen, seen[1:])]
    assert max(steps) <= backend.safety.step_cap("shoulder_pan") + 1e-6
    assert all(s >= -1e-6 for s in steps), "monotonic: no overshoot"
    duration = len(seen) * backend.dt
    assert duration >= 30.0 * 1.875 / (120.0 * 0.5) - 0.1  # no faster than the speed scale allows


def test_describe_move_says_what_will_move_and_flags_the_limits(rig):
    backend, *_ = rig()
    backend.connect()
    plan = backend.describe_move(dict(START, shoulder_pan=20.0, wrist_roll=179.0))
    rows = {r["joint"]: r for r in plan["rows"]}
    assert rows["shoulder_pan"]["delta"] == pytest.approx(20.0)
    assert plan["duration_s"] >= 0.4
    assert any("wrist_roll" in v for v in plan["violations"])


# ---------------------------------------------------------------------------------- stops, trips
def test_estop_holds_the_pose_through_the_adapter_and_raises(rig):
    events: list = []
    backend, follower, keys, _ = rig(events=events)
    backend.connect()
    pressed = {"done": False}

    def press_after_a_few_ticks(obs):
        if not pressed["done"] and obs["shoulder_pan"] > 4.0:
            keys.down.add(VK_SPACE)
            pressed["done"] = True

    with pytest.raises(SafetyTrip) as e:
        backend.move_joints(dict(START, shoulder_pan=60.0), on_tick=press_after_a_few_ticks)
    assert e.value.reason == "estop"
    held_at = dict(follower.positions)
    last = follower.sends()[-1]
    assert last == {j: held_at[j] for j in BODY}, "the last goal sent is the present position: a hold"
    assert backend.last_trip is e.value
    assert backend.sequence[-2:] == ["trip:estop", "hold_after_trip"]
    assert all(follower.torque.values()), "an e-stop holds; it never limps the arm"
    assert any(isinstance(ev, Notice) and "SAFETY STOP" in ev.message for ev in events)
    # latched: the arm gets nothing more until the operator re-arms
    sends = len(follower.sends())
    keys.down.clear()
    with pytest.raises(SafetyTrip):
        backend.set_joints(dict(START, shoulder_pan=0.0))
    assert follower.sends()[sends:] == [{j: held_at[j] for j in BODY}] * (len(follower.sends()) - sends)


def test_escape_key_also_stops(rig):
    backend, _, keys, _ = rig()
    backend.connect()
    keys.down.add(VK_ESCAPE)
    with pytest.raises(SafetyTrip) as e:
        backend.set_joints(START)
    assert e.value.reason == "estop"


def test_clear_stop_rearms_after_a_hold(rig):
    backend, follower, keys, _ = rig()
    backend.connect()
    keys.down.add(VK_SPACE)
    with pytest.raises(SafetyTrip):
        backend.set_joints(START)
    keys.down.clear()
    backend.clear_stop()
    obs = backend.set_joints(dict(START, shoulder_pan=1.0))
    assert obs["shoulder_pan"] == pytest.approx(1.0)


def test_ctrl_c_flag_stops_with_exit_130(rig):
    backend, _, _, _ = rig()
    backend.connect()
    backend.safety.interrupt()
    with pytest.raises(SafetyTrip) as e:
        backend.set_joints(START)
    assert e.value.reason == "sigint" and e.value.exit_code == 130


def test_tracking_watchdog_trips_on_a_stuck_joint_and_holds(rig):
    backend, follower, _, _ = rig(speed_scale=1.0)
    backend.connect()
    follower.stuck.add("shoulder_pan")  # the servo takes the goal and never moves
    with pytest.raises(SafetyTrip) as e:
        backend.move_joints(dict(START, shoulder_pan=90.0), min_duration_s=3.0)
    assert e.value.reason == "tracking"
    assert backend.safety.max_track_err_deg > 25.0
    assert follower.sends()[-1]["shoulder_pan"] == pytest.approx(START["shoulder_pan"])  # hold = present


def test_episode_timeout_stops_the_arm(rig):
    backend, follower, _, clock = rig()
    backend.connect()
    backend.reset()
    clock.t += 41.0
    with pytest.raises(SafetyTrip) as e:
        backend.set_joints(START)
    assert e.value.reason == "timeout"


def test_a_serial_failure_during_a_tick_becomes_a_hold_and_a_stop(rig):
    backend, follower, _, _ = rig()
    backend.connect()
    original = follower.send_action

    def broken(action):
        raise ConnectionError("Incorrect status packet!")

    follower.send_action = broken
    with pytest.raises(SafetyTrip) as e:
        backend.set_joints(dict(START, shoulder_pan=2.0))
    assert e.value.reason == "serial"
    follower.send_action = original


# --------------------------------------------------------------------------------- rest and close
def test_close_returns_to_rest_then_releases_torque_only_there(rig):
    backend, follower, _, _ = rig()
    backend.connect()
    backend.move_joints(dict(START, shoulder_pan=25.0))
    backend.close()
    # the adapter calls the arm "at rest" within its 5 degree tolerance (verbs.TOL_DEG)
    assert follower.positions["shoulder_lift"] == pytest.approx(REST["shoulder_lift"], abs=5.1)
    assert follower.positions["shoulder_pan"] == pytest.approx(REST["shoulder_pan"], abs=5.1)
    assert not any(follower.torque.values()), "at rest the adapter lets go (the arm rests folded)"
    assert backend.rest_result.reached
    assert follower.config.max_relative_target == 10.0, "the reduced rest step is restored"
    kinds = follower.kinds()
    assert kinds[-1] == "disconnect" and follower.log[-1] == ("disconnect", True)
    assert backend.sequence[-2:] == ["rest", "close"]


def test_the_rest_move_is_slower_than_a_normal_send(rig):
    backend, follower, _, _ = rig()
    backend.connect()
    sends_before = len(follower.sends())
    backend.close()
    steps = [abs(s["shoulder_lift"] - START["shoulder_lift"]) for s in follower.sends()[sends_before:]]
    # LeRobot caps each send relative to the present reading at the rest step (5 deg), not at 10
    assert follower.positions["shoulder_lift"] == pytest.approx(-90.0, abs=5.1)
    assert max(steps) <= 10.0 + 1e-6


def test_close_without_rest_keeps_torque_away_from_the_rest_pose(rig):
    backend, follower, _, _ = rig()
    backend.connect()
    backend.move_joints(dict(START, shoulder_pan=25.0))
    backend.close(rest=False)
    assert all(follower.torque.values()), "an arm that is not at rest is never let go of"
    assert follower.log[-1] == ("disconnect", False)
    assert backend.close_note, "the adapter says why torque was kept"


def test_close_after_an_estop_does_not_drive_the_arm(rig):
    events: list = []
    backend, follower, keys, _ = rig(events=events)
    backend.connect()
    keys.down.add(VK_SPACE)
    with pytest.raises(SafetyTrip):
        backend.set_joints(START)
    sends = len(follower.sends())
    backend.close()  # rest=True is the default, but a stopped arm is not driven anywhere
    assert "rest" not in backend.sequence
    assert all(follower.torque.values())
    assert all(send == {j: START[j] for j in send} for send in follower.sends()[sends:])
    assert any(isinstance(e, Notice) and "not driving to rest" in e.message for e in events)


def test_e_stop_during_the_rest_move_cancels_it_and_holds(rig):
    backend, follower, keys, _ = rig()
    backend.connect()
    backend.move_joints(dict(START, shoulder_pan=40.0, shoulder_lift=-20.0, elbow_flex=20.0))
    backend.adapter.clock = SlowMockClock()  # the rest move now lasts long enough to be polled
    keys.down.add(VK_SPACE)  # pressed before the rest move starts: the first poll sees the edge
    with pytest.raises(SafetyTrip) as e:
        backend.rest()
    assert e.value.reason == "estop"
    assert all(follower.torque.values())
    assert follower.positions["shoulder_pan"] > 10.0, "the move was cancelled before it arrived"
    held = dict(follower.positions)
    assert follower.sends()[-1] == {j: held[j] for j in BODY}, "and the arm was held where it stopped"


# ---------------------------------------------------------------------------------- read only
def test_readonly_connect_writes_nothing_and_never_touches_torque(rig):
    backend, follower, _, _ = rig()
    backend.connect(readonly=True)
    status = backend.status()
    backend.close()
    kinds = follower.kinds()
    assert "connect" not in kinds, "LeRobot's connect() runs configure(): it re-enables torque"
    assert "send_action" not in kinds
    assert "bus.enable_torque" not in kinds and "bus.disable_torque" not in kinds
    assert kinds[0] == "bus.connect"
    assert all(follower.torque.values()) and follower.positions == START
    assert status["joints"]["shoulder_pan"] == pytest.approx(START["shoulder_pan"], abs=0.1)
    assert status["torque"] is True and not status["errors"]
    assert follower.log[-1] == ("bus.disconnect", ((), {"disable_torque": False}))
    assert not follower.is_connected


def test_a_readonly_connection_refuses_to_move(rig):
    backend, *_ = rig()
    backend.connect(readonly=True)
    with pytest.raises(HardwareError) as e:
        backend.set_joints(START)
    assert e.value.exit_code == 2


def test_readonly_without_a_calibration_file_is_refused(rig):
    backend, follower, _, _ = rig()
    follower.calibration = {}
    with pytest.raises(HardwareError) as e:
        backend.connect(readonly=True)
    assert "calibration" in str(e.value)


# ------------------------------------------------------------------------------------------ status
def test_status_reports_joints_torque_temperature_timing_and_safety(rig):
    backend, follower, _, _ = rig()
    backend.connect()
    status = backend.status()
    assert status["ok"] is True and status["errors"] == []
    assert status["joints"]["elbow_flex"] == pytest.approx(80.0, abs=0.1)
    assert status["torque"] is True and status["temperature_c"]["gripper"] == 30
    assert status["safety"]["held"] and status["safety"]["installed"]
    assert "bus_call" in status and status["dt_s"] == backend.dt
    assert status["travel_deg"]["shoulder_pan"] == [-100.0, 100.0]


def test_status_names_hot_joints_and_stops(rig):
    backend, follower, keys, _ = rig()
    backend.connect()
    follower.temperature["elbow_flex"] = 75.0
    keys.down.add(VK_SPACE)
    with pytest.raises(SafetyTrip):
        backend.set_joints(START)
    status = backend.status()
    assert status["ok"] is False
    assert any("hot joints: elbow_flex" in e for e in status["errors"])
    assert any(e.startswith("stopped:") for e in status["errors"])


def test_status_never_raises_when_the_arm_goes_silent(rig):
    backend, follower, _, _ = rig()
    backend.connect()
    follower.unread = "Incorrect status packet!"  # the torque register stops answering
    status = backend.status()
    assert isinstance(status, dict) and "errors" in status


# --------------------------------------------------------------------------- protocol and poses
def test_reset_returns_the_configured_scene_and_starts_the_episode(rig):
    backend, *_ = rig()
    backend.connect()
    scene = backend.reset()
    assert scene.bowl_xy == (0.22, -0.08) and scene.spawn_region == (0.15, 0.25, 0.02, 0.10)
    assert backend.safety.episode_elapsed() is not None


def test_backend_satisfies_the_robotbackend_protocol(rig):
    from caap.backend_base import RobotBackend

    backend, *_ = rig()
    assert isinstance(backend, RobotBackend)
    assert backend.name == "real" and backend.dt == 0.02


def test_is_holding_follows_the_gripper_closing_on_something(rig):
    follower = make_follower(object_at={"shoulder_pan": 0.0, "shoulder_lift": -80.0, "elbow_flex": 80.0})
    backend, follower, _, _ = rig(follower=follower)
    backend.connect()
    for _ in range(8):  # open wide first: the fake's jaws only stop on an object when closing past it
        backend.set_joints(dict(START, gripper=90.0))
    assert backend.is_holding() is False
    for _ in range(12):  # close the gripper on the object between the jaws
        backend.set_joints(dict(START, gripper=0.0))
    assert follower.held and backend.is_holding() is True
    assert backend.gripper_at_grasp == pytest.approx(30.0, abs=0.5)


def test_at_pose_and_go_to_pose(rig, tmp_path):
    import shutil

    from caap import paths

    shutil.copytree(paths.config_dir(), tmp_path / "config")
    save_pose("look", dict(START, shoulder_pan=10.0), tmp_path / "config")
    backend, *_ = rig(config_dir=tmp_path / "config")
    backend.connect()
    assert backend.poses["look"] is not None and not backend.at_pose("look")
    with pytest.raises(HardwareError) as e:
        backend.go_to_pose("bowl")
    assert "robot teach --name bowl" in str(e.value)
    backend.go_to_pose("look")
    assert backend.at_pose("look")


def test_save_pose_keeps_comments_and_roundtrips(tmp_path):
    path = tmp_path / "poses.yaml"
    path.write_text(
        "# header\nhome: null\nlook: null    # camera looks down\nbowl: null\ncheck: null\n",
        encoding="utf-8",
    )
    save_pose("look", dict(START, shoulder_pan=12.34), tmp_path)
    text = path.read_text(encoding="utf-8")
    assert "# header" in text and "# camera looks down" in text and "home: null" in text
    poses = load_poses(tmp_path)
    assert poses["look"] == dict(START, shoulder_pan=12.34)  # rounded to 0.001, a named block like caap.config
    assert poses["home"] is None
    save_pose("look", START, tmp_path)  # overwrite an existing list
    assert load_poses(tmp_path)["look"] == START
    assert "\r" not in text
    with pytest.raises(ValueError):
        save_pose("nowhere", START, tmp_path)


def test_registry_is_read_from_the_owner_file(tmp_path, monkeypatch):
    (tmp_path / "robots.json").write_text(
        '{"version": 1, "robots": {"arm-01": {"address": "COM3", "rest_pose": {"shoulder_pan": -5.7,'
        ' "shoulder_lift": -100.9, "elbow_flex": 96.4, "wrist_flex": 79.2, "wrist_roll": 0.7, "gripper": 2.5}}}}',
        encoding="utf-8",
    )
    monkeypatch.setenv("QUACKD_REGISTRY_DIR", str(tmp_path))
    monkeypatch.delenv("CAAP_ROBOT_PORT", raising=False)
    assert read_registry("arm-01")["address"] == "COM3"
    cfg = make_config(port=None, rest_pose=None)
    cfg.port = None
    from caap.backend_real import RealConfig

    cfg = RealConfig.load(port=None, robot_id="arm-01", dotenv=False)
    assert cfg.port == "COM3" and cfg.port_source == "quackd robots.json"
    assert cfg.rest_pose["shoulder_lift"] == -100.9
    monkeypatch.setenv("CAAP_ROBOT_PORT", "COM7")
    assert RealConfig.load(robot_id="arm-01", dotenv=False).port == "COM7"  # the env var wins
    assert RealConfig.load(port="COM5", robot_id="arm-01", dotenv=False).port == "COM5"  # then the flag
    assert read_registry("nobody") == {}


def test_camera_url_asks_for_dshow_and_mjpg_before_the_size():
    from quackd_lerobot.real import parse_camera_url

    cfg = make_config()
    spec = parse_camera_url(cfg.camera_url)
    assert spec.backend == "dshow" and spec.fourcc == "MJPG"
    assert (spec.width, spec.height, spec.fps) == (1280, 720, 30)
    assert spec.index_or_path == 0 and spec.name == "wrist"


def test_ctrl_c_during_the_rest_move_holds_where_it_is(rig):
    backend, follower, _, _ = rig()
    backend.connect()
    backend.move_joints(dict(START, shoulder_pan=40.0, shoulder_lift=-20.0, elbow_flex=20.0))
    backend.adapter.clock = SlowMockClock()
    calls = {"n": 0}

    def ctrl_c_on_the_third_poll() -> None:
        calls["n"] += 1
        if calls["n"] == 3:
            raise KeyboardInterrupt

    backend._poll_stop = ctrl_c_on_the_third_poll
    with pytest.raises(KeyboardInterrupt):
        backend.rest()
    held = dict(follower.positions)
    assert follower.sends()[-1] == {j: held[j] for j in BODY}, "cancelling the move leaves its goal: hold now"
    assert backend.sequence[-2:] == ["trip:sigint", "hold_after_trip"]
    assert all(follower.torque.values())
