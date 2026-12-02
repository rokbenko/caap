"""`caap report`: the math of plan 7.3, graceful degradation, Markdown, and the command."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from typer.testing import CliRunner

from caap import report as rp
from caap.cli import app
from caap.events import (
    CodeProposed,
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
from caap.records import EpisodeRecord, LLMRecord, append_jsonl
from caap.report_schema import ReportData

FIXTURE = Path(__file__).resolve().parent.parent / "fixtures" / "sample_report.json"
T0 = 1_764_680_000.0  # an arbitrary start time; every event time is relative to it


def _events() -> list:
    """A five-version run that mirrors the fixture: 11 min 42 s, 5 iterations, 3 real trials."""
    ev: list = [
        RunStarted(ts=T0, task="pick_place_bowl", task_text="Pick up the cube and put it in the bowl.",
                   coder="Nemotron 3.5 Super VL via Nebius Token Factory", judge="Nemotron 3.5 Super VL (vision)"),
        PhaseStarted(ts=T0 + 1, name="correctness", index=1, total=3),
    ]
    plan = [
        # version, phase, sim ok, median, refusals, changes, real trials (success flags), speed (time, accepted)
        (1, "correctness", 6, 14.8, {"too_fast@3": 2}, ["first draft from the seed skeleton"], [], None),
        (2, "correctness", 9, 14.2, {}, ["lowered the approach height to 6 cm", "merged retreat and home"], [], None),
        (3, "real", 10, 13.9, {}, ["corrected the x offset by 0.4 cm from the camera"], [True], None),
        (4, "speed", 10, 9.6, {}, ["shorter durations"], [], (9.6, True)),
        (5, "speed", 10, 7.9, {}, ["opened the gripper during the final descent"], [True, True], (7.9, True)),
    ]
    t = T0 + 2
    phase = ""
    for version, ph, ok, med, refusals, changes, trials, speed in plan:
        if ph != phase and ph != "correctness":
            ev.append(PhaseStarted(ts=t, name=ph, index={"real": 2, "speed": 3}[ph], total=3))
        phase = ph
        ev.append(CodeProposed(ts=t + 1, version=version, changes=changes))
        ev.append(StaticCheck(ts=t + 2, version=version, ok=True))
        ev.append(SimStarted(ts=t + 3, version=version, seeds=10))
        ev += [SimSeedDone(ts=t + 4, version=version, seed=i, ok=i < ok) for i in range(10)]
        ev.append(SimSummary(ts=t + 5, version=version, success=ok, total=10, median_time_s=med, refusals=refusals))
        for index, success in enumerate(trials, 1):
            ev.append(RealTrial(ts=t + 6, version=version, index=index, budget=5, success=success, human="y"))
        if speed:
            ev.append(SpeedCandidate(ts=t + 7, version=version, time_s=speed[0], accepted=speed[1]))
        t += 100
    ev.append(RunFinished(ts=T0 + 702, ok=True, policy_path="runs/20261202-141502/policy_v5.py"))
    return ev


def _llm_records() -> list[LLMRecord]:
    """14 calls: 41 200 tokens in, 6 300 out, $0.018."""
    rows = []
    for i in range(14):
        rows.append(
            LLMRecord(
                ts=T0 + i, run_id="r", role="coder" if i % 5 else "judge", model_key="nemotron_super_vl_nebius",
                model_id="nvidia/Nemotron-3.5-Super-VL", purpose="code" if i % 5 else "judge",
                tokens_in=3000 if i < 13 else 2200, tokens_out=450, usd=0.001 if i < 13 else 0.005, latency_s=10.0,
            )
        )
    return rows


def _agent_episodes() -> list[EpisodeRecord]:
    walls = [90.2, 95.6, 101.3, 150.0, 150.0]
    return [
        EpisodeRecord(mode="agent", backend="real", success=i < 3, wall_s=w, llm_s=87.2 if i < 3 else 140.0,
                      motion_s=8.4 if i < 3 else 10.0, llm_calls=11, tokens_in=52000, tokens_out=3100, usd=0.031,
                      model_key="nemotron_super_vl_nebius", version="agent-1")
        for i, w in enumerate(walls)
    ]


def _policy_episodes() -> list[EpisodeRecord]:
    walls = [7.5, 7.6, 7.8, 7.9, 7.9, 7.9, 8.0, 8.2, 8.4, 9.0]
    return [
        EpisodeRecord(mode="policy", backend="real", success=i < 9, wall_s=w, motion_s=w, version="v5")
        for i, w in enumerate(walls)
    ]


def _bench_runs() -> list[dict]:
    def runs(key, open_weights, iters, minutes, usd, latency, cycle, reasoning=None):
        return [
            {"model_key": key, "open_weights": open_weights, "passed": True, "iterations": it, "minutes": mn,
             "usd": u, "latency_s": lat, "final_sim_success": 10, "final_cycle_s": cy, "reasoning": reasoning}
            for it, mn, u, lat, cy in zip(iters, minutes, usd, latency, cycle)
        ]

    return runs("nemotron_super_vl_nebius", True, [3, 4, 2], [9.2, 10.0, 8.0], [0.06, 0.07, 0.05],
                [14.1, 13.0, 15.0], [8.3, 8.5, 8.1], "low") + runs(
        "claude_sonnet", False, [2, 2, 3], [6.4, 6.0, 7.0], [0.52, 0.50, 0.55], [9.8, 9.0, 10.5], [8.1, 8.0, 8.4]
    )


def make_run(root: Path, name: str = "20261202-141502", *, agent: bool = True, bench: bool = True,
             policy_episodes: bool = True, events: bool = True, llm: bool = True) -> Path:
    run = root / name
    run.mkdir(parents=True)
    if events:
        with (run / "events.jsonl").open("w", encoding="utf-8", newline="\n") as fh:
            for event in _events():
                fh.write(json.dumps(event.to_dict()) + "\n")
    if llm:
        for rec in _llm_records():
            append_jsonl(run / "llm.jsonl", rec)
    rows = (_policy_episodes() if policy_episodes else []) + (_agent_episodes() if agent else [])
    for rec in rows:
        append_jsonl(run / "episodes.jsonl", rec)
    if bench:
        (run / "bench.json").write_text(json.dumps(_bench_runs()), encoding="utf-8")
    return run


# ------------------------------------------------------------------ the math


def test_report_math_matches_the_fixture_numbers(tmp_path):
    report = rp.build_report(make_run(tmp_path))
    synth, policy, agent, comp = report.synthesis, report.policy, report.agent, report.compare

    assert synth.minutes == pytest.approx(11.7)  # 702 s
    assert (synth.iterations, synth.sim_runs, synth.real_trials, synth.llm_calls) == (5, 5, 3, 14)
    assert (synth.tokens_in, synth.tokens_out) == (41200, 6300)
    assert synth.usd == pytest.approx(0.018)
    assert [v.version for v in synth.versions] == [1, 2, 3, 4, 5]
    assert (synth.versions[0].sim_success, synth.versions[0].sim_total, synth.versions[0].refusals) == (6, 10, {"too_fast@3": 2})
    assert (synth.versions[2].real_success, synth.versions[2].real_total) == (1, 1)

    assert policy.path == "runs/20261202-141502/policy_v5.py"
    assert (policy.sim_success, policy.sim_total) == (10, 10)
    assert (policy.real_success, policy.real_total) == (9, 10)
    assert policy.median_time_s == pytest.approx(7.9)
    assert policy.first_time_s == pytest.approx(14.2)  # v2 is the first version above 9 of 10
    assert policy.llm_calls == 0 and policy.usd_per_episode == 0.0

    assert agent is not None and (agent.episodes, agent.successes, agent.backend) == (5, 3, "real")
    assert agent.median_wall_s == pytest.approx(95.6)
    assert agent.median_llm_s == pytest.approx(87.2) and agent.median_motion_s == pytest.approx(8.4)
    assert agent.calls_per_episode == 11 and agent.tokens_in_per_episode == 52000
    assert agent.usd_per_episode == pytest.approx(0.031) and len(agent.rows) == 5

    assert comp is not None
    assert comp.speedup == pytest.approx(95.6 / 7.9)
    assert comp.speedup == pytest.approx(12.1, abs=0.05)
    assert comp.breakeven_episodes_time == 9.0, "702 / 87.7 is 8.005: the ninth episode repays it"
    assert comp.breakeven_episodes_usd == 1.0
    assert comp.cost_per_1000_agent == pytest.approx(31.0)
    assert comp.cost_per_1000_caap == pytest.approx(0.018)
    (proj,) = comp.projection
    assert proj["label"] == "same token counts at Claude Sonnet 5.5 list price (projection)"
    assert proj["usd_per_episode"] == pytest.approx((52000 * 2.0 + 3100 * 10.0) / 1e6)
    assert proj["projection"] is True


def test_bench_rows_are_aggregated_per_model(tmp_path):
    report = rp.build_report(make_run(tmp_path))
    rows = {r.model_key: r for r in report.bench.rows}
    nemotron = rows["nemotron_super_vl_nebius"]
    assert (nemotron.runs, nemotron.passed, nemotron.open_weights, nemotron.reasoning) == (3, 3, True, "low")
    assert nemotron.median_iters == 3 and nemotron.median_minutes == pytest.approx(9.2)
    assert nemotron.usd_per_policy == pytest.approx(0.06) and nemotron.median_latency_s == pytest.approx(14.1)
    assert nemotron.final_sim_success_median == 10 and nemotron.final_cycle_s_median == pytest.approx(8.3)
    assert rows["claude_sonnet"].open_weights is False and rows["claude_sonnet"].median_iters == 2


def test_bench_json_in_the_schemas_own_shape_passes_through():
    fixture = ReportData.load(FIXTURE).bench
    again = rp.parse_bench(json.loads(json.dumps(__import__("dataclasses").asdict(fixture))))
    assert again is not None and [r.model_key for r in again.rows] == [r.model_key for r in fixture.rows]
    assert again.seed_policy == fixture.seed_policy and again.protocol == fixture.protocol


def test_models_carry_roles_and_prices(tmp_path):
    report = rp.build_report(make_run(tmp_path))
    models = {m.key: m for m in report.models}
    nemotron = models["nemotron_super_vl_nebius"]
    assert nemotron.open_weights and nemotron.provider == "nebius" and nemotron.price_in == 0.30
    assert "coder" in nemotron.role and "judge" in nemotron.role and "agent" in nemotron.role
    assert models["claude_sonnet"].open_weights is False and "bench baseline" in models["claude_sonnet"].role


def test_divisors_that_are_not_positive_give_none():
    assert rp.speedup(95.6, 7.9) == pytest.approx(12.101, abs=1e-3)
    assert rp.speedup(None, 7.9) is None and rp.speedup(95.6, None) is None and rp.speedup(95.6, 0) is None
    assert rp.breakeven(0.0208, 0.0084, 0.0) == 3.0, "2.48 rounds UP: two episodes have not repaid it"
    assert rp.breakeven(8.0, 1.0, 0.0) == 8.0, "an exact ratio stays"
    assert rp.breakeven(702, 7.9, 7.9) is None  # saves nothing
    assert rp.breakeven(702, 5.0, 7.9) is None  # the policy is slower
    assert rp.breakeven(0.018, 0.0, 0.0) is None
    assert rp.breakeven(None, 95.6, 7.9) is None
    assert rp.breakeven(0.0, 0.031, 0.0) == 0.0  # a free synthesis is repaid at once


def test_agent_faster_than_the_policy_shows_up_as_slower(tmp_path):
    run = make_run(tmp_path, agent=False)
    for rec in _agent_episodes():
        rec.wall_s = 4.0 if rec.success else 150.0
        rec.usd = 0.0
        append_jsonl(run / "episodes.jsonl", rec)
    report = rp.build_report(run)
    assert report.compare.speedup < 1  # the table says so; nothing is hidden
    assert report.compare.breakeven_episodes_time is None and report.compare.breakeven_episodes_usd is None
    assert "slower" in rp.to_markdown(report)


def test_agent_without_a_success_has_no_speedup(tmp_path):
    run = make_run(tmp_path, agent=False)
    for rec in _agent_episodes():
        rec.success = False
        append_jsonl(run / "episodes.jsonl", rec)
    report = rp.build_report(run)
    assert report.agent.successes == 0 and report.agent.median_wall_s is None
    assert report.compare.speedup is None and report.compare.breakeven_episodes_time is None
    assert any("no successful episode" in n for n in report.notes)


# ------------------------------------------------------------------ missing data


def test_no_agent_and_no_bench_degrade_gracefully(tmp_path):
    report = rp.build_report(make_run(tmp_path, agent=False, bench=False), search_siblings=False)
    assert report.agent is None and report.compare is None and report.bench is None
    assert report.policy.median_time_s == pytest.approx(7.9) and report.synthesis.iterations == 5
    assert any("no live-agent baseline" in n for n in report.notes)
    assert not any("bench" in n.lower() for n in report.notes)  # `caap bench` is cut: no note, no hint
    assert "## A. Live agent" not in rp.to_markdown(report)


def test_an_empty_run_directory_still_reports(tmp_path):
    empty = tmp_path / "20261202-100000"
    empty.mkdir()
    report = rp.build_report(empty)
    assert report.synthesis.iterations == 0 and report.policy.path == "" and report.agent is None
    assert report.notes
    assert rp.to_markdown(report).startswith("# CaaP report")


def test_events_only_run_falls_back_to_the_events_for_costs(tmp_path):
    run = make_run(tmp_path, llm=False, policy_episodes=False, agent=False, bench=False)
    report = rp.build_report(run, search_siblings=False)
    assert report.synthesis.llm_calls == 0  # no LLMCall events and no llm.jsonl: nothing invented
    assert report.policy.median_time_s == pytest.approx(7.9)  # from the accepted speed candidate
    assert (report.policy.real_success, report.policy.real_total) == (2, 2)  # the final version only (v3 had one more)


def test_agent_episodes_and_bench_are_found_in_a_sibling_run(tmp_path):
    older = make_run(tmp_path, "20261202-120000", events=False, llm=False, policy_episodes=False)
    newer = make_run(tmp_path, "20261202-141502", agent=False, bench=False)
    report = rp.build_report(newer)
    assert report.agent is not None and report.agent.episodes == 5
    assert report.bench is not None and len(report.bench.rows) == 2
    assert any("20261202-120000" in n for n in report.notes)
    assert older.exists()


def test_unreadable_lines_are_skipped(tmp_path):
    run = make_run(tmp_path)
    with (run / "events.jsonl").open("a", encoding="utf-8") as fh:
        fh.write("not json\n" + json.dumps({"type": "SomethingNew", "x": 1}) + "\n")
    report = rp.build_report(run)
    assert report.synthesis.iterations == 5


def test_latest_run_dir_uses_the_stamp_not_the_mtime(tmp_path):
    older = make_run(tmp_path, "20261202-090000")
    newer = make_run(tmp_path, "20261202-141502")
    (older / "touched.txt").write_text("later mtime", encoding="utf-8")  # must not make it "latest"
    assert rp.latest_run_dir(tmp_path) == newer
    assert rp.latest_run_dir(tmp_path / "nowhere") is None
    (tmp_path / "validated.json").write_text("{}", encoding="utf-8")  # files are not runs
    assert rp.latest_run_dir(tmp_path) == newer


# ------------------------------------------------------------------ Markdown and claim guard


def test_markdown_has_every_section_and_the_numbers(tmp_path):
    text = rp.to_markdown(rp.build_report(make_run(tmp_path)))
    for needle in ("# CaaP report: pick_place_bowl", "## Result", "## One-time synthesis cost", "### Versions",
                   "## A. Live agent vs frozen policy", "## B. Open vs closed coders", "## Models", "## Notes",
                   "95.6 s", "7.9 s", "12.1x faster", "9 episodes on time", "1 episode on cost", "$31.00",
                   "$0.018", "11.7 min", "41.2k / 6.3k", "(projection)", "6/10", "too_fast @ step 3 ×2",
                   "nemotron_super_vl_nebius"):
        assert needle in text, needle


def test_markdown_is_formatted_from_the_report_only(tmp_path):
    report = rp.build_report(make_run(tmp_path))
    report.agent.median_wall_s = 123.4  # change the data, not the run: the text must follow
    report.compare.speedup = 15.6
    report.synthesis.usd = 9.99
    text = rp.to_markdown(report)
    assert "123.4 s" in text and "15.6x faster" in text and "$9.99" in text
    assert "95.6 s" not in text


def test_the_fixture_is_labelled_illustrative_everywhere():
    text = rp.to_markdown(ReportData.load(FIXTURE))
    assert "ILLUSTRATIVE FIXTURE" in text and "12.1x faster" in text and "8 episodes on time" in text


def test_report_json_roundtrips(tmp_path):
    run = make_run(tmp_path)
    report = rp.build_report(run)
    path = rp.write_json(report, run)
    assert ReportData.load(path).to_dict() == report.to_dict()
    assert rp.write_markdown(report, run).read_text(encoding="utf-8").startswith("# CaaP report")
    assert rp.load_or_build(run).to_dict() == report.to_dict()


# ------------------------------------------------------------------ the command


def test_report_command_writes_files_and_shows_the_comparison(tmp_path, monkeypatch):
    monkeypatch.setenv("CAAP_RUNS_DIR", str(tmp_path))
    run = make_run(tmp_path)
    result = CliRunner().invoke(app, ["report", "--compare", "--md", "--json-report"])
    assert result.exit_code == 0, result.output
    for needle in ("CaaP · Report", "Versions", "Summary", "SPEED", "COST PER EPISODE", "LLM CALLS AT RUN TIME",
                   "Break-even", "12.1x faster", "Open vs closed coders", "Weights",
                   "REPORT.md", "report.json"):
        assert needle in result.output, needle
    assert (run / "REPORT.md").exists() and (run / "report.json").exists()


def test_report_command_without_compare_points_to_it(tmp_path):
    run = make_run(tmp_path)
    result = CliRunner().invoke(app, ["report", str(run)])
    assert result.exit_code == 0, result.output
    assert "Versions" in result.output and "Summary" in result.output and "caap report --compare" in result.output
    assert "SPEED" not in result.output


def test_report_command_json_is_one_object_on_stdout(tmp_path):
    run = make_run(tmp_path)
    result = CliRunner().invoke(app, ["--json", "report", str(run)])
    assert result.exit_code == 0
    data = json.loads(result.stdout.strip().splitlines()[-1])
    assert data["policy"]["path"].endswith("policy_v5.py") and data["compare"]["speedup"] == pytest.approx(95.6 / 7.9)


def test_report_command_plain_ui_is_ascii(tmp_path):
    run = make_run(tmp_path)
    result = CliRunner().invoke(app, ["--ui", "plain", "report", str(run), "--compare"])
    assert result.exit_code == 0, result.output
    assert result.output.isascii() and "12.1x faster" in result.output


def test_report_command_errors(tmp_path, monkeypatch):
    monkeypatch.setenv("CAAP_RUNS_DIR", str(tmp_path / "none"))
    result = CliRunner().invoke(app, ["report"])
    assert result.exit_code == 2 and "No run to report on" in result.output
    result = CliRunner().invoke(app, ["report", str(tmp_path / "missing")])
    assert result.exit_code == 2
    result = CliRunner().invoke(app, ["report", "--submission"])
    assert result.exit_code == 2 and "--submission is not built" in result.output


# ------------------------------------------------------------------ a run like the orchestrator's


def make_final_file_run(root: Path, name: str = "20261202-103932-pick_place_bowl", *, files: bool = True,
                        message: str = "v2 passed: sim 10/10, 12.82 s") -> Path:
    """Four versions; v2 passes, the speed candidates v3 and v4 are rejected; the final policy is
    written as policy_final.py (the same text as v2), not as policy_v2.py."""
    run = root / name
    run.mkdir(parents=True)
    plan = [  # version, phase, successes, median, accepted?
        (1, "correctness", 7, 13.42, None),
        (2, "correctness", 10, 12.82, None),
        (3, "speed", 8, 11.26, False),
        (4, "speed", 9, 11.22, False),
    ]
    ev: list = [RunStarted(ts=T0, task="pick_place_bowl"), PhaseStarted(ts=T0 + 1, name="correctness", index=1, total=2)]
    t = T0 + 2
    for version, phase, ok, med, accepted in plan:
        if phase == "speed" and version == 3:
            ev.append(PhaseStarted(ts=t, name="speed", index=2, total=2))
        ev += [
            CodeProposed(ts=t + 1, version=version, changes=[f"change {version}. Second sentence of change {version}."]),
            StaticCheck(ts=t + 2, version=version, ok=True),
            SimStarted(ts=t + 3, version=version, seeds=10),
            SimSummary(ts=t + 5, version=version, success=ok, total=10, median_time_s=med),
        ]
        if accepted is not None:
            ev.append(SpeedCandidate(ts=t + 6, version=version, time_s=med, accepted=accepted))
        t += 30
    final_path = run / "policy_final.py"
    ev.append(
        RunFinished(
            ts=T0 + 142, ok=True, policy_path=str(final_path).replace("/", "\\"), message=message,
            totals={"sim_success": 10, "sim_total": 10, "real_success": 0, "real_total": 0,
                    "median_time_s": 12.82, "first_time_s": 12.82},
        )
    )
    with (run / "events.jsonl").open("w", encoding="utf-8", newline="\n") as fh:
        for event in ev:
            fh.write(json.dumps(event.to_dict()) + "\n")
    if files:
        for version, *_ in plan:
            (run / f"policy_v{version}.py").write_text(f"# policy v{version}\nPARAMS = {{}}\n", encoding="utf-8", newline="\n")
        (run / "policy_final.py").write_text("# policy v2\nPARAMS = {}\n", encoding="utf-8", newline="\n")
    for version, _, ok, med, _ in plan:
        for seed in range(10):
            append_jsonl(run / "episodes.jsonl", EpisodeRecord(
                mode="policy", backend="sim", success=seed < ok, wall_s=med, motion_s=med, version=f"v{version}", seed=seed))
    return run


def test_final_policy_file_named_policy_final_is_matched_to_its_version(tmp_path):
    report = rp.build_report(make_final_file_run(tmp_path))
    policy = report.policy
    assert policy.median_time_s == pytest.approx(12.82)  # v2, not the rejected v4 (11.22 s)
    assert (policy.sim_success, policy.sim_total) == (10, 10)
    assert policy.first_time_s == pytest.approx(12.82)
    assert policy.path.endswith("policy_final.py") and "\\" not in policy.path
    assert [v.accepted for v in report.synthesis.versions] == [True, True, False, False]


def test_final_version_falls_back_to_the_message_then_to_the_last_accepted_pass(tmp_path):
    no_files = rp.build_report(make_final_file_run(tmp_path, "20261202-100000-a", files=False))
    assert no_files.policy.median_time_s == pytest.approx(12.82)  # "v2 passed" in the message
    no_message = rp.build_report(make_final_file_run(tmp_path, "20261202-100001-b", files=False, message=""))
    assert no_message.policy.median_time_s == pytest.approx(12.82)  # v2 is the last one accepted and passing


def test_measured_real_episodes_of_the_final_policy_win_over_the_runs_trial_counts(tmp_path):
    run = make_final_file_run(tmp_path)
    for i in range(10):
        append_jsonl(run / "episodes.jsonl", EpisodeRecord(
            mode="policy", backend="real", success=i < 9, wall_s=12.9, motion_s=12.9, version="v2"))
    policy = rp.build_report(run).policy
    assert (policy.real_success, policy.real_total) == (9, 10)  # not the orchestrator's 0/0
    assert policy.median_time_s == pytest.approx(12.9)  # real episodes, no agent: the arm is preferred


# ------------------------------------------------------------------ nothing points at `caap bench`


def test_compare_missing_table_b_is_silent(tmp_path):
    (tmp_path / "r").mkdir()  # the test's own name contains "bench": keep it out of the printed path
    run = make_run(tmp_path / "r", bench=False)
    result = CliRunner().invoke(app, ["report", str(run), "--compare"])
    assert result.exit_code == 0, result.output
    assert "SPEED" in result.output and "Break-even" in result.output
    assert "bench" not in result.output.lower() and "Open vs closed" not in result.output
    assert not any("bench" in n.lower() for n in rp.build_report(run, search_siblings=False).notes)


def test_a_hand_made_bench_in_report_json_is_shown_and_survives_a_rebuild(tmp_path):
    run = make_run(tmp_path, bench=False)
    hand_made = ReportData.load(FIXTURE)
    hand_made.agent, hand_made.compare = None, None
    hand_made.save(run / "report.json")
    report = rp.build_report(run, search_siblings=False)
    assert report.bench is not None and [r.model_key for r in report.bench.rows] == [r.model_key for r in hand_made.bench.rows]
    assert any("report.json" in n for n in report.notes)
    result = CliRunner().invoke(app, ["report", str(run), "--compare"])
    assert "Open vs closed coders" in result.output


def test_the_compare_hint_depends_only_on_the_agent(tmp_path):
    (tmp_path / "a").mkdir()
    (tmp_path / "b").mkdir()  # separate roots: a sibling run must not lend its agent episodes
    with_agent = make_run(tmp_path / "a", bench=False)
    out = CliRunner().invoke(app, ["report", str(with_agent)]).output
    assert "caap report --compare" in out
    only_bench = make_run(tmp_path / "b", agent=False)
    out = CliRunner().invoke(app, ["report", str(only_bench)]).output
    assert "caap report --compare" not in out

