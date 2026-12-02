"""The thin safety layer CaaP puts in front of the quackd LeRobot adapter.

quackd's ``LeRobotReal`` already guarantees the hard parts: it holds the pose on a stop, disables
torque only at the recorded rest pose, clips goals to the travel in the calibration file and caps
every send with ``max_relative_target``.  This module adds only what quackd lacks.  Every target goes
through ``SafetyLayer.check(target, observed)`` once per control tick, in the thread that sends the
actions, and the result is a clamped target or a ``SafetyTrip`` (a ``caap.types.SafetyStop``):

1. Nothing moves until ``install()`` armed the e-stop and ``mark_held()`` recorded that the arm was
   held first (the ordering rule: hold, then no motion before the first explicit command).
2. A trip is latched until ``rearm()``: the operator decides when to continue.
3. E-stop keys, polled once per tick with ``GetAsyncKeyState`` (Esc 0x1B, Space 0x20): they work
   without console focus.  Off Windows the keys are a no-op.  Any press is a trip (``estop``); the
   backend then calls ``adapter.stop()`` (hold).  There is no torque-off level: the arm is never
   limped away from its rest pose, so the power switch is the real emergency stop.
4. A SIGINT flag (Ctrl-C), checked every tick (``sigint``; the CLI maps it to exit 130).
5. Episode timeout, default 40 s from ``start_episode()`` (``timeout``).
6. Tracking watchdog: an arm joint lags the previous command by more than 25 deg for 0.5 s
   (``tracking``).  The gripper is excluded: closed on a cube it lags by design.
7. speed_scale: the command is a rate-limited path.  Per tick no joint moves more than
   ``min(max_step_deg, hard_cap_deg_s * dt, vmax_deg_s * speed_scale * dt * slack)`` relative to the
   previous command, so ``--speed-scale 0.5`` really is half speed whatever the planner asked for.
   ``dt`` is the measured tick of the backend (``SafetyLayer.dt``), not the nominal 50 Hz.
8. Limits: targets are clamped to the calibrated travel less a 5 deg margin (1 unit for the 0..100
   gripper).  A joint that already sits outside its safe band, such as an arm resting at the end of
   its travel, may hold there and move inward; it is never pulled inward by a command that did not
   ask for it.

Units: degrees (gripper 0..100) and seconds.  Library code never prints: trips and warnings go out as
``caap.events.Notice`` through the optional ``publish`` callable.
"""

from __future__ import annotations

import math
import signal
import sys
import threading
import time
from contextlib import contextmanager
from dataclasses import dataclass, field
from typing import Any, Callable, Iterator, Mapping

from caap.events import Event, Notice
from caap.types import JOINTS, Arm, SafetyStop

ARM_JOINTS: tuple[str, ...] = tuple(j for j in JOINTS if j != "gripper")
GRIPPER = "gripper"
VK_ESCAPE = 0x1B
VK_SPACE = 0x20

KeyState = Callable[[int], bool]


class SafetyTrip(SafetyStop):
    """A SafetyStop that says why.

    reason: ``estop`` | ``sigint`` | ``tracking`` | ``timeout`` | ``invalid`` | ``serial`` |
    ``not_installed`` | ``not_held`` | ``latched``.
    """

    def __init__(self, message: str, reason: str = "stop") -> None:
        super().__init__(message)
        self.reason = reason

    @property
    def exit_code(self) -> int:
        """Exit code the CLI uses: 130 for Ctrl-C, 3 (Exit.SAFETY) for everything else."""
        return 130 if self.reason == "sigint" else 3


# ------------------------------------------------------------------------------------- configuration
def _pair(value: Any, default: tuple[float, float]) -> tuple[float, float]:
    try:
        lo, hi = value
        return float(lo), float(hi)
    except (TypeError, ValueError):
        return default


@dataclass(frozen=True)
class SafetyConfig:
    """Numbers the safety layer enforces. Build it from the parsed ``config/so101.yaml``."""

    limits: dict[str, tuple[float, float]] = field(
        default_factory=lambda: {
            "shoulder_pan": (-110.0, 110.0),
            "shoulder_lift": (-100.0, 100.0),
            "elbow_flex": (-96.0, 96.0),
            "wrist_flex": (-95.0, 95.0),
            "wrist_roll": (-157.0, 163.0),
            "gripper": (0.0, 100.0),
        }
    )
    """Fallback limits. After connect the calibrated travel read by the adapter replaces them."""
    margin_deg: float = 5.0
    gripper_margin: float = 1.0
    max_step_deg: float = 10.0
    gripper_max_step: float = 10.0
    hz: float = 50.0
    vmax_deg_s: float = 120.0
    hard_cap_deg_s: float = 120.0
    speed_scale: float = 0.5
    speed_slack: float = 1.5
    track_err_deg: float = 25.0
    track_err_s: float = 0.5
    episode_timeout_s: float = 40.0
    stale_after_s: float = 0.15

    @property
    def dt(self) -> float:
        return 1.0 / self.hz

    @classmethod
    def from_mapping(cls, cfg: Mapping[str, Any] | None) -> "SafetyConfig":
        """Read the parsed ``config/so101.yaml`` (missing keys keep the defaults above)."""
        cfg = cfg or {}
        base = cls()
        control = cfg.get("control") or {}
        watch = cfg.get("watchdogs") or {}
        extra = cfg.get("safety") or {}
        camera = cfg.get("camera") or {}
        limits = dict(base.limits)
        for joint, pair in (cfg.get("limits") or {}).items():
            limits[str(joint)] = _pair(pair, limits.get(str(joint), (-180.0, 180.0)))
        max_step = float(control.get("max_step_deg", base.max_step_deg))
        return cls(
            limits=limits,
            margin_deg=float(extra.get("margin_deg", base.margin_deg)),
            gripper_margin=float(extra.get("gripper_margin", base.gripper_margin)),
            max_step_deg=max_step,
            gripper_max_step=float(extra.get("gripper_max_step", max_step)),
            hz=float(control.get("hz", base.hz)),
            vmax_deg_s=float(control.get("vmax_deg_s", base.vmax_deg_s)),
            hard_cap_deg_s=float(control.get("hard_cap_deg_s", base.hard_cap_deg_s)),
            speed_scale=float(control.get("speed_scale", base.speed_scale)),
            speed_slack=float(extra.get("speed_slack", base.speed_slack)),
            track_err_deg=float(watch.get("track_err_deg", base.track_err_deg)),
            track_err_s=float(watch.get("track_err_s", base.track_err_s)),
            episode_timeout_s=float(watch.get("episode_timeout_s", base.episode_timeout_s)),
            stale_after_s=float(camera.get("stale_after_s", base.stale_after_s)),
        )


# ----------------------------------------------------------------------------------------- key state
def windows_key_state() -> KeyState | None:
    """``vk -> is the key physically down`` through GetAsyncKeyState, or None off Windows."""
    if sys.platform != "win32":
        return None
    try:
        import ctypes

        fn = ctypes.windll.user32.GetAsyncKeyState  # type: ignore[attr-defined]
        fn.argtypes = [ctypes.c_int]
        fn.restype = ctypes.c_short
    except Exception:
        return None

    def key_down(vk: int) -> bool:
        return bool(fn(vk) & 0x8000)

    return key_down


class EStop:
    """Edge-triggered e-stop keys. ``poll()`` runs once per control tick and returns ``presses``.

    A press is an up -> down transition of ESC or SPACE; a key that is held counts once, and a key
    already down when ``arm()`` ran does not count at all.
    """

    def __init__(
        self,
        key_state: KeyState | None = None,
        *,
        keys: tuple[int, ...] = (VK_ESCAPE, VK_SPACE),
        clock: Callable[[], float] = time.monotonic,
        debounce_s: float = 0.05,
    ) -> None:
        self.key_state = key_state
        self.keys = keys
        self._clock = clock
        self._debounce_s = debounce_s
        self.presses = 0
        self._was_down = False
        self._last_press_t = -1e9

    @property
    def available(self) -> bool:
        """False when there is no key source (off Windows): the e-stop keys are then a no-op."""
        return self.key_state is not None

    def _down(self) -> bool:
        if self.key_state is None:
            return False
        try:
            return any(self.key_state(k) for k in self.keys)
        except Exception:  # a failing key source must never crash the control loop
            return False

    def arm(self) -> None:
        """Take the current key state as the baseline."""
        self._was_down = self._down()

    def reset(self) -> None:
        self.presses = 0
        self._last_press_t = -1e9
        self.arm()

    def poll(self) -> int:
        down = self._down()
        now = self._clock()
        if down and not self._was_down and now - self._last_press_t >= self._debounce_s:
            self.presses += 1
            self._last_press_t = now
        self._was_down = down
        return self.presses


# ----------------------------------------------------------------------------------------- the layer
class SafetyLayer:
    """See the module docstring. One instance per RealBackend. ``check`` is called from the single
    thread that sends actions; the other methods are called from the same thread or are flag reads."""

    def __init__(
        self,
        config: SafetyConfig | Mapping[str, Any] | None = None,
        *,
        key_state: KeyState | None = None,
        use_windows_keys: bool = True,
        publish: Callable[[Event], None] | None = None,
        clock: Callable[[], float] = time.perf_counter,
        require_install: bool = True,
        require_hold: bool = True,
    ) -> None:
        self.config = config if isinstance(config, SafetyConfig) else SafetyConfig.from_mapping(config)
        if key_state is None and use_windows_keys:
            key_state = windows_key_state()
        self.estop = EStop(key_state, clock=clock)
        self._clock = clock
        self._publish = publish
        self._require_install = require_install
        self._require_hold = require_hold
        self._speed_scale = self.config.speed_scale
        self.dt = self.config.dt
        self._travel: dict[str, tuple[float, float]] = dict(self.config.limits)
        self._installed = False
        self._held = False
        self._sigint = threading.Event()
        self._prev_sigint: Any = None
        self._moving = 0
        self._moving_lock = threading.Lock()
        self.stopped: SafetyTrip | None = None
        self.paused = False
        self.pause_reason = ""
        self._last_cmd: Arm | None = None
        self._episode_t0: float | None = None
        self._over_since: float | None = None
        self.track_err_deg = 0.0
        self.max_track_err_deg = 0.0
        self.track_err_by_joint: dict[str, float] = {}
        self.stats: dict[str, int] = {"ticks": 0, "limit_clamps": 0, "step_clamps": 0, "trips": 0}

    # ---- configuration views -------------------------------------------------------------------
    @property
    def speed_scale(self) -> float:
        return self._speed_scale

    @speed_scale.setter
    def speed_scale(self, value: float) -> None:
        value = float(value)
        if not math.isfinite(value) or not (0.0 < value <= 1.0):
            raise ValueError(f"speed_scale must be in (0, 1], got {value}")
        self._speed_scale = value

    def set_travel(self, ranges: Mapping[str, tuple[float, float]]) -> None:
        """Replace the fallback limits by the travel the calibration file gives (degrees)."""
        for joint, (lo, hi) in ranges.items():
            if joint in JOINTS:
                self._travel[joint] = (float(lo), float(hi))

    def travel(self, joint: str) -> tuple[float, float]:
        return self._travel[joint]

    @property
    def last_command(self) -> Arm | None:
        """The command of the previous tick (None before the first tick or after a rearm)."""
        return dict(self._last_cmd) if self._last_cmd is not None else None

    def soft_limits(self, joint: str) -> tuple[float, float]:
        lo, hi = self._travel[joint]
        margin = self.config.gripper_margin if joint == GRIPPER else self.config.margin_deg
        return lo + margin, hi - margin

    def step_cap(self, joint: str) -> float:
        """Largest change of one joint's command per tick (the speed limit at this tick length)."""
        cfg = self.config
        if joint == GRIPPER:
            return cfg.gripper_max_step
        speed_cap = cfg.vmax_deg_s * self._speed_scale * self.dt * cfg.speed_slack
        return max(min(cfg.max_step_deg, cfg.hard_cap_deg_s * self.dt, speed_cap), 1e-3)

    def max_speed_deg_s(self) -> float:
        """The joint speed the planner may assume at the current speed scale."""
        return self.config.vmax_deg_s * self._speed_scale

    def limit_violations(self, target: Mapping[str, float]) -> list[str]:
        """Human-readable joints whose target lies outside the safe band (for pre-flight text)."""
        out = []
        for joint in JOINTS:
            if joint not in target:
                continue
            lo, hi = self.soft_limits(joint)
            value = float(target[joint])
            if not (lo - 1e-6 <= value <= hi + 1e-6):
                out.append(f"{joint} {value:.1f} is outside the safe range [{lo:.1f}, {hi:.1f}]")
        return out

    # ---- lifecycle -----------------------------------------------------------------------------
    @property
    def installed(self) -> bool:
        return self._installed

    @property
    def held(self) -> bool:
        return self._held

    def install(self, *, sigint: bool = True) -> "SafetyLayer":
        """Arm the e-stop and (main thread only) route Ctrl-C to a flag. Call before any motion."""
        self._installed = True
        self.estop.arm()
        if sigint and threading.current_thread() is threading.main_thread():
            try:
                self._prev_sigint = signal.signal(signal.SIGINT, self._on_sigint)
            except (ValueError, OSError):
                self._prev_sigint = None
        if not self.estop.available:
            self._notice("warn", "E-stop keys are not available on this OS: use the power switch.")
        return self

    def uninstall(self) -> None:
        if self._prev_sigint is not None:
            try:
                signal.signal(signal.SIGINT, self._prev_sigint)
            except (ValueError, OSError):
                pass
            self._prev_sigint = None
        self._installed = False

    def __enter__(self) -> "SafetyLayer":
        return self.install()

    def __exit__(self, *exc: object) -> None:
        self.uninstall()

    def _on_sigint(self, signum: int, frame: Any) -> None:
        already = self._sigint.is_set()
        self._sigint.set()
        # Inside a control tick the flag is enough (the next check raises SafetyTrip). Anywhere else
        # (waiting for a key, a camera wait) interrupt right away; a second Ctrl-C always does.
        if already or self._moving == 0:
            raise KeyboardInterrupt

    def interrupt(self) -> None:
        """Set the Ctrl-C flag (what the signal handler does; also used by tests)."""
        self._sigint.set()

    @property
    def interrupted(self) -> bool:
        return self._sigint.is_set()

    @contextmanager
    def moving(self) -> Iterator[None]:
        """Mark a control tick in flight so Ctrl-C sets the flag instead of raising mid-write."""
        with self._moving_lock:
            self._moving += 1
        try:
            yield
        finally:
            with self._moving_lock:
                self._moving -= 1

    def mark_held(self, observed: Mapping[str, float]) -> None:
        """Record that the arm was held first, and anchor the rate limiter where the arm is."""
        self._held = True
        self.reset_reference(observed)

    def reset_reference(self, observed: Mapping[str, float]) -> None:
        """Re-anchor the rate limiter on where the arm is (after a hold, a rest move, a rearm)."""
        self._last_cmd = {j: float(observed[j]) for j in JOINTS}
        self._over_since = None

    def rearm(self, observed: Mapping[str, float] | None = None, *, only: str | None = None) -> None:
        """Clear a trip. Only operator-facing code calls this, after the pose was held.

        ``only`` names the ONE reason that may be cleared (a supervisor may continue after ``timeout`` and
        after nothing else). Any other latched stop is raised again, and an e-stop press or a Ctrl-C that
        came meanwhile stays counted: the next tick stops on it."""
        if only is None:
            self._sigint.clear()
            self.estop.reset()
        elif self.stopped is not None and self.stopped.reason != only:
            raise self.stopped
        self.stopped = None
        self._over_since = None
        self._last_cmd = None
        self.paused = False
        self.pause_reason = ""
        if observed is not None:
            self.reset_reference(observed)

    def start_episode(self) -> None:
        self._episode_t0 = self._clock()
        self._over_since = None
        self.max_track_err_deg = 0.0

    def end_episode(self) -> None:
        self._episode_t0 = None

    def episode_elapsed(self) -> float | None:
        return None if self._episode_t0 is None else self._clock() - self._episode_t0

    def note_camera(self, age_s: float | None) -> bool:
        """Report the age of the newest camera frame. Returns True if the camera is stale (paused)."""
        stale = age_s is None or age_s > self.config.stale_after_s
        self.paused = stale
        self.pause_reason = "camera frame is stale" if stale else ""
        return stale

    def poll_estop(self) -> int:
        """Poll the e-stop keys now (hold loops and waits that run no ticks call this)."""
        return self.estop.poll()

    def stop_requested(self) -> bool:
        """True once a stop was asked for: a key press, Ctrl-C or a latched trip. This is what the
        adapter's connect retries poll (``set_stop_check``)."""
        return self.estop.poll() > 0 or self._sigint.is_set() or self.stopped is not None

    def trip(self, message: str, reason: str) -> SafetyTrip:
        """Latch a trip raised outside ``check`` (serial failure, for instance) and return it."""
        return self._trip(message, reason)

    def snapshot(self) -> dict[str, Any]:
        return {
            "installed": self._installed,
            "held": self._held,
            "estop_keys": self.estop.available,
            "estop_presses": self.estop.presses,
            "stopped": None
            if self.stopped is None
            else {"reason": self.stopped.reason, "message": str(self.stopped)},
            "paused": self.paused,
            "pause_reason": self.pause_reason,
            "speed_scale": self._speed_scale,
            "dt_s": round(self.dt, 4),
            "step_cap_deg": round(self.step_cap(ARM_JOINTS[0]), 3),
            "track_err_deg": round(self.track_err_deg, 2),
            "max_track_err_deg": round(self.max_track_err_deg, 2),
            **self.stats,
        }

    # ---- the check -----------------------------------------------------------------------------
    def check(self, target: Mapping[str, float], observed: Mapping[str, float]) -> Arm:
        """Return the clamped target for this tick, or raise SafetyTrip."""
        cfg = self.config
        now = self._clock()
        # Ordering refusals are programming errors, not emergencies: they refuse the call and do
        # not latch, so the caller can install / hold and try again.
        if self._require_install and not self._installed:
            raise SafetyTrip("the e-stop is not installed: install it before any motion", "not_installed")
        if self._require_hold and not self._held:
            raise SafetyTrip("the arm was not held first: hold, then send the first command", "not_held")
        if self.stopped is not None:
            self.estop.poll()
            reason = self.stopped.reason
            raise SafetyTrip(f"stopped ({reason}): {self.stopped}", "sigint" if reason == "sigint" else "latched")

        if self.estop.poll() >= 1:
            raise self._trip("E-STOP pressed: holding the pose", "estop")
        if self._sigint.is_set():
            raise self._trip("Ctrl-C", "sigint")
        if self._episode_t0 is not None and now - self._episode_t0 > cfg.episode_timeout_s:
            raise self._trip(f"episode timeout: more than {cfg.episode_timeout_s:g} s", "timeout")

        obs = self._arm(observed, "observed")
        ref = self._last_cmd if self._last_cmd is not None else obs
        self._watch_tracking(obs, now)

        unknown = [k for k in target if k not in JOINTS]
        if unknown:
            raise self._trip(f"unknown joint(s) in the target: {unknown}", "invalid")
        cmd: Arm = {}
        for joint in JOINTS:
            raw = target.get(joint, ref[joint])
            try:
                value = float(raw)
            except (TypeError, ValueError):
                raise self._trip(f"target for {joint} is not a number: {raw!r}", "invalid") from None
            if not math.isfinite(value):
                raise self._trip(f"target for {joint} is not finite: {value}", "invalid")
            lo, hi = self.soft_limits(joint)
            # A joint resting outside the safe band may stay there and move inward, never outward.
            lo, hi = min(lo, obs[joint]), max(hi, obs[joint])
            clipped = min(max(value, lo), hi)
            if clipped != value:
                self.stats["limit_clamps"] += 1
            cap = self.step_cap(joint)
            step = clipped - ref[joint]
            if abs(step) > cap:
                clipped = ref[joint] + math.copysign(cap, step)
                self.stats["step_clamps"] += 1
            cmd[joint] = clipped
        self._last_cmd = cmd
        self.stats["ticks"] += 1
        return dict(cmd)

    # ---- internals -----------------------------------------------------------------------------
    def _arm(self, values: Mapping[str, float] | None, what: str) -> Arm:
        if values is None:
            raise self._trip(f"no {what} joint values", "invalid")
        out: Arm = {}
        for joint in JOINTS:
            try:
                v = float(values[joint])
            except (KeyError, TypeError, ValueError):
                raise self._trip(f"{what} joints are missing {joint}", "invalid") from None
            if not math.isfinite(v):
                raise self._trip(f"{what} {joint} is not finite", "invalid")
            out[joint] = v
        return out

    def _watch_tracking(self, obs: Arm, now: float) -> None:
        cfg = self.config
        if self._last_cmd is None:
            self.track_err_deg = 0.0
            return
        errs = {j: abs(self._last_cmd[j] - obs[j]) for j in ARM_JOINTS}
        self.track_err_by_joint = errs
        worst = max(errs.values())
        self.track_err_deg = worst
        self.max_track_err_deg = max(self.max_track_err_deg, worst)
        if worst > cfg.track_err_deg:
            if self._over_since is None:
                self._over_since = now
            elif now - self._over_since >= cfg.track_err_s:
                joint = max(errs, key=errs.get)  # type: ignore[arg-type]
                raise self._trip(
                    f"tracking error {worst:.1f} deg on {joint} for {now - self._over_since:.2f} s "
                    f"(limit {cfg.track_err_deg:g} deg for {cfg.track_err_s:g} s)",
                    "tracking",
                )
        else:
            self._over_since = None

    def _trip(self, message: str, reason: str) -> SafetyTrip:
        exc = SafetyTrip(message, reason)
        if self.stopped is None:
            self.stopped = exc
            self.stats["trips"] += 1
            self._notice("error", f"SAFETY STOP ({reason}): {message}")
        return exc

    def _notice(self, level: str, message: str) -> None:
        if self._publish is not None:
            try:
                self._publish(Notice(level=level, message=message))  # type: ignore[arg-type]
            except Exception:
                pass
