"""Write site/data.js: every number the page and the slides show, read from measured reports. Nothing is typed by hand.

    python site/build.py                         # the simulation results in results/simulation
    python site/build.py runs/<the loop run>     # the same plus the run with the trials on the real arm

The pages are plain HTML and read `window.CAAP`. Publish with:  git subtree push --prefix site origin gh-pages"""

from __future__ import annotations

import json
import re
import sys
from datetime import datetime
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
RESULTS = ROOT / "results" / "simulation"
RUNS = {
    "nemotron": "nemotron-default-reasoning/20261202-115149-pick_place_bowl",
    "nemotron_off": "nemotron-reasoning-off/20261202-120222-pick_place_bowl",
    "claude": "claude-sonnet-5.5/20261202-114250-pick_place_bowl",
}
FACTS = {  # the only numbers that are not ours, each with its source
    "ifr": {
        "value": "603,307",
        "text": "industrial robots installed worldwide in 2025",
        "source": "IFR, World Robotics 2026",
        "url": "https://ifr.org/img/worldrobotics/Executive_Summary_WR_2026_-_Industrial_Robots.pdf",
    },
    "shah": {
        "value": "4 to 5 times",
        "text": "the price of the robot is what integration generally costs (Julie Shah, MIT, second-hand, no study named)",
        "source": "MIT Sloan, 2021",
        "url": "https://mitsloan.mit.edu/ideas-made-to-matter/how-smaller-firms-can-harness-potential-collaborative-robots",
    },
    "amp1": {
        "value": "211 of 280 s",
        "text": "per successful real-world trial were spent waiting for the model to reason (Apple AMP1)",
        "source": "arXiv 2611.09892, Table 1",
        "url": "https://arxiv.org/abs/2611.09892",
    },
}


def slim(report: dict[str, Any]) -> dict[str, Any]:
    """What the pages need. The per-episode rows stay in the repository."""
    out = {k: report.get(k) for k in ("generated_at", "task", "synthesis", "policy", "agent", "compare", "models", "supervisor")}
    path = str((out.get("policy") or {}).get("path") or "")
    if "runs/" in path:  # never the folder on somebody's machine
        out["policy"] = {**out["policy"], "path": path[path.index("runs/") :]}
    for part in ("agent", "supervisor"):
        if isinstance(out.get(part), dict):
            out[part] = {k: v for k, v in out[part].items() if k != "rows" or part == "supervisor"}
    return out


def heldout() -> list[dict[str, Any]]:
    """The table "Held-out placements" of results/simulation/README.md."""
    rows = []
    for line in (RESULTS / "README.md").read_text(encoding="utf-8").splitlines():
        cells = [c.strip() for c in line.strip().strip("|").split("|")]
        if len(cells) == 4 and re.fullmatch(r"\d+ of 10", cells[1]) and re.fullmatch(r"\d+ of 50", cells[2]):
            rows.append({"policy": cells[0].replace("`", ""), "trained": cells[1], "heldout": cells[2], "median": cells[3]})
    assert rows, "the held-out table was not found"
    return rows


def supervisor() -> dict[str, Any] | None:
    path = RESULTS / "supervisor" / "summary.json"
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else None


def main() -> None:
    data: dict[str, Any] = {
        "built": datetime.now().astimezone().isoformat(timespec="minutes"),
        "repo": "https://github.com/rokbenko/caap",
        "facts": FACTS,
        "runs": {key: slim(json.loads((RESULTS / path / "report.json").read_text(encoding="utf-8"))) for key, path in RUNS.items()},
        "heldout": heldout(),
        "supervisor": supervisor(),
        "real": None,
    }
    if len(sys.argv) > 1:
        from caap.report import build_report

        report = build_report(sys.argv[1]).to_dict()
        assert report["policy"]["real_total"], "this run and its siblings hold no trial on the real arm"
        data["real"] = slim(report)
    text = "window.CAAP = " + json.dumps(data, indent=1, ensure_ascii=False) + ";\n"
    for bad in ("Users\\", "Users/", ":\\\\", "C:/", "D:/", "rok."):
        assert bad not in text, f"a local path got into the data: {bad}"
    (ROOT / "site" / "data.js").write_text(text, encoding="utf-8", newline="\n")
    print("site/data.js", len(text) // 1024, "KB", "| supervisor:", bool(data["supervisor"]), "| real arm:", bool(data["real"]))


if __name__ == "__main__":
    main()
