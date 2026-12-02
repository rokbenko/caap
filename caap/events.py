"""One event stream feeds every renderer (rich, plain, jsonl, web). Library code never prints:
it publishes events. Renderers subscribe. Frozen contract: add events freely, never rename fields."""

from __future__ import annotations

import json
import queue
import sys
import threading
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Callable, Iterator, Literal

Level = Literal["info", "warn", "error"]


@dataclass(kw_only=True)
class Event:
    ts: float = field(default_factory=time.time)

    @property
    def kind(self) -> str:
        return type(self).__name__

    def to_dict(self) -> dict[str, Any]:
        data = asdict(self)
        data["type"] = self.kind
        return data


@dataclass(kw_only=True)
class RunStarted(Event):
    task: str
    task_text: str = ""
    coder: str = ""  # human-readable, e.g. "Nemotron 3.5 Super VL via Nebius Token Factory"
    judge: str = ""
    provider: str = ""
    budgets: dict[str, Any] = field(default_factory=dict)
    sim_only: bool = False
    run_dir: str = ""


@dataclass(kw_only=True)
class PhaseStarted(Event):
    name: str  # "correctness" | "real" | "speed" | "bench" | "agent"
    index: int  # 1-based
    total: int


@dataclass(kw_only=True)
class LLMCall(Event):
    role: str
    model: str
    status: Literal["started", "finished", "failed"]
    purpose: str = "code"
    latency_s: float = 0.0
    tokens_in: int = 0
    tokens_out: int = 0
    usd: float = 0.0
    error: str | None = None


@dataclass(kw_only=True)
class CodeProposed(Event):
    version: int
    changes: list[str] = field(default_factory=list)
    lessons: list[str] = field(default_factory=list)
    diff: str = ""  # unified diff against the previous version ("" for v1)
    path: str = ""


@dataclass(kw_only=True)
class StaticCheck(Event):
    version: int
    ok: bool
    errors: list[str] = field(default_factory=list)


@dataclass(kw_only=True)
class SimStarted(Event):
    version: int
    seeds: int


@dataclass(kw_only=True)
class SimSeedDone(Event):
    version: int
    seed: int
    ok: bool
    time_s: float | None = None
    error: str | None = None


@dataclass(kw_only=True)
class SimSummary(Event):
    version: int
    success: int
    total: int
    median_time_s: float | None = None
    refusals: dict[str, int] = field(default_factory=dict)  # "too_fast@3" -> count
    failures: list[str] = field(default_factory=list)


@dataclass(kw_only=True)
class OperatorPrompt(Event):
    keys: list[str]  # e.g. ["r", "space"]
    message: str


@dataclass(kw_only=True)
class RealTrial(Event):
    version: int
    index: int
    budget: int
    success: bool
    human: str | None = None  # "y" | "n" | None
    vision_ok: bool | None = None
    duration_s: float | None = None
    track_err_deg: float | None = None
    xy_offset_cm: tuple[float, float] | None = None
    recoveries: int = 0
    segments: dict[str, float] = field(default_factory=dict)


@dataclass(kw_only=True)
class SpeedCandidate(Event):
    version: int
    time_s: float
    accepted: bool
    reason: str = ""


@dataclass(kw_only=True)
class AgentTurn(Event):
    episode: int
    turn: int
    llm_s: float
    motion_s: float
    snippet: str = ""
    result: str = ""


@dataclass(kw_only=True)
class SupervisorStarted(Event):
    """The frozen policy could not finish: a supervisor continues the same episode from where the arm is."""

    episode: int
    trigger: str  # "failed" | "error" | "stuck" | "wrong_result"
    reason: str  # what the policy said or raised, one line
    supervisor: str  # display name, e.g. "Nemotron 3.5 Super VL via Nebius Token Factory"
    max_turns: int = 0
    max_s: float = 0.0


@dataclass(kw_only=True)
class SupervisorFinished(Event):
    episode: int
    ok: bool  # the environment says the task is done
    turns: int = 0
    wall_s: float = 0.0
    usd: float = 0.0
    diagnosis: str = ""  # why the policy failed, in the supervisor's words
    stopped_by: str = ""


@dataclass(kw_only=True)
class EpisodeDone(Event):
    record: dict[str, Any]  # EpisodeRecord.to_dict()


@dataclass(kw_only=True)
class BenchProgress(Event):
    model_key: str
    run: int
    runs: int
    status: Literal["queued", "running", "passed", "failed"]
    iterations: int = 0
    usd: float = 0.0
    minutes: float = 0.0


@dataclass(kw_only=True)
class Notice(Event):
    level: Level
    message: str


@dataclass(kw_only=True)
class RunFinished(Event):
    ok: bool
    policy_path: str | None = None
    totals: dict[str, Any] = field(default_factory=dict)
    message: str = ""


EVENT_TYPES: dict[str, type[Event]] = {
    cls.__name__: cls
    for cls in (
        RunStarted,
        PhaseStarted,
        LLMCall,
        CodeProposed,
        StaticCheck,
        SimStarted,
        SimSeedDone,
        SimSummary,
        OperatorPrompt,
        RealTrial,
        SpeedCandidate,
        AgentTurn,
        SupervisorStarted,
        SupervisorFinished,
        EpisodeDone,
        BenchProgress,
        Notice,
        RunFinished,
    )
}


def event_from_dict(data: dict[str, Any]) -> Event:
    data = dict(data)
    cls = EVENT_TYPES[data.pop("type")]
    return cls(**data)


class EventBus:
    """Thread-safe fan-out. publish() never blocks on renderers: events go through a queue to a
    single dispatcher thread, so console output never interleaves (CrewAI-style single printer)."""

    _STOP = object()

    def __init__(
        self,
        subscribers: list[Callable[[Event], None]] | None = None,
        *,
        threaded: bool = True,
    ) -> None:
        self._subs: list[Callable[[Event], None]] = list(subscribers or [])
        self._threaded = threaded
        self._closed = False
        self._lock = threading.Lock()
        self._queue: queue.Queue[Any] = queue.Queue()
        self._thread: threading.Thread | None = None
        if threaded:
            self._thread = threading.Thread(target=self._run, name="caap-events", daemon=True)
            self._thread.start()

    def subscribe(self, fn: Callable[[Event], None]) -> None:
        with self._lock:
            self._subs.append(fn)

    def publish(self, event: Event) -> None:
        if self._closed:
            return
        if self._threaded:
            self._queue.put(event)
        else:
            self._dispatch(event)

    def flush(self, timeout: float = 5.0) -> None:
        """Wait until every published event has been rendered."""
        if not self._threaded:
            return
        done = threading.Event()
        threading.Thread(target=lambda: (self._queue.join(), done.set()), daemon=True).start()
        done.wait(timeout)

    def close(self, timeout: float = 5.0) -> None:
        if self._closed:
            return
        self.flush(timeout)
        self._closed = True
        if self._threaded:
            self._queue.put(self._STOP)
            if self._thread is not None:
                self._thread.join(timeout)

    def __enter__(self) -> "EventBus":
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()

    def _dispatch(self, event: Event) -> None:
        with self._lock:
            subs = list(self._subs)
        for fn in subs:
            try:
                fn(event)
            except Exception as exc:  # a broken renderer must never kill the run
                print(f"[caap] event subscriber failed: {exc!r}", file=sys.stderr)

    def _run(self) -> None:
        while True:
            item = self._queue.get()
            try:
                if item is self._STOP:
                    return
                self._dispatch(item)
            finally:
                self._queue.task_done()


class JsonlWriter:
    """Subscriber that appends every event to events.jsonl (the replay source for the site and the
    playground, and the output of --json)."""

    def __init__(self, path: str | Path) -> None:
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._fh = self.path.open("a", encoding="utf-8", newline="\n")
        self._lock = threading.Lock()

    def __call__(self, event: Event) -> None:
        line = json.dumps(event.to_dict(), ensure_ascii=False)
        with self._lock:
            self._fh.write(line + "\n")
            self._fh.flush()

    def close(self) -> None:
        with self._lock:
            self._fh.close()


def read_events(path: str | Path) -> Iterator[Event]:
    with Path(path).open(encoding="utf-8") as fh:
        for line in fh:
            line = line.strip()
            if line:
                yield event_from_dict(json.loads(line))
