"""One policy version on the real arm: the operator resets the scene, the policy runs in the sandbox,
and the camera, the vision judge and the operator say what happened.

Implements caap.loop_types.RealRunner for the orchestrator and is also what `caap real run` uses.
It never moves the arm except through Skills and the backend's own safety-checked moves, and it
refuses to run unless every pose Skills will use has been taught (otherwise Skills would fall back
to its SIMULATION default poses, which are arbitrary moves on a real arm).

With a `supervisor` (`caap real run` only, never the loop) a policy that cannot finish may be helped:

* A PERSON DECIDES, EVERY TIME. Only the key `s`, pressed at the question, starts a takeover.
* After an e-stop, Ctrl-C, a tracking trip, a serial error or any other latched stop nobody continues. The
  one exception is the episode clock (a policy that got stuck): the key `s` clears that latch, and only it.
* A takeover moves at no more than half speed, under the same safety layer and the same e-stop watch.
* Every number of the trial stays the policy's own. The takeover is recorded next to it."""

from __future__ import annotations

import queue
import threading
import time
from contextlib import contextmanager
from dataclasses import dataclass, field, replace
from typing import Any, Callable, Iterator, Sequence

from caap.judge import judge_trial
from caap.loop_types import OperatorQuit, TrialSummary
from caap.records import EpisodeRecord
from caap.supervisor_types import (
    MAX_S,
    MAX_TURNS,
    Supervisor,
    SupervisorCase,
    SupervisorResult,
    Trigger,
    describe,
    needs_supervisor,
    supervise,
)
from caap.types import HostResult, SafetyStop

AskFn = Callable[[Sequence[str], str], "str | None"]
"""ask(keys, message) -> the key pressed, or None when there is no console to ask on."""

REQUIRED_POSES = ("home", "look", "bowl", "check")
ESTOP_WATCH_S = 0.01
"""How often the e-stop keys are looked at between the moves of a trial (seconds)."""
SUPERVISOR_SPEED_SCALE = 0.5
"""The fastest a supervisor may move the arm, whatever the run uses: its code never ran in the simulator."""
SUPERVISOR_MARGIN_S = 60.0
"""On top of the supervisor's own time limit for the episode clock of a takeover: its last snippet may start
just before the limit, and the look into the bowl comes after it."""


def missing_poses(poses: dict[str, Any] | None) -> list[str]:
    """Names of the poses that are not taught (null in config/poses.yaml)."""
    poses = poses or {}
    return [name for name in REQUIRED_POSES if not poses.get(name)]


@dataclass
class _Trial:
    """One trial while it runs. What was measured of the policy is kept apart from what came after it: a
    supervisor that continues must not change a number of the policy."""

    policy_src: str
    version: int
    index: int
    budget: int
    result: HostResult | None = None
    tele: dict[str, Any] = field(default_factory=dict)
    before: Any = None
    after: Any = None
    vision_ok: bool | None = None  # the last bowl check
    error: str | None = None
    human: str | None = None  # "y" | "n": the operator's verdict on how the trial ended
    ends: Exception | None = None  # the operator ended the run at the supervisor question
    # a takeover
    takeover: SupervisorResult | None = None
    trigger: str = ""
    reason: str = ""
    policy_vision_ok: bool | None = None  # the bowl check before somebody took over
    measured: dict[str, Any] | None = None  # the backend's numbers before somebody took over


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
        supervisor: Supervisor | None = None,
        supervisor_turns: int = MAX_TURNS,
        supervisor_s: float = MAX_S,
        bus: Any = None,
        on_takeover: Callable[[dict[str, Any]], None] | None = None,
    ) -> None:
        """supervisor: who may continue when the policy cannot finish, after the operator pressed `s`
        (None: nobody, and nobody is asked). bus: where a takeover publishes its events. on_takeover:
        called once per takeover with its record plus version and trial, however the takeover ended."""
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
        self.supervisor = supervisor
        self.supervisor_turns = supervisor_turns
        self.supervisor_s = supervisor_s
        self.bus = bus
        self.on_takeover = on_takeover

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
        trial = _Trial(policy_src, version, index, budget)
        try:
            with self._estop_watch():
                self._run_and_check(trial)
            self._stop_if_estop_was_pressed()
            summary = self._score(trial) if trial.ends is None else self._summary(trial)
        except SafetyStop as stop:
            if trial.takeover is not None:  # the policy had already failed: that trial counts
                stop.trial = self._summary(trial)  # type: ignore[attr-defined]
            raise
        finally:
            self._log_takeover(trial)
        if trial.ends is not None:
            trial.ends.trial = summary  # type: ignore[attr-defined]
            raise trial.ends
        return summary

    def _run_and_check(self, trial: _Trial) -> None:
        """Everything of a trial that moves the arm: LOOK, the policy, CHECK, HOME. A policy that cannot
        finish may be helped in between (see the module docstring)."""
        # The BEFORE picture: the arm goes to LOOK first (not timed), then the episode clock starts.
        trial.before = self._pose_and_capture("look")
        self.backend.reset(seed=trial.index)
        skills = self.make_skills(self.backend)
        host = self.make_host()
        result = host.run_policy(trial.policy_src, skills, timeout_s=self.timeout_s)
        trial.tele = _telemetry(skills)
        self._end_episode_clock()
        out_of_time: SafetyStop | None = None
        if result.safety_stop or trial.tele.get("safety_stop"):
            stop = self._stop(result.error)
            # The latch says why the arm stopped, not the result: an e-stop in the last seconds of an
            # episode can come back as timed_out too. Only the episode clock is a question to ask.
            if self.supervisor is None or getattr(stop, "reason", "") != "timeout":
                raise stop
            out_of_time = stop
            result = replace(result, ok=False, timed_out=True, safety_stop=False, error=str(stop))
        trial.result, trial.error = result, result.error

        if self.supervisor is not None:  # the arm is where the policy left it
            trigger = needs_supervisor(result, env_ok=True)  # wrong_result is only known after the bowl check
            if trigger is not None:
                self._offer_takeover(trial, trigger, skills, out_of_time)
            if trial.ends is not None:
                return
        post = self._look_into_the_bowl(trial, skills)
        if self.supervisor is not None and trial.takeover is None and trial.vision_ok is False:
            if needs_supervisor(result, env_ok=False) == "wrong_result":
                self._offer_takeover(trial, "wrong_result", post)
                if trial.ends is not None:
                    return
                if trial.takeover is not None:
                    post = self._look_into_the_bowl(trial, post)
        try:
            post.go_home()
        except SafetyStop:
            raise
        except Exception as exc:
            trial.error = trial.error or f"could not return home: {type(exc).__name__}: {exc}"

    def _look_into_the_bowl(self, trial: _Trial, skills: Any) -> Any:
        """The AFTER picture and the deterministic verdict, both at the CHECK pose (a short move). The
        runner takes the arm there itself: Skills.cube_in_bowl() goes back to HOME when it started there,
        and from HOME the camera sees neither the bowl nor the cube. The check then runs on a fresh Skills,
        which holds where the arm IS (the policy's own Skills would hold at the policy's last command and
        pull the arm away from CHECK). Returns the Skills that holds the arm now."""
        trial.after = self._pose_and_capture("check")
        trial.vision_ok = None
        post = skills
        try:
            post = self.make_skills(self.backend)
            trial.vision_ok = bool(post.cube_in_bowl())
        except SafetyStop:
            raise
        except Exception as exc:  # the verdict is best effort; the operator still answers later
            trial.error = trial.error or f"bowl check failed: {type(exc).__name__}: {exc}"
        return post

    def _score(self, trial: _Trial) -> TrialSummary:
        """The arm is home and still: the judge, the operator's verdict and the record."""
        vl_ok, vl_reason = (None, None)
        pictures = [self._png(trial.before), self._png(trial.after)] if self.judge else []
        if pictures and pictures[1]:  # without the AFTER picture there is nothing to judge
            vl_ok, vl_reason = judge_trial(self.llm, self.prompts, self.task_text, [b for b in pictures if b])
        if trial.human is None:  # else the operator already said it at the supervisor question
            trial.human = self._operator_verdict(trial, vl_ok, vl_reason)
        return self._summary(trial, vl_ok, vl_reason)

    def _summary(self, trial: _Trial, vl_ok: bool | None = None, vl_reason: str | None = None) -> TrialSummary:
        """What the trial says about the POLICY ALONE, with a takeover recorded next to it."""
        result, tele = trial.result, trial.tele
        assert result is not None
        helped = trial.takeover is not None
        vision_ok = trial.policy_vision_ok if helped else trial.vision_ok
        human = None if helped else trial.human  # after a takeover the y/n is about the takeover
        success = False if helped else ((human == "y") if human in ("y", "n") else bool(vision_ok))
        measured = trial.measured if trial.measured is not None else self._measure(tele)
        duration = tele.get("wall_s") or result.wall_s
        record = EpisodeRecord(
            mode="policy",
            backend="real",
            success=success,
            wall_s=float(duration or 0.0),
            motion_s=float(tele.get("motion_s") or 0.0),
            version=f"v{trial.version}",
            seed=trial.index,
            placement=f"trial{trial.index}",
            refusals=list(result.refusals),
            recoveries=int(tele.get("recoveries") or 0),
            error=trial.error,
            supervisor=self._takeover_record(trial),
        )
        return TrialSummary(
            version=trial.version,
            index=trial.index,
            budget=trial.budget,
            success=success,
            human=human if human in ("y", "n") else None,
            vision_ok=vision_ok,
            vl_success=vl_ok,
            vl_reason=vl_reason,
            self_verdict=result.returned,
            duration_s=float(duration) if duration else None,
            track_err_deg=measured["track_err_deg"],
            xy_offset_cm=measured["xy_offset_cm"],
            gripper_at_grasp=measured["gripper_at_grasp"],
            recoveries=int(tele.get("recoveries") or 0),
            segments=dict(result.marks or tele.get("marks") or {}),
            error=trial.error,
            traceback_tail=result.traceback_tail,
            before_png=self._png(trial.before),
            after_png=self._png(trial.after),
            record=record,
        )

    def _measure(self, tele: dict[str, Any]) -> dict[str, Any]:
        """What the backend measured so far in this trial."""
        track = _getattr(_getattr(self.backend, "safety", None), "max_track_err_deg", None)
        grasp = tele.get("grasp_opening")  # 0.0 means the jaws closed on nothing: keep it
        if grasp is None:
            grasp = _getattr(self.backend, "gripper_at_grasp", None)
        return {
            "track_err_deg": float(track) if track is not None else None,
            "xy_offset_cm": _getattr(self.backend, "xy_offset_cm", None),
            "gripper_at_grasp": grasp,
        }

    # ------------------------------------------------------------------------------- the supervisor
    def _offer_takeover(
        self, trial: _Trial, trigger: Trigger, skills: Any, out_of_time: SafetyStop | None = None
    ) -> None:
        """The policy could not finish and the arm holds where it is. Ask the operator, and let the
        supervisor continue only after the key `s`. Every other answer, and no answer, is no supervisor.

        out_of_time: the latched stop of a policy that ran into the episode clock. Only `s` clears it;
        any other answer ends the run as after every safety stop (the arm stays held)."""
        assert self.supervisor is not None and trial.result is not None
        stuck = out_of_time is not None
        reason = describe(trial.result, trigger)
        keys = ["s", "n", "q", *(["y"] if trigger == "wrong_result" else [])]
        self._end_if_stopped(clock_ran_out=stuck)  # a press after the policy's last tick
        key = self.ask([*keys, "space", "esc"], self._question(trigger, reason, stuck))
        if key in ("space", "esc"):  # the e-stop, also where its keys cannot be polled (off Windows)
            self._hold()
            raise self._trip("E-STOP pressed at the supervisor question: the pose is held", "estop")
        self._end_if_stopped(clock_ran_out=stuck)  # a press while the question was on the screen
        if key == "s":
            self._take_over(trial, trigger, reason, skills, stuck=stuck)
            return
        if key == "n" or (key == "y" and trigger == "wrong_result"):
            trial.human = key
        if out_of_time is not None:
            trial.ends = out_of_time
        elif key == "q":
            trial.ends = OperatorQuit("the operator ended the run")

    def _question(self, trigger: str, reason: str, stuck: bool) -> str:
        assert self.supervisor is not None
        speed = min(float(self.backend.speed_scale), SUPERVISOR_SPEED_SCALE)
        lines = [
            f"The policy did not finish: {reason}. The arm holds where it is.",
            f"[s] = let the supervisor try: {self.supervisor.name} continues from here "
            f"(at most {self.supervisor_turns} turns and {self.supervisor_s:.0f} s, speed scale {speed:g})",
        ]
        if trigger == "wrong_result":
            lines.append("[y] = the cube IS in the bowl: count it as a success")
        if stuck:
            lines.append("[n] or [q] = count it as failed and end the run (the arm stays held where it is)")
        else:
            lines.append("[n] = count it as failed and go on")
            lines.append("[q] = count it as failed and end the run")
        lines.append(
            "The supervisor's code has NOT been through the simulator: keep a hand on the power switch. "
            "[space] or [esc] is the e-stop, now and during the takeover."
        )
        return "\n".join(lines)

    def _take_over(self, trial: _Trial, trigger: Trigger, reason: str, previous: Any, *, stuck: bool) -> None:
        """One takeover, from where the arm is. A supervisor that crashes is a failed rescue and the trial
        goes on; a stop of the arm ends the run."""
        assert self.supervisor is not None and trial.result is not None
        trial.trigger, trial.reason = trigger, reason
        trial.measured = self._measure(trial.tele)
        trial.policy_vision_ok, trial.vision_ok = trial.vision_ok, None
        trial.takeover = SupervisorResult(ok=False, stopped_by="interrupted")  # until it comes back
        if stuck:
            self._clear_the_episode_clock()
        with self._takeover_limits():
            try:
                skills = _continue_from(self.make_skills(self.backend), previous)
                case = SupervisorCase(
                    task_text=self.task_text,
                    policy_src=trial.policy_src,
                    trigger=trigger,
                    reason=reason,
                    result=trial.result,
                    skills=skills,
                    backend=self.backend,
                    make_host=self.make_host,
                    succeeded=lambda: self._task_done(skills),
                    episode=trial.index,
                    max_turns=self.supervisor_turns,
                    max_s=self.supervisor_s,
                    bus=self.bus,
                )
                trial.takeover = supervise(self.supervisor, case)
            except SafetyStop:
                raise
            except Exception as exc:  # the takeover could not even start
                trial.takeover = SupervisorResult(
                    ok=False, stopped_by="crash", diagnosis=f"{type(exc).__name__}: {exc}"
                )
        # Before the bowl check or HOME moves the arm: did somebody or something stop it? Whatever the
        # supervisor made of that (Skills.execute() only returns False), it ends the run.
        stop = stop_due(self.backend)
        if stop is None and trial.takeover.safety_stop:
            stop = SafetyStop(trial.takeover.diagnosis or "safety stop during the supervisor's takeover")
        if stop is not None:
            trial.takeover = replace(trial.takeover, ok=False, safety_stop=True, stopped_by="safety stop")
            self._hold()
            raise stop

    def _task_done(self, skills: Any) -> bool:
        """The environment's verdict during a takeover. Looking costs a move to CHECK, which opens the
        gripper and turns the camera away from what the supervisor is looking at, so the arm only goes
        there when the answer can be yes: nothing is held, and something was let go over the bowl or the
        supervisor sent the arm home (its sign that it is finished)."""
        holding = _getattr(skills, "is_holding", None)
        if callable(holding) and holding():
            return False
        let_go, at_pose = _getattr(self.backend, "released_over_bowl"), _getattr(self.backend, "at_pose")
        if callable(let_go) and callable(at_pose):
            if not (let_go() or at_pose("home") or at_pose("check")):
                return False
        return bool(skills.cube_in_bowl())

    def _clear_the_episode_clock(self) -> None:
        """The policy ran out of time and the operator pressed `s`: hold, then clear that ONE latch. An
        e-stop press or a Ctrl-C that came meanwhile stays counted and stops the arm at its next tick."""
        try:
            self.backend.hold()
            self.backend.clear_stop(only="timeout")
        except SafetyStop:
            raise
        except Exception as exc:  # the arm did not answer: nobody continues on a guess
            raise self._trip(f"serial: {type(exc).__name__}: {exc}", "serial") from exc

    @contextmanager
    def _takeover_limits(self) -> Iterator[None]:
        """At most half speed, and an episode clock of the supervisor's own: its time limit plus a margin.
        Both are what they were afterwards, however the takeover ends."""
        backend, safety = self.backend, self.backend.safety
        speed, config = backend.speed_scale, safety.config
        try:
            backend.speed_scale = min(speed, SUPERVISOR_SPEED_SCALE)
            safety.config = replace(config, episode_timeout_s=self.supervisor_s + SUPERVISOR_MARGIN_S)
            safety.start_episode()
            yield
        finally:
            safety.end_episode()
            safety.config = config
            backend.speed_scale = speed

    def _takeover_record(self, trial: _Trial) -> dict[str, Any] | None:
        """EpisodeRecord.supervisor. `ok` is the operator's verdict when there is one, else the bowl check
        after the takeover, else what the environment said when the supervisor ended."""
        if trial.takeover is None:
            return None
        ok = trial.takeover.ok
        if trial.human in ("y", "n"):
            ok = trial.human == "y"
        elif trial.vision_ok is not None:
            ok = trial.vision_ok
        return {
            **trial.takeover.to_dict(),
            "ok": bool(ok),
            "trigger": trial.trigger,
            "reason": trial.reason,
            "operator": trial.human if trial.human in ("y", "n") else None,
        }

    def _log_takeover(self, trial: _Trial) -> None:
        """One line per takeover, also when a stop or Ctrl-C ended it."""
        record = self._takeover_record(trial)
        if record is None or self.on_takeover is None:
            return
        try:
            self.on_takeover({**record, "version": f"v{trial.version}", "trial": trial.index})
        except Exception:  # a full disk must not turn a safety stop into a crash
            pass

    def _end_if_stopped(self, *, clock_ran_out: bool = False) -> None:
        """Between two moves: end the run when somebody or something stopped the arm."""
        stop = stop_due(self.backend, ignore="timeout" if clock_ran_out else None)
        if stop is not None:
            self._hold()
            raise stop

    def _hold(self) -> None:
        hold = _getattr(self.backend, "hold")
        if callable(hold):
            try:
                hold()
            except Exception:  # the arm stands still already; the stop itself is what matters
                pass

    def _trip(self, message: str, reason: str) -> SafetyStop:
        trip = _getattr(_getattr(self.backend, "safety", None), "trip", None)
        return trip(message, reason) if callable(trip) else SafetyStop(message)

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
        child starting, a plan being computed, the camera settling, a supervisor's model thinking)
        would go unseen and the next move would start. The watcher only counts the press; the control
        thread trips on it at its next tick, before anything is sent to the arm."""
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

    def _operator_verdict(self, trial: _Trial, vl_ok: bool | None, vl_reason: str | None) -> str | None:
        hint = {True: "yes", False: "no", None: "unknown"}
        question = (
            "Did the cube end up in the bowl?"
            if trial.takeover is None
            else "Did the supervisor get the cube into the bowl? (The policy alone counts as failed.)"
        )
        message = (
            f"{question}  y = yes, n = no, Enter = accept the camera's verdict "
            f"(bowl check: {hint[trial.vision_ok]}; vision model: {hint[vl_ok]}"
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


def stop_due(backend: Any, *, ignore: str | None = None) -> SafetyStop | None:
    """The stop that has to end the run although no control tick runs now: a latched stop (unless its reason
    is `ignore`), a press of the e-stop keys (the watcher counts it) or Ctrl-C. None: nobody stopped the arm."""
    safety = _getattr(backend, "safety", None)
    latched = _getattr(safety, "stopped", None)
    if isinstance(latched, SafetyStop) and (ignore is None or getattr(latched, "reason", "") != ignore):
        return latched
    poll, trip = _getattr(safety, "poll_estop", None), _getattr(safety, "trip", None)
    if callable(poll) and callable(trip):
        if poll() >= 1:
            return trip("E-STOP pressed: the pose is held", "estop")
        if _getattr(safety, "interrupted", False):
            return trip("Ctrl-C", "sigint")
    return None


class StoppableLLM:
    """The LLM client of a supervisor on the real arm. While the model thinks (a minute and more) no control
    tick runs. The call runs in a thread of its own and is given up as soon as somebody stops the arm: the run
    ends at once instead of after the answer, and the answer is never used."""

    def __init__(self, llm: Any, backend: Any) -> None:
        self._llm = llm
        self._backend = backend

    def __getattr__(self, name: str) -> Any:
        return getattr(self._llm, name)

    def chat(self, *args: Any, **kwargs: Any) -> Any:
        box: queue.Queue[tuple[Any, BaseException | None]] = queue.Queue(1)

        def work() -> None:
            try:
                box.put((self._llm.chat(*args, **kwargs), None))
            except BaseException as exc:  # noqa: BLE001 - handed to the caller
                box.put((None, exc))

        self._give_up_if_stopped()
        threading.Thread(target=work, name="caap-supervisor-chat", daemon=True).start()
        while True:
            try:
                answer, error = box.get(timeout=0.05)
                break
            except queue.Empty:
                self._give_up_if_stopped()
        self._give_up_if_stopped()  # a press that came with the answer
        if error is not None:
            raise error
        return answer

    def _give_up_if_stopped(self) -> None:
        stop = stop_due(self._backend)
        if stop is not None:
            raise stop


def _continue_from(fresh: Any, previous: Any) -> Any:
    """The fresh Skills of a takeover keeps squeezing what the policy was holding (its own first command would
    be the observed opening, which lets go). Without caap.supervisor the fresh one is used as it is."""
    try:
        from caap.supervisor import continue_from
    except ImportError:
        return fresh
    return continue_from(fresh, previous)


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
