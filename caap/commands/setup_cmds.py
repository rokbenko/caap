"""Owner: S1 (llm). doctor, ping."""

from __future__ import annotations

from pathlib import Path
from typing import Annotated, Optional

import typer

from caap.commands.common import not_built


def register(app: typer.Typer) -> None:
    @app.command(rich_help_panel="Setup")
    def doctor(
        ctx: typer.Context,
        offline: Annotated[bool, typer.Option("--offline", help="Skip network checks.")] = False,
    ) -> None:
        """Check Python, packages, serial port, camera, API keys and the model endpoint."""
        not_built(ctx, "doctor", "S1 llm")

    @app.command(rich_help_panel="Setup")
    def ping(
        ctx: typer.Context,
        role: Annotated[str, typer.Option("--role", help="coder | judge | fast | agent")] = "coder",
        model: Annotated[
            Optional[str], typer.Option("--model", help="Registry key; overrides the role.")
        ] = None,
        image: Annotated[
            Optional[Path], typer.Option("--image", help="Send an image (vision check).")
        ] = None,
    ) -> None:
        """Make one LLM call and print model, latency, tokens and cost."""
        not_built(ctx, "ping", "S1 llm")
