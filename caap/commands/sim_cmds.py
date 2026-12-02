"""Owner: S2 (sim). sim run."""

from __future__ import annotations

from pathlib import Path
from typing import Annotated

import typer

from caap.commands.common import not_built

sim_app = typer.Typer(
    help="Run policies in the MuJoCo simulation.", rich_markup_mode="rich", no_args_is_help=True
)


@sim_app.command("run")
def sim_run(
    ctx: typer.Context,
    policy: Annotated[Path, typer.Argument(help="Policy file to run.")],
    seeds: Annotated[int, typer.Option("--seeds", help="Randomised cube placements.")] = 10,
    render: Annotated[bool, typer.Option("--render", help="Save failure keyframes.")] = False,
) -> None:
    """Run a policy over randomised seeds. Prints success, median time and refusals; exits 0
    only when the success threshold is met."""
    not_built(ctx, "sim run", "S2 sim")


def register(app: typer.Typer) -> None:
    app.add_typer(sim_app, name="sim", rich_help_panel="Simulation")
