"""Owner: S5 (web). report and site build."""

from __future__ import annotations

from pathlib import Path
from typing import Annotated, Optional

import typer

from caap.commands.common import not_built

site_app = typer.Typer(
    help="Build the static product site and slides.", rich_markup_mode="rich", no_args_is_help=True
)


@site_app.command("build")
def site_build(
    ctx: typer.Context,
    run_dir: Annotated[Optional[Path], typer.Argument(help="Run directory (default: latest).")] = None,
    fixture: Annotated[
        bool, typer.Option("--fixture", help="Use fixtures/sample_report.json (layout work).")
    ] = False,
    out: Annotated[Path, typer.Option("--out", help="Output directory.")] = Path("site"),
) -> None:
    """Generate site/ (landing, run viewer, results, slides) from report.json."""
    not_built(ctx, "site build", "S5 web")


def register(app: typer.Typer) -> None:
    app.add_typer(site_app, name="site", rich_help_panel="Results")

    @app.command(rich_help_panel="Results")
    def report(
        ctx: typer.Context,
        run_dir: Annotated[
            Optional[Path], typer.Argument(help="Run directory (default: latest).")
        ] = None,
        compare: Annotated[
            bool, typer.Option("--compare", help="Live agent vs frozen policy, and open vs closed.")
        ] = False,
        md: Annotated[bool, typer.Option("--md", help="Write REPORT.md.")] = False,
        json_report: Annotated[bool, typer.Option("--json-report", help="Write report.json.")] = False,
        submission: Annotated[
            bool, typer.Option("--submission", help="Print the form answers with real numbers.")
        ] = False,
    ) -> None:
        """Results table: versions, success, time, tokens and dollars, with the comparisons."""
        not_built(ctx, "report", "S5 web")
