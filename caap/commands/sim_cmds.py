"""Owner: S2 (sim). sim run."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Annotated, Any, Optional

import typer

from caap.commands.common import get_opts
from caap.exitcodes import Exit

sim_app = typer.Typer(
    help="Run policies in the MuJoCo simulation.", rich_markup_mode="rich", no_args_is_help=True
)


def _render_summary(summary: Any, run_dir: Path, *, plain: bool, no_color: bool) -> None:
    """The ONE place this command draws a result. The UI session replaces this renderer."""
    from rich.console import Console
    from rich.table import Table

    console = Console(no_color=no_color, highlight=False)
    pct = 100.0 * summary.success / max(summary.total, 1)
    if plain:
        for o in summary.outcomes:
            note = "" if o.ok else (o.error or "")
            time_s = f"{o.time_s:.1f} s" if o.time_s is not None else "-"
            refusals = ",".join(o.refusals)
            console.print(
                f"seed {o.seed:>3}  {'ok  ' if o.ok else 'FAIL'}  {time_s:>8}  {refusals}  {note}",
                markup=False,
            )
    else:
        table = Table(title="caap sim run", show_lines=False)
        for name, just in (
            ("seed", "right"),
            ("result", "left"),
            ("time", "right"),
            ("refusals", "left"),
            ("note", "left"),
        ):
            table.add_column(name, justify=just)  # type: ignore[arg-type]
        for o in summary.outcomes:
            table.add_row(
                str(o.seed),
                "ok" if o.ok else "FAIL",
                f"{o.time_s:.1f} s" if o.time_s is not None else "-",
                ",".join(o.refusals),
                "" if o.ok else (o.error or "")[:70],
            )
        console.print(table)
    median = f"{summary.median_time_s:.1f} s" if summary.median_time_s is not None else "n/a"
    refusals = ", ".join(f"{k} x{v}" for k, v in sorted(summary.refusals.items())) or "none"
    console.print(
        f"success {summary.success}/{summary.total} ({pct:.0f}%)  median time {median}  refusals {refusals}",
        markup=False,
    )
    console.print(f"run dir {run_dir}", markup=False)


@sim_app.command("run")
def sim_run(
    ctx: typer.Context,
    policy: Annotated[Path, typer.Argument(help="Policy file to run.")],
    seeds: Annotated[int, typer.Option("--seeds", help="Randomised cube placements.")] = 10,
    seed_start: Annotated[
        int,
        typer.Option(
            "--seed-start",
            min=0,
            help="First placement seed. The loop trains on 0 to 9, so 100 and up are held-out placements.",
        ),
    ] = 0,
    render: Annotated[bool, typer.Option("--render", help="Save failure keyframes.")] = False,
    speed_scale: Annotated[
        Optional[float],
        typer.Option(
            "--speed-scale",
            min=0.05,
            max=1.0,
            help="Validate at the speed scale the real run will use (the arm default is 0.5).",
        ),
    ] = None,
    in_process: Annotated[
        bool,
        typer.Option(
            "--in-process",
            help="DEV ONLY: run the policy in this process, without the sandbox host.",
        ),
    ] = False,
) -> None:
    """Run a policy over randomised seeds. Prints success, median time and refusals; exits 0
    only when the success threshold is met."""
    from rich.console import Console

    opts = get_opts(ctx)
    err = Console(stderr=True, no_color=opts.no_color, highlight=False)
    if not policy.exists():
        err.print(f"policy file not found: {policy}", markup=False)
        raise typer.Exit(int(Exit.USAGE))
    if seeds < 1:
        err.print("--seeds must be at least 1", markup=False)
        raise typer.Exit(int(Exit.USAGE))
    src = policy.read_text(encoding="utf-8-sig")  # tolerate a BOM from PowerShell redirects

    from caap.events import EventBus, JsonlWriter, SimStarted, SimSummary
    from caap.gate import mark_validated
    from caap.paths import new_run_dir
    from caap.records import append_jsonl
    from caap.sandbox import check_ast
    from caap.sim_runner import SUCCESS_FRACTION, InProcessHost, SimSuiteRunner
    from caap.backend_sim import sim_poses
    from caap.skills import load_config

    problems = check_ast(src, mode="policy")
    if problems:
        err.print("static check failed:", markup=False)
        for line in problems:
            err.print(f"  {line}", markup=False)
        raise typer.Exit(int(Exit.FAILED))

    run_dir = new_run_dir("sim")
    (run_dir / "policy.py").write_text(src, encoding="utf-8", newline="\n")
    writer = JsonlWriter(run_dir / "events.jsonl")
    bus = EventBus([writer], threaded=False)
    if opts.json:
        bus.subscribe(lambda event: typer.echo(json.dumps(event.to_dict(), ensure_ascii=False)))
    config = load_config(opts.config_dir)
    poses = sim_poses(config)
    timeout_s = float((config.get("watchdogs") or {}).get("episode_timeout_s", 40))
    runner = SimSuiteRunner(
        config=config,
        poses=poses,
        bus=bus,
        run_dir=run_dir,
        render=render,
        speed_scale=speed_scale,
        host_factory=InProcessHost if in_process else None,
        timeout_s=timeout_s,
    )
    try:
        bus.publish(SimStarted(version=0, seeds=seeds))
        summary = runner.run_suite(src, seeds=range(seed_start, seed_start + seeds), version=0)
        passed = summary.total > 0 and summary.success >= SUCCESS_FRACTION * summary.total
        bus.publish(
            SimSummary(
                version=0,
                success=summary.success,
                total=summary.total,
                median_time_s=summary.median_time_s,
                refusals=dict(summary.refusals),
                failures=[f"seed {o.seed}: {o.error}" for o in summary.failures],
            )
        )
        for record in summary.records:
            append_jsonl(run_dir / "episodes.jsonl", record)
        if passed:  # the sim gate: `caap real run` only accepts policy text that passed here
            mark_validated(
                src,
                success=summary.success,
                total=summary.total,
                median_time_s=summary.median_time_s,
                source=f"caap sim run {policy.name}",
            )
    finally:
        bus.close()
        writer.close()
    if not opts.json:
        _render_summary(summary, run_dir, plain=opts.ui == "plain", no_color=opts.no_color)
    raise typer.Exit(int(Exit.OK if passed else Exit.FAILED))


def register(app: typer.Typer) -> None:
    app.add_typer(sim_app, name="sim", rich_help_panel="Simulation")
