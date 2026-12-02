"""Fold the event stream into a small state object.

One reducer feeds the Live renderer, the plain renderer, the report builder and the site's run
viewer, so they can never disagree about what happened in a run. Pure: no I/O, no Rich.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass, field
from typing import Any

from caap.events import (
    AgentTurn,
    BenchProgress,
    CodeProposed,
    EpisodeDone,
    Event,
    LLMCall,
    Notice,
    OperatorPrompt,
    PhaseStarted,
    RealTrial,
    RunFinished,
    RunStarted,
    SimSeedDone,
    SimStarted,
    SimSummary,
    SpeedCandidate,
    StaticCheck,
    SupervisorFinished,
    SupervisorStarted,
)


@dataclass
class VersionView:
    """Everything the UI shows about one policy version."""

    version: int
    phase: str = ""
    ts: float = 0.0
    changes: list[str] = field(default_factory=list)
    lessons: list[str] = field(default_factory=list)
    diff: str = ""
    path: str = ""
    # cost of writing it (the coder calls since the previous version)
    llm_s: float = 0.0
    tokens_in: int = 0
    tokens_out: int = 0
    usd: float = 0.0
    # static check
    static_ok: bool | None = None
    static_errors: list[str] = field(default_factory=list)
    # simulation
    sim_started: bool = False
    seeds_total: int = 0
    seeds: dict[int, bool] = field(default_factory=dict)  # seed -> ok, in arrival order
    seed_errors: dict[int, str] = field(default_factory=dict)
    sim_done: bool = False
    sim_success: int | None = None
    sim_total: int | None = None
    median_time_s: float | None = None
    refusals: dict[str, int] = field(default_factory=dict)
    failures: list[str] = field(default_factory=list)
    # speed phase
    speed_time_s: float | None = None
    speed_accepted: bool | None = None
    speed_reason: str = ""
    # real trials attached to this version
    trials: list[RealTrial] = field(default_factory=list)

    @property
    def revised(self) -> bool:
        return self.version > 1

    @property
    def total_tokens(self) -> int:
        return self.tokens_in + self.tokens_out

    def sim_counts(self) -> tuple[int, int, int]:
        """(successes, finished, total) for the sim bar, from the summary or the seeds so far."""
        if self.sim_done and self.sim_success is not None:
            total = self.sim_total or self.seeds_total or len(self.seeds)
            return self.sim_success, total, total
        ok = sum(1 for v in self.seeds.values() if v)
        return ok, len(self.seeds), self.seeds_total or len(self.seeds)

    @property
    def complete(self) -> bool:
        """Nothing more is expected for this version."""
        if self.static_ok is False:
            return True
        if not self.sim_done:
            return False
        if self.phase == "speed":
            return self.speed_accepted is not None
        return True

    @property
    def checking(self) -> bool:
        return not self.complete


class RunState:
    """Reduce events to what a renderer needs. Call `feed(event)` for each event, in order."""

    def __init__(self) -> None:
        self.run: RunStarted | None = None
        self.finished: RunFinished | None = None
        self.started_ts: float | None = None
        self.phase_name = ""
        self.phase_index = 0
        self.phase_total = 0
        self.versions: dict[int, VersionView] = {}
        self.latest: int | None = None
        self.trials: list[RealTrial] = []
        self.speed: list[SpeedCandidate] = []
        self.active_llm: LLMCall | None = None
        self.llm_calls = 0
        self.tokens_in = 0
        self.tokens_out = 0
        self.usd = 0.0
        self.llm_s = 0.0
        self.prompt: OperatorPrompt | None = None
        self.notices: list[Notice] = []
        self.turns: list[AgentTurn] = []
        self.episodes: list[dict[str, Any]] = []
        self.takeover: SupervisorStarted | None = None  # a supervisor is finishing an episode now
        self.takeovers: list[SupervisorFinished] = []
        self.bench: dict[str, BenchProgress] = {}
        self.last_ts: float | None = None
        self._pending = {"llm_s": 0.0, "tokens_in": 0, "tokens_out": 0, "usd": 0.0}

    # ------------------------------------------------------------------ feeding
    def feed(self, event: Event) -> None:
        self.last_ts = event.ts
        handler = getattr(self, f"_on_{event.kind}", None)
        if handler is not None:
            handler(event)

    def _on_RunStarted(self, ev: RunStarted) -> None:
        self.run = ev
        self.started_ts = ev.ts

    def _on_PhaseStarted(self, ev: PhaseStarted) -> None:
        self.phase_name, self.phase_index, self.phase_total = ev.name, ev.index, ev.total
        self.prompt = None
        self.active_llm = None

    def _on_LLMCall(self, ev: LLMCall) -> None:
        if ev.status == "started":
            self.active_llm = ev
            return
        if self.active_llm is not None and (
            self.active_llm.role == ev.role and self.active_llm.model == ev.model
        ):
            self.active_llm = None
        if ev.status == "finished":
            self.llm_calls += 1
            self.tokens_in += ev.tokens_in
            self.tokens_out += ev.tokens_out
            self.usd += ev.usd
            self.llm_s += ev.latency_s
            if ev.role == "coder":
                self._pending["llm_s"] += ev.latency_s
                self._pending["tokens_in"] += ev.tokens_in
                self._pending["tokens_out"] += ev.tokens_out
                self._pending["usd"] += ev.usd

    def _on_CodeProposed(self, ev: CodeProposed) -> None:
        view = self.versions.get(ev.version) or VersionView(version=ev.version)
        view.phase = self.phase_name
        view.ts = ev.ts
        view.changes = list(ev.changes)
        view.lessons = list(ev.lessons)
        view.diff = ev.diff
        view.path = ev.path
        view.llm_s = self._pending["llm_s"]
        view.tokens_in = int(self._pending["tokens_in"])
        view.tokens_out = int(self._pending["tokens_out"])
        view.usd = self._pending["usd"]
        self._pending = {"llm_s": 0.0, "tokens_in": 0, "tokens_out": 0, "usd": 0.0}
        self.versions[ev.version] = view
        self.latest = ev.version
        self.active_llm = None

    def _view(self, version: int) -> VersionView:
        view = self.versions.get(version)
        if view is None:  # events replayed from the middle of a run
            view = VersionView(version=version, phase=self.phase_name)
            self.versions[version] = view
            self.latest = version if self.latest is None else max(self.latest, version)
        return view

    def _on_StaticCheck(self, ev: StaticCheck) -> None:
        view = self._view(ev.version)
        view.static_ok = ev.ok
        view.static_errors = list(ev.errors)

    def _on_SimStarted(self, ev: SimStarted) -> None:
        view = self._view(ev.version)
        view.sim_started = True
        view.seeds_total = ev.seeds
        view.seeds = {}
        view.sim_done = False

    def _on_SimSeedDone(self, ev: SimSeedDone) -> None:
        view = self._view(ev.version)
        view.sim_started = True
        view.seeds[ev.seed] = ev.ok
        if ev.error:
            view.seed_errors[ev.seed] = ev.error

    def _on_SimSummary(self, ev: SimSummary) -> None:
        view = self._view(ev.version)
        view.sim_started = True
        view.sim_done = True
        view.sim_success, view.sim_total = ev.success, ev.total
        view.median_time_s = ev.median_time_s
        view.refusals = dict(ev.refusals)
        view.failures = list(ev.failures)

    def _on_OperatorPrompt(self, ev: OperatorPrompt) -> None:
        self.prompt = ev

    def _on_RealTrial(self, ev: RealTrial) -> None:
        self.trials.append(ev)
        self.prompt = None
        self._view(ev.version).trials.append(ev)

    def _on_SpeedCandidate(self, ev: SpeedCandidate) -> None:
        self.speed.append(ev)
        view = self._view(ev.version)
        view.speed_time_s, view.speed_accepted, view.speed_reason = ev.time_s, ev.accepted, ev.reason

    def _on_AgentTurn(self, ev: AgentTurn) -> None:
        self.turns.append(ev)

    def _on_SupervisorStarted(self, ev: SupervisorStarted) -> None:
        self.takeover, self.turns, self.prompt = ev, [], None

    def _on_SupervisorFinished(self, ev: SupervisorFinished) -> None:
        self.takeover, self.turns = None, []
        self.takeovers.append(ev)

    def _on_EpisodeDone(self, ev: EpisodeDone) -> None:
        self.episodes.append(ev.record)
        self.turns = [t for t in self.turns if t.episode != len(self.episodes)]

    def _on_BenchProgress(self, ev: BenchProgress) -> None:
        self.bench[ev.model_key] = ev

    def _on_Notice(self, ev: Notice) -> None:
        self.notices.append(ev)

    def _on_RunFinished(self, ev: RunFinished) -> None:
        self.finished = ev
        self.active_llm = None
        self.prompt = None

    # ------------------------------------------------------------------ views
    def elapsed(self, now: float | None = None) -> float:
        if self.started_ts is None:
            return 0.0
        end = self.finished.ts if self.finished else (now if now is not None else self.last_ts)
        return max(0.0, (end or self.started_ts) - self.started_ts)

    def ordered(self) -> list[VersionView]:
        return [self.versions[k] for k in sorted(self.versions)]

    def current(self) -> VersionView | None:
        """The newest version that still has work in flight."""
        if self.latest is None:
            return None
        view = self.versions[self.latest]
        return None if view.complete else view

    def speed_times(self) -> list[float]:
        """Times of every sim-validated candidate, in order (accepted or not)."""
        return [c.time_s for c in self.speed]

    def best_time(self) -> float | None:
        accepted = [c.time_s for c in self.speed if c.accepted]
        if accepted:
            return min(accepted)
        medians = [v.median_time_s for v in self.ordered() if v.median_time_s is not None]
        return medians[-1] if medians else None

    def first_time(self) -> float | None:
        """Median time of the first version that passed the sim threshold (9 of 10)."""
        for view in self.ordered():
            if (
                view.median_time_s is not None
                and view.sim_success is not None
                and view.sim_total
                and view.sim_success >= 0.9 * view.sim_total
            ):
                return view.median_time_s
        return None

    def last_sim(self) -> VersionView | None:
        for view in reversed(self.ordered()):
            if view.sim_done:
                return view
        return None

    def real_counts(self) -> tuple[int, int]:
        return sum(1 for t in self.trials if t.success), len(self.trials)


def views_from_events(events: Iterable[Event]) -> list[VersionView]:
    """Fold events into per-version views (used by the site run viewer and `iteration_tree`)."""
    state = RunState()
    for event in events:
        state.feed(event)
    return state.ordered()
