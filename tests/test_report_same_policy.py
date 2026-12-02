"""`caap report <loop run>` also reads the arm trials and the takeovers of the SAME policy, and no others."""

import json

from caap import report as rp
from caap.events import RunFinished
from caap.records import EpisodeRecord, LLMRecord, append_jsonl
from test_report import make_run

FINAL = 'PARAMS = {}\n\n\ndef run(s):\n    return "done"\n'
SUPERVISOR = {"ok": True, "trigger": "failed", "reason": "failed: x", "diagnosis": "y", "turns": 3, "llm_calls": 3,
              "wall_s": 40.0, "usd": 0.02, "model_key": "nemotron_super_vl_nebius", "stopped_by": "task done"}  # fmt: skip


def loop_run(root):
    run = make_run(root, agent=False, bench=False, policy_episodes=False)
    (run / "policy_v1.py").write_text("old\n", encoding="utf-8")
    (run / "policy_v5.py").write_text(FINAL, encoding="utf-8")
    (run / "policy_final.py").write_text(FINAL, encoding="utf-8")
    return run


def other_run(root, name, rows, *, text=FINAL, newline="\n", store=True, events=()):
    run = root / name
    run.mkdir()
    if store:
        (run / "policy.py").write_bytes(text.replace("\n", newline).encode("utf-8"))
    for row in rows:
        append_jsonl(run / "episodes.jsonl", row)
    with (run / "events.jsonl").open("w", encoding="utf-8") as fh:
        for event in events:
            fh.write(json.dumps(event.to_dict()) + "\n")
    return run


def episode(backend, success, **kw):
    return EpisodeRecord(mode="policy", backend=backend, success=success, wall_s=kw.pop("wall_s", 12.0), version="v0", **kw)


def test_confirmation_trials_on_the_arm_count_for_the_final_policy(tmp_path):
    run = loop_run(tmp_path)
    before = rp.build_report(run)
    assert (before.policy.real_success, before.policy.real_total) == (2, 2), "the two trials of the loop itself"
    other_run(tmp_path, "20261202-150000-real-pick", [episode("real", i != 3) for i in range(10)], newline="\r\n")
    other_run(tmp_path, "20261202-150500-real-pick", [episode("real", False)])
    other_run(tmp_path, "20261202-151000-real-pick", [episode("real", True)] * 5, text=FINAL + "# another policy\n")
    report = rp.build_report(run)
    assert (report.policy.real_success, report.policy.real_total) == (9, 11), "every trial of this policy, the failed ones too"
    assert report.supervisor is None
    assert sum("real trials of the final policy" in n for n in report.notes) == 2
    assert rp.build_report(run, search_siblings=False).policy.real_total == 2


def test_a_folder_without_the_text_is_matched_through_the_file_it_names(tmp_path):
    run = loop_run(tmp_path)
    done = RunFinished(ok=True, policy_path=str(run / "policy_final.py"))
    other_run(tmp_path, "20261202-150000-real-pick", [episode("real", True)] * 3, store=False, events=[done])
    assert rp.build_report(run).policy.real_total == 3


def test_takeovers_come_from_one_run_and_the_arm_comes_first(tmp_path):
    run = loop_run(tmp_path)
    other_run(tmp_path, "20261202-150000-sim", [episode("sim", i > 1, supervisor=SUPERVISOR if i < 2 else None) for i in range(20)])
    report = rp.build_report(run)
    sup = report.supervisor
    assert (sup.backend, sup.policy_success, sup.episodes, sup.takeovers, sup.rescued) == ("sim", 18, 20, 2, 2)
    assert any("supervisor takeovers read from" in n for n in report.notes)
    assert (report.policy.sim_success, report.policy.sim_total) == (10, 10), "the gate result of the loop stays"

    other_run(tmp_path, "20261202-151000-real-pick", [episode("real", i > 0, supervisor=SUPERVISOR if i < 1 else None) for i in range(10)])
    other_run(tmp_path, "20261202-152000-sim", [episode("sim", False, supervisor=SUPERVISOR)])
    sup = rp.build_report(run).supervisor
    assert (sup.backend, sup.policy_success, sup.episodes, sup.takeovers) == ("real", 9, 10, 1)


def test_supervisor_calls_are_not_synthesis_and_the_model_table_names_the_role(tmp_path):
    run = loop_run(tmp_path)
    plain = rp.build_report(run)
    append_jsonl(run / "llm.jsonl", LLMRecord(ts=1.0, run_id="r", role="supervisor", model_key="nemotron_super_vl_nebius",
                                              model_id="nvidia/Nemotron-3.5-Super-VL", purpose="supervisor", tokens_in=9000, tokens_out=900, usd=0.5, latency_s=8.0))  # fmt: skip
    other_run(tmp_path, "20261202-150000-sim", [episode("sim", False, supervisor=SUPERVISOR)])
    report = rp.build_report(run)
    assert report.synthesis.usd == plain.synthesis.usd and report.synthesis.llm_calls == plain.synthesis.llm_calls
    assert "supervisor" in {m.key: m.role for m in report.models}["nemotron_super_vl_nebius"]


def test_another_loop_run_with_the_same_text_is_left_alone(tmp_path):
    run = loop_run(tmp_path)
    twin = make_run(tmp_path, "20261202-160000", agent=False, bench=False)
    (twin / "policy_v1.py").write_text(FINAL, encoding="utf-8")
    (twin / "policy_final.py").write_text(FINAL, encoding="utf-8")
    assert rp.build_report(run).policy.real_total == 2
