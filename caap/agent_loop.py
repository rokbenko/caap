"""The live-LLM agent baseline: "the previous approach", measured on the same arm and the same model.

Each turn the model sees the newest wrist-camera image (when there is one) and the last three
(snippet, result) pairs, and answers with a few `s.*` calls or `FAIL: <reason>`. The snippet runs in the
same sandbox host as a CaaP policy, in one namespace that lives across turns.

THE ENVIRONMENT ENDS THE EPISODE, never the model: after every turn the backend's own check is asked
whether the cube is in the bowl; if it is, the arm is sent home and the episode is a success. Otherwise
the episode ends after `max_turns` turns or `wall_cap_s` seconds. A model that writes "done" gets nothing.

Time. `llm_s` is the sum of LLM latencies. `motion_s` is robot time inside motion skills, read as
per-turn deltas of the cumulative `skills.telemetry()["motion_s"]` (fallback: the backend clock). In
simulation `wall_s = llm_s + motion_s`, which is what the same episode would cost on the arm (MuJoCo's
compute time is not part of it); on the real arm `wall_s` is the clock. The wall cap uses the same clock.

Library code never prints: it publishes AgentTurn and EpisodeDone events."""

from __future__ import annotations

import dataclasses
import hashlib
import statistics
import sys
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from caap.events import AgentTurn, EpisodeDone, EventBus, Notice, OperatorPrompt, PhaseStarted, RunFinished, RunStarted
from caap.llm import encode_image
from caap.prompts import agent_system, agent_turn_text, extract_snippet
from caap.records import EpisodeRecord, append_jsonl
from caap.types import JOINTS, HostResult, LLMResult, SafetyStop

TASK_TEXT = "Pick up the cube and put it in the bowl."
HISTORY_PAIRS = 3  # (snippet, result) pairs kept in the prompt; older ones and every older image are dropped
RESULT_LINES = 14
HOME_TOLERANCE_DEG = 4.0
AGENT_MAX_TOKENS = 2000  # a reply is a few lines of code; reasoning models keep their larger default

NO_CODE_RESULT = "No python block found in your reply. Reply with exactly one ```python block, or FAIL: <reason>."


class StackUnavailable(RuntimeError):
    """The simulation or real stack cannot be built (a module is not merged or not installed)."""


# --------------------------------------------------------------------------------------------- helpers
def _clip(text: Any, width: int) -> str:
    text = " ".join(str(text).split())
    return text if len(text) <= width else text[: width - 3] + "..."


def _telemetry(skills: Any) -> dict[str, Any]:
    fn = getattr(skills, "telemetry", None)
    if not callable(fn):
        return {}
    try:
        return dict(fn() or {})
    except Exception:  # noqa: BLE001 - telemetry is a convenience, never a reason to lose an episode
        return {}


class _MotionMeter:
    """Cumulative robot seconds: telemetry()["motion_s"] when the skills report it, else the backend
    clock, else wall time. Callers take differences."""

    def __init__(self, skills: Any, backend: Any, clock: Callable[[], float]) -> None:
        self._skills, self._backend, self._clock = skills, backend, clock
        if _telemetry(skills).get("motion_s") is not None:
            self.source = "telemetry"
        elif callable(getattr(backend, "now", None)):
            self.source = "backend"
        else:
            self.source = "wall"

    def read(self) -> float:
        if self.source == "telemetry":
            value = _telemetry(self._skills).get("motion_s")
            return float(value) if value is not None else 0.0
        if self.source == "backend":
            return float(self._backend.now())
        return float(self._clock())

    def since(self, before: float) -> float:
        return max(0.0, self.read() - before)


@dataclass
class _Totals:
    llm_s: float = 0.0
    motion_s: float = 0.0
    calls: int = 0
    tokens_in: int = 0
    tokens_out: int = 0
    reasoning_tokens: int = 0
    usd: float = 0.0
    models: dict[str, int] = field(default_factory=dict)
    model_ids: set[str] = field(default_factory=set)

    def add(self, reply: LLMResult) -> None:
        self.llm_s += reply.latency_s
        self.calls += 1
        self.tokens_in += reply.tokens_in
        self.tokens_out += reply.tokens_out
        self.reasoning_tokens += reply.reasoning_tokens
        self.usd += reply.usd
        self.models[reply.model_key] = self.models.get(reply.model_key, 0) + 1
        if reply.model_id:
            self.model_ids.add(reply.model_id)


def _capture(backend: Any) -> bytes | None:
    """The newest wrist-camera frame as image bytes, or None (no camera, no GL, stale frame)."""
    try:
        frame = backend.capture()
        return None if frame is None else encode_image(frame)
    except Exception:  # noqa: BLE001 - the agent can still work from the detections
        return None


def _cube_in_bowl(backend: Any) -> bool:
    try:
        return bool(backend.cube_in_bowl())
    except Exception:  # noqa: BLE001
        return False


def _arm_is_home(backend: Any) -> bool | None:
    """True/False when the backend can tell where home is (the sim can); None when it cannot."""
    home = getattr(backend, "home_joints", None)
    if home is None:
        return None
    try:
        joints = backend.get_joints()
        return all(abs(float(joints[j]) - float(h)) <= HOME_TOLERANCE_DEG for j, h in list(zip(JOINTS, home))[:5])
    except Exception:  # noqa: BLE001
        return None


def _format_result(
    hr: HostResult, new_skill_lines: Sequence[str], printed: Sequence[str], new_refusals: Sequence[str], motion_s: float
) -> str:
    """What the model reads after its snippet ran."""
    parts: list[str] = []
    if hr.timed_out:
        parts.append(f"TIMED OUT: {hr.error}")
    elif hr.safety_stop:
        parts.append("SAFETY STOP: the arm was stopped and cannot move any more")
    elif not hr.ok:
        if hr.error == "static check failed":
            parts.append("REJECTED before running (fix it and resend):\n" + (hr.traceback_tail or "").strip())
        else:
            parts.append(f"ERROR: {hr.error}")
            if hr.traceback_tail:
                parts.append(hr.traceback_tail.strip())
    else:
        parts.append("ok")
    if hr.ok and hr.returned is not None:
        parts.append(f"value: {hr.returned}")
    lines = [*new_skill_lines, *printed]
    if lines:
        shown = lines[-RESULT_LINES:]
        omitted = len(lines) - len(shown)
        head = f"log ({omitted} earlier lines left out):" if omitted else "log:"
        parts.append(head + "\n" + "\n".join("  " + _clip(line, 220) for line in shown))
    if new_refusals:
        parts.append("plan refusals this turn (reason@step): " + ", ".join(new_refusals))
    parts.append(f"robot time this turn: {motion_s:.1f} s")
    return "\n".join(parts)


def _split_log(hr: HostResult, skills: Any, seen: int) -> tuple[list[str], list[str], int]:
    """(skill log lines new this turn, lines the snippet printed, skill log length now).

    The host returns the skills' cumulative log followed by what the snippet printed."""
    skill_log = list(_telemetry(skills).get("log") or [])
    lines = list(hr.log)
    printed = lines[len(skill_log) :] if skill_log and lines[: len(skill_log)] == skill_log else lines
    return skill_log[seen:], printed, len(skill_log)


# ------------------------------------------------------------------------------------------ the episode
def run_agent_episode(
    llm: Any,
    host: Any,
    skills: Any,
    backend: Any,
    *,
    max_turns: int = 10,
    wall_cap_s: float = 150.0,
    bus: EventBus | None = None,
    episode: int = 0,
    placement: str | None = None,
    model_key: str | None = None,
    seed: int | None = None,
    task_text: str = TASK_TEXT,
    exec_timeout_s: float | None = None,
    role: str = "agent",
    max_tokens: int | None = None,
    notes_md: str = "",
    clock: Callable[[], float] = time.monotonic,
    purpose: str = "agent",
    system: str | None = None,
    turn_text: Callable[..., str] = agent_turn_text,
    succeeded: Callable[[], bool] | None = None,
    on_reply: Callable[[str], None] | None = None,
    publish_record: bool = True,
) -> EpisodeRecord:
    """Run one episode of the live agent and return its EpisodeRecord(mode="agent").

    `host` is a caap.policy_host.PolicyHost (start/exec_snippet/stop), `skills` a fresh Skills for
    this episode and `backend` the RobotBackend it drives. The host is started and stopped here.
    `max_tokens` caps one reply (None: the model's default); a reply is a few lines of code, so a
    non-reasoning model should not be allowed thousands of tokens.

    The last six parameters are for a supervisor that continues somebody else's episode
    (caap/supervisor.py). `succeeded` makes it a TAKEOVER: that callable alone decides whether the
    task is done, it is asked after every turn that moved the arm, this loop does not send the arm
    home, no snippet starts after the time limit, and a safety stop that execute() reported as
    False ends the episode at once. `system` and `turn_text` replace the prompts, `purpose` goes to
    llm.jsonl, `on_reply` sees every raw reply, `publish_record=False` keeps EpisodeDone quiet."""
    takeover = succeeded is not None
    if system is None:
        system = agent_system(task_text, max_turns, wall_cap_s, notes_md)
    prompt_id = hashlib.sha256(system.encode("utf-8")).hexdigest()[:8]
    real = getattr(backend, "name", "sim") == "real"
    totals = _Totals()
    meter = _MotionMeter(skills, backend, clock)
    history: list[tuple[str, str]] = []
    turn_log: list[dict[str, Any]] = []
    seen_log = 0
    seen_refusals = 0
    images_sent = 0
    success = False
    error: str | None = None
    ended: str | None = None
    started = clock()

    def elapsed() -> float:
        return clock() - started if real else totals.llm_s + totals.motion_s

    def publish(event: Any) -> None:
        if bus is not None:
            bus.publish(event)

    try:
        host.start(skills)
        for turn in range(1, max_turns + 1):
            if elapsed() >= wall_cap_s:
                ended = "wall cap"
                error = f"wall cap of {wall_cap_s:.0f} s reached after {turn - 1} turns"
                break
            image = _capture(backend)
            images = [image] if image else []
            images_sent += len(images)
            recent = history[-HISTORY_PAIRS:]
            user = turn_text(
                turn, max_turns, elapsed(), wall_cap_s, recent, has_image=bool(images), history_first_turn=turn - len(recent)
            )
            messages = [{"role": "system", "content": system}, {"role": "user", "content": user}]
            try:
                reply = llm.chat(role, messages, images=images, purpose=purpose, max_tokens=max_tokens)
            except SafetyStop as stop:  # a supervisor's LLM watches the e-stop while the model thinks
                ended, error = "safety stop", f"safety stop: {stop}"
                break
            except Exception as exc:  # noqa: BLE001 - the LLM layer already retried and walked its chain
                ended, error = "llm error", f"LLM failure: {_clip(exc, 300)}"
                break
            totals.add(reply)
            if on_reply is not None:
                on_reply(reply.text)
            code, fail_reason = extract_snippet(reply.text)

            if takeover and elapsed() >= wall_cap_s:  # the time is up: the arm must not start moving now
                ended, error = "wall cap", f"wall cap of {wall_cap_s:.0f} s reached while the model was thinking (turn {turn})"
                shown, result, motion_turn, hr = code or _clip(reply.text, 400), "not run: the time limit was reached", 0.0, None
            elif code is None and fail_reason is not None:  # the model gives up: that is its right
                ended, error = "agent gave up", f"agent gave up: {fail_reason}"
                shown, result, motion_turn = f"FAIL: {fail_reason}", "the agent ended the episode", 0.0
                hr = None
            elif code is None:
                shown, result, motion_turn, hr = _clip(reply.text, 400), NO_CODE_RESULT, 0.0, None
            else:
                shown = code
                before = meter.read()
                try:
                    hr = host.exec_snippet(code, timeout_s=exec_timeout_s)
                except Exception as exc:  # noqa: BLE001 - a host bug must not lose the episode
                    hr = HostResult(ok=False, error=f"sandbox error: {type(exc).__name__}: {exc}")
                if takeover and _telemetry(skills).get("safety_stop"):  # execute() only returns False on a stop
                    hr.ok, hr.safety_stop = False, True
                motion_turn = meter.since(before)
                totals.motion_s += motion_turn
                new_skill, printed, seen_log = _split_log(hr, skills, seen_log)
                refusals = list(hr.refusals)
                new_refusals, seen_refusals = refusals[seen_refusals:], len(refusals)
                result = _format_result(hr, new_skill, printed, new_refusals, motion_turn)

            turn_log.append(
                {
                    "turn": turn, "llm_s": round(reply.latency_s, 3), "motion_s": round(motion_turn, 3),
                    "snippet": _clip(shown, 500) if code is None else shown[:700], "result": _clip(result, 400),
                }  # fmt: skip
            )
            publish(AgentTurn(episode=episode, turn=turn, llm_s=reply.latency_s, motion_s=motion_turn, snippet=shown, result=result))
            if ended is not None:  # the model gave up, or the time ran out while it was thinking
                break
            history.append((shown, result))

            if hr is not None and hr.safety_stop:
                ended, error = "safety stop", "safety stop"
                break
            if takeover:
                if motion_turn <= 0:
                    continue  # nothing moved, so nothing can have changed
                before = meter.read()
                try:
                    success = bool(succeeded())  # the ENVIRONMENT decides; it may move the arm to look
                except SafetyStop as stop:
                    ended, error = "safety stop", f"safety stop: {stop}"
                except Exception as exc:  # noqa: BLE001 - keep the numbers of this takeover
                    ended, error = "check failed", f"the success check failed: {type(exc).__name__}: {exc}"
                check_s = meter.since(before)
                totals.motion_s += check_s
                if success:
                    ended = "task done"
                if ended is not None:
                    break
                how = "moved the arm to look" if check_s > 0 else "checked"
                history[-1] = (shown, f"{result}\nthe environment {how}: the task is not done yet")
                continue
            if hr is not None and _cube_in_bowl(backend):  # the ENVIRONMENT decides, not the model
                ended = "cube in bowl"
                before = meter.read()
                try:
                    skills.go_home()
                    home_s = meter.since(before)
                    totals.motion_s += home_s
                    turn_log[-1]["home_s"] = round(home_s, 3)
                    at_home = _arm_is_home(backend)
                    if at_home is False:
                        error = "the cube is in the bowl but the arm did not reach home"
                    elif not _cube_in_bowl(backend):
                        error = "the cube left the bowl while the arm went home"
                    else:
                        success = True
                except Exception as exc:  # noqa: BLE001 - SafetyStop, timeouts, a backend fault
                    totals.motion_s += meter.since(before)
                    error = f"could not send the arm home: {type(exc).__name__}: {exc}"
                break
        else:
            ended, error = "turn limit", f"the cube was not in the bowl after {max_turns} turns"
    finally:
        try:
            host.stop()
        except Exception:  # noqa: BLE001
            pass

    tele = _telemetry(skills)
    wall = (clock() - started) if real else totals.llm_s + totals.motion_s
    record = EpisodeRecord(
        mode="agent",
        backend="real" if real else "sim",
        success=success,
        wall_s=round(wall, 3),
        llm_s=round(totals.llm_s, 3),
        motion_s=round(totals.motion_s, 3),
        llm_calls=totals.calls,
        tokens_in=totals.tokens_in,
        tokens_out=totals.tokens_out,
        usd=totals.usd,
        version=f"agent-{prompt_id}",
        model_key=model_key or (max(totals.models, key=totals.models.get) if totals.models else None),
        seed=seed,
        placement=placement,
        refusals=[str(r) for r in tele.get("refusals", [])],
        recoveries=int(tele.get("recoveries", 0) or 0),
        error=None if success else (error or ended),
        notes={
            "turns": len(turn_log),
            "max_turns": max_turns,
            "wall_cap_s": wall_cap_s,
            "stopped_by": ended,
            "images_sent": images_sent,
            "reasoning_tokens": totals.reasoning_tokens,
            "models": dict(totals.models),
            "model_ids": sorted(totals.model_ids),
            "motion_source": meter.source,
            "notes_used": bool(notes_md.strip()),
            "episode": episode,
            "turn_log": turn_log,
        },
    )
    if publish_record:
        publish(EpisodeDone(record=record.to_dict()))
    return record


# ------------------------------------------------------------------------------------- the stacks
@dataclass
class Stack:
    """What the baseline needs from a robot: a backend, fresh Skills and a sandbox host per episode."""

    name: str  # "sim" | "real"
    backend: Any
    make_skills: Callable[[], Any]
    make_host: Callable[[], Any]
    close: Callable[[], None] = lambda: None
    before_episode: Callable[[int, int], None] | None = None  # the operator resets the cube (real arm)


def build_sim_stack(speed_scale: float = 0.5, config_dir: str | Path | None = None) -> Stack:
    """The MuJoCo stack: SimBackend, Skills per episode, PolicyHost. Imports are lazy so a tree
    without the simulation merged fails with a clear message instead of an ImportError at import."""
    try:
        from caap.backend_sim import SimBackend, sim_poses
        from caap.policy_host import PolicyHost
        from caap.skills import Skills, load_config
    except ImportError as exc:
        raise StackUnavailable(
            f"the simulation stack is not available ({exc}); it needs caap/backend_sim.py, "
            "caap/skills.py and caap/policy_host.py from the simulation and sandbox sessions"
        ) from exc
    config = load_config(config_dir)
    poses = sim_poses(config)  # NOT config/poses.yaml: those are taught on the real arm's camera mount
    backend = SimBackend(config, poses)
    return Stack(
        name="sim",
        backend=backend,
        make_skills=lambda: Skills(backend, config=config, poses=poses, speed_scale=speed_scale),
        make_host=lambda: PolicyHost(timeout_s=40.0),
        close=backend.close,
    )


def real_refusal(stdin: Any = None) -> str | None:
    """None when a human sits at a terminal; otherwise why the real arm must not be driven."""
    stream = stdin if stdin is not None else sys.stdin
    try:
        interactive = bool(stream.isatty())
    except Exception:  # noqa: BLE001
        interactive = False
    if interactive:
        return None
    return (
        "Refusing to drive the real arm: stdin is not a terminal. Only the human operator runs "
        "`caap baseline agent --backend real`, from an interactive terminal, with a hand on the e-stop."
    )


def build_real_stack(
    speed_scale: float = 0.5,
    config_dir: str | Path | None = None,
    bus: EventBus | None = None,
    ask: Callable[[str], str] = input,
    episode_timeout_s: float | None = None,
) -> Stack:
    """The arm. Only called after real_refusal() returned None. Connecting energises the servos;
    caap.backend_real installs the e-stop and the safety layer around every command.

    The safety layer's episode watchdog (40 s for a CaaP policy) runs on the wall clock from
    backend.reset(), and an agent's LLM thinking time counts, so `episode_timeout_s` raises it to
    the agent's wall cap plus a margin. Nothing else about the safety layer is touched."""
    try:
        from caap.backend_real import HardwareError, RealBackend
        from caap.policy_host import PolicyHost
        from caap.skills import Skills, load_config, load_poses
    except ImportError as exc:
        raise StackUnavailable(f"the real-arm stack is not available ({exc}); install the `real` extra") from exc
    backend = RealBackend(
        config_dir=Path(config_dir) if config_dir else None,
        speed_scale=speed_scale,
        publish=bus.publish if bus is not None else None,
    )
    safety = getattr(backend, "safety", None)
    if episode_timeout_s is not None and safety is not None and hasattr(safety, "config"):
        safety.config = dataclasses.replace(safety.config, episode_timeout_s=float(episode_timeout_s))
    # File reads only, BEFORE the arm is energised: the real arm needs its taught poses, and the bowl is
    # wherever the BOWL pose was taught (config/task_*.yaml holds the simulation's bowl position).
    config, poses = dict(load_config(config_dir)), load_poses(config_dir)
    try:
        backend.require_taught_poses()
        bowl_x, bowl_y = backend.taught_bowl_xy()
    except HardwareError as exc:
        raise StackUnavailable(str(exc)) from exc
    config["scene"] = {**(config.get("scene") or {}), "bowl_xy": [float(bowl_x), float(bowl_y)]}
    backend.connect(camera=True)

    def before_episode(index: int, total: int) -> None:
        if bus is not None:
            bus.publish(OperatorPrompt(keys=["enter"], message=f"Reset the cube for episode {index}/{total}, then press Enter"))
        ask(f"Reset the cube for episode {index}/{total}, then press Enter to start (Ctrl-C stops): ")

    return Stack(
        name="real",
        backend=backend,
        make_skills=lambda: Skills(backend, config=config, poses=poses, speed_scale=speed_scale),
        make_host=lambda: PolicyHost(timeout_s=60.0),
        close=backend.close,
        before_episode=before_episode,
    )


# ------------------------------------------------------------------------------------- the baseline
@dataclass
class BaselineResult:
    records: list[EpisodeRecord]
    stopped_by: str = ""  # "" | "budget" | "llm"

    @property
    def successes(self) -> int:
        return sum(1 for r in self.records if r.success)


def summarize(records: Sequence[EpisodeRecord]) -> dict[str, Any]:
    """Totals for RunFinished and the closing panel (medians over successful episodes)."""
    ok = [r for r in records if r.success]

    def med(values: list[float]) -> float | None:
        return round(statistics.median(values), 3) if values else None

    out: dict[str, Any] = {
        "episodes": len(records),
        "successes": len(ok),
        "median_time_s": med([r.wall_s for r in ok]),
        "median_llm_s": med([r.llm_s for r in ok]),
        "median_motion_s": med([r.motion_s for r in ok]),
        "llm_calls": sum(r.llm_calls for r in records),
        "tokens_in": sum(r.tokens_in for r in records),
        "tokens_out": sum(r.tokens_out for r in records),
        "usd": round(sum(r.usd for r in records), 6),
    }
    backend = records[0].backend if records else "sim"
    out[f"{backend}_success"], out[f"{backend}_total"] = len(ok), len(records)
    return out


def run_baseline(
    llm: Any,
    stack: Stack,
    *,
    episodes: int,
    max_turns: int = 10,
    wall_cap_s: float = 150.0,
    bus: EventBus | None = None,
    run_dir: str | Path | None = None,
    model_key: str | None = None,
    model_text: str = "",
    task_text: str = TASK_TEXT,
    seed_start: int = 0,
    budget_usd: float | None = None,
    max_llm_failures: int = 2,
    usd_spent: Callable[[], float] | None = None,
    max_tokens: int | None = None,
    notes_md: str = "",
) -> BaselineResult:
    """Run `episodes` episodes on `stack`, one fresh Skills and host each; append every record to
    <run_dir>/episodes.jsonl. Stops early when the dollar budget is spent or the LLM fails
    `max_llm_failures` episodes in a row."""

    def publish(event: Any) -> None:
        if bus is not None:
            bus.publish(event)

    publish(
        RunStarted(
            task="agent baseline",
            task_text=task_text,
            coder=model_text,
            provider="live agent",
            budgets={"episodes": episodes, "max_turns": max_turns, "wall_cap_s": wall_cap_s, "budget_usd": budget_usd},
            sim_only=stack.name == "sim",
            run_dir=str(run_dir or ""),
        )
    )
    publish(PhaseStarted(name="agent", index=1, total=1))
    records: list[EpisodeRecord] = []
    stopped_by = ""
    llm_failures = 0
    for i in range(episodes):
        if budget_usd is not None and usd_spent is not None and usd_spent() >= budget_usd:
            stopped_by = "budget"
            publish(Notice(level="warn", message=f"stopping after {i} episodes: ${usd_spent():.2f} spent of the ${budget_usd:.2f} budget"))
            break
        seed = seed_start + i
        if stack.before_episode is not None:
            stack.before_episode(i + 1, episodes)
        stack.backend.reset(seed if stack.name == "sim" else None)
        record = run_agent_episode(
            llm, stack.make_host(), stack.make_skills(), stack.backend,
            max_turns=max_turns, wall_cap_s=wall_cap_s, bus=bus, episode=i + 1,
            placement=f"seed{seed}" if stack.name == "sim" else f"placement{i + 1}",
            model_key=model_key, seed=seed if stack.name == "sim" else None, task_text=task_text,
            max_tokens=max_tokens, notes_md=notes_md,
        )  # fmt: skip
        records.append(record)
        if run_dir is not None:
            append_jsonl(Path(run_dir) / "episodes.jsonl", record)
        if record.notes.get("stopped_by") == "llm error":
            llm_failures += 1
            if llm_failures >= max_llm_failures:
                stopped_by = "llm"
                publish(Notice(level="error", message=f"stopping: the LLM failed in {llm_failures} episodes in a row"))
                break
        else:
            llm_failures = 0
        if i == 0 and record.notes.get("images_sent") == 0:
            publish(Notice(level="warn", message="no camera image was available: the agent steers from detections only"))

    totals = summarize(records)
    ok = bool(records) and not stopped_by
    publish(
        RunFinished(
            ok=ok,
            totals=totals,
            message=f"{totals['successes']}/{totals['episodes']} episodes succeeded"
            + (f"; stopped early ({stopped_by})" if stopped_by else ""),
        )
    )
    return BaselineResult(records, stopped_by)
