"""Shared fakes for the robot tests: quackd's in-memory follower behind the REAL LeRobotReal adapter.

Nothing here touches hardware. ``LoggedFollower`` records every call the adapter and the backend make
on the (fake) LeRobot robot, in order, so tests can assert the order of operations through the real
adapter code, not through a mock of it."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from quackd_lerobot.arms import ARMS, ROBOT_TYPE
from quackd_lerobot.fake_follower import FakeFollower
from quackd_lerobot.mock import MOCK_RANGES, MockClock
from quackd_lerobot.sim.follower import SimFollowerConfig

from caap import paths
from caap.backend_real import RealBackend, RealConfig
from caap.types import JOINTS

REPO_CONFIG = paths.config_dir()
START = {
    "shoulder_pan": 0.0,
    "shoulder_lift": -80.0,
    "elbow_flex": 80.0,
    "wrist_flex": 10.0,
    "wrist_roll": 0.0,
    "gripper": 20.0,
}
REST = {
    "shoulder_pan": 0.0,
    "shoulder_lift": -90.0,
    "elbow_flex": 90.0,
    "wrist_flex": 0.0,
    "wrist_roll": 0.0,
    "gripper": 5.0,
}


class Keys:
    """A fake GetAsyncKeyState."""

    def __init__(self) -> None:
        self.down: set[int] = set()

    def __call__(self, vk: int) -> bool:
        return vk in self.down


class FakeClock:
    """The backend's clock and sleep: time moves only when something sleeps."""

    def __init__(self) -> None:
        self.t = 1000.0
        self.sleeps: list[float] = []

    def __call__(self) -> float:
        return self.t

    def sleep(self, seconds: float) -> None:
        self.sleeps.append(seconds)
        self.t += max(seconds, 0.0)


class SlowMockClock(MockClock):
    """The adapter's mock clock, but each sleep also yields real time, so a rest move lasts long
    enough for the backend's poll loop (every 50 ms) to run during it."""

    async def sleep(self, seconds: float) -> None:
        await super().sleep(seconds)
        import asyncio

        await asyncio.sleep(0.03)


class FakeWristCamera:
    """A LeRobot-style camera object (connect / read_latest(max_age_ms) / disconnect) for the arm's
    wrist camera: returns a fixed RGB frame, or raises like a stale or dead camera."""

    def __init__(self, frame=None, *, stale: bool = False, fail_connect: str | None = None) -> None:
        import numpy as np

        self.frame = frame if frame is not None else np.full((72, 128, 3), 120, dtype=np.uint8)
        self.stale = stale
        self.fail_connect = fail_connect
        self.is_connected = False
        self.max_ages: list[int] = []

    def connect(self, warmup: bool = True) -> None:
        if self.fail_connect:
            raise ConnectionError(self.fail_connect)
        self.is_connected = True

    def disconnect(self) -> None:
        self.is_connected = False

    def read_latest(self, max_age_ms: int = 500):
        self.max_ages.append(max_age_ms)
        if self.stale:
            raise TimeoutError("OpenCVCamera latest frame is too old: 900.0 ms")
        return self.frame.copy()


class LoggedFollower(FakeFollower):
    """FakeFollower that logs ``(kind, detail)`` for every call into ``self.log``."""

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self.log: list[tuple[str, Any]] = []
        bus = self.bus
        self._wrap(bus, "enable_torque", "bus.enable_torque")
        self._wrap(bus, "disable_torque", "bus.disable_torque")
        self._wrap(bus, "sync_read", "bus.sync_read", lambda a, k: a[0] if a else None)
        self._wrap(bus, "disconnect", "bus.disconnect", lambda a, k: (a, k))

        def bus_connect(handshake: bool = True) -> None:
            self.log.append(("bus.connect", handshake))
            bus.open_port()

        bus.connect = bus_connect  # the real SerialMotorsBus has one; the fake bus only opens a port

    def _wrap(self, obj: Any, name: str, kind: str, detail: Any = None) -> None:
        original = getattr(obj, name)

        def inner(*args: Any, **kwargs: Any) -> Any:
            self.log.append((kind, detail(args, kwargs) if detail else None))
            return original(*args, **kwargs)

        setattr(obj, name, inner)

    def connect(self, calibrate: bool = True) -> None:
        self.log.append(("connect", calibrate))
        super().connect(calibrate)

    def disconnect(self) -> None:
        self.log.append(("disconnect", self.config.disable_torque_on_disconnect))
        super().disconnect()

    def get_observation(self) -> dict[str, Any]:
        self.log.append(("get_observation", None))
        return super().get_observation()

    def send_action(self, action: Any) -> dict[str, float]:
        self.log.append(("send_action", {k.removesuffix(".pos"): float(v) for k, v in action.items()}))
        return super().send_action(action)

    # ---- what tests read -------------------------------------------------------------------
    def kinds(self) -> list[str]:
        return [kind for kind, _ in self.log]

    def sends(self) -> list[dict[str, float]]:
        return [detail for kind, detail in self.log if kind == "send_action"]


def make_follower(
    pose: dict[str, float] | None = None, object_at: dict[str, float] | None = None, **kwargs: Any
) -> LoggedFollower:
    config = SimFollowerConfig(
        disable_torque_on_disconnect=False,
        max_relative_target=10.0,
        port="COM9",
        id="arm-01",
    )
    return LoggedFollower(
        config,
        travel=MOCK_RANGES,
        pose=dict(pose or START),
        object_at=object_at,
        near_deg=10.0,
        grip_deg=30.0,
        temperature_c=30.0,
        motor_ids=ARMS[ROBOT_TYPE].motor_ids,
        **kwargs,
    )


def make_config(config_dir: Path | None = None, **overrides: Any) -> RealConfig:
    return RealConfig.load(
        config_dir or REPO_CONFIG,
        **{"port": "COM9", "robot_id": "arm-01", "rest_pose": REST, "dotenv": False, **overrides},
    )


def make_backend(
    follower: LoggedFollower | None = None,
    *,
    config_dir: Path | None = None,
    events: list | None = None,
    **kwargs: Any,
) -> tuple[RealBackend, LoggedFollower, Keys, FakeClock]:
    follower = follower or make_follower()
    keys = kwargs.pop("keys", None) or Keys()
    clock = kwargs.pop("clock", None) or FakeClock()
    publish = kwargs.pop("publish", None) or (events.append if events is not None else None)
    backend = RealBackend(
        config=make_config(config_dir),
        robot=follower,
        key_state=keys,
        use_windows_keys=False,
        install_sigint=False,
        clock=clock,
        sleep=clock.sleep,
        adapter_clock=MockClock(),
        connect_pause_s=0.0,
        publish=publish,
        **kwargs,
    )
    return backend, follower, keys, clock


__all__ = [
    "FakeWristCamera",
    "SlowMockClock",
    "JOINTS",
    "START",
    "REST",
    "Keys",
    "FakeClock",
    "LoggedFollower",
    "make_follower",
    "make_config",
    "make_backend",
]
