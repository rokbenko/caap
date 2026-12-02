"""Owner: S3 (robot). robot, calib, real. Hardware code: agents never run these against the arm."""

from __future__ import annotations

from pathlib import Path
from typing import Annotated, Optional

import typer

from caap.commands.common import not_built

robot_app = typer.Typer(
    help="Drive and teach the real arm (always through the safety layer).",
    rich_markup_mode="rich",
    no_args_is_help=True,
)
calib_app = typer.Typer(
    help="Calibrate the camera and the look pose.", rich_markup_mode="rich", no_args_is_help=True
)
real_app = typer.Typer(
    help="Run a sim-validated policy on the arm.", rich_markup_mode="rich", no_args_is_help=True
)


@robot_app.command("status")
def robot_status(ctx: typer.Context) -> None:
    """Show joint angles, gripper opening and servo errors."""
    not_built(ctx, "robot status", "S3 robot")


@robot_app.command("home")
def robot_home(ctx: typer.Context) -> None:
    """Move to the taught HOME pose at the reduced speed scale."""
    not_built(ctx, "robot home", "S3 robot")


@robot_app.command("jog")
def robot_jog(
    ctx: typer.Context,
    joint: Annotated[str, typer.Option("--joint", help="Joint name, e.g. shoulder_pan.")],
    delta: Annotated[float, typer.Option("--delta", help="Degrees to move (one safe jog).")],
) -> None:
    """One safe jog of one joint, with the e-stop armed."""
    not_built(ctx, "robot jog", "S3 robot")


@robot_app.command("look")
def robot_look(ctx: typer.Context) -> None:
    """Move to the taught LOOK pose and save one camera frame."""
    not_built(ctx, "robot look", "S3 robot")


@robot_app.command("freedrive")
def robot_freedrive(
    ctx: typer.Context,
    name: Annotated[str, typer.Option("--name", help="home | look | bowl | check")],
) -> None:
    """Torque off: hand-guide the arm, press Enter, and store the pose in config/poses.yaml."""
    not_built(ctx, "robot freedrive", "S3 robot")


@calib_app.command("bg")
def calib_bg(ctx: typer.Context) -> None:
    """Store an empty-table frame at the LOOK pose for background subtraction."""
    not_built(ctx, "calib bg", "S3 robot")


@calib_app.command("cam")
def calib_cam(
    ctx: typer.Context,
    preview: Annotated[bool, typer.Option("--preview", help="Save an annotated preview.")] = False,
) -> None:
    """Fit pixel -> table xy at the LOOK pose by hand-guiding the jaws onto the cube at 5 spots."""
    not_built(ctx, "calib cam", "S3 robot")


@real_app.command("run")
def real_run(
    ctx: typer.Context,
    policy: Annotated[Path, typer.Argument(help="Policy file validated in sim.")],
    trials: Annotated[int, typer.Option("--trials")] = 1,
    speed_scale: Annotated[
        Optional[float], typer.Option("--speed-scale", help="1.0 = full speed.")
    ] = None,
) -> None:
    """Run a sim-validated policy on the arm. Refuses an unvalidated hash (exit 3)."""
    not_built(ctx, "real run", "S3 robot")


def register(app: typer.Typer) -> None:
    app.add_typer(robot_app, name="robot", rich_help_panel="Robot")
    app.add_typer(calib_app, name="calib", rich_help_panel="Robot")
    app.add_typer(real_app, name="real", rich_help_panel="Policy loop")
