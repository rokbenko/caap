"""`caap` command-line entry point. Thin on purpose: parse flags, call library code, render events.

Commands live in caap/commands/*.py, one module per owner, so parallel sessions never conflict here.
Only the main session edits this file."""

from __future__ import annotations

from pathlib import Path
from typing import Annotated, Optional

import typer

from caap import __version__
from caap.commands import register_all
from caap.commands.common import GlobalOptions

_HELP = (
    "[bold green]CaaP[/] · Code as a Policy. An LLM writes, tests and fixes a robot policy; "
    "the final policy runs with zero LLM calls.\n\n"
    "[dim]Nemotron-first, LLM-agnostic. Powered by NVIDIA Nemotron on Nebius Token Factory.[/]"
)
_EPILOG = None
try:  # the help styling is a nicety: a problem in caap.ui must never stop the CLI from starting
    from caap.ui import help as ui_help

    ui_help.apply()
    _HELP = getattr(ui_help, "HELP_TEXT", _HELP)
    _EPILOG = getattr(ui_help, "EPILOG", None)
except Exception:  # noqa: BLE001
    pass

app = typer.Typer(
    name="caap",
    help=_HELP,
    epilog=_EPILOG,
    rich_markup_mode="rich",
    no_args_is_help=True,
    add_completion=False,
    pretty_exceptions_show_locals=False,
    context_settings={"help_option_names": ["-h", "--help"]},
)


def _version(value: bool) -> None:
    if value:
        typer.echo(f"caap {__version__}")
        raise typer.Exit()


@app.callback()
def root(
    ctx: typer.Context,
    version: Annotated[
        bool,
        typer.Option("--version", callback=_version, is_eager=True, help="Show the version and exit."),
    ] = False,
    verbose: Annotated[
        bool, typer.Option("--verbose", "-v", help="More detail and full tracebacks.")
    ] = False,
    json_out: Annotated[
        bool, typer.Option("--json", help="JSON lines on stdout (the event stream), for scripts.")
    ] = False,
    no_color: Annotated[
        bool, typer.Option("--no-color", help="Disable colours (NO_COLOR is also honoured).")
    ] = False,
    ui: Annotated[str, typer.Option("--ui", help="Renderer: rich or plain.")] = "rich",
    config_dir: Annotated[
        Optional[Path], typer.Option("--config-dir", help="Directory with the YAML config.")
    ] = None,
) -> None:
    ctx.obj = GlobalOptions(
        verbose=verbose, json=json_out, no_color=no_color, ui=ui, config_dir=config_dir
    )


register_all(app)


def main() -> None:
    app()


if __name__ == "__main__":
    main()
