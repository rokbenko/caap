"""`caap report` on the terminal: the report as sections and panels, from `ReportData` only."""

from __future__ import annotations

from collections.abc import Sequence
from pathlib import Path
from typing import Any

from rich.console import Console
from rich.text import Text

from caap.ui import components as c
from caap.ui import theme


def _shown(path: Path) -> str:
    """A path as the user would type it: relative to the working directory when it is inside it."""
    try:
        return str(Path(path).resolve().relative_to(Path.cwd().resolve()))
    except ValueError:
        return str(path)


def print_report(
    console: Console,
    report: Any,
    *,
    compare: bool = False,
    wrote: Sequence[Path] = (),
) -> None:
    """Header, versions, summary; with `compare` also the KPI cards, table A and table B."""
    gl = theme.g()
    console.print(c.report_header(report))

    versions = report.synthesis.versions
    if versions:
        console.print(c.section_label("Versions", "one row per policy version"))
        console.print(c.versions_table(report))
    console.print(c.summary_panel("Summary", c.report_summary_rows(report)))

    if compare:
        agent = report.agent
        if agent is not None and agent.episodes:
            console.print(c.section_label("Live agent vs frozen policy", "same model, same skills, same safety layer"))
            console.print(c.kpi_cards(report))
            console.print(c.compare_table(report))
        else:
            console.print(
                Text.assemble(
                    " ",
                    (gl.arrow, theme.S_MUTED),
                    " no live-agent baseline for this run: ",
                    ("caap baseline agent --backend sim", theme.S_INFO),
                    " first\n",
                    style=theme.S_MUTED,
                )
            )
        if report.bench is not None and (report.bench.rows or report.bench.seed_policy):
            console.print(c.section_label("Open vs closed coders", "same loop, simulation only"))
            console.print(c.bench_table(report))
        else:
            console.print(
                Text.assemble(
                    " ",
                    (gl.arrow, theme.S_MUTED),
                    " no bench table for this run: ",
                    ("caap bench", theme.S_INFO),
                    " first\n",
                    style=theme.S_MUTED,
                )
            )
    else:
        hints = []
        if report.agent is not None or report.bench is not None:
            hints.append("caap report --compare")
        if hints:
            console.print(
                Text.assemble(
                    " Next   ",
                    *[(h, theme.S_INFO) for h in hints],
                    style="bold",
                )
            )
            console.print()

    for note in report.notes:
        console.print(Text.assemble(" ", (gl.arrow, theme.S_MUTED), (f" {theme.safe(note)}", theme.S_MUTED)))
    if report.notes:
        console.print()
    for path in wrote:
        console.print(Text.assemble(" ", (gl.ok, theme.S_DONE), " wrote ", (_shown(path), theme.S_INFO)))
    if wrote:
        console.print()
