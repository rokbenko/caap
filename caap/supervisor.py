"""The supervisor: an LLM that takes over when a frozen policy cannot finish its episode.

    supervisor = load_supervisor("auto", cfg, make_llm)     # None | LLMSupervisor | a plug-in
    result = supervise(supervisor, case)                    # caap.supervisor_types: events, clocks, crashes

A policy runs alone, without model calls. When it fails, LLMSupervisor (Nemotron 3.5 Super VL by default)
continues the SAME episode from where the arm is: it reads the policy, what it returned, its log and the
camera picture, says why the policy failed, and writes a few skill calls per turn until the ENVIRONMENT says
that the task is done. The turn loop is the live agent's (caap/agent_loop.py); nothing is ever reset.

Specs: "none", "auto" (the role `supervisor`: CAAP_SUPERVISOR or config/models.yaml), a registry key with an
optional reasoning suffix ("nemotron_super_vl_nebius:none"), or "package.module:factory": `factory(cfg)`
returns anything with a `name` and `take_over(case)`, for example a VLA.

Library code never prints: turns are published as AgentTurn events on case.bus."""

from __future__ import annotations

import importlib
import os
import queue
import re
import sys
import threading
import time
from collections.abc import Callable, Sequence
from typing import Any

from caap.agent_loop import AGENT_MAX_TOKENS, run_agent_episode
from caap.config import Config, ConfigError
from caap.skills import skills_docs
from caap.supervisor_types import Supervisor, SupervisorCase, SupervisorResult
from caap.types import JOINTS, LLMResult, SafetyStop

ROLE = "supervisor"
PURPOSE = "supervisor"  # the `purpose` column of llm.jsonl; reasoning as for the live agent (config.py)
LOG_LINES = 12
TRACE_LINES = 12
POLICY_CHARS = 9_000
DIAGNOSIS_CHARS = 300

SYSTEM = """You are the SUPERVISOR of a robot arm. A frozen policy (a short Python program) was doing this task alone with a 5-DoF + gripper SO-101 arm and could not finish. You take over NOW, in the middle of its episode: the arm, the gripper and the cube are exactly where the policy left them, nothing was reset. Find out why the policy failed, finish the task safely, then stop.
Task: {task_text}.
Each turn you see the latest wrist-camera image, where the arm is now, and the result of your last action.
Reply with ONE fenced python block of at most 6 `s.*` calls (no imports, no while loops), or FAIL: <reason>.
The environment decides when the task is done: the cube is in the bowl, the gripper is open and the arm is at home. It checks after every turn that moved the arm and ends the episode itself. You never declare success.
Units: metres, degrees, seconds. Base frame: x forward, y left, z up. The gripper is 0 (closed) to 100 (open).
API:
{skills_docstrings}

HOW TO TAKE OVER
1. The world is not fresh. First find out what is true now: is something in the gripper (s.is_holding())? If not, where is the cube (s.look(), then s.detect_cube())? Positions in the policy's log may be out of date.
2. If the gripper holds the cube, keep it closed, carry the cube over the bowl and open there. Open the gripper only over the table, close above it, or over the bowl.
3. If the gripper closed on nothing, the grasp point was some millimetres off: open the gripper, look again (every look has its own small error) and grasp at the NEW position; if it misses again, shift x or y by 5 to 10 mm. Check s.is_holding() after closing and before lifting.
4. A refused plan does not move the arm. It names the reason, the step and the joint, so repair exactly that: too_fast: give that step more time, the text says how much. joint_limit or unreachable: move the target, usually LOWER, because the gripper cannot point straight down high above the table (carry at z 0.08 to 0.11). Never send a refused plan again unchanged.
5. Reuse what worked in the policy, its heights and times, and change what failed.
6. Finish with the cube in the bowl, the gripper open and the arm at home (s.go_home()).
7. If it cannot be done safely, say FAIL: <reason>.
You have {max_turns} turns and {max_s} seconds.

Code rules: `math` is already imported; no other imports; no while loops (use `for _ in range(n)`); no names or attributes that start with an underscore; no .format() (use f-strings). Variables you define stay available on later turns. To see a value next turn, print it or call s.log(...).
Reply format: your FIRST reply starts with one line
DIAGNOSIS: <one sentence: why the policy failed>
and then the python block between triple backticks (```python ... ```). Later replies: one short sentence saying what you will do, then the python block. Plain text only: no XML, no tool calls, no <invoke> tags.
"""

_TRIGGER_TEXT = {
    "failed": "the policy gave up and returned a failure",
    "error": "the policy crashed",
    "stuck": "the policy ran out of time",
    "wrong_result": 'the policy returned "done", but the environment says that the task is not done',
}
_STOPPED_BY = {"agent gave up": "gave up", "wall cap": "time limit", "check failed": "crash"}


class SupervisorError(ConfigError):
    """The supervisor spec cannot be used. The CLI reports it as a usage error (exit code 2)."""


class SupervisorKeyMissing(SupervisorError):
    """The chosen model has no API key. Callers decide: refuse to start, or run without a supervisor."""

    def __init__(self, model_key: str, key_env: str | None) -> None:
        self.model_key, self.key_env = model_key, key_env
        super().__init__(f"the supervisor {model_key} needs an API key: {key_env} is not set")


# ------------------------------------------------------------------------------------------ the prompt
def _clip(text: Any, width: int) -> str:
    text = " ".join(str(text).split())
    return text if len(text) <= width else text[: width - 3] + "..."


def _wrap90(angle: float) -> float:
    return (angle + 45.0) % 90.0 - 45.0


def supervisor_system(task_text: str, max_turns: int, max_s: float) -> str:
    return SYSTEM.format(
        task_text=task_text.rstrip("."), skills_docstrings=skills_docs(), max_turns=max_turns, max_s=int(max_s)
    )


def arm_now(skills: Any) -> str:
    """Where the arm is, from its sensors. Nothing here moves it."""

    def read(name: str, show: Callable[[Any], str]) -> str:
        try:
            return show(getattr(skills, name)())
        except SafetyStop:
            raise
        except Exception:  # noqa: BLE001 - one unreadable sensor must not end the takeover
            return f"{name}: unknown"

    return "; ".join(
        (
            read("tcp", lambda p: f"gripper tip at x {p[0]:.3f}, y {p[1]:.3f}, z {p[2]:.3f} m, yaw {_wrap90(p[3]):.0f} deg"),
            read("gripper", lambda g: f"gripper opening {g:.0f} (0 closed, 100 open)"),
            read("is_holding", lambda h: "s.is_holding() is " + ("True: something is in the gripper" if h else "False")),
        )
    )


def case_text(case: SupervisorCase) -> str:
    """What happened before the takeover: why, what the policy said, how far it got, and its source."""
    res = case.result
    lines = [
        "WHAT HAPPENED BEFORE YOU TOOK OVER",
        f"- {_TRIGGER_TEXT.get(case.trigger, case.trigger)}: {_clip(case.reason, 300)}",
        f"- it returned: {_clip(res.returned, 300)!r}" if res.returned is not None else "- it returned nothing",
    ]
    if res.error:
        lines.append(f"- error: {_clip(res.error, 400)}")
    if res.traceback_tail:
        tail = [ln.rstrip()[:220] for ln in res.traceback_tail.strip().splitlines() if ln.strip()][-TRACE_LINES:]
        lines.append("- traceback:\n" + "\n".join("    " + ln for ln in tail))
    if res.marks:
        ordered = sorted(res.marks.items(), key=lambda kv: kv[1])
        starts = ", ".join(f"{name} at {t:.1f} s" for name, t in ordered)
        lines.append(f"- it ended in the segment `{ordered[-1][0]}` (segments started: {starts})")
    else:
        lines.append("- it marked no segment")
    lines.append("- refused plans (reason@step): " + (", ".join(res.refusals[-8:]) or "none"))
    if res.log:
        shown = "\n".join("    " + _clip(ln, 220) for ln in res.log[-LOG_LINES:])
        lines.append("- its last log lines (t = seconds since its first motion):\n" + shown)
    src = case.policy_src.strip()
    if len(src) > POLICY_CHARS:
        src = src[: POLICY_CHARS // 2] + "\n# ... (cut) ...\n" + src[-POLICY_CHARS // 2 :]
    lines += ["", "THE POLICY (you cannot change it; it ran alone until it failed)", "```python", src, "```"]
    return "\n".join(lines)


def turn_message(
    before: str, arm: str, turn: int, max_turns: int, elapsed_s: float, max_s: float,
    history: Sequence[tuple[str, str]] = (), *, has_image: bool = True, history_first_turn: int = 1, diagnosis: str = "",
) -> str:  # fmt: skip
    """One user message. The case stays in every turn (the conversation is rebuilt each time); the newest
    facts come last."""
    lines = [before, "", f"Turn {turn} of {max_turns}. Time used: {elapsed_s:.0f} s of {max_s:.0f} s."]
    if diagnosis:
        lines.append(f"Your diagnosis: {diagnosis}")
    if history:
        lines.append("What you did since you took over (latest last):")
        for offset, (snippet, result) in enumerate(history):
            lines.append(f"[turn {history_first_turn + offset}] you ran:")
            lines.append("```python\n" + snippet.strip() + "\n```")
            lines.append("result: " + (result.strip() or "(no output)"))
    lines += ["", f"THE ARM NOW: {arm}."]
    lines.append("The attached image is the current wrist-camera view." if has_image else "No camera image is available this turn.")
    if turn == 1:
        lines.append("Start with the line `DIAGNOSIS: <one sentence: why the policy failed>`, then ONE python block, or FAIL: <reason>.")
    else:
        lines.append("Reply with ONE python block, or FAIL: <reason>.")
    return "\n".join(lines)


_MARKER = re.compile(r"^[ \t>#*_`\-]*DIAGNOSIS[ \t*_`]*(?:[:\-–—][ \t*_`]*(.*))?$", re.IGNORECASE | re.MULTILINE)
_FENCE = re.compile(r"^[ \t]*```", re.MULTILINE)
_FAIL_LINE = re.compile(r"^[\s*_`]*FAIL[\s*_`]*:", re.IGNORECASE)


def parse_diagnosis(text: str, *, marker_only: bool = False) -> str:
    """The supervisor's one sentence about why the policy failed. Accepts bold, headings, quotes, the
    sentence on the next line, and (unless `marker_only`) a reply without the marker: its first prose line."""
    prose = (text or "").replace("\r\n", "\n")
    fence = _FENCE.search(prose)
    head = prose[: fence.start()] if fence else prose
    found = _MARKER.search(head) or _MARKER.search(prose)
    if found:
        source = head if found.end() <= len(head) else prose
        same_line = (found.group(1) or "").strip()
        lines = [same_line] if same_line else source[found.end() :].splitlines()
    elif marker_only or not fence:  # no marker and no code: the reply is not an answer, do not quote it
        return ""
    else:
        lines = head.splitlines()
    picked: list[str] = []
    for line in lines:
        line = re.sub(r"^[\s>#*\-]+", "", line).strip()
        if not line or _FAIL_LINE.match(line) or line.startswith("```"):
            if picked:
                break  # the first paragraph only
            continue
        picked.append(line)
    sentence = " ".join(" ".join(picked).replace("**", "").replace("`", "").split()).strip("*_ \"'")
    if len(sentence) <= DIAGNOSIS_CHARS:
        return sentence
    cut = sentence.rfind(". ", 0, DIAGNOSIS_CHARS)
    return sentence[: cut + 1] if cut > 40 else sentence[: DIAGNOSIS_CHARS - 3] + "..."


# ------------------------------------------------------------------------------------------ the LLM
class _OutOfTime(RuntimeError):
    pass


def _stop_requested(backend: Any) -> bool:
    """Did somebody ask the real arm to stop (an e-stop key, Ctrl-C, a latched trip)? The simulator has no
    safety layer, so the answer there is no."""
    ask = getattr(getattr(backend, "safety", None), "stop_requested", None)
    return callable(ask) and ask() is True


class _Deadline:
    """The LLM with a deadline: a slow or overloaded endpoint must not hold the arm beyond the time limit.
    The call runs in a daemon thread and is abandoned when the time is up, or when somebody stops the arm
    while the model is thinking. Waiting in short steps also keeps Ctrl-C working meanwhile."""

    def __init__(self, llm: Any, limit_s: float, backend: Any = None) -> None:
        self._llm = llm
        self._backend = backend
        self._end = time.monotonic() + limit_s
        self.lost_s = 0.0  # time spent on a call that never came back
        self.expired = False

    def chat(self, *args: Any, **kwargs: Any) -> LLMResult:
        box: queue.Queue[tuple[Any, BaseException | None]] = queue.Queue(1)

        def work() -> None:
            try:
                box.put((self._llm.chat(*args, **kwargs), None))
            except BaseException as exc:  # noqa: BLE001 - handed to the caller's thread
                box.put((None, exc))

        started = time.monotonic()
        if not _stop_requested(self._backend):
            threading.Thread(target=work, name="caap-supervisor-llm", daemon=True).start()
        while True:
            if _stop_requested(self._backend):
                self.lost_s = time.monotonic() - started
                raise SafetyStop("the arm was stopped while the model was thinking")
            try:
                reply, error = box.get(timeout=0.1)
                break
            except queue.Empty:
                if time.monotonic() >= self._end:
                    self.expired, self.lost_s = True, time.monotonic() - started
                    raise _OutOfTime("the model did not answer before the time limit") from None
        if error is not None:
            raise error
        return reply


class LLMSupervisor:
    """A vision-language model that finishes the episode a frozen policy could not.

    `llm` is an LLMClient (anything with chat()) or a function without arguments that builds one; it is
    called when the first takeover starts, so a run that needs no help never opens a connection."""

    def __init__(
        self, llm: Any, *, name: str, role: str = ROLE, model_key: str | None = None, max_tokens: int | None = None
    ) -> None:
        self._llm = llm
        self.name = name
        self.role = role
        self.model_key = model_key
        self.max_tokens = max_tokens

    @property
    def llm(self) -> Any:
        if not hasattr(self._llm, "chat"):
            self._llm = self._llm()
        return self._llm

    def take_over(self, case: SupervisorCase) -> SupervisorResult:
        started = time.monotonic()
        before = case_text(case)
        said = {"diagnosis": "", "replies": 0}

        def on_reply(text: str) -> None:
            said["replies"] += 1
            if not said["diagnosis"]:
                said["diagnosis"] = parse_diagnosis(text, marker_only=said["replies"] > 1)

        def turn_text(turn: int, max_turns: int, elapsed_s: float, max_s: float, history: Any = (), **kw: Any) -> str:
            return turn_message(
                before, arm_now(case.skills), turn, max_turns, elapsed_s, max_s, history, diagnosis=said["diagnosis"], **kw
            )

        timed = _Deadline(self.llm, case.max_s, case.backend)
        try:
            record = run_agent_episode(
                timed, case.make_host(), case.skills, case.backend,
                max_turns=case.max_turns, wall_cap_s=case.max_s, bus=case.bus, episode=case.episode,
                task_text=case.task_text, role=self.role, max_tokens=self.max_tokens, purpose=PURPOSE,
                system=supervisor_system(case.task_text, case.max_turns, case.max_s), turn_text=turn_text,
                succeeded=case.succeeded, on_reply=on_reply, publish_record=False,
            )  # fmt: skip
        except SafetyStop as stop:  # reading a sensor between two turns met a stopped arm
            return SupervisorResult(
                ok=False, diagnosis=said["diagnosis"], stopped_by="safety stop", safety_stop=True,
                model_key=self.model_key, turn_log=[{"error": f"safety stop: {stop}"}],
            )  # fmt: skip

        ended = str(record.notes.get("stopped_by") or "")
        turn_log = list(record.notes.get("turn_log") or [])
        if timed.expired:
            ended = "wall cap"
        if not record.success and ended in ("llm error", "check failed", "wall cap"):
            turn_log.append({"error": _clip(record.error or ended, 400)})
        real = getattr(case.backend, "name", "sim") == "real"
        return SupervisorResult(
            ok=record.success,
            diagnosis=said["diagnosis"],
            turns=int(record.notes.get("turns") or 0),
            llm_calls=record.llm_calls,
            tokens_in=record.tokens_in,
            tokens_out=record.tokens_out,
            usd=record.usd,
            llm_s=round(record.llm_s + timed.lost_s, 3),
            motion_s=record.motion_s,
            wall_s=round(time.monotonic() - started, 3) if real else round(record.wall_s + timed.lost_s, 3),
            stopped_by=_STOPPED_BY.get(ended, ended),
            safety_stop=ended == "safety stop",
            model_key=record.model_key or self.model_key,  # the model that answered, if a fallback stepped in
            turn_log=turn_log,
        )


# -------------------------------------------------------------------------------------- for the callers
class EnvironmentDecides:
    """Any supervisor, judged by the environment: `ok` is what case.succeeded() says at the end, whatever the
    supervisor claims. Callers wrap supervisors they did not write; LLMSupervisor already works this way."""

    def __init__(self, inner: Any) -> None:
        self.inner = inner
        self.name = str(inner.name)

    def take_over(self, case: SupervisorCase) -> SupervisorResult:
        outcome = self.inner.take_over(case)
        if outcome.safety_stop:
            outcome.ok = False
            return outcome
        claimed, outcome.ok = outcome.ok, bool(case.succeeded())
        if outcome.ok:
            outcome.stopped_by = "task done"
        elif claimed or not outcome.stopped_by or outcome.stopped_by == "task done":
            outcome.stopped_by = "not done"
        return outcome


def continue_from(fresh: Any, previous: Any) -> Any:
    """Make a FRESH Skills hold what the previous one was holding, and return it.

    A new Skills knows no last command, so its first motion would command the OBSERVED gripper opening. The
    squeeze on a held cube is the difference between the command (0) and that opening: without this the grip
    relaxes. The arm joints start from where the arm really is."""
    last = getattr(previous, "_last_cmd", None)
    if last is None or getattr(fresh, "_last_cmd", last) is not None:
        return fresh
    joints = fresh.backend.get_joints()
    now = [float(joints[j]) for j in JOINTS]
    fresh._last_cmd = [*now[:5], min(float(last[5]), now[5])]
    return fresh


def load_supervisor(spec: str | None, cfg: Config, make_llm: Callable[[Config], Any]) -> Supervisor | None:
    """The supervisor for a --supervisor value (see the module docstring), or None for none.

    `make_llm(cfg)` builds the LLM with the config it is given (the role `supervisor` is already set, and a
    model named explicitly is strict: no fallback to another one). It is called only when a takeover starts.
    Raises SupervisorKeyMissing when the model has no API key, SupervisorError or ConfigError otherwise."""
    text = (spec or "").strip()
    if text.lower() in ("", "none", "off"):
        return None
    if text.lower() == "auto":
        key, strict = cfg.resolve_role(ROLE), cfg.strict
    elif text.partition(":")[0] in cfg.models:
        key, strict = cfg.model(text).key, True
    elif ":" in text:
        return _load_plugin(text, cfg)
    else:
        raise SupervisorError(
            f"unknown supervisor {text!r}: use auto, none, a model key ({', '.join(sorted(cfg.models))}) "
            "or package.module:factory"
        )
    chain = [key] if strict else [key, *(k for k in cfg.fallback_chain() if k != key)]
    usable = next((k for k in chain if cfg.has_key(cfg.model(k).provider)), None)
    if usable is None:
        raise SupervisorKeyMissing(key, cfg.provider(cfg.model(key).provider).key_env)
    own = cfg.with_overrides({ROLE: usable}, strict=strict)
    return LLMSupervisor(
        lambda: make_llm(own),
        name=own.describe_model(usable),
        model_key=usable,
        max_tokens=None if own.model(usable).reasoning else AGENT_MAX_TOKENS,
    )


def _load_plugin(text: str, cfg: Config) -> Supervisor:
    module_name, _, attr = text.partition(":")
    if os.getcwd() not in sys.path:  # the `caap` command does not put the working directory there
        sys.path.append(os.getcwd())
    try:
        target: Any = importlib.import_module(module_name)
    except Exception as exc:  # noqa: BLE001 - whatever the module does at import
        raise SupervisorError(
            f"cannot load the supervisor {text!r}: {type(exc).__name__}: {exc} "
            f"({module_name!r} is not a model key either; `caap doctor` lists those)"
        ) from exc
    for part in attr.split("."):
        target = getattr(target, part, None)
    if not callable(target):
        raise SupervisorError(f"cannot load the supervisor {text!r}: {module_name} has no function {attr!r}")
    try:
        supervisor = target(cfg)
    except Exception as exc:  # noqa: BLE001
        raise SupervisorError(f"the supervisor factory {text!r} failed: {type(exc).__name__}: {exc}") from exc
    if not getattr(supervisor, "name", None) or not callable(getattr(supervisor, "take_over", None)):
        raise SupervisorError(f"{text!r} returned {type(supervisor).__name__}, which has no `name` and `take_over(case)`")
    return EnvironmentDecides(supervisor)
