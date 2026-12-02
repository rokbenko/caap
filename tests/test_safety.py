"""Unit tests for the thin safety layer: every rule with synthetic inputs and a fake key state.
No hardware, no threads, no real time."""

from __future__ import annotations

import signal
import threading

import pytest

from caap.events import Notice
from caap.safety import (
    ARM_JOINTS,
    VK_ESCAPE,
    VK_SPACE,
    EStop,
    SafetyConfig,
    SafetyLayer,
    SafetyTrip,
)
from caap.types import JOINTS, SafetyStop

HOME = {
    "shoulder_pan": 0.0,
    "shoulder_lift": -50.0,
    "elbow_flex": 50.0,
    "wrist_flex": 0.0,
    "wrist_roll": 0.0,
    "gripper": 50.0,
}


class Clock:
    def __init__(self) -> None:
        self.t = 100.0

    def __call__(self) -> float:
        return self.t

    def advance(self, dt: float) -> None:
        self.t += dt


class Keys:
    """A fake GetAsyncKeyState: tests press and release virtual keys."""

    def __init__(self) -> None:
        self.down: set[int] = set()

    def __call__(self, vk: int) -> bool:
        return vk in self.down


def make(**kw):
    clock = Clock()
    keys = Keys()
    events: list = []
    layer = SafetyLayer(
        kw.pop("config", None),
        key_state=keys,
        use_windows_keys=False,
        publish=events.append,
        clock=clock,
        **kw,
    )
    layer.set_travel({j: (-100.0, 100.0) for j in ARM_JOINTS} | {"gripper": (0.0, 100.0)})
    layer.install(sigint=False)
    layer.mark_held(HOME)
    return layer, clock, keys, events


def test_trip_is_a_safety_stop_with_a_reason_and_exit_code():
    trip = SafetyTrip("x", "estop")
    assert isinstance(trip, SafetyStop) and trip.reason == "estop" and trip.exit_code == 3
    assert SafetyTrip("x", "sigint").exit_code == 130


def test_config_reads_the_real_so101_yaml():
    import yaml
    from caap import paths

    cfg = SafetyConfig.from_mapping(yaml.safe_load((paths.config_dir() / "so101.yaml").read_text(encoding="utf-8")))
    assert cfg.margin_deg == 5.0 and cfg.max_step_deg == 10.0 and cfg.hz == 50.0
    assert cfg.speed_scale == 0.5 and cfg.track_err_deg == 25.0 and cfg.track_err_s == 0.5
    assert cfg.episode_timeout_s == 40.0 and cfg.stale_after_s == 0.15
    assert cfg.limits["shoulder_lift"] == (-100.0, 100.0)


def test_nothing_moves_before_install_and_hold():
    layer = SafetyLayer(None, key_state=Keys(), use_windows_keys=False, clock=Clock())
    layer.set_travel({j: (-100.0, 100.0) for j in JOINTS})
    with pytest.raises(SafetyTrip) as e:
        layer.check(HOME, HOME)
    assert e.value.reason == "not_installed"

    layer = SafetyLayer(None, key_state=Keys(), use_windows_keys=False, clock=Clock())
    layer.install(sigint=False)
    with pytest.raises(SafetyTrip) as e:
        layer.check(HOME, HOME)
    assert e.value.reason == "not_held"  # the ordering rule: hold first
    layer.mark_held(HOME)
    assert layer.check(HOME, HOME) == HOME


def test_holding_still_changes_nothing():
    layer, *_ = make()
    for _ in range(5):
        assert layer.check(HOME, HOME) == HOME


def test_limits_have_a_margin_and_clamp():
    layer, *_ = make()
    # the travel is +-100 and the margin 5, so the safe band is +-95; walk there in cap-sized steps
    target = dict(HOME, shoulder_pan=150.0)
    out = HOME
    for _ in range(200):
        out = layer.check(target, out)
    assert out["shoulder_pan"] == pytest.approx(95.0)
    assert layer.stats["limit_clamps"] > 0
    assert layer.soft_limits("gripper") == (1.0, 99.0)  # 1 unit on the 0..100 gripper
    assert layer.limit_violations({"shoulder_pan": 99.0}) == [
        "shoulder_pan 99.0 is outside the safe range [-95.0, 95.0]"
    ]


def test_a_joint_resting_outside_the_safe_band_holds_and_moves_inward_only():
    layer = SafetyLayer(None, key_state=Keys(), use_windows_keys=False, clock=Clock())
    layer.set_travel({j: (-100.0, 100.0) for j in JOINTS})
    layer.install(sigint=False)
    rest = dict(HOME, shoulder_lift=-99.0)  # past the -95 safe edge, as an arm folded at rest is
    layer.mark_held(rest)
    assert layer.check(rest, rest)["shoulder_lift"] == pytest.approx(-99.0)  # not pulled inward
    outward = layer.check(dict(rest, shoulder_lift=-100.0), rest)["shoulder_lift"]
    assert outward == pytest.approx(-99.0)  # never further out
    inward = layer.check(dict(rest, shoulder_lift=-90.0), rest)["shoulder_lift"]
    assert -99.0 < inward <= -99.0 + layer.step_cap("shoulder_lift") + 1e-9


def test_step_cap_is_a_rate_limit_on_the_command():
    layer, *_ = make()
    layer.speed_scale = 1.0
    cap = layer.step_cap("shoulder_pan")
    assert cap == pytest.approx(2.4)  # min(10, 120 * 0.02, 120 * 1.0 * 0.02 * 1.5)
    out = layer.check(dict(HOME, shoulder_pan=60.0), HOME)
    assert out["shoulder_pan"] == pytest.approx(cap)
    assert layer.stats["step_clamps"] == 1
    out2 = layer.check(dict(HOME, shoulder_pan=60.0), out)
    assert out2["shoulder_pan"] == pytest.approx(2 * cap)  # rate limited from the previous command


def test_speed_scale_halves_the_step_and_dt_scales_it():
    layer, *_ = make()
    layer.speed_scale = 1.0
    full = layer.step_cap("elbow_flex")
    layer.speed_scale = 0.5
    assert layer.step_cap("elbow_flex") == pytest.approx(min(full, 120 * 0.5 * 0.02 * 1.5))
    layer.dt = 0.05  # a slow bus: the per-tick cap grows so that deg/s stays the same
    assert layer.step_cap("elbow_flex") == pytest.approx(min(10.0, 120 * 0.05, 120 * 0.5 * 0.05 * 1.5))
    assert layer.max_speed_deg_s() == pytest.approx(60.0)
    with pytest.raises(ValueError):
        layer.speed_scale = 0.0
    with pytest.raises(ValueError):
        layer.speed_scale = 1.5


def test_hard_step_cap_never_exceeds_ten_degrees():
    cfg = SafetyConfig(vmax_deg_s=10_000.0, hard_cap_deg_s=10_000.0, hz=50.0)
    layer, *_ = make(config=cfg)
    layer.speed_scale = 1.0
    assert layer.step_cap("shoulder_pan") == 10.0


def test_gripper_has_its_own_step_cap():
    layer, *_ = make()
    out = layer.check(dict(HOME, gripper=0.0), HOME)
    assert out["gripper"] == pytest.approx(40.0)  # 10 units per tick, not the 1.8 deg of the arm


def test_invalid_targets_are_refused():
    layer, *_ = make()
    for bad in (float("nan"), float("inf"), "abc", None):
        layer2, *_ = make()
        with pytest.raises(SafetyTrip) as e:
            layer2.check(dict(HOME, wrist_roll=bad), HOME)
        assert e.value.reason == "invalid"
    layer3, *_ = make()
    with pytest.raises(SafetyTrip) as e:
        layer3.check(dict(HOME, elbow=1.0), HOME)
    assert e.value.reason == "invalid"
    layer4, *_ = make()
    with pytest.raises(SafetyTrip) as e:
        layer4.check(HOME, {k: v for k, v in HOME.items() if k != "gripper"})
    assert e.value.reason == "invalid"


def test_a_partial_target_holds_the_other_joints():
    layer, *_ = make()
    out = layer.check({"shoulder_pan": 1.0}, HOME)
    assert out["elbow_flex"] == HOME["elbow_flex"] and out["shoulder_pan"] == pytest.approx(1.0)


def test_estop_key_press_trips_and_latches():
    layer, clock, keys, events = make()
    assert layer.check(HOME, HOME) == HOME
    keys.down.add(VK_SPACE)
    with pytest.raises(SafetyTrip) as e:
        layer.check(HOME, HOME)
    assert e.value.reason == "estop"
    assert any(isinstance(ev, Notice) and ev.level == "error" for ev in events)
    keys.down.clear()
    with pytest.raises(SafetyTrip) as e2:  # latched: releasing the key does not clear it
        layer.check(HOME, HOME)
    assert e2.value.reason == "latched"
    assert layer.stats["trips"] == 1  # one trip, however many refused ticks follow


def test_both_estop_keys_work_and_a_held_key_at_install_does_not_count():
    keys = Keys()
    keys.down.add(VK_ESCAPE)  # held while installing: a baseline, not a press
    layer = SafetyLayer(None, key_state=keys, use_windows_keys=False, clock=Clock())
    layer.install(sigint=False)
    layer.mark_held(HOME)
    layer.check(HOME, HOME)  # still down, no edge
    keys.down.clear()
    layer.check(HOME, HOME)
    keys.down.add(VK_ESCAPE)
    with pytest.raises(SafetyTrip) as e:
        layer.check(HOME, HOME)
    assert e.value.reason == "estop"


def test_estop_counts_edges_and_debounces():
    clock = Clock()
    keys = Keys()
    stop = EStop(keys, clock=clock, debounce_s=0.05)
    stop.arm()
    keys.down.add(VK_SPACE)
    assert stop.poll() == 1
    assert stop.poll() == 1  # held: still one press
    keys.down.clear()
    assert stop.poll() == 1
    keys.down.add(VK_ESCAPE)
    assert stop.poll() == 1  # inside the 50 ms debounce window: key bounce, not a press
    keys.down.clear()
    stop.poll()
    clock.advance(0.1)
    keys.down.add(VK_ESCAPE)
    assert stop.poll() == 2  # a new edge counts
    stop.reset()
    assert stop.presses == 0


def test_estop_is_a_noop_without_a_key_source():
    stop = EStop(None)
    assert not stop.available and stop.poll() == 0
    layer = SafetyLayer(None, key_state=None, use_windows_keys=False, clock=Clock())
    events: list = []
    layer._publish = events.append
    layer.install(sigint=False)
    layer.mark_held(HOME)
    assert layer.check(HOME, HOME) == HOME
    assert any("not available" in ev.message for ev in events)


def test_a_failing_key_source_never_crashes_the_loop():
    def boom(vk: int) -> bool:
        raise OSError("no desktop")

    layer = SafetyLayer(None, key_state=boom, use_windows_keys=False, clock=Clock())
    layer.install(sigint=False)
    layer.mark_held(HOME)
    assert layer.check(HOME, HOME) == HOME


def test_sigint_flag_trips_with_exit_130():
    layer, *_ = make()
    layer.interrupt()
    with pytest.raises(SafetyTrip) as e:
        layer.check(HOME, HOME)
    assert e.value.reason == "sigint" and e.value.exit_code == 130
    with pytest.raises(SafetyTrip) as e2:  # latched Ctrl-C stays a Ctrl-C
        layer.check(HOME, HOME)
    assert e2.value.reason == "sigint"


def test_rearm_clears_the_latch_and_the_flags():
    layer, clock, keys, _ = make()
    keys.down.add(VK_SPACE)
    with pytest.raises(SafetyTrip):
        layer.check(HOME, HOME)
    keys.down.clear()
    layer.rearm(HOME)
    assert layer.stopped is None and not layer.interrupted and layer.estop.presses == 0
    assert layer.check(HOME, HOME) == HOME


def test_tracking_watchdog_needs_25_degrees_for_half_a_second():
    layer, clock, _, _ = make()
    lagging = dict(HOME, shoulder_pan=-26.0)  # the command is at 0, the arm at -26: error 26
    layer.check(HOME, HOME)
    clock.advance(0.02)
    layer.check(HOME, lagging)  # starts the clock
    clock.advance(0.4)
    layer.check(HOME, lagging)  # 0.4 s: not yet
    clock.advance(0.2)
    with pytest.raises(SafetyTrip) as e:  # 0.6 s over the limit
        layer.check(HOME, lagging)
    assert e.value.reason == "tracking" and "shoulder_pan" in str(e.value)


def test_tracking_watchdog_resets_when_the_error_drops():
    layer, clock, _, _ = make()
    lagging = dict(HOME, shoulder_pan=-26.0)
    layer.check(HOME, HOME)
    for _ in range(3):
        clock.advance(0.02)
        layer.check(HOME, lagging)
        clock.advance(0.4)
        layer.check(HOME, lagging)
        clock.advance(0.02)
        layer.check(HOME, HOME)  # back in tolerance: the timer restarts
    assert layer.stopped is None
    assert layer.max_track_err_deg == pytest.approx(26.0)


def test_tracking_watchdog_ignores_the_gripper():
    layer, clock, _, _ = make()
    cmd = dict(HOME, gripper=2.0)
    layer.check(cmd, HOME)
    holding_a_cube = dict(HOME, gripper=40.0)  # closed on a cube: lags by 38 units, by design
    for _ in range(100):
        clock.advance(0.02)
        layer.check(cmd, holding_a_cube)
    assert layer.stopped is None


def test_episode_timeout():
    layer, clock, _, _ = make()
    layer.start_episode()
    clock.advance(39.0)
    layer.check(HOME, HOME)
    clock.advance(1.5)
    with pytest.raises(SafetyTrip) as e:
        layer.check(HOME, HOME)
    assert e.value.reason == "timeout"


def test_no_episode_no_timeout_and_end_episode_stops_the_timer():
    layer, clock, _, _ = make()
    clock.advance(500.0)
    layer.check(HOME, HOME)  # no episode started: operator commands are not timed
    layer.start_episode()
    layer.end_episode()
    clock.advance(500.0)
    layer.check(HOME, HOME)
    assert layer.episode_elapsed() is None


def test_stale_camera_sets_and_clears_the_pause_flag():
    layer, *_ = make()
    assert layer.note_camera(0.05) is False and not layer.paused
    assert layer.note_camera(0.4) is True and layer.paused and layer.pause_reason
    assert layer.note_camera(None) is True
    assert layer.note_camera(0.01) is False and not layer.paused


def test_stop_requested_covers_keys_sigint_and_latched_trips():
    layer, _, keys, _ = make()
    assert layer.stop_requested() is False
    keys.down.add(VK_SPACE)
    assert layer.stop_requested() is True
    layer2, *_ = make()
    layer2.interrupt()
    assert layer2.stop_requested() is True


def test_sigint_handler_sets_the_flag_in_a_tick_and_raises_outside_one():
    layer = SafetyLayer(None, key_state=Keys(), use_windows_keys=False, clock=Clock())
    layer.install(sigint=True)
    try:
        if threading.current_thread() is not threading.main_thread():
            pytest.skip("SIGINT handler needs the main thread")
        with layer.moving():
            layer._on_sigint(signal.SIGINT, None)  # flag only
            assert layer.interrupted
        with pytest.raises(KeyboardInterrupt):  # a second Ctrl-C always interrupts
            with layer.moving():
                layer._on_sigint(signal.SIGINT, None)
        layer.rearm()
        with pytest.raises(KeyboardInterrupt):  # outside a tick: interrupt at once
            layer._on_sigint(signal.SIGINT, None)
    finally:
        layer.uninstall()
    assert signal.getsignal(signal.SIGINT) is not layer._on_sigint


def test_snapshot_reports_the_state():
    layer, *_ = make()
    layer.check(HOME, HOME)
    snap = layer.snapshot()
    assert snap["installed"] and snap["held"] and snap["ticks"] == 1 and snap["stopped"] is None
    assert snap["speed_scale"] == 0.5 and snap["dt_s"] == 0.02
