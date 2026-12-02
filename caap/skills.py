"""The only API an LLM-written policy may call.

THE DOCSTRINGS IN THIS FILE ARE THE PROMPT: they are extracted by `skills_docs()` and shown to the
coder and to the live agent. Keep them short, precise and in the units below. Signatures are frozen;
S2 fills in the bodies (Skills runs inside the parent process; the sandbox proxies calls to it).

Units: metres, degrees, seconds. Base frame: x forward, y left, z up. The gripper is 0 (closed) to
100 (open). A policy file holds a PARAMS dict (numbers only) and `def run(s) -> str` that returns
"done" or "failed: <reason>".

This module is imported by every sandbox child process, so it stays light: no numpy, mujoco or yaml
at import time. The class is backend-agnostic: it only uses the RobotBackend methods, the config,
the poses and a kinematics object (caap.kinematics or anything with the same functions)."""

from __future__ import annotations

import inspect
import math
from dataclasses import replace
from pathlib import Path
from typing import Any, Mapping, Sequence

from caap.types import JOINTS, Detection, PlanResult, SafetyStop

WaypointT = tuple[float, float, float, float, float, int]
"""(x, y, z, yaw_deg, t_arrive_s, grip): t_arrive_s is cumulative from now; grip 0=open 1=closed."""

SKILL_NAMES: tuple[str, ...] = (
    "look",
    "detect_cube",
    "refine_cube",
    "bowl_pose",
    "tcp",
    "gripper",
    "plan",
    "execute",
    "move_to",
    "open_gripper",
    "close_gripper",
    "is_holding",
    "go_home",
    "cube_in_bowl",
    "status",
    "recover",
    "log",
    "mark",
)
"""Whitelist of methods the sandbox will forward from a policy to a Skills instance."""

# Taught poses live in config/poses.yaml (null = not taught). Until they are taught, the sim and
# the first real runs use these code defaults: degrees in JOINTS order, gripper 0-100. They were
# found with tools/reach.py's pose search on the Menagerie model:
#   home   arm raised and folded, gripper open, camera sees little (the safe start and end pose)
#   look   camera 24 cm above the table, looking down at the spawn box (x 0.15-0.25, y 0.02-0.10)
#   bowl   tip 10 cm above the bowl centre (0.22, -0.08), approach axis 20 deg off vertical
#   check  camera 24 cm above the bowl, looking into it
DEFAULT_POSES: dict[str, list[float]] = {
    "home": [0.0, -60.0, 25.0, 85.0, -75.0, 100.0],
    "look": [-19.3, -61.3, 21.8, 87.0, -88.8, 100.0],
    "bowl": [25.6, -22.3, 18.1, 74.2, 119.8, 100.0],
    "check": [14.2, -59.3, 20.5, 87.0, -60.0, 100.0],
}

LOOK_SETTLE_S = 0.4  # image settle time after arriving at the LOOK pose
JAWS_SETTLE_S = 1.5  # the longest extra wait for real jaws to stand still after a gripper command
HOVER_SETTLE_S = 0.25
_GRIPPER_VMAX_PCT_S = 450.0  # same as caap.kinematics.GRIPPER_VMAX_PCT_S
_DEFAULT_LIMITS = {
    "shoulder_pan": [-110.0, 110.0],
    "shoulder_lift": [-100.0, 100.0],
    "elbow_flex": [-96.0, 96.0],
    "wrist_flex": [-95.0, 95.0],
    "wrist_roll": [-157.0, 163.0],
    "gripper": [0.0, 100.0],
}


class EpisodeTimeout(RuntimeError):
    """The episode used up its time budget (robot time since the first motion)."""


# ----------------------------------------------------------------------------------- config
def load_config(config_dir: str | Path | None = None) -> dict[str, Any]:
    """config/so101.yaml and config/task_pick_place.yaml merged into one dict (their keys are
    disjoint). CAAP_CONFIG_DIR is honoured. A fresh dict each call."""
    import yaml

    from caap.paths import config_dir as default_dir

    base = Path(config_dir) if config_dir else default_dir()
    merged: dict[str, Any] = {}
    for name in ("so101.yaml", "task_pick_place.yaml"):
        path = base / name
        if path.exists():
            merged.update(yaml.safe_load(path.read_text(encoding="utf-8")) or {})
    return merged


def load_poses(config_dir: str | Path | None = None) -> dict[str, Any]:
    """config/poses.yaml as {name: [6 numbers] | None}."""
    import yaml

    from caap.paths import config_dir as default_dir

    path = (Path(config_dir) if config_dir else default_dir()) / "poses.yaml"
    if not path.exists():
        return {}
    return dict(yaml.safe_load(path.read_text(encoding="utf-8")) or {})


def _sigma(u: float) -> float:
    return u * u * u * (10.0 + u * (-15.0 + 6.0 * u))


def _fmt(values: Sequence[float]) -> str:
    return "(" + ", ".join(f"{v:.3f}" for v in values) + ")"


class Skills:
    """Robot skills. All motions are validated and rate-limited; a refused motion never moves the arm."""

    def __init__(
        self,
        backend: Any,
        kinematics: Any = None,
        config: Mapping[str, Any] | None = None,
        poses: Mapping[str, Any] | None = None,
        *,
        safety: Any = None,
        speed_scale: float | None = None,
        episode_timeout_s: float | None = None,
    ) -> None:
        """backend: a RobotBackend. kinematics: caap.kinematics or an object with the same
        plan_waypoints/fk functions (default: the module). config: so101.yaml + task yaml merged
        (load_config()). poses: poses.yaml content; null entries fall back to DEFAULT_POSES.
        safety: optional object with check(target_joints_dict); it may raise SafetyStop.
        One instance per episode: telemetry() accumulates."""
        self.backend = backend
        if kinematics is None:
            import caap.kinematics as kin_module

            kinematics = kin_module.default()
        self.kin = kinematics
        self.cfg: Mapping[str, Any] = config if config is not None else load_config()
        self._poses_raw: Mapping[str, Any] = poses if poses is not None else load_poses()
        self.safety = safety
        control = self.cfg.get("control") or {}
        self.vmax = float(control.get("vmax_deg_s", 120.0))
        self.speed_scale = float(
            speed_scale if speed_scale is not None else control.get("speed_scale", 0.5)
        )
        margin = float(control.get("plan_margin_deg", 5.0))
        raw_limits = self.cfg.get("limits") or _DEFAULT_LIMITS
        self.limits: dict[str, list[float]] = {}
        for name in JOINTS:
            lo, hi = raw_limits.get(name, _DEFAULT_LIMITS[name])
            m = 0.0 if name == "gripper" else margin
            self.limits[name] = [float(lo) + m, float(hi) - m]
        self.workspace = dict(self.cfg.get("workspace") or {})
        scene = self.cfg.get("scene") or {}
        self._bowl_xy = tuple(float(v) for v in scene.get("bowl_xy", (0.22, -0.08)))
        self.dt = float(getattr(backend, "dt", 0.02))
        self.episode_timeout_s = episode_timeout_s

        self._plans: dict[int, Any] = {}
        self._next_plan = 1
        self._det: Detection | None = None
        self._open_pct = 100.0
        self._last_cmd: list[float] | None = None
        self._t0: float | None = None
        self._motion_s = 0.0
        self._floor_s = 0.0
        self._marks: dict[str, float] = {}
        self._log_lines: list[str] = []
        self._refusals: list[str] = []
        self._recoveries = 0
        self._stopped = False
        self._timed_out = False
        self._grasp_opening: float | None = None
        self._n_plans = 0
        self._n_exec = 0
        self._clamp_poll: bool | None = None

    # ---- internals -------------------------------------------------------------------------
    def _now(self) -> float:
        return float(self.backend.now())

    def _elapsed(self) -> float:
        return 0.0 if self._t0 is None else self._now() - self._t0

    def _note(self, msg: str) -> None:
        self._log_lines.append(f"[t={self._elapsed():.2f}s] {str(msg)[:400]}")

    def _observed(self) -> list[float]:
        obs = self.backend.get_joints()
        return [float(obs[j]) for j in JOINTS]

    def _pose(self, name: str) -> list[float]:
        raw = self._poses_raw.get(name) if self._poses_raw else None
        if raw is None:
            return list(DEFAULT_POSES[name])
        if isinstance(raw, Mapping):
            vals = [float(raw.get(j, 0.0)) for j in JOINTS]
        else:
            vals = [float(v) for v in raw]
        if len(vals) == 5:
            vals.append(self._open_pct)
        if len(vals) != 6:
            raise ValueError(
                f"pose {name!r} in poses.yaml must hold 6 numbers (see caap.types.JOINTS)"
            )
        return vals

    def _send(self, target: Sequence[float]) -> None:
        """One control tick: safety hook, backend.set_joints (blocks one tick), bookkeeping."""
        if self._stopped:
            raise SafetyStop("the arm was stopped earlier in this episode; no more motion")
        if self._timed_out:
            raise EpisodeTimeout("episode time budget used up")
        if self._t0 is None:
            self._t0 = self._now()
        arm = {j: float(v) for j, v in zip(JOINTS, target)}
        before = self._now()
        try:
            if self.safety is not None:
                self.safety.check(arm)
            self.backend.set_joints(arm)
        except SafetyStop:
            self._stopped = True
            raise
        self._motion_s += self._now() - before
        self._last_cmd = [float(v) for v in target]
        if self.episode_timeout_s is not None and self._elapsed() > self.episode_timeout_s:
            self._timed_out = True
            raise EpisodeTimeout(f"episode time budget of {self.episode_timeout_s:.0f} s used up")

    def _clamp_reported(self) -> bool:
        """True if the backend reports status()["clamped"] (the real safety layer does; the sim
        does not). Checked once, so the sim pays nothing per tick."""
        if self._clamp_poll is None:
            try:
                self._clamp_poll = "clamped" in (self.backend.status() or {})
            except Exception:
                self._clamp_poll = False
        return bool(self._clamp_poll)

    def _hold(self, seconds: float) -> None:
        if seconds <= 0:
            return
        cmd = self._last_cmd if self._last_cmd is not None else self._observed()
        for _ in range(max(1, int(math.ceil(seconds / self.dt - 1e-9)))):
            self._send(cmd)

    def _move_joints(self, target: Sequence[float], duration: float, settle_s: float = 0.0) -> None:
        """Joint-space minimum-jerk move from the observed joints. The duration is stretched when
        the speed limit (vmax * speed scale) would be exceeded."""
        cur = self._observed()
        tgt = [float(v) for v in target]
        v_lim = max(self.vmax * self.speed_scale, 1e-6)
        arm_delta = max(abs(tgt[j] - cur[j]) for j in range(5))
        grip_delta = abs(tgt[5] - cur[5])
        # minimum-jerk peak speed is 1.875 * delta / T
        need = max(1.875 * arm_delta / v_lim, 1.875 * grip_delta / _GRIPPER_VMAX_PCT_S)
        total = max(float(duration), need * 1.02, self.dt)
        self._floor_s += max(
            1.875 * arm_delta / max(self.vmax, 1e-6), 1.875 * grip_delta / _GRIPPER_VMAX_PCT_S
        )
        if total > float(duration) + 0.05:
            self._note(f"move stretched from {duration:.2f} s to {total:.2f} s (speed limit)")
        n = max(1, int(math.ceil(total / self.dt - 1e-9)))
        for k in range(1, n + 1):
            s = _sigma(k / n)
            self._send([c + s * (t - c) for c, t in zip(cur, tgt)])
        self._hold(settle_s)

    def _move_gripper(self, pct: float, duration: float) -> None:
        cur = self._cmd_or_observed()
        tgt = list(cur)
        tgt[5] = max(0.0, min(100.0, float(pct)))
        # arm joints stay exactly where they are commanded
        delta = abs(tgt[5] - cur[5])
        total = max(float(duration), 1.875 * delta / _GRIPPER_VMAX_PCT_S * 1.02, self.dt)
        self._floor_s += 1.875 * delta / _GRIPPER_VMAX_PCT_S
        n = max(1, int(math.ceil(total / self.dt - 1e-9)))
        for k in range(1, n + 1):
            s = _sigma(k / n)
            row = list(cur)
            row[5] = cur[5] + s * (tgt[5] - cur[5])
            self._send(row)

    def _settle_jaws(self) -> None:
        """A real gripper arrives well after its command. A lift that starts on time would start before the
        cube is squeezed, and is_holding() would say yes while empty jaws are still closing. So wait until the
        backend says that they stand still. The simulator has no `jaws_moving` and keeps its timing."""
        moving = getattr(self.backend, "jaws_moving", None)
        if not callable(moving):
            return
        for _ in range(int(JAWS_SETTLE_S / self.dt)):
            if moving() is not True:
                return
            self._hold(self.dt)

    def _cmd_or_observed(self) -> list[float]:
        return list(self._last_cmd) if self._last_cmd is not None else self._observed()

    def _plan_one(
        self, waypoints: Sequence[Sequence[float]], open_pct: float | None = None
    ) -> PlanResult:
        start = self._observed()
        if self._last_cmd is not None:  # keep squeezing: the command on a held cube is tighter than what is observed
            start[5] = min(float(start[5]), float(self._last_cmd[5]))
        wps = [tuple(float(v) for v in w) for w in waypoints]
        res, traj = self.kin.plan_waypoints(
            wps,
            start,
            self.limits,
            self.vmax,
            self.speed_scale,
            self.dt,
            workspace=self.workspace,
            open_pct=self._open_pct if open_pct is None else open_pct,
            closed_pct=0.0 if open_pct is None else open_pct,
            yaw_period_deg=90.0,  # a cube looks the same every 90 degrees: least wrist roll wins
        )
        self._n_plans += 1
        if not res.ok or traj is None:
            self._refusals.append(f"{res.reason}@{res.step}")
            self._note(f"plan refused: {res}")
            return res
        pid = self._next_plan
        self._next_plan += 1
        self._plans[pid] = traj
        return replace(res, id=pid)

    def _fly(self, x: float, y: float, z: float, yaw_deg: float, duration: float) -> bool:
        """Cartesian move that grows its duration until the speed check passes (for skills that
        must not fail on timing: refine_cube). Keeps the gripper as it is."""
        grip = self._cmd_or_observed()[5]
        for factor in (1.0, 1.4, 2.0, 2.8, 4.0):
            res = self._plan_one([(x, y, z, yaw_deg, duration * factor, 0)], open_pct=grip)
            if res.ok:
                return self.execute(res)
            if res.reason != "too_fast":
                return False
        return False

    # ---- sensing ---------------------------------------------------------------------------
    def look(self, duration: float = 1.0) -> bool:
        """Move to the taught LOOK pose (the camera looks down at the work area), let the image
        settle and detect the cube. Call this before detect_cube(). True if the cube was found.
        The move is stretched beyond `duration` when the speed limit needs it."""
        pose = self._pose("look")
        self._move_joints(pose, duration, settle_s=LOOK_SETTLE_S)
        det = self.backend.detect_cube()
        self._det = det
        if det is None:
            self._note("look: no cube found")
        else:
            self._note(f"look: cube at {_fmt((det.x, det.y))} yaw {det.yaw_deg:.1f}")
        return det is not None

    def detect_cube(self) -> tuple[float, float, float] | None:
        """(x, y, yaw_deg) of the cube from the last look(), or None. Never call it while moving."""
        d = self._det
        return None if d is None else (float(d.x), float(d.y), float(d.yaw_deg))

    def refine_cube(self, hover_z: float = 0.05) -> tuple[float, float, float] | None:
        """Hover hover_z metres above the last detection and return the best (x, y, yaw_deg) for
        the grasp, or None. The estimate still comes from the LOOK-pose detection (the camera rides
        on the arm, so there is no closed-loop correction): expect about 5 mm of error, grasp with
        the jaws open wide and tune x_off / y_off from the feedback. hover_z is the height of the
        gripper tip above the table; the arm stays at the hover pose."""
        d = self._det
        if d is None:
            self._note("refine_cube: no detection yet; call look() first")
            return None
        if not self._fly(d.x, d.y, float(hover_z), d.yaw_deg, 1.0):
            self._note("refine_cube: the hover move was refused")
            return None
        self._hold(HOVER_SETTLE_S)
        fine = getattr(self.backend, "refine_cube", None)
        new = fine(float(hover_z)) if callable(fine) else self.backend.detect_cube()
        if new is None:
            self._note("refine_cube: cube not visible from the hover pose")
            return None
        self._det = new
        self._note(f"refine_cube: cube at {_fmt((new.x, new.y))} yaw {new.yaw_deg:.1f}")
        return float(new.x), float(new.y), float(new.yaw_deg)

    def bowl_pose(self) -> tuple[float, float]:
        """(x, y) of the bowl centre. Fixed by configuration."""
        return float(self._bowl_xy[0]), float(self._bowl_xy[1])

    def tcp(self) -> tuple[float, float, float, float]:
        """Current gripper tip pose (x, y, z, yaw_deg)."""
        x, y, z, yaw = self.kin.fk(self._observed())
        return float(x), float(y), float(z), float(yaw)

    def gripper(self) -> float:
        """Current gripper opening, 0 closed to 100 open."""
        return float(self._observed()[5])

    # ---- motion: timed waypoints with minimum-jerk timing ----------------------------------
    def plan(self, waypoints: list[WaypointT]) -> PlanResult:
        """Validate a path WITHOUT moving. Each waypoint is (x, y, z, yaw_deg, t_arrive_s, grip);
        t_arrive_s is cumulative from now; grip 0=open, 1=closed. Check `.ok`. If refused, read
        `.reason` ('unreachable' | 'too_fast' | 'joint_limit' | 'workspace'), `.step` (waypoint
        index) and `.joint`, then repair: move the target, give it more time, or change the yaw.
        (x, y, z) is the gripper tip: z is its height above the table (z = 0) and the gripper
        points down. yaw_deg turns the jaws (0 = they close along y; a cube looks the same every
        90 degrees, so yaw is taken modulo 90 and the equivalent angle that needs the least wrist
        roll is used); grasp a cube at its detected yaw."""
        return self._plan_one(waypoints)

    def execute(self, plan: PlanResult) -> bool:
        """Run a plan returned by plan(). True if it finished without a safety stop."""
        traj = self._plans.get(getattr(plan, "id", -1))
        if not getattr(plan, "ok", False) or traj is None:
            self._note("execute: not a valid plan (check plan.ok first)")
            return False
        cur = self._observed()
        drift = max(abs(cur[j] - float(traj.start_deg[j])) for j in range(5))
        if drift > 4.0:
            self._note(f"execute: the arm moved {drift:.1f} deg since plan(); call plan() again")
            return False
        self._n_exec += 1
        poll = self._clamp_reported()
        try:
            for k, row in enumerate(traj.q_deg):
                self._send(row.tolist())
                if poll and self.backend.status().get("clamped"):
                    self._note(f"execute: the safety layer clamped a step at tick {k}; stopping")
                    return False
        except SafetyStop as exc:
            self._note(f"execute: safety stop ({exc})")
            return False
        self._floor_s += float(getattr(traj, "floor_s", 0.0))
        return True

    # ---- assistive shortcuts -----------------------------------------------------------------
    def move_to(
        self, x: float, y: float, z: float, yaw_deg: float = 0.0, duration: float = 1.0
    ) -> bool:
        """plan() + execute() of one waypoint, keeping the gripper as it is. False if refused."""
        res = self._plan_one([(x, y, z, yaw_deg, duration, 0)], open_pct=self._cmd_or_observed()[5])
        return self.execute(res) if res.ok else False

    def open_gripper(self, width: float = 100.0, duration: float = 0.3) -> None:
        """Open the gripper to `width` (0-100)."""
        width = max(0.0, min(100.0, float(width)))
        self._open_pct = width
        self._move_gripper(width, duration)
        self._hold(0.1)
        self._settle_jaws()

    def close_gripper(self, force_pct: float = 60.0, duration: float = 0.4) -> float:
        """Close until contact or the force limit. Returns the final opening: a small value means
        the gripper closed on nothing."""
        set_force = getattr(self.backend, "set_grip_force", None)
        if callable(set_force):
            set_force(float(force_pct))
        self._move_gripper(0.0, duration)
        self._hold(0.15)
        self._settle_jaws()
        opening = self._observed()[5]
        if self._grasp_opening is None:
            self._grasp_opening = opening
        self._note(f"close_gripper: opening {opening:.1f}")
        return float(opening)

    def is_holding(self) -> bool:
        """True if the gripper is closed on an object (opening above a minimum, arm not stalled)."""
        return bool(self.backend.is_holding())

    def go_home(self, duration: float = 1.0) -> None:
        """Move to the taught HOME pose with the gripper open. Stretched beyond `duration` when
        the speed limit needs it."""
        pose = self._pose("home")
        pose[5] = 100.0  # "with the gripper open"
        self._move_joints(pose, duration, settle_s=0.1)

    # ---- checks, recovery, logging -----------------------------------------------------------
    def cube_in_bowl(self) -> bool:
        """True if the cube is inside the bowl. Moves to the bowl check pose if needed (about 1 s);
        if the arm was at home it goes back there afterwards, otherwise it stays at the check pose."""
        pose = self._pose("check")
        home = self._pose("home")
        start = self._observed()
        was_home = max(abs(home[j] - start[j]) for j in range(5)) <= 6.0
        if max(abs(pose[j] - start[j]) for j in range(5)) > 3.0:
            self._move_joints(pose, 1.0, settle_s=0.3)
        else:
            self._hold(0.3)
        result = bool(self.backend.cube_in_bowl())
        self._note(f"cube_in_bowl: {result}")
        if was_home:
            self._move_joints(start, 1.0, settle_s=0.1)
        return result

    def status(self) -> dict[str, Any]:
        """{"ok": bool, "errors": [...]}. Call after a motion if something looks wrong."""
        st = dict(self.backend.status() or {})
        errors = [str(e) for e in st.get("errors", [])]
        if self._stopped:
            errors.append("safety stop")
        out: dict[str, Any] = {"ok": bool(st.get("ok", True)) and not errors, "errors": errors}
        if "track_err_deg" in st:
            out["track_err_deg"] = round(float(st["track_err_deg"]), 2)
        return out

    def recover(self) -> bool:
        """Hold, clear servo errors and re-home. Use once, then continue or fail."""
        self._recoveries += 1
        self._note("recover: hold, clear errors, re-home")
        if self._stopped:
            return False
        clear = getattr(self.backend, "clear_errors", None)
        if callable(clear):
            clear()
        self._hold(0.2)
        self.go_home(2.0)
        return bool(self.status()["ok"])

    def log(self, msg: str) -> None:
        """Record a message in the run log."""
        self._note(str(msg))

    def mark(self, segment: str) -> None:
        """Mark the start of a segment: detect, approach, grasp, lift, transport, release, home."""
        if self._t0 is None:
            self._t0 = self._now()
        self._marks[str(segment)] = round(self._elapsed(), 3)

    # ---- not part of the policy API (SKILL_NAMES) --------------------------------------------
    def telemetry(self) -> dict[str, Any]:
        """What the host and the runners read after an episode: marks {segment: seconds since the
        first motion}, log lines, refusals ["too_fast@3"], motion_s (time inside motion calls),
        wall_s (robot seconds from the first motion to the last), floor_s (physical minimum of the
        motions made, at vmax), recoveries, grasp_opening, safety_stop and timed_out flags."""
        return {
            "marks": dict(self._marks),
            "log": list(self._log_lines),
            "refusals": list(self._refusals),
            "motion_s": round(self._motion_s, 3),
            "wall_s": round(self._elapsed(), 3),
            "floor_s": round(self._floor_s, 3),
            "recoveries": self._recoveries,
            "grasp_opening": self._grasp_opening,
            "safety_stop": self._stopped,
            "timed_out": self._timed_out,
            "plans": self._n_plans,
        }


def skills_docs() -> str:
    """Render the public API as text for prompts: one signature line plus the docstring each."""
    lines: list[str] = []
    for name in SKILL_NAMES:
        fn = getattr(Skills, name)
        sig = str(inspect.signature(fn)).replace("(self, ", "(").replace("(self)", "()")
        doc = inspect.getdoc(fn) or ""
        lines.append(f"s.{name}{sig}\n    " + doc.replace("\n", "\n    "))
    return "\n".join(lines)
