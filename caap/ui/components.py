"""Pure functions that return Rich renderables. They never print and never read the clock unless
you let them (`now=`), so a test, `caap ui demo`, the Live renderer and `caap report` all use the
same pieces. Colours, glyphs and widths come from `caap.ui.theme` only.

Rules borrowed from CrewAI: a panel is `Panel(content, title=..., border_style=..., padding=(1, 2))`;
labels are plain, values carry colour; colour means state (cyan started, yellow in progress, green
done, coral failed, magenta LLM); a blank line follows every panel; long values are truncated.
"""

from __future__ import annotations

import time
from collections.abc import Iterable, Mapping, Sequence
from typing import Any

from rich.align import Align
from rich.cells import cell_len
from rich.console import Console, ConsoleOptions, Group, RenderableType, RenderResult
from rich.constrain import Constrain
from rich.markdown import Markdown
from rich.measure import Measurement
from rich.padding import Padding
from rich.panel import Panel
from rich.style import Style
from rich.syntax import Syntax, SyntaxTheme
from rich.table import Table
from rich.text import Text

from caap.types import CheckResult
from caap.ui import fmt, theme
from caap.ui.state import RunState, VersionView, views_from_events

# --------------------------------------------------------------------------- small helpers


def _get(obj: Any, name: str, default: Any = None) -> Any:
    """Attribute or key access, so components take events, dataclasses or plain dicts."""
    if obj is None:
        return default
    if isinstance(obj, Mapping):
        return obj.get(name, default)
    return getattr(obj, name, default)


def _line(*parts: Any, no_wrap: bool = True) -> Text:
    """One tree/table line: `(text, style)` tuples and plain strings, truncated with an ellipsis."""
    text = Text.assemble(*parts)
    text.no_wrap = no_wrap
    text.overflow = "ellipsis"
    return text


def fit(renderable: RenderableType, width: int = theme.WIDTH) -> RenderableType:
    """Cap a block's width: it follows a narrow terminal but never stretches across a wide one."""
    return Constrain(renderable, width=width)


def spaced(renderable: RenderableType) -> RenderableType:
    """A blank line after the block (CrewAI prints one after every panel)."""
    return Group(renderable, Text(""))


def block(renderable: RenderableType) -> RenderableType:
    return spaced(fit(renderable))


def _table(**kwargs: Any) -> Table:
    """A Rich table with the house spacing: two spaces between columns, never four."""
    kwargs.setdefault("collapse_padding", True)
    kwargs.setdefault("border_style", theme.MUTED)  # the rule under the header
    return Table(**kwargs)


def _kv_grid(rows: Sequence[tuple[str, RenderableType | str]], label_w: int = theme.LABEL_W) -> Table:
    """Label/value rows: bold labels, coloured values (the body of CrewAI's panels)."""
    grid = Table.grid(padding=(0, 2))
    grid.add_column(style=theme.LABEL, no_wrap=True, min_width=label_w)
    grid.add_column(overflow="fold")
    for label, value in rows:
        grid.add_row(label, value)
    return grid


def _icon(kind: str) -> Text:
    """State icon: pass/warn/fail/info/pending."""
    gl = theme.g()
    table = {
        "pass": (gl.ok, theme.S_DONE),
        "ok": (gl.ok, theme.S_DONE),
        "fail": (gl.fail, theme.S_FAIL),
        "warn": (gl.warn, theme.S_WARN),
        "info": (gl.info, theme.S_INFO),
        "run": (theme.spin(), theme.S_PROGRESS),
        "pending": (gl.pending, theme.S_MUTED),
        "arrow": (gl.arrow, theme.S_MUTED),
        "dot": (gl.dot, theme.S_INFO),
    }
    glyph, style = table[kind]
    return Text(glyph, style=style)


def _sep() -> tuple[str, str]:
    return (f" {theme.g().sep} ", theme.S_MUTED)


def _model_text(label: str) -> Text:
    """'Nemotron 3.5 Super VL via Nebius Token Factory' -> model in magenta, provider muted."""
    label = theme.safe(label)
    for token in (" via ", f" {theme.g().sep} ", " on ", " @ "):
        if token in label:
            model, _, rest = label.partition(token)
            return Text.assemble((model, theme.S_LLM), (f"{token}{rest}", theme.S_MUTED))
    return Text(label, style=theme.S_LLM)


def budget_phrases(budgets: Mapping[str, Any] | None) -> list[str]:
    """`RunStarted.budgets` -> ['8 sim iterations', '5 real trials', '6 speed', '$10', 'stop 14:00']."""
    if not budgets:
        return []
    b = dict(budgets)
    out: list[str] = []

    def take(*names: str) -> Any:
        for name in names:
            if name in b:
                return b.pop(name)
        return None

    iters = take("max_iters", "iters", "iterations", "sim_iters")
    trials = take("real_trials", "trials")
    speed = take("speed_iters", "speed")
    seeds = take("seeds")
    usd = take("budget_usd", "usd", "budget")
    deadline = take("deadline", "stop", "stop_at")
    scale = take("speed_scale")
    if iters is not None:
        out.append(f"{fmt.num(iters)} sim iterations")
    if seeds is not None:
        out.append(f"{fmt.num(seeds)} seeds")
    if trials is not None:
        out.append(f"{fmt.num(trials)} real trials")
    if speed is not None:
        out.append(f"{fmt.num(speed)} speed")
    if usd is not None:
        out.append(f"${fmt.num(usd, 2)}")
    if deadline:
        out.append(f"stop {deadline}")
    if scale is not None:
        out.append(f"speed scale {fmt.num(scale, 2)}")
    for key, value in b.items():  # anything else the orchestrator reports
        out.append(f"{key} {value}")
    return out


# --------------------------------------------------------------------------- header and phases


def header_panel(run: Any = None, *, title: str = "CaaP · Code as a Policy") -> RenderableType:
    """The opening panel of `caap run`: task, coder, judge, budget. `run` is a `RunStarted`
    (or any object or dict with the same fields)."""
    gl = theme.g()
    rows: list[tuple[str, RenderableType]] = []
    task = _get(run, "task", "") or ""
    if task:
        rows.append(("Task", Text(theme.safe(task), style=f"bold {theme.INFO}")))
    task_text = _get(run, "task_text", "")
    if task_text:
        rows.append(("Goal", Text(theme.safe(fmt.trunc(task_text, theme.TRUNCATE)))))
    coder = _get(run, "coder", "")
    if coder:
        rows.append(("Coder", _model_text(coder)))
    judge = _get(run, "judge", "")
    if judge:
        rows.append(("Judge", _model_text(judge)))
    phrases = budget_phrases(_get(run, "budgets"))
    if phrases:
        rows.append(("Budget", Text(f" {gl.sep} ".join(phrases))))
    if _get(run, "sim_only", False):
        rows.append(("Mode", Text("simulation only, the arm is never touched", style=theme.S_INFO)))
    run_dir = _get(run, "run_dir", "")
    if run_dir:
        rows.append(("Run dir", Text(theme.safe(run_dir), style=theme.S_MUTED)))
    if not rows:
        rows.append(("Task", Text("-", style=theme.S_MUTED)))
    panel = Panel(
        _kv_grid(rows),
        title=Text(theme.title(theme.safe(title), "🤖"), style="bold"),
        title_align="left",
        border_style=theme.ACCENT,
        box=theme.panel_box(),
        padding=theme.PADDING,
    )
    return block(panel)


class PhaseRule:
    """`━━ 1 · CORRECTNESS (simulation) ━━━━━━━━━━` followed by a blank line."""

    def __init__(self, index: int, total: int, name: str, subtitle: str = "") -> None:
        self.index, self.total, self.name, self.subtitle = index, total, name, subtitle

    def __rich_console__(self, console: Console, options: ConsoleOptions) -> RenderResult:
        gl = theme.g()
        width = min(options.max_width, theme.WIDTH)
        left = Text.assemble(
            (gl.heavy * 2 + " ", theme.ACCENT),
            (f"{self.index} {gl.sep} {theme.safe(self.name)}", "bold"),
        )
        if self.subtitle:
            left.append(f" ({theme.safe(self.subtitle)})", style=theme.S_MUTED)
        left.append(" ")
        fill = max(2, width - left.cell_len)
        left.append(gl.heavy * fill, style=theme.ACCENT)
        left.no_wrap = True
        left.overflow = "crop"
        yield left
        yield Text("")


def phase_rule(index: int, total: int, name: str, subtitle: str = "") -> RenderableType:
    """The heavy rule that opens a phase."""
    return PhaseRule(index, total, name, subtitle)


def phase_rule_for(name: str, index: int, total: int) -> RenderableType:
    """Phase rule from an event's phase key ('correctness' -> '1 · CORRECTNESS (simulation)')."""
    title, sub = theme.PHASES.get(name, (name.upper(), ""))
    return phase_rule(index, total, title, sub)


# --------------------------------------------------------------------------- sim bar, trials


def sim_bar(
    success: int,
    total: int,
    *,
    done: int | None = None,
    width: int | None = None,
) -> Text:
    """`██████░░░░`: green cells pass, coral stipple failed, grey stipple not run yet.
    `done` is how many seeds have finished (default: all of them)."""
    gl = theme.g()
    total = max(int(total), 0)
    cells = width or (theme.BAR_W if (total > theme.BAR_W or total == 0) else total)
    done = total if done is None else max(0, min(int(done), total))
    success = max(0, min(int(success), done))
    if total == 0:
        return Text(gl.bar_empty * cells, style=theme.S_MUTED)
    ok_cells = round(success / total * cells)
    done_cells = max(ok_cells, round(done / total * cells))
    if done == total or done_cells > cells:
        done_cells = cells
    bar = Text()
    bar.append(gl.bar_full * ok_cells, style=theme.DONE)
    bar.append(gl.bar_fail * (done_cells - ok_cells), style=theme.FAIL)
    bar.append(gl.bar_empty * (cells - done_cells), style=theme.S_MUTED)
    return bar


def _pass_fraction_ok(success: int, total: int, threshold: float = 0.9) -> bool:
    return total > 0 and success >= threshold * total


_TRIAL_COLUMNS = (  # header, width, justify: fixed, so rows printed one by one still line up
    ("#", 2, "right"),
    ("verdict", 7, "left"),
    ("vision", 6, "left"),
    ("time", 7, "right"),
    ("track err", 9, "right"),
    ("xy offset", 15, "left"),
    ("recoveries", 10, "right"),
)


def trial_table(trials: Sequence[Any], *, header: bool = True) -> RenderableType:
    """Real-arm trials: verdict (and the human's y/n), vision judge, time, tracking error,
    xy offset, recoveries. Items are `RealTrial` events or dicts. Columns have fixed widths, so a
    trial can be printed on its own (`header=False`) under the table that was printed before."""
    gl = theme.g()
    table = _table(
        box=theme.table_box(),
        show_header=header,
        header_style=theme.S_MUTED,
        pad_edge=False,
        padding=(0, 2),
        show_edge=False,
        expand=False,
    )
    for name, width, justify in _TRIAL_COLUMNS:
        table.add_column(name, justify=justify, no_wrap=True, width=width)  # type: ignore[arg-type]
    for t in trials:
        success = bool(_get(t, "success", False))
        human = _get(t, "human")
        verdict = Text.assemble(
            (gl.ok if success else gl.fail, theme.S_DONE if success else theme.S_FAIL),
            (f" {human}" if human else "", theme.S_MUTED),
        )
        vision_ok = _get(t, "vision_ok")
        vision = (
            Text("-", style=theme.S_MUTED)
            if vision_ok is None
            else Text(gl.ok if vision_ok else gl.fail, style=theme.S_DONE if vision_ok else theme.S_FAIL)
        )
        duration = _get(t, "duration_s")
        track = _get(t, "track_err_deg")
        offset = _get(t, "xy_offset_cm")
        recoveries = int(_get(t, "recoveries", 0) or 0)
        table.add_row(
            Text(str(_get(t, "index", "")), style=theme.S_MUTED),
            verdict,
            vision,
            fmt.secs(duration) if duration is not None else Text("-", style=theme.S_MUTED),
            f"{track:.1f}{gl.degree}" if track is not None else Text("-", style=theme.S_MUTED),
            (f"{offset[0]:+.1f}, {offset[1]:+.1f} cm" if offset else Text("-", style=theme.S_MUTED)),
            Text(str(recoveries), style=theme.S_WARN if recoveries else theme.S_MUTED),
        )
    return Padding(table, (0, 0, 0, 3))


def speed_sparkline(times: Sequence[float], accepted: Sequence[bool] | None = None) -> Text:
    """`▇▆▅▃▂  14.2 s → 7.9 s · 1.8x faster`: one bar per candidate, taller is slower, greener is
    faster, a rejected candidate is coral."""
    gl = theme.g()
    times = [float(t) for t in times]
    if not times:
        return Text("no candidates yet", style=theme.S_MUTED)
    lo, hi = min(times), max(times)
    ramp = gl.spark
    text = Text()
    for i, value in enumerate(times):
        frac = 0.5 if hi == lo else (value - lo) / (hi - lo)
        char = ramp[min(len(ramp) - 1, round(frac * (len(ramp) - 1)))]
        if accepted is not None and i < len(accepted) and not accepted[i]:
            colour = theme.FAIL
        else:
            colour = _blend(theme.DONE, theme.PROGRESS, frac)
        text.append(char, style=colour)
    text.append("  ")
    text.append(fmt.secs(times[0]), style=theme.S_MUTED)
    kept = list(times) if accepted is None else [t for t, ok in zip(times, accepted) if ok]
    best = min(kept) if kept else None
    if len(times) > 1 and best is not None:
        text.append(f" {gl.to} ", style=theme.S_MUTED)
        text.append(fmt.secs(best), style=theme.S_DONE if best < times[0] else theme.S_WARN)
        if 0 < best < times[0]:
            text.append(f" {gl.sep} {fmt.ratio(times[0] / best)} faster", style=theme.S_DONE)
    return text


def _blend(a: str, b: str, t: float) -> str:
    """Mix two #rrggbb colours: t=0 -> a, t=1 -> b."""
    ra, ga, ba = (int(a[i : i + 2], 16) for i in (1, 3, 5))
    rb, gb, bb = (int(b[i : i + 2], 16) for i in (1, 3, 5))
    mix = lambda x, y: round(x + (y - x) * t)
    return f"#{mix(ra, rb):02x}{mix(ga, gb):02x}{mix(ba, bb):02x}"


# --------------------------------------------------------------------------- iteration tree


def _refusal_text(refusals: Mapping[str, int]) -> Text:
    gl = theme.g()
    parts = []
    for key, n in refusals.items():
        suffix = f" {gl.times}{n}" if n and n > 1 else ""
        parts.append(f"{fmt.refusal(key)}{suffix}")
    return Text.assemble(("refusals: ", theme.S_MUTED), (", ".join(parts), theme.S_WARN))


class _Tree:
    """Builds the lines of one version block with the exact guides of the mock-up."""

    def __init__(self) -> None:
        self.items: list[tuple[Text, Text, list[Text]]] = []  # icon, body, sub-lines

    def add(self, icon: Text, body: Text, subs: Sequence[Text] = ()) -> None:
        self.items.append((icon, body, list(subs)))

    def lines(self) -> list[Text]:
        gl = theme.g()
        out: list[Text] = []
        pad = " " * theme.CHILD_INDENT
        for i, (icon, body, subs) in enumerate(self.items):
            last = i == len(self.items) - 1
            out.append(
                _line(pad, (gl.last if last else gl.branch, theme.S_MUTED), " ", icon, " ", body)
            )
            cont = " " if last else gl.pipe
            for j, sub in enumerate(subs):
                sub_last = j == len(subs) - 1
                out.append(
                    _line(
                        pad,
                        (cont, theme.S_MUTED),
                        " " * 4,
                        (gl.last if sub_last else gl.branch, theme.S_MUTED),
                        " ",
                        sub,
                    )
                )
        return out


def version_block(
    view: VersionView, *, now: float | None = None, frozen: bool = False
) -> RenderableType:
    """One version of the policy as a tree: what changed, static check, sim bar, refusals, lesson.
    Pieces still in flight show a spinner (the Live renderer re-renders them every tick); a
    `frozen` block (committed before it finished) shows a still circle instead."""
    gl = theme.g()
    busy = "pending" if frozen else "run"
    verb = "revised" if view.revised else "written"
    head = _line(
        " " * theme.INDENT,
        (f"v{view.version}", "bold"),
        "  ",
        _icon("ok"),
        (f" {verb}", "bold"),
    )
    cost: list[str] = []
    if view.llm_s:
        cost.append(fmt.secs(view.llm_s))
    if view.total_tokens:
        cost.append(f"{fmt.tokens(view.total_tokens)} tok")
    if view.usd:
        cost.append(fmt.usd(view.usd))
    if cost:
        head.append(f"  {f' {gl.sep} '.join(cost)}", style=theme.S_MUTED)

    tree = _Tree()
    changes = [c for c in view.changes if c]
    for change in changes[: theme.MAX_CHANGES]:
        tree.add(_icon("dot"), Text(theme.safe(fmt.trunc(change, theme.TRUNCATE))))
    if len(changes) > theme.MAX_CHANGES:
        extra = len(changes) - theme.MAX_CHANGES
        tree.add(_icon("dot"), Text(f"+{extra} more", style=theme.S_MUTED))

    # static check
    if view.static_ok is None:
        tree.add(_icon(busy), Text("static check", style=theme.S_PROGRESS if not frozen else theme.S_MUTED))
    elif view.static_ok:
        tree.add(_icon("ok"), Text("static check"))
    else:
        errors = [theme.safe(fmt.trunc(e, 120)) for e in view.static_errors]
        tree.add(
            _icon("fail"),
            Text.assemble(("static check", theme.S_FAIL), ("  " + errors[0], theme.S_MUTED) if errors else ""),
            [Text(e, style=theme.S_MUTED) for e in errors[1:4]],
        )

    # simulation
    if view.static_ok is not False and (view.sim_started or view.static_ok):
        success, finished, total = view.sim_counts()
        subs: list[Text] = []
        if view.sim_done:
            passed = _pass_fraction_ok(success, total)
            body = Text.assemble(
                ("sim", "bold"),
                "  ",
                sim_bar(success, total),
                "  ",
                (f"{success}/{total}", theme.S_DONE if passed else theme.S_FAIL),
            )
            if view.median_time_s is not None:
                body.append(f"   median {fmt.secs(view.median_time_s)}", style=theme.S_MUTED)
            if view.refusals:
                subs.append(_refusal_text(view.refusals))
            if view.failures:  # one line: the first failure, then how many more
                more = len(view.failures) - 1
                line = theme.safe(fmt.trunc(view.failures[0], 90)) + (f"  (+{more} more)" if more else "")
                subs.append(Text(line, style=theme.S_MUTED))
            tree.add(_icon("ok" if passed else "fail"), body, subs)
        else:
            body = Text.assemble(
                ("sim", "bold"),
                "  ",
                sim_bar(success, total, done=finished),
                "  ",
                (f"{finished}/{total} seeds" if total else "starting", theme.S_PROGRESS),
            )
            if finished:
                body.append(f" {gl.sep} {success} ok", style=theme.S_MUTED)
            tree.add(_icon(busy), body)

    # speed phase result
    if view.speed_accepted is not None and view.speed_time_s is not None:
        label = "accepted" if view.speed_accepted else "rejected"
        body = Text.assemble(
            ("speed", "bold"),
            f" {fmt.secs(view.speed_time_s)}  ",
            (label, theme.S_DONE if view.speed_accepted else theme.S_FAIL),
        )
        if view.speed_reason:
            body.append(f"  {theme.safe(fmt.trunc(view.speed_reason, 80))}", style=theme.S_MUTED)
        tree.add(_icon("ok" if view.speed_accepted else "fail"), body)

    for lesson in view.lessons[:3]:
        tree.add(
            _icon("arrow"),
            Text.assemble(("lesson: ", theme.S_MUTED), theme.safe(fmt.trunc(lesson, theme.TRUNCATE))),
        )
    return Group(head, *tree.lines())


def _as_views(items: Iterable[Any]) -> list[VersionView]:
    items = list(items)
    if items and all(isinstance(i, VersionView) for i in items):
        return list(items)
    return views_from_events(items)  # a list of events


def iteration_tree(versions: Iterable[Any]) -> RenderableType:
    """Every version as a block (`VersionView`s, or the raw events of a run), a blank line between."""
    parts: list[RenderableType] = []
    for view in _as_views(versions):
        parts.append(version_block(view))
        parts.append(Text(""))
    return Group(*parts)


def llm_spinner(
    label: str,
    model: str = "",
    started: float | None = None,
    *,
    version: int | None = None,
    now: float | None = None,
) -> Text:
    """`v2  ⠋ revising…  Nemotron · 8.1 s`: an LLM call in flight (magenta model, live timer)."""
    gl = theme.g()
    now = time.time() if now is None else now
    elapsed = max(0.0, now - started) if started else 0.0
    head: list[Any] = [" " * theme.INDENT]
    if version is not None:
        head += [(f"v{version}", "bold"), "  "]
    head += [_icon("run"), (f" {label}{gl.ellipsis}", theme.S_PROGRESS)]
    if model:
        head += ["  ", (theme.safe(model), theme.S_LLM)]
    if started:
        head += [(f" {gl.sep} {fmt.secs(elapsed)}", theme.S_MUTED)]
    return _line(*head)


# --------------------------------------------------------------------------- diff


class _DiffTheme(SyntaxTheme):
    """Colour a unified diff with the palette (no Pygments theme name, no hard-coded colours)."""

    def get_style_for_token(self, token_type: Any) -> Style:
        name = str(token_type)
        if name.endswith("Generic.Inserted"):
            return Style(color=theme.DONE)
        if name.endswith("Generic.Deleted"):
            return Style(color=theme.FAIL)
        if name.endswith("Generic.Subheading"):
            return Style(color=theme.INFO)
        if name.endswith("Generic.Heading"):
            return Style(color=theme.MUTED, bold=True)
        return Style()

    def get_background_style(self) -> Style:
        return Style()


def diff_stats(diff: str) -> tuple[int, int]:
    lines = diff.splitlines()
    added = sum(1 for ln in lines if ln.startswith("+") and not ln.startswith("+++"))
    removed = sum(1 for ln in lines if ln.startswith("-") and not ln.startswith("---"))
    return added, removed


def diff_panel(diff: str, max_lines: int = theme.DIFF_LINES, *, title: str = "") -> RenderableType:
    """A unified diff in a panel: Rich Syntax with the diff lexer, at most `max_lines` lines."""
    gl = theme.g()
    lines = theme.safe(diff).replace("\r\n", "\n").splitlines()
    if len(lines) >= 2 and lines[0].startswith("--- ") and lines[1].startswith("+++ "):
        lines = lines[2:]  # the title already says "v1 -> v2"
    added, removed = diff_stats(diff)
    shown = lines[: max(1, max_lines)]
    hidden = len(lines) - len(shown)
    parts: list[RenderableType] = [
        Syntax(
            "\n".join(shown),
            "diff",
            theme=_DiffTheme(),
            line_numbers=False,
            word_wrap=False,
            background_color="default",
        )
    ]
    if hidden > 0:
        parts.append(Text(f"{gl.ellipsis} {hidden} more lines", style=theme.S_MUTED))
    heading = Text.assemble((f"{gl.diamond} diff", "bold"), (f" {title}" if title else "", theme.S_MUTED))
    stats = Text.assemble((f"+{added}", theme.S_DONE), " ", (f"-{removed}", theme.S_FAIL))
    return fit(
        Panel(
            Group(*parts),
            title=heading,
            title_align="left",
            subtitle=stats,
            subtitle_align="right",
            border_style=theme.MUTED,
            box=theme.panel_box(),
            padding=(0, 1),
        )
    )


# --------------------------------------------------------------------------- result and errors


def result_panel(
    ok: bool,
    summary: Any = "",
    next_steps: Sequence[str] = (),
    *,
    title: str | None = None,
    message: str = "",
) -> RenderableType:
    """The closing panel: brand green on success, coral on failure. `summary` may be Markdown text,
    a list of `(label, value)` rows (aligned like the header) or any renderable. `next_steps` are
    commands, printed on a `Next` line under the panel."""
    gl = theme.g()
    colour = theme.DONE if ok else theme.FAIL
    heading = title or ("DONE" if ok else "FAILED")
    parts: list[RenderableType] = []
    if isinstance(summary, str):
        if summary.strip():
            parts.append(Markdown(summary))
    elif isinstance(summary, Sequence) and summary and isinstance(summary[0], tuple):
        parts.append(_kv_grid([(str(k), _value_text(v)) for k, v in summary], label_w=theme.LABEL_W - 2))
    elif summary:
        parts.append(summary)
    if message and message.strip():
        if parts:
            parts.append(Text(""))
        parts.append(Markdown(theme.safe(message)))
    if not parts:
        parts.append(Text("-", style=theme.S_MUTED))
    panel = Panel(
        Group(*parts),
        title=Text.assemble((gl.ok if ok else gl.fail, f"bold {colour}"), (f" {heading}", f"bold {colour}")),
        title_align="left",
        border_style=colour,
        box=theme.panel_box(),
        padding=theme.PADDING,
    )
    out: list[RenderableType] = [fit(panel)]
    if next_steps:
        nxt = Text(" Next   ", style="bold")
        for i, cmd in enumerate(next_steps):
            if i:
                nxt.append("      ")
            nxt.append(theme.safe(cmd), style=theme.S_INFO)
        out.append(fit(nxt))
    out.append(Text(""))
    return Group(*out)


def _value_text(value: Any) -> RenderableType:
    return value if isinstance(value, (Text, Table)) else Text(theme.safe(value))


def error_panel(title: str, cause: str = "", hint: str = "", next_cmd: str = "") -> RenderableType:
    """Something failed: what, why, what to do, and the command to try next."""
    gl = theme.g()
    rows: list[tuple[str, RenderableType]] = []
    if cause:
        rows.append(("Cause", Text(theme.safe(fmt.trunc(cause, 400)))))
    if hint:
        rows.append(("Hint", Text(theme.safe(hint), style=theme.S_PROGRESS)))
    if next_cmd:
        rows.append(("Try", Text(theme.safe(next_cmd), style=f"bold {theme.INFO}")))
    panel = Panel(
        _kv_grid(rows or [("Cause", Text("unknown", style=theme.S_MUTED))], label_w=6),
        title=Text.assemble((gl.fail, theme.S_FAIL), (f" {theme.safe(title)}", theme.S_FAIL)),
        title_align="left",
        border_style=theme.FAIL,
        box=theme.panel_box(),
        padding=theme.PADDING,
    )
    return block(panel)


# --------------------------------------------------------------------------- doctor


def doctor_panels(results: Sequence[CheckResult]) -> RenderableType:
    """`caap doctor`: one panel per group, one row per check (✔ ⚠ ✖), the hint under each problem
    and a next-step footer. Group order is the order of first appearance."""
    gl = theme.g()
    groups: dict[str, list[CheckResult]] = {}
    for result in results:
        groups.setdefault(result.group, []).append(result)
    name_w = max((len(r.name) for r in results), default=10)
    panels: list[RenderableType] = []
    for group, checks in groups.items():
        rows = Table.grid(padding=(0, 2))
        rows.add_column(width=1, no_wrap=True)
        rows.add_column(style=theme.LABEL, no_wrap=True, min_width=min(name_w, 28))
        rows.add_column(overflow="ellipsis", no_wrap=True)
        problems = [c for c in checks if c.status != "pass"]
        for check in checks:
            rows.add_row(
                _icon({"pass": "pass", "warn": "warn", "fail": "fail"}[check.status]),
                theme.safe(check.name),
                Text(theme.safe(fmt.trunc(check.detail, 90)), style=theme.S_MUTED),
            )
            if check.status != "pass" and check.hint:
                rows.add_row(
                    "",
                    "",
                    Text.assemble(
                        (gl.arrow + " ", theme.S_MUTED),
                        (theme.safe(fmt.trunc(check.hint, 110)), theme.WARN if check.status == "warn" else theme.FAIL),
                    ),
                )
        worst = "fail" if any(c.status == "fail" for c in checks) else ("warn" if problems else "pass")
        colour = {"pass": theme.DONE, "warn": theme.WARN, "fail": theme.FAIL}[worst]
        footer = Text()
        if problems:
            first = next((c for c in problems if c.hint), problems[0])
            footer.append("Next step  ", style="bold")
            footer.append(theme.safe(first.hint or f"fix {first.name}"), style=colour)
        else:
            footer.append(f"{gl.ok} all good", style=theme.S_DONE)
        body = Group(rows, Text(""), footer)
        panels.append(
            block(
                Panel(
                    body,
                    title=Text.assemble((gl.diamond + " ", colour), (theme.safe(group), "bold")),
                    title_align="left",
                    border_style=colour,
                    box=theme.panel_box(),
                    padding=(0, 2),
                )
            )
        )
    passed = sum(1 for r in results if r.status == "pass")
    warns = sum(1 for r in results if r.status == "warn")
    fails = sum(1 for r in results if r.status == "fail")
    summary = Text(" ")
    summary.append(f"{gl.ok} {passed} passed", style=theme.S_DONE)
    if warns:
        summary.append(f"   {gl.warn} {warns} warning{'s' if warns != 1 else ''}", style=theme.S_WARN)
    if fails:
        summary.append(f"   {gl.fail} {fails} failed", style=theme.S_FAIL)
    return Group(*panels, summary, Text(""))


# --------------------------------------------------------------------------- operator, status


def _key_chips(message: str) -> Text:
    """`press [r] to run` -> the key in a chip."""
    text = Text(theme.safe(message))
    text.highlight_regex(r"\[[A-Za-z0-9_+ ]+\]", style=theme.KEYCAP)
    return text


def operator_panel(message: str, keys: Sequence[str] = (), title: str = "Operator") -> RenderableType:
    """The line the operator acts on ('Reset the scene, then press [r]'). Yellow: waiting on a human."""
    gl = theme.g()
    body = _key_chips(message)
    missing = [k for k in keys if f"[{k}]" not in message]
    if missing:  # keys the message does not mention still get their chip
        body.append("   ")
        body.append(Text(" ".join(f"[{k}]" for k in missing), style=theme.KEYCAP))
    return fit(
        Padding(
            Panel(
                body,
                title=Text.assemble((gl.arrow + " ", theme.S_PROGRESS), (theme.safe(title), "bold")),
                title_align="left",
                border_style=theme.PROGRESS,
                box=theme.panel_box(),
                padding=(0, 2),
            ),
            (0, 0, 0, 1),
        )
    )


def status_line(
    elapsed_s: float,
    *,
    phase: str = "",
    calls: int = 0,
    tokens_in: int = 0,
    tokens_out: int = 0,
    usd: float = 0.0,
) -> Text:
    """Running totals under the live view: phase, elapsed time, LLM calls, tokens, dollars."""
    parts: list[Any] = [" " * theme.INDENT]
    if phase:
        parts += [(phase, theme.S_MUTED), _sep()]
    parts += [(f"elapsed {fmt.clock(elapsed_s)}", theme.S_MUTED)]
    if calls:
        parts += [_sep(), (f"{calls} LLM call{'s' if calls != 1 else ''}", theme.S_LLM)]
        parts += [_sep(), (f"{fmt.tokens(tokens_in)} in / {fmt.tokens(tokens_out)} out", theme.S_MUTED)]
        parts += [_sep(), (fmt.usd(usd), theme.S_LLM)]
    return _line(*parts)


def notice_line(level: str, message: str) -> Text:
    """A `Notice` event: cyan info, orange warn, coral error."""
    kind, style = {
        "info": ("info", theme.S_INFO),
        "warn": ("warn", theme.S_WARN),
        "error": ("fail", theme.S_FAIL),
    }.get(level, ("info", theme.S_INFO))
    return _line(" " * theme.INDENT, _icon(kind), " ", (theme.safe(fmt.trunc(message, theme.TRUNCATE)), style if level != "info" else ""))


# --------------------------------------------------------------------------- report views


def _agent(report: Any) -> Any:
    return _get(report, "agent")


def model_label(report: Any, key: str) -> str:
    """Registry key -> short display name ('nemotron_super_vl_nebius' -> 'Nemotron 3.5 Super VL')."""
    for info in _get(report, "models", []) or []:
        if _get(info, "key") == key and _get(info, "id"):
            return fmt.pretty_model(str(_get(info, "id")))
    return key


def _illustrative_note(report: Any) -> Text | None:
    if _get(report, "illustrative", False):
        gl = theme.g()
        return Text(
            f" {gl.warn} ILLUSTRATIVE FIXTURE: made-up numbers for layout work, never a result",
            style=theme.S_WARN,
        )
    return None


# --------------------------------------------------------------------------- big numerals

# A 3x5 pixel font drawn with half blocks: three text rows per glyph, readable from across a room.
_FONT: dict[str, tuple[str, ...]] = {
    "0": ("111", "101", "101", "101", "111"),
    "1": ("010", "110", "010", "010", "111"),
    "2": ("111", "001", "111", "100", "111"),
    "3": ("111", "001", "111", "001", "111"),
    "4": ("101", "101", "111", "001", "001"),
    "5": ("111", "100", "111", "001", "111"),
    "6": ("111", "100", "111", "101", "111"),
    "7": ("111", "001", "001", "001", "001"),
    "8": ("111", "101", "111", "101", "111"),
    "9": ("111", "101", "111", "001", "111"),
    ".": ("0", "0", "0", "0", "1"),
    ",": ("0", "0", "0", "1", "1"),
    "x": ("101", "101", "010", "101", "101"),
    "$": ("011", "110", "010", "011", "110"),
    "-": ("000", "000", "111", "000", "000"),
    "/": ("001", "001", "010", "100", "100"),
    " ": ("00", "00", "00", "00", "00"),
}


def big_number(value: str, style: str) -> list[Text]:
    """Large numerals for the KPI cards (3 text rows). ASCII mode and unknown characters fall back
    to one bold line."""
    if theme.is_ascii() or any(ch not in _FONT for ch in value):
        return [Text(value, style=f"bold {style}" if style else "bold")]
    rows = [Text(), Text(), Text()]
    for n, ch in enumerate(value):
        glyph = _FONT[ch]
        for r in range(3):
            top = glyph[2 * r]
            bottom = glyph[2 * r + 1] if 2 * r + 1 < 5 else "0" * len(top)
            cells = "".join(
                "█" if t == "1" and b == "1" else "▀" if t == "1" else "▄" if b == "1" else " "
                for t, b in zip(top, bottom)
            )
            rows[r].append(cells + (" " if n < len(value) - 1 else ""), style=style)
    return rows


def _card(label: str, value: str, caption: str, lines: Sequence[str], colour: str) -> Panel:
    """One KPI card: small caps label, a big number, a caption and the live-agent comparison."""
    parts: list[RenderableType] = [Align.center(Text(label, style=theme.S_MUTED)), Text("")]
    parts += [Align.center(row) for row in big_number(value, colour)]
    parts.append(Align.center(Text(caption, style="bold")))
    parts.append(Text(""))
    padded = list(lines) + [""] * (2 - len(lines))
    parts += [Align.center(Text(theme.safe(line), style=theme.S_MUTED)) for line in padded[:2]]
    return Panel(
        Group(*parts),
        border_style=colour,
        box=theme.panel_box(),
        padding=(0, 1),
        expand=True,
        height=11 if not theme.is_ascii() else 9,
    )


def kpi_cards(report: Any) -> RenderableType:
    """Three cards lead `caap report --compare`: speed multiple, cost per episode, LLM calls at run
    time. Everything comes from `ReportData`."""
    policy = _get(report, "policy")
    agent = _agent(report)
    compare = _get(report, "compare")
    speedup = _get(compare, "speedup")
    p_s = _get(policy, "median_time_s")
    a_s = _get(agent, "median_wall_s")
    no_agent = "no live-agent baseline yet"

    if speedup is not None:
        better = speedup >= 1
        c1 = _card(
            "SPEED",
            fmt.ratio(speedup),
            "faster per episode" if better else "slower per episode",
            [f"live agent {fmt.secs(a_s)}", f"CaaP policy {fmt.secs(p_s)}"],
            theme.DONE if better else theme.FAIL,
        )
    else:
        c1 = _card("SPEED", fmt.secs(p_s), "per episode, motion only", [no_agent], theme.INFO)

    p_usd = _get(policy, "usd_per_episode", 0.0) or 0.0
    a_usd = _get(agent, "usd_per_episode")
    cheaper = a_usd is None or p_usd <= a_usd
    per_1000 = _get(compare, "cost_per_1000_agent")
    c2 = _card(
        "COST PER EPISODE",
        fmt.usd(p_usd),
        "at run time",
        (
            [f"live agent {fmt.usd(a_usd)}"]
            + ([f"{fmt.usd(per_1000)} per 1,000 episodes"] if per_1000 else [])
            if a_usd is not None
            else [no_agent]
        ),
        theme.DONE if cheaper else theme.FAIL,
    )

    calls = _get(policy, "llm_calls", 0) or 0
    a_calls = _get(agent, "calls_per_episode")
    sup = _get(report, "supervisor")
    helped = [f"supervisor called in {_get(sup, 'takeovers')} of {_get(sup, 'episodes')}"] if sup is not None else []
    c3 = _card(
        "LLM CALLS BY THE POLICY" if helped else "LLM CALLS AT RUN TIME",
        fmt.count(calls),
        "deterministic, auditable" if calls == 0 else "per episode",
        ([f"live agent {fmt.num(a_calls)} per episode"] if a_calls is not None else [no_agent]) + helped,
        theme.DONE if calls == 0 else theme.WARN,
    )
    grid = Table.grid(expand=True, padding=(0, 1))
    for _ in range(3):
        grid.add_column(ratio=1)
    grid.add_row(c1, c2, c3)
    parts: list[RenderableType] = [fit(grid)]
    note = _illustrative_note(report)
    if note:
        parts.append(note)
    parts.append(Text(""))
    return Group(*parts)


def _delta(text: str, good: bool | None) -> Text:
    colour = theme.S_MUTED if good is None else (theme.S_DONE if good else theme.S_FAIL)
    return Text(text, style=colour)


def _report_table(*columns: tuple[str, str]) -> Table:
    """Borderless report table: grey header, a rule under it, columns that wrap instead of cutting."""
    table = _table(
        box=theme.table_box(),
        header_style=theme.S_MUTED,
        show_edge=False,
        pad_edge=False,
        padding=(0, 2),
        collapse_padding=True,  # two spaces between columns, not four
        expand=False,
    )
    for name, justify in columns:
        table.add_column(name, justify=justify, overflow="fold")  # type: ignore[arg-type]
    return table


def compare_table(report: Any) -> RenderableType:
    """Table A (plan 7.3): live LLM agent vs frozen CaaP policy, coloured deltas, break-even line."""
    gl = theme.g()
    policy = _get(report, "policy")
    agent = _agent(report)
    compare = _get(report, "compare")
    synth = _get(report, "synthesis")
    dash = Text("-", style=theme.S_MUTED)

    table = _report_table(("", "left"), ("Live agent", "right"), ("CaaP policy", "right"), ("Delta", "left"))
    table.columns[0].style = theme.LABEL
    table.columns[0].no_wrap = True

    def cell(value: Any) -> Any:
        return dash if value is None else value

    speedup = _get(compare, "speedup")
    p_time = _get(policy, "median_time_s")
    table.add_row(
        "Seconds per episode",
        cell(fmt.secs(_get(agent, "median_wall_s")) if agent else None),
        fmt.secs(p_time),
        _delta(f"{fmt.ratio(speedup)} {'faster' if speedup >= 1 else 'slower'}", speedup >= 1)
        if speedup is not None
        else dash,
    )
    if agent:
        table.add_row(
            Text("  LLM s / motion s", style=theme.S_MUTED),
            f"{fmt.num(_get(agent, 'median_llm_s'))} / {fmt.num(_get(agent, 'median_motion_s'))}",
            f"0 / {fmt.num(p_time)}",
            dash,
        )
    calls = _get(agent, "calls_per_episode")
    table.add_row(
        "LLM calls per episode",
        cell(fmt.num(calls) if calls is not None else None),
        str(_get(policy, "llm_calls", 0)),
        _delta(f"-{fmt.num(calls)}", True) if calls else dash,
    )
    t_in, t_out = _get(agent, "tokens_in_per_episode"), _get(agent, "tokens_out_per_episode")
    table.add_row(
        "Tokens per episode",
        cell(fmt.tokens((t_in or 0) + (t_out or 0)) if t_in is not None or t_out is not None else None),
        "0",
        dash,
    )
    a_usd = _get(agent, "usd_per_episode")
    table.add_row(
        "Cost per episode",
        cell(fmt.usd(a_usd) if a_usd is not None else None),
        fmt.usd(_get(policy, "usd_per_episode", 0.0)),
        _delta(f"-{fmt.usd(a_usd)}", True) if a_usd else dash,
    )
    a_eps, a_ok = _get(agent, "episodes", 0), _get(agent, "successes", 0)
    on_real = _get(agent, "backend", "sim") == "real"
    p_real = (
        f"real {_get(policy, 'real_success')}/{_get(policy, 'real_total')}"
        if _get(policy, "real_total")
        else ""
    )
    p_sim = (
        f"sim {_get(policy, 'sim_success')}/{_get(policy, 'sim_total')}"
        if _get(policy, "sim_total")
        else ""
    )
    a_rate = a_ok / a_eps if a_eps else None
    p_ok, p_total = (
        (_get(policy, "real_success"), _get(policy, "real_total"))
        if on_real and _get(policy, "real_total")
        else (_get(policy, "sim_success"), _get(policy, "sim_total"))
    )
    p_rate = p_ok / p_total if p_total else None
    table.add_row(
        "Success",
        cell(f"{a_ok}/{a_eps} {_get(agent, 'backend', '')}" if agent and a_eps else None),
        f" {gl.sep} ".join(x for x in (p_sim, p_real) if x) or "-",
        _delta(f"{(p_rate - a_rate) * 100:+.0f} points", p_rate >= a_rate)
        if a_rate is not None and p_rate is not None
        else dash,
    )
    table.add_row(
        "One-time synthesis",
        Text("n/a", style=theme.S_MUTED),
        f"{fmt.minutes(_get(synth, 'minutes'))} {gl.sep} {_get(synth, 'iterations', 0)} iters "
        f"{gl.sep} {fmt.usd(_get(synth, 'usd'))}",
        dash,
    )
    per_1000_a = _get(compare, "cost_per_1000_agent")
    per_1000_c = _get(compare, "cost_per_1000_caap")
    table.add_row(
        "Cost per 1,000 episodes",
        cell(fmt.usd(per_1000_a) if per_1000_a is not None else None),
        f"{fmt.usd(per_1000_c)} (synthesis)" if per_1000_c is not None else "-",
        dash,
    )

    parts: list[RenderableType] = [Padding(table, (0, 0, 0, 1))]
    be_t = _get(compare, "breakeven_episodes_time")
    be_c = _get(compare, "breakeven_episodes_usd")
    line = Text(" Break-even  ", style="bold")
    if be_t is None and be_c is None:
        line.append("not defined (the agent is not slower or dearer per episode)", style=theme.S_MUTED)
    else:
        if be_t is not None:
            line.append(f"{fmt.num(be_t, 0)} {fmt.plural(be_t, 'episode')}", style=theme.S_DONE)
            line.append(" on time", style=theme.S_MUTED)
        if be_t is not None and be_c is not None:
            line.append(f" {gl.sep} ", style=theme.S_MUTED)
        if be_c is not None:
            line.append(f"{fmt.num(be_c, 0)} {fmt.plural(be_c, 'episode')}", style=theme.S_DONE)
            line.append(" on cost", style=theme.S_MUTED)
        line.append("  (synthesis repaid)", style=theme.S_MUTED)
    parts += [Text(""), line]
    for item in _get(compare, "projection", []) or []:
        label = theme.safe(_get(item, "label", "projection"))
        usd = _get(item, "usd_per_episode")
        parts.append(
            Text.assemble(
                " ",
                ("Projection  ", "bold"),
                (f"{label}: ", theme.S_MUTED),
                (f"{fmt.usd(usd)} per episode" if usd is not None else "-", theme.S_PROGRESS),
            )
        )
    note = _illustrative_note(report)
    if note:
        parts += [Text(""), note]
    parts.append(Text(""))
    return Group(*parts)


def bench_table(report: Any) -> RenderableType:
    """Table B (plan 7.3): open vs closed coders on the same synthesis loop, plus the no-model row."""
    gl = theme.g()
    bench = _get(report, "bench")
    rows = _get(bench, "rows", []) or []
    table = _report_table(
        ("Coder", "left"),
        ("Weights", "left"),
        ("Passed", "right"),
        ("Iters", "right"),
        ("Min", "right"),
        ("$/policy", "right"),
        ("Latency", "right"),
        ("Sim", "right"),
        ("Cycle", "right"),
    )
    dash = Text("-", style=theme.S_MUTED)

    def val(x: Any, f: Any) -> Any:
        return dash if x is None else f(x)

    for row in rows:
        runs, passed = _get(row, "runs", 0), _get(row, "passed", 0)
        reasoning = _get(row, "reasoning")
        name = Text(model_label(report, _get(row, "model_key", "")), style=theme.S_LLM)
        if reasoning:
            name.append(f" ({reasoning})", style=theme.S_MUTED)
        opened = _get(row, "open_weights", False)
        table.add_row(
            name,
            Text("open" if opened else "closed", style=theme.S_DONE if opened else theme.S_MUTED),
            Text(f"{passed}/{runs}", style=theme.S_DONE if runs and passed == runs else theme.S_WARN),
            val(_get(row, "median_iters"), fmt.num),
            val(_get(row, "median_minutes"), fmt.num),
            val(_get(row, "usd_per_policy"), fmt.usd),
            val(_get(row, "median_latency_s"), fmt.secs),
            val(_get(row, "final_sim_success_median"), lambda x: f"{fmt.num(x)}/10"),
            val(_get(row, "final_cycle_s_median"), fmt.secs),
        )
    seed = _get(bench, "seed_policy")
    if seed:
        table.add_row(
            Text("no model (scripted seed)", style=theme.S_MUTED),
            dash,
            dash,
            dash,
            dash,
            Text("$0", style=theme.S_MUTED),
            dash,
            f"{_get(seed, 'success')}/{_get(seed, 'total')}",
            fmt.secs(_get(seed, "cycle_s")),
        )
    parts: list[RenderableType] = [Padding(table, (0, 0, 0, 1))]
    protocol = _get(bench, "protocol") or {}
    if protocol:
        bits = [f"{k.replace('_', ' ')} {v}" for k, v in protocol.items()]
        parts += [
            Text(""),
            Text.assemble(" ", ("Protocol  ", "bold"), (f" {gl.sep} ".join(bits), theme.S_MUTED)),
        ]
    note = _illustrative_note(report)
    if note:
        parts += [Text(""), note]
    parts.append(Text(""))
    return Group(*parts)


_PHASE_SHORT = {"correctness": "correct", "real": "real", "speed": "speed"}
CHANGE_CHARS = 70  # the longest 'what changed' text: the first sentence, or this many characters


class _VersionsTable:
    """One row per version at any width. The 'what changed' cell is the model's first CHANGES
    bullet cut to its first sentence (at most 70 characters, then an ellipsis) and then to the width
    that is left. The other columns keep their size, so the sim bar and its count are never cut;
    on a narrow terminal the bar gets shorter and the phase and dollar columns make room."""

    def __init__(self, report: Any) -> None:
        self.report = report

    def __rich_console__(self, console: Console, options: ConsoleOptions) -> RenderResult:
        gl = theme.g()
        width = min(options.max_width, theme.WIDTH) - 1  # one column of indent
        show_phase = width >= 63
        show_cost = width >= 89
        bar_cells = theme.BAR_W if width >= 89 else (6 if width >= 69 else 4)

        columns = [("ver", "left")]
        if show_phase:
            columns.append(("phase", "left"))
        columns += [("sim", "left"), ("real", "right"), ("median", "right")]
        if show_cost:
            columns.append(("$", "right"))
        columns.append(("what changed", "left"))

        rows: list[tuple[list[Any], str, bool]] = []  # leading cells, first change, kept?
        synth = _get(self.report, "synthesis")
        for v in _get(synth, "versions", []) or []:
            ok, total = _get(v, "sim_success", 0), _get(v, "sim_total", 0)
            real = (
                f"{_get(v, 'real_success')}/{_get(v, 'real_total')}"
                if _get(v, "real_total") is not None
                else "-"
            )
            phase = str(_get(v, "phase", ""))
            cells: list[Any] = [Text(f"v{_get(v, 'version')}", style="bold")]
            if show_phase:
                cells.append(Text(_PHASE_SHORT.get(phase, phase), style=theme.S_MUTED))
            cells += [
                Text.assemble(
                    sim_bar(ok, total, width=bar_cells),
                    " ",
                    (f"{ok}/{total}", theme.S_DONE if _pass_fraction_ok(ok, total) else theme.S_FAIL),
                ),
                real,
                fmt.secs(_get(v, "median_time_s")) if _get(v, "median_time_s") is not None else "-",
            ]
            if show_cost:
                cells.append(fmt.usd(_get(v, "usd")))
            changes = [str(x) for x in (_get(v, "changes", []) or []) if str(x).strip()]
            rows.append((cells, changes[0] if changes else "", bool(_get(v, "accepted", True))))

        def build(texts: list[str]) -> Table:
            table = _report_table(*columns)
            for col in table.columns[:-1]:
                col.no_wrap = True
            last = table.columns[-1]
            last.no_wrap, last.overflow, last.min_width = True, "crop", 1
            for (cells, _, kept), text in zip(rows, texts):
                cell = Text(theme.safe(text) if text else "-", no_wrap=True, overflow="crop")
                if not kept:
                    cell.stylize(theme.S_MUTED)
                table.add_row(*cells, cell)
            return table

        # What is left for the text once every other column has its natural width: measured with
        # empty cells (the header "what changed" is the only thing in that column).
        probe = build([""] * len(rows))
        fixed = Measurement.get(console, options.update_width(width), probe).maximum - cell_len(
            columns[-1][0]
        )
        room = max(10, width - fixed)
        limit = min(CHANGE_CHARS, room)
        texts = [fmt.short_change(first, limit, gl.ellipsis) if first else "" for _, first, _ in rows]
        table = build(texts)
        table.expand = True
        table.columns[-1].ratio = 1
        yield Padding(table, (0, 0, 0, 1))


def versions_table(report: Any) -> RenderableType:
    """`caap report`: one line per policy version with the sim bar, real trials, time, dollars and
    the first change, short. REPORT.md and report.json keep the full text of every change."""
    return Group(fit(_VersionsTable(report)), Text(""))


def episodes_table(records: Sequence[Mapping[str, Any]]) -> RenderableType:
    """Agent baseline episodes (`EpisodeDone.record`): one row each."""
    gl = theme.g()
    table = _table(
        box=theme.table_box(),
        header_style=theme.S_MUTED,
        show_edge=False,
        pad_edge=False,
        padding=(0, 2),
        expand=False,
    )
    table.add_column("ep", justify="right", no_wrap=True)
    table.add_column("mode", no_wrap=True)
    table.add_column("result", no_wrap=True)
    table.add_column("wall", justify="right", no_wrap=True)
    table.add_column("LLM", justify="right", no_wrap=True)
    table.add_column("motion", justify="right", no_wrap=True)
    table.add_column("calls", justify="right", no_wrap=True)
    table.add_column("tokens", justify="right", no_wrap=True)
    table.add_column("$", justify="right", no_wrap=True)
    for i, rec in enumerate(records, 1):
        ok = bool(_get(rec, "success", False))
        table.add_row(
            Text(str(i), style=theme.S_MUTED),
            str(_get(rec, "mode", "")),
            Text(gl.ok if ok else gl.fail, style=theme.S_DONE if ok else theme.S_FAIL),
            fmt.secs(_get(rec, "wall_s")),
            Text(fmt.secs(_get(rec, "llm_s")), style=theme.S_LLM),
            fmt.secs(_get(rec, "motion_s")),
            str(_get(rec, "llm_calls", 0)),
            fmt.tokens((_get(rec, "tokens_in", 0) or 0) + (_get(rec, "tokens_out", 0) or 0)),
            fmt.usd(_get(rec, "usd", 0.0)),
        )
    return Group(Padding(table, (0, 0, 0, 1)), Text(""))


def bench_progress_table(rows: Sequence[Any]) -> RenderableType:
    """A live table of `BenchProgress` events: one row per model."""
    table = _table(
        box=theme.table_box(),
        header_style=theme.S_MUTED,
        show_edge=False,
        pad_edge=False,
        padding=(0, 2),
        expand=False,
    )
    table.add_column("model", no_wrap=True)
    table.add_column("run", justify="right", no_wrap=True)
    table.add_column("status", no_wrap=True)
    table.add_column("iters", justify="right", no_wrap=True)
    table.add_column("$", justify="right", no_wrap=True)
    table.add_column("min", justify="right", no_wrap=True)
    for row in rows:
        status = _get(row, "status", "queued")
        icon = {
            "queued": ("pending", "queued"),
            "running": ("run", "running"),
            "passed": ("ok", "passed"),
            "failed": ("fail", "failed"),
        }.get(status, ("pending", str(status)))
        colour = {"queued": theme.S_MUTED, "running": theme.S_PROGRESS, "passed": theme.S_DONE, "failed": theme.S_FAIL}.get(status, "")
        table.add_row(
            Text(str(_get(row, "model_key", "")), style=theme.S_LLM),
            f"{_get(row, 'run', 0)}/{_get(row, 'runs', 0)}",
            Text.assemble(_icon(icon[0]), " ", (icon[1], colour)),
            str(_get(row, "iterations", 0)),
            fmt.usd(_get(row, "usd", 0.0)),
            fmt.num(_get(row, "minutes", 0.0)),
        )
    return Group(Padding(table, (0, 0, 0, 1)), Text(""))


def agent_turn_line(turn: Any) -> Text:
    """`ep 2 · turn 4  LLM 8.1 s · motion 1.2 s  ▸ snippet`: one agent turn, live."""
    gl = theme.g()
    head: list[Any] = [
        " " * theme.INDENT,
        (f"ep {_get(turn, 'episode')} {gl.sep} turn {_get(turn, 'turn')}", "bold"),
        "  ",
        (f"LLM {fmt.secs(_get(turn, 'llm_s'))}", theme.S_LLM),
        (f" {gl.sep} motion {fmt.secs(_get(turn, 'motion_s'))}", theme.S_MUTED),
    ]
    snippet = _get(turn, "snippet", "")
    if snippet:
        head += ["  ", (gl.arrow + " ", theme.S_MUTED), (theme.safe(fmt.trunc(snippet, 70)), theme.S_MUTED)]
    return _line(*head)


# --------------------------------------------------------------------------- supervisor
TRIGGERS = {
    "failed": "the policy gave up",
    "error": "the policy crashed",
    "stuck": "the policy got stuck",
    "wrong_result": "the policy was wrong about being done",
}


def _supervisor_panel(rows: Sequence[tuple[str, Any]], title: Text, colour: str) -> RenderableType:
    panel = Panel(
        _kv_grid(list(rows), label_w=theme.LABEL_W),
        title=title,
        title_align="left",
        border_style=colour,
        box=theme.panel_box(),
        padding=theme.PADDING,
    )
    return Group(Text(""), block(panel))


def supervisor_started_panel(ev: Any) -> RenderableType:
    """A frozen policy could not finish: who takes over, why, and with which limits."""
    gl = theme.g()
    trigger = str(_get(ev, "trigger", ""))
    limits = f"{_get(ev, 'max_turns')} turns {gl.sep} {fmt.secs(_get(ev, 'max_s'))}"
    return _supervisor_panel(
        [
            ("Why", Text(theme.safe(TRIGGERS.get(trigger, trigger)))),
            ("It said", Text(theme.safe(fmt.trunc(_get(ev, "reason", "") or "-", theme.TRUNCATE)), style=theme.S_WARN)),
            ("Now", _model_text(_get(ev, "supervisor", ""))),
            ("Limits", Text(limits, style=theme.S_MUTED)),
        ],
        Text.assemble((gl.diamond + " ", theme.LLM), ("SUPERVISOR TAKES OVER", f"bold {theme.LLM}")),
        theme.LLM,
    )


def supervisor_turn_line(turn: Any) -> Text:
    """`turn 2  LLM 8.1 s, motion 1.2 s  > snippet`: one step of the takeover."""
    gl = theme.g()
    head: list[Any] = [
        " " * theme.INDENT,
        (gl.diamond + " ", theme.LLM),
        (f"turn {_get(turn, 'turn')}", "bold"),
        "  ",
        (f"LLM {fmt.secs(_get(turn, 'llm_s'))}", theme.S_LLM),
        (f" {gl.sep} motion {fmt.secs(_get(turn, 'motion_s'))}", theme.S_MUTED),
    ]
    snippet = " ".join(str(_get(turn, "snippet", "") or "").split())
    if snippet:
        head += ["  ", (gl.arrow + " ", theme.S_MUTED), (theme.safe(fmt.trunc(snippet, 60)), theme.S_MUTED)]
    return _line(*head)


def supervisor_finished_panel(ev: Any) -> RenderableType:
    gl = theme.g()
    ok = bool(_get(ev, "ok"))
    colour = theme.DONE if ok else theme.FAIL
    cost = f"{_get(ev, 'turns')} turns {gl.sep} {fmt.secs(_get(ev, 'wall_s'))} {gl.sep} {fmt.usd(_get(ev, 'usd', 0.0))}"
    rows: list[tuple[str, Any]] = [
        ("Diagnosis", Text(theme.safe(fmt.trunc(_get(ev, "diagnosis", "") or "none given", 300)))),
        ("It took", Text(cost, style=theme.S_MUTED)),
    ]
    if not ok and _get(ev, "stopped_by"):
        rows.append(("Ended by", Text(theme.safe(_get(ev, "stopped_by")), style=theme.S_FAIL)))
    heading = "RESCUED, the supervisor finished the task" if ok else "NOT RESCUED"
    title = Text.assemble((gl.ok if ok else gl.fail, f"bold {colour}"), (f" {heading}", f"bold {colour}"))
    return _supervisor_panel(rows, title, colour)


def supervisor_summary(report: Any) -> RenderableType:
    """`caap report`: the policy alone, the policy with its supervisor, and every takeover."""
    gl = theme.g()
    sup = _get(report, "supervisor")
    alone, total, rescued = _get(sup, "policy_success", 0), _get(sup, "episodes", 0), _get(sup, "rescued", 0)
    takeovers = f"{_get(sup, 'takeovers')} {gl.sep} {rescued} rescued {gl.sep} median {fmt.secs(_get(sup, 'median_s'))}"
    cost = f"{fmt.usd(_get(sup, 'usd_per_takeover') or 0.0)} per takeover {gl.sep} {fmt.usd(_get(sup, 'usd_per_episode') or 0.0)} spread over every episode"
    head = _kv_grid(
        [
            ("Alone", Text(f"{alone}/{total}", style="bold")),
            ("Supervised", Text(f"{alone + rescued}/{total}", style=theme.S_DONE)),
            ("Takeovers", Text(takeovers)),
            ("Cost", Text(cost, style=theme.S_MUTED)),
        ],
        label_w=theme.LABEL_W,
    )
    table = Table(box=None, pad_edge=False, padding=(0, 2, 0, 0), show_header=True, header_style=theme.S_MUTED)
    table.add_column("episode", no_wrap=True)
    table.add_column("", no_wrap=True)
    table.add_column("why", overflow="fold", ratio=2)
    table.add_column("what the supervisor found", overflow="fold", ratio=3)
    for row in _get(sup, "rows", []) or []:
        ok = bool(row.get("ok"))
        table.add_row(
            theme.safe(str(row.get("placement") or "-")),
            Text(gl.ok if ok else gl.fail, style=theme.S_DONE if ok else theme.S_FAIL),
            theme.safe(fmt.trunc(str(row.get("reason") or row.get("trigger") or "-"), 90)),
            Text(theme.safe(fmt.trunc(str(row.get("diagnosis") or "-"), 150)), style=theme.S_MUTED),
        )
    return Group(Padding(head, (0, 0, 1, 2)), Padding(table, (0, 0, 1, 2)))


# --------------------------------------------------------------------------- report header and summary


def section_label(text: str, hint: str = "") -> RenderableType:
    """A small heading above a table: `◆ Versions   caap report`."""
    gl = theme.g()
    return Text.assemble(
        " ",
        (gl.diamond, theme.ACCENT),
        " ",
        (theme.safe(text), "bold"),
        (f"   {theme.safe(hint)}" if hint else "", theme.S_MUTED),
        "\n",
    )


def summary_panel(
    title: str, rows: Sequence[tuple[str, Any]], *, colour: str = theme.ACCENT, emoji: str = ""
) -> RenderableType:
    """A titled panel of label/value rows (the body of CrewAI's panels)."""
    gl = theme.g()
    panel = Panel(
        _kv_grid([(label, _value_text(value)) for label, value in rows], label_w=theme.LABEL_W),
        title=Text.assemble((gl.diamond + " ", colour), (theme.title(theme.safe(title), emoji), "bold")),
        title_align="left",
        border_style=colour,
        box=theme.panel_box(),
        padding=theme.PADDING,
    )
    return block(panel)


def report_header(report: Any, *, title: str = "CaaP · Report") -> RenderableType:
    """The panel that opens `caap report`: task, models, run directory, when it was generated."""
    task = _get(report, "task") or {}
    rows: list[tuple[str, RenderableType]] = []
    if task.get("name"):
        rows.append(("Task", Text(theme.safe(task["name"]), style=f"bold {theme.INFO}")))
    if task.get("text"):
        rows.append(("Goal", Text(theme.safe(fmt.trunc(task["text"], theme.TRUNCATE)))))
    if task.get("coder"):
        rows.append(("Coder", _model_text(task["coder"])))
    if task.get("judge"):
        rows.append(("Judge", _model_text(task["judge"])))
    assets = _get(report, "assets")
    if _get(assets, "run_dir"):
        rows.append(("Run", Text(theme.safe(_get(assets, "run_dir")), style=theme.S_MUTED)))
    if _get(report, "generated_at"):
        rows.append(("Built", Text(theme.safe(_get(report, "generated_at")), style=theme.S_MUTED)))
    if _get(report, "illustrative", False):
        rows.append(("Status", Text("ILLUSTRATIVE FIXTURE: made-up numbers, never a result", style=theme.S_WARN)))
    if not rows:
        rows.append(("Task", Text("-", style=theme.S_MUTED)))
    panel = Panel(
        _kv_grid(rows),
        title=Text(theme.title(theme.safe(title), "🤖"), style="bold"),
        title_align="left",
        border_style=theme.ACCENT,
        box=theme.panel_box(),
        padding=theme.PADDING,
    )
    return block(panel)


def report_summary_rows(report: Any) -> list[tuple[str, Any]]:
    """Policy, result and synthesis cost as label/value rows, from `ReportData` only."""
    gl = theme.g()
    policy = _get(report, "policy")
    synth = _get(report, "synthesis")
    rows: list[tuple[str, Any]] = []
    if _get(policy, "path"):
        rows.append(("Policy", Text(theme.safe(_get(policy, "path")), style=theme.S_INFO)))

    result = Text()

    def part(text: str, style: str = "") -> None:
        if result.plain:
            result.append(f" {gl.sep} ", style=theme.S_MUTED)
        result.append(text, style=style)

    sim_ok, sim_total = _get(policy, "sim_success", 0), _get(policy, "sim_total", 0)
    if sim_total:
        part(f"Sim {sim_ok}/{sim_total}", theme.S_DONE if _pass_fraction_ok(sim_ok, sim_total) else theme.S_FAIL)
    real_ok, real_total = _get(policy, "real_success", 0), _get(policy, "real_total", 0)
    if real_total:
        part(f"Real {real_ok}/{real_total}", theme.S_DONE if real_ok == real_total else theme.S_WARN)
    best, first = _get(policy, "median_time_s"), _get(policy, "first_time_s")
    if best is not None:
        text = f"{fmt.secs(best)} per episode"
        if first and first > best:
            text += f" (first correct {fmt.secs(first)}, {fmt.ratio(first / best)} faster)"
        part(text)
    floor = _get(policy, "floor_s")
    if floor is not None:
        part(f"floor {fmt.secs(floor)}", theme.S_MUTED)
    if result.plain:
        rows.append(("Result", result))

    cost = Text()
    cost.append(fmt.minutes(_get(synth, "minutes")))
    cost.append(f" {gl.sep} {_get(synth, 'iterations', 0)} iterations", style=theme.S_MUTED)
    cost.append(f" {gl.sep} {_get(synth, 'sim_runs', 0)} sim batches", style=theme.S_MUTED)
    if _get(synth, "real_trials"):
        cost.append(f" {gl.sep} {_get(synth, 'real_trials')} real trials", style=theme.S_MUTED)
    rows.append(("Synthesis", cost))
    llm = Text()
    llm.append(f"{_get(synth, 'llm_calls', 0)} LLM calls", style=theme.S_LLM)
    llm.append(
        f" {gl.sep} {fmt.tokens(_get(synth, 'tokens_in', 0))} tok in / {fmt.tokens(_get(synth, 'tokens_out', 0))} out",
        style=theme.S_MUTED,
    )
    llm.append(f" {gl.sep} ", style=theme.S_MUTED)
    llm.append(fmt.usd(_get(synth, "usd", 0.0)), style=theme.S_LLM)
    rows.append(("LLM", llm))
    run_time = Text()
    run_time.append(f"{_get(policy, 'llm_calls', 0)} LLM calls", style=theme.S_DONE if not _get(policy, "llm_calls", 0) else theme.S_WARN)
    run_time.append(f" {gl.sep} {fmt.usd(_get(policy, 'usd_per_episode', 0.0))} per episode", style=theme.S_MUTED)
    sup = _get(report, "supervisor")
    if sup is not None:
        run_time.append(" by the policy alone", style=theme.S_MUTED)
        run_time.append(f" {gl.sep} supervisor called in {_get(sup, 'takeovers')} of {_get(sup, 'episodes')} episodes", style=theme.S_LLM)
    rows.append(("Run time", run_time))
    return rows


# --------------------------------------------------------------------------- whole-run summary


def run_summary_rows(state: RunState) -> list[tuple[str, Any]]:
    """Rows for the closing panel, derived from what the run produced (and `RunFinished.totals`)."""
    gl = theme.g()
    fin = state.finished
    totals = dict(_get(fin, "totals", {}) or {})
    rows: list[tuple[str, Any]] = []
    policy = _get(fin, "policy_path") or totals.get("policy_path")
    if policy:
        rows.append(("Policy", Text(theme.safe(policy), style=theme.S_INFO)))

    results: list[Any] = []
    last = state.last_sim()
    sim_ok = totals.get("sim_success", last.sim_success if last else None)
    sim_total = totals.get("sim_total", last.sim_total if last else None)
    if sim_ok is not None and sim_total:
        results.append((f"Sim {sim_ok}/{sim_total}", theme.S_DONE if _pass_fraction_ok(sim_ok, sim_total) else theme.S_FAIL))
    real_ok, real_total = state.real_counts()
    real_ok = totals.get("real_success", real_ok)
    real_total = totals.get("real_total", real_total)
    if real_total:
        results.append((f"Real {real_ok}/{real_total}", theme.S_DONE if real_ok == real_total else theme.S_WARN))
    best = totals.get("median_time_s", state.best_time())
    first = totals.get("first_time_s", state.first_time())
    if best is not None:
        text = f"{fmt.secs(best)} per episode"
        if first and first > best:
            text += f" (v1 {fmt.secs(first)}, {fmt.ratio(first / best)} faster)"
        results.append((text, ""))
    if results:
        line = Text()
        for i, (part, style) in enumerate(results):
            if i:
                line.append(f" {gl.sep} ", style=theme.S_MUTED)
            line.append(part, style=style)
        rows.append(("Result", line))

    tin = totals.get("tokens_in", state.tokens_in)
    tout = totals.get("tokens_out", state.tokens_out)
    usd = totals.get("usd", state.usd)
    elapsed = totals.get("elapsed_s", totals.get("seconds", state.elapsed()))
    cost = Text()
    cost.append(f"{fmt.tokens(tin)} tok in / {fmt.tokens(tout)} out", style=theme.S_MUTED)
    cost.append(f" {gl.sep} ", style=theme.S_MUTED)
    cost.append(fmt.usd(usd), style=theme.S_LLM)
    cost.append(f" {gl.sep} ", style=theme.S_MUTED)
    cost.append(fmt.duration(elapsed), style=theme.S_MUTED)
    rows.append(("Cost", cost))
    return rows


__all__ = [
    "PhaseRule",
    "agent_turn_line",
    "supervisor_finished_panel",
    "supervisor_started_panel",
    "supervisor_summary",
    "supervisor_turn_line",
    "bench_progress_table",
    "bench_table",
    "block",
    "budget_phrases",
    "compare_table",
    "diff_panel",
    "diff_stats",
    "doctor_panels",
    "episodes_table",
    "error_panel",
    "fit",
    "header_panel",
    "iteration_tree",
    "kpi_cards",
    "llm_spinner",
    "notice_line",
    "operator_panel",
    "phase_rule",
    "phase_rule_for",
    "report_header",
    "report_summary_rows",
    "result_panel",
    "run_summary_rows",
    "section_label",
    "sim_bar",
    "spaced",
    "speed_sparkline",
    "status_line",
    "summary_panel",
    "trial_table",
    "version_block",
    "versions_table",
]
