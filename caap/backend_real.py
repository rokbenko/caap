"""RealBackend: the ``RobotBackend`` for the SO-101, a thin synchronous wrapper over quackd's adapter.

quackd's ``quackd_lerobot.real.LeRobotReal`` (pinned: quackd-lerobot 0.34.0, one SO-101 driven on it)
owns everything hardware: connect retries, the hold on stop (re-send the present position as the
goal), torque (disabled only by ``let_go()`` at the recorded rest pose), the travel read from the
calibration file, the per-send step cap (``max_relative_target``), the bus lock and its deadlines.
This module adds only what quackd lacks, as a layer around it:

* the keyboard e-stop, the tracking watchdog, the episode timeout, the speed scale and the
  hold-first ordering rule (``caap.safety.SafetyLayer``);
* a synchronous API (the adapter is asyncio): its loop runs in one dedicated thread;
* the measured control tick (``dt``), poses, and the perception hooks.

The two private calls of the adapter that make up one control tick are ``_send(goals)`` (one
``send_action``, clipped to the calibrated travel) and ``_loop_read(registers=False)`` (one
``get_observation`` that also feeds the adapter's own joint cache and gripper trace, which its
``holding`` inference reads).  They are the adapter's own per-tick path for a policy segment;
``send_intent`` would add a verb check, a policy-running refusal and an Ack per call.  Both are
private, so the adapter version is pinned and ``status()`` reports it.

ORDER OF OPERATIONS (asserted in tests/test_backend_real.py against the real adapter code):
install the e-stop, ``adapter.connect()`` (LeRobot's ``connect(calibrate=False)``, which re-enables
torque), ``adapter.stop()`` (read the present position, write it as the goal), then nothing moves
until the first explicit ``set_joints``/``move_joints``.  ``close()`` returns the arm to the recorded
rest pose before the adapter releases torque there, and keeps torque everywhere else.

Units: degrees (gripper 0..100), seconds, metres.  Library code never prints: it publishes
``caap.events.Notice`` through the optional ``publish`` callable.
"""

from __future__ import annotations

import asyncio
import concurrent.futures
import json
import math
import os
import re
import threading
import time
from collections import deque
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Iterator, Mapping

import numpy as np
import yaml

from caap import paths
from caap.events import Event, Notice
from caap.exitcodes import Exit
from caap.perception import Perception
from caap.safety import ARM_JOINTS, GRIPPER, SafetyConfig, SafetyLayer, SafetyTrip
from caap.types import JOINTS, Arm, Detection, SafetyStop, SceneInfo

PINNED_ADAPTER = "0.34.0"
"""quackd-lerobot version whose private ``_send``/``_loop_read``/``_call`` this module relies on."""
POSE_NAMES: tuple[str, ...] = ("home", "look", "bowl", "check")
NOMINAL_DT = 0.02
JAWS_WINDOW_S, JAWS_STILL = 0.1, 0.8  # the jaws stand still when they moved less than this (0 to 100) in this time
GRIPPER_SPEED = 250.0
"""Gripper units per second at speed scale 1.0 (it is 0..100, not degrees)."""
DEFAULT_REST_STEP_DEG = 5.0
FOLD_DIP_M = 0.005  # the fold to rest may not take the jaws more than this below where they are and where they rest
"""Step cap of the rest move: quackd's own default (50 deg/s at its 10 Hz re-send)."""
LOOK_TOLERANCE_DEG = 6.0
SETTLE_S = 0.4


class HardwareError(RuntimeError):
    """The arm or the camera is missing, busy or failing. The CLI maps it to its exit code."""

    def __init__(self, message: str, exit_code: int = int(Exit.HARDWARE)) -> None:
        super().__init__(message)
        self.exit_code = exit_code


# ------------------------------------------------------------------------------------------ config
def _read_yaml(path: Path) -> dict[str, Any]:
    try:
        data = yaml.safe_load(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {}
    return data if isinstance(data, dict) else {}


def registry_dir() -> Path:
    """Where quackd keeps robots.json: $QUACKD_REGISTRY_DIR or ~/.quackd."""
    return Path(os.environ.get("QUACKD_REGISTRY_DIR") or Path.home() / ".quackd")


def read_registry(robot_id: str) -> dict[str, Any]:
    """The owner's registered arm (address, rest_pose) from quackd's robots.json, or {}."""
    try:
        data = json.loads((registry_dir() / "robots.json").read_text(encoding="utf-8"))
        entry = (data.get("robots") or {}).get(robot_id) or {}
    except (OSError, ValueError, AttributeError):
        return {}
    return entry if isinstance(entry, dict) else {}


def _arm_from(value: Any) -> Arm | None:
    """A pose as stored in YAML (a list in JOINTS order, or a dict) -> Arm, or None."""
    if value is None:
        return None
    if isinstance(value, Mapping):
        try:
            return {j: float(value[j]) for j in JOINTS}
        except (KeyError, TypeError, ValueError):
            return None
    try:
        values = [float(v) for v in value]
    except (TypeError, ValueError):
        return None
    return dict(zip(JOINTS, values)) if len(values) == len(JOINTS) else None


@dataclass
class RealConfig:
    """Everything the real backend resolves from flags, environment, config/*.yaml and quackd."""

    port: str | None
    robot_id: str
    rest_pose: dict[str, float] | None
    max_step_deg: float
    rest_step_deg: float
    camera_index: int | str
    camera_url: str
    config_dir: Path
    so101: dict[str, Any] = field(default_factory=dict)
    camera: dict[str, Any] = field(default_factory=dict)
    task: dict[str, Any] = field(default_factory=dict)
    port_source: str = ""

    @classmethod
    def load(
        cls,
        config_dir: Path | None = None,
        *,
        port: str | None = None,
        robot_id: str | None = None,
        rest_pose: Mapping[str, float] | None = None,
        max_step_deg: float | None = None,
        dotenv: bool = True,
    ) -> "RealConfig":
        if dotenv:
            try:
                from dotenv import load_dotenv

                load_dotenv(override=False)
            except Exception:
                pass
        cdir = Path(config_dir) if config_dir else paths.config_dir()
        so101 = _read_yaml(cdir / "so101.yaml")
        robot = so101.get("robot") or {}
        rid = robot_id or os.environ.get("CAAP_ROBOT_ID") or robot.get("id") or "arm-01"
        registry = read_registry(rid)
        chosen, source = None, ""
        for value, src in (
            (port, "--port"),
            (os.environ.get("CAAP_ROBOT_PORT"), "CAAP_ROBOT_PORT"),
            (robot.get("port"), "config/so101.yaml"),
            (registry.get("address"), "quackd robots.json"),
        ):
            if value:
                chosen, source = str(value), src
                break
        rest = _arm_from(rest_pose) or _arm_from(robot.get("rest_pose")) or _arm_from(registry.get("rest_pose"))
        cam = so101.get("camera") or {}
        index = os.environ.get("CAAP_CAMERA") or cam.get("index", 0)
        index = int(index) if str(index).isdigit() else str(index)
        return cls(
            port=chosen,
            robot_id=str(rid),
            rest_pose=rest,
            max_step_deg=float(max_step_deg if max_step_deg is not None else robot.get("max_relative_target", 10.0)),
            rest_step_deg=float(os.environ.get("CAAP_REST_STEP_DEG") or robot.get("rest_step_deg") or DEFAULT_REST_STEP_DEG),
            camera_index=index,
            camera_url=camera_url(index, cam),
            config_dir=cdir,
            so101=so101,
            camera=_read_yaml(cdir / "camera.yaml"),
            task=_read_yaml(cdir / "task_pick_place.yaml"),
            port_source=source,
        )


def camera_url(index: int | str, cam: Mapping[str, Any]) -> str:
    """The quackd camera url for the arm-mounted webcam: DSHOW, MJPG set before the size."""
    backend = str(cam.get("backend", "dshow")).lower()
    query = [
        "name=wrist",
        f"width={int(cam.get('width', 1280))}",
        f"height={int(cam.get('height', 720))}",
        f"fps={int(cam.get('fps', 30))}",
        f"fourcc={cam.get('fourcc', 'MJPG')}",
        f"backend={backend}",
    ]
    return f"opencv://{index}?" + "&".join(query)


# ------------------------------------------------------------------------------------------- poses
def load_poses(config_dir: Path | None = None) -> dict[str, Arm | None]:
    """The taught poses from config/poses.yaml (None = not taught yet)."""
    data = _read_yaml((Path(config_dir) if config_dir else paths.config_dir()) / "poses.yaml")
    return {name: _arm_from(data.get(name)) for name in POSE_NAMES}


_KEY_LINE = re.compile(r"^([A-Za-z_][A-Za-z0-9_]*)\s*:(.*)$")
_TRAILING_COMMENT = re.compile(r"\s+#.*$")


def _inline(value: Any) -> str:
    """One YAML flow scalar, list or mapping on a single line."""
    text = yaml.safe_dump(value, default_flow_style=True, width=10**6, sort_keys=False)
    return text.splitlines()[0].strip()


def patch_yaml_text(text: str, key: str, value: Any, *, block: bool = False) -> str:
    """Replace (or append) one top-level key and leave every other line, comment and blank as it was.

    The key line's trailing comment is kept. ``block=True`` writes a mapping as an indented block (the
    layout caap.config.save_pose uses for poses); anything else is written on one line."""
    lines = text.replace("\r\n", "\n").split("\n")
    while lines and lines[-1] == "":
        lines.pop()
    if block and isinstance(value, Mapping):
        new = [f"{key}:"] + [f"  {k}: {_inline(v)}" for k, v in value.items()]
    else:
        new = [f"{key}: {_inline(value)}"]
    start = next((i for i, line in enumerate(lines) if (m := _KEY_LINE.match(line)) and m.group(1) == key), None)
    if start is None:
        lines.extend(new)
    else:
        found = _KEY_LINE.match(lines[start])
        comment_match = _TRAILING_COMMENT.search(found.group(2)) if found else None
        new[0] += comment_match.group(0) if comment_match else ""
        end = start + 1
        while end < len(lines) and (lines[end][:1] in (" ", "\t") or lines[end].startswith("- ")):
            end += 1  # the old value's continuation lines go with it
        lines[start:end] = new
    return "\n".join(lines) + "\n"


def save_yaml_keys(path: Path, updates: Mapping[str, Any], *, block: bool = False) -> Path:
    """Patch several top-level keys of a YAML file (created if missing), atomically, comments kept."""
    path = Path(path)
    text = path.read_text(encoding="utf-8") if path.exists() else ""
    for key, value in updates.items():
        text = patch_yaml_text(text, key, value, block=block)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(text, encoding="utf-8", newline="\n")
    os.replace(tmp, path)
    return path


def save_pose(name: str, joints: Mapping[str, float], config_dir: Path | None = None) -> Path:
    """Write one pose into config/poses.yaml as a named block (the layout caap.config.save_pose
    writes), keeping every comment. Values are rounded to 0.001."""
    if name not in POSE_NAMES:
        raise ValueError(f"pose name must be one of {POSE_NAMES}, got {name!r}")
    path = (Path(config_dir) if config_dir else paths.config_dir()) / "poses.yaml"
    pose = {j: round(float(joints[j]), 3) for j in JOINTS}
    text = path.read_text(encoding="utf-8") if path.exists() else ""
    patched = patch_yaml_text(text, name, pose, block=True)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(patched, encoding="utf-8", newline="\n")
    os.replace(tmp, path)
    return path


def missing_poses(poses: Mapping[str, Arm | None], names: tuple[str, ...] = POSE_NAMES) -> list[str]:
    return [n for n in names if poses.get(n) is None]


def require_taught_poses(
    names: tuple[str, ...] = POSE_NAMES,
    *,
    poses: Mapping[str, Arm | None] | None = None,
    config_dir: Path | None = None,
) -> dict[str, Arm]:
    """Every pose in ``names`` must be taught, or this raises HardwareError (exit 2) naming the exact
    commands. S2's Skills falls back to SIMULATION default poses for a null entry, which on the real
    arm would be an arbitrary move, so the trial runner calls this before every real trial."""
    have = dict(poses) if poses is not None else load_poses(config_dir)
    missing = missing_poses(have, names)
    if missing:
        commands = "\n".join(f"  caap robot teach --name {n}" for n in missing)
        raise HardwareError(
            f"pose(s) not taught yet: {', '.join(missing)}. Teach them first:\n{commands}",
            int(Exit.USAGE),
        )
    return {n: have[n] for n in names}  # type: ignore[misc]


def gripper_holding(opening: float, goal: float) -> bool:
    """The jaws are closed on something: commanded shut (goal 25 or less) yet stopped open (between 5
    and 90) and lagging the command by 4 or more. Both ``is_holding()`` and the release tracker use it."""
    return goal <= 25.0 and 5.0 < opening < 90.0 and opening - goal >= 4.0  # 8 missed a paper ball that the jaws squash


def tcp_pose(joints: Mapping[str, float]) -> tuple[float, float, float, float] | None:
    """(x, y, z, yaw_deg) of the gripper tip from joint degrees through caap.kinematics.fk, or None
    when the kinematics cannot be imported (the callers then ask for a typed, ruler-measured xy)."""
    try:
        from caap.kinematics import fk

        x, y, z, yaw = fk(dict(joints))
        return float(x), float(y), float(z), float(yaw)
    except Exception:
        return None


# --------------------------------------------------------------------------------------- loop thread
class _LoopThread:
    """The adapter's asyncio loop, in one dedicated thread, driven from the caller's thread."""

    def __init__(self) -> None:
        self.loop = asyncio.new_event_loop()
        self._ready = threading.Event()
        self.thread = threading.Thread(target=self._main, name="caap-real-loop", daemon=True)
        self.thread.start()
        self._ready.wait(5.0)

    def _main(self) -> None:
        asyncio.set_event_loop(self.loop)
        self.loop.call_soon(self._ready.set)
        try:
            self.loop.run_forever()
        finally:
            try:
                self.loop.run_until_complete(self.loop.shutdown_asyncgens())
            except Exception:
                pass
            self.loop.close()

    def submit(self, coro: Any) -> "concurrent.futures.Future[Any]":
        return asyncio.run_coroutine_threadsafe(coro, self.loop)

    def wait(
        self,
        fut: "concurrent.futures.Future[Any]",
        timeout: float | None = None,
        poll: Callable[[], None] | None = None,
    ) -> Any:
        """Wait for a coroutine, waking every 50 ms so Ctrl-C handlers run and ``poll`` can raise
        (which cancels the coroutine)."""
        end = None if timeout is None else time.monotonic() + timeout
        while True:
            try:
                return fut.result(0.05)
            except TimeoutError:
                if fut.done():  # the coroutine's own TimeoutError
                    raise
                try:
                    if poll is not None:
                        poll()
                    if end is not None and time.monotonic() > end:
                        raise TimeoutError(f"the arm did not answer within {timeout:g} s")
                except BaseException:
                    fut.cancel()
                    raise
            except BaseException:
                if not fut.done():
                    fut.cancel()
                raise

    def run(self, coro: Any, timeout: float | None = None, poll: Callable[[], None] | None = None) -> Any:
        return self.wait(self.submit(coro), timeout, poll)

    def stop(self) -> None:
        if self.loop.is_closed():
            return
        self.loop.call_soon_threadsafe(self.loop.stop)
        self.thread.join(5.0)


def _min_jerk(s: float) -> float:
    s = min(max(s, 0.0), 1.0)
    return s**3 * (10.0 - 15.0 * s + 6.0 * s * s)


# --------------------------------------------------------------------------------------- the backend
class RealBackend:
    """See the module docstring. Single-threaded use: one caller thread sends the actions."""

    name = "real"

    def __init__(
        self,
        *,
        config: RealConfig | None = None,
        config_dir: Path | None = None,
        port: str | None = None,
        robot_id: str | None = None,
        adapter: Any = None,
        robot: Any = None,
        speed_scale: float | None = None,
        publish: Callable[[Event], None] | None = None,
        safety: SafetyLayer | None = None,
        key_state: Callable[[int], bool] | None = None,
        use_windows_keys: bool = True,
        install_sigint: bool = True,
        clock: Callable[[], float] = time.perf_counter,
        sleep: Callable[[float], None] = time.sleep,
        adapter_clock: Any = None,
        connect_pause_s: float | None = None,
        camera_objects: Mapping[str, Any] | None = None,
    ) -> None:
        self.cfg = config or RealConfig.load(config_dir, port=port, robot_id=robot_id)
        self._publish = publish
        self._clock = clock
        self._sleep = sleep
        self._adapter = adapter
        self._robot = robot
        self._adapter_clock = adapter_clock
        self._camera_objects = dict(camera_objects or {})
        self.camera_error: str | None = None
        """Why the last ``capture()`` gave no frame (None while frames arrive)."""
        self.detect_note = ""
        """Why the last ``detect_cube()`` returned None."""
        self.bowl_note = ""
        """Why the last ``cube_in_bowl()`` could not tell."""
        self.bowl_fraction: float | None = None
        self._perception_cache: Perception | None = None
        self._connect_pause_s = connect_pause_s
        self._install_sigint = install_sigint
        sc = SafetyConfig.from_mapping(self.cfg.so101)
        self.safety = safety or SafetyLayer(
            sc, key_state=key_state, use_windows_keys=use_windows_keys, publish=publish, clock=clock
        )
        if speed_scale is not None:
            self.safety.speed_scale = speed_scale
        self.dt = NOMINAL_DT
        """The control tick in seconds: the nominal 50 Hz until ``connect()`` measures the real one."""
        self.poses = load_poses(self.cfg.config_dir)
        self.tick_stats: dict[str, Any] = {}
        self.sequence: list[str] = []
        """What this backend asked of the adapter, in order (``connect``, ``hold``, ``tick`` ...)."""
        self.close_note: str | None = None
        self.rest_result: Any = None
        self.last_trip: SafetyTrip | None = None
        self.gripper_at_grasp: float | None = None
        self.xy_offset_cm: tuple[float, float] | None = None
        self._jaws: deque[tuple[float, float]] = deque(maxlen=25)  # (time, opening) of the last control ticks
        self._holding_prev = False  # grip history for cube_in_bowl(): see _track_grip()
        self._held_seen = False
        self._release_xy: tuple[float, float] | None = None
        self._bowl_notice_sent = False
        self.last_look_frame: np.ndarray | None = None
        self.last_check_frame: np.ndarray | None = None
        self._loop: _LoopThread | None = None
        self._connected = False
        self._readonly = False
        self._closed = False
        self._obs: Arm | None = None
        self._obs_t = -1e9
        self._deadline = 0.0
        self._read_est = 0.004
        self._last_detection: Detection | None = None
        self._camera = False

    # ---- small helpers ------------------------------------------------------------------------
    def _notice(self, level: str, message: str) -> None:
        if self._publish is not None:
            try:
                self._publish(Notice(level=level, message=message))  # type: ignore[arg-type]
            except Exception:
                pass

    def _log(self, what: str) -> None:
        self.sequence.append(what)
        if len(self.sequence) > 400:
            del self.sequence[:100]

    @property
    def adapter(self) -> Any:
        return self._adapter

    @property
    def speed_scale(self) -> float:
        return self.safety.speed_scale

    @speed_scale.setter
    def speed_scale(self, value: float) -> None:
        self.safety.speed_scale = value

    @property
    def connected(self) -> bool:
        return self._connected and not self._closed

    def _need_control(self) -> None:
        if not self._connected or self._closed:
            raise HardwareError("the arm is not connected: call connect() first", int(Exit.HARDWARE))
        if self._readonly:
            raise HardwareError("this connection is read-only: nothing may be sent to the arm", int(Exit.USAGE))

    def _run(self, coro: Any, timeout: float | None = None, poll: Callable[[], None] | None = None) -> Any:
        assert self._loop is not None
        return self._loop.run(coro, timeout, poll)

    # ---- connection ---------------------------------------------------------------------------
    def _make_adapter(self, camera: bool) -> Any:
        try:
            from quackd_lerobot.real import LeRobotReal, parse_camera_url
        except ImportError as exc:  # quackd-lerobot is the `real` extra
            raise HardwareError(
                "the quackd LeRobot adapter is not installed (pip install quackd-lerobot, then lerobot[feetech])",
                int(Exit.USAGE),
            ) from exc
        port = self.cfg.port
        if not port and self._robot is None:
            raise HardwareError(
                "no serial port: set CAAP_ROBOT_PORT (Device Manager -> Ports), for example COM3",
                int(Exit.USAGE),
            )
        kwargs: dict[str, Any] = {}
        if camera:
            kwargs["cameras"] = (parse_camera_url(self.cfg.camera_url),)
            if self._camera_objects:  # tests inject fake cameras by name
                kwargs["camera_objects"] = self._camera_objects
        if self._adapter_clock is not None:
            kwargs["clock"] = self._adapter_clock
        return LeRobotReal(
            port,
            robot=self._robot,
            robot_id=self.cfg.robot_id,
            max_step_deg=self.cfg.max_step_deg,
            rest_pose=self.cfg.rest_pose,
            **kwargs,
        )

    def connect(self, *, camera: bool = False, readonly: bool = False) -> "RealBackend":
        """Connect. ``readonly`` opens the port and reads registers only: it never configures the
        servos, never touches torque and never writes a goal (used by ``robot status``)."""
        if self._connected:
            return self
        self._readonly = readonly
        self._camera = camera
        self._closed = False
        self._loop = _LoopThread()
        try:
            self._log("install_estop")
            self.safety.install(sigint=self._install_sigint)  # before the arm is touched
            if self._adapter is None:
                self._adapter = self._make_adapter(camera)
            adapter = self._adapter
            if self._connect_pause_s is not None:
                adapter.connect_pause_s = self._connect_pause_s
            adapter.set_stop_check(self.safety.stop_requested)
            self._check_adapter_version()
            if readonly:
                self._connect_readonly()
            else:
                self._log("connect")
                self._run(adapter.connect())  # LeRobot connect(calibrate=False); torque ends up ON
                self._log("hold")
                self._run(adapter.stop())  # present position -> goal, before anything else
                obs = self._read_obs()
                self.safety.set_travel(getattr(adapter, "joint_range_deg", {}) or {})
                self.safety.mark_held(obs)
                self._measure_tick()
            self._connected = True
        except BaseException as exc:
            self._abort_connect()
            if isinstance(exc, (KeyboardInterrupt, SystemExit)):
                raise
            if isinstance(exc, HardwareError):
                raise
            if type(exc).__name__ == "AdapterNotInstalled":  # LeRobot itself is missing: a usage error
                raise HardwareError(str(exc), int(Exit.USAGE)) from exc
            raise HardwareError(f"could not connect to the arm: {_one_line(exc)}") from exc
        return self

    def _check_adapter_version(self) -> None:
        try:
            from importlib.metadata import version

            have = version("quackd-lerobot")
        except Exception:
            return
        if have != PINNED_ADAPTER:
            self._notice(
                "warn",
                f"quackd-lerobot {have} is installed but caap was written against {PINNED_ADAPTER}: "
                "its private per-tick calls may have changed",
            )

    def _connect_readonly(self) -> None:
        """Open the bus and read it, nothing else: no configure(), no torque write, no goal."""
        adapter = self._adapter
        self._log("connect_readonly")
        if getattr(adapter, "_robot", None) is None:
            adapter._robot = adapter._build_robot()
        robot = adapter._robot
        if not dict(getattr(robot, "calibration", None) or {}):
            raise HardwareError(
                f"no calibration file for arm id {self.cfg.robot_id!r}: run LeRobot's calibration first"
            )
        self._run(adapter._call(robot.bus.connect, deadline_s=15.0))
        from quackd_lerobot.real import joint_ranges

        adapter.joint_range_deg = joint_ranges(dict(robot.calibration), adapter._arm_type().encoder_ticks)
        self.safety.set_travel(adapter.joint_range_deg)
        self.measure_read_timing()

    def measure_read_timing(self, cycles: int = 20) -> dict[str, Any]:
        """READ-ONLY timing of the bus: ``cycles`` position reads. One control tick is a send (which
        reads the present position for LeRobot's step cap, then writes the goal) plus a read, so it
        is estimated as two reads and about a millisecond of write. ``measure`` of the real tick, with
        hold sends, happens at the start of every control command (``tick_stats["measured"]``)."""
        times: list[float] = []
        for _ in range(cycles):
            t0 = time.perf_counter()
            self._run(self._co_read())
            times.append(time.perf_counter() - t0)
        times.sort()
        p50 = times[len(times) // 2]
        p90 = times[min(len(times) - 1, math.ceil(0.9 * len(times)) - 1)]
        tick = 2.0 * p90 + 0.001
        dt = max(NOMINAL_DT, math.ceil(tick * 1.15 / 0.005) * 0.005)
        self.tick_stats = {
            "measured": False,
            "read_p50_ms": round(p50 * 1000, 2),
            "read_p90_ms": round(p90 * 1000, 2),
            "estimated_tick_ms": round(tick * 1000, 1),
            "dt_s": round(dt, 4),
            "samples": cycles,
            "nominal_hz_reached": dt <= NOMINAL_DT + 1e-9,
        }
        return dict(self.tick_stats)

    def _abort_connect(self) -> None:
        try:
            if self._adapter is not None and self._loop is not None:
                self._run(self._adapter.close(), timeout=20.0)
        except BaseException:
            pass
        self._shutdown_loop()

    def _shutdown_loop(self) -> None:
        if self._loop is not None:
            self._loop.stop()
            self._loop = None
        self.safety.uninstall()

    def _measure_tick(self, cycles: int = 8) -> None:
        """Time ``cycles`` ticks of hold-send + read and set ``dt`` to what the bus can really do.

        The sends repeat the hold (goal = present position), so nothing moves. ``dt`` is the 90th
        percentile rounded up to 5 ms, but never below the nominal 20 ms; the Skills and the
        kinematics must use this value, not 50 Hz, when the bus is slower."""
        outside = getattr(self._adapter, "_outside_travel", lambda joint, value: False)
        hold = {j: self._obs[j] for j in ARM_JOINTS if not outside(j, self._obs[j])}  # type: ignore[index]
        times: list[float] = []
        reads: list[float] = []
        for _ in range(cycles):
            t0 = time.perf_counter()
            if hold:
                self._run(self._adapter._send(hold, clip=False))
            t1 = time.perf_counter()
            self._run(self._co_read())
            t2 = time.perf_counter()
            times.append(t2 - t0)
            reads.append(t2 - t1)
        times.sort()
        p50 = times[len(times) // 2]
        p90 = times[min(len(times) - 1, math.ceil(0.9 * len(times)) - 1)]
        self.dt = max(NOMINAL_DT, math.ceil(p90 * 1.15 / 0.005) * 0.005)
        self.safety.dt = self.dt
        self._read_est = sorted(reads)[len(reads) // 2]
        self.tick_stats = {
            "measured": True,
            "dt_s": round(self.dt, 4),
            "send_plus_read_p50_ms": round(p50 * 1000, 1),
            "send_plus_read_p90_ms": round(p90 * 1000, 1),
            "read_p50_ms": round(sorted(reads)[len(reads) // 2] * 1000, 2),
            "samples": cycles,
            "nominal_hz_reached": self.dt <= NOMINAL_DT + 1e-9,
        }
        self._log("measure_tick")
        if self.dt > NOMINAL_DT + 1e-9:
            self._notice(
                "warn",
                f"the bus needs {p90 * 1000:.0f} ms per tick: control runs at {1 / self.dt:.0f} Hz "
                f"(dt = {self.dt * 1000:.0f} ms), not 50 Hz. Every motion takes about "
                f"{self.dt / NOMINAL_DT:.1f}x as long as the simulation assumes (dt = 0.02 s).",
            )
        else:
            self._notice(
                "info",
                f"control tick measured: send + read p50 {p50 * 1000:.1f} ms, p90 {p90 * 1000:.1f} ms "
                f"-> dt = {self.dt * 1000:.0f} ms (50 Hz reachable).",
            )

    # ---- the adapter's coroutines ---------------------------------------------------------------
    async def _co_read(self) -> Arm:
        adapter = self._adapter
        loop_read = getattr(adapter, "_loop_read", None)
        if loop_read is not None:
            obs = await loop_read(registers=False)
        else:  # an adapter without the per-tick read: the bare LeRobot call
            obs = await adapter._call(adapter._robot.get_observation)
        joints = {k.removesuffix(".pos"): float(v) for k, v in obs.items() if k.endswith(".pos")}
        return {j: joints[j] for j in JOINTS if j in joints}

    def _read_obs(self) -> Arm:
        obs = self._run(self._co_read())
        self._obs = obs
        self._obs_t = self._clock()
        return dict(obs)

    # ---- the RobotBackend protocol ----------------------------------------------------------------
    def reset(self, seed: int | None = None) -> SceneInfo:
        """Real: no cube to randomise (the operator resets it by hand). Starts the episode timer."""
        scene = (self.cfg.task.get("scene") or {})
        bowl = scene.get("bowl_xy") or [0.22, -0.08]
        spawn = scene.get("spawn_region") or [0.15, 0.25, 0.02, 0.10]
        self.safety.start_episode()
        self._last_detection = None
        self.gripper_at_grasp = None
        self.xy_offset_cm = None
        self._holding_prev = False
        self._held_seen = False
        self._release_xy = None
        return SceneInfo(seed=seed, bowl_xy=(float(bowl[0]), float(bowl[1])), spawn_region=tuple(float(v) for v in spawn))  # type: ignore[arg-type]

    def get_joints(self) -> Arm:
        """The joints now: the last tick's reading if it is fresh, else a new read."""
        if self._obs is not None and self._clock() - self._obs_t <= max(self.dt, 0.02):
            return dict(self._obs)
        return self.read_joints()

    def read_joints(self) -> Arm:
        """A fresh read of the joints from the bus."""
        if not self._connected:
            raise HardwareError("the arm is not connected", int(Exit.HARDWARE))
        return self._read_obs()

    def now(self) -> float:
        return self._clock()

    def set_joints(self, target: Arm) -> Arm:
        """One control tick: safety.check -> send -> sleep to the tick -> read. Returns the joints.

        Raises ``SafetyTrip`` (a ``caap.types.SafetyStop``) after holding the pose."""
        self._need_control()
        started = self._clock()
        try:
            if self._obs is None or started - self._obs_t > 0.25:
                try:
                    self._read_obs()  # the cache is old: the arm may have been moved or have sagged
                except SafetyStop:
                    raise
                except Exception as exc:
                    raise self.safety.trip(f"serial: {_one_line(exc)}", "serial") from exc
            with self.safety.moving():
                cmd = self.safety.check(target, self._obs)  # type: ignore[arg-type]
                deadline = max(self._deadline, started) + self.dt
                try:
                    self._run(self._adapter._send(cmd), timeout=5.0)
                except SafetyStop:
                    raise
                except Exception as exc:
                    raise self.safety.trip(f"serial: {_one_line(exc)}", "serial") from exc
                wait = deadline - self._read_est - self._clock()
                if wait > 0:
                    self._sleep(wait)
                try:
                    self._obs = self._run(self._co_read(), timeout=5.0)
                except SafetyStop:
                    raise
                except Exception as exc:
                    raise self.safety.trip(f"serial: {_one_line(exc)}", "serial") from exc
                self._obs_t = self._clock()
                self._deadline = deadline if self._obs_t <= deadline + self.dt else self._obs_t
                self._jaws.append((self._obs_t, float(self._obs[GRIPPER])))
                self._track_grip(cmd, self._obs)
        except SafetyTrip as trip:
            self._on_trip(trip)
            raise
        return dict(self._obs)

    def _on_trip(self, trip: SafetyTrip) -> None:
        """Hold the pose at once: the adapter writes the present position as the goal."""
        self.last_trip = trip
        self._log(f"trip:{trip.reason}")
        with self.safety.moving():  # a first Ctrl-C must not cut the hold short
            try:
                self._run(self._adapter.stop(), timeout=5.0)
                self._log("hold_after_trip")
            except BaseException as exc:  # a stop that cannot reach the arm is said, never hidden
                self._notice("error", f"the hold after the stop did not reach the arm: {_one_line(exc)}")

    async def _co_frame(self, max_age_ms: int) -> np.ndarray:
        """The camera's newest frame if it is younger than ``max_age_ms``. LeRobot's camera keeps a
        reader thread and stamps every frame, so this is a peek, not a capture; it touches no bus."""
        adapter = self._adapter
        camera = adapter._cameras.get(adapter._primary_name())
        if camera is None:
            raise RuntimeError("no camera is open")

        def peek() -> Any:
            try:
                return camera.read_latest(max_age_ms=max_age_ms)
            except TypeError:  # a camera object whose read_latest takes no age
                return camera.read_latest()

        return np.asarray(await asyncio.get_running_loop().run_in_executor(None, peek))

    def capture(self) -> np.ndarray | None:
        """Newest RGB frame (uint8 HxWx3) from the arm-mounted camera, or None when there is no
        camera or the newest frame is older than ``camera.stale_after_s`` (0.15 s): a stale frame
        sets the safety layer's pause flag and ``camera_error`` says why."""
        if not self._connected or not self._camera or self._readonly:
            return None
        max_age_ms = max(int(self.safety.config.stale_after_s * 1000), 1)
        try:
            frame = self._run(self._co_frame(max_age_ms), timeout=5.0)
        except Exception as exc:
            self.camera_error = _one_line(exc)
            self.safety.note_camera(None)
            return None
        self.camera_error = None
        self.safety.note_camera(0.0)
        return frame

    def capture_fresh(self, settle_s: float = 0.0, timeout_s: float = 2.0) -> np.ndarray | None:
        """A frame taken after the arm settled: wait ``settle_s``, then retry until a fresh frame
        arrives or ``timeout_s`` runs out. None means the camera gave nothing fresh (see
        ``camera_error``)."""
        if settle_s > 0:
            self._sleep(settle_s)
        deadline = self._clock() + timeout_s
        while True:
            frame = self.capture()
            if frame is not None or self._clock() >= deadline or not self._camera:
                return frame
            self._sleep(0.05)

    # ---- perception ------------------------------------------------------------------------------
    def reload_calibration(self) -> None:
        """Re-read config/camera.yaml and poses.yaml (after a calibration or a teach in this process)."""
        self.cfg.camera = _read_yaml(self.cfg.config_dir / "camera.yaml")
        self.poses = load_poses(self.cfg.config_dir)
        self._perception_cache = None

    def perception(self) -> Perception:
        """The detector as camera.yaml configures it (images are loaded on first use)."""
        if self._perception_cache is None:
            self._perception_cache = Perception(self.cfg.camera, self.cfg.config_dir)
        return self._perception_cache

    def fixed_spot(self) -> Detection | None:
        """The taught cube spot (``caap calib fixed``) as a Detection with conf 0.5, or None."""
        cam = self.cfg.camera
        xy = cam.get("fixed_cube_xy")
        try:
            x, y = float(xy[0]), float(xy[1])
        except (TypeError, ValueError, IndexError):
            return None
        yaw = float(cam.get("fixed_cube_yaw_deg") or 0.0)
        return Detection(x=x, y=y, yaw_deg=yaw, conf=0.5)

    def perception_mode(self) -> str:
        """Which detector is active. ``vision`` only when BOTH ``calib bg`` (the empty-table frame) and
        ``calib spots`` (the pixel -> table map) are done: a half-calibrated vision path never silently
        replaces the taught fixed spot. Otherwise ``fixed`` (``calib fixed``), else ``none``."""
        if not self.perception().missing():
            return "vision"
        return "fixed" if self.fixed_spot() is not None else "none"

    def perception_text(self) -> str:
        """What ``status()["perception"]`` says, so nobody is surprised by what detects the cube."""
        mode = self.perception_mode()
        if mode == "fixed":
            return "fixed spot (no vision)"
        if mode == "vision":
            return "vision (" + self.perception().residual_text() + ")"
        return "none (run caap calib fixed, or caap calib bg and caap calib spots)"

    def perception_why(self) -> str:
        """Why that detector is the active one, in plain words."""
        per = self.perception()
        mode = self.perception_mode()
        if mode == "vision":
            return "calib bg and calib spots are both done"
        state = (
            f"vision needs calib bg ({'done' if per.has_background else 'MISSING'}) and "
            f"calib spots ({'done' if per.has_homography else 'MISSING'})"
        )
        if mode == "fixed":
            return state + "; the taught fixed spot is used until both exist"
        return state + ", and no fixed spot is taught (caap calib fixed)"

    def bowl_check_text(self) -> str:
        if self.perception().has_bowl:
            return "calibrated"
        return "no empty-bowl frame (caap calib bg): inferred from the grip history, your y/n decides"

    def require_taught_poses(self, names: tuple[str, ...] = POSE_NAMES) -> dict[str, Arm]:
        """Re-read poses.yaml and raise HardwareError (exit 2) naming the exact `caap robot teach`
        commands when any of ``names`` is missing. Call it before every real trial."""
        self.poses = load_poses(self.cfg.config_dir)
        return require_taught_poses(names, poses=self.poses)

    def taught_bowl_xy(self) -> tuple[float, float]:
        """(x, y) in metres of the taught BOWL pose: forward kinematics of the gripper above the bowl.
        The runner passes it to Skills as scene.bowl_xy (the config value is a simulation default)."""
        self.poses = load_poses(self.cfg.config_dir)
        pose = self.poses.get("bowl")
        if pose is None:
            raise HardwareError("the BOWL pose is not taught yet: run `caap robot teach --name bowl`", int(Exit.USAGE))
        tcp = tcp_pose(pose)
        if tcp is None:
            raise HardwareError("caap.kinematics is not available: cannot compute the bowl position", int(Exit.USAGE))
        return round(tcp[0], 4), round(tcp[1], 4)

    def detect_cube(self) -> Detection | None:
        """Cube pose in the base frame (metres), the same contract as the simulation: valid only while
        the arm is at the taught LOOK pose (within 6 degrees), else None.

        In ``vision`` mode (see ``perception_mode``) a fresh camera frame is searched for the cube and
        nothing found is None, never the fixed spot. In ``fixed`` mode the taught spot comes back
        with confidence 0.5."""
        self.detect_note = ""
        if not self._connected or not self.at_pose("look"):
            self.detect_note = "the arm is not at the LOOK pose"
            return None
        mode = self.perception_mode()
        if mode == "fixed":
            det = self.fixed_spot()
        elif mode == "vision":
            det = self._detect_by_vision()
        else:
            det = None
            self.detect_note = "no fixed spot and no vision calibration"
        self._last_detection = det
        return det

    def _detect_by_vision(self) -> Detection | None:
        if not self._camera:
            self.detect_note = "the camera is not open: connect(camera=True)"
            return None
        frame = self.capture_fresh(timeout_s=1.5)
        if frame is None:
            self.detect_note = f"no fresh camera frame ({self.camera_error or 'stale'})"
            return None
        self.last_look_frame = frame
        try:
            det = self.perception().detect(frame)
        except ValueError as exc:  # a frame of another size than the stored background
            self.detect_note = str(exc)
            return None
        if det is None:
            self.detect_note = "no cube found in the region of interest"
        return det

    def refine_cube(self, hover_z: float = 0.05) -> Detection | None:
        """Closed-loop refine is cut (the camera rides on the arm and sees little from the hover pose):
        this returns the open-loop estimate from the last ``detect_cube()`` at the LOOK pose."""
        return self._last_detection

    def _track_grip(self, cmd: Mapping[str, float], obs: Mapping[str, float] | None) -> None:
        """Remember, tick by tick, that an object was held and WHERE the gripper let go of it. There
        is no bowl camera check, so this history is what ``cube_in_bowl()`` rests on. It never
        raises: bookkeeping must not break a control tick."""
        try:
            if not obs:
                return
            opening, goal = float(obs[GRIPPER]), float(cmd[GRIPPER])
            if gripper_holding(opening, goal):
                self._held_seen = self._holding_prev = True
                self._release_xy = None  # still carrying: only the last release counts
                return
            if self._holding_prev and goal > 25.0:  # the first tick after the jaws started to open
                tcp = tcp_pose(obs)
                self._release_xy = (tcp[0], tcp[1]) if tcp is not None else None
            self._holding_prev = False
        except Exception:  # noqa: BLE001
            pass

    def cube_in_bowl(self) -> bool:
        """Is the cube in the bowl?

        SEEN when the empty-bowl frame stored by ``caap calib bg`` exists and the camera can give a
        fresh frame at the CHECK pose: the live frame against it inside the bowl polygon (the changed
        fraction over ``bowl_min_fraction``). Otherwise INFERRED from the grip history (held, then
        released over the taught BOWL), and a Notice says so once; ``bowl_note`` says why the camera
        could not decide. A cube that slipped out on the way is not detected by the history: the
        operator's y/n at the end of every real trial is the verdict that counts."""
        self.bowl_note = ""
        if self.perception().has_bowl:
            seen = self._bowl_by_camera()
            if seen is not None:
                return seen
        else:
            self.bowl_note = "no empty-bowl frame: run caap calib bg"
        return self._bowl_by_history()

    def _bowl_by_camera(self) -> bool | None:
        """True or False from the camera, or None (with ``bowl_note``) when it cannot tell."""
        if not self._connected or not self._camera or self._readonly:
            self.bowl_note = "the camera is not open: connect(camera=True)"
            return None
        if not self.at_pose("check"):
            self.bowl_note = "the arm is not at the CHECK pose"
            return None
        per = self.perception()
        frame = self.capture_fresh(timeout_s=1.5)
        if frame is None:
            self.bowl_note = f"no fresh camera frame ({self.camera_error or 'stale'})"
            return None
        self.last_check_frame = frame
        try:
            fraction = per.bowl_fraction(frame)
        except ValueError as exc:  # a frame of another size than the stored empty bowl
            self.bowl_note = str(exc)
            return None
        self.bowl_fraction = fraction
        return bool(fraction is not None and fraction >= per.params.bowl_min_fraction)

    def _bowl_by_history(self) -> bool:
        if not self._bowl_notice_sent:
            self._bowl_notice_sent = True
            why = self.bowl_note or "no camera check of the bowl"
            self._notice(
                "info",
                "cube_in_bowl is inferred from the grip history (held, then released over the taught "
                f"bowl): {why}. Your y/n verdict decides.",
            )
        return self.released_over_bowl()

    def released_over_bowl(self) -> bool:
        """The grip history of this episode: something was held, and the jaws let go of it over the taught
        BOWL. Nothing moves and no camera is asked."""
        if not self._held_seen or self._release_xy is None:
            return False
        try:
            bx, by = self.taught_bowl_xy()
        except HardwareError:
            return False
        objects = self.cfg.task.get("objects") or {}
        cube = float((objects.get("cube") or {}).get("size_m", 0.03))
        inner = (objects.get("bowl") or {}).get("inner_xy_m") or [0.12, 0.12]
        half_x = max(float(inner[0]) / 2.0 - cube / 2.0, 0.02)
        half_y = max(float(inner[1]) / 2.0 - cube / 2.0, 0.02)
        rx, ry = self._release_xy
        return abs(rx - bx) <= half_x and abs(ry - by) <= half_y

    def jaws_moving(self) -> bool:
        """Are the jaws still on their way? True while the opening changed by JAWS_STILL or more over the last
        JAWS_WINDOW_S of control ticks. Skills waits for False before it reads or uses a grip."""
        if not self._jaws:
            return False
        newest_t, newest = self._jaws[-1]
        for t, opening in reversed(self._jaws):
            if newest_t - t >= JAWS_WINDOW_S:
                return abs(newest - opening) >= JAWS_STILL
        return True  # not watched for long enough yet

    def is_holding(self) -> bool:
        """The gripper closed on something: its opening is inside the holding band, it stopped
        moving, and it lags its command (the cube blocks it). quackd's inference runs first."""
        if not self._connected:
            return False
        try:
            if bool(self._adapter._holding()):
                self._note_grasp()
                return True
        except Exception:
            pass
        cmd = self.safety.last_command if hasattr(self.safety, "last_command") else None
        obs = self._obs
        if not obs or not cmd:
            return False
        opening, goal = obs[GRIPPER], cmd[GRIPPER]
        holding = gripper_holding(opening, goal)
        if holding:
            self._note_grasp()
        return holding

    def _note_grasp(self) -> None:
        if self.gripper_at_grasp is None and self._obs:
            self.gripper_at_grasp = float(self._obs[GRIPPER])

    def status(self) -> dict[str, Any]:
        """{"ok": bool, "errors": [str], "track_err_deg": float, ...}. Best effort, never raises."""
        errors: list[str] = []
        out: dict[str, Any] = {
            "ok": True,
            "errors": errors,
            "perception": self.perception_text(),
            "perception_why": self.perception_why(),
            "bowl_check": self.bowl_check_text(),
            "track_err_deg": round(self.safety.max_track_err_deg, 2),
            "dt_s": round(self.dt, 4),
            "tick": dict(self.tick_stats),
            "speed_scale": self.speed_scale,
            "port": self.cfg.port,
            "robot_id": self.cfg.robot_id,
            "safety": self.safety.snapshot(),
        }
        try:
            state = self._run(self._adapter.get_state(), timeout=5.0)
            extras = dict(state.extras)
            out["joints"] = extras.get("joints", {})
            out["torque"] = extras.get("torque")
            out["temperature_c"] = extras.get("temperature_c", {})
            out["hot"] = extras.get("hot", [])
            out["out_of_range"] = extras.get("out_of_range", [])
            out["bus_call"] = (extras.get("timing") or {}).get("bus_call", {})
            out["holding"] = bool(state.holding)
            if extras.get("register_error"):
                errors.append(f"register read: {extras['register_error']}")
            if extras.get("hot"):
                errors.append(f"hot joints: {', '.join(extras['hot'])}")
            if extras.get("out_of_range"):
                errors.append(f"outside the calibrated travel: {', '.join(extras['out_of_range'])}")
            if extras.get("torque") is False and not self._readonly:
                errors.append("torque is off on at least one motor")
        except BaseException as exc:
            if isinstance(exc, (KeyboardInterrupt, SystemExit)):
                raise
            errors.append(f"the arm did not answer: {_one_line(exc)}")
        stop = self.safety.stopped
        if stop is not None:
            errors.append(f"stopped: {stop}")
        if self.safety.paused:
            errors.append(self.safety.pause_reason or "paused")
        try:
            from importlib.metadata import version

            out["adapter_version"] = version("quackd-lerobot")
            out["lerobot_version"] = getattr(self._adapter, "lerobot_version", None)
            out["calibration_file"] = getattr(self._adapter, "calibration_file", None)
            out["travel_deg"] = {k: [round(a, 1), round(b, 1)] for k, (a, b) in (getattr(self._adapter, "joint_range_deg", {}) or {}).items()}
            notes = list(getattr(self._adapter, "connect_notes", []) or [])
            if notes:
                out["connect_notes"] = notes
        except Exception:
            pass
        out["ok"] = not errors
        return out

    # ---- motion helpers (operator commands and Skills) -------------------------------------------------
    def duration_for(self, current: Mapping[str, float], target: Mapping[str, float], speed_scale: float | None = None) -> float:
        """Seconds a minimum-jerk move needs at ``speed_scale`` (peak speed = 1.875 x the mean)."""
        scale = speed_scale or self.speed_scale
        vmax = self.safety.config.vmax_deg_s * scale
        arm = max((abs(float(target.get(j, current[j])) - current[j]) for j in ARM_JOINTS), default=0.0)
        grip = abs(float(target.get(GRIPPER, current[GRIPPER])) - current[GRIPPER])
        return max(1.875 * arm / vmax, 1.875 * grip / (GRIPPER_SPEED * scale))

    def describe_move(self, target: Mapping[str, float], speed_scale: float | None = None) -> dict[str, Any]:
        """What a move would do, for the text every command prints before it moves the arm."""
        current = self.get_joints()
        tgt = {j: float(target.get(j, current[j])) for j in JOINTS}
        return {
            "rows": [{"joint": j, "from": current[j], "to": tgt[j], "delta": tgt[j] - current[j]} for j in JOINTS],
            "duration_s": max(self.duration_for(current, tgt, speed_scale), 0.4),
            "speed_scale": speed_scale or self.speed_scale,
            "violations": [
                text
                for j in JOINTS
                if not self._may_stay(j, current[j], tgt[j])
                for text in self.safety.limit_violations({j: tgt[j]})
            ],
        }

    def _may_stay(self, joint: str, now: float, goal: float) -> bool:
        """The safety layer's own rule (``SafetyLayer.check``): a joint that lies outside the safe band
        may stay there and move inward, never outward. An arm folded at its rest pose lies outside it
        with the shoulder and the elbow, and a jog of another joint does not move those."""
        lo, hi = self.safety.soft_limits(joint)
        if now < lo:
            return now - 0.5 <= goal <= hi  # 0.5: two reads of a joint at rest differ a little
        if now > hi:
            return lo <= goal <= now + 0.5
        return False

    def move_joints(
        self,
        target: Mapping[str, float],
        *,
        speed_scale: float | None = None,
        duration_s: float | None = None,
        min_duration_s: float = 0.4,
        settle_s: float = 0.3,
        on_tick: Callable[[Arm], None] | None = None,
    ) -> Arm:
        """A minimum-jerk joint-space move to ``target`` through ``set_joints`` (so through safety).

        The duration comes from the speed scale unless ``duration_s`` asks for longer. After the
        last waypoint the target is held for ``settle_s`` so the servos arrive."""
        self._need_control()
        start = self.read_joints()
        goal = {j: float(target.get(j, start[j])) for j in JOINTS}
        previous = self.safety.speed_scale
        if speed_scale is not None:
            self.safety.speed_scale = speed_scale
        try:
            total = max(self.duration_for(start, goal), min_duration_s, duration_s or 0.0)
            ticks = max(1, math.ceil(total / self.dt))
            self._log("move")
            obs = start
            for k in range(1, ticks + 1):
                f = _min_jerk(k / ticks)
                obs = self.set_joints({j: start[j] + (goal[j] - start[j]) * f for j in JOINTS})
                if on_tick is not None:
                    on_tick(obs)
            for _ in range(math.ceil(settle_s / self.dt)):
                obs = self.set_joints(goal)
            return obs
        finally:
            self.safety.speed_scale = previous

    def hold(self) -> None:
        """Hold the present pose (the adapter re-sends the present position as the goal)."""
        self._need_control()
        self._run(self._adapter.stop(), timeout=5.0)
        self._log("hold")
        obs = self._read_obs()
        self.safety.reset_reference(obs)

    def clear_stop(self, only: str | None = None) -> None:
        """Operator acknowledged a stop: clear the latch, re-anchor on where the arm is. ``only`` names
        the one trip reason that may be cleared; everything else then stays latched or counted."""
        self._need_control()
        self.safety.rearm(self.read_joints(), only=only)
        if only is None:
            self.safety.estop.arm()

    def go_to_pose(self, name: str, *, speed_scale: float | None = None) -> Arm:
        pose = self.poses.get(name)
        if pose is None:
            raise HardwareError(
                f"pose {name!r} is not taught yet: run `caap robot teach --name {name}`", int(Exit.USAGE)
            )
        return self.move_joints(pose, speed_scale=speed_scale)

    def at_pose(self, name: str, tolerance_deg: float = LOOK_TOLERANCE_DEG) -> bool:
        pose = self.poses.get(name)
        if pose is None or not self._connected:
            return False
        obs = self.get_joints()
        return all(abs(obs[j] - pose[j]) <= tolerance_deg for j in ARM_JOINTS)

    # ---- rest and close ------------------------------------------------------------------------
    @contextmanager
    def _rest_step(self) -> Iterator[None]:
        """Run the adapter's rest move at the reduced step (its default 5 deg per 0.1 s), then restore."""
        adapter = self._adapter
        old = getattr(adapter, "max_step_deg", None)
        try:
            adapter.max_step_deg = self.cfg.rest_step_deg
            adapter._set_cap(self.cfg.rest_step_deg)
            yield
        finally:
            if old is not None:
                adapter.max_step_deg = old
                adapter._set_cap(old)

    def _poll_stop(self) -> None:
        """Raised inside a wait that runs no ticks (the rest move): the e-stop keys and Ctrl-C."""
        if self.safety.poll_estop() >= 1:
            raise self.safety.trip("E-STOP pressed: holding the pose", "estop")
        if self.safety.interrupted:
            raise self.safety.trip("Ctrl-C", "sigint")

    def _lowest(self, start: Mapping[str, float], goal: Mapping[str, float], *, in_step: bool) -> float | None:
        """The lowest height of the jaws (metres, from the kinematic model) on the way from ``start`` to
        ``goal``. ``in_step``: our own moves, all joints arrive together. Otherwise the adapter's fold:
        one goal for all, every joint at its own pace. None when the model cannot say."""
        now = {j: float(start[j]) for j in JOINTS}
        delta = {j: float(goal.get(j, now[j])) - now[j] for j in JOINTS}
        step = max(self.cfg.rest_step_deg, 0.5)
        count = max(1, math.ceil(max(abs(d) for d in delta.values()) / step))
        heights: list[float] = []
        for k in range(count + 1):
            if in_step:
                pose = {j: now[j] + delta[j] * k / count for j in JOINTS}
            else:
                pose = {j: now[j] + math.copysign(min(abs(delta[j]), k * step), delta[j]) for j in JOINTS}
            tcp = tcp_pose(pose)
            if tcp is None:
                return None
            heights.append(tcp[2])
        return min(heights)

    def _rise_before_the_fold(self) -> None:
        """From close above the table the adapter's fold first dips: the elbow and the wrist are folded
        while the shoulder is still down, and in the model the jaws go about 1.7 cm below the height they
        rest at, so into the table. Then go up first, to HOME or LOOK, with the jaws left as they are.
        From everywhere else, and from a small jog at rest above all, the fold stays what it was."""
        goal = self.cfg.rest_pose
        if not goal:
            return
        start = self.read_joints()
        here, there = tcp_pose(start), tcp_pose({**start, **goal})
        if here is None or there is None:
            return
        floor = min(here[2], there[2]) - FOLD_DIP_M
        lowest = self._lowest(start, goal, in_step=False)
        if lowest is None or lowest >= floor:
            return
        for name in ("home", "look"):
            pose = self.poses.get(name)
            if pose is None:
                continue
            up = {**pose, GRIPPER: start[GRIPPER]}
            on_the_way, after = self._lowest(start, up, in_step=True), self._lowest(up, goal, in_step=False)
            if on_the_way is not None and after is not None and min(on_the_way, after) >= floor:
                self._notice("info", f"the jaws are close to the table: going up to {name.upper()} first, then to rest")
                break
        else:  # nothing taught that helps: fold with all joints in step, the adapter does the last degrees
            up = {j: min(max(float(goal.get(j, start[j])), lo), hi) for j in JOINTS for lo, hi in [self.safety.soft_limits(j)]}
            up[GRIPPER] = start[GRIPPER]
            self._notice("info", "the jaws are close to the table: folding with all joints in step")
        self._log("rise")
        self.move_joints(up, speed_scale=min(self.speed_scale, 0.5))

    def rest(self) -> Any:
        """Drive to the recorded rest pose through the adapter, with the e-stop keys armed. Returns
        the adapter's ``RestResult`` (``how`` is arrived, already, stalled, timeout, refused or none)."""
        self._need_control()
        self.safety.end_episode()  # going to rest is not part of an episode and its clock
        self._rise_before_the_fold()
        self._log("rest")
        try:
            with self._rest_step():
                result = self._run(self._adapter.go_to_rest(), poll=self._poll_stop)
        except SafetyTrip as trip:
            self._on_trip(trip)
            raise
        except KeyboardInterrupt:
            # Ctrl-C mid-move: cancelling the move leaves the servos with its last goal, so hold now
            self._on_trip(self.safety.trip("Ctrl-C during the rest move", "sigint"))
            raise
        self.rest_result = result
        try:
            self.safety.reset_reference(self._read_obs())
        except Exception:
            pass
        return result

    def close(self, *, rest: bool = True) -> None:
        """Return to rest (unless ``rest`` is False or the arm was stopped), let the adapter release
        torque where it may (only at the rest pose) and shut the thread down. Never drops the arm."""
        if self._closed or self._loop is None:
            self._closed = True
            return
        try:
            if self._connected and not self._readonly:
                if rest and self.safety.stopped is None:
                    try:
                        result = self.rest()
                        if not getattr(result, "reached", False) and getattr(result, "how", "") != "none":
                            self._notice("warn", f"the rest move did not arrive: {getattr(result, 'reason', '')}; torque stays on")
                    except SafetyTrip as trip:
                        self._notice("error", f"rest move stopped: {trip}")
                    except Exception as exc:
                        self._notice("error", f"rest move failed: {_one_line(exc)}")
                elif rest and self.safety.stopped is not None:
                    self._notice("warn", f"not driving to rest after a stop ({self.safety.stopped.reason}); the arm stays held")
            if self._connected and self._readonly:
                self._run(self._adapter._close_port(), timeout=10.0)
            else:
                self._log("close")
                self._run(self._adapter.close(), timeout=40.0)
            self.close_note = getattr(self._adapter, "close_note", None)
        except BaseException as exc:
            if isinstance(exc, (KeyboardInterrupt, SystemExit)):
                raise
            self._notice("error", f"close: {_one_line(exc)}")
        finally:
            self._closed = True
            self._connected = False
            self._shutdown_loop()

    def __enter__(self) -> "RealBackend":
        return self

    def __exit__(self, *exc: object) -> None:
        self.close(rest=exc[0] is None)


def _one_line(exc: BaseException) -> str:
    text = str(exc).strip().splitlines()
    return f"{type(exc).__name__}: {text[0]}" if text else type(exc).__name__
