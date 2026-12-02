"""Owner: M (main). run: the full loop (correctness in sim, real adaptation, speed)."""

from __future__ import annotations

from typing import Annotated, Optional

import typer

from caap.commands.common import not_built


def register(app: typer.Typer) -> None:
    @app.command(rich_help_panel="Policy loop")
    def run(
        ctx: typer.Context,
        task: Annotated[str, typer.Option("--task", help="Task name (config/task_*.yaml).")],
        phases: Annotated[
            str, typer.Option("--phases", help="Comma list: correctness,real,speed")
        ] = "correctness,real,speed",
        sim_only: Annotated[bool, typer.Option("--sim-only", help="Never connect to the arm.")] = False,
        params_only: Annotated[
            bool, typer.Option("--params-only", help="The LLM edits PARAMS only (JSON).")
        ] = False,
        coder: Annotated[Optional[str], typer.Option("--coder", help="Registry key.")] = None,
        judge: Annotated[Optional[str], typer.Option("--judge", help="Registry key.")] = None,
        max_iters: Annotated[int, typer.Option("--max-iters")] = 8,
        real_trials: Annotated[int, typer.Option("--real-trials")] = 5,
        speed_iters: Annotated[int, typer.Option("--speed-iters")] = 2,
        seeds: Annotated[int, typer.Option("--seeds")] = 10,
        deadline: Annotated[
            Optional[str], typer.Option("--deadline", help="Hard stop, HH:MM local time.")
        ] = None,
        budget_usd: Annotated[float, typer.Option("--budget-usd")] = 10.0,
        speed_scale: Annotated[float, typer.Option("--speed-scale")] = 0.5,
        yes: Annotated[
            bool, typer.Option("--yes", help="Skip the start prompt (never the reset key).")
        ] = False,
    ) -> None:
        """Write, test and revise a policy until it passes sim and real trials, then speed it up."""
        not_built(ctx, "run", "M main")
