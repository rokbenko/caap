"""`caap ui demo`: the design review screen.

Part 1 replays a scripted, clearly labelled ILLUSTRATIVE run through the real event bus and the
real renderer, so the owner sees exactly what `caap run` will look like (Live layout included).
Part 2 prints the report views and the doctor and error panels from `fixtures/sample_report.json`.
Nothing here touches hardware, the network or the orchestrator.
"""

from __future__ import annotations

import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

from rich.console import Console
from rich.text import Text

from caap.events import (
    CodeProposed,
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
from caap.paths import fixtures_dir
from caap.report_schema import ReportData
from caap.types import CheckResult
from caap.ui import components as c
from caap.ui import theme
from caap.ui.console import make_console, save_recording
from caap.ui.renderers import RichRenderer, make_renderer

MODEL = "Nemotron 3.5 Super VL"

DIFF_V2 = """--- policy_v1.py
+++ policy_v2.py
@@ -4,8 +4,9 @@
 PARAMS = {
-    "approach_z": 0.10,
-    "descend_s": 0.8,
+    "approach_z": 0.06,
+    "descend_s": 1.4,
     "grip_pct": 60,
 }

@@ -17,11 +18,14 @@ def run(s):
     x, y, yaw = det
     s.mark("approach")
-    s.move_to(x, y, PARAMS["approach_z"], yaw, 0.8)
+    p = s.plan([(x, y, PARAMS["approach_z"], yaw, PARAMS["descend_s"], 0)])
+    if not p.ok:
+        return "failed: " + str(p)
+    s.execute(p)
     s.mark("grasp")
     s.close_gripper(PARAMS["grip_pct"])
-    s.move_to(x, y, 0.15, yaw, 0.6)
-    s.go_home(1.0)
+    s.move_to(x, y, 0.15, yaw, 0.6)
"""

DIFF_V3 = """--- policy_v2.py
+++ policy_v3.py
@@ -12,6 +12,7 @@ def run(s):
     if det is None:
         return "failed: cube not found"
-    x, y, yaw = det
+    x, y, yaw = s.refine_cube(0.05) or det
+    x += PARAMS["x_off"]
     s.mark("approach")
     p = s.plan([(x, y, PARAMS["approach_z"], yaw, PARAMS["descend_s"], 0)])
"""

DIFF_V4 = """--- policy_v3.py
+++ policy_v4.py
@@ -4,7 +4,7 @@
 PARAMS = {
     "approach_z": 0.06,
-    "descend_s": 1.4,
+    "descend_s": 0.9,
     "grip_pct": 60,
     "x_off": 0.004,
 }
"""

DIFF_V5 = """--- policy_v4.py
+++ policy_v5.py
@@ -22,5 +22,5 @@ def run(s):
     s.mark("release")
-    s.open_gripper(100, 0.4)
+    s.open_gripper(100, 0.2)
     s.mark("home")
     s.go_home(0.8)
"""


def _wait(seconds: float, scale: float) -> None:
    if scale > 0:
        time.sleep(seconds * scale)


def play_run(
    publish: Callable[[Any], None],
    scale: float = 1.0,
    *,
    run_dir: str = "",
    pause_for_key: Callable[[], None] | None = None,
    after_prompt: Callable[[], None] | None = None,
    flush: Callable[[], None] | None = None,
) -> None:
    """Publish the scripted run. `scale` multiplies every delay (0 = as fast as possible)."""
    w = lambda s: _wait(s, scale)

    def llm(version: int, seconds: float, tokens_in: int, tokens_out: int, usd: float) -> None:
        publish(LLMCall(role="coder", model=MODEL, status="started"))
        w(seconds * 0.22)
        publish(
            LLMCall(
                role="coder",
                model=MODEL,
                status="finished",
                latency_s=seconds,
                tokens_in=tokens_in,
                tokens_out=tokens_out,
                usd=usd,
            )
        )

    def sim(version: int, ok_seeds: set[int], median: float, refusals: dict[str, int] | None = None) -> None:
        publish(StaticCheck(version=version, ok=True))
        w(0.5)
        publish(SimStarted(version=version, seeds=10))
        for seed in range(10):
            w(0.22)
            publish(SimSeedDone(version=version, seed=seed, ok=seed in ok_seeds, time_s=median + (seed % 3) * 0.3 - 0.3))
        publish(
            SimSummary(
                version=version,
                success=len(ok_seeds),
                total=10,
                median_time_s=median,
                refusals=refusals or {},
                failures=[f"seed {s}: cube not in the bowl" for s in range(10) if s not in ok_seeds][:3],
            )
        )

    publish(
        RunStarted(
            task="pick_place_bowl",
            task_text="Pick up the cube and put it in the bowl.",
            coder=f"{MODEL} via Nebius Token Factory",
            judge=f"{MODEL} (vision)",
            provider="nebius",
            budgets={"max_iters": 8, "real_trials": 5, "speed_iters": 6, "budget_usd": 10, "deadline": "14:00"},
            run_dir=run_dir,
        )
    )
    publish(Notice(level="info", message="ILLUSTRATIVE demo: scripted events with made-up numbers, no model is called"))
    w(0.6)

    # 1 - correctness in simulation
    publish(PhaseStarted(name="correctness", index=1, total=3))
    w(0.4)
    llm(1, 12.4, 2700, 400, 0.002)
    publish(
        CodeProposed(
            version=1,
            changes=["first draft from the seed skeleton"],
            lessons=["approach from above, close the gripper slowly"],
        )
    )
    sim(1, {0, 1, 3, 4, 6, 8}, 14.8, {"too_fast@3": 2})
    w(0.5)
    llm(2, 8.1, 2500, 400, 0.003)
    publish(
        CodeProposed(
            version=2,
            changes=["lowered the approach height to 6 cm", "plan() before moving, return the refusal"],
            diff=DIFF_V2,
        )
    )
    sim(2, set(range(10)) - {7}, 14.2)
    w(1.2)

    # 2 - real adaptation
    publish(PhaseStarted(name="real", index=2, total=3))
    w(0.4)
    llm(3, 9.3, 3100, 500, 0.004)
    publish(
        CodeProposed(
            version=3,
            changes=["corrected the x offset by 0.4 cm from the camera", "refine_cube() before the grasp"],
            diff=DIFF_V3,
        )
    )
    sim(3, set(range(10)), 13.9)
    w(0.6)
    for index, (human, dur, err, off) in enumerate(
        [("y", 9.7, 4.2, (0.4, -0.2)), ("y", 9.4, 3.8, (0.1, 0.0))], start=1
    ):
        publish(
            OperatorPrompt(
                keys=["r", "space"],
                message="Reset the scene, then press [r] to run   ·   [space] e-stop",
            )
        )
        if flush:
            flush()
        if pause_for_key:
            pause_for_key()
        w(1.6)  # the operator resets the cube and presses r
        if after_prompt:
            after_prompt()
        w(1.0)  # the arm moves
        publish(
            RealTrial(
                version=3,
                index=index,
                budget=5,
                success=True,
                human=human,
                vision_ok=True,
                duration_s=dur,
                track_err_deg=err,
                xy_offset_cm=off,
                recoveries=0,
            )
        )
        w(0.5)
    w(0.6)

    # 3 - speed
    publish(PhaseStarted(name="speed", index=3, total=3))
    w(0.4)
    for version, seconds, tokens, usd, diff, change, median in (
        (4, 7.5, (2300, 300), 0.004, DIFF_V4, "shorter descent duration", 9.6),
        (5, 6.8, (2400, 280), 0.005, DIFF_V5, "opened the gripper during the final descent", 7.9),
    ):
        llm(version, seconds, tokens[0], tokens[1], usd)
        publish(CodeProposed(version=version, changes=[change], diff=diff))
        sim(version, set(range(10)), median)
        publish(SpeedCandidate(version=version, time_s=median, accepted=True))
        w(0.7)

    publish(
        RunFinished(
            ok=True,
            policy_path="runs/20261202-141502/policy_v5.py",
            totals={
                "tokens_in": 41200,
                "tokens_out": 6300,
                "usd": 0.018,
                "elapsed_s": 702,
                "first_time_s": 14.2,
                "median_time_s": 7.9,
            },
            message="",
        )
    )


def sample_checks() -> list[CheckResult]:
    return [
        CheckResult("System", "Python", "pass", "3.12.12"),
        CheckResult("System", "Packages", "pass", "mujoco 3.17.0, numpy 2.2.6, rich 15.0.0"),
        CheckResult("System", "UV_LINK_MODE", "warn", "not set", "set UV_LINK_MODE=copy before reinstalling"),
        CheckResult("Robot and camera", "Serial port", "fail", "COM4 not found", "plug in the hub, or set CAAP_ROBOT_PORT"),
        CheckResult("Robot and camera", "Camera", "pass", "1280x720 MJPG, 31 ms newest frame"),
        CheckResult("Models and keys", "NEBIUS_API_KEY", "pass", "set"),
        CheckResult("Models and keys", "Coder endpoint", "pass", "Nemotron 3.5 Super VL answered in 1.4 s"),
        CheckResult("Simulation", "MuJoCo scene", "pass", "so101 + bowl + cube load in 0.4 s"),
    ]


def gallery(show: Callable[[Any], None], report: ReportData) -> None:
    """The report views and panels that are not part of a run, each under a small caption."""
    gl = theme.g()

    def caption(name: str, where: str) -> None:
        show(Text.assemble(" ", (gl.diamond, theme.ACCENT), " ", (name, "bold"), (f"   {where}", theme.S_MUTED)))
        show(Text(""))

    caption("kpi_cards", "caap report --compare")
    show(c.kpi_cards(report))
    caption("compare_table", "table A: live agent vs frozen policy")
    show(c.compare_table(report))
    caption("bench_table", "table B: open vs closed coders")
    show(c.bench_table(report))
    caption("versions_table", "caap report")
    show(c.versions_table(report))
    caption("doctor_panels", "caap doctor")
    show(c.doctor_panels(sample_checks()))
    caption("error_panel", "any command that fails")
    show(
        c.error_panel(
            "Could not reach the coder model",
            "HTTP 401 from api.tokenfactory.nebius.com",
            "NEBIUS_API_KEY is missing or wrong. Check .env, then ping again.",
            "caap ping --role coder",
        )
    )
    caption("result_panel", "a run that did not make it")
    show(
        c.result_panel(
            False,
            [
                ("Stopped", Text("after 8 iterations: sim stayed at 6/10")),
                ("Cost", Text("38.0k tok in / 5.1k out · $0.016 · 9 min 04 s")),
            ],
            ["caap report", "caap run --task pick_place_bowl --coder kimi_k31_pro_nebius"],
        )
    )


def run_demo(
    opts: Any,
    *,
    plain: bool = False,
    svg: Path | None = None,
    fast: bool = False,
    part: str = "all",
    speed: float = 1.0,
) -> int:
    """Entry point of `caap ui demo`. Returns the exit code."""
    if plain:
        opts.ui = "plain"
    console = make_console(opts)
    scale = 0.0 if fast else max(0.0, speed)
    report = ReportData.load(fixtures_dir() / "sample_report.json")
    renderer = make_renderer(opts, console)
    rich = isinstance(renderer, RichRenderer)
    transcript: Console = renderer.recorder if rich else console  # type: ignore[attr-defined]

    def show(renderable: Any) -> None:
        if rich:
            renderer.emit(renderable)  # type: ignore[attr-defined]
        else:
            console.print(renderable)

    try:
        if part in ("all", "run"):
            bus = EventBus([renderer])
            pause = getattr(renderer, "pause", None)
            resume = getattr(renderer, "resume", None)
            try:
                play_run(
                    bus.publish,
                    scale,
                    pause_for_key=pause,
                    after_prompt=resume,
                    flush=bus.flush,
                )
            finally:
                bus.close()
        if part in ("all", "gallery"):
            if part == "all":
                show(Text(""))
            gallery(show, report)
    finally:
        renderer.close()  # type: ignore[attr-defined]
    if svg:
        save_recording(transcript, svg=svg, title="caap ui demo")
        console.print(Text(f" saved {svg}", style=theme.S_MUTED))
    return 0
