"""Owner: S5 (web). caap report. (The site generator was cut by the owner: the hosted page and the
slides are built by hand from report.json and REPORT.md.)"""

from __future__ import annotations

from pathlib import Path
from typing import Annotated, Optional

import typer


def _run_report(
    ctx: typer.Context,
    run_dir: Optional[Path],
    compare: bool,
    md: bool,
    json_report: bool,
    submission: bool,
) -> int:
    """Body of `caap report`: build `ReportData` from the run directory, show it, write files."""
    import json
    import sys

    from caap import report as report_lib
    from caap.commands.common import get_opts
    from caap.exitcodes import Exit
    from caap.ui import components as c
    from caap.ui.console import make_console
    from caap.ui.report_view import print_report

    opts = get_opts(ctx)
    console = make_console(opts)
    if submission:  # cut by the owner: the form answers are written by hand from report.json
        console.print(
            c.error_panel(
                "--submission is not built",
                "The form answers are written by hand from report.json and REPORT.md.",
                "Write both files, then copy the numbers from REPORT.md.",
                "caap report --md --json-report",
            )
        )
        return int(Exit.USAGE)
    target = run_dir if run_dir is not None else report_lib.latest_run_dir()
    if target is None or not Path(target).is_dir():
        console.print(
            c.error_panel(
                "No run to report on",
                f"{run_dir} is not a directory." if run_dir is not None else "There is no run under runs/ yet.",
                "Run the loop first, or pass a run directory.",
                "caap run --task pick_place_bowl --sim-only",
            )
        )
        return int(Exit.USAGE)

    data = report_lib.build_report(target)
    wrote: list[Path] = []
    if md:
        wrote.append(report_lib.write_markdown(data, target))
    if json_report:
        wrote.append(report_lib.write_json(data, target))
    if opts.json:  # one JSON object on stdout, nothing else
        sys.stdout.write(json.dumps(data.to_dict(), ensure_ascii=False) + "\n")
        return int(Exit.OK)
    print_report(console, data, compare=compare, wrote=wrote)
    return int(Exit.OK)


def register(app: typer.Typer) -> None:
    @app.command(rich_help_panel="Results")
    def report(
        ctx: typer.Context,
        run_dir: Annotated[
            Optional[Path], typer.Argument(help="Run directory (default: latest).")
        ] = None,
        compare: Annotated[
            bool, typer.Option("--compare", help="Live agent vs frozen policy, side by side.")
        ] = False,
        md: Annotated[bool, typer.Option("--md", help="Write REPORT.md.")] = False,
        json_report: Annotated[bool, typer.Option("--json-report", help="Write report.json.")] = False,
        submission: Annotated[
            bool,
            typer.Option("--submission", help="Cut (not built): exits 2. Copy numbers from REPORT.md."),
        ] = False,
    ) -> None:
        """Results table: versions, success, time, tokens and dollars, with the comparisons."""
        code = _run_report(ctx, run_dir, compare, md, json_report, submission)
        if code:
            raise typer.Exit(code)
