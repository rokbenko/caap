"""Renderers: pure event consumers. They subscribe to `caap.events.EventBus` and turn the one event
stream into a terminal experience. They never import orchestrator code and never run anything.

* `RichRenderer`  a Live layout (header, phases, per-version iteration tree, diff of the latest
                  version, sim bar, trials, speed sparkline, running tokens and dollars, the
                  operator prompt). Finished things are *committed* above the live region so the
                  scrollback is a clean transcript; only work in flight is repainted. One printer:
                  the EventBus dispatcher thread; the refresh thread only reads state.
* `PlainRenderer` one ASCII line per event, no colour (`--ui plain`, non-TTY, NO_COLOR).
* `JsonRenderer`  event dicts as JSON lines on stdout (`--json`).

    bus = EventBus([make_renderer(opts, console), JsonlWriter(run_dir / "events.jsonl")])
"""

from __future__ import annotations

import json
import os
import sys
import threading
import time
import weakref
from collections.abc import Callable
from pathlib import Path
from typing import IO, Any

from rich.console import Console, Group, RenderableType
from rich.live import Live
from rich.text import Text

from caap.events import Event, RunFinished
from caap.ui import components as c
from caap.ui import fmt, theme
from caap.ui.console import live_ok, make_console, recorder, save_recording
from caap.ui.state import RunState, VersionView

_ACTIVE: weakref.ReferenceType[RichRenderer] | None = None


def active_renderer() -> RichRenderer | None:
    """The running Rich renderer, if any (so a key prompt can pause the Live view)."""
    return _ACTIVE() if _ACTIVE is not None else None


# --------------------------------------------------------------------------- Rich


class RichRenderer:
    """Live layout on a real terminal. Use as an EventBus subscriber, then `close()`."""

    def __init__(
        self,
        console: Console,
        *,
        live: bool | None = None,
        run_dir: str | Path | None = None,
        save: bool = True,
    ) -> None:
        global _ACTIVE
        self.console = console
        self.state = RunState()
        self.run_dir: Path | None = Path(run_dir) if run_dir else None
        self.save = save
        self.use_live = live_ok(console) if live is None else bool(live)
        self._state_lock = threading.RLock()  # guards `state` and the committed bookkeeping
        self._io = threading.RLock()  # serialises everything written to the terminal
        self._live: Live | None = None
        self._rec = recorder(min(console.width, theme.WIDTH))  # replayed into terminal.svg/html
        self._committed: set[int] = set()
        self._trials_committed = 0
        self._trials_seen = 0
        self._trial_rows_open = False
        self._speed_committed = 0
        self._episodes_committed = 0
        self._phase = ""
        self._diff_version: int | None = None
        self._closed = False
        self._paused = False
        self._prompt_shown: Any = None  # the OperatorPrompt already printed by pause()
        self._was_recording = console.record
        _ACTIVE = weakref.ref(self)

    # ------------------------------------------------------------------ subscriber
    def __call__(self, event: Event) -> None:
        if self._closed:
            return
        with self._io:
            try:
                blocks = self._apply(event)
                for block in blocks:
                    self._print(block)
            except Exception as exc:  # a renderer must never lose an event or kill the run
                self._fallback(event, exc)
            if event.kind == "RunFinished":
                self._finish()
            elif self.use_live and not self._paused and self._live is None and self.state.run is not None:
                self._start_live()

    def _fallback(self, event: Event, exc: Exception) -> None:
        """Show the event as a plain line when the pretty version could not be built."""
        try:
            line = plain_line(event, timestamps=False)
            self.console.print(Text(f" ! {line}  [{type(exc).__name__}]", style=theme.S_WARN), markup=False)
        except Exception:  # pragma: no cover - last resort: stay silent
            pass

    # ------------------------------------------------------------------ state -> blocks
    def _apply(self, ev: Event) -> list[RenderableType]:
        out: list[RenderableType] = []
        with self._state_lock:
            st = self.state
            st.feed(ev)
            kind = ev.kind
            if kind == "RunStarted":
                out.append(c.header_panel(ev))
            elif kind == "PhaseStarted":
                out += self._flush_phase()
                self._phase = ev.name  # type: ignore[attr-defined]
                self._diff_version = None
                out.append(c.phase_rule_for(ev.name, ev.index, ev.total))  # type: ignore[attr-defined]
            elif kind == "CodeProposed":
                self._diff_version = ev.version if ev.diff else None  # type: ignore[attr-defined]
            elif kind == "RealTrial":
                # each trial is committed as it lands, so the transcript stays chronological
                out.append(c.trial_table([ev], header=self._trials_committed == 0))
                self._trials_committed = len(st.trials)
                self._trial_rows_open = True
            elif kind == "LLMCall" and ev.status == "failed":  # type: ignore[attr-defined]
                reason = ev.error or "unknown error"  # type: ignore[attr-defined]
                out.append(Group(c.notice_line("warn", f"{ev.role} call failed: {reason}"), Text("")))  # type: ignore[attr-defined]
            elif kind == "Notice":
                out.append(Group(c.notice_line(ev.level, ev.message), Text("")))  # type: ignore[attr-defined]
            elif kind == "SupervisorStarted":
                out.append(c.supervisor_started_panel(ev))
            elif kind == "AgentTurn" and st.takeover is not None:
                out.append(c.supervisor_turn_line(ev))  # every step of a takeover stays in the transcript
            elif kind == "SupervisorFinished":
                out.append(c.supervisor_finished_panel(ev))
            elif kind == "RunFinished":
                out += self._flush_phase()
                out.append(self._result(ev))  # type: ignore[arg-type]
            out += self._commit_completed()
        return out

    def _commit_completed(self) -> list[RenderableType]:
        out: list[RenderableType] = []
        for view in self.state.ordered():
            if view.version in self._committed:
                continue
            if not view.complete:
                break  # keep the transcript in version order
            out.append(self._version_block(view))
            self._committed.add(view.version)
        return out

    def _version_block(self, view: VersionView, frozen: bool = False) -> RenderableType:
        return Group(c.version_block(view, frozen=frozen), Text(""))

    def _flush_phase(self) -> list[RenderableType]:
        """Commit whatever the phase that is ending still holds in the live region."""
        st = self.state
        out: list[RenderableType] = []
        for view in st.ordered():
            if view.version not in self._committed:
                out.append(self._version_block(view, frozen=not view.complete))
                self._committed.add(view.version)
        if self._trial_rows_open:  # the trial rows were printed one by one: close them with a blank line
            out.append(Text(""))
            self._trial_rows_open = False
            self._trials_committed = 0  # the next real phase starts a new table with its own header
            self._trials_seen += len(st.trials)
        new_speed = st.speed[self._speed_committed :]
        if new_speed:
            out += [self._speed_line(st), Text("")]
            self._speed_committed = len(st.speed)
        new_episodes = st.episodes[self._episodes_committed :]
        if new_episodes:
            out.append(c.episodes_table(st.episodes))
            self._episodes_committed = len(st.episodes)
        if st.bench and self._phase == "bench":
            out.append(c.bench_progress_table(list(st.bench.values())))
        return out

    def _speed_line(self, st: RunState) -> Text:
        """`Speed  ▇▆▃▂  14.2 s -> 7.9 s · 1.8x faster`, starting from the first correct version."""
        times = st.speed_times()
        accepted = [cand.accepted for cand in st.speed]
        first = st.first_time()
        if first is not None:
            times, accepted = [first] + times, [True] + accepted
        return Text.assemble(" " * theme.INDENT, ("Speed", "bold"), "  ", c.speed_sparkline(times, accepted))

    def _result(self, fin: RunFinished) -> RenderableType:
        st = self.state
        sim_only = bool(st.run.sim_only) if st.run else False
        path = fin.policy_path or ""
        if fin.ok and path:
            nxt = [f"caap sim run {path}" if sim_only else f"caap real run {path}", "caap report --compare"]
        elif fin.ok:
            nxt = ["caap report --compare"]
        else:
            nxt = ["caap report", "caap doctor"]
        return c.result_panel(
            fin.ok, c.run_summary_rows(st), nxt, message=fin.message if fin.message else ""
        )

    # ------------------------------------------------------------------ live region
    def _live_parts(self) -> RenderableType:
        """What is still in flight. Called from the Live refresh thread: read-only."""
        st = self.state
        now = time.time()
        parts: list[RenderableType] = []

        pending = [v for v in st.ordered() if v.version not in self._committed]
        for view in pending:
            parts += [c.version_block(view), Text("")]

        llm = st.active_llm
        if llm is not None:
            next_version = (max(st.versions) + 1) if st.versions else 1
            if llm.role == "coder":
                label = "revising" if st.versions else "writing"
                version = next_version
            else:
                label = {"judge": "judging", "fast": "triaging", "agent": "thinking"}.get(llm.role, llm.role)
                version = None
            parts += [c.llm_spinner(label, llm.model, llm.ts, version=version, now=now), Text("")]

        diff_view = st.versions.get(self._diff_version) if self._diff_version else None
        if diff_view is not None and diff_view.diff:
            # the diff gets whatever height is left: a short terminal must never push the
            # in-flight version off the bottom (Live would crop it)
            reserve = 8 + (4 if st.prompt is not None else 0) + (2 if st.speed else 0)
            room = min(theme.DIFF_LINES, self.console.height - self._height_of(parts) - reserve)
            if room >= 3:
                prev = diff_view.version - 1
                arrow = theme.g().to
                parts.append(c.diff_panel(diff_view.diff, room, title=f"v{prev} {arrow} v{diff_view.version}"))
                parts.append(Text(""))

        if st.prompt is not None and st.prompt is not self._prompt_shown:
            title = self._prompt_title()
            parts.append(c.operator_panel(st.prompt.message, st.prompt.keys, title))
        speed = st.speed[self._speed_committed :]
        if speed:
            parts += [self._speed_line(st), Text("")]
        if st.turns and st.takeover is None:
            parts += [c.agent_turn_line(st.turns[-1]), Text("")]
        if st.episodes[self._episodes_committed :]:
            parts.append(c.episodes_table(st.episodes))
        if st.bench and self._phase == "bench":
            parts.append(c.bench_progress_table(list(st.bench.values())))

        phase = ""
        if st.phase_name:
            title = theme.PHASES.get(st.phase_name, (st.phase_name, ""))[0].lower()
            phase = f"phase {st.phase_index}/{st.phase_total} {title}"
        parts.append(
            c.status_line(
                st.elapsed(now),
                phase=phase,
                calls=st.llm_calls,
                tokens_in=st.tokens_in,
                tokens_out=st.tokens_out,
                usd=st.usd,
            )
        )
        return c.fit(Group(*parts))

    @property
    def recorder(self) -> Console:
        """The transcript console: committed blocks, ready for `save_recording`."""
        return self._rec

    def emit(self, renderable: RenderableType) -> None:
        """Print one extra block (a command's own table, say) to the screen and the transcript,
        above the Live region."""
        with self._io:
            self._print(renderable)

    def _height_of(self, parts: list[RenderableType]) -> int:
        """Rows these blocks take at the current width."""
        if not parts:
            return 0
        options = self.console.options.update(width=min(self.console.width, theme.WIDTH))
        return len(self.console.render_lines(Group(*parts), options, pad=False))

    def _prompt_title(self) -> str:
        st = self.state
        sep = theme.g().sep
        budget = None
        if st.trials:
            budget = st.trials[-1].budget
        elif st.run is not None:
            budget = (st.run.budgets or {}).get("real_trials")
        index = len(st.trials) + 1
        title = f"Trial {index}" + (f" / {fmt.num(budget)}" if budget else "")
        if st.latest is not None:
            title += f" {sep} v{st.latest}"
        return title

    def _build_live(self) -> RenderableType:
        with self._state_lock:
            return self._live_parts()

    # ------------------------------------------------------------------ terminal I/O
    def _start_live(self) -> None:
        if self._live is not None or not self.use_live:
            return
        if self.console.record:  # Live repaints must not pile up in the console's recording
            self.console.record = False
        redirect = self.console.file in (sys.stdout, sys.stderr, sys.__stdout__, sys.__stderr__)
        live = Live(
            get_renderable=self._build_live,
            console=self.console,
            refresh_per_second=theme.REFRESH_HZ,
            transient=True,
            redirect_stdout=redirect,
            redirect_stderr=redirect,
        )
        try:
            live.start()
        except Exception:  # a terminal that cannot do Live: keep the transcript, lose the animation
            self.use_live = False
            self._restore_recording()
            return
        self._live = live

    def _stop_live(self) -> None:
        live, self._live = self._live, None
        if live is not None:
            try:
                live.stop()  # transient: the live region is erased, committed blocks stay
            except Exception:  # pragma: no cover - never let a terminal quirk kill the run
                pass

    def _print(self, renderable: RenderableType) -> None:
        try:
            self.console.print(renderable)
        except UnicodeEncodeError:  # a console that cannot show a glyph must not kill the run
            theme.use_ascii(True)
            self.console.print(Text("(output contained characters this console cannot show)"))
        self._rec.print(renderable)

    # ------------------------------------------------------------------ operator keys
    def pause(self) -> None:
        """Stop the Live view before reading operator keys: the screen is left clean and the
        operator prompt stays on it (printed once, above where the Live view will resume)."""
        with self._io:
            self._paused = True
            self._stop_live()
            with self._state_lock:
                prompt = self.state.prompt
                title = self._prompt_title() if prompt is not None else ""
            if prompt is not None and prompt is not self._prompt_shown:
                self._print(c.operator_panel(prompt.message, prompt.keys, title))
                self._prompt_shown = prompt

    def resume(self) -> None:
        """Restart the Live view after the key was read."""
        with self._io:
            self._paused = False
            if self.use_live and not self._closed and self.state.run is not None and self.state.finished is None:
                self._start_live()

    # ------------------------------------------------------------------ end of run
    def _finish(self) -> None:
        self._stop_live()
        self._restore_recording()
        if self.save:
            self.save_recording()

    def save_recording(
        self, svg: str | Path | None = None, html: str | Path | None = None
    ) -> list[Path]:
        """Write the transcript (committed blocks only) as terminal.svg and terminal.html. Default
        target: the run directory announced by `RunStarted`."""
        if svg is None and html is None:
            run_dir = self.run_dir
            if run_dir is None and self.state.run is not None and self.state.run.run_dir:
                run_dir = Path(self.state.run.run_dir)
            if run_dir is None or not run_dir.is_dir():
                return []
            svg, html = run_dir / "terminal.svg", run_dir / "terminal.html"
        title = "caap run"
        if self.state.run is not None and self.state.run.task:
            title = f"caap run --task {self.state.run.task}"
        return save_recording(self._rec, svg=svg, html=html, title=title)

    def _restore_recording(self) -> None:
        if self._was_recording:
            self.console.record = True

    def close(self) -> None:
        """Stop the Live view; safe to call twice and after `RunFinished`. A run that ends without
        a `RunFinished` (Ctrl-C, a crash) keeps what was in flight: it is committed to the
        scrollback instead of vanishing with the Live region, and the recording is saved."""
        if self._closed:
            return
        with self._io:
            self._closed = True
            self._stop_live()
            unfinished = self.state.run is not None and self.state.finished is None
            if unfinished:
                try:
                    for block in self._flush_phase():
                        self._print(block)
                    if self.save:
                        self.save_recording()
                except Exception:  # pragma: no cover - closing must never raise
                    pass
            self._restore_recording()


# --------------------------------------------------------------------------- Plain


_ascii = theme.ascii_text


def plain_line(ev: Event, *, timestamps: bool = True) -> str:
    """One ASCII line for one event (grep-friendly: the same words in every run)."""
    d = ev.to_dict()
    kind = ev.kind
    body: str
    if kind == "RunStarted":
        bits = [f"task={d['task']}"]
        for key in ("coder", "judge", "provider"):
            if d.get(key):
                bits.append(f"{key}={d[key]!r}")
        if d.get("sim_only"):
            bits.append("sim_only=yes")
        phrases = c.budget_phrases(d.get("budgets"))
        if phrases:
            bits.append("budget=" + ", ".join(phrases))
        if d.get("run_dir"):
            bits.append(f"run_dir={d['run_dir']}")
        body = "run started: " + " ".join(bits)
    elif kind == "PhaseStarted":
        title, sub = theme.PHASES.get(d["name"], (d["name"].upper(), ""))
        body = f"phase {d['index']}/{d['total']}: {title}" + (f" ({sub})" if sub else "")
    elif kind == "LLMCall":
        body = f"llm {d['role']} {d['status']}: model={d['model']} purpose={d['purpose']}"
        if d["status"] == "finished":
            body += (
                f" latency={fmt.secs(d['latency_s'])} tokens={d['tokens_in']}+{d['tokens_out']}"
                f" usd={fmt.usd(d['usd'])}"
            )
        if d.get("error"):
            body += f" error={fmt.trunc(d['error'], 120)}"
    elif kind == "CodeProposed":
        changes = "; ".join(d["changes"]) or "no change notes"
        body = f"v{d['version']} proposed: {fmt.trunc(changes, 200)}"
        if d["lessons"]:
            body += " | lessons: " + fmt.trunc("; ".join(d["lessons"]), 160)
        if d["diff"]:
            added, removed = c.diff_stats(d["diff"])
            body += f" | diff +{added} -{removed}"
    elif kind == "StaticCheck":
        body = f"v{d['version']} static check " + (
            "ok" if d["ok"] else "FAILED: " + fmt.trunc("; ".join(d["errors"]), 200)
        )
    elif kind == "SimStarted":
        body = f"v{d['version']} sim started: {d['seeds']} seeds"
    elif kind == "SimSeedDone":
        body = f"v{d['version']} seed {d['seed']}: " + ("ok" if d["ok"] else "FAILED")
        if d.get("time_s") is not None:
            body += f" {fmt.secs(d['time_s'])}"
        if d.get("error"):
            body += f" error={fmt.trunc(d['error'], 120)}"
    elif kind == "SimSummary":
        body = f"v{d['version']} sim {d['success']}/{d['total']}"
        if d.get("median_time_s") is not None:
            body += f" median {fmt.secs(d['median_time_s'])}"
        if d["refusals"]:
            body += " refusals: " + ", ".join(
                f"{fmt.refusal(k)} x{n}" if n > 1 else fmt.refusal(k) for k, n in d["refusals"].items()
            )
        if d["failures"]:
            body += " failures: " + fmt.trunc("; ".join(d["failures"]), 200)
    elif kind == "OperatorPrompt":
        body = f"operator: keys=[{', '.join(d['keys'])}] {d['message']}"
    elif kind == "RealTrial":
        body = f"v{d['version']} real trial {d['index']}/{d['budget']}: " + ("ok" if d["success"] else "FAILED")
        if d.get("human"):
            body += f" human={d['human']}"
        if d.get("vision_ok") is not None:
            body += " vision=" + ("ok" if d["vision_ok"] else "FAILED")
        if d.get("duration_s") is not None:
            body += f" time={fmt.secs(d['duration_s'])}"
        if d.get("track_err_deg") is not None:
            body += f" track_err={d['track_err_deg']:.1f}deg"
        if d.get("xy_offset_cm"):
            body += f" offset={d['xy_offset_cm'][0]:+.1f},{d['xy_offset_cm'][1]:+.1f}cm"
        body += f" recoveries={d['recoveries']}"
    elif kind == "SpeedCandidate":
        body = f"v{d['version']} speed candidate {fmt.secs(d['time_s'])}: " + (
            "accepted" if d["accepted"] else "rejected"
        )
        if d.get("reason"):
            body += f" ({fmt.trunc(d['reason'], 120)})"
    elif kind == "AgentTurn":
        body = (
            f"agent episode {d['episode']} turn {d['turn']}: llm {fmt.secs(d['llm_s'])}"
            f" motion {fmt.secs(d['motion_s'])}"
        )
        if d.get("snippet"):
            body += f" | {fmt.trunc(d['snippet'], 100)}"
        if d.get("result"):
            body += f" -> {fmt.trunc(d['result'], 100)}"
    elif kind == "SupervisorStarted":
        body = (
            f"supervisor takes over episode {d['episode']}: trigger={d['trigger']} reason={fmt.trunc(d['reason'], 160)!r}"
            f" supervisor={d['supervisor']!r} limit={d['max_turns']} turns, {fmt.secs(d['max_s'])}"
        )
    elif kind == "SupervisorFinished":
        body = (
            f"supervisor finished episode {d['episode']}: "
            + ("RESCUED" if d["ok"] else "NOT RESCUED")
            + f" turns={d['turns']} wall={fmt.secs(d['wall_s'])} usd={fmt.usd(d['usd'])}"
            + (f" stopped_by={d['stopped_by']!r}" if d.get("stopped_by") and not d["ok"] else "")
            + f" | diagnosis: {fmt.trunc(d.get('diagnosis') or 'none given', 220)}"
        )
    elif kind == "EpisodeDone":
        r = d["record"]
        body = (
            f"episode done: {r.get('mode', '?')} {r.get('backend', '?')} "
            + ("ok" if r.get("success") else "FAILED")
            + f" wall={fmt.secs(r.get('wall_s'))} llm={fmt.secs(r.get('llm_s'))}"
            f" calls={r.get('llm_calls', 0)} usd={fmt.usd(r.get('usd', 0.0))}"
        )
    elif kind == "BenchProgress":
        body = (
            f"bench {d['model_key']} run {d['run']}/{d['runs']}: {d['status']}"
            f" iterations={d['iterations']} usd={fmt.usd(d['usd'])} minutes={fmt.num(d['minutes'])}"
        )
    elif kind == "Notice":
        body = f"{d['level']}: {d['message']}"
    elif kind == "RunFinished":
        body = "run finished: " + ("ok" if d["ok"] else "FAILED")
        if d.get("policy_path"):
            body += f" policy={d['policy_path']}"
        if d.get("totals"):
            body += " " + " ".join(f"{k}={v}" for k, v in d["totals"].items())
        if d.get("message"):
            body += f" | {fmt.trunc(d['message'], 200)}"
    else:  # an event type added after this renderer was written
        body = f"{kind}: " + " ".join(f"{k}={v}" for k, v in d.items() if k not in ("ts", "type"))
    line = _ascii(" ".join(body.split()))
    return f"{fmt.wall_time(ev.ts)}  {line}" if timestamps else line


class PlainRenderer:
    """One line per event, no colour, ASCII only. For `--ui plain`, pipes, CI logs and NO_COLOR."""

    def __init__(self, console: Console | None = None, *, stream: IO[str] | None = None, timestamps: bool = True) -> None:
        self._stream = stream if stream is not None else (console.file if console is not None else sys.stdout)
        self._timestamps = timestamps
        self._lock = threading.Lock()
        self.state = RunState()

    def __call__(self, event: Event) -> None:
        try:
            self.state.feed(event)
            line = plain_line(event, timestamps=self._timestamps)
        except Exception:  # keep the line, lose the prettiness
            line = _ascii(f"{event.kind}: {event.to_dict()}")
        with self._lock:
            print(line, file=self._stream, flush=True)

    def close(self) -> None:
        try:
            self._stream.flush()
        except Exception:  # pragma: no cover
            pass


# --------------------------------------------------------------------------- JSON


class JsonRenderer:
    """`--json`: every event as one JSON line on stdout, nothing else."""

    def __init__(self, stream: IO[str] | None = None) -> None:
        self._stream = stream if stream is not None else sys.stdout
        self._lock = threading.Lock()

    def __call__(self, event: Event) -> None:
        data = event.to_dict()
        try:
            line = json.dumps(data, ensure_ascii=False)
            line.encode(getattr(self._stream, "encoding", None) or "utf-8")
        except (UnicodeEncodeError, LookupError):
            line = json.dumps(data, ensure_ascii=True)  # a console that cannot show the text
        with self._lock:
            print(line, file=self._stream, flush=True)

    def close(self) -> None:
        try:
            self._stream.flush()
        except Exception:  # pragma: no cover
            pass


# --------------------------------------------------------------------------- factory


def plain_wanted(opts: Any, console: Console) -> bool:
    """`--ui plain`, `--no-color`, NO_COLOR or anything that is not a real terminal."""
    ui = str(getattr(opts, "ui", "rich") or "rich").lower()
    return (
        ui == "plain"
        or bool(getattr(opts, "no_color", False))
        or bool(os.environ.get("NO_COLOR"))
        or not live_ok(console)
    )


def make_renderer(
    opts: Any = None,
    console: Console | None = None,
    *,
    run_dir: str | Path | None = None,
) -> Callable[[Event], None]:
    """The EventBus subscriber for this invocation: JSON lines, plain lines or the Live layout.
    The returned object is callable and has `.close()`."""
    if bool(getattr(opts, "json", False)):
        return JsonRenderer()  # type: ignore[return-value]
    console = console or make_console(opts)
    if plain_wanted(opts, console):
        return PlainRenderer(console)  # type: ignore[return-value]
    return RichRenderer(console, run_dir=run_dir)  # type: ignore[return-value]
