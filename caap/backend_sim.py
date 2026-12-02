"""MuJoCo simulation of the pick-and-place task: SO-101 arm, table, cube and bowl.

SimBackend implements caap.backend_base.RobotBackend, so caap.skills.Skills drives it exactly like
the real arm. The scene is built at run time with mujoco.MjSpec from the vendored Menagerie model
(assets/so101/so101.xml) and config/task_pick_place.yaml. Model units are radians; everything that
crosses the backend boundary is LeRobot-style degrees (gripper 0-100) via config sim_real_map.

Fidelity, in one paragraph (it is what the report must say about the sim):
  servo      Menagerie's position servos are far stiffer than the real arm, so set_joints() adds a
             first-order lag (sim.lag_tau_s) and a speed limit in front of them.
  grasp      geometric attach: closing the gripper with the cube inside the jaw pocket (8 mm, 25 deg)
             attaches it; opening releases it. There is no contact tuning. A released cube is a free
             body that lands in the bowl through ordinary contacts. The arm itself never collides
             with the table, the bowl or the cube (it is planned to stay clear).
  camera     detect_cube() projects the cube through the wrist camera at the LOOK pose, with pixel
             noise, look-pose jitter and a constant per-episode bias; it returns None elsewhere.
All noise is seeded from reset(seed), so an episode is reproducible."""

from __future__ import annotations

import math
from typing import Any, Callable, Mapping

import mujoco
import numpy as np

from caap.kinematics import SO101_XML, JointMap, Kinematics
from caap.skills import DEFAULT_POSES, load_config, load_poses
from caap.types import JOINTS, Arm, Detection, SceneInfo

IMG_W, IMG_H = 640, 480
_FOVY_DEG = 61.0
_GRIPPER_VMAX_PCT_S = 450.0

_TABLE_RGBA = (0.62, 0.55, 0.45, 1.0)
_BOWL_RGBA = (0.20, 0.45, 0.80, 1.0)
_CUBE_RGBA = (0.90, 0.15, 0.12, 1.0)
_COLLIDE = 2  # cube, table and bowl share this bit; the arm uses bit 1, so they never touch


def sim_poses(config: Mapping[str, Any] | None = None) -> dict[str, Any]:
    """The poses a sim run uses: none, so Skills and SimBackend fall back to the sim-tuned
    DEFAULT_POSES. The poses taught on the real arm (config/poses.yaml) belong to the real wrist
    camera mount and calibration; the sim's camera sits elsewhere, so they would make detect_cube()
    miss. Set sim.use_taught_poses: true in config/so101.yaml to use them anyway."""
    cfg = config if config is not None else load_config()
    if (cfg.get("sim") or {}).get("use_taught_poses"):
        return load_poses()
    return {}


def _look_at_quat(pos: np.ndarray, target: np.ndarray, up=(0.0, 0.0, 1.0)) -> np.ndarray:
    fwd = np.asarray(target, float) - np.asarray(pos, float)
    fwd /= np.linalg.norm(fwd)
    right = np.cross(fwd, np.asarray(up, float))
    right /= np.linalg.norm(right)
    cam_y = np.cross(-fwd, right)
    rot = np.column_stack([right, cam_y, -fwd])
    quat = np.zeros(4)
    mujoco.mju_mat2Quat(quat, rot.ravel())
    return quat


def _wrap90(angle_deg: float) -> float:
    """Wrap to [-45, 45): a cube looks the same every 90 degrees."""
    return (angle_deg + 45.0) % 90.0 - 45.0


class SimBackend:
    """Simulated SO-101 with a cube and a bowl. One instance serves many episodes: call reset(seed)."""

    name = "sim"
    dt = 0.02

    def __init__(
        self,
        config: Mapping[str, Any] | None = None,
        poses: Mapping[str, Any] | None = None,
        *,
        lag_tau_s: float | None = None,
    ) -> None:
        self.cfg: Mapping[str, Any] = config if config is not None else load_config()
        sim = self.cfg.get("sim") or {}
        det = sim.get("detect") or {}
        self._tau = float(lag_tau_s if lag_tau_s is not None else sim.get("lag_tau_s", 0.08))
        self._rate_deg_s = float(sim.get("rate_limit_deg_s", 240.0))
        self._physics_dt = float(sim.get("physics_dt_s", 0.002))
        self._substeps = max(1, int(round(self.dt / self._physics_dt)))
        self._attach_xy = float(sim.get("attach_xy_mm", 8.0)) / 1000.0
        self._attach_z = float(sim.get("attach_z_mm", 10.0)) / 1000.0
        self._attach_yaw = float(sim.get("attach_yaw_deg", 25.0))
        self._pix_noise = float(det.get("pixel_noise_px", 2.0))
        self._jitter_deg = float(det.get("look_jitter_deg", 1.0))
        self._bias_m = float(det.get("bias_mm", 5.0)) / 1000.0
        self._look_tol = float(det.get("look_tol_deg", 3.0))

        task = self.cfg
        self._cube_size = float((task.get("objects", {}).get("cube") or {}).get("size_m", 0.03))
        self._cube_mass = float((task.get("objects", {}).get("cube") or {}).get("mass_kg", 0.02))
        bowl = task.get("objects", {}).get("bowl") or {}
        self._bowl_inner = tuple(float(v) for v in bowl.get("inner_xy_m", (0.12, 0.12)))
        self._bowl_wall_h = float(bowl.get("wall_h_m", 0.04))
        scene = task.get("scene") or {}
        self.bowl_xy = tuple(float(v) for v in scene.get("bowl_xy", (0.22, -0.08)))
        self.spawn_region = tuple(
            float(v) for v in scene.get("spawn_region", (0.15, 0.25, 0.02, 0.10))
        )

        raw_poses = poses if poses is not None else sim_poses(self.cfg)
        self._poses_real: dict[str, np.ndarray] = {}
        for name in ("home", "look"):
            raw = (raw_poses or {}).get(name)
            vals = (
                DEFAULT_POSES[name]
                if raw is None
                else ([raw[j] for j in JOINTS] if isinstance(raw, Mapping) else list(raw))
            )
            arr = np.array([float(v) for v in vals] + ([100.0] if len(vals) == 5 else []))
            self._poses_real[name] = arr

        self.model = self._build_model()
        self.data = mujoco.MjData(self.model)
        self.kin = Kinematics(
            JointMap.from_config(self.cfg),
            (self.cfg.get("tcp") or {}).get("offset_m") or (0.0, 0.0, 0.0),
        )
        self.map = self.kin.map
        self._lookup_ids()
        self._range = self.model.jnt_range[:6].copy()
        self._alpha = 1.0 - math.exp(-self.dt / max(self._tau, 1e-6))
        self._max_step = np.full(6, math.radians(self._rate_deg_s) * self.dt)
        grip_rad_per_s = 1.6 * _GRIPPER_VMAX_PCT_S / 100.0 * (self._range[5, 1] - self._range[5, 0])
        self._max_step[5] = grip_rad_per_s * self.dt
        self._q_hold = self._compute_hold_angle()
        self._nominal_cam = self.kin.camera_pose(self._poses_real["look"])

        self._renderer: mujoco.Renderer | None = None
        self._render_broken = False
        self._seed: int | None = None
        self._rng = np.random.default_rng(0)
        self._bias = np.zeros(2)
        self._t = 0.0
        self._attached = False
        self._rel_pos = np.zeros(3)
        self._rel_rot = np.diag([1.0, -1.0, -1.0])
        self._cube_vel = np.zeros(3)
        self._q_lag = np.zeros(6)
        self._track_err_deg = 0.0
        self._n_attach = 0
        self._look_jitter = np.zeros(5)
        self._at_look = False
        self._last_det: Detection | None = None
        self.on_tick: Callable[[SimBackend], None] | None = None  # e.g. a video recorder
        self.reset(0)

    # -- scene construction ----------------------------------------------------------------
    def _build_model(self) -> mujoco.MjModel:
        spec = mujoco.MjSpec.from_file(str(SO101_XML))
        spec.option.timestep = self._physics_dt
        try:
            spec.visual.headlight.ambient = [0.5, 0.5, 0.5]
            spec.visual.headlight.diffuse = [0.7, 0.7, 0.7]
        except Exception:  # cosmetic only
            pass
        world = spec.worldbody
        box = mujoco.mjtGeom.mjGEOM_BOX

        world.add_geom(
            name="table", type=box, size=[0.50, 0.50, 0.02], pos=[0.22, 0.0, -0.02],
            rgba=list(_TABLE_RGBA), friction=[1.0, 0.005, 0.0001],
            contype=_COLLIDE, conaffinity=_COLLIDE,
        )  # fmt: skip
        world.add_light(
            pos=[0.3, -0.3, 1.2], dir=[0.0, 0.2, -1.0], diffuse=[0.6, 0.6, 0.6], castshadow=False
        )

        bx, by = self.bowl_xy
        hx, hy = self._bowl_inner[0] / 2.0, self._bowl_inner[1] / 2.0
        t, floor_t, wall_h = 0.008, 0.006, self._bowl_wall_h
        bowl_parts = {
            "bowl_floor": ([bx, by, floor_t / 2], [hx + t, hy + t, floor_t / 2]),
            "bowl_wall_px": ([bx + hx + t / 2, by, wall_h / 2], [t / 2, hy + t, wall_h / 2]),
            "bowl_wall_nx": ([bx - hx - t / 2, by, wall_h / 2], [t / 2, hy + t, wall_h / 2]),
            "bowl_wall_py": ([bx, by + hy + t / 2, wall_h / 2], [hx, t / 2, wall_h / 2]),
            "bowl_wall_ny": ([bx, by - hy - t / 2, wall_h / 2], [hx, t / 2, wall_h / 2]),
        }
        for name, (pos, size) in bowl_parts.items():
            world.add_geom(
                name=name, type=box, pos=pos, size=size, rgba=list(_BOWL_RGBA),
                friction=[0.8, 0.005, 0.0001], contype=_COLLIDE, conaffinity=_COLLIDE,
            )  # fmt: skip

        half = self._cube_size / 2.0
        x0, y0 = (
            (self.spawn_region[0] + self.spawn_region[1]) / 2,
            (self.spawn_region[2] + self.spawn_region[3]) / 2,
        )
        cube = world.add_body(name="cube", pos=[x0, y0, half])
        cube.add_freejoint()
        cube.add_geom(
            name="cube_geom", type=box, size=[half, half, half], mass=self._cube_mass,
            friction=[1.0, 0.005, 0.0001], rgba=list(_CUBE_RGBA),
            contype=_COLLIDE, conaffinity=_COLLIDE,
        )  # fmt: skip

        # an oblique camera for failure keyframes and videos (the wrist camera is the real sensor)
        world.add_camera(
            name="overview", pos=[0.62, -0.55, 0.50], fovy=45.0,
            quat=list(_look_at_quat(np.array([0.62, -0.55, 0.50]), np.array([0.18, 0.0, 0.05]))),
        )  # fmt: skip

        home_sim = JointMap.from_config(self.cfg)
        # the grip range comes from the model; JointMap defaults match the Menagerie values
        home_q = home_sim.to_sim(self._poses_real["home"])
        qpos = list(home_q) + [x0, y0, half, 1.0, 0.0, 0.0, 0.0]
        spec.add_key(name="home", qpos=qpos, ctrl=list(home_q))
        return spec.compile()

    def _lookup_ids(self) -> None:
        m = self.model
        gid = lambda n: mujoco.mj_name2id(m, mujoco.mjtObj.mjOBJ_GEOM, n)  # noqa: E731
        bid = lambda n: mujoco.mj_name2id(m, mujoco.mjtObj.mjOBJ_BODY, n)  # noqa: E731
        self._cube_body = bid("cube")
        self._cube_geom = gid("cube_geom")
        self._grip_body = bid("gripper")
        self._g_fixed = gid("fixed_jaw_box4")
        self._g_moving = gid("moving_jaw_box2")
        self._cube_qadr = int(m.jnt_qposadr[m.body_jntadr[self._cube_body]])
        self._cube_dadr = int(m.jnt_dofadr[m.body_jntadr[self._cube_body]])
        self._key_home = mujoco.mj_name2id(m, mujoco.mjtObj.mjOBJ_KEY, "home")
        self._cam_wrist = mujoco.mj_name2id(m, mujoco.mjtObj.mjOBJ_CAMERA, "wrist_cam")

    def _compute_hold_angle(self) -> float:
        """Gripper joint angle (rad) at which the jaw faces are one cube width apart."""
        m = self.model
        d = mujoco.MjData(m)

        def gap(q: float) -> float:
            d.qpos[:6] = 0.0
            d.qpos[5] = q
            mujoco.mj_kinematics(m, d)
            rot = d.xmat[self._grip_body].reshape(3, 3)
            org = d.xpos[self._grip_body]
            fixed = rot.T @ (d.geom_xpos[self._g_fixed] - org)
            moving = rot.T @ (d.geom_xpos[self._g_moving] - org)
            return float(moving[0] - fixed[0]) - 0.002  # minus the two plate half-thicknesses

        lo, hi = float(self._range[5, 0]), 1.0
        target = self._cube_size + 0.0005
        for _ in range(50):
            mid = 0.5 * (lo + hi)
            if gap(mid) < target:
                lo = mid
            else:
                hi = mid
        return 0.5 * (lo + hi)

    # -- RobotBackend ----------------------------------------------------------------------
    def reset(self, seed: int | None = None) -> SceneInfo:
        self._seed = seed
        rng = np.random.default_rng(seed)
        xmin, xmax, ymin, ymax = self.spawn_region
        x, y = float(rng.uniform(xmin, xmax)), float(rng.uniform(ymin, ymax))
        yaw = float(rng.uniform(0.0, 2.0 * math.pi))
        self._bias = rng.uniform(-self._bias_m, self._bias_m, size=2)
        self._rng = np.random.default_rng(None if seed is None else int(seed) + 104729)

        m, d = self.model, self.data
        mujoco.mj_resetDataKeyframe(m, d, self._key_home)
        a = self._cube_qadr
        d.qpos[a : a + 3] = [x, y, self._cube_size / 2.0]
        d.qpos[a + 3 : a + 7] = [math.cos(yaw / 2), 0.0, 0.0, math.sin(yaw / 2)]
        d.qvel[:] = 0.0
        self._q_lag = d.qpos[:6].copy()
        d.ctrl[:] = self._q_lag
        self._set_cube_collision(True)
        self._attached = False
        self._t = 0.0
        self._track_err_deg = 0.0
        self._at_look = False
        self._look_jitter = np.zeros(5)
        self._last_det = None
        mujoco.mj_forward(m, d)
        return SceneInfo(
            seed=seed,
            bowl_xy=self.bowl_xy,  # type: ignore[arg-type]
            spawn_region=self.spawn_region,  # type: ignore[arg-type]
            cube_xy=(x, y),
        )

    def get_joints(self) -> Arm:
        real = self.map.to_real(self.data.qpos[:6])
        return {j: float(v) for j, v in zip(JOINTS, real)}

    def _joints_array(self) -> np.ndarray:
        return self.map.to_real(self.data.qpos[:6])

    def set_joints(self, target: Arm) -> Arm:
        """One 20 ms control tick: servo lag and speed limit, then 10 physics steps."""
        real = self._joints_array()
        for i, name in enumerate(JOINTS):
            if name in target:
                real[i] = float(target[name])
        q_tgt = np.clip(self.map.to_sim(real), self._range[:, 0], self._range[:, 1])
        step = np.clip((q_tgt - self._q_lag) * self._alpha, -self._max_step, self._max_step)
        self._q_lag = self._q_lag + step
        if self._attached:  # the jaws stop on the cube
            self._q_lag[5] = max(self._q_lag[5], self._q_hold)
        d = self.data
        d.ctrl[:] = self._q_lag
        for _ in range(self._substeps):
            mujoco.mj_step(self.model, d)
            if self._attached:
                self._carry_cube()
        self._t += self.dt
        self._update_grasp(q_tgt)
        err = np.abs(np.degrees(self._q_lag[:5] - d.qpos[:5]))
        self._track_err_deg = float(err.max())
        real_now = self._joints_array()
        at_look = (
            float(np.max(np.abs(real_now[:5] - self._poses_real["look"][:5]))) <= self._look_tol
        )
        if (
            at_look and not self._at_look
        ):  # a fresh arrival at LOOK: the pose repeats only to +-1 deg
            self._look_jitter = self._rng.uniform(-self._jitter_deg, self._jitter_deg, size=5)
        self._at_look = at_look
        if self.on_tick is not None:
            self.on_tick(self)
        return {j: float(v) for j, v in zip(JOINTS, real_now)}

    def now(self) -> float:
        return self._t

    def status(self) -> dict[str, Any]:
        return {
            "ok": True,
            "errors": [],
            "track_err_deg": self._track_err_deg,
            "attached": self._attached,
            "time_s": self._t,
        }

    def close(self) -> None:
        if self._renderer is not None:
            try:
                self._renderer.close()
            except Exception:
                pass
            self._renderer = None

    # -- grasp (geometric attach) ----------------------------------------------------------
    def _tcp_world(self) -> tuple[np.ndarray, np.ndarray]:
        """(TCP position, gripper rotation) from the current MuJoCo state."""
        d = self.data
        rot = d.xmat[self._grip_body].reshape(3, 3)
        return d.xpos[self._grip_body] + rot @ self.kin.tcp_local_m, rot

    def _cube_pos(self) -> np.ndarray:
        a = self._cube_qadr
        return self.data.qpos[a : a + 3].copy()

    def _cube_rot(self) -> np.ndarray:
        a = self._cube_qadr
        rot = np.zeros(9)
        mujoco.mju_quat2Mat(rot, self.data.qpos[a + 3 : a + 7])
        return rot.reshape(3, 3)

    def cube_yaw_deg(self) -> float:
        rot = self._cube_rot()
        return math.degrees(math.atan2(rot[1, 0], rot[0, 0]))

    def _set_cube_collision(self, on: bool) -> None:
        bit = _COLLIDE if on else 0
        self.model.geom_contype[self._cube_geom] = bit
        self.model.geom_conaffinity[self._cube_geom] = bit

    def _pocket_check(self) -> bool:
        mujoco.mj_kinematics(self.model, self.data)
        tcp, rot = self._tcp_world()
        offset = rot.T @ (self._cube_pos() - tcp)  # cube centre in the gripper frame
        if math.hypot(offset[0], offset[1]) > self._attach_xy or abs(offset[2]) > self._attach_z:
            return False
        closing = rot[:, 0]
        jaw_yaw = math.degrees(math.atan2(-closing[0], closing[1]))
        return abs(_wrap90(jaw_yaw - self.cube_yaw_deg())) <= self._attach_yaw

    def _update_grasp(self, q_cmd: np.ndarray) -> None:
        q_grip = float(self.data.qpos[5])
        if not self._attached:
            closing = q_cmd[5] < q_grip - 1e-4
            if closing and q_grip <= self._q_hold + 0.03 and self._pocket_check():
                self._attach()
        elif self._q_lag[5] > self._q_hold + 0.03 and q_cmd[5] > self._q_hold + 0.03:
            self._release()

    def _attach(self) -> None:
        mujoco.mj_kinematics(self.model, self.data)
        tcp, rot = self._tcp_world()
        offset = rot.T @ (self._cube_pos() - tcp)
        # the jaws centre and align the cube; the axial offset (along the approach axis) stays
        self._rel_pos = self.kin.tcp_local_m + np.array([0.0, 0.0, float(offset[2])])
        self._rel_rot = np.diag([1.0, -1.0, -1.0])
        self._attached = True
        self._n_attach += 1
        self._set_cube_collision(False)
        self._carry_cube()

    def _carry_cube(self) -> None:
        d = self.data
        rot = d.xmat[self._grip_body].reshape(3, 3)
        pos = d.xpos[self._grip_body] + rot @ self._rel_pos
        quat = np.zeros(4)
        mujoco.mju_mat2Quat(quat, (rot @ self._rel_rot).ravel())
        a, v = self._cube_qadr, self._cube_dadr
        self._cube_vel = (pos - d.qpos[a : a + 3]) / self._physics_dt
        d.qpos[a : a + 3] = pos
        d.qpos[a + 3 : a + 7] = quat
        d.qvel[v : v + 6] = 0.0

    def _release(self) -> None:
        self._attached = False
        self._set_cube_collision(True)
        v = self._cube_dadr
        self.data.qvel[v : v + 3] = np.clip(self._cube_vel, -1.0, 1.0)

    def is_holding(self) -> bool:
        return bool(self._attached and self.data.qpos[5] > self._range[5, 0] + 0.05)

    def cube_in_bowl(self) -> bool:
        """Ground truth: the cube centre is inside the bowl footprint and below the wall top."""
        x, y, z = self._cube_pos()
        bx, by = self.bowl_xy
        return bool(
            abs(x - bx) <= self._bowl_inner[0] / 2.0
            and abs(y - by) <= self._bowl_inner[1] / 2.0
            and z < self._bowl_wall_h
        )

    # -- sensing ---------------------------------------------------------------------------
    def _project(self, cam_pos: np.ndarray, cam_rot: np.ndarray, point: np.ndarray):
        local = cam_rot.T @ (point - cam_pos)
        if local[2] >= -1e-6:
            return None
        f = (IMG_H / 2.0) / math.tan(math.radians(_FOVY_DEG) / 2.0)
        return IMG_W / 2.0 + f * local[0] / -local[2], IMG_H / 2.0 - f * local[1] / -local[2]

    def detect_cube(self) -> Detection | None:
        """Cube pose in the base frame, valid only with the arm at the LOOK pose (within 3 deg)."""
        real = self._joints_array()
        look = self._poses_real["look"]
        if float(np.max(np.abs(real[:5] - look[:5]))) > self._look_tol:
            return None
        pos = self._cube_pos()
        xmin, xmax, ymin, ymax = self.spawn_region
        margin = 0.03
        if self._attached or pos[2] > self._cube_size:
            return None
        if not (
            xmin - margin <= pos[0] <= xmax + margin and ymin - margin <= pos[1] <= ymax + margin
        ):
            return None
        jitter = self._look_jitter
        cam_pos, cam_rot = self.kin.camera_pose(np.append(real[:5] + jitter, real[5]))
        uv = self._project(cam_pos, cam_rot, pos)
        if uv is None:
            return None
        u = uv[0] + float(self._rng.normal(0.0, self._pix_noise))
        v = uv[1] + float(self._rng.normal(0.0, self._pix_noise))
        if not (10.0 <= u <= IMG_W - 10.0 and 10.0 <= v <= IMG_H - 10.0):
            return None
        nom_pos, nom_rot = self._nominal_cam
        f = (IMG_H / 2.0) / math.tan(math.radians(_FOVY_DEG) / 2.0)
        ray = nom_rot @ np.array([(u - IMG_W / 2.0) / f, -(v - IMG_H / 2.0) / f, -1.0])
        t = (self._cube_size / 2.0 - nom_pos[2]) / ray[2]
        hit = nom_pos + t * ray
        yaw = _wrap90(self.cube_yaw_deg() + float(jitter[4]) + float(self._rng.normal(0.0, 1.0)))
        det = Detection(
            x=float(hit[0] + self._bias[0]),
            y=float(hit[1] + self._bias[1]),
            yaw_deg=float(yaw),
            conf=0.95,
            u=float(u),
            v=float(v),
        )
        self._last_det = det
        return det

    def refine_cube(self, hover_z: float = 0.05) -> Detection | None:
        """The real arm cannot re-detect from a hover (the camera rides on the arm), so this is NOT
        more accurate than detect_cube(): it returns the last open-loop detection from the LOOK
        pose, with the same bias and noise, or None if the cube was never detected or is held."""
        if self._attached or self._last_det is None:
            return None
        pos = self._cube_pos()
        if pos[2] > self._cube_size:
            return None
        return self._last_det

    # -- images ----------------------------------------------------------------------------
    def _render(self, camera: str) -> np.ndarray | None:
        if self._render_broken:
            return None
        try:
            if self._renderer is None:
                self._renderer = mujoco.Renderer(self.model, IMG_H, IMG_W)
            mujoco.mj_forward(self.model, self.data)
            self._renderer.update_scene(self.data, camera=camera)
            return np.asarray(self._renderer.render()).copy()
        except Exception:  # no GL context (headless Windows service, CI): never raise
            self._render_broken = True
            return None

    def render_camera(self, name: str = "overview") -> np.ndarray | None:
        """A frame from any camera of the scene ("wrist_cam", "overview"), or None without GL."""
        return self._render(name)

    def capture(self) -> np.ndarray | None:
        """Newest wrist-camera frame, uint8 480x640x3, or None when rendering is unavailable."""
        return self._render("wrist_cam")

    def render_overview(self) -> np.ndarray | None:
        """An oblique third-person frame, for failure keyframes (not a sensor the policy has)."""
        return self._render("overview")

    # -- ground truth for runners and tests ------------------------------------------------
    @property
    def home_joints(self) -> list[float]:
        return [float(v) for v in self._poses_real["home"]]

    def truth(self) -> dict[str, Any]:
        mujoco.mj_kinematics(self.model, self.data)
        tcp, _ = self._tcp_world()
        real = self._joints_array()
        home = self._poses_real["home"]
        return {
            "cube_xyz": [float(v) for v in self._cube_pos()],
            "cube_yaw_deg": self.cube_yaw_deg(),
            "attached": self._attached,
            "in_bowl": self.cube_in_bowl(),
            "gripper": float(real[5]),
            "tcp": [float(v) for v in tcp],
            "home_dev_deg": float(np.max(np.abs(real[:5] - home[:5]))),
            "time_s": self._t,
            "hold_pct": float(self.map.to_real(np.array([0, 0, 0, 0, 0, self._q_hold]))[5]),
        }
