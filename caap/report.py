"""Build `ReportData` (the single source of truth) from a run directory, and render it as Markdown.

Inputs, all optional so a half-finished run still reports:

    <run_dir>/events.jsonl    every event (synthesis: versions, sim, real trials, speed)
    <run_dir>/episodes.jsonl  EpisodeRecord lines: mode policy|agent, backend sim|real
    <run_dir>/llm.jsonl       LLMRecord lines (calls, tokens, dollars per model)
    <run_dir>/bench.json      the open-vs-closed coder table: a `Bench` dict
                              ({"rows": [...], "seed_policy": {...}, "protocol": {...}}) or a list
                              of per-run results (model_key, passed, iterations, minutes, usd, ...)

If the run directory has no agent episodes (or no bench.json), the newest sibling run directory that
has them is used and a note says so. `caap real run` and `caap sim run --supervisor` write their own run
directories: the ones that ran EXACTLY the final policy of this run (same text, by hash) are read too. Every
real trial counts, good or bad, and the takeovers come from one of these runs. The math follows plan 7.3:

    speedup            = agent median wall / policy median wall
    break-even (time)  = synthesis seconds / (agent seconds - policy seconds)    None if the divisor <= 0
    break-even (cost)  = synthesis dollars / (agent dollars - policy dollars)    None if the divisor <= 0
    cost per 1,000     = agent $ per episode x 1000   |   synthesis $ + policy $ per episode x 1000
    projection         = the agent's token counts at other (closed) models' list prices, labelled

Claim guard: `to_markdown` and every terminal view format only what is in `ReportData`.
"""

from __future__ import annotations

import json
import math
import re
import statistics
from collections import Counter
from collections.abc import Iterable
from dataclasses import replace
from datetime import datetime
from pathlib import Path
from typing import Any

import yaml

from caap.events import EVENT_TYPES, Event
from caap.gate import policy_hash
from caap.paths import config_dir, repo_root, runs_dir
from caap.records import EpisodeRecord, LLMRecord, read_jsonl
from caap.report_schema import (
    AgentSummary,
    Assets,
    Bench,
    BenchRow,
    Comparison,
    ModelInfo,
    PolicySummary,
    ReportData,
    SupervisorSummary,
    Synthesis,
    VersionSummary,
)
from caap.ui import fmt
from caap.ui.state import RunState

SIM_PASS_FRACTION = 0.9  # a policy may touch the arm only after 9 of 10 simulated seeds (the sim gate)

_STAMP = re.compile(r"^\d{8}-\d{6}")


# --------------------------------------------------------------------------- finding runs


def run_dirs(root: Path | None = None) -> list[Path]:
    """Run directories under runs/, oldest first (names start with %Y%m%d-%H%M%S)."""
    root = root or runs_dir()
    if not root.is_dir():
        return []
    dirs = [p for p in root.iterdir() if p.is_dir()]

    def key(path: Path) -> tuple[str, float]:
        match = _STAMP.match(path.name)
        return (match.group(0) if match else "", path.stat().st_mtime)

    return sorted(dirs, key=key)


def latest_run_dir(root: Path | None = None) -> Path | None:
    """The newest directory under runs/ (the stamp in its name decides, not its mtime)."""
    dirs = run_dirs(root)
    return dirs[-1] if dirs else None


# --------------------------------------------------------------------------- reading inputs


def read_events_tolerant(path: Path) -> list[Event]:
    """events.jsonl -> events. Unknown types and broken lines are skipped, never fatal."""
    events: list[Event] = []
    if not path.exists():
        return events
    with path.open(encoding="utf-8") as fh:
        for line in fh:
            line = line.strip()
            if not line:
                continue
            try:
                data = json.loads(line)
                cls = EVENT_TYPES.get(data.pop("type"))
                if cls is not None:
                    events.append(cls(**data))
            except (ValueError, KeyError, TypeError):
                continue
    return events


def _episodes(path: Path) -> list[EpisodeRecord]:
    rows: list[EpisodeRecord] = []
    for row in read_jsonl(path):
        try:
            rows.append(EpisodeRecord.from_dict(row))
        except TypeError:
            continue
    return rows


def _llm_records(path: Path) -> list[LLMRecord]:
    rows: list[LLMRecord] = []
    for row in read_jsonl(path):
        try:
            rows.append(LLMRecord.from_dict(row))
        except TypeError:
            continue
    return rows


def load_models(path: Path | None = None) -> dict[str, dict[str, Any]]:
    """`models:` from config/models.yaml (key -> settings). Empty if the file is missing."""
    path = path or (config_dir() / "models.yaml")
    if not path.exists():
        return {}
    data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    return dict(data.get("models") or {})


pretty_model = fmt.pretty_model


def median(values: Iterable[float | None]) -> float | None:
    xs = [float(v) for v in values if v is not None]
    return statistics.median(xs) if xs else None


def _mean(values: Iterable[float | None]) -> float | None:
    xs = [float(v) for v in values if v is not None]
    return sum(xs) / len(xs) if xs else None


def _relpath(path: Path | None) -> str:
    if path is None:
        return ""
    try:
        return path.resolve().relative_to(repo_root().resolve()).as_posix()
    except ValueError:
        return path.resolve().as_posix()


# --------------------------------------------------------------------------- the math (plan 7.3)


def speedup(agent_wall_s: float | None, policy_wall_s: float | None) -> float | None:
    """Agent median wall time over policy median wall time."""
    if agent_wall_s is None or policy_wall_s is None or policy_wall_s <= 0:
        return None
    return agent_wall_s / policy_wall_s


def breakeven(synthesis: float | None, agent_per_episode: float | None, policy_per_episode: float | None) -> float | None:
    """Whole episodes after which the one-time synthesis has paid for itself, rounded UP: at a ratio of
    2.5 two episodes have not repaid it yet, the third does. None when the policy saves nothing per
    episode (the divisor is zero or negative)."""
    if synthesis is None or agent_per_episode is None or policy_per_episode is None:
        return None
    saved = agent_per_episode - policy_per_episode
    if saved <= 0:
        return None
    return float(math.ceil(synthesis / saved - 1e-9))


def project(agent: AgentSummary, price_in: float, price_out: float) -> float | None:
    """Dollars per episode if the agent's own token counts were billed at these USD-per-1M prices."""
    if agent.tokens_in_per_episode is None and agent.tokens_out_per_episode is None:
        return None
    return (
        (agent.tokens_in_per_episode or 0.0) * price_in + (agent.tokens_out_per_episode or 0.0) * price_out
    ) / 1_000_000


def build_projection(agent: AgentSummary, models: dict[str, dict[str, Any]]) -> list[dict[str, Any]]:
    """The agent's tokens at the list prices of the closed (frontier) models in models.yaml."""
    out: list[dict[str, Any]] = []
    for key, cfg in models.items():
        price = (cfg or {}).get("price_per_mtok")
        if not price or cfg.get("open_weights", False) or key == agent.model_key or cfg.get("provider") == "stub":
            continue
        p_in, p_out = price.get("in"), price.get("out")
        if p_in is None or p_out is None:
            continue
        usd = project(agent, float(p_in), float(p_out))
        if usd is None:
            continue
        out.append(
            {
                "label": f"same token counts at {pretty_model(str(cfg.get('id', key)))} list price (projection)",
                "model_key": key,
                "price_in": float(p_in),
                "price_out": float(p_out),
                "usd_per_episode": usd,
                "usd_per_1000": usd * 1000,
                "projection": True,
            }
        )
    return out


def compare(policy: PolicySummary, synthesis: Synthesis, agent: AgentSummary | None, models: dict[str, dict[str, Any]]) -> Comparison | None:
    """Comparison A. None when there is no agent baseline at all."""
    if agent is None or not agent.episodes:
        return None
    comparison = Comparison()
    comparison.speedup = speedup(agent.median_wall_s, policy.median_time_s)
    comparison.breakeven_episodes_time = breakeven(
        synthesis.minutes * 60 if synthesis.minutes else None, agent.median_wall_s, policy.median_time_s
    )
    has_cost = synthesis.llm_calls > 0 or synthesis.usd > 0  # a free model still repays at once
    comparison.breakeven_episodes_usd = breakeven(
        synthesis.usd if has_cost else None, agent.usd_per_episode, policy.usd_per_episode
    )
    if agent.usd_per_episode is not None:
        comparison.cost_per_1000_agent = agent.usd_per_episode * 1000
    comparison.cost_per_1000_caap = synthesis.usd + policy.usd_per_episode * 1000
    comparison.projection = build_projection(agent, models)
    return comparison


# --------------------------------------------------------------------------- building


def _policy_text(path: Path) -> str | None:
    try:
        return path.read_text(encoding="utf-8")
    except OSError:
        return None


def _final_version(state: RunState, run_dir: Path | None = None) -> int | None:
    """Which version is the final policy. The orchestrator names the file `policy_final.py`, so the
    name alone does not say: then the version file with the same text decides, then the run's own
    message ("v2 passed"), then the last version that passed the sim gate and was not rejected."""
    fin = state.finished
    if fin is not None and fin.policy_path:
        named = Path(fin.policy_path.replace("\\", "/")).name
        match = re.fullmatch(r"policy_v(\d+)\.py", named)
        if match:
            return int(match.group(1))
        if run_dir is not None:
            final_text = _policy_text(Path(fin.policy_path)) or _policy_text(run_dir / named)
            if final_text is not None:
                same = [
                    int(m.group(1))
                    for p in run_dir.glob("policy_v*.py")
                    if (m := re.fullmatch(r"policy_v(\d+)\.py", p.name))
                    and policy_hash(_policy_text(p) or "") == policy_hash(final_text)
                ]
                if same:
                    return max(same)
        said = re.search(r"\bv(\d+)\b", fin.message or "")
        if said and int(said.group(1)) in state.versions:
            return int(said.group(1))
    for view in reversed(state.ordered()):
        passed = view.sim_success is not None and view.sim_total and view.sim_success >= SIM_PASS_FRACTION * view.sim_total
        if view.sim_done and passed and view.speed_accepted is not False:
            return view.version
    last = state.last_sim()
    return last.version if last else (state.latest or None)


def _display_path(raw: str) -> str:
    """A path as the report shows it: relative to the repository when it lives there, with `/`."""
    path = Path(raw.replace("\\", "/"))
    if path.is_absolute():
        try:
            return path.resolve().relative_to(repo_root().resolve()).as_posix()
        except (ValueError, OSError):
            return path.as_posix()
    return path.as_posix()


def _final_rows(mine: list[EpisodeRecord], tag: str | None) -> list[EpisodeRecord]:
    """The policy episodes that belong to the final version (never a mix of versions)."""
    if tag:
        rows = [e for e in mine if e.version == tag]
        if rows:
            return rows
    rows = [e for e in mine if e.version in (None, "", "final")]
    if rows:
        return rows
    return mine if len({e.version for e in mine}) <= 1 else []


def _synthesis(state: RunState, llm: list[LLMRecord]) -> Synthesis:
    synth = Synthesis()
    views = state.ordered()
    if state.started_ts is not None:
        end = state.finished.ts if state.finished else (state.last_ts or state.started_ts)
        synth.minutes = max(0.0, (end - state.started_ts) / 60)
    synth.iterations = len(views)
    synth.sim_runs = sum(1 for v in views if v.sim_done)
    synth.real_trials = len(state.trials)
    at_run_time = {"agent", "supervisor"}  # these calls steer the arm, they did not write the policy
    synth_calls = [r for r in llm if r.purpose not in at_run_time and r.role not in at_run_time]
    if synth_calls:
        synth.llm_calls = len(synth_calls)
        synth.tokens_in = sum(r.tokens_in for r in synth_calls)
        synth.tokens_out = sum(r.tokens_out for r in synth_calls)
        synth.usd = sum(r.usd for r in synth_calls)
    else:  # no llm.jsonl: the events carry the same numbers
        synth.llm_calls, synth.tokens_in, synth.tokens_out, synth.usd = (
            state.llm_calls,
            state.tokens_in,
            state.tokens_out,
            state.usd,
        )
    for view in views:
        trials = view.trials
        synth.versions.append(
            VersionSummary(
                version=view.version,
                phase=view.phase or "correctness",
                sim_success=view.sim_success or 0,
                sim_total=view.sim_total or view.seeds_total or 0,
                median_time_s=view.median_time_s,
                refusals=dict(view.refusals),
                changes=list(view.changes),
                real_success=sum(1 for t in trials if t.success) if trials else None,
                real_total=len(trials) if trials else None,
                accepted=view.speed_accepted if view.speed_accepted is not None else True,
                usd=view.usd,
            )
        )
    return synth


def _policy(
    state: RunState,
    episodes: list[EpisodeRecord],
    agent: AgentSummary | None,
    run_dir: Path | None = None,
) -> PolicySummary:
    policy = PolicySummary()
    fin = state.finished
    totals = dict(fin.totals) if fin is not None else {}
    final = _final_version(state, run_dir)
    if fin is not None and fin.policy_path:
        policy.path = _display_path(fin.policy_path)
    last = state.versions.get(final) if final is not None else None
    if last is not None and last.sim_done:  # the final version's own simulation
        policy.sim_success, policy.sim_total = last.sim_success or 0, last.sim_total or last.seeds_total or 0
    else:  # the orchestrator's totals, else the last simulation there was
        last = state.last_sim()
        policy.sim_success = int(totals.get("sim_success", last.sim_success if last else 0) or 0)
        policy.sim_total = int(totals.get("sim_total", (last.sim_total or last.seeds_total) if last else 0) or 0)

    tag = f"v{final}" if final is not None else None
    mine = [e for e in episodes if e.mode == "policy"]
    final_rows = _final_rows(mine, tag)

    real_rows = [e for e in final_rows if e.backend == "real"]
    if real_rows:  # measured episodes of the final policy win over the run's own trial counts
        policy.real_success, policy.real_total = sum(1 for e in real_rows if e.success), len(real_rows)
    else:  # the trials of the final version made during the run
        trials = [t for t in state.trials if final is None or t.version == final]
        policy.real_success, policy.real_total = sum(1 for t in trials if t.success), len(trials)
        if not trials and "real_total" in totals:
            policy.real_success, policy.real_total = int(totals.get("real_success", 0)), int(totals["real_total"])

    # time per successful episode, motion only; same backend as the agent baseline when we can
    prefer = [agent.backend] if agent is not None and agent.backend else ["real", "sim"]
    policy.median_time_s = None
    for backend in prefer + [b for b in ("real", "sim") if b not in prefer]:
        times = [e.wall_s for e in final_rows if e.backend == backend and e.success]
        if times:
            policy.median_time_s = median(times)
            break
    if policy.median_time_s is None:
        policy.median_time_s = totals.get("median_time_s", state.best_time())
    policy.first_time_s = totals.get("first_time_s", state.first_time())
    policy.floor_s = totals.get("floor_s")
    policy.llm_calls = int(sum(e.llm_calls for e in final_rows)) if final_rows else 0
    policy.usd_per_episode = _mean(e.usd for e in final_rows) or 0.0 if final_rows else 0.0
    return policy


def _supervisor(episodes: list[EpisodeRecord]) -> SupervisorSummary | None:
    """Takeovers in the policy episodes of ONE run, the real arm first when there are both. None when there
    were none. One run, because only there every episode had the supervisor on call."""
    mine = [e for e in episodes if e.mode == "policy"]
    taken = [e for e in mine if e.supervisor]
    if not taken:
        return None
    backend = "real" if any(e.backend == "real" for e in taken) else "sim"
    mine, taken = [e for e in mine if e.backend == backend], [e for e in taken if e.backend == backend]
    data = [dict(e.supervisor or {}) for e in taken]
    spent = sum(float(d.get("usd") or 0.0) for d in data)
    triggers: dict[str, int] = {}
    for d in data:
        name = str(d.get("trigger") or "unknown")
        triggers[name] = triggers.get(name, 0) + 1
    return SupervisorSummary(
        model_key=str(next((d["model_key"] for d in data if d.get("model_key")), "")),
        backend=backend,
        episodes=len(mine),
        policy_success=sum(1 for e in mine if e.success),
        takeovers=len(taken),
        rescued=sum(1 for e in taken if e.rescued),
        median_s=median(float(d["wall_s"]) for d in data if d.get("wall_s")),
        usd_per_takeover=spent / len(taken),
        usd_per_episode=spent / len(mine),
        calls_per_takeover=_mean(float(d.get("llm_calls") or 0) for d in data),
        triggers=triggers,
        rows=[
            {
                "placement": e.placement or (f"seed{e.seed}" if e.seed is not None else ""),
                "version": e.version,
                "trigger": d.get("trigger"),
                "reason": d.get("reason"),
                "diagnosis": d.get("diagnosis") or "",
                "ok": e.rescued,
                "turns": d.get("turns"),
                "wall_s": d.get("wall_s"),
                "usd": d.get("usd"),
                "stopped_by": d.get("stopped_by"),
            }
            for e, d in zip(taken, data)
        ],
    )


def _agent(episodes: list[EpisodeRecord]) -> AgentSummary | None:
    rows = [e for e in episodes if e.mode == "agent"]
    if not rows:
        return None
    real = [e for e in rows if e.backend == "real"]
    chosen = real or rows  # the headline is the arm when it was measured on the arm
    backend = chosen[0].backend
    ok = [e for e in chosen if e.success]
    models = Counter(e.model_key for e in chosen if e.model_key)
    return AgentSummary(
        model_key=models.most_common(1)[0][0] if models else "",
        backend=backend,
        episodes=len(chosen),
        successes=len(ok),
        median_wall_s=median(e.wall_s for e in ok),
        median_llm_s=median(e.llm_s for e in ok),
        median_motion_s=median(e.motion_s for e in ok),
        calls_per_episode=_mean(e.llm_calls for e in chosen),
        tokens_in_per_episode=_mean(e.tokens_in for e in chosen),
        tokens_out_per_episode=_mean(e.tokens_out for e in chosen),
        usd_per_episode=_mean(e.usd for e in chosen),
        rows=[e.to_dict() for e in rows],
    )


def _models(
    llm: list[LLMRecord],
    agent: AgentSummary | None,
    bench: Bench | None,
    catalog: dict[str, dict[str, Any]],
    supervisor: SupervisorSummary | None = None,
) -> list[ModelInfo]:
    roles: dict[str, set[str]] = {}
    for rec in llm:
        roles.setdefault(rec.model_key, set()).add(rec.role)
    if agent is not None and agent.model_key:
        roles.setdefault(agent.model_key, set()).add("agent")
    if supervisor is not None and supervisor.model_key:
        roles.setdefault(supervisor.model_key, set()).add("supervisor")
    for row in (bench.rows if bench else []):
        roles.setdefault(row.model_key, set()).add("bench" if row.open_weights else "bench baseline")
    order = ["coder", "judge", "fast", "supervisor", "agent", "bench", "bench baseline"]
    out: list[ModelInfo] = []
    for key, used in roles.items():
        cfg = catalog.get(key) or {}
        price = cfg.get("price_per_mtok") or {}
        out.append(
            ModelInfo(
                key=key,
                id=str(cfg.get("id", key)),
                provider=str(cfg.get("provider", "")),
                open_weights=bool(cfg.get("open_weights", False)),
                role=", ".join(r for r in order if r in used) or ", ".join(sorted(used)),
                price_in=price.get("in"),
                price_out=price.get("out"),
            )
        )
    return out


def parse_bench(data: Any) -> Bench | None:
    """bench.json -> `Bench`. Accepts the schema's own dict or a list of per-run results."""
    if isinstance(data, dict) and "rows" in data:
        return ReportData.from_dict({"bench": data}).bench
    runs: list[dict[str, Any]] = []
    extra: dict[str, Any] = {}
    if isinstance(data, list):
        runs = [r for r in data if isinstance(r, dict)]
    elif isinstance(data, dict):
        runs = [r for r in (data.get("runs") or data.get("results") or []) if isinstance(r, dict)]
        extra = data
    if not runs:
        return None

    def pick(row: dict[str, Any], *names: str) -> Any:
        for name in names:
            if row.get(name) is not None:
                return row[name]
        return None

    by_model: dict[str, list[dict[str, Any]]] = {}
    for row in runs:
        by_model.setdefault(str(pick(row, "model_key", "model") or "?"), []).append(row)
    bench = Bench(
        seed_policy=extra.get("seed_policy"),
        protocol=dict(extra.get("protocol") or {}),
    )
    for key, rows in by_model.items():
        passed_rows = [r for r in rows if pick(r, "passed", "ok", "success")]
        basis = passed_rows or rows
        minutes = [pick(r, "minutes") if pick(r, "minutes") is not None else (r.get("wall_s", 0) or 0) / 60 for r in basis]
        bench.rows.append(
            BenchRow(
                model_key=key,
                open_weights=bool(pick(rows[0], "open_weights")),
                runs=len(rows),
                passed=len(passed_rows),
                median_iters=median(pick(r, "iterations", "iters") for r in basis),
                median_minutes=median(minutes),
                usd_per_policy=median(pick(r, "usd") for r in basis),
                median_latency_s=median(pick(r, "latency_s", "median_latency_s") for r in rows),
                final_sim_success_median=median(pick(r, "final_sim_success", "sim_success") for r in basis),
                final_cycle_s_median=median(pick(r, "final_cycle_s", "cycle_s") for r in basis),
                reasoning=pick(rows[0], "reasoning"),
                notes=str(pick(rows[0], "notes") or ""),
            )
        )
    return bench


def _find_sibling(run_dir: Path, name: str, wanted: Any) -> Path | None:
    """The newest other run directory whose `name` file satisfies `wanted(path)`."""
    for other in reversed(run_dirs(run_dir.parent)):
        if other.resolve() == run_dir.resolve():
            continue
        candidate = other / name
        if candidate.exists() and wanted(candidate):
            return candidate
    return None


def _ran_policy(run_dir: Path) -> str | None:
    """The policy text a `caap real run` or `caap sim run` directory executed."""
    text = _policy_text(run_dir / "policy.py")
    if text is None:  # older directories only name the file
        paths = [getattr(e, "policy_path", None) for e in read_events_tolerant(run_dir / "events.jsonl")]
        named = next((p for p in reversed(paths) if p), None)
        text = _policy_text(Path(named)) if named else None
    return text


def _same_policy_runs(run_dir: Path, final_text: str | None) -> list[tuple[Path, list[EpisodeRecord]]]:
    """The other run directories that ran exactly this policy text and nothing else, oldest first. A loop run
    (it has policy_v1.py) is never one of them: its episodes belong to its own versions."""
    if final_text is None:
        return []
    wanted = policy_hash(final_text)
    found: list[tuple[Path, list[EpisodeRecord]]] = []
    for other in run_dirs(run_dir.parent):
        if other.resolve() == run_dir.resolve() or (other / "policy_v1.py").exists():
            continue
        rows = [e for e in _episodes(other / "episodes.jsonl") if e.mode == "policy"]
        if rows and policy_hash(_ran_policy(other) or "") == wanted:
            found.append((other, rows))
    return found


def _assets(run_dir: Path) -> Assets:
    assets = Assets(run_dir=_relpath(run_dir))
    svg, events = run_dir / "terminal.svg", run_dir / "events.jsonl"
    assets.terminal_svg = _relpath(svg) if svg.exists() else None
    assets.events_jsonl = _relpath(events) if events.exists() else None
    for video in sorted(run_dir.glob("*.mp4")) + sorted((run_dir / "media").glob("*.mp4")):
        assets.videos[video.stem] = _relpath(video)
    for image in sorted((run_dir / "images").glob("*.png")):
        assets.images[image.stem] = _relpath(image)
    return assets


def build_report(run_dir: str | Path, *, models_path: Path | None = None, search_siblings: bool = True) -> ReportData:
    """Fold a run directory into `ReportData`. Never raises on missing files: the report just has
    fewer sections, and `notes` says what was missing."""
    run_dir = Path(run_dir)
    catalog = load_models(models_path)
    notes: list[str] = []

    events = read_events_tolerant(run_dir / "events.jsonl")
    state = RunState()
    for event in events:
        state.feed(event)
    if not events:
        notes.append("no events.jsonl: synthesis and version data are missing")

    episodes = _episodes(run_dir / "episodes.jsonl")
    if search_siblings and not any(e.mode == "agent" for e in episodes):
        sibling = _find_sibling(run_dir, "episodes.jsonl", lambda p: any(e.mode == "agent" for e in _episodes(p)))
        if sibling is not None:
            episodes += [e for e in _episodes(sibling) if e.mode == "agent"]
            notes.append(f"agent baseline episodes read from {_relpath(sibling.parent)}")
    llm = _llm_records(run_dir / "llm.jsonl")
    supervised = episodes
    if search_siblings:
        fin, final = state.finished, _final_version(state, run_dir)
        final_text = _policy_text(run_dir / "policy_final.py")
        if final_text is None and fin is not None and fin.policy_path:
            final_text = _policy_text(Path(fin.policy_path)) or _policy_text(run_dir / Path(fin.policy_path).name)
        same = _same_policy_runs(run_dir, final_text)
        for other, rows in same:
            real = [e for e in rows if e.backend == "real"]
            if real:  # every one of them: a trial that failed counts like one that worked
                episodes = episodes + [replace(e, version=f"v{final}" if final is not None else e.version) for e in real]
                notes.append(f"{len(real)} real trials of the final policy read from {_relpath(other)}")
        if not any(e.supervisor for e in supervised):
            helped = [(other, rows) for other, rows in same if any(e.supervisor for e in rows)]
            on_arm = [(other, rows) for other, rows in helped if any(e.supervisor and e.backend == "real" for e in rows)]
            if helped:
                other, supervised = (on_arm or helped)[-1]
                notes.append(f"supervisor takeovers read from {_relpath(other)}")

    bench: Bench | None = None
    bench_path = run_dir / "bench.json"
    if not bench_path.exists() and search_siblings:
        bench_path = _find_sibling(run_dir, "bench.json", lambda p: True) or bench_path
        if bench_path.exists():
            notes.append(f"bench table read from {_relpath(bench_path.parent)}")
    if bench_path.exists():
        try:
            bench = parse_bench(json.loads(bench_path.read_text(encoding="utf-8")))
        except (ValueError, OSError):
            notes.append("bench.json could not be read")
    if bench is None and (run_dir / "report.json").exists():
        # a bench table typed into report.json by hand must survive a rebuild of the report
        try:
            kept = ReportData.load(run_dir / "report.json").bench
        except (ValueError, OSError, TypeError):
            kept = None
        if kept is not None and (kept.rows or kept.seed_policy):
            bench = kept
            notes.append("bench table kept from the existing report.json")

    agent = _agent(episodes)
    if agent is not None:
        if agent.successes == 0:
            notes.append("the live agent had no successful episode: speed-up and break-even are undefined")
        elif agent.backend == "real":
            sim_rows = [e for e in episodes if e.mode == "agent" and e.backend == "sim"]
            if sim_rows:
                notes.append(f"agent headline is the arm ({agent.episodes} episodes); {len(sim_rows)} simulated agent episodes are in the rows")
    else:
        notes.append("no live-agent baseline found: comparison A is omitted (run `caap baseline agent`)")

    synthesis = _synthesis(state, llm)
    policy = _policy(state, episodes, agent, run_dir)
    if agent is not None and agent.backend == "real" and not any(
        e.mode == "policy" and e.backend == "real" and e.success for e in episodes
    ):
        notes.append("policy time is not from real episodes: compared against the arm's agent time as is")

    report = ReportData(
        generated_at=datetime.now().astimezone().isoformat(timespec="seconds"),
        illustrative=False,
        task={
            "name": state.run.task if state.run else "",
            "text": state.run.task_text if state.run else "",
            "coder": state.run.coder if state.run else "",
            "judge": state.run.judge if state.run else "",
        },
        synthesis=synthesis,
        policy=policy,
        agent=agent,
        bench=bench,
        supervisor=_supervisor(supervised),
        assets=_assets(run_dir),
        notes=notes,
    )
    report.compare = compare(policy, synthesis, agent, catalog)
    report.models = _models(llm, agent, bench, catalog, report.supervisor)
    return report


def load_or_build(run_dir: str | Path) -> ReportData:
    """The run's report.json when `caap report --json-report` wrote one, else a fresh build."""
    path = Path(run_dir) / "report.json"
    if path.exists():
        try:
            return ReportData.load(path)
        except (ValueError, OSError):
            pass
    return build_report(run_dir)


# --------------------------------------------------------------------------- Markdown


def _md_row(cells: Iterable[Any]) -> str:
    return "| " + " | ".join(str(c).replace("|", "\\|") for c in cells) + " |"


def _md_table(header: list[str], rows: list[list[Any]]) -> list[str]:
    return [_md_row(header), _md_row(["---"] * len(header))] + [_md_row(r) for r in rows] + [""]


def _dash(value: Any, formatter: Any = str) -> str:
    return "-" if value is None else formatter(value)


def _md_cell(text: Any) -> str:
    """Free text (a model's words) inside a Markdown table cell."""
    return fmt.trunc(" ".join(str(text).split()).replace("|", "/"), 220)


def to_markdown(report: ReportData) -> str:
    """REPORT.md. Every figure is formatted from `report` and nothing else."""
    task = report.task or {}
    lines: list[str] = [f"# CaaP report: {task.get('name') or 'run'}", ""]
    if report.illustrative:
        lines += ["> **ILLUSTRATIVE FIXTURE.** These numbers are made up for layout work and are never a result.", ""]
    meta = [f"generated {report.generated_at}" if report.generated_at else "", f"run `{report.assets.run_dir}`" if report.assets.run_dir else ""]
    lines += [" · ".join(m for m in meta if m), ""]
    if task.get("text"):
        lines += [f"Task: {task['text']}", ""]

    policy, synth, agent, comp = report.policy, report.synthesis, report.agent, report.compare
    lines += ["## Result", ""]
    result = [
        ("Policy", f"`{policy.path}`" if policy.path else "-"),
        ("Simulation", f"{policy.sim_success}/{policy.sim_total}" if policy.sim_total else "-"),
        ("Real arm", f"{policy.real_success}/{policy.real_total}" if policy.real_total else "-"),
        ("Time per episode (median, motion only)", _dash(policy.median_time_s, fmt.secs)),
        ("First correct version", _dash(policy.first_time_s, fmt.secs)),
        ("Physical floor at vmax", _dash(policy.floor_s, fmt.secs)),
        ("LLM calls at run time", str(policy.llm_calls)),
        ("Cost per episode at run time", fmt.usd(policy.usd_per_episode)),
    ]
    if report.supervisor is not None:  # the zero is about the policy, and the next section is about its supervisor
        result[-2] = ("LLM calls at run time, by the policy", str(policy.llm_calls))
        result[-1] = ("Cost per episode at run time, by the policy", fmt.usd(policy.usd_per_episode))
    lines += _md_table(["metric", "value"], [[k, v] for k, v in result])

    sup = report.supervisor
    if sup is not None:
        lines += ["## Supervisor: when the policy could not finish", ""]
        lines += _md_table(
            ["metric", "value"],
            [
                ["Policy alone", f"{sup.policy_success}/{sup.episodes} ({sup.backend})"],
                ["Policy with supervisor", f"{sup.policy_success + sup.rescued}/{sup.episodes}"],
                ["Takeovers", f"{sup.takeovers}, {sup.rescued} rescued"],
                ["Supervisor", f"`{sup.model_key}`" if sup.model_key else "-"],
                ["Time per takeover (median)", _dash(sup.median_s, fmt.secs)],
                ["Cost per takeover", _dash(sup.usd_per_takeover, fmt.usd)],
                ["Cost spread over every episode", _dash(sup.usd_per_episode, fmt.usd)],
            ],
        )
        lines += _md_table(
            ["episode", "why it needed help", "what the supervisor found", "result", "turns", "time", "$"],
            [
                [
                    str(r.get("placement") or "-"),
                    _md_cell(f"{r.get('trigger')}: {r.get('reason')}"),
                    _md_cell(r.get("diagnosis") or "-"),
                    "rescued" if r.get("ok") else f"not rescued ({r.get('stopped_by') or 'unknown'})",
                    str(r.get("turns") or "-"),
                    _dash(r.get("wall_s"), fmt.secs),
                    _dash(r.get("usd"), fmt.usd),
                ]
                for r in sup.rows
            ],
        )
        lines += ["The policy's own numbers above never include a rescue.", ""]

    lines += ["## One-time synthesis cost", ""]
    cost = [
        ("Wall-clock", fmt.minutes(synth.minutes)),
        ("Iterations (versions written)", synth.iterations),
        ("Simulation batches", synth.sim_runs),
        ("Real trials", synth.real_trials),
        ("LLM calls", synth.llm_calls),
        ("Tokens in / out", f"{fmt.tokens(synth.tokens_in)} / {fmt.tokens(synth.tokens_out)}"),
        ("Dollars", fmt.usd(synth.usd)),
    ]
    lines += _md_table(["metric", "value"], [[k, v] for k, v in cost])

    if synth.versions:
        lines += ["### Versions", ""]
        rows = []
        for v in synth.versions:
            real = f"{v.real_success}/{v.real_total}" if v.real_total is not None else "-"
            refusals = ", ".join(f"{fmt.refusal(k)} ×{n}" if n > 1 else fmt.refusal(k) for k, n in v.refusals.items()) or "-"
            rows.append(
                [f"v{v.version}", v.phase, f"{v.sim_success}/{v.sim_total}", real, _dash(v.median_time_s, fmt.secs),
                 refusals, fmt.usd(v.usd), "; ".join(v.changes) or "-", "yes" if v.accepted else "no"]
            )
        lines += _md_table(["version", "phase", "sim", "real", "median", "refusals", "$", "what changed", "kept"], rows)

    if agent is not None and agent.episodes:
        lines += ["## A. Live agent vs frozen policy", ""]
        rows = [
            ["Seconds per successful episode (median)", _dash(agent.median_wall_s, fmt.secs), _dash(policy.median_time_s, fmt.secs),
             _dash(comp.speedup if comp else None, lambda x: f"{fmt.ratio(x)} {'faster' if x >= 1 else 'slower'}")],
            ["of which LLM s / motion s", f"{fmt.num(agent.median_llm_s)} / {fmt.num(agent.median_motion_s)}", f"0 / {fmt.num(policy.median_time_s)}", ""],
            ["LLM calls per episode", fmt.num(agent.calls_per_episode), str(policy.llm_calls), ""],
            ["Tokens per episode (in / out)", f"{fmt.tokens(agent.tokens_in_per_episode)} / {fmt.tokens(agent.tokens_out_per_episode)}", "0 / 0", ""],
            ["Cost per episode", _dash(agent.usd_per_episode, fmt.usd), fmt.usd(policy.usd_per_episode), ""],
            [f"Success ({agent.backend})", f"{agent.successes}/{agent.episodes}",
             f"sim {policy.sim_success}/{policy.sim_total}" + (f", real {policy.real_success}/{policy.real_total}" if policy.real_total else ""), ""],
            ["One-time synthesis", "n/a", f"{fmt.minutes(synth.minutes)}, {synth.iterations} iterations, {fmt.usd(synth.usd)}", ""],
            ["Cost per 1,000 episodes", _dash(comp.cost_per_1000_agent if comp else None, fmt.usd),
             f"{fmt.usd(comp.cost_per_1000_caap)} (synthesis only)" if comp and comp.cost_per_1000_caap is not None else "-", ""],
        ]
        lines += _md_table(["", f"Live agent ({agent.model_key or 'model'})", "CaaP policy", "Delta"], rows)
        if comp is not None:
            t, c = comp.breakeven_episodes_time, comp.breakeven_episodes_usd
            lines.append(
                "Break-even: "
                + (f"{fmt.num(t, 0)} {fmt.plural(t, 'episode')} on time" if t is not None else "not defined on time")
                + ", "
                + (f"{fmt.num(c, 0)} {fmt.plural(c, 'episode')} on cost" if c is not None else "not defined on cost")
                + " (synthesis repaid)."
            )
            lines.append("")
            for item in comp.projection:
                lines.append(f"- **Projection:** {item.get('label', 'projection')}: {fmt.usd(item.get('usd_per_episode'))} per episode, {fmt.usd(item.get('usd_per_1000'))} per 1,000 episodes.")
            if comp.projection:
                lines.append("")

    if report.bench is not None and (report.bench.rows or report.bench.seed_policy):
        lines += ["## B. Open vs closed coders (simulation only)", ""]
        names = {m.key: pretty_model(m.id) for m in report.models}
        rows = []
        for r in report.bench.rows:
            name = names.get(r.model_key, r.model_key) + (f" (reasoning {r.reasoning})" if r.reasoning else "")
            rows.append([name, "open" if r.open_weights else "closed", f"{r.passed}/{r.runs}", _dash(r.median_iters, fmt.num),
                         _dash(r.median_minutes, fmt.num), _dash(r.usd_per_policy, fmt.usd), _dash(r.median_latency_s, fmt.secs),
                         _dash(r.final_sim_success_median, lambda x: f"{fmt.num(x)}/10"), _dash(r.final_cycle_s_median, fmt.secs)])
        seed = report.bench.seed_policy
        if seed:
            rows.append(["no model (scripted seed policy)", "-", "-", "-", "-", "$0", "-", f"{seed.get('success')}/{seed.get('total')}", _dash(seed.get('cycle_s'), fmt.secs)])
        lines += _md_table(["coder", "weights", "passed", "iterations", "minutes", "$ per policy", "latency", "final sim", "cycle"], rows)
        if report.bench.protocol:
            lines.append("Protocol: " + ", ".join(f"{k.replace('_', ' ')} {v}" for k, v in report.bench.protocol.items()) + ".")
            lines.append("")

    if report.models:
        lines += ["## Models", ""]
        rows = [[m.key, m.id, m.provider, "open" if m.open_weights else "closed", m.role,
                 _dash(m.price_in, fmt.usd), _dash(m.price_out, fmt.usd)] for m in report.models]
        lines += _md_table(["key", "id", "provider", "weights", "role", "$ in / 1M", "$ out / 1M"], rows)

    if report.assets.run_dir or report.assets.videos:
        lines += ["## Assets", ""]
        for label, value in (("Run directory", report.assets.run_dir), ("Terminal recording", report.assets.terminal_svg), ("Events", report.assets.events_jsonl)):
            if value:
                lines.append(f"- {label}: `{value}`")
        for name, path in report.assets.videos.items():
            lines.append(f"- Video {name}: `{path}`")
        lines.append("")

    method = [
        "Seconds are medians over successful episodes; tokens and dollars per episode are means over every attempt.",
        "Break-even = synthesis cost / (agent cost per episode - policy cost per episode), rounded up to a whole episode, undefined when the policy saves nothing.",
        "Projections reuse the agent's measured token counts at list prices from config/models.yaml and are not measurements.",
    ]
    lines += ["## Notes", ""] + [f"- {n}" for n in (list(report.notes) + method)] + [""]
    return "\n".join(lines).rstrip("\n") + "\n"


def write_markdown(report: ReportData, run_dir: str | Path) -> Path:
    path = Path(run_dir) / "REPORT.md"
    path.write_text(to_markdown(report), encoding="utf-8", newline="\n")
    return path


def write_json(report: ReportData, run_dir: str | Path) -> Path:
    path = Path(run_dir) / "report.json"
    report.save(path)
    return path


__all__ = [
    "breakeven",
    "build_projection",
    "build_report",
    "latest_run_dir",
    "load_models",
    "load_or_build",
    "median",
    "parse_bench",
    "pretty_model",
    "project",
    "read_events_tolerant",
    "run_dirs",
    "speedup",
    "to_markdown",
    "write_json",
    "write_markdown",
]
