"""The supervisor in the terminal, the plain log and the report. The policy's own numbers never move."""

import io

import pytest

from caap import report as rp
from caap.events import AgentTurn, RunStarted, SupervisorFinished, SupervisorStarted
from caap.records import EpisodeRecord, append_jsonl
from caap.report_schema import ReportData
from caap.ui import components as c
from caap.ui import theme
from caap.ui.console import make_console
from caap.ui.renderers import RichRenderer, plain_line
from caap.ui.report_view import print_report

STARTED = SupervisorStarted(
    episode=3, trigger="failed", reason="failed: the gripper closed on nothing", supervisor="Nemotron 3.5 Super VL via Nebius Token Factory",
    max_turns=8, max_s=180.0,
)  # fmt: skip
TURN = AgentTurn(episode=3, turn=1, llm_s=8.1, motion_s=1.4, snippet="s.open_gripper()\ns.look()", result="cube at (0.2, 0.05)")
RESCUED = SupervisorFinished(episode=3, ok=True, turns=4, wall_s=41.2, usd=0.012, diagnosis="the cube was 6 mm further left", stopped_by="task done")
LOST = SupervisorFinished(episode=3, ok=False, turns=8, wall_s=170.0, usd=0.03, diagnosis="", stopped_by="turn limit")


def show(events, width=100):
    screen = io.StringIO()
    console = make_console(file=screen, width=width, record=True, force_terminal=True)
    theme.use_ascii(False)
    renderer = RichRenderer(console, live=False, save=False)
    for event in events:
        renderer(event)
    renderer.close()
    return console.export_text(styles=False)


@pytest.mark.parametrize("width", [80, 100, 120])
def test_a_rescue_reads_as_a_story_in_the_terminal(width):
    text = show([RunStarted(task="t", task_text="x", coder="c"), STARTED, TURN, RESCUED], width)
    for needle in ("SUPERVISOR TAKES OVER", "the policy gave up", "the gripper closed on nothing", "Nemotron 3.5 Super VL",
                   "turn 1", "s.open_gripper()", "RESCUED", "6 mm further left", "4 turns"):  # fmt: skip
        assert needle in text, (needle, text)
    assert text.index("SUPERVISOR TAKES OVER") < text.index("turn 1") < text.index("RESCUED")
    assert max(len(line) for line in text.splitlines()) <= width


def test_a_failed_rescue_says_why():
    text = show([RunStarted(task="t", task_text="x", coder="c"), STARTED, LOST])
    assert "NOT RESCUED" in text and "turn limit" in text and "none given" in text


def test_plain_lines_are_one_greppable_line_each():
    started, finished = plain_line(STARTED, timestamps=False), plain_line(LOST, timestamps=False)
    assert started.startswith("supervisor takes over episode 3: trigger=failed") and "\n" not in started
    assert "NOT RESCUED" in finished and "stopped_by='turn limit'" in finished and "\n" not in finished
    assert "RESCUED turns=4" in plain_line(RESCUED, timestamps=False)


def episodes(tmp_path, supervisor):
    run = tmp_path / "20261202-130000-real-pick"
    run.mkdir()
    for i in range(9):
        append_jsonl(run / "episodes.jsonl", EpisodeRecord(mode="policy", backend="real", success=True, wall_s=14.0, version="v7", seed=i, placement=f"trial{i}"))
    append_jsonl(
        run / "episodes.jsonl",
        EpisodeRecord(mode="policy", backend="real", success=False, wall_s=6.0, version="v7", seed=9, placement="trial9", error="failed: x", supervisor=supervisor),
    )
    return run


RECORD = {
    "ok": True, "trigger": "failed", "reason": "failed: the gripper | closed on nothing", "diagnosis": "the cube was 6 mm further left",
    "turns": 4, "llm_calls": 4, "wall_s": 41.2, "usd": 0.012, "model_key": "nemotron_super_vl_nebius", "stopped_by": "task done",
}  # fmt: skip


def test_the_report_keeps_the_policy_and_the_rescue_apart(tmp_path):
    data = rp.build_report(episodes(tmp_path, RECORD), search_siblings=False)
    sup = data.supervisor
    assert (sup.policy_success, sup.episodes, sup.takeovers, sup.rescued) == (9, 10, 1, 1)
    assert sup.usd_per_takeover == pytest.approx(0.012) and sup.usd_per_episode == pytest.approx(0.0012)
    assert sup.triggers == {"failed": 1} and sup.backend == "real"
    assert data.policy.real_success == 9 and data.policy.llm_calls == 0 and data.policy.usd_per_episode == 0.0, "the policy alone"
    text = rp.to_markdown(data)
    assert "| Policy alone | 9/10 (real) |" in text and "| Policy with supervisor | 10/10 |" in text
    assert "the gripper / closed on nothing" in text, "a pipe in a model's words must not break the table"
    assert ReportData.from_dict(data.to_dict()).supervisor.rescued == 1


def test_the_report_view_shows_both_numbers(tmp_path):
    data = rp.build_report(episodes(tmp_path, RECORD), search_siblings=False)
    console = make_console(file=io.StringIO(), width=100, record=True, force_terminal=True)
    print_report(console, data)
    text = console.export_text(styles=False)
    assert "Supervisor" in text and "9/10" in text and "10/10" in text and "6 mm further left" in text


def test_the_zero_call_claim_names_the_policy_once_a_supervisor_was_called(tmp_path):
    def rendered(supervisor, folder):
        (tmp_path / folder).mkdir()
        data = rp.build_report(episodes(tmp_path / folder, supervisor), search_siblings=False)
        console = make_console(file=io.StringIO(), width=120, record=True, force_terminal=True)
        console.print(c.summary_panel("Summary", c.report_summary_rows(data)))
        console.print(c.kpi_cards(data))
        return rp.to_markdown(data), console.export_text(styles=False)

    markdown, screen = rendered(RECORD, "helped")
    assert "| LLM calls at run time, by the policy | 0 |" in markdown
    assert "supervisor called in 1 of 10" in screen and "LLM CALLS BY THE POLICY" in screen
    markdown, screen = rendered(None, "alone")
    assert "| LLM calls at run time | 0 |" in markdown
    assert "supervisor" not in screen.lower() and "LLM CALLS AT RUN TIME" in screen


def test_no_takeover_no_section(tmp_path):
    data = rp.build_report(episodes(tmp_path, None), search_siblings=False)
    assert data.supervisor is None and "Supervisor" not in rp.to_markdown(data)
