"""Owner: S1 (llm). baseline agent (the live-LLM baseline) and bench (open vs closed coders)."""

from __future__ import annotations

from pathlib import Path
from typing import Annotated, Any, Optional

import typer

from caap.commands.common import get_opts, not_built
from caap.commands.setup_cmds import _error
from caap.config import Config, ConfigError, load_config
from caap.exitcodes import Exit

baseline_app = typer.Typer(
    help="Measure the previous approach: the same model steering the arm live.",
    rich_markup_mode="rich",
    no_args_is_help=True,
)


def _make_llm(cfg: Config, run_dir: Any, bus: Any) -> Any:  # a seam: tests replace it with a ScriptedLLM
    from caap.llm import LLM

    return LLM(cfg, run_dir=run_dir, bus=bus)


def _build_stack(name: str, speed_scale: float, config_dir: Any, bus: Any, wall_cap: float) -> Any:  # a seam
    from caap import agent_loop

    if name == "real":  # the safety watchdog must outlast the agent's wall cap
        return agent_loop.build_real_stack(speed_scale, config_dir, bus, episode_timeout_s=wall_cap + 30.0)
    return agent_loop.build_sim_stack(speed_scale, config_dir)


@baseline_app.command("agent")
def baseline_agent(
    ctx: typer.Context,
    episodes: Annotated[int, typer.Option("--episodes", help="Episodes to run.")] = 10,
    backend: Annotated[str, typer.Option("--backend", help="sim | real")] = "sim",
    max_turns: Annotated[int, typer.Option("--max-turns", help="LLM turns per episode.")] = 10,
    wall_cap: Annotated[float, typer.Option("--wall-cap", help="Seconds per episode.")] = 150.0,
    model: Annotated[
        Optional[str], typer.Option("--model", help="Registry key (strict: no fallback to another model).")
    ] = None,
    speed_scale: Annotated[
        float, typer.Option("--speed-scale", help="Use the speed scale of the CaaP run you compare with.")
    ] = 0.5,
    seed_start: Annotated[
        int, typer.Option("--seed-start", help="First sim seed: episode i uses seed_start + i, like `sim run`.")
    ] = 0,
    budget_usd: Annotated[
        float, typer.Option("--budget-usd", help="Stop launching episodes once this much is spent.")
    ] = 5.0,
    notes: Annotated[
        Optional[Path], typer.Option("--notes", help="A lessons file (memory/notes.md): the 'agent with CaaP's notes' row.")
    ] = None,
) -> None:
    """Live LLM agent: image and last result each turn, the model writes a few skill calls."""
    opts = get_opts(ctx)
    if backend not in ("sim", "real"):
        _error(f"--backend must be sim or real, not {backend!r}")
        raise typer.Exit(int(Exit.USAGE))
    if episodes < 1 or max_turns < 1 or wall_cap <= 0 or not 0 < speed_scale <= 1:
        _error("--episodes and --max-turns must be at least 1, --wall-cap above 0 and --speed-scale in (0, 1]")
        raise typer.Exit(int(Exit.USAGE))
    if backend == "real":  # agents never touch the arm: refuse before anything is imported or opened
        from caap.agent_loop import real_refusal

        why = real_refusal()
        if why:
            _error(why, hint="Run it yourself in a terminal; the sim baseline needs no operator: --backend sim")
            raise typer.Exit(int(Exit.SAFETY))
    try:
        cfg = load_config(opts.config_dir, overrides={"agent": model} if model else None, strict=bool(model))
        key = cfg.resolve_role("agent")
        task = cfg.task()
    except ConfigError as exc:
        _error(str(exc), hint="`caap doctor` lists the models and keys that are configured")
        raise typer.Exit(int(Exit.USAGE)) from exc
    notes_md = ""
    if notes is not None:
        try:
            notes_md = notes.read_text(encoding="utf-8")
        except OSError as exc:
            _error(f"cannot read --notes {notes}: {exc.strerror or exc}")
            raise typer.Exit(int(Exit.USAGE)) from exc

    from caap import paths
    from caap.agent_loop import AGENT_MAX_TOKENS, StackUnavailable, run_baseline
    from caap.events import EventBus, JsonlWriter
    from caap.ui import make_renderer

    run_dir = paths.new_run_dir("agent")
    writer = JsonlWriter(run_dir / "events.jsonl")
    renderer = make_renderer(opts, run_dir=run_dir)
    bus = EventBus([writer, renderer])
    code = int(Exit.OK)
    stack = None
    try:
        stack = _build_stack(backend, speed_scale, opts.config_dir, bus, wall_cap)
        llm = _make_llm(cfg, run_dir, bus)
        result = run_baseline(
            llm, stack,
            episodes=episodes, max_turns=max_turns, wall_cap_s=wall_cap, bus=bus, run_dir=run_dir,
            model_key=key, model_text=cfg.describe_model(key), task_text=task.text,
            seed_start=seed_start, budget_usd=budget_usd, usd_spent=lambda: float(getattr(llm, "usd_total", 0.0)),
            max_tokens=None if cfg.model(key).reasoning else AGENT_MAX_TOKENS, notes_md=notes_md,
        )  # fmt: skip
        if result.stopped_by == "llm":
            code = int(Exit.LLM)
    except StackUnavailable as exc:
        _error(str(exc), hint="Merge the simulation session's work, then retry")
        code = int(Exit.USAGE)
    except KeyboardInterrupt:
        code = int(Exit.INTERRUPTED)
    finally:
        if stack is not None:
            try:
                stack.close()
            except Exception:  # noqa: BLE001 - the arm is held or rested by the backend itself
                pass
        bus.close()
        for part in (renderer, writer):
            try:
                part.close()
            except Exception:  # noqa: BLE001
                pass
    raise typer.Exit(code)


def register(app: typer.Typer) -> None:
    app.add_typer(baseline_app, name="baseline", rich_help_panel="Policy loop")

    @app.command(rich_help_panel="Policy loop")
    def bench(
        ctx: typer.Context,
        models: Annotated[
            Optional[str], typer.Option("--models", help="Comma list of registry keys.")
        ] = None,
        runs: Annotated[int, typer.Option("--runs", help="Runs per model.")] = 3,
        budget_usd: Annotated[float, typer.Option("--budget-usd")] = 8.0,
        workers: Annotated[int, typer.Option("--workers")] = 2,
    ) -> None:
        """Same synthesis loop for several coders, sim only. Never touches the arm."""
        not_built(ctx, "bench", "S1 llm")
