"""Owner: S5 (web). ui demo: renders every UI component from fixtures for design review."""

from __future__ import annotations

from pathlib import Path
from typing import Annotated, Optional

import typer

from caap.commands.common import get_opts

ui_app = typer.Typer(
    help="Design tools for the terminal UI.", rich_markup_mode="rich", no_args_is_help=True
)


@ui_app.command("demo")
def ui_demo(
    ctx: typer.Context,
    plain: Annotated[
        bool, typer.Option("--plain", help="Plain renderer: one ASCII line per event, no colour.")
    ] = False,
    svg: Annotated[
        Optional[Path],
        typer.Option("--svg", help="Save the terminal recording as an SVG (terminal.svg)."),
    ] = None,
    fast: Annotated[bool, typer.Option("--fast", help="Skip the delays of the scripted run.")] = False,
    part: Annotated[
        str, typer.Option("--part", help="What to show: all, run (the live replay) or gallery.")
    ] = "all",
    speed: Annotated[
        float, typer.Option("--speed", help="Delay multiplier for the scripted run (1.0 = real pace).")
    ] = 1.0,
) -> None:
    """Replay a scripted run through the live renderer, then show every report view."""
    from caap.exitcodes import Exit
    from caap.ui.demo import run_demo

    if part not in ("all", "run", "gallery"):
        raise typer.BadParameter("use all, run or gallery", param_hint="--part")
    code = run_demo(get_opts(ctx), plain=plain, svg=svg, fast=fast, part=part, speed=speed)
    raise typer.Exit(int(Exit.OK if code == 0 else code))


def register(app: typer.Typer) -> None:
    app.add_typer(ui_app, name="ui", rich_help_panel="Results")
