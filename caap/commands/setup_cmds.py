"""Owner: S1 (llm). doctor, ping.

`render_doctor` is the single place that turns check results into text: the UI session replaces it
with the four-panel layout later. Everything else here only parses flags and calls library code."""

from __future__ import annotations

import dataclasses
import json
from pathlib import Path
from typing import Annotated, Optional, Sequence

import typer
from rich import box
from rich.console import Console
from rich.table import Table
from rich.text import Text

from caap.commands.common import get_opts
from caap.config import Config, ConfigError, load_config
from caap.doctor import GROUPS, run_checks, summarize
from caap.exitcodes import Exit
from caap.llm import LLM, LLMError
from caap.types import CheckResult

_STATUS = {"pass": ("OK", "green"), "warn": ("WARN", "yellow"), "fail": ("FAIL", "red")}
_PURPOSE = {"judge": "judge", "agent": "agent"}  # any other role is a code-writing call


def render_doctor(
    results: Sequence[CheckResult],
    *,
    plain: bool = False,
    no_color: bool = False,
    console: Console | None = None,
) -> None:
    """Print the check results: a minimal Rich table, or plain lines for --ui plain."""
    counts = summarize(results)
    groups = [g for g in GROUPS if any(r.group == g for r in results)]
    groups += [g for g in dict.fromkeys(r.group for r in results) if g not in groups]
    summary = f"{counts['pass']} passed, {counts['warn']} warnings, {counts['fail']} failed"

    if plain:
        for group in groups:
            typer.echo(group)
            for r in (r for r in results if r.group == group):
                typer.echo(f"  [{_STATUS[r.status][0]:<4}] {r.name}: {r.detail}".rstrip(": "))
        todo = [r for r in results if r.status != "pass" and r.hint]
        if todo:
            typer.echo("Next steps")
            typer.echo("\n".join(f"  {r.name}: {r.hint}" for r in todo))
        typer.echo(summary)
        return

    console = console or Console(no_color=no_color, highlight=False)
    table = Table(box=box.SIMPLE_HEAD, show_header=False, pad_edge=False, expand=False)
    table.add_column(width=4, no_wrap=True)
    table.add_column(no_wrap=False)
    table.add_column(overflow="fold")
    for group in groups:
        table.add_row("", Text(group, style="bold"), "")
        for r in (r for r in results if r.group == group):
            label, color = _STATUS[r.status]
            table.add_row(Text(label, style=color), Text(r.name), Text(r.detail, style="dim"))
    console.print(table)
    todo = [r for r in results if r.status != "pass" and r.hint]
    if todo:
        console.print(Text("Next steps", style="bold"))
        for r in todo:
            console.print(Text(f"  {r.name}: {r.hint}"))
    console.print(Text(summary, style="bold red" if counts["fail"] else "bold"))


def _error(message: str, *, hint: str = "") -> None:
    console = Console(stderr=True, highlight=False)
    console.print(Text(f"error: {message}", style="red"), soft_wrap=True)
    if hint:
        console.print(Text(f"next: {hint}", style="dim"), soft_wrap=True)


def _make_llm(cfg: Config) -> LLM:
    return LLM(cfg)


def register(app: typer.Typer) -> None:
    @app.command(rich_help_panel="Setup")
    def doctor(
        ctx: typer.Context,
        offline: Annotated[bool, typer.Option("--offline", help="Skip network checks.")] = False,
        json_out: Annotated[
            bool, typer.Option("--json", help="One JSON object per check, one per line.")
        ] = False,
    ) -> None:
        """Check Python, packages, serial port, camera, API keys and the model endpoint."""
        opts = get_opts(ctx)
        results = run_checks(offline, config_dir=opts.config_dir)
        counts = summarize(results)
        if json_out or opts.json:
            for r in results:
                typer.echo(json.dumps({"type": "check", **dataclasses.asdict(r)}, ensure_ascii=False))
            typer.echo(json.dumps({"type": "summary", **counts}))
        else:
            render_doctor(results, plain=opts.ui == "plain", no_color=opts.no_color)
        raise typer.Exit(int(Exit.FAILED if counts["fail"] else Exit.OK))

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
        json_out: Annotated[
            bool, typer.Option("--json", help="Print one JSON object instead of text.")
        ] = False,
    ) -> None:
        """Make one LLM call and print model, latency, tokens and cost."""
        opts = get_opts(ctx)
        try:
            cfg = load_config(opts.config_dir, overrides={role: model} if model else None, strict=True)
            key = cfg.resolve_role(role)
            spec = cfg.model(key)
        except ConfigError as exc:
            _error(str(exc), hint="`caap doctor` lists the roles and keys that are configured")
            raise typer.Exit(int(Exit.USAGE)) from exc

        images: list[bytes] = []
        if image is not None:
            if not image.is_file():
                _error(f"image not found: {image}")
                raise typer.Exit(int(Exit.USAGE))
            images = [image.read_bytes()]
        prompt = "Describe this image in one short sentence." if images else "Reply with the single word: pong"

        try:
            result = _make_llm(cfg).chat(
                role, [{"role": "user", "content": prompt}], images=images, purpose=_PURPOSE.get(role, "code")
            )
        except LLMError as exc:
            _error(str(exc), hint="Run `caap doctor` to check keys and the endpoint")
            raise typer.Exit(int(Exit.LLM)) from exc

        data = {
            "role": role,
            "model_key": result.model_key,
            "model_id": result.model_id,
            "provider": spec.provider,
            "model": cfg.describe_model(result.model_key),
            "latency_s": round(result.latency_s, 3),
            "tokens_in": result.tokens_in,
            "tokens_out": result.tokens_out,
            "reasoning_tokens": result.reasoning_tokens,
            "usd": result.usd,
            "finish_reason": result.finish_reason,
            "image_sent": bool(images) and spec.vision,
            "text": result.text,
        }
        if json_out or opts.json:
            typer.echo(json.dumps(data, ensure_ascii=False))
            return
        reply = " ".join(result.text.split())
        rows = [
            ("Model", f"{data['model']} ({result.model_id})"),
            ("Role", f"{role}"),
            ("Latency", f"{result.latency_s:.2f} s"),
            (
                "Tokens",
                f"in {result.tokens_in}, out {result.tokens_out}"
                + (f" (of which reasoning {result.reasoning_tokens})" if result.reasoning_tokens else ""),
            ),
            ("Cost", f"${result.usd:.6f}"),
            ("Reply", reply[:300] + ("..." if len(reply) > 300 else "")),
        ]
        if images and not spec.vision:
            rows.insert(1, ("Image", f"{key} cannot read images: the image was dropped"))
        if opts.ui == "plain":
            for label, value in rows:
                typer.echo(f"{label}: {value}")
            return
        grid = Table.grid(padding=(0, 2))
        grid.add_column(style="bold")
        grid.add_column(overflow="fold")
        for label, value in rows:
            grid.add_row(label, Text(value))
        Console(no_color=opts.no_color, highlight=False).print(grid)
