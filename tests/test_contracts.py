from pathlib import Path

from caap.events import (
    EventBus,
    JsonlWriter,
    Notice,
    RunStarted,
    SimSummary,
    event_from_dict,
    read_events,
)
from caap.records import EpisodeRecord, append_jsonl, read_jsonl
from caap.report_schema import ReportData
from caap.skills import SKILL_NAMES, Skills, skills_docs
from caap.types import JOINTS, PlanResult

FIXTURE = Path(__file__).resolve().parent.parent / "fixtures" / "sample_report.json"


def test_event_roundtrip():
    ev = SimSummary(version=2, success=9, total=10, median_time_s=14.2, refusals={"too_fast@3": 2})
    back = event_from_dict(ev.to_dict())
    assert back == ev


def test_event_bus_keeps_order_and_flushes():
    seen: list[str] = []
    bus = EventBus([lambda e: seen.append(e.message)])
    for i in range(50):
        bus.publish(Notice(level="info", message=str(i)))
    bus.close()
    assert seen == [str(i) for i in range(50)]


def test_broken_subscriber_does_not_kill_the_bus():
    seen: list[str] = []

    def broken(_event):
        raise RuntimeError("boom")

    bus = EventBus([broken, lambda e: seen.append(e.message)])
    bus.publish(Notice(level="warn", message="still delivered"))
    bus.close()
    assert seen == ["still delivered"]


def test_jsonl_writer_and_reader(tmp_path):
    path = tmp_path / "events.jsonl"
    writer = JsonlWriter(path)
    bus = EventBus([writer])
    bus.publish(RunStarted(task="pick_place_bowl", coder="Nemotron"))
    bus.publish(Notice(level="info", message="hello"))
    bus.close()
    writer.close()
    events = list(read_events(path))
    assert [e.kind for e in events] == ["RunStarted", "Notice"]


def test_episode_record_roundtrip(tmp_path):
    rec = EpisodeRecord(mode="agent", backend="sim", success=True, wall_s=95.6, llm_s=87.2, llm_calls=11)
    path = tmp_path / "episodes.jsonl"
    append_jsonl(path, rec)
    (row,) = list(read_jsonl(path))
    assert EpisodeRecord.from_dict(row) == rec


def test_report_fixture_roundtrip(tmp_path):
    report = ReportData.load(FIXTURE)
    assert report.illustrative, "fixtures must be flagged illustrative"
    assert report.policy.llm_calls == 0
    assert report.agent is not None and report.agent.episodes == 5
    assert report.bench is not None and len(report.bench.rows) == 2
    out = tmp_path / "report.json"
    report.save(out)
    assert ReportData.load(out).to_dict() == report.to_dict()


def test_skills_api_is_complete_and_documented():
    docs = skills_docs()
    for name in SKILL_NAMES:
        assert hasattr(Skills, name), name
        assert f"s.{name}(" in docs, name
    assert len(JOINTS) == 6


def test_plan_result_text():
    assert "ok" in str(PlanResult(ok=True, id=1, duration_s=3.2))
    refused = PlanResult(ok=False, reason="too_fast", step=3, joint="shoulder_lift")
    assert "too_fast" in str(refused) and "step 3" in str(refused)
