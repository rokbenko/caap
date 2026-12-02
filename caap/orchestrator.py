"""The synthesis loop: an LLM writes a policy as code, the sandbox checks it, MuJoCo tests it, the
real arm tests it, and the LLM revises it. The finished policy runs with zero LLM calls.

    1. correctness  write -> static check (repair) -> N sim seeds -> feedback -> revise, until it passes
    2. real         trials on the arm; a failing trial sends the camera verdict and numbers back; every
                    revision must re-pass sim before the next arm trial
    3. speed        a candidate is accepted only if it holds the sim threshold AND is faster, and the
                    final version must survive the arm (else it is reverted)

Nothing here prints: everything is published as events (caap/events.py). The LLM, the sim runner,
the real runner and the prompts are injected, so the whole loop is tested without a robot or a key."""

from __future__ import annotations

import difflib
import json
import math
import time
import traceback
from dataclasses import asdict, dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any, Callable

from caap import gate
from caap import notes as notes_mod
from caap.events import (
    CodeProposed,
    EventBus,
    Notice,
    PhaseStarted,
    RealTrial,
    RunFinished,
    RunStarted,
    SimStarted,
    SimSummary,
    SpeedCandidate,
    StaticCheck,
)
from caap.loop_types import (
    BudgetInfo,
    OperatorQuit,
    RealRunner,
    RunResult,
    SeedOutcome,
    SimRunner,
    SuiteSummary,
    TrialSummary,
)
from caap.params import apply_params, read_params
from caap.records import append_jsonl
from caap.sandbox import check_ast
from caap.types import LLMClient, SafetyStop

SPEED_MARGIN = 0.98  # a speed candidate must beat the best time by at least 2%
MAX_SIM_REPAIRS_AFTER_REAL = 3  # tries to re-pass sim after a failed real trial
PARAMS_FALLBACK_ITERS = 3


def _more_reliable(a: "Version", b: "Version") -> bool:
    """`a` beats `b`: more seeds passed, or the same number and a faster median time."""
    if a.success != b.success:
        return a.success > b.success
    ta = a.time_s if a.time_s is not None else math.inf
    tb = b.time_s if b.time_s is not None else math.inf
    return ta < tb


class _Stop(Exception):
    """Raised to leave the loop early; `reason` becomes RunResult.stopped_by."""

    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


@dataclass
class LoopOptions:
    task_name: str
    task_text: str
    phases: tuple[str, ...] = ("correctness", "real", "speed")
    seeds: int = 10
    max_iters: int = 8
    real_trials: int = 5
    speed_iters: int = 2
    sim_pass_fraction: float = 0.9  # correctness gate: ceil(0.9 * seeds), 9 of 10
    speed_pass_fraction: float = 1.0  # speed gate: every seed, or as many as the base version passed
    polish_iters: int = 2  # after the first version that passes, tries to reach every seed
    stop_after_real_successes: int = 2
    max_static_repairs: int = 2
    max_llm_failures: int = 3
    budget_usd: float = 10.0
    deadline: datetime | None = None
    sim_only: bool = False
    params_only: bool = False
    seed_source: str | None = None  # the policy whose PARAMS get edited in params-only mode
    vmax_deg_s: float = 120.0
    speed_scale: float | None = None  # shown in the header; the real stack enforces it
    floor_s: float | None = None  # physical floor at vmax, when the kinematics can tell
    coder_role: str = "coder"
    coder_label: str = ""
    judge_label: str = ""
    provider_label: str = ""
    use_notes: bool = True
    task_facts: str = ""  # measured scene facts for the system prompt (cube size, bowl position ...)

    @property
    def sim_pass(self) -> int:
        return max(1, math.ceil(self.sim_pass_fraction * self.seeds - 1e-9))

    @property
    def speed_pass(self) -> int:
        return max(1, math.ceil(self.speed_pass_fraction * self.seeds - 1e-9))


@dataclass
class LoopDeps:
    llm: LLMClient
    sim: SimRunner
    run_dir: Path
    bus: EventBus
    prompts: Any  # caap.prompts or a test double
    real: RealRunner | None = None
    notes_path: Path | None = None
    now: Callable[[], datetime] = datetime.now
    clock: Callable[[], float] = time.monotonic
    sleep: Callable[[float], None] = time.sleep


@dataclass
class Version:
    n: int
    src: str
    text: str  # the model's whole reply: the assistant turn that produced it
    phase: str
    changes: list[str] = field(default_factory=list)
    lessons: list[str] = field(default_factory=list)
    diff: str = ""
    suite: SuiteSummary | None = None
    trials: list[TrialSummary] = field(default_factory=list)
    real_ok: int = 0

    @property
    def time_s(self) -> float | None:
        return self.suite.median_time_s if self.suite else None

    @property
    def success(self) -> int:
        return self.suite.success if self.suite else 0


@dataclass
class _Candidate:
    src: str
    text: str
    changes: list[str]
    lessons: list[str]


def parse_deadline(text: str | None, now: datetime) -> datetime | None:
    """'14:00' -> today at 14:00 local time. None or '' -> no deadline."""
    if not text:
        return None
    hh, _, mm = text.strip().partition(":")
    return now.replace(hour=int(hh), minute=int(mm or 0), second=0, microsecond=0)


def run_loop(opt: LoopOptions, deps: LoopDeps) -> RunResult:
    return _Loop(opt, deps).run()


class _Loop:
    def __init__(self, opt: LoopOptions, deps: LoopDeps) -> None:
        self.opt = opt
        self.deps = deps
        self.bus = deps.bus
        self.prompts = deps.prompts
        self.run_dir = Path(deps.run_dir)
        self.run_dir.mkdir(parents=True, exist_ok=True)
        self.t0 = deps.clock()
        self.versions: dict[int, Version] = {}
        self.version = 0
        self.best: Version | None = None
        self.real_validated: Version | None = None
        self.first_time_s: float | None = None
        self.history: list[tuple[str, str]] = []  # (assistant text, user feedback)
        self.sim_runs = 0
        self.real_run = 0
        self.llm_failures = 0
        self.llm_calls = 0
        self.stopped_by = ""
        self._phase_no = 0
        self._phase_total = 0

    # ------------------------------------------------------------------------------------ entry
    def run(self) -> RunResult:
        opt = self.opt
        phases = [
            p for p in opt.phases if not (p == "real" and (opt.sim_only or self.deps.real is None))
        ]
        self._phase_total = len(phases)
        self.bus.publish(
            RunStarted(
                task=opt.task_name,
                task_text=opt.task_text,
                coder=opt.coder_label,
                judge=opt.judge_label,
                provider=opt.provider_label,
                budgets={
                    "max_iters": opt.max_iters,
                    "real_trials": opt.real_trials,
                    "speed_iters": opt.speed_iters,
                    "seeds": opt.seeds,
                    "budget_usd": opt.budget_usd,
                    "deadline": opt.deadline.strftime("%H:%M") if opt.deadline else None,
                    "speed_scale": opt.speed_scale,
                },
                sim_only=opt.sim_only,
                run_dir=str(self.run_dir),
            )
        )
        passed = False
        try:
            if "correctness" in phases:
                passed = self._correctness_params() if opt.params_only else self._correctness()
                if not passed and not opt.params_only and self._best_partial() is not None:
                    self._notice("warn", "no version passed; falling back to PARAMS-only tuning")
                    passed = self._params_loop(
                        self._best_partial().src, PARAMS_FALLBACK_ITERS, "correctness"  # type: ignore[union-attr]
                    )
            if passed and "real" in phases:
                self._real_phase()
                self._keep_arm_validated()  # the speed phase starts from a version that worked there
            if passed and "speed" in phases:
                self._speed_phase()
        except _Stop as stop:
            self.stopped_by = stop.reason
            self._notice("warn", f"stopped: {stop.reason}")
        except OperatorQuit as quit_:
            self.stopped_by = "operator"
            self._notice("warn", str(quit_) or "the operator ended the run")
        except SafetyStop as exc:
            self.stopped_by = "estop"
            self._notice("error", f"safety stop: {exc}")
        except KeyboardInterrupt:
            # Ctrl-C at an operator prompt or in an LLM call: finish the books (final policy, summary,
            # RunFinished), then let the session see it: it holds the arm, rests it and exits 130.
            self.stopped_by = "interrupted"
            self._notice("warn", "interrupted (Ctrl-C)")
            self._keep_arm_validated()
            self._finish(passed and self.best is not None)
            raise
        except Exception as exc:  # a bug or a dead port must not lose the policy or the summary
            self.stopped_by = "error"
            self._notice("error", f"the loop failed: {type(exc).__name__}: {exc} (traceback in crash.txt)")
            try:
                (self.run_dir / "crash.txt").write_text(traceback.format_exc(), encoding="utf-8", newline="\n")
            except OSError:
                pass
        self._keep_arm_validated()
        return self._finish(passed and self.best is not None)

    # ------------------------------------------------------------------------------ correctness
    def _correctness(self) -> bool:
        """Write and revise until a version passes the gate (9 of 10), then polish: a few more tries to
        pass EVERY seed, because the arm and the speed phase both build on this version. The version
        that passes on the most seeds (then the fastest) stands."""
        self._phase("correctness")
        passed: Version | None = None
        polish_left = max(0, self.opt.polish_iters)
        try:
            for it in range(1, self.opt.max_iters + 1):
                self._check_stop()
                cand = self._propose("correctness", it, images=self._keyframes())
                if cand is None:
                    continue
                ver = self._test(cand, "correctness")
                if ver.success >= self.opt.sim_pass:
                    if passed is None:
                        self.first_time_s = ver.time_s  # the first version that passed: the report's "before"
                    if passed is None or _more_reliable(ver, passed):
                        passed = ver
                        self.best = ver
                    if passed.success >= self.opt.seeds or polish_left <= 0:
                        break
                    polish_left -= 1
                elif passed is not None:
                    polish_left -= 1
                    if polish_left < 0 or it >= self.opt.max_iters:
                        break
                    # the extra try got worse: revise the version that stands, with ITS failures
                    ver = passed
                fb = self.prompts.sim_feedback(
                    ver.n, ver.suite, self._budget(it), best_s=self._best_time(), floor_s=self._floor()
                )
                self._remember(ver, fb)
        except _Stop:
            if passed is None:
                raise
            # budget, deadline or a failing model during the polish: the version that passed stands
            self._notice("warn", f"stopped while polishing: v{passed.n} ({passed.success}/{self.opt.seeds}) stands")
        return passed is not None

    def _correctness_params(self) -> bool:
        if not self.opt.seed_source:
            raise ValueError("params-only mode needs LoopOptions.seed_source")
        self._phase("correctness")
        return self._params_loop(self.opt.seed_source, self.opt.max_iters, "correctness")

    def _params_loop(self, base_src: str, iterations: int, phase: str) -> bool:
        """The model edits only PARAMS (JSON); the logic is frozen."""
        src = base_src
        ver = self._test(_Candidate(src, "seed policy, unchanged", ["start from the seed policy"], []), phase)
        for it in range(1, iterations + 1):
            if ver.success >= self.opt.sim_pass:
                self.best = ver
                self.first_time_s = self.first_time_s or ver.time_s
                return True
            self._check_stop()
            fb = self.prompts.sim_feedback(
                ver.n, ver.suite, self._budget(it), best_s=self._best_time(), floor_s=self._floor()
            )
            params = read_params(src)
            if hasattr(self.prompts, "params_only_prompt"):
                prompt = self.prompts.params_only_prompt(
                    self.opt.task_text,
                    params,
                    fb,
                    phase=phase,
                    notes_md=notes_mod.load_notes(self.deps.notes_path) if self.opt.use_notes else "",
                )
            else:
                prompt = _params_prompt(self.opt.task_text, params, fb)
            text = self._chat([{"role": "user", "content": prompt}], [], "code")
            try:
                from caap.llm import parse_json_block

                data = parse_json_block(text)
                updates = data.get("PARAMS", data) if isinstance(data, dict) else {}
                new_src, problems = apply_params(src, updates)
            except Exception as exc:
                self._notice("warn", f"PARAMS answer unusable: {exc}")
                continue
            if problems:
                self._notice("warn", "PARAMS problems: " + "; ".join(problems))
            if new_src == src:
                continue
            src = new_src
            ver = self._test(
                _Candidate(src, text, [f"PARAMS edit {it}"], []),
                phase,
            )
        if ver.success >= self.opt.sim_pass:
            self.best = ver
            self.first_time_s = self.first_time_s or ver.time_s
            return True
        return False

    # -------------------------------------------------------------------------------------- real
    def _real_phase(self) -> None:
        assert self.best is not None and self.deps.real is not None
        self._phase("real")
        streak = 0
        for idx in range(1, self.opt.real_trials + 1):
            self._check_stop()
            ver = self.best
            trial = self._run_trial(ver, idx)
            if trial.success:
                streak += 1
                self.real_validated = ver
                if streak >= self.opt.stop_after_real_successes:
                    return
                continue
            streak = 0
            if idx >= self.opt.real_trials:
                return
            fb = self.prompts.real_feedback(
                ver.n,
                trial,
                self._budget(idx),
                sim=ver.suite,
                best_s=self._best_time(),
                floor_s=self._floor(),
            )
            self._remember(ver, fb)
            images = [img for img in (trial.before_png, trial.after_png) if img]
            if not self._revise_until_sim_passes("real", idx, images):
                self._notice("warn", f"could not re-pass sim after a failed trial; keeping v{ver.n}")
                return

    def _run_trial(self, ver: Version, idx: int) -> TrialSummary:
        assert self.deps.real is not None
        trial = self.deps.real.run_trial(ver.src, version=ver.n, index=idx, budget=self.opt.real_trials)
        self.real_run += 1
        ver.trials.append(trial)
        if trial.success:
            ver.real_ok += 1
        if trial.record is not None:
            append_jsonl(self.run_dir / "episodes.jsonl", trial.record)
        self.bus.publish(
            RealTrial(
                version=ver.n,
                index=idx,
                budget=self.opt.real_trials,
                success=trial.success,
                human=trial.human,
                vision_ok=trial.vision_ok,
                duration_s=trial.duration_s,
                track_err_deg=trial.track_err_deg,
                xy_offset_cm=trial.xy_offset_cm,
                recoveries=trial.recoveries,
                segments=dict(trial.segments),
            )
        )
        return trial

    def _revise_until_sim_passes(self, phase: str, iteration: int, images: list[bytes]) -> bool:
        for attempt in range(MAX_SIM_REPAIRS_AFTER_REAL):
            self._check_stop()
            cand = self._propose(phase, iteration, images=images if attempt == 0 else self._keyframes())
            if cand is None:
                continue
            ver = self._test(cand, phase)
            if ver.success >= self.opt.sim_pass:
                self.best = ver
                return True
            fb = self.prompts.sim_feedback(
                ver.n, ver.suite, self._budget(iteration), best_s=self._best_time(), floor_s=self._floor()
            )
            self._remember(ver, fb)
        return False

    # ------------------------------------------------------------------------------------ speed
    def _speed_phase(self) -> None:
        assert self.best is not None
        if self.best.time_s is None:
            self._notice("warn", "no sim time for the best version; skipping the speed phase")
            return
        self._phase("speed")
        feedback_pending = True
        for it in range(1, self.opt.speed_iters + 1):
            self._check_stop()
            base = self.best
            best_time = base.time_s or 0.0
            if feedback_pending:
                fb = self.prompts.speed_feedback(
                    best_time,
                    self._floor(),
                    base.success,
                    self.opt.seeds,
                    base.real_ok,
                    len(base.trials),
                    self.opt.vmax_deg_s * self._scale(),  # the cap plan() enforces in this run
                    self._budget(it),
                )
                self._remember(base, fb)
            cand = self._propose("speed", it, images=[])
            if cand is None:
                feedback_pending = False
                continue
            ver = self._test(cand, "speed")
            t = ver.time_s
            # as reliable as the version it replaces: every seed when that one passed every seed, else
            # at least what it passed (and never below the correctness gate)
            required = max(self.opt.sim_pass, min(self.opt.speed_pass, base.success))
            passes = ver.success >= required
            faster = t is not None and t < best_time * SPEED_MARGIN
            if passes and faster:
                self.bus.publish(SpeedCandidate(version=ver.n, time_s=float(t), accepted=True))
                self.best = ver
                feedback_pending = True
                continue
            reason = (
                f"sim {ver.success}/{self.opt.seeds} is below the {required} required"
                if not passes
                else f"{t:.2f} s is not faster than {best_time:.2f} s"
            )
            self.bus.publish(SpeedCandidate(version=ver.n, time_s=float(t or 0.0), accepted=False, reason=reason))
            self._remember(ver, self.prompts.rejection_feedback(reason, self._budget(it)))
            feedback_pending = False
        self._confirm_on_arm()

    def _confirm_on_arm(self) -> None:
        """The final version must have survived the arm; if it did not, revert to the last that did."""
        if self.opt.sim_only or self.deps.real is None or self.best is None:
            return
        if self.real_validated is None or self.best is self.real_validated or self.best.real_ok:
            return
        ok = False
        for idx in range(1, 3):
            self._check_stop()
            trial = self._run_trial(self.best, idx)
            if trial.success:
                ok = True
                self.real_validated = self.best
                break
        if not ok:
            self._notice(
                "warn",
                f"the faster v{self.best.n} failed on the arm; reverting to v{self.real_validated.n}",
            )
            self.bus.publish(
                SpeedCandidate(
                    version=self.best.n,
                    time_s=float(self.best.time_s or 0.0),
                    accepted=False,
                    reason="failed on the real arm",
                )
            )
            self.best = self.real_validated

    def _keep_arm_validated(self) -> None:
        """However the loop ended, the final policy is one that survived the arm whenever any version
        did. A version the arm never confirmed (the run stopped before or during its trials, or it
        failed them) gives way to the last version that succeeded there."""
        if self.opt.sim_only or self.deps.real is None or self.best is None:
            return
        kept = self.real_validated
        if kept is None or self.best is kept or self.best.real_ok:
            return
        dropped = self.best
        self._notice("warn", f"v{dropped.n} did not survive the arm; going on with v{kept.n}, which did")
        if dropped.phase == "speed":
            self.bus.publish(
                SpeedCandidate(
                    version=dropped.n,
                    time_s=float(dropped.time_s or 0.0),
                    accepted=False,
                    reason="not confirmed on the real arm",
                )
            )
        self.best = kept

    # --------------------------------------------------------------------------- propose and test
    def _propose(self, phase: str, iteration: int, *, images: list[bytes]) -> _Candidate | None:
        """Ask the model for a policy until it passes the static check (up to max_static_repairs
        repairs, which do not consume a version). None when it never does."""
        repairs = 0
        imgs = list(images)
        while True:
            self._check_stop()
            text = self._chat(self._messages(phase), imgs, "code")
            code, changes, lessons = self.prompts.extract_policy(text)
            errors = (
                check_ast(code, "policy")
                if code and code.strip()
                else ["no python code block found: reply with CHANGES:, LESSONS: and ONE fenced python block"]
            )
            self.bus.publish(StaticCheck(version=self.version + 1, ok=not errors, errors=list(errors)))
            if not errors:
                return _Candidate(code, text, list(changes), list(lessons))
            repairs += 1
            self.history.append((text, self.prompts.static_feedback(list(errors), self._budget(iteration))))
            imgs = []
            if repairs > self.opt.max_static_repairs:
                self._notice("warn", f"static check still failing after {repairs - 1} repairs")
                return None

    def _test(self, cand: _Candidate, phase: str) -> Version:
        self.version += 1
        n = self.version
        previous = self.versions.get(n - 1)
        diff = ""
        if previous is not None:
            diff = "".join(
                difflib.unified_diff(
                    previous.src.splitlines(True),
                    cand.src.splitlines(True),
                    f"policy_v{previous.n}.py",
                    f"policy_v{n}.py",
                )
            )
        path = self.run_dir / f"policy_v{n}.py"
        path.write_text(cand.src, encoding="utf-8", newline="\n")
        ver = Version(n, cand.src, cand.text, phase, list(cand.changes), list(cand.lessons), diff)
        self.versions[n] = ver
        self.bus.publish(
            CodeProposed(version=n, changes=ver.changes, lessons=ver.lessons, diff=diff, path=str(path))
        )
        if self.opt.use_notes and cand.lessons:
            try:
                notes_mod.add_lessons(cand.lessons, self.deps.notes_path)
            except OSError:
                pass
        self.bus.publish(SimStarted(version=n, seeds=self.opt.seeds))
        try:
            suite = self.deps.sim.run_suite(cand.src, seeds=self.opt.seeds, version=n)
        except Exception as exc:  # a sim bug is feedback for us, not a reason to end the run
            self._notice("error", f"sim runner failed: {type(exc).__name__}: {exc}")
            suite = SuiteSummary(
                version=n,
                success=0,
                total=self.opt.seeds,
                failures=[SeedOutcome(seed=-1, ok=False, error=f"{type(exc).__name__}: {exc}")],
            )
        self.sim_runs += 1
        ver.suite = suite
        for rec in suite.records:
            append_jsonl(self.run_dir / "episodes.jsonl", rec)
        if suite.total and suite.success >= math.ceil(0.9 * suite.total - 1e-9):
            gate.mark_validated(
                cand.src,
                success=suite.success,
                total=suite.total,
                median_time_s=suite.median_time_s,
                source=str(path),
            )
        self.bus.publish(
            SimSummary(
                version=n,
                success=suite.success,
                total=suite.total,
                median_time_s=suite.median_time_s,
                refusals=dict(suite.refusals),
                failures=[_failure_line(o) for o in suite.failures[:5]],
            )
        )
        return ver

    # -------------------------------------------------------------------------------------- llm
    def _messages(self, phase: str) -> list[dict[str, Any]]:
        extra = {"task_facts": self.opt.task_facts} if self.opt.task_facts else {}
        system = self.prompts.coder_system(
            task_text=self.opt.task_text,
            phase=phase,
            best_s=self._best_time(),
            floor_s=self._floor(),
            notes_md=notes_mod.load_notes(self.deps.notes_path) if self.opt.use_notes else "",
            **extra,
        )
        first = (
            self.prompts.first_request(self.opt.task_text)
            if hasattr(self.prompts, "first_request")
            else f"Task: {self.opt.task_text}\nWrite the first version of the policy."
        )
        messages: list[dict[str, Any]] = [
            {"role": "system", "content": system},
            {"role": "user", "content": first},
        ]
        for assistant, user in self.history[-2:]:  # context hygiene: system, task, last 2 exchanges
            messages.append({"role": "assistant", "content": assistant})
            messages.append({"role": "user", "content": user})
        return messages

    def _chat(self, messages: list[dict[str, Any]], images: list[bytes], purpose: str) -> str:
        while True:
            self._check_stop()
            try:
                result = self.deps.llm.chat(
                    self.opt.coder_role, messages, images=images, purpose=purpose
                )
            except SafetyStop:
                raise
            except Exception as exc:  # the LLM layer already retried and walked its fallback chain
                self.llm_failures += 1
                self._notice("error", f"LLM call failed ({self.llm_failures}/{self.opt.max_llm_failures}): {exc}")
                if self.llm_failures >= self.opt.max_llm_failures:
                    raise _Stop("llm") from exc
                self.deps.sleep(2.0)
                continue
            self.llm_failures = 0
            self.llm_calls += 1
            return result.text

    # --------------------------------------------------------------------------------- bookkeeping
    def _remember(self, ver: Version, feedback: str) -> None:
        self.history.append((ver.text, feedback))
        payload = {
            "version": ver.n,
            "phase": ver.phase,
            "feedback": feedback,
            "sim": {
                "success": ver.success,
                "total": ver.suite.total if ver.suite else 0,
                "median_time_s": ver.time_s,
                "refusals": ver.suite.refusals if ver.suite else {},
            },
        }
        (self.run_dir / f"feedback_v{ver.n}.json").write_text(
            json.dumps(payload, indent=2), encoding="utf-8", newline="\n"
        )

    def _keyframes(self) -> list[bytes]:
        latest = self.versions.get(self.version)
        if latest and latest.suite and latest.suite.keyframe_png:
            return [latest.suite.keyframe_png]
        return []

    def _best_partial(self) -> Version | None:
        scored = [v for v in self.versions.values() if v.suite is not None]
        return max(scored, key=lambda v: v.success, default=None)

    def _scale(self) -> float:
        scale = self.opt.speed_scale
        return float(scale) if isinstance(scale, (int, float)) and 0.0 < scale <= 1.0 else 1.0

    def _floor(self) -> float | None:
        """Physical floor at the speed this run enforces. The option, or what the sim runner measured
        last, is the floor at vmax (speed scale 1.0); plan() refuses anything above vmax * speed
        scale, so the floor the model can reach is that much longer."""
        value = self.opt.floor_s
        if value is None:
            value = getattr(self.deps.sim, "last_floor_s", None)
        if not isinstance(value, (int, float)) or value <= 0:
            return None
        return round(float(value) / self._scale(), 2)

    def _best_time(self) -> float | None:
        return self.best.time_s if self.best else None

    def _spent(self) -> float:
        llm = self.deps.llm
        totals = getattr(llm, "totals", None)
        if callable(totals):
            return float(totals().get("usd", 0.0))
        usd = getattr(llm, "usd_total", 0.0)
        return float(usd() if callable(usd) else usd)

    def _budget(self, iteration: int) -> BudgetInfo:
        minutes = None
        if self.opt.deadline is not None:
            minutes = max(0.0, (self.opt.deadline - self.deps.now()).total_seconds() / 60.0)
        return BudgetInfo(
            iteration=iteration,
            max_iters=self.opt.max_iters,
            real_trials_left=max(0, self.opt.real_trials - self.real_run),
            minutes_left=minutes,
            usd_spent=self._spent(),
            usd_budget=self.opt.budget_usd,
        )

    def _check_stop(self) -> None:
        if self.opt.deadline is not None and self.deps.now() >= self.opt.deadline:
            raise _Stop("deadline")
        if self._spent() >= self.opt.budget_usd:
            raise _Stop("budget")

    def _phase(self, name: str) -> None:
        self._phase_no += 1
        self.bus.publish(PhaseStarted(name=name, index=self._phase_no, total=self._phase_total))

    def _notice(self, level: str, message: str) -> None:
        self.bus.publish(Notice(level=level, message=message))  # type: ignore[arg-type]

    # ---------------------------------------------------------------------------------- finishing
    def _finish(self, ok: bool) -> RunResult:
        best = self.best
        policy_path: str | None = None
        if best is not None:
            final = self.run_dir / "policy_final.py"
            final.write_text(best.src, encoding="utf-8", newline="\n")
            policy_path = str(final)
        llm = self.deps.llm
        totals_fn = getattr(llm, "totals", None)
        llm_totals = totals_fn() if callable(totals_fn) else {}
        elapsed = self.deps.clock() - self.t0
        real_ok = sum(1 for v in self.versions.values() for t in v.trials if t.success)
        real_n = sum(len(v.trials) for v in self.versions.values())
        totals = {
            "minutes": round(elapsed / 60.0, 2),
            "elapsed_s": round(elapsed, 1),
            "iterations": len(self.versions),
            "sim_runs": self.sim_runs,
            "real_trials": self.real_run,
            "llm_calls": llm_totals.get("calls", self.llm_calls),
            "tokens_in": llm_totals.get("tokens_in", 0),
            "tokens_out": llm_totals.get("tokens_out", 0),
            "usd": round(self._spent(), 6),
            "sim_success": best.success if best else 0,
            "sim_total": self.opt.seeds if best else 0,
            "real_success": real_ok,
            "real_total": real_n,
            "median_time_s": best.time_s if best else None,
            "first_time_s": self.first_time_s,
        }
        message = (
            f"v{best.n} passed: sim {best.success}/{self.opt.seeds}"
            + (f", {best.time_s:.2f} s" if best.time_s else "")
            if ok and best
            else f"no policy passed ({self.stopped_by or 'out of iterations'})"
        )
        if ok and best and self.stopped_by:
            message += f" (stopped: {self.stopped_by})"
        result = RunResult(
            ok=ok,
            run_dir=str(self.run_dir),
            policy_path=policy_path,
            best_version=best.n if best else None,
            first_time_s=self.first_time_s,
            best_time_s=best.time_s if best else None,
            stopped_by=self.stopped_by,
            totals=totals,
            message=message,
        )
        summary = {
            "task": self.opt.task_name,
            "result": asdict(result),
            "versions": [
                {
                    "version": v.n,
                    "phase": v.phase,
                    "sim_success": v.success,
                    "sim_total": v.suite.total if v.suite else 0,
                    "median_time_s": v.time_s,
                    "refusals": v.suite.refusals if v.suite else {},
                    "changes": v.changes,
                    "real_success": v.real_ok if v.trials else None,
                    "real_total": len(v.trials) if v.trials else None,
                }
                for v in self.versions.values()
            ],
        }
        (self.run_dir / "run_summary.json").write_text(
            json.dumps(summary, indent=2), encoding="utf-8", newline="\n"
        )
        self.bus.publish(
            RunFinished(ok=ok, policy_path=policy_path, totals=totals, message=message)
        )
        return result


def _failure_line(outcome: SeedOutcome) -> str:
    what = outcome.returned or outcome.error or "failed"
    seg = f" in {outcome.failing_segment}" if outcome.failing_segment else ""
    return f"seed {outcome.seed}: {what}{seg}"


def _params_prompt(task_text: str, params: dict[str, Any], feedback: str) -> str:
    return (
        f"Task: {task_text}\n"
        "You may only tune the numbers in PARAMS; the policy logic is frozen.\n"
        f"Current PARAMS:\n{json.dumps(params, indent=2)}\n\n"
        f"{feedback}\n\n"
        'Reply with ONLY a JSON object of the PARAMS you want to change, for example {"hover_z": 0.07}. '
        "Keep every value a number (or a list of numbers of the same length)."
    )
