"""Owner: M (main). `real run`: run a sim-validated policy on the arm.

Registered after robot_cmds, so this group replaces the robot module's stub of the same name."""

from __future__ import annotations

from pathlib import Path
from typing import Annotated, Optional

import typer

from caap.commands.common import get_opts
from caap.supervisor_types import MAX_S, MAX_TURNS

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
    supervisor: Annotated[
        str,
        typer.Option(
            "--supervisor",
            help="Who may continue an episode the policy cannot finish: auto (the supervisor model in "
            "config/models.yaml), a model key, package.module:factory, or none. It asks first, every time, "
            "whatever --yes says: only your key s starts it. none guarantees that no supervisor calls a model "
            "(without --judge: zero model calls).",
        ),
    ] = "auto",
    supervisor_turns: Annotated[
        int, typer.Option("--supervisor-turns", min=1, help="Turns one takeover may use.")
    ] = MAX_TURNS,
    supervisor_seconds: Annotated[
        float, typer.Option("--supervisor-seconds", min=10.0, help="Seconds one takeover may last, thinking included.")
    ] = MAX_S,
) -> None:
    """Run a policy on the arm. Refuses a policy the simulator has not validated (exit 3) and an
    arm whose poses are not taught (exit 2). Esc or Space is the e-stop. The policy itself never calls
    an LLM. When it cannot finish, you are asked whether a supervisor may continue from where the arm is."""
    from caap.run_session import execute_real_run

    raise typer.Exit(
        execute_real_run(
            get_opts(ctx), policy, trials, speed_scale, yes, judge=judge,
            supervisor=supervisor, supervisor_turns=supervisor_turns, supervisor_s=supervisor_seconds,
        )  # fmt: skip
    )


def register(app: typer.Typer) -> None:
    app.add_typer(real_app, name="real", rich_help_panel="Policy loop")