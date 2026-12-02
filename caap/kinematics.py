"""SO-101 kinematics: forward kinematics of the gripper tip (TCP), damped-least-squares inverse
kinematics with a fixed top-down pitch, quintic minimum-jerk timing and plan validation.

Units: metres, degrees, seconds (gripper 0 closed .. 100 open). MuJoCo radians appear only inside
this module and backend_sim.py. The arm model is the vendored Menagerie `so101.xml`.

Conventions
    base frame   x forward, y left, z up; the origin is the model's `base` body, table top is z = 0.
    TCP          the `gripperframe` site, moved onto the centre of the jaw pocket for a 3 cm object
                 (POCKET_OFFSET_SITE_M) plus `tcp.offset_m` from config/so101.yaml (site frame).
    yaw_deg      angle of the jaw CLOSING axis in the horizontal plane. 0 means the jaws close along
                 the base y axis; positive is counter-clockwise seen from above. A cube with yaw psi
                 (faces turned psi degrees about z) is grasped at yaw_deg = psi (mod 90).
    pitch        the 5-DoF arm cannot set the full orientation. The approach axis (wrist to
                 fingertips) is held vertical (top-down) and only the yaw is free, via wrist_roll.

Plan validation refuses with exactly these reasons: unreachable (IK error above 5 mm),
too_fast (a joint above vmax * speed_scale; the step and the joint are reported), joint_limit,
workspace (z below the minimum or outside the configured box)."""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Mapping, Sequence

import mujoco
import numpy as np

from caap.paths import assets_dir
from caap.skills import WaypointT, load_config
from caap.types import JOINTS, PlanResult

ARM_JOINTS: tuple[str, ...] = JOINTS[:5]
SO101_XML: Path = assets_dir() / "so101" / "so101.xml"

# The Menagerie `gripperframe` site sits on the moving-jaw side of the pocket, 12 mm off the roll
# axis. The centre of the pocket for a 3 cm cube is 5 mm back along the closing axis and 4.5 mm up
# the approach axis (site frame: x approach, y left, z closing). Folding it into the TCP means
# "TCP at the cube centre" is a good grasp, in sim and on the real arm alike.
POCKET_OFFSET_SITE_M: tuple[float, float, float] = (-0.0045, 0.0, -0.005)

TOP_DOWN_TILT_DEG = 20.0  # fixed approach pitch: fingertips lead the wrist by 20 deg off vertical
IK_TOL_M = 0.005  # refusal threshold: "unreachable" when the best IK solution misses by more
GRIPPER_VMAX_PCT_S = 450.0  # gripper travel limit (percent of full stroke per second)
_ANGLE_SCALE_M = 0.1  # metres per radian when mixing position and angle errors in the IK


# --------------------------------------------------------------------------------------- helpers
def sigma(u: float) -> float:
    """Quintic minimum-jerk time scaling: 10u^3 - 15u^4 + 6u^5."""
    return u * u * u * (10.0 + u * (-15.0 + 6.0 * u))


def sigma_dot(u: float) -> float:
    """d sigma / du (peak 1.875 at u = 0.5)."""
    return 30.0 * u * u * (1.0 - u) * (1.0 - u)


def _wrap_pi(a: float) -> float:
    return (a + math.pi) % (2.0 * math.pi) - math.pi


def wrap_deg(a: float) -> float:
    """Wrap an angle to (-180, 180]."""
    r = (a + 180.0) % 360.0 - 180.0
    return 180.0 if r == -180.0 else r


JointsLike = Mapping[str, float] | Sequence[float] | np.ndarray


def as_array(joints: JointsLike) -> np.ndarray:
    """Joints as a float array (6,) in JOINTS order. 5 numbers get a closed gripper (0)."""
    if isinstance(joints, Mapping):
        return np.array([float(joints.get(j, 0.0)) for j in JOINTS], dtype=float)
    arr = np.asarray(joints, dtype=float).reshape(-1)
    if arr.size == 5:
        arr = np.append(arr, 0.0)
    if arr.size != 6:
        raise ValueError(f"expected 5 or 6 joint values, got {arr.size}")
    return arr.copy()


def as_arm(arr: Sequence[float]) -> dict[str, float]:
    """(6,) array -> {joint: value} (python floats)."""
    return {j: float(v) for j, v in zip(JOINTS, arr)}


@dataclass(frozen=True)
class JointMap:
    """sim_value = sign * real_value + offset (degrees) for the five arm joints; the gripper maps
    0..100 linearly onto the sim joint range. Defaults to the identity of config/so101.yaml."""

    sign: tuple[float, ...] = (1.0, 1.0, 1.0, 1.0, 1.0)
    offset_deg: tuple[float, ...] = (0.0, 0.0, 0.0, 0.0, 0.0)
    grip_lo_rad: float = -0.174533
    grip_hi_rad: float = 1.745329

    @classmethod
    def from_config(cls, cfg: Mapping[str, Any] | None) -> "JointMap":
        table = (cfg or {}).get("sim_real_map") or {}
        sign, off = [], []
        for name in ARM_JOINTS:
            row = table.get(name) or {}
            sign.append(float(row.get("sign", 1.0)))
            off.append(float(row.get("offset", 0.0)))
        return cls(sign=tuple(sign), offset_deg=tuple(off))

    def to_sim(self, real: np.ndarray) -> np.ndarray:
        q = np.empty(6)
        q[:5] = np.radians(np.asarray(self.sign) * real[:5] + np.asarray(self.offset_deg))
        q[5] = self.grip_lo_rad + (real[5] / 100.0) * (self.grip_hi_rad - self.grip_lo_rad)
        return q

    def to_real(self, q: np.ndarray) -> np.ndarray:
        real = np.empty(6)
        real[:5] = np.asarray(self.sign) * (np.degrees(q[:5]) - np.asarray(self.offset_deg))
        real[5] = (q[5] - self.grip_lo_rad) / (self.grip_hi_rad - self.grip_lo_rad) * 100.0
        return real


@dataclass
class Trajectory:
    """Per-tick joint targets of a validated plan (real degrees, gripper 0-100)."""

    q_deg: np.ndarray  # (N, 6)
    dt: float
    start_deg: np.ndarray  # (6,) joints when the plan was made
    seg: np.ndarray  # (N,) index of the waypoint each tick belongs to
    duration_s: float = 0.0
    floor_s: float = 0.0  # physical minimum at vmax (speed_scale 1), motion only
    info: dict[str, Any] = field(default_factory=dict)


_MODEL: mujoco.MjModel | None = None


def _arm_model() -> mujoco.MjModel:
    global _MODEL
    if _MODEL is None:
        _MODEL = mujoco.MjModel.from_xml_path(str(SO101_XML))
    return _MODEL


# ------------------------------------------------------------------------------------ kinematics
class Kinematics:
    """FK, IK and plan validation for one arm. Cheap to call, not thread-safe (own MjData)."""

    def __init__(
        self,
        joint_map: JointMap | None = None,
        tcp_offset_m: Sequence[float] = (0.0, 0.0, 0.0),
        model: mujoco.MjModel | None = None,
    ) -> None:
        self.model = model if model is not None else _arm_model()
        self.data = mujoco.MjData(self.model)
        m = self.model
        self.map = joint_map or JointMap()
        jid = [mujoco.mj_name2id(m, mujoco.mjtObj.mjOBJ_JOINT, n) for n in JOINTS]
        self._qadr = [int(m.jnt_qposadr[j]) for j in jid]
        self.range_rad = np.array([m.jnt_range[j] for j in jid], dtype=float)  # (6, 2)
        site = mujoco.mj_name2id(m, mujoco.mjtObj.mjOBJ_SITE, "gripperframe")
        self.site_id = site
        self.body_id = int(m.site_bodyid[site])
        self.cam_id = mujoco.mj_name2id(m, mujoco.mjtObj.mjOBJ_CAMERA, "wrist_cam")
        r_site = np.zeros(9)
        mujoco.mju_quat2Mat(r_site, m.site_quat[site])
        offset = np.asarray(POCKET_OFFSET_SITE_M) + np.asarray(tcp_offset_m, dtype=float)
        self._p_local = m.site_pos[site] + r_site.reshape(3, 3) @ offset
        self._jacp = np.zeros((3, m.nv))
        self._jacr = np.zeros((3, m.nv))
        self._lam2 = 2.5e-4  # DLS damping (squared), in the mixed metre/rad task space
        self._eye5 = np.eye(5)
        self.grip_range_rad = (float(self.range_rad[5, 0]), float(self.range_rad[5, 1]))
        if (self.map.grip_lo_rad, self.map.grip_hi_rad) != self.grip_range_rad:
            self.map = JointMap(
                self.map.sign, self.map.offset_deg, self.grip_range_rad[0], self.grip_range_rad[1]
            )

    @property
    def tcp_local_m(self) -> np.ndarray:
        """The TCP in the gripper body frame (metres): where backend_sim anchors the grasp."""
        return self._p_local.copy()

    # -- forward kinematics --------------------------------------------------------------------
    def _forward(
        self, q5: np.ndarray, jac: bool = False, copy: bool = True
    ) -> tuple[np.ndarray, np.ndarray]:
        d, m = self.data, self.model
        d.qpos[self._qadr[0] : self._qadr[0] + 5] = q5
        mujoco.mj_kinematics(m, d)
        rot = d.xmat[self.body_id].reshape(3, 3)
        p = d.xpos[self.body_id] + rot @ self._p_local
        if jac:
            mujoco.mj_comPos(m, d)
            mujoco.mj_jac(m, d, self._jacp, self._jacr, p, self.body_id)
        return (p.copy(), rot.copy()) if copy else (p, rot)

    @staticmethod
    def _yaw_tilt(rot: np.ndarray, heading: float) -> tuple[float, float]:
        """(yaw, tilt) in radians. tilt is the approach axis' angle from straight down, positive
        when the fingertips lead the wrist along the arm heading."""
        approach = -rot[:, 2]
        closing = rot[:, 0]
        yaw = math.atan2(-closing[0], closing[1])
        a_h = approach[0] * math.cos(heading) + approach[1] * math.sin(heading)
        tilt = math.atan2(a_h, -approach[2])
        return yaw, tilt

    def tcp_pose(self, joints: JointsLike) -> tuple[np.ndarray, np.ndarray]:
        """(position (3,), rotation (3, 3)) of the TCP in the base frame."""
        q = self.map.to_sim(as_array(joints))
        return self._forward(q[:5])

    def fk(self, joints: JointsLike) -> tuple[float, float, float, float]:
        """(x, y, z, yaw_deg) of the TCP from joint degrees (gripper ignored)."""
        q = self.map.to_sim(as_array(joints))
        p, rot = self._forward(q[:5])
        yaw, _ = self._yaw_tilt(rot, -q[0])
        return float(p[0]), float(p[1]), float(p[2]), math.degrees(yaw)

    def tilt_deg(self, joints: JointsLike) -> float:
        """Angle of the approach axis from straight down (0 = top-down)."""
        q = self.map.to_sim(as_array(joints))
        _, rot = self._forward(q[:5])
        return math.degrees(self._yaw_tilt(rot, -q[0])[1])

    def camera_pose(self, joints: JointsLike) -> tuple[np.ndarray, np.ndarray]:
        """(position, rotation) of the wrist camera in the base frame (MuJoCo camera axes: x right,
        y up, the camera looks along -z)."""
        q = self.map.to_sim(as_array(joints))
        self._forward(q[:5])
        mujoco.mj_camlight(self.model, self.data)
        return (
            self.data.cam_xpos[self.cam_id].copy(),
            self.data.cam_xmat[self.cam_id].reshape(3, 3).copy(),
        )

    # -- inverse kinematics --------------------------------------------------------------------
    def _solve(
        self,
        target: np.ndarray,
        yaw: float,
        tilt: float,
        q0: np.ndarray,
        *,
        max_iter: int = 30,
        tol_pos: float = 5e-5,
        tol_ang: float = 5e-4,
    ) -> tuple[np.ndarray, float]:
        """DLS on [x, y, z, tilt, yaw] seeded with q0 (sim radians, 5). Returns (q, position error)."""
        q = q0.astype(float).copy()
        lo = self.range_rad[:5, 0] - 0.35
        hi = self.range_rad[:5, 1] + 0.35
        lam2 = self._lam2
        eye = self._eye5
        scale = _ANGLE_SCALE_M
        err_pos = float("inf")
        converged = False
        for _ in range(max_iter):
            p, rot = self._forward(q, jac=True, copy=False)
            heading = -float(q[0])
            ch, sh = math.cos(heading), math.sin(heading)
            ax, ay, az = -rot[0, 2], -rot[1, 2], -rot[2, 2]  # approach axis (wrist to tips)
            cx, cy, cz = rot[0, 0], rot[1, 0], rot[2, 0]  # jaw closing axis
            a_h = ax * ch + ay * sh
            cur_tilt = math.atan2(a_h, -az)
            cur_yaw = math.atan2(-cx, cy)
            ex, ey, ez = target[0] - p[0], target[1] - p[1], target[2] - p[2]
            e_tilt = _wrap_pi(tilt - cur_tilt)
            e_yaw = _wrap_pi(yaw - cur_yaw)
            err_pos = math.sqrt(ex * ex + ey * ey + ez * ez)
            if err_pos < tol_pos and abs(e_tilt) < tol_ang and abs(e_yaw) < tol_ang:
                converged = True
                break
            r0, r1, r2 = self._jacr[0, :5], self._jacr[1, :5], self._jacr[2, :5]
            da_x, da_y, da_z = r1 * az - r2 * ay, r2 * ax - r0 * az, r0 * ay - r1 * ax
            dc_x, dc_y = r1 * cz - r2 * cy, r2 * cx - r0 * cz
            rr = max(a_h * a_h + az * az, 1e-9)
            d_tilt = (-az * (da_x * ch + da_y * sh) + a_h * da_z) / rr
            d_yaw = (-cy * dc_x + cx * dc_y) / max(cx * cx + cy * cy, 1e-9)
            jac = np.empty((5, 5))
            jac[:3] = self._jacp[:, :5]
            jac[3] = scale * d_tilt
            jac[4] = scale * d_yaw
            err = np.array([ex, ey, ez, scale * e_tilt, scale * e_yaw])
            dq = jac.T @ np.linalg.solve(jac @ jac.T + lam2 * eye, err)
            biggest = float(np.abs(dq).max())
            if biggest > 0.35:
                dq *= 0.35 / biggest
            elif biggest < 1e-7:
                break  # stalled (target out of reach): stop early
            q = np.clip(q + dq, lo, hi)
        if not converged:
            p, _ = self._forward(q, copy=False)
            err_pos = float(np.linalg.norm(target - p))
        return q, err_pos

    def ik(
        self,
        x: float,
        y: float,
        z: float,
        yaw_deg: float,
        seed_joints: JointsLike,
        *,
        tilt_deg: float | None = None,
    ) -> tuple[np.ndarray, float]:
        """Joint degrees (6, gripper copied from the seed) that put the TCP at (x, y, z) with the
        jaws at yaw_deg and the approach axis tilt_deg (default TOP_DOWN_TILT_DEG) from straight
        down. Returns (joints, error_m)."""
        tilt_deg = TOP_DOWN_TILT_DEG if tilt_deg is None else tilt_deg
        seed = as_array(seed_joints)
        target = np.array([x, y, z])
        best_q, best_err = None, float("inf")
        for q0 in self._seeds(seed, x, y, yaw_deg):
            q, err = self._solve(target, math.radians(yaw_deg), math.radians(tilt_deg), q0)
            if err < best_err:
                best_q, best_err = q, err
            if err < 1e-3:
                break
        out = seed.copy()
        out[:5] = self.map.to_real(np.append(best_q, self.map.grip_lo_rad))[:5]
        return out, best_err

    def _seeds(self, seed: np.ndarray, x: float, y: float, yaw_deg: float):
        """The caller's seed first, then canonical arm shapes aimed at the target (for ik() calls
        from a far-away start; plan_waypoints seeds every tick with the previous solution)."""
        yield self.map.to_sim(seed)[:5]
        pan = -math.degrees(math.atan2(y, x - 0.0388))
        roll = yaw_deg + 93.2 + pan
        for lift, elbow, flex in ((-15.0, 30.0, 75.0), (-45.0, 55.0, 80.0), (10.0, 0.0, 80.0)):
            real = np.array([pan, lift, elbow, flex, roll, 0.0])
            yield self.map.to_sim(real)[:5]

    # -- plan validation -----------------------------------------------------------------------
    def plan_waypoints(
        self,
        waypoints: Sequence[WaypointT | Sequence[float]],
        start_joints: JointsLike,
        limits: Mapping[str, Sequence[float]],
        vmax_deg_s: float,
        speed_scale: float,
        dt: float,
        *,
        workspace: Mapping[str, Sequence[float]] | None = None,
        open_pct: float = 100.0,
        closed_pct: float = 0.0,
        tilt_deg: float | None = None,
        yaw_period_deg: float | None = None,
    ) -> tuple[PlanResult, Trajectory | None]:
        """Validate timed waypoints (x, y, z, yaw_deg, t_arrive_s, grip) WITHOUT moving anything.

        Builds the trajectory the way the spec says: linear xyz and yaw interpolation with the
        quintic time scaling sigma(u), one IK solve per tick seeded with the previous tick. The
        gripper (0-100) follows the same scaling towards open_pct (grip 0) or closed_pct (grip 1).
        yaw_period_deg: when set (90 for a cube), a waypoint's yaw may be shifted by multiples of
        the period and the representative with the least wrist_roll travel inside the joint limits
        is used. Returns (PlanResult, Trajectory) with Trajectory None when the plan is refused."""
        wps = _clean_waypoints(waypoints)
        start = as_array(start_joints)
        tilt_deg = TOP_DOWN_TILT_DEG if tilt_deg is None else tilt_deg
        v_lim = float(vmax_deg_s) * float(speed_scale)
        ws = workspace or {}
        zmin = float(ws["z"][0]) if "z" in ws else 0.01
        limit_lo = np.array([float(limits[j][0]) for j in JOINTS])
        limit_hi = np.array([float(limits[j][1]) for j in JOINTS])

        q_sim = self.map.to_sim(start)
        p_prev, rot0 = self._forward(q_sim[:5])
        yaw0, tilt0 = self._yaw_tilt(rot0, -q_sim[0])
        yaw_prev = math.degrees(yaw0)
        tilt_prev = tilt0
        grip_prev = float(start[5])
        q_prev = q_sim[:5].copy()
        real_prev = start.copy()
        t_prev = 0.0

        rows: list[np.ndarray] = []
        seg_idx: list[int] = []
        fastest: list[tuple[int, str, float, float]] = []  # (step, joint, needed deg/s, limit)
        seg_need: dict[int, float] = {}  # step -> the duration (s) the segment needs at least
        floor_s = 0.0

        for i, (x, y, z, yaw_deg, t_arr, grip) in enumerate(wps):
            target = np.array([x, y, z], dtype=float)
            box = _outside_box(target, ws, zmin)
            if box:
                return _refuse("workspace", i, None, box), None
            n_ticks = int(round((t_arr - t_prev) / dt))
            if t_arr - t_prev <= 1e-9 or n_ticks < 1:
                return (
                    _refuse(
                        "too_fast",
                        i,
                        None,
                        f"t_arrive_s must grow by at least one tick ({dt:.2f} s) per waypoint; "
                        f"step {i} has t_arrive_s={t_arr:.3f} after {t_prev:.3f}",
                    ),
                    None,
                )
            # take the short way round for the first yaw
            yaw_goal = float(yaw_deg)
            if yaw_period_deg:
                yaw_goal = self._pick_yaw(
                    target,
                    yaw_goal,
                    yaw_prev,
                    real_prev,
                    tilt_deg,
                    limit_lo,
                    limit_hi,
                    yaw_period_deg,
                )
            elif i == 0:
                yaw_goal = yaw_prev + wrap_deg(yaw_goal - yaw_prev)
            grip_goal = float(closed_pct if grip else open_pct)
            tilt_goal = math.radians(tilt_deg)
            seg_dur = n_ticks * dt
            seg_peak = {j: 0.0 for j in JOINTS}
            for k in range(1, n_ticks + 1):
                u = k / n_ticks
                s = sigma(u)
                p = p_prev + s * (target - p_prev)
                yaw_k = yaw_prev + s * (yaw_goal - yaw_prev)
                tilt_k = tilt_prev + s * (tilt_goal - tilt_prev) if i == 0 else tilt_goal
                q_new, err = self._solve(p, math.radians(yaw_k), tilt_k, q_prev)
                if err > IK_TOL_M:
                    return (
                        _refuse(
                            "unreachable",
                            i,
                            None,
                            f"IK misses by {err * 1000:.0f} mm near t={t_prev + k * dt:.2f} s "
                            f"(tip target x={p[0]:.3f} y={p[1]:.3f} z={p[2]:.3f}, yaw {yaw_k:.0f}, "
                            f"gripper pitch fixed at {tilt_deg:.0f} deg off vertical); move the "
                            "target closer to the base or change the yaw",
                        ),
                        None,
                    )
                real_k = self.map.to_real(np.append(q_new, self.map.grip_lo_rad))
                real_k[5] = grip_prev + s * (grip_goal - grip_prev)
                over = np.where(
                    (real_k[:5] < limit_lo[:5] - 1e-6) | (real_k[:5] > limit_hi[:5] + 1e-6)
                )[0]
                if over.size:
                    jn = JOINTS[int(over[0])]
                    return (
                        _refuse(
                            "joint_limit",
                            i,
                            jn,
                            f"{jn} would need {real_k[over[0]]:.1f} deg, allowed "
                            f"[{limit_lo[over[0]]:.0f}, {limit_hi[over[0]]:.0f}]; change the "
                            "target position or yaw",
                        ),
                        None,
                    )
                speed = np.abs(real_k - real_prev) / dt
                for jdx in range(5):
                    seg_peak[JOINTS[jdx]] = max(seg_peak[JOINTS[jdx]], float(speed[jdx]))
                seg_peak["gripper"] = max(seg_peak["gripper"], float(speed[5]))
                rows.append(real_k)
                seg_idx.append(i)
                real_prev = real_k
                q_prev = q_new
            # speed check for this segment (collect, keep scanning for the other segments)
            worst: tuple[float, str, float, float] | None = None  # (ratio, joint, peak, limit)
            full_ratio = 0.0  # the same path at vmax (speed scale 1) gives the physical floor
            for jn, peak in seg_peak.items():
                lim = GRIPPER_VMAX_PCT_S if jn == "gripper" else v_lim
                full = GRIPPER_VMAX_PCT_S if jn == "gripper" else float(vmax_deg_s)
                ratio = peak / lim if lim > 0 else float("inf")
                full_ratio = max(full_ratio, peak / full if full > 0 else 0.0)
                if ratio > 1.0005 and (worst is None or ratio > worst[0]):
                    worst = (ratio, jn, peak, lim)
            floor_s += max(seg_dur * full_ratio, dt)
            if worst is not None:
                fastest.append((i, worst[1], worst[2], worst[3]))
                seg_need[i] = seg_dur * worst[0]
            p_prev, yaw_prev, tilt_prev, grip_prev, t_prev = (
                target,
                yaw_goal,
                tilt_goal,
                grip_goal,
                t_arr,
            )

        if fastest:
            step, joint, need, lim = fastest[0]
            more = ", ".join(f"step {k} needs >= {v:.2f} s" for k, v in seg_need.items())
            if joint == "gripper":
                what = f"gripper would move at {need:.0f} %/s (limit {lim:.0f} %/s)"
            else:
                what = (
                    f"{joint} would move at {need:.0f} deg/s (limit {lim:.0f} = vmax "
                    f"{vmax_deg_s:.0f} x speed scale {speed_scale:.2f})"
                )
            return (
                _refuse("too_fast", step, joint, f"{what}; give the segment more time: {more}"),
                None,
            )
        q_deg = np.array(rows)
        duration = len(rows) * dt
        traj = Trajectory(
            q_deg=q_deg,
            dt=dt,
            start_deg=start.copy(),
            seg=np.array(seg_idx, dtype=int),
            duration_s=duration,
            floor_s=floor_s,
        )
        return PlanResult(ok=True, duration_s=duration), traj

    def _pick_yaw(
        self,
        target: np.ndarray,
        yaw: float,
        yaw_prev: float,
        real_prev: np.ndarray,
        tilt_deg: float,
        limit_lo: np.ndarray,
        limit_hi: np.ndarray,
        period: float,
    ) -> float:
        """The yaw (equivalent modulo `period`) whose IK solution turns the wrist roll the least
        from real_prev and stays inside the limits; the nearest yaw when none qualifies."""
        shifts = range(-int(360 // period) - 1, int(360 // period) + 2)
        cands = sorted(
            (yaw + k * period for k in shifts if abs(yaw + k * period - yaw_prev) <= 200.0),
            key=lambda c: abs(c - yaw_prev),
        )
        best, best_cost = None, float("inf")
        for cand in cands:
            q_end, err = self.ik(
                target[0], target[1], target[2], cand, real_prev, tilt_deg=tilt_deg
            )
            if err > IK_TOL_M:
                continue
            outside = np.any((q_end[:5] < limit_lo[:5] - 1e-6) | (q_end[:5] > limit_hi[:5] + 1e-6))
            cost = abs(q_end[4] - real_prev[4]) + (1000.0 if outside else 0.0)
            if cost < best_cost:
                best, best_cost = cand, cost
        return best if best is not None else (cands[0] if cands else yaw)

    def min_feasible_duration(
        self,
        waypoints: Sequence[WaypointT | Sequence[float]],
        start_joints: JointsLike,
        limits: Mapping[str, Sequence[float]],
        vmax_deg_s: float,
        speed_scale: float = 1.0,
        dt: float = 0.02,
        *,
        workspace: Mapping[str, Sequence[float]] | None = None,
        open_pct: float = 100.0,
        closed_pct: float = 0.0,
        tilt_deg: float | None = None,
        samples: int = 80,
    ) -> tuple[float, list[float]]:
        """The physical floor of a path: the shortest total time at which no joint exceeds
        vmax_deg_s * speed_scale, ignoring the t_arrive_s the waypoints carry (only their order and
        positions count). Returns (total_s, per_segment_s). Raises ValueError for a path that is
        refused for a reason other than speed. Used for the `floor_s` number in the report."""
        wps = _clean_waypoints(waypoints)
        v_lim = float(vmax_deg_s) * float(speed_scale)
        # a generous uniform timing makes every segment feasible, then each is shrunk analytically
        ref = [(w[0], w[1], w[2], w[3], 0.0, w[5]) for w in wps]
        acc = 0.0
        stretched = []
        for w in ref:
            acc += float(samples) * dt
            stretched.append((w[0], w[1], w[2], w[3], acc, w[5]))
        start = as_array(start_joints)
        res, traj = self.plan_waypoints(
            stretched,
            start,
            limits,
            1e6,
            1.0,
            dt,
            workspace=workspace,
            open_pct=open_pct,
            closed_pct=closed_pct,
            tilt_deg=tilt_deg,
        )
        if traj is None:
            raise ValueError(f"path is not feasible: {res}")
        per: list[float] = []
        prev_row = start
        for i in range(len(wps)):
            rows = traj.q_deg[traj.seg == i]
            n = len(rows)
            path = np.vstack([prev_row[None, :], rows])
            dq = np.abs(np.diff(path, axis=0))  # per tick, in the stretched timing
            du = 1.0 / n
            need = 0.0
            for jdx in range(6):
                lim = GRIPPER_VMAX_PCT_S if jdx == 5 else v_lim
                # velocity at timing T is |dq/du| / T; here |dq/du| = dq / du
                need = max(need, float(np.max(dq[:, jdx] / du)) / lim)
            per.append(max(need * 1.01, dt))
            prev_row = rows[-1]
        return float(sum(per)), per


# --------------------------------------------------------------------------------- plan plumbing
def _clean_waypoints(waypoints: Sequence[Sequence[float]]) -> list[tuple[float, ...]]:
    if len(waypoints) == 0:
        raise ValueError("plan() needs at least one waypoint (x, y, z, yaw_deg, t_arrive_s, grip)")
    out = []
    for i, w in enumerate(waypoints):
        try:
            vals = [float(v) for v in w]
        except (TypeError, ValueError) as exc:
            raise ValueError(f"waypoint {i} must be 6 numbers: {w!r}") from exc
        if len(vals) != 6 or any(not math.isfinite(v) for v in vals):
            raise ValueError(
                f"waypoint {i} must be 6 finite numbers (x, y, z, yaw_deg, t_arrive_s, grip): {w!r}"
            )
        out.append(tuple(vals))
    return out


def _outside_box(p: np.ndarray, ws: Mapping[str, Sequence[float]], zmin: float) -> str:
    x, y, z = float(p[0]), float(p[1]), float(p[2])
    msgs = []
    if z < zmin - 1e-9:
        msgs.append(f"z={z:.3f} is below the minimum {zmin:.3f} m (table contact)")
    for name, val in (("x", x), ("y", y), ("z", z)):
        if name in ws:
            lo, hi = float(ws[name][0]), float(ws[name][1])
            if val < lo - 1e-9 or val > hi + 1e-9:
                msgs.append(f"{name}={val:.3f} is outside the workspace [{lo:.2f}, {hi:.2f}] m")
    return "; ".join(dict.fromkeys(msgs))


def _refuse(reason: str, step: int, joint: str | None, detail: str) -> PlanResult:
    return PlanResult(ok=False, reason=reason, step=step, joint=joint, detail=detail)  # type: ignore[arg-type]


# --------------------------------------------------------------------------- module-level facade
_DEFAULT: Kinematics | None = None


def default() -> Kinematics:
    """The process-wide Kinematics, configured from config/so101.yaml (map and TCP offset)."""
    global _DEFAULT
    if _DEFAULT is None:
        cfg = load_config()
        _DEFAULT = Kinematics(
            JointMap.from_config(cfg), (cfg.get("tcp") or {}).get("offset_m") or (0.0, 0.0, 0.0)
        )
    return _DEFAULT


def fk(joints_deg: JointsLike) -> tuple[float, float, float, float]:
    """(x, y, z, yaw_deg) of the gripper tip from joint degrees (LeRobot order and units)."""
    return default().fk(joints_deg)


def ik(x: float, y: float, z: float, yaw_deg: float, seed_joints: JointsLike, **kw: Any):
    return default().ik(x, y, z, yaw_deg, seed_joints, **kw)


def plan_waypoints(
    waypoints: Sequence[WaypointT | Sequence[float]],
    start_joints: JointsLike,
    limits: Mapping[str, Sequence[float]],
    vmax_deg_s: float,
    speed_scale: float,
    dt: float,
    **kw: Any,
) -> tuple[PlanResult, Trajectory | None]:
    return default().plan_waypoints(
        waypoints, start_joints, limits, vmax_deg_s, speed_scale, dt, **kw
    )


def min_feasible_duration(
    waypoints: Sequence[WaypointT | Sequence[float]],
    start_joints: JointsLike,
    limits: Mapping[str, Sequence[float]],
    vmax_deg_s: float,
    speed_scale: float = 1.0,
    dt: float = 0.02,
    **kw: Any,
) -> tuple[float, list[float]]:
    return default().min_feasible_duration(
        waypoints, start_joints, limits, vmax_deg_s, speed_scale, dt, **kw
    )
