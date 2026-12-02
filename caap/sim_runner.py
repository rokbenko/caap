"""Run policies in the MuJoCo sim: one episode, a suite of seeds, failure keyframes.

    runner = SimSuiteRunner(bus=bus, run_dir=run_dir)             # caap.loop_types.SimRunner
    summary = runner.run_suite(policy_src, seeds=10, version=3)   # -> SuiteSummary
    runner.last_floor_s                                           # physical floor, for the prompts

The environment, not the policy, decides success: the cube must truly be in the bowl, the gripper
open and the arm home (config/task_pick_place.yaml `success`), AND the policy must have returned
"done". Seeds run one after another (no multiprocessing on Windows), each on a fresh SimBackend and
Skills. Library code never prints: the runner publishes only SimSeedDone per seed; the caller (the
orchestrator or `caap sim run`) publishes SimStarted and SimSummary and records the sim gate.

With a supervisor (caap/supervisor_types.py) an episode the policy could not finish is continued from
where the arm is. That never changes what is said about the POLICY: `success`, the summary and the gate
are the policy alone, the takeover is recorded next to it in EpisodeRecord.supervisor."""

from __future__ import annotations

import contextlib
import io
import math
import statistics
import struct
import time
import traceback
import zlib
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Iterable, Mapping

from caap.events import EventBus, SimSeedDone
from caap.loop_types import SeedOutcome, SuiteSummary
from caap.records import EpisodeRecord
from caap.skills import SKILL_NAMES, EpisodeTimeout, Skills, load_config
from caap.supervisor_types import MAX_S, MAX_TURNS, Supervisor, SupervisorCase, describe, needs_supervisor, supervise
from caap.types import HostResult, SafetyStop

SUCCESS_FRACTION = 0.9
GRIPPER_OPEN_MIN_PCT = 60.0
HOME_TOLERANCE_DEG = 6.0


# --------------------------------------------------------------------------------- dev host
class InProcessHost:
    """DEV ONLY. Runs the policy in this process with a minimal namespace, no process isolation and
    no wall-clock kill. The real sandbox is caap.policy_host.PolicyHost (same run_policy signature);
    pass host_factory=lambda: PolicyHost(...) or leave it None to get the sandbox. Use this to
    debug a policy under a debugger or where subprocesses are unavailable."""

    def run_policy(self, src: str, skills: Skills, *, timeout_s: float | None = None) -> HostResult:
        from caap.sandbox import check_ast, safe_builtins

        errors = check_ast(src, mode="policy")
        if errors:
            return HostResult(
                ok=False, error="static check failed", traceback_tail="\n".join(errors)
            )
        builtins_ns = safe_builtins()

        def restricted_import(name: str, *args: Any, **kwargs: Any) -> Any:
            if name == "math":
                return math
            raise ImportError(f"import of {name!r} is not allowed")

        builtins_ns["__import__"] = restricted_import

        class Proxy:
            def __getattr__(self, name: str) -> Any:
                if name not in SKILL_NAMES:
                    raise AttributeError(f"unknown skill {name!r}")
                return getattr(skills, name)

        result = HostResult(ok=False)
        t0 = time.monotonic()
        out = io.StringIO()
        try:
            with contextlib.redirect_stdout(out):
                ns: dict[str, Any] = {
                    "__builtins__": builtins_ns,
                    "__name__": "policy",
                    "math": math,
                }
                exec(compile(src, "<policy>", "exec"), ns)
                run = ns.get("run")
                if not callable(run):
                    raise RuntimeError("the policy defines no run(s) function")
                returned = run(Proxy())
            result.ok = True
            result.returned = "failed: policy returned None" if returned is None else str(returned)
        except SafetyStop as exc:
            result.safety_stop = True
            result.error = f"SafetyStop: {exc}"
        except EpisodeTimeout as exc:
            result.timed_out = True
            result.error = f"timed out: {exc}"
        except BaseException as exc:  # noqa: BLE001 - the policy is untrusted
            result.error = f"{type(exc).__name__}: {exc}"
            frames = [
                f for f in traceback.extract_tb(exc.__traceback__) if f.filename == "<policy>"
            ]
            lines = [f"line {f.lineno}, in {f.name}" for f in frames]
            lines.append(result.error)
            result.traceback_tail = "\n".join(lines[-15:])
        result.wall_s = time.monotonic() - t0
        tele = skills.telemetry()
        result.marks = dict(tele.get("marks", {}))
        result.log = list(tele.get("log", [])) + out.getvalue().splitlines()
        result.refusals = list(tele.get("refusals", []))
        return result


def default_host(timeout_s: float) -> Any:
    """The sandbox: policies run in a child process that is killed after timeout_s of wall time."""
    from caap.policy_host import PolicyHost

    return PolicyHost(timeout_s=timeout_s)


# ------------------------------------------------------------------------------------ images
def png_bytes(rgb: Any) -> bytes:
    """Encode an HxWx3 uint8 array as PNG (no Pillow needed)."""
    height, width = int(rgb.shape[0]), int(rgb.shape[1])
    raw = b"".join(b"\x00" + rgb[row].tobytes() for row in range(height))

    def chunk(tag: bytes, data: bytes) -> bytes:
        body = tag + data
        return (
            struct.pack(">I", len(data)) + body + struct.pack(">I", zlib.crc32(body) & 0xFFFFFFFF)
        )

    header = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    return (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", header)
        + chunk(b"IDAT", zlib.compress(raw, 6))
        + chunk(b"IEND", b"")
    )


def _frames(backend: Any) -> dict[str, bytes]:
    """PNGs of the wrist camera and the oblique overview; whatever the backend can render."""
    out: dict[str, bytes] = {}
    for name, fn in (("wrist", "capture"), ("overview", "render_overview")):
        getter = getattr(backend, fn, None)
        if callable(getter):
            try:
                frame = getter()
            except Exception:
                frame = None
            if frame is not None:
                out[name] = png_bytes(frame)
    return out


# ----------------------------------------------------------------------------------- episode
def environment_success(backend: Any, config: Mapping[str, Any]) -> tuple[bool, dict[str, Any]]:
    """Ground truth from the sim: cube in the bowl, gripper open, arm home (as configured)."""
    want = config.get("success") or {}
    truth = backend.truth() if hasattr(backend, "truth") else {}
    in_bowl = bool(truth.get("in_bowl", backend.cube_in_bowl()))
    gripper = float(truth.get("gripper", 100.0))
    home_dev = float(truth.get("home_dev_deg", 0.0))
    checks = {
        "cube_in_bowl": in_bowl or not want.get("cube_in_bowl", True),
        "gripper_open": gripper >= GRIPPER_OPEN_MIN_PCT or not want.get("gripper_open", True),
        "arm_home": home_dev <= HOME_TOLERANCE_DEG or not want.get("arm_home", True),
    }
    cube = [round(float(v), 3) for v in truth.get("cube_xyz", [])]
    info = {
        "in_bowl": in_bowl,
        "gripper": round(gripper, 1),
        "home_dev_deg": round(home_dev, 1),
        "cube_xyz": cube,
    }
    reasons = {
        "cube_in_bowl": f"the cube is not in the bowl (it ended at {cube})",
        "gripper_open": f"the gripper is not open ({gripper:.0f} of 100)",
        "arm_home": f"the arm is not home ({home_dev:.0f} deg away; end with go_home())",
    }
    failed = [k for k, v in checks.items() if not v]
    return all(checks.values()), {
        **info,
        "failed_checks": failed,
        "reasons": [reasons[k] for k in failed],
    }


def _sim_poses(cfg: Mapping[str, Any]) -> dict[str, Any]:
    from caap.backend_sim import sim_poses

    return sim_poses(cfg)


@dataclass
class SupervisorPlan:
    """Who takes over a failed episode, and with which limits (the time is LLM time plus robot time)."""

    supervisor: Supervisor
    max_turns: int = MAX_TURNS
    max_s: float = MAX_S


def _take_over(
    plan: SupervisorPlan,
    policy_src: str,
    result: HostResult,
    env_ok: bool,
    backend: Any,
    policy_skills: Skills,
    fresh_skills: Callable[[float], Skills],
    cfg: Mapping[str, Any],
    seed: int,
    bus: EventBus | None,
) -> dict[str, Any] | None:
    """Let the supervisor continue this very episode. Returns what EpisodeRecord.supervisor holds, or
    None when nobody may or need take over."""
    from caap.supervisor import EnvironmentDecides, continue_from

    trigger = needs_supervisor(result, env_ok)
    if trigger is None:
        return None
    # its own time budget: a policy that got stuck has used up the episode's
    skills = continue_from(fresh_skills(plan.max_s), policy_skills)

    def succeeded() -> bool:
        ok, env = environment_success(backend, cfg)
        if not ok and "cube_in_bowl" not in env["failed_checks"] and not backend.is_holding():
            try:  # the cube lies in the bowl: only the way home is missing (it opens the gripper too)
                skills.go_home()
            except EpisodeTimeout:
                return False
            ok, _ = environment_success(backend, cfg)
        return ok

    case = SupervisorCase(
        task_text=str(cfg.get("text") or "Pick up the cube and put it in the bowl."),
        policy_src=policy_src,
        trigger=trigger,
        reason=describe(result, trigger),
        result=result,
        skills=skills,
        backend=backend,
        make_host=lambda: default_host(40.0),
        succeeded=succeeded,
        episode=seed,
        max_turns=plan.max_turns,
        max_s=plan.max_s,
        bus=bus,
    )
    outcome = supervise(EnvironmentDecides(plan.supervisor), case)
    return {**outcome.to_dict(), "trigger": trigger, "reason": case.reason, "name": plan.supervisor.name}


def run_episode(
    policy_src: str,
    backend: Any,
    seed: int,
    *,
    host: Any = None,
    timeout_s: float = 40,
    config: Mapping[str, Any] | None = None,
    poses: Mapping[str, Any] | None = None,
    kinematics: Any = None,
    version: int | str | None = None,
    frames: dict[str, bytes] | None = None,
    speed_scale: float | None = None,
    supervisor: SupervisorPlan | None = None,
    bus: EventBus | None = None,
    on_policy_done: Callable[[HostResult, EpisodeRecord], None] | None = None,
) -> tuple[HostResult, EpisodeRecord]:
    """Reset the sim to `seed`, run the policy once, judge it against the ground truth.

    host: anything with run_policy(src, skills, *, timeout_s=None) -> HostResult; None means the
    sandbox (caap.policy_host.PolicyHost). timeout_s is both the robot-time budget of the episode
    (config watchdogs: 40 s from the first motion) and the host's wall-clock kill.
    frames: pass a dict to receive PNG bytes ("wrist", "overview") when the episode fails.
    supervisor: who continues the episode when the policy could not finish it; its events go to
    `bus` and the outcome to record.supervisor. Everything else in the record is the policy alone,
    and `on_policy_done(result, record)` gets exactly that before anybody takes over."""
    cfg = config if config is not None else load_config()
    pose_cfg = poses if poses is not None else _sim_poses(cfg)
    scene = backend.reset(seed)

    def fresh_skills(budget_s: float) -> Skills:
        return Skills(
            backend, kinematics, cfg, pose_cfg, speed_scale=speed_scale, episode_timeout_s=budget_s
        )

    skills = fresh_skills(timeout_s)
    host = host if host is not None else default_host(timeout_s)
    result = host.run_policy(policy_src, skills, timeout_s=timeout_s)
    tele = skills.telemetry()
    if tele.get("timed_out"):
        result.timed_out, result.ok = True, False
    if tele.get("safety_stop"):
        result.safety_stop, result.ok = True, False
    if not result.marks:
        result.marks = dict(tele.get("marks", {}))
    if not result.refusals:
        result.refusals = list(tele.get("refusals", []))

    env_ok, env = environment_success(backend, cfg)
    returned = result.returned
    success = bool(result.ok and returned == "done" and env_ok)
    error = result.error
    if not success and error is None:
        if returned != "done":
            error = returned or "the policy returned nothing"
        else:
            error = "the policy returned done but " + "; ".join(env["reasons"])
    marks = dict(result.marks)
    failing = max(marks, key=lambda k: marks[k]) if (not success and marks) else None
    record = EpisodeRecord(
        mode="policy",
        backend="sim",
        success=success,
        wall_s=float(tele.get("wall_s", 0.0)),
        motion_s=float(tele.get("motion_s", 0.0)),
        version=None
        if version is None
        else (version if isinstance(version, str) else f"v{version}"),
        seed=seed,
        placement=f"seed{seed}",
        refusals=list(result.refusals),
        recoveries=int(tele.get("recoveries", 0)),
        error=error,
        notes={
            "returned": returned,
            "marks": marks,
            "floor_s": tele.get("floor_s"),
            "cube_xy": list(scene.cube_xy) if scene.cube_xy else None,  # where the cube started
            "gripper_at_grasp": tele.get("grasp_opening"),
            "failing_segment": failing,
            "env": env,  # where the cube, the gripper and the arm ended up
            "timed_out": result.timed_out,
            "safety_stop": result.safety_stop,
            "traceback_tail": result.traceback_tail,
            "log": list(result.log)[-12:],
            "host_wall_s": round(result.wall_s, 2),
        },
    )
    if frames is not None and not success:
        frames.update(_frames(backend))
    if on_policy_done is not None:
        on_policy_done(result, record)
    if supervisor is not None and not success:
        record.supervisor = _take_over(
            supervisor, policy_src, result, env_ok, backend, skills, fresh_skills, cfg, seed, bus
        )
    return result, record


# -------------------------------------------------------------------------------------- suite
def segment_durations(marks: Mapping[str, float], end: float) -> dict[str, float]:
    """s.mark() start offsets -> the duration of each segment (the last one runs to `end`)."""
    ordered = sorted(marks.items(), key=lambda kv: kv[1])
    out: dict[str, float] = {}
    for i, (name, t) in enumerate(ordered):
        nxt = ordered[i + 1][1] if i + 1 < len(ordered) else end
        out[name] = max(0.0, nxt - t)
    return out


def _outcome(record: EpisodeRecord, result: HostResult) -> SeedOutcome:
    notes = record.notes
    cube_xy = notes.get("cube_xy")
    return SeedOutcome(
        seed=int(record.seed if record.seed is not None else -1),
        ok=record.success,
        time_s=record.wall_s if record.wall_s > 0 else None,
        returned=notes.get("returned"),
        error=record.error,
        traceback_tail=result.traceback_tail,
        segments=dict(notes.get("marks") or {}),
        refusals=list(record.refusals),
        cube_xy=tuple(cube_xy) if cube_xy else None,  # type: ignore[arg-type]
        gripper_at_grasp=notes.get("gripper_at_grasp"),
        failing_segment=notes.get("failing_segment"),
    )


def _severity(outcome: SeedOutcome, record: EpisodeRecord) -> int:
    """Failures worth showing first: timeouts and stops, then crashes, then refused moves."""
    notes = record.notes
    if notes.get("timed_out") or notes.get("safety_stop"):
        return 3
    if outcome.traceback_tail:
        return 2
    return 1 if outcome.refusals else 0


class SimSuiteRunner:
    """caap.loop_types.SimRunner over the MuJoCo sim.

    Every seed gets a fresh SimBackend and Skills, reset(seed), and one host run. The runner
    publishes SimSeedDone per seed to `bus`; it does not publish SimStarted or SimSummary and does
    not touch the sim gate (the orchestrator, or `caap sim run`, does).

    host_factory: a callable returning an object with run_policy(src, skills, *, timeout_s=None)
    -> HostResult; called once per run_suite(). Default: PolicyHost(timeout_s=timeout_s).
    render: also save the keyframes of every failing seed under run_dir/images (the first failing
    seed's keyframe always goes into SuiteSummary.keyframe_png when the GL context works).
    supervisor: a SupervisorPlan, or None (the default: the policy alone). A failed seed that may be
    continued gets record.supervisor; the summary stays the policy alone (see rescue_summary()).
    last_floor_s: after run_suite(), the median physical floor (seconds at vmax) of the successful
    seeds, or None. Read it for the prompts."""

    def __init__(
        self,
        *,
        config: Mapping[str, Any] | None = None,
        poses: Mapping[str, Any] | None = None,
        speed_scale: float | None = None,
        bus: EventBus | None = None,
        run_dir: str | Path | None = None,
        render: bool = False,
        host_factory: Callable[[], Any] | None = None,
        timeout_s: float = 40.0,
        kinematics: Any = None,
        supervisor: SupervisorPlan | None = None,
    ) -> None:
        self.cfg = config if config is not None else load_config()
        self.poses = poses if poses is not None else _sim_poses(self.cfg)
        self.speed_scale = speed_scale
        self.bus = bus
        self.run_dir = Path(run_dir) if run_dir else None
        self.render = render
        self.host_factory = host_factory
        self.timeout_s = float(timeout_s)
        self.kinematics = kinematics
        self.supervisor = supervisor
        self.last_floor_s: float | None = None

    def run_suite(
        self, policy_src: str, *, seeds: int | Iterable[int], version: int
    ) -> SuiteSummary:
        from caap.backend_sim import SimBackend

        seed_list = list(range(seeds)) if isinstance(seeds, int) else [int(x) for x in seeds]
        host = self.host_factory() if self.host_factory else default_host(self.timeout_s)
        outcomes: list[SeedOutcome] = []
        records: list[EpisodeRecord] = []
        severity: dict[int, int] = {}
        keyframe: bytes | None = None

        def policy_done(result: HostResult, record: EpisodeRecord) -> None:
            """The policy's own verdict, published before a supervisor continues the episode."""
            if self.bus:
                done = _outcome(record, result)
                error = None if done.ok else (done.error or "failed")
                self.bus.publish(
                    SimSeedDone(version=version, seed=done.seed, ok=done.ok, time_s=done.time_s, error=error)
                )

        for seed in seed_list:
            backend = SimBackend(self.cfg, self.poses)
            frames: dict[str, bytes] | None = {} if (self.render or keyframe is None) else None
            try:
                result, record = run_episode(
                    policy_src,
                    backend,
                    seed,
                    host=host,
                    timeout_s=self.timeout_s,
                    config=self.cfg,
                    poses=self.poses,
                    kinematics=self.kinematics,
                    version=version,
                    frames=frames,
                    speed_scale=self.speed_scale,
                    supervisor=self.supervisor,
                    bus=self.bus,
                    on_policy_done=policy_done,
                )
            finally:
                backend.close()
            outcome = _outcome(record, result)
            outcomes.append(outcome)
            records.append(record)
            severity[seed] = _severity(outcome, record)
            if frames:
                if keyframe is None:
                    keyframe = frames.get("wrist") or frames.get("overview")
                if self.render and self.run_dir is not None:
                    for name, data in frames.items():
                        path = self.run_dir / "images" / f"v{version}_seed{seed}_{name}.png"
                        path.parent.mkdir(parents=True, exist_ok=True)
                        path.write_bytes(data)

        good = [(o, r) for o, r in zip(outcomes, records) if o.ok]
        times = [o.time_s for o, _ in good if o.time_s is not None]
        refusals: dict[str, int] = {}
        for o in outcomes:
            for item in o.refusals:
                refusals[item] = refusals.get(item, 0) + 1
        per_segment: dict[str, list[float]] = {}
        for o, r in good:
            for name, dur in segment_durations(o.segments, r.wall_s).items():
                per_segment.setdefault(name, []).append(dur)
        floors = [r.notes.get("floor_s") for _, r in good if r.notes.get("floor_s")]
        self.last_floor_s = round(statistics.median(floors), 2) if floors else None
        failed = sorted(
            (o for o in outcomes if not o.ok), key=lambda o: (-severity[o.seed], o.seed)
        )
        return SuiteSummary(
            version=version,
            success=len(good),
            total=len(outcomes),
            median_time_s=round(statistics.median(times), 2) if times else None,
            refusals=refusals,
            segment_medians={
                name: round(statistics.median(vals), 2)
                for name, vals in sorted(per_segment.items())
            },
            failures=failed[:4],
            outcomes=outcomes,
            keyframe_png=keyframe,
            records=records,
        )


def rescue_summary(records: Iterable[EpisodeRecord]) -> dict[str, Any]:
    """The policy alone next to the policy with its supervisor, and what the takeovers cost in total."""
    rows = list(records)
    taken = [r.supervisor for r in rows if r.supervisor]
    alone, rescued = sum(r.success for r in rows), sum(r.rescued for r in rows)

    def total(key: str) -> float:
        return sum(float(d.get(key) or 0.0) for d in taken)

    return {
        "episodes": len(rows),
        "policy_success": alone,
        "with_supervisor": alone + rescued,
        "takeovers": len(taken),
        "rescued": rescued,
        "turns": int(total("turns")),
        "llm_calls": int(total("llm_calls")),
        "wall_s": round(total("wall_s"), 1),
        "usd": round(total("usd"), 6),
    }


def rescue_line(records: Iterable[EpisodeRecord]) -> str:
    """policy alone 9/10, with supervisor 10/10 (rescued 1 of 1, 4 turns, 41 s, $0.012)"""
    d = rescue_summary(records)
    n = d["episodes"]
    if not d["takeovers"]:
        return f"policy alone {d['policy_success']}/{n}, the supervisor was not called"
    turns = "1 turn" if d["turns"] == 1 else f"{d['turns']} turns"
    return (
        f"policy alone {d['policy_success']}/{n}, with supervisor {d['with_supervisor']}/{n} "
        f"(rescued {d['rescued']} of {d['takeovers']}, {turns}, {d['wall_s']:.0f} s, ${d['usd']:.3f})"
    )


def run_suite(
    policy_src: str, seeds: int | Iterable[int], *, version: int = 0, **kwargs: Any
) -> SuiteSummary:
    """Convenience: SimSuiteRunner(**kwargs).run_suite(policy_src, seeds=seeds, version=version)."""
    return SimSuiteRunner(**kwargs).run_suite(policy_src, seeds=seeds, version=version)


def record_episode(
    policy_src: str,
    seed: int,
    *,
    fps: float = 10.0,
    camera: str = "overview",
    host: Any = None,
    timeout_s: float = 40.0,
    config: Mapping[str, Any] | None = None,
    poses: Mapping[str, Any] | None = None,
    speed_scale: float | None = None,
) -> tuple[HostResult, EpisodeRecord, list[Any]]:
    """Run one episode on a fresh SimBackend and return its frames (HxWx3 uint8 arrays at `fps`
    of robot time) next to the usual (HostResult, EpisodeRecord). The list is empty when rendering
    is unavailable. For the site, the playground and demo clips; encode the frames yourself."""
    from caap.backend_sim import SimBackend

    cfg = config if config is not None else load_config()
    pose_cfg = poses if poses is not None else _sim_poses(cfg)
    backend = SimBackend(cfg, pose_cfg)
    frames: list[Any] = []
    every = max(1, round(1.0 / (fps * backend.dt)))
    ticks = {"n": 0}

    def grab(b: Any) -> None:
        ticks["n"] += 1
        if ticks["n"] % every == 1 % every:
            frame = b.render_camera(camera)
            if frame is not None:
                frames.append(frame)

    try:
        backend.on_tick = grab
        result, record = run_episode(
            policy_src,
            backend,
            seed,
            host=host,
            timeout_s=timeout_s,
            config=cfg,
            poses=pose_cfg,
            version=None,
            speed_scale=speed_scale,
        )
    finally:
        backend.close()
    return result, record, frames
