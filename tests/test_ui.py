"""The terminal UI: components render, the ASCII fallback is pure ASCII, renderers handle every event."""

from __future__ import annotations

import io
import json
import re
from pathlib import Path

import pytest
from rich.console import Console

from caap.events import (
    AgentTurn,
    BenchProgress,
    CodeProposed,
    EpisodeDone,
    EventBus,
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
)
from caap.report_schema import ReportData
from caap.types import CheckResult
from caap.ui import components as c
from caap.ui import fmt, theme
from caap.ui.console import make_console
from caap.ui.renderers import JsonRenderer, PlainRenderer, RichRenderer, make_renderer, plain_line
from caap.ui.state import RunState

FIXTURE = Path(__file__).resolve().parent.parent / "fixtures" / "sample_report.json"
WIDTH = 100

DIFF = (
    "--- policy_v1.py\n+++ policy_v2.py\n@@ -12,7 +12,7 @@\n PARAMS = {\n"
    "-    'approach_z': 0.10,\n+    'approach_z': 0.06,\n     'grip': 40,\n }\n"
)


@pytest.fixture(autouse=True)
def _unicode_glyphs():
    theme.use_ascii(False)
    yield
    theme.use_ascii(False)


def render(renderable, width: int = WIDTH) -> str:
    console = Console(
        width=width, record=True, file=io.StringIO(), force_terminal=False, legacy_windows=False
    )
    console.print(renderable)
    return console.export_text()


def run_started() -> RunStarted:
    return RunStarted(
        task="pick_place_bowl",
        task_text="Pick up the cube and put it in the bowl.",
        coder="Nemotron 3.5 Super VL via Nebius Token Factory",
        judge="Nemotron 3.5 Super VL (vision)",
        budgets={"max_iters": 8, "real_trials": 5, "speed_iters": 6, "budget_usd": 10, "deadline": "14:00"},
        run_dir="runs/20261202-141502",
    )


def version_events() -> list:
    events: list = [
        LLMCall(role="coder", model="nemotron", status="finished", latency_s=12.4, tokens_in=2700, tokens_out=400, usd=0.002),
        CodeProposed(version=1, changes=["first draft from the seed skeleton"], lessons=["approach from above"]),
        StaticCheck(version=1, ok=True),
        SimStarted(version=1, seeds=10),
    ]
    events += [SimSeedDone(version=1, seed=i, ok=i not in (2, 5, 7, 9), time_s=14.0) for i in range(10)]
    events += [
        SimSummary(version=1, success=6, total=10, median_time_s=14.8, refusals={"too_fast@3": 2}),
        CodeProposed(version=2, changes=["lowered the approach height to 6 cm"], diff=DIFF),
        StaticCheck(version=2, ok=True),
        SimStarted(version=2, seeds=10),
        SimSummary(version=2, success=10, total=10, median_time_s=14.2),
    ]
    return events


def all_events() -> list:
    """One of every event type, in a plausible order."""
    events: list = [
        run_started(),
        PhaseStarted(name="correctness", index=1, total=3),
        LLMCall(role="coder", model="Nemotron", status="started"),
    ]
    events += version_events()
    events += [
        LLMCall(role="judge", model="Nemotron", status="failed", error="timeout"),
        PhaseStarted(name="real", index=2, total=3),
        OperatorPrompt(keys=["r", "space"], message="Reset the scene, then press [r] to run  ·  [space] e-stop"),
        RealTrial(version=2, index=1, budget=5, success=True, human="y", vision_ok=True, duration_s=9.7,
                  track_err_deg=4.2, xy_offset_cm=(0.4, -0.2), recoveries=0),
        PhaseStarted(name="speed", index=3, total=3),
        SpeedCandidate(version=2, time_s=9.6, accepted=True),
        SpeedCandidate(version=3, time_s=7.9, accepted=False, reason="slower on seed 4"),
        PhaseStarted(name="agent", index=1, total=1),
        AgentTurn(episode=1, turn=1, llm_s=8.1, motion_s=1.2, snippet="s.look()", result="ok"),
        EpisodeDone(record={"mode": "agent", "backend": "sim", "success": True, "wall_s": 95.6,
                            "llm_s": 87.2, "motion_s": 8.4, "llm_calls": 11, "tokens_in": 52000,
                            "tokens_out": 3100, "usd": 0.031}),
        BenchProgress(model_key="nemotron_super_vl_nebius", run=1, runs=3, status="running", iterations=2, usd=0.01, minutes=3.2),
        Notice(level="warn", message="Token Factory returned 429, retrying"),
        RunFinished(ok=True, policy_path="runs/20261202-141502/policy_v5.py", totals={"usd": 0.018}),
    ]
    return events


# ------------------------------------------------------------------ formatting


def test_fmt_helpers():
    assert fmt.tokens(3100) == "3.1k"
    assert fmt.tokens(41200) == "41.2k"
    assert fmt.tokens(850) == "850"
    assert fmt.usd(0.002) == "$0.002"
    assert fmt.usd(0.14) == "$0.14"
    assert fmt.usd(31) == "$31.00"
    assert fmt.usd(0) == "$0"
    assert fmt.duration(702) == "11 min 42 s"
    assert fmt.ratio(12.13) == "12.1x"
    assert fmt.plural(1, "episode") == "episode" and fmt.plural(8, "episode") == "episodes"
    assert fmt.refusal("too_fast@3") == "too_fast @ step 3"
    assert len(fmt.trunc("x" * 500, 200)) == 200


# ------------------------------------------------------------------ components


def test_header_panel():
    out = render(c.header_panel(run_started()))
    for text in ("CaaP", "Code as a Policy", "pick_place_bowl", "Nemotron 3.5 Super VL", "8 sim iterations",
                 "5 real trials", "$10", "stop 14:00"):
        assert text in out, text
    assert "╭" in out and "╯" in out  # rounded box


def test_phase_rule_matches_the_mockup():
    out = render(c.phase_rule(1, 3, "CORRECTNESS", "simulation"))
    assert "1 · CORRECTNESS (simulation)" in out
    assert "━━ 1" in out
    assert max(len(line) for line in out.splitlines()) <= WIDTH


def test_sim_bar_cells():
    assert c.sim_bar(6, 10).plain == "██████░░░░"
    assert c.sim_bar(10, 10).plain == "█" * 10
    assert c.sim_bar(0, 10).plain == "░" * 10
    running = c.sim_bar(3, 10, done=5)
    assert running.plain == "███░░░░░░░" and len(running.plain) == 10
    assert len(c.sim_bar(5, 5).plain) == 5
    assert len(c.sim_bar(18, 20).plain) == theme.BAR_W


def test_iteration_tree_from_events():
    out = render(c.iteration_tree([e for e in version_events() if e.kind != "LLMCall"]))
    for text in ("v1", "written", "static check", "6/10", "median 14.8 s", "too_fast @ step 3 ×2",
                 "lesson: approach from above", "v2", "revised", "10/10", "lowered the approach height"):
        assert text in out, text
    assert "├─" in out and "╰─" in out


def test_version_costs_come_from_llm_events():
    state = RunState()
    for event in version_events():
        state.feed(event)
    v1 = state.versions[1]
    assert v1.llm_s == pytest.approx(12.4) and v1.total_tokens == 3100 and v1.usd == pytest.approx(0.002)
    assert "12.4 s · 3.1k tok · $0.002" in render(c.version_block(v1))


def test_in_progress_version_shows_spinner_and_partial_bar():
    state = RunState()
    for event in version_events()[:8]:  # code, static, sim started, 4 seeds
        state.feed(event)
    view = state.versions[1]
    assert view.checking and state.current() is view
    out = render(c.version_block(view))
    assert "sim" in out and "4/10 seeds" in out and "3 ok" in out
    assert any(ch in out for ch in theme.UNICODE.spinner)


def test_diff_panel_truncates_and_counts():
    out = render(c.diff_panel(DIFF, title="v1 → v2"))
    assert "diff v1 → v2" in out and "+1" in out and "-1" in out and "@@" in out
    long_diff = "@@ -1 +1 @@\n" + "\n".join(f"+line {i}" for i in range(60))
    out = render(c.diff_panel(long_diff, max_lines=25))
    assert "more lines" in out and "line 59" not in out


def test_trial_table():
    trial = RealTrial(version=3, index=1, budget=5, success=True, human="y", vision_ok=True, duration_s=9.7,
                      track_err_deg=4.2, xy_offset_cm=(0.4, -0.2), recoveries=0)
    out = render(c.trial_table([trial]))
    for text in ("verdict", "vision", "track err", "xy offset", "recoveries", "9.7 s", "4.2°", "+0.4, -0.2 cm"):
        assert text in out, text


def test_speed_sparkline():
    out = c.speed_sparkline([14.2, 12.0, 9.6, 7.9]).plain
    assert "14.2 s → 7.9 s" in out and "1.8x faster" in out
    assert c.speed_sparkline([]).plain == "no candidates yet"
    assert len(c.speed_sparkline([5.0, 5.0]).plain) > 2  # equal values do not divide by zero


def test_kpi_cards_from_the_fixture():
    report = ReportData.load(FIXTURE)
    out = render(c.kpi_cards(report))
    for text in ("SPEED", "faster per episode", "COST PER EPISODE", "LLM CALLS AT RUN TIME",
                 "live agent 95.6 s", "ILLUSTRATIVE"):
        assert text in out, text
    assert max(len(line) for line in out.splitlines()) <= WIDTH


def test_kpi_cards_without_an_agent_degrade():
    report = ReportData.load(FIXTURE)
    report.agent, report.compare = None, None
    out = render(c.kpi_cards(report))
    assert "no live-agent baseline yet" in out


def test_big_number():
    rows = c.big_number("12.1x", "#76B900")
    assert len(rows) == 3 and len({r.cell_len for r in rows}) == 1
    theme.use_ascii(True)
    assert [r.plain for r in c.big_number("12.1x", "")] == ["12.1x"]


def test_compare_table_from_the_fixture():
    report = ReportData.load(FIXTURE)
    out = render(c.compare_table(report))
    for text in ("Live agent", "CaaP policy", "95.6 s", "7.9 s", "12.1x faster", "Break-even",
                 "8 episodes on time", "1 episode on cost", "Projection", "(projection)", "ILLUSTRATIVE"):
        assert text in out, text


def test_compare_table_handles_missing_data():
    report = ReportData.load(FIXTURE)
    report.agent, report.compare = None, None
    out = render(c.compare_table(report))
    assert "CaaP policy" in out and "Break-even" in out and "not defined" in out


def test_bench_table_from_the_fixture():
    report = ReportData.load(FIXTURE)
    out = render(c.bench_table(report))
    for text in ("Nemotron 3.5 Super VL", "Claude Sonnet 5.5", "open", "closed", "3/3", "no model (scripted seed)", "8/10"):
        assert text in out, text
    assert max(len(line) for line in out.splitlines()) <= WIDTH


def test_versions_table_from_the_fixture():
    report = ReportData.load(FIXTURE)
    out = render(c.versions_table(report))
    for text in ("v1", "v5", "correct", "speed", "6/10", "10/10"):
        assert text in out, text


def test_doctor_panels():
    results = [
        CheckResult("System", "Python", "pass", "3.12.12"),
        CheckResult("Robot and camera", "Serial port", "fail", "COM4 not found", "plug in the hub"),
        CheckResult("Robot and camera", "Camera", "warn", "frame is dark", "turn on the lamp"),
        CheckResult("Simulation", "MuJoCo scene", "pass", "loads"),
    ]
    out = render(c.doctor_panels(results))
    for text in ("System", "Robot and camera", "Simulation", "✔", "⚠", "✖", "Next step", "plug in the hub",
                 "all good", "2 passed", "1 warning", "1 failed"):
        assert text in out, text


def test_result_and_error_panels():
    ok = render(c.result_panel(True, [("Policy", "runs/x/policy_v5.py"), ("Result", "Sim 10/10")],
                               ["caap real run runs/x/policy_v5.py", "caap report --compare"]))
    assert "DONE" in ok and "Next" in ok and "caap report --compare" in ok and "Sim 10/10" in ok
    bad = render(c.result_panel(False, "**Stopped** after 8 iterations", ["caap report"]))
    assert "FAILED" in bad and "Stopped" in bad
    err = render(c.error_panel("Model unreachable", "HTTP 401", "check the key", "caap doctor"))
    for text in ("Model unreachable", "Cause", "HTTP 401", "Hint", "Try", "caap doctor"):
        assert text in err, text


def test_llm_spinner_and_status_line():
    line = c.llm_spinner("revising", "Nemotron", started=100.0, version=2, now=108.1).plain
    assert "v2" in line and "revising" in line and "Nemotron" in line and "8.1 s" in line
    status = c.status_line(252, phase="phase 1/3", calls=7, tokens_in=18400, tokens_out=2900, usd=0.0091).plain
    assert "elapsed 04:12" in status and "7 LLM calls" in status and "18.4k in / 2.9k out" in status


def test_operator_panel_highlights_keys():
    out = render(c.operator_panel("Reset the scene, then press [r] to run", ["r", "space"], "Trial 1 / 5 · v3"))
    assert "Trial 1 / 5 · v3" in out and "[r]" in out and "[space]" in out


def test_budget_phrases_accepts_unknown_keys():
    assert c.budget_phrases({"max_iters": 8, "foo": 1})[0] == "8 sim iterations"
    assert "foo 1" in c.budget_phrases({"foo": 1})
    assert c.budget_phrases(None) == []


def test_every_component_is_pure_ascii_in_the_fallback():
    theme.use_ascii(True)
    report = ReportData.load(FIXTURE)
    state = RunState()
    for event in version_events():
        state.feed(event)
    pieces = [
        c.header_panel(run_started()),
        c.phase_rule(1, 3, "CORRECTNESS", "simulation"),
        c.iteration_tree(state.ordered()),
        c.diff_panel(DIFF),
        c.trial_table([RealTrial(version=1, index=1, budget=5, success=False, human="n", vision_ok=False,
                                 duration_s=9.0, track_err_deg=3.0, xy_offset_cm=(1.0, -1.0), recoveries=1)]),
        c.speed_sparkline([14.2, 9.6, 7.9]),
        c.kpi_cards(report),
        c.compare_table(report),
        c.bench_table(report),
        c.versions_table(report),
        c.doctor_panels([CheckResult("System", "Python", "warn", "old", "upgrade")]),
        c.result_panel(True, [("Policy", "x")], ["caap report"]),
        c.error_panel("Boom", "cause", "hint", "caap doctor"),
        c.operator_panel("press [r]", ["r"]),
        c.llm_spinner("revising", "Nemotron", started=1.0, version=2, now=3.0),
        c.status_line(10, calls=1, tokens_in=10, tokens_out=5, usd=0.001),
    ]
    for piece in pieces:
        out = render(piece)
        assert out.isascii(), [ch for ch in out if ord(ch) > 127][:5]


def test_theme_keeps_glyphs_single_width_and_free_of_variation_selectors():
    from rich.cells import cell_len

    for table in (theme.UNICODE, theme.ASCII):
        for name in ("ok", "fail", "warn", "arrow", "dot", "diamond", "branch", "last", "pipe", "hline",
                     "heavy", "bar_full", "bar_fail", "bar_empty", "to", "times", "degree"):
            glyph = getattr(table, name)
            assert "️" not in glyph, name
            assert cell_len(glyph) == len(glyph), (name, glyph)
        assert all(cell_len(ch) == 1 for ch in table.spinner + table.spark)


# ------------------------------------------------------------------ console


def test_make_console_modes():
    from caap.commands.common import GlobalOptions

    buf = io.StringIO()
    console = make_console(GlobalOptions(ui="plain"), file=buf)
    assert theme.is_ascii() and console.color_system is None

    console = make_console(GlobalOptions(), file=buf)
    assert not theme.is_ascii() and not console.is_terminal and console.record

    json_console = make_console(GlobalOptions(json=True))
    assert json_console.file is __import__("sys").stderr and theme.is_ascii()

    forced = make_console(GlobalOptions(no_color=True), file=io.StringIO(), force_terminal=True)
    forced.print("[bold red]x[/]")
    assert "\x1b[31" not in forced.file.getvalue() and "\x1b[1;31" not in forced.file.getvalue()


def test_recording_svg_has_no_cdn(tmp_path):
    from caap.ui.console import recorder, save_recording

    rec = recorder(80)
    rec.print(c.header_panel(run_started()))
    written = save_recording(rec, svg=tmp_path / "terminal.svg", html=tmp_path / "terminal.html", title="caap run")
    assert [p.name for p in written] == ["terminal.svg", "terminal.html"]
    svg = (tmp_path / "terminal.svg").read_text(encoding="utf-8")
    assert "cdnjs" not in svg and "@font-face" not in svg and "pick_place_bowl" in svg
    assert "cdnjs" not in (tmp_path / "terminal.html").read_text(encoding="utf-8")


# ------------------------------------------------------------------ renderers


def rich_console(width: int = WIDTH, *, terminal: bool = False) -> Console:
    return Console(
        file=io.StringIO(),
        width=width,
        height=40,
        record=True,
        force_terminal=terminal,
        color_system="truecolor" if terminal else None,
        legacy_windows=False,
    )


def test_state_reduces_a_run():
    state = RunState()
    for event in all_events():
        state.feed(event)
    assert state.run is not None and state.finished is not None and state.finished.ok
    assert [v.version for v in state.ordered()][:2] == [1, 2]
    assert state.llm_calls == 1 and state.tokens_in == 2700 and state.usd == pytest.approx(0.002)
    assert state.first_time() == pytest.approx(14.2)  # v1 was 6/10, so v2 is the first correct one
    assert state.best_time() == pytest.approx(9.6)
    assert state.real_counts() == (1, 1)
    assert state.versions[1].sim_counts() == (6, 10, 10)


def test_plain_renderer_handles_every_event_type_in_ascii():
    buf = io.StringIO()
    renderer = PlainRenderer(stream=buf, timestamps=False)
    events = all_events()
    for event in events:
        renderer(event)
    renderer.close()
    text = buf.getvalue()
    assert len(text.splitlines()) == len(events)  # one line per event
    assert text.isascii()
    for needle in (
        "run started: task=pick_place_bowl",
        "phase 1/3: CORRECTNESS",
        "v1 sim 6/10 median 14.8 s",
        "too_fast @ step 3 x2",
        "operator: keys=[r, space]",
        "real trial 1/5: ok human=y",
        "speed candidate 9.6 s: accepted",
        "agent episode 1 turn 1",
        "episode done",
        "bench nemotron_super_vl_nebius run 1/3: running",
        "warn: Token Factory",
        "run finished: ok",
    ):
        assert needle in text, needle


def test_plain_lines_for_events_added_later_do_not_crash():
    from dataclasses import dataclass

    from caap.events import Event

    @dataclass(kw_only=True)
    class Future(Event):
        thing: int = 3

    line = plain_line(Future(), timestamps=False)
    assert "Future" in line and "thing=3" in line


def test_json_renderer_writes_one_json_object_per_event():
    buf = io.StringIO()
    renderer = JsonRenderer(buf)
    events = all_events()
    for event in events:
        renderer(event)
    rows = [json.loads(line) for line in buf.getvalue().splitlines()]
    assert [r["type"] for r in rows] == [e.kind for e in events]
    assert rows[0]["task"] == "pick_place_bowl"


def test_rich_renderer_prints_a_clean_transcript_without_live():
    console = rich_console()
    renderer = RichRenderer(console, live=False, save=False)
    for event in all_events():
        renderer(event)
    renderer.close()
    out = console.export_text()
    for needle in (
        "CaaP · Code as a Policy",
        "1 · CORRECTNESS (simulation)",
        "v1  ✔ written  12.4 s · 3.1k tok · $0.002",
        "██████░░░░  6/10   median 14.8 s",
        "too_fast @ step 3 ×2",
        "v2  ✔ revised",
        "2 · REAL ADAPTATION",
        "verdict",
        "+0.4, -0.2 cm",
        "3 · SPEED",
        "Speed",
        "faster",
        "judge call failed: timeout",
        "Token Factory returned 429",
        "DONE",
        "Next   caap real run runs/20261202-141502/policy_v5.py",
    ):
        assert needle in out, needle
    assert "Traceback" not in out
    assert max(len(line) for line in out.splitlines()) <= WIDTH


def test_live_view_shows_work_in_flight():
    console = rich_console()
    renderer = RichRenderer(console, live=False, save=False)
    events = all_events()
    for event in events[:3]:  # RunStarted, PhaseStarted, LLM call started
        renderer(event)
    snapshot = rich_console()
    snapshot.print(renderer._build_live())
    out = snapshot.export_text()
    assert "writing" in out and "Nemotron" in out and "v1" in out  # the first version is being written
    for event in events[3:14]:  # up to part-way through the sim of v1
        renderer(event)
    snapshot = rich_console()
    snapshot.print(renderer._build_live())
    out = snapshot.export_text()
    assert "v1" in out and "seeds" in out and "elapsed" in out and "LLM call" in out


def test_diff_panel_stays_in_the_live_view_for_the_latest_version():
    console = rich_console()
    renderer = RichRenderer(console, live=False, save=False)
    for event in all_events():
        renderer(event)
        if event.kind == "SimStarted" and event.version == 2:
            break
    snapshot = rich_console()
    snapshot.print(renderer._build_live())
    out = snapshot.export_text()
    assert "diff v1 → v2" in out and "approach_z" in out and "@@" in out


def test_live_renderer_runs_on_a_terminal_and_cleans_up():
    import time as _time

    console = rich_console(terminal=True)
    renderer = RichRenderer(console, live=True, save=False)
    bus = EventBus([renderer])
    for event in all_events():
        bus.publish(event)
        _time.sleep(0.005)
    bus.close()
    renderer.close()
    out = console.file.getvalue()
    assert "CaaP" in out and "DONE" in out and "Traceback" not in out
    assert renderer._live is None and console.record  # recording restored


def test_renderer_saves_terminal_svg_and_html_into_the_run_dir(tmp_path):
    console = rich_console()
    renderer = RichRenderer(console, live=False)
    events = all_events()
    events[0] = RunStarted(task="pick_place_bowl", run_dir=str(tmp_path))
    for event in events:
        renderer(event)
    svg = (tmp_path / "terminal.svg").read_text(encoding="utf-8")
    assert "pick_place_bowl" in svg and "cdnjs" not in svg
    assert (tmp_path / "terminal.html").exists()


def test_pause_prints_the_operator_prompt_and_resume_restarts():
    console = rich_console(terminal=True)
    renderer = RichRenderer(console, live=True, save=False)
    for event in all_events()[:2]:
        renderer(event)
    assert renderer._live is not None
    renderer(OperatorPrompt(keys=["r", "space"], message="Reset the scene, then press [r] to run"))
    renderer.pause()
    assert renderer._live is None
    assert "Trial 1" in console.file.getvalue() and "Reset the scene" in console.file.getvalue()
    renderer.resume()
    assert renderer._live is not None
    renderer.close()


def test_make_renderer_picks_the_right_renderer(monkeypatch):
    from caap.commands.common import GlobalOptions

    monkeypatch.delenv("NO_COLOR", raising=False)
    tty = rich_console(terminal=True)
    assert isinstance(make_renderer(GlobalOptions(), tty), RichRenderer)
    assert isinstance(make_renderer(GlobalOptions(ui="plain"), tty), PlainRenderer)
    assert isinstance(make_renderer(GlobalOptions(no_color=True), tty), PlainRenderer)
    assert isinstance(make_renderer(GlobalOptions(json=True), tty), JsonRenderer)
    assert isinstance(make_renderer(GlobalOptions(), rich_console(terminal=False)), PlainRenderer)
    monkeypatch.setenv("NO_COLOR", "1")
    assert isinstance(make_renderer(GlobalOptions(), tty), PlainRenderer)


def test_read_key_from_a_pipe(monkeypatch):
    from caap.ui import keys

    monkeypatch.setattr("sys.stdin", io.StringIO("x\nr\n"))
    assert keys.read_key(["r", "space"]) == "r"
    monkeypatch.setattr("sys.stdin", io.StringIO(" \n"))
    assert keys.read_key(["space"]) == "space"
    monkeypatch.setattr("sys.stdin", io.StringIO(""))
    assert keys.read_key(["r"]) is None
    assert keys.normalise("\x1b") == "esc" and keys.normalise("Y") == "y"


def test_prompt_operator_publishes_pauses_reads_and_resumes():
    from caap.ui import keys

    calls: list[str] = []

    class FakeRenderer:
        def pause(self):
            calls.append("pause")

        def resume(self):
            calls.append("resume")

    seen: list = []
    bus = EventBus([seen.append])
    key = keys.prompt_operator(
        ["r"],
        "press [r]",
        bus=bus,
        renderer=FakeRenderer(),
        read=lambda valid, timeout=None: calls.append("read") or "r",
    )
    bus.close()
    assert key == "r" and calls == ["pause", "read", "resume"]
    assert seen and seen[0].kind == "OperatorPrompt"


# ------------------------------------------------------------------ ui demo


def test_ui_demo_runs_plain_and_fast():
    from typer.testing import CliRunner

    from caap.cli import app

    result = CliRunner().invoke(app, ["ui", "demo", "--plain", "--fast"])
    assert result.exit_code == 0, result.output
    for needle in ("ILLUSTRATIVE", "run finished: ok", "kpi_cards", "compare_table", "doctor_panels", "FAILED"):
        assert needle in result.output, needle


def test_ui_demo_saves_a_recording(tmp_path):
    from typer.testing import CliRunner

    from caap.cli import app

    target = tmp_path / "terminal.svg"
    result = CliRunner().invoke(app, ["ui", "demo", "--fast", "--svg", str(target)])
    assert result.exit_code == 0, result.output
    assert target.exists() and "<svg" in target.read_text(encoding="utf-8")


# ------------------------------------------------------------------ help styling


def test_help_panels_are_ordered_and_styling_is_idempotent():
    from typer.testing import CliRunner

    from caap.cli import app
    from caap.ui import help as ui_help

    ui_help.apply()
    ui_help.apply()
    out = CliRunner().invoke(app, ["--help"]).output
    positions = [out.index(panel) for panel in ("Setup", "Robot", "Simulation", "Policy loop", "Results")]
    assert positions == sorted(positions), "panels must read Setup, Robot, Simulation, Policy loop, Results"
    assert "doctor" in out and "ui" in out


def test_renderer_survives_odd_totals_and_failed_runs():
    console = rich_console()
    renderer = RichRenderer(console, live=False, save=False)
    renderer(run_started())
    renderer(RunFinished(ok=True, policy_path="runs/x/policy_v1.py", totals={"usd": {"not": "a number"}, "tokens_in": "lots"}))
    out = console.export_text()
    assert "run finished" in out.lower() or "DONE" in out  # the pretty panel or the plain fallback line

    console = rich_console()
    renderer = RichRenderer(console, live=False, save=False)
    for event in version_events()[:12]:
        renderer(event)
    renderer(RunFinished(ok=False, message="**Stopped** after 8 iterations: sim stayed at `6/10`."))
    out = console.export_text()
    assert "FAILED" in out and "Stopped after 8 iterations" in out and "caap report" in out
    assert "v1  ✔ written" in out  # the version in flight is flushed, not lost


def test_ascii_console_keeps_the_whole_transcript_ascii():
    theme.use_ascii(True)
    console = Console(file=io.StringIO(), width=WIDTH, record=True, force_terminal=False, legacy_windows=False)
    renderer = RichRenderer(console, live=False, save=False)
    for event in all_events():
        renderer(event)
    out = console.export_text()
    assert out.isascii() and "== 1 | CORRECTNESS (simulation)" in out and "DONE" in out


def test_close_without_run_finished_keeps_the_version_in_flight(tmp_path):
    console = rich_console()
    renderer = RichRenderer(console, live=False)
    renderer(RunStarted(task="pick_place_bowl", run_dir=str(tmp_path)))
    for event in version_events()[:8]:  # v1 is in the middle of its simulation
        renderer(event)
    assert "v1" not in console.export_text()  # still in flight: nothing committed yet
    renderer.close()  # Ctrl-C: no RunFinished arrives
    out = console.export_text()
    assert "v1  ✔ written" in out and "static check" in out
    assert (tmp_path / "terminal.svg").exists()
    renderer.close()  # idempotent


def test_a_terminal_that_cannot_do_live_degrades_to_the_transcript(monkeypatch):
    from rich.live import Live

    def boom(self):
        raise OSError("no cursor control here")

    monkeypatch.setattr(Live, "start", boom)
    console = rich_console(terminal=True)
    renderer = RichRenderer(console, live=True, save=False)
    for event in all_events():
        renderer(event)
    assert renderer._live is None and renderer.use_live is False
    assert "DONE" in console.file.getvalue()


def test_lazy_exports_of_the_ui_package():
    import caap.ui as ui

    assert ui.make_console is make_console and ui.make_renderer is make_renderer
    assert ui.RichRenderer is RichRenderer and ui.PlainRenderer is PlainRenderer and ui.JsonRenderer is JsonRenderer
    assert ui.theme is theme and ui.help.apply and ui.keys.read_key
    with pytest.raises(AttributeError):
        ui.nothing_here  # noqa: B018


# ------------------------------------------------------------------ short changes and the versions table

LONG_CHANGES = [  # the first bullets of a real run: several sentences each
    "First version, so this is the plan rather than a response to feedback. Detect with look(), then "
    "refine_cube() at a hover height, and grasp at its result with the jaws open wide. x_off and y_off start at 0.0.",
    "Seeds 2 and 3 were refused at the lift with joint_limit@0. Both cubes are close to the base (x≈0.16–0.18), "
    "where a 12 cm carry height with the gripper pointing down is out of joint range.",
    "Lift and transport are now one 2-waypoint plan (lift_z, then over the bowl) instead of two separate plans. "
    "This removes a stop and a re-plan.",
    "The only structural change is that cube_in_bowl() now runs right after the release, followed by a single "
    "go_home(). v1 went home, checked the bowl, then went home again.",
]


def long_report() -> ReportData:
    report = ReportData.load(FIXTURE)
    report.synthesis.versions = []
    from caap.report_schema import VersionSummary

    for i, (text, ok, phase) in enumerate(zip(LONG_CHANGES, (7, 10, 8, 9), ("correctness", "correctness", "speed", "speed")), 1):
        report.synthesis.versions.append(
            VersionSummary(version=i, phase=phase, sim_success=ok, sim_total=10, median_time_s=13.4 - i / 2,
                           changes=[text, "A second bullet that must not show up in the table."], accepted=i < 3, usd=0.01 * i)
        )
    return report


def test_short_change():
    assert fmt.short_change("Lowered the approach height to 6 cm. Then more text follows.") == "Lowered the approach height to 6 cm"
    assert fmt.short_change("Moved x by 0.4 cm, see x≈0.16. Next.") == "Moved x by 0.4 cm, see x≈0.16"  # decimals are not full stops
    assert fmt.short_change("Use PARAMS, e.g. approach_z, for tuning. More.") == "Use PARAMS, e.g. approach_z, for tuning"
    assert fmt.short_change("Seeds 2 and 3 were refused at the lift with joint_limit@0. Both cubes") == "Seeds 2 and 3 were refused at the lift with joint_limit@0"
    assert fmt.short_change("  - a bullet marker and   odd\n spacing.  ") == "a bullet marker and odd spacing"
    assert fmt.short_change("") == "" and fmt.short_change("   ") == ""
    assert fmt.short_change("No full stop and short") == "No full stop and short"
    long = "x" * 5
    sentence = " ".join([long] * 30)
    out = fmt.short_change(sentence, 70)
    assert len(out) <= 70 and out.endswith("…") and not out[:-1].endswith(" ")
    assert fmt.short_change(sentence, 70, "...").endswith("...") and len(fmt.short_change(sentence, 70, "...")) <= 70
    assert fmt.short_change("word " * 40, 20) == "word word word…"
    assert len(fmt.short_change("a" * 200, 70)) == 70  # one very long word is cut hard


def test_versions_table_is_one_line_per_version_at_every_width():
    report = long_report()
    n = len(report.synthesis.versions)
    for ascii_mode in (False, True):
        theme.use_ascii(ascii_mode)
        for width in (60, 70, 80, 100, 120):
            out = render(c.versions_table(report), width=width)
            lines = [line for line in out.splitlines() if line.strip()]
            data = [line for line in lines if re.match(r"v\d", line.lstrip())]
            assert len(data) == n and len(lines) == n + 2, (ascii_mode, width, out)  # header, rule, one per version
            assert max(len(line) for line in lines) <= min(width, theme.WIDTH), (ascii_mode, width)
            assert "7/10" in data[0] and "10/10" in data[1], (ascii_mode, width, data[0])  # the count is never cut
            assert "second bullet" not in out  # only the first bullet
            assert out.isascii() if ascii_mode else True
    theme.use_ascii(False)


def test_versions_table_text_is_the_first_sentence_or_70_characters():
    out = render(c.versions_table(long_report()), width=100)
    assert "First version, so this is the plan" in out
    assert "Seeds 2 and 3 were refused at the lift" in out
    assert "x_off and y_off" not in out and "Detect with look()" not in out  # later sentences are dropped
    lines = out.splitlines()
    header = next(line for line in lines if "what changed" in line)
    start = header.index("what changed")
    cells = [line[start:].rstrip() for line in lines if re.match(r"v\d", line.lstrip())]
    assert len(cells) == 4 and all(0 < len(cell) <= 70 for cell in cells), cells
    assert cells[0].startswith("First version, so this is the") and cells[1].startswith("Seeds 2 and 3")
    narrow = render(c.versions_table(long_report()), width=80)
    assert out.count("…") >= 1 and narrow.count("…") >= 1  # cut with an ellipsis, never wrapped


def test_the_full_changes_stay_in_markdown_and_json():
    from caap import report as rp

    report = long_report()
    text = rp.to_markdown(report)
    assert "x_off and y_off start at 0.0." in text and "A second bullet that must not show up in the table." in text
    assert report.synthesis.versions[0].changes[0] == LONG_CHANGES[0]

