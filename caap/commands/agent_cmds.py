"""Owner: S1 (llm). baseline agent (the live-LLM baseline) and bench (open vs closed coders)."""

from __future__ import annotations

from typing import Annotated, Optional

import typer

from caap.commands.common import not_built

baseline_app = typer.Typer(
    help="Measure the previous approach: the same model steering the arm live.",
    rich_markup_mode="rich",
    no_args_is_help=True,
)


@baseline_app.command("agent")
def baseline_agent(
    ctx: typer.Context,
    episodes: Annotated[int, typer.Option("--episodes")] = 10,
    backend: Annotated[str, typer.Option("--backend", help="sim | real")] = "sim",
    max_turns: Annotated[int, typer.Option("--max-turns")] = 10,
    wall_cap: Annotated[float, typer.Option("--wall-cap", help="Seconds per episode.")] = 150.0,
    model: Annotated[Optional[str], typer.Option("--model", help="Registry key.")] = None,
) -> None:
    """Live LLM agent: image and last result each turn, the model writes a few skill calls."""
    not_built(ctx, "baseline agent", "S1 llm")


def register(app: typer.Typer) -> None:
    app.add_typer(baseline_app, name="baseline", rich_help_panel="Policy loop")

    @app.command(rich_help_panel="Policy loop")
    def bench(
        ctx: typer.Context,
        models: Annotated[
            Optional[str], typer.Option("--models", help="Comma list of registry keys.")
        ] = None,
        runs: Annotated[int, typer.Option("--runs", help="Runs per model.")] = 3,
        budget_usd: Annotated[float, typer.Option("--budget-usd")] = 8.0,
        workers: Annotated[int, typer.Option("--workers")] = 2,
    ) -> None:
        """Same synthesis loop for several coders, sim only. Never touches the arm."""
        not_built(ctx, "bench", "S1 llm")
