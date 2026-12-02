"""Shared pieces for command modules. Keep this tiny."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import NoReturn

import typer

from caap.exitcodes import Exit


@dataclass
class GlobalOptions:
    verbose: bool = False
    json: bool = False
    no_color: bool = False
    ui: str = "rich"
    config_dir: Path | None = None


def get_opts(ctx: typer.Context) -> GlobalOptions:
    return ctx.obj if isinstance(ctx.obj, GlobalOptions) else GlobalOptions()


def not_built(ctx: typer.Context, command: str, owner: str) -> NoReturn:
    """Body of every stub: a short notice and exit code 2. Each session replaces its own stubs."""
    from rich.console import Console

    Console(stderr=True).print(
        f"[yellow]✖[/] [bold]caap {command}[/] is not built yet [dim]({owner})[/]"
    )
    raise typer.Exit(int(Exit.USAGE))
