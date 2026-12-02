"""Style `caap --help` with the CaaP look (rounded panels, NVIDIA green, grouped commands).

M calls `apply()` once, before the app runs (at import time in `caap/cli.py` is fine):

    from caap.ui import help as ui_help

    ui_help.apply()
    app = typer.Typer(..., help=ui_help.HELP_TEXT, epilog=ui_help.EPILOG, rich_markup_mode="rich")

`apply()` sets the `typer.rich_utils` style constants, gives every help panel a diamond and a bold
title, and orders the panels Setup, Robot, Simulation, Policy loop, Results. Typer registers plain
commands before sub-typers, so without the ordering patch the panels come out as Setup, Policy loop,
Results, Robot, Simulation: no change to the registration order in `commands/__init__.py` is needed.
"""

from __future__ import annotations

import shutil
import sys
from typing import Any

from caap.ui import theme

HELP_TEXT = (
    f"[bold {theme.ACCENT}]CaaP[/] · Code as a Policy. An LLM writes, tests and fixes a robot "
    "policy; the final policy runs with zero LLM calls.\n\n"
    f"[{theme.MUTED}]Nemotron-first, LLM-agnostic. Powered by NVIDIA Nemotron on Nebius Token "
    f"Factory.[/]"
)

EPILOG = (
    f"[{theme.MUTED}]Start here:[/] [bold {theme.INFO}]caap doctor[/]  "
    f"[{theme.MUTED}]then[/]  [bold {theme.INFO}]caap ui demo[/]  "
    f"[{theme.MUTED}]or[/]  [bold {theme.INFO}]caap run --task pick_place_bowl --sim-only[/]"
)

_applied = False


def _unicode_ok() -> bool:
    """Diamonds in panel titles only on a UTF-8, non-legacy console."""
    encoding = (getattr(sys.stdout, "encoding", None) or "utf-8").lower()
    if not encoding.startswith("utf"):
        return False
    try:
        from rich.console import Console

        return not Console().legacy_windows
    except Exception:  # pragma: no cover
        return True


def _panel_rank(panel: str | None) -> int:
    order = theme.PANEL_ORDER
    if panel is None:
        return -1  # the default "Commands" panel stays first
    return order.index(panel) if panel in order else len(order)


def apply() -> None:
    """Idempotent. Safe to call before any `typer` command runs."""
    global _applied
    if _applied:
        return
    _applied = True

    import typer.core as typer_core
    import typer.rich_utils as ru
    from rich.panel import Panel
    from rich.text import Text

    accent, muted, info = theme.ACCENT, theme.MUTED, theme.INFO
    ru.STYLE_OPTIONS_PANEL_BORDER = muted
    ru.STYLE_COMMANDS_PANEL_BORDER = accent
    ru.STYLE_ERRORS_PANEL_BORDER = theme.FAIL
    ru.STYLE_COMMANDS_TABLE_FIRST_COLUMN = f"bold {accent}"
    ru.STYLE_OPTION = f"bold {info}"
    ru.STYLE_SWITCH = f"bold {accent}"
    ru.STYLE_NEGATIVE_OPTION = f"bold {theme.LLM}"
    ru.STYLE_NEGATIVE_SWITCH = f"bold {theme.FAIL}"
    ru.STYLE_TYPES = muted
    ru.STYLE_TYPES_SEPARATOR = muted
    ru.STYLE_USAGE = info
    ru.STYLE_USAGE_COMMAND = "bold"
    ru.STYLE_OPTION_DEFAULT = muted
    ru.STYLE_OPTION_ENVVAR = theme.PROGRESS
    ru.STYLE_REQUIRED_SHORT = theme.FAIL
    ru.STYLE_REQUIRED_LONG = theme.FAIL
    ru.STYLE_HELPTEXT = muted
    ru.STYLE_ERRORS_SUGGESTION = muted
    ru.STYLE_ABORTED = theme.FAIL
    ru.STYLE_DEPRECATED = theme.WARN
    ru.RICH_HELP = f"Try [bold {info}]'{{command_path}} {{help_option}}'[/] for help."
    ru.ALIGN_COMMANDS_PANEL = ru.ALIGN_OPTIONS_PANEL = ru.ALIGN_ERRORS_PANEL = "left"
    ru.MAX_WIDTH = min(shutil.get_terminal_size((theme.WIDTH, 24)).columns, theme.WIDTH + 12)

    diamond = theme.UNICODE.diamond + " " if _unicode_ok() else ""

    class HelpPanel(Panel):
        """Help panels with a bold title and a diamond in the panel's own colour."""

        def __init__(self, renderable: Any, *args: Any, title: Any = None, **kwargs: Any) -> None:
            if isinstance(title, str):
                border = str(kwargs.get("border_style") or "")
                title = Text.assemble((diamond, border), (title, "bold"))
            super().__init__(renderable, *args, title=title, **kwargs)

    ru.Panel = HelpPanel  # type: ignore[misc]

    original = typer_core.TyperGroup.list_commands

    def list_commands(self: Any, ctx: Any) -> list[str]:
        names = original(self, ctx)
        ranked = sorted(
            enumerate(names),
            key=lambda item: (
                _panel_rank(getattr(self.commands.get(item[1]), "rich_help_panel", None)),
                item[0],  # registration order inside a panel
            ),
        )
        return [name for _, name in ranked]

    typer_core.TyperGroup.list_commands = list_commands  # type: ignore[method-assign]
