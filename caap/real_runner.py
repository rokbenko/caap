"""One policy version on the real arm: the operator resets the scene, the policy runs in the sandbox,
and the camera, the vision judge and the operator say what happened.

Implements caap.loop_types.RealRunner for the orchestrator and is also what `caap real run` uses.
It never moves the arm except through Skills and the backend's own safety-checked moves, and it
refuses to run unless every pose Skills will use has been taught (otherwise Skills would fall back
to its SIMULATION default poses, which are arbitrary moves on a real arm)."""

from __future__ import annotations

import threading
import time
from contextlib import contextmanager
from typing import Any, Callable, Iterator, Sequence

from caap.judge import judge_trial
from caap.loop_types import OperatorQuit, TrialSummary
from caap.records import EpisodeRecord
from caap.types import SafetyStop

AskFn = Callable[[Sequence[str], str], "str | None"]
"""ask(keys, message) -> the key pressed, or None when there is no console to ask on."""

REQUIRED_POSES = ("home", "look", "bowl", "check")
ESTOP_WATCH_S = 0.01
"""How often the e-stop keys are looked at between the moves of a trial (seconds)."""


def missing_poses(poses: dict[str, Any] | None) -> list[str]:
    """Names of the poses that are not taught (null in config/poses.yaml)."""
    poses = poses or {}
    return [name for name in REQUIRED_POSES if not poses.get(name)]


class RealTrialRunner:
    def __init__(
        self,
        backend: Any,
        *,
        make_skills: Callable[[Any], Any],
        make_host: Callable[[], Any],
        ask: AskFn,
        llm: Any = None,
        prompts: Any = None,
        task_text: str = "",
        encode: Callable[[Any], bytes] | None = None,
        judge: bool = True,
        timeout_s: float = 40.0,
        settle_s: float = 0.4,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        self.backend = backend
        self.make_skills = make_skills
        self.make_host = make_host
        self.ask = ask
        self.llm = llm
        self.prompts = prompts
        self.task_text = task_text
        self.encode = encode or _default_encode
        self.judge = judge and llm is not None and prompts is not None
        self.timeout_s = timeout_s
        self.settle_s = settle_s
        self._sleep = sleep

    # ----------------------------------------------------------------------------- RealRunner
    def run_trial(self, policy_src: str, *, version: int, index: int, budget: int) -> TrialSummary:
        key = self.ask(
            ["r", "q"],
            f"Trial {index}/{budget} (v{version}): put the cube in the spawn area, then press r to run, q to end the run",
        )
        if key != "r":  # q, or no key at all (None: no console, end of input): nothing moves
            raise OperatorQuit(
                "the operator ended the run"
                if key == "q"
                else "no key was pressed: a person must press r for every real trial"
            )
        with self._estop_watch():
            moved = self._run_and_check(policy_src, index)
        self._stop_if_estop_was_pressed()
        result, tele, before, after, vision_ok, error = moved
        return self._score(result, tele, before, after, vision_ok, error, version=version, index=index, budget=budget)

    def _run_and_check(self, policy_src: str, index: int) -> tuple[Any, dict[str, Any], Any, Any, bool | None, str | None]:
        """Everything of a trial that moves the arm: LOOK, the policy, CHECK, HOME."""
        # The BEFORE picture: the arm goes to LOOK first (not timed), then the episode clock starts.
        before = self._pose_and_capture("look")
        self.backend.reset(seed=index)
        skills = self.make_skills(self.backend)
        host = self.make_host()
        result = host.run_policy(policy_src, skills, timeout_s=self.timeout_s)
        tele = _telemetry(skills)
        self._end_episode_clock()
        if result.safety_stop or tele.get("safety_stop"):
            raise self._stop(result.error)

        # The AFTER picture and the deterministic verdict, both at the CHECK pose (a short move).
        # The runner takes the arm there itself: Skills.cube_in_bowl() goes back to HOME when it
        # started there, and from HOME the camera sees neither the bowl nor the cube. The check then
        # runs on a fresh Skills, which holds where the arm IS (the policy's own Skills would hold
        # at the policy's last command and pull the arm away from CHECK).
        vision_ok: bool | None = None
        error = result.error
        after = self._pose_and_capture("check")
        post = skills
        try:
            post = self.make_skills(self.backend)
            vision_ok = bool(post.cube_in_bowl())
        except SafetyStop:
            raise
        except Exception as exc:  # the verdict is best effort; the operator still answers below
            error = error or f"bowl check failed: {type(exc).__name__}: {exc}"
        try:
            post.go_home()
        except SafetyStop:
            raise
        except Exception as exc:
            error = error or f"could not return home: {type(exc).__name__}: {exc}"
        return result, tele, before, after, vision_ok, error

    def _score(
        self,
        result: Any,
        tele: dict[str, Any],
        before: Any,
        after: Any,
        vision_ok: bool | None,
        error: str | None,
        *,
        version: int,
        index: int,
        budget: int,
    ) -> TrialSummary:
        """The arm is home and still: the judge, the operator's verdict and the record."""
        before_png = self._png(before)
        after_png = self._png(after)
        vl_ok, vl_reason = (None, None)
        if self.judge and after_png:  # without the AFTER picture there is nothing to judge
            vl_ok, vl_reason = judge_trial(
                self.llm, self.prompts, self.task_text, [b for b in (before_png, after_png) if b]
            )

        human = self._operator_verdict(vision_ok, vl_ok, vl_reason)
        success = (human == "y") if human in ("y", "n") else bool(vision_ok)
        track = _getattr(_getattr(self.backend, "safety", None), "max_track_err_deg", None)
        grasp = tele.get("grasp_opening")  # 0.0 means the jaws closed on nothing: keep it
        if grasp is None:
            grasp = _getattr(self.backend, "gripper_at_grasp", None)
        duration = tele.get("wall_s") or result.wall_s
        record = EpisodeRecord(
            mode="policy",
            backend="real",
            success=success,
            wall_s=float(duration or 0.0),
            motion_s=float(tele.get("motion_s") or 0.0),
            version=f"v{version}",
            seed=index,
            placement=f"trial{index}",
            refusals=list(result.refusals),
            recoveries=int(tele.get("recoveries") or 0),
            error=error,
        )
        return TrialSummary(
            version=version,
            index=index,
            budget=budget,
            success=success,
            human=human if human in ("y", "n") else None,
            vision_ok=vision_ok,
            vl_success=vl_ok,
            vl_reason=vl_reason,
            self_verdict=result.returned,
            duration_s=float(duration) if duration else None,
            track_err_deg=float(track) if track is not None else None,
            xy_offset_cm=_getattr(self.backend, "xy_offset_cm", None),
            gripper_at_grasp=grasp,
            recoveries=int(tele.get("recoveries") or 0),
            segments=dict(result.marks or tele.get("marks") or {}),
            error=error,
            traceback_tail=result.traceback_tail,
            before_png=before_png,
            after_png=after_png,
            record=record,
        )

    # ---------------------------------------------------------------------------------- helpers
    def _pose_and_capture(self, name: str) -> Any:
        """Take the arm to a taught pose (LOOK before the policy, CHECK after it) and return the
        camera frame there, or None: a missing picture is never a reason to stop a trial (the policy
        looks by itself, and the bowl check moves to CHECK by itself)."""
        try:
            self.backend.go_to_pose(name)
            self._sleep(self.settle_s)
            return _frame(self.backend)
        except SafetyStop:
            raise
        except Exception:
            return None

    @contextmanager
    def _estop_watch(self) -> Iterator[None]:
        """While a trial moves the arm, look at the e-stop keys BETWEEN the moves too. The safety
        layer polls them once per control tick, so a short press while no tick runs (the sandbox
        child starting, a plan being computed, the camera settling) would go unseen and the next
        move would start. The watcher only counts the press; the control thread trips on it at its
        next tick, before anything is sent to the arm."""
        poll = _getattr(_getattr(self.backend, "safety", None), "poll_estop", None)
        if not callable(poll):
            yield
            return
        done = threading.Event()

        def watch() -> None:
            while not done.wait(ESTOP_WATCH_S):
                try:
                    poll()
                except Exception:  # a failing key source must never end a trial
                    pass

        thread = threading.Thread(target=watch, name="caap-estop-watch", daemon=True)
        thread.start()
        try:
            yield
        finally:
            done.set()
            thread.join(1.0)

    def _stop_if_estop_was_pressed(self) -> None:
        """A press that came after the last control tick of the trial (the arm is home and still)
        ends the run now, not at the first move of the next trial."""
        safety = _getattr(self.backend, "safety", None)
        poll = _getattr(safety, "poll_estop", None)
        trip = _getattr(safety, "trip", None)
        if callable(poll) and callable(trip) and poll() >= 1:
            raise trip("E-STOP pressed: the pose is held", "estop")

    def _stop(self, error: str | None) -> SafetyStop:
        """The stop that ended the policy: the safety layer's own latched trip when there is one (it
        says why: estop, sigint, timeout, tracking ...), else a plain SafetyStop."""
        latched = _getattr(_getattr(self.backend, "safety", None), "stopped", None)
        if isinstance(latched, SafetyStop):
            return latched
        return SafetyStop(error or "safety stop during the policy")

    def _end_episode_clock(self) -> None:
        safety = _getattr(self.backend, "safety", None)
        end = _getattr(safety, "end_episode", None)
        if callable(end):
            end()  # the post-run check and the move home are not part of the 40 s episode

    def _operator_verdict(self, vision_ok: bool | None, vl_ok: bool | None, vl_reason: str | None) -> str | None:
        hint = {True: "yes", False: "no", None: "unknown"}
        message = (
            "Did the cube end up in the bowl?  y = yes, n = no, Enter = accept the camera's verdict "
            f"(bowl check: {hint[vision_ok]}; vision model: {hint[vl_ok]}"
            + (f" - {vl_reason}" if vl_reason else "")
            + ")"
        )
        key = self.ask(["y", "n", "enter"], message)
        return key if key in ("y", "n") else None

    def _png(self, frame: Any) -> bytes | None:
        if frame is None:
            return None
        try:
            return self.encode(frame)
        except Exception:
            return None


def _frame(backend: Any) -> Any:
    """One camera frame, or None. The real backend retries for a fresh one (a single late frame is
    not a dead camera); anything with only capture() is asked once."""
    fresh = _getattr(backend, "capture_fresh", None)
    if callable(fresh):
        return fresh()
    capture = _getattr(backend, "capture", None)
    return capture() if callable(capture) else None


def _telemetry(skills: Any) -> dict[str, Any]:
    tele = _getattr(skills, "telemetry", None)
    try:
        return dict(tele()) if callable(tele) else {}
    except Exception:
        return {}


def _getattr(obj: Any, name: str, default: Any = None) -> Any:
    try:
        return getattr(obj, name, default)
    except Exception:
        return default


def _default_encode(frame: Any) -> bytes:
    from caap.llm import encode_image

    return encode_image(frame)
