"""Owner: M (main). `real run`: run a sim-validated policy on the arm.

Registered after robot_cmds, so this group replaces the robot module's stub of the same name."""

from __future__ import annotations

from pathlib import Path
from typing import Annotated, Optional

import typer

from caap.commands.common import get_opts

real_app = typer.Typer(
    help="Run a sim-validated policy on the arm.", rich_markup_mode="rich", no_args_is_help=True
)


@real_app.command("run")
def real_run(
    ctx: typer.Context,
    policy: Annotated[Path, typer.Argument(help="Policy file that passed the sim gate.")],
    trials: Annotated[int, typer.Option("--trials", min=1, help="Real trials to run.")] = 1,
    speed_scale: Annotated[
        Optional[float], typer.Option("--speed-scale", min=0.05, max=1.0, help="1.0 = full speed.")
    ] = None,
    yes: Annotated[
        bool, typer.Option("--yes", help="Skip the start prompt (never the reset key before a trial).")
    ] = False,
    judge: Annotated[
        bool,
        typer.Option(
            "--judge", help="Also ask the vision model for an advisory verdict after each trial (costs tokens)."
        ),
    ] = False,
) -> None:
    """Run a policy on the arm. Refuses a policy the simulator has not validated (exit 3) and an
    arm whose poses are not taught (exit 2). Esc or Space is the e-stop. No LLM is called unless
    you pass --judge: the final policy needs none."""
    from caap.run_session import execute_real_run

    raise typer.Exit(execute_real_run(get_opts(ctx), policy, trials, speed_scale, yes, judge=judge))


def register(app: typer.Typer) -> None:
    app.add_typer(real_app, name="real", rich_help_panel="Policy loop")