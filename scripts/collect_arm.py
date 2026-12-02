"""Every run on the physical arm, the good and the bad ones -> results/arm (records, policy texts, one table).

    python scripts/collect_arm.py [runs folder]

The counts come from the records. The last column of the table is what the person at the arm reported."""

from __future__ import annotations

import json
import shutil
import sys
from datetime import datetime
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
RUNS = Path(sys.argv[1]) if len(sys.argv) > 1 else ROOT / "runs"
OUT = ROOT / "results" / "arm"
NOTES = {
    "20261202-134159": "dry run on an empty table, on purpose",
    "20261202-140117": "the gripper stayed too high, the height was being set",
    "20261202-140414": "stopped by the operator while the height was being set",
    "20261202-140615": "stopped by the operator while the height was being set",
    "20261202-140820": "final height, missed",
    "20261202-140940": "final height, the paper ball is in the cup",
    "20261202-141417": "picked the ball up, then believed that it held nothing and let go",
    "20261202-142226": "nothing changed, one more success",
    "20261202-141831": "jaw limit lowered, firmer ball: two successes, then the third trial ended at the grasp",
}


def author(policy_path: str) -> tuple[str, str]:
    name = policy_path.replace("\\", "/")
    if "pick_place_bowl" in name:
        return "Nemotron 3.5 Super VL", name[name.index("2026") :]
    return "outside the loop", Path(name).name


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    notes = {**NOTES, **json.loads((OUT / "notes.json").read_text(encoding="utf-8"))} if (OUT / "notes.json").exists() else NOTES
    rows: list[dict[str, Any]] = []
    for run in sorted(RUNS.glob("*-real-*")):
        events = [json.loads(line) for line in (run / "events.jsonl").read_text(encoding="utf-8").splitlines() if line.strip()]
        start = next((e for e in events if e["type"] == "RunStarted"), None)
        end = next((e for e in events if e["type"] == "RunFinished"), None)
        if start is None or end is None:
            continue
        trials = [e for e in events if e["type"] == "RealTrial"]
        stopped = any(e["type"] == "Notice" and "E-STOP" in e["message"] for e in events)
        who, policy = author(end["policy_path"])
        target = OUT / run.name
        target.mkdir(exist_ok=True)
        for name in ("episodes.jsonl", "policy.py", "supervisor.jsonl"):
            if (run / name).exists():
                text = (run / name).read_text(encoding="utf-8")
                assert not any(bad in text for bad in ("Users\\", "C:\\", "D:\\")), f"a local path in {run.name}/{name}"
                (target / name).write_text(text, encoding="utf-8", newline="\n")
        rows.append(
            {
                "run": run.name, "time": datetime.fromtimestamp(start["ts"]).strftime("%H:%M"), "policy": policy, "author": who,
                "speed_scale": start["budgets"].get("speed_scale"), "trials": len(trials) + int(stopped), "success": sum(1 for t in trials if t["human"] == "y"),
                "seconds": [round(t["duration_s"], 1) for t in trials if t["duration_s"]], "stopped": stopped,
                "note": next((v for k, v in notes.items() if run.name.startswith(k)), ""),
            }  # fmt: skip
        )
    by: dict[str, dict[str, Any]] = {}
    for r in rows:
        one = by.setdefault(r["author"], {"success": 0, "trials": 0, "seconds_of_successes": []})
        one["success"] += r["success"]
        one["trials"] += r["trials"]
        if r["success"]:
            one["seconds_of_successes"] += r["seconds"] if r["trials"] == r["success"] else []
    (OUT / "summary.json").write_text(json.dumps({"by_author": by, "runs": rows}, indent=1, ensure_ascii=False) + "\n", encoding="utf-8", newline="\n")
    lines = [
        "# On the physical arm, 2 December 2026", "",
        "Every run of `caap real run` on the SO-101 that day, in order, the failed ones too. A paper ball and a cut-down coffee cup stood in for the cube and the bowl. "
        "The ball lay on one taught spot, so the camera was not used to find it. No model was called in any of these runs. "
        "Success is the verdict of the person at the arm, because the automatic bowl check had not been calibrated.", "",
        "| Time | Policy | Written by | Speed scale | Success | Seconds | What happened |",
        "|---|---|---|---|---|---|---|",
    ]  # fmt: skip
    for r in rows:
        seconds = ", ".join(f"{s:.1f}" for s in r["seconds"]) or "-"
        lines.append(f"| {r['time']} | [`{r['policy']}`]({r['run']}/policy.py) | {r['author']} | {r['speed_scale']} | {r['success']} of {r['trials']} | {seconds} | {r['note']} |")
    lines += ["", "| Policies | Success in all runs |", "|---|---|"] + [f"| written by {who} | {d['success']} of {d['trials']} |" if who != "outside the loop" else f"| the baseline, written outside the loop | {d['success']} of {d['trials']} |" for who, d in by.items()]
    lines += ["", "[`calibration`](calibration) holds the poses, the taught spot and the height of the hand these runs were made with, and the text of the baseline. They fit this arm and this table only, so they are not the defaults in `config/`. The comparison with a live agent is simulation only. No live agent has run on the arm."]
    (OUT / "README.md").write_text("\n".join(lines) + "\n", encoding="utf-8", newline="\n")
    print("\n".join(lines))


if __name__ == "__main__":
    main()
