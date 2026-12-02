"""Owner: M (main). run: the full loop (correctness in sim, real adaptation, speed)."""

from __future__ import annotations

from typing import Annotated, Optional

import typer

from caap.commands.common import get_opts


def register(app: typer.Typer) -> None:
    @app.command(rich_help_panel="Policy loop")
    def run(
        ctx: typer.Context,
        task: Annotated[str, typer.Option("--task", help="Task name (config/task_*.yaml).")] = "pick_place_bowl",
        phases: Annotated[
            str, typer.Option("--phases", help="Comma list: correctness,real,speed")
        ] = "correctness,real,speed",
        sim_only: Annotated[bool, typer.Option("--sim-only", help="Never connect to the arm.")] = False,
        params_only: Annotated[
            bool, typer.Option("--params-only", help="The LLM edits only the PARAMS of the seed policy.")
        ] = False,
        coder: Annotated[Optional[str], typer.Option("--coder", help="Registry key; no silent fallback.")] = None,
        judge: Annotated[Optional[str], typer.Option("--judge", help="Registry key.")] = None,
        max_iters: Annotated[Optional[int], typer.Option("--max-iters", min=1)] = None,
        real_trials: Annotated[Optional[int], typer.Option("--real-trials", min=1)] = None,
        speed_iters: Annotated[Optional[int], typer.Option("--speed-iters", min=0)] = None,
        seeds: Annotated[Optional[int], typer.Option("--seeds", min=1)] = None,
        deadline: Annotated[
            Optional[str], typer.Option("--deadline", help="Hard stop, HH:MM local time.")
        ] = None,
        budget_usd: Annotated[Optional[float], typer.Option("--budget-usd", min=0.0)] = None,
        speed_scale: Annotated[
            Optional[float], typer.Option("--speed-scale", min=0.05, max=1.0, help="1.0 = full speed.")
        ] = None,
        yes: Annotated[
            bool, typer.Option("--yes", help="Skip the start prompt (never the reset key).")
        ] = False,
    ) -> None:
        """Write, test and revise a policy until it passes sim and real trials, then speed it up.
        Defaults come from the task file (config/task_*.yaml)."""
        from caap.run_session import RunArgs, execute_run

        args = RunArgs(
            task=task,
            phases=phases,
            sim_only=sim_only,
            params_only=params_only,
            coder=coder,
            judge=judge,
            max_iters=max_iters,
            real_trials=real_trials,
            speed_iters=speed_iters,
            seeds=seeds,
            deadline=deadline,
            budget_usd=budget_usd,
            speed_scale=speed_scale,
            yes=yes,
        )
        raise typer.Exit(execute_run(get_opts(ctx), args))