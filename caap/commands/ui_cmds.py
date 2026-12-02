"""Owner: S5 (web). ui demo: renders every UI component from fixtures for design review."""

from __future__ import annotations

import typer

from caap.commands.common import not_built

ui_app = typer.Typer(
    help="Design tools for the terminal UI.", rich_markup_mode="rich", no_args_is_help=True
)


@ui_app.command("demo")
def ui_demo(ctx: typer.Context) -> None:
    """Render every component (header, phases, iteration tree, tables, KPI cards) from fixtures."""
    not_built(ctx, "ui demo", "S5 web")


def register(app: typer.Typer) -> None:
    app.add_typer(ui_app, name="ui", rich_help_panel="Results")
