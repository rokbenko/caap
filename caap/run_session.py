"""`caap run` and `caap real run`: build the stacks (config, LLM, sim, real arm, renderer) and run.

Library code (caap/orchestrator.py, caap/real_runner.py) never prints; this module is where a command
line becomes a session. Every stack can be swapped through `Factories`, which is how the tests run the
whole loop without a robot or an API key. The real arm always goes through
caap.commands.robot_cmds._run_session, so connect, hold, e-stop and "always leave the arm safe" behave
the same here as in `caap robot ...`."""

from __future__ import annotations

import inspect
import os
import re
import sys
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any, Callable

from caap import gate, paths
from caap.config import Config, ConfigError, load_config
from caap.events import (
    EventBus,
    JsonlWriter,
    Notice,
    PhaseStarted,
    RealTrial,
    RunFinished,
    RunStarted,
)
from caap.exitcodes import Exit
from caap.loop_types import OperatorQuit, RunResult
from caap.orchestrator import LoopDeps, LoopOptions, parse_deadline, run_loop
from caap.real_runner import RealTrialRunner, StoppableLLM, missing_poses
from caap.records import append_jsonl
from caap.supervisor_types import MAX_S, MAX_TURNS
from caap.types import SafetyStop

PHASES = ("correctness", "real", "speed")
REAL_REFUSAL = (
    "stdin is not a terminal. Only the operator runs this, from an interactive terminal, "
    "with a hand on the e-stop."
)


@dataclass
class RunArgs:
    task: str = "pick_place_bowl"
    phases: str = "correctness,real,speed"
    sim_only: bool = False
    params_only: bool = False
    coder: str | None = None
    judge: str | None = None
    max_iters: int | None = None
    real_trials: int | None = None
    speed_iters: int | None = None
    seeds: int | None = None
    deadline: str | None = None
    budget_usd: float | None = None
    speed_scale: float | None = None
    yes: bool = False


@dataclass
class Factories:
    """Seams. A None entry means the production stack."""

    make_llm: Callable[..., Any] | None = None  # (cfg, run_dir, bus) -> LLMClient
    make_sim: Callable[..., Any] | None = None  # (cfg, run_dir, bus, speed_scale) -> SimRunner
    make_backend: Callable[..., Any] | None = None  # (opts, out, speed_scale) -> RealBackend
    make_skills: Callable[..., Any] | None = None  # (cfg, backend) -> (backend -> Skills)
    make_host: Callable[..., Any] | None = None  # () -> PolicyHost
    ask: Callable[..., Any] | None = None  # (bus) -> ask(keys, message)
    make_supervisor: Callable[..., Any] | None = None  # (spec, cfg, make_llm) -> Supervisor | None
    now: Callable[[], datetime] = datetime.now
    notes_path: Path | None = None  # default: memory/notes.md in the repo


class StackError(RuntimeError):
    """A stack could not be built: the message says what to do about it."""

    def __init__(self, message: str, hint: str = "", next_cmd: str = "") -> None:
        super().__init__(message)
        self.hint = hint
        self.next_cmd = next_cmd


# ------------------------------------------------------------------------------------- helpers
def parse_phases(text: str) -> tuple[str, ...]:
    phases = tuple(p.strip().lower() for p in (text or "").split(",") if p.strip())
    bad = [p for p in phases if p not in PHASES]
    if bad or not phases:
        raise ValueError(f"unknown phase(s) {bad or text!r}: use a comma list of {', '.join(PHASES)}")
    return phases


def exit_code_for(result: RunResult) -> int:
    if result.stopped_by == "estop":
        return int(Exit.SAFETY)  # a stop on the arm is exit 3 even when a policy had passed
    if result.stopped_by == "error":
        return int(Exit.FAILED)  # the loop crashed: never exit 0
    if result.ok:
        return int(Exit.OK)
    return {"llm": int(Exit.LLM)}.get(result.stopped_by, int(Exit.FAILED))


def task_facts(task: Any) -> str:
    """Measured scene facts for the system prompt."""
    objects, scene = task.objects, task.scene
    parts: list[str] = []
    cube = (objects.get("cube") or {}) if hasattr(objects, "get") else {}
    bowl = (objects.get("bowl") or {}) if hasattr(objects, "get") else {}
    if cube.get("size_m"):
        parts.append(f"The cube is {float(cube['size_m']) * 100:.1f} cm wide.")
    if bowl.get("inner_xy_m"):
        w, d = bowl["inner_xy_m"]
        parts.append(f"The bowl is {float(w) * 100:.0f} x {float(d) * 100:.0f} cm inside")
        if bowl.get("wall_h_m"):
            parts[-1] += f", walls {float(bowl['wall_h_m']) * 100:.0f} cm high"
        parts[-1] += "."
    spawn = scene.get("spawn_region") if hasattr(scene, "get") else None
    if spawn:
        parts.append(
            f"The cube starts somewhere in x {spawn[0]:.2f}..{spawn[1]:.2f} m, y {spawn[2]:.2f}..{spawn[3]:.2f} m."
        )
    return " ".join(parts)


def policy_version(path: Path) -> int:
    match = re.search(r"policy_v(\d+)", path.name)
    return int(match.group(1)) if match else 0


def _error(console: Any, title: str, cause: str, hint: str = "", next_cmd: str = "") -> None:
    try:
        from caap.ui import components as ui

        console.print(ui.error_panel(title, cause, hint, next_cmd))
    except Exception:
        console.print(f"error: {title}: {cause}")


def _key_missing(cfg: Config, key: str) -> StackError | None:
    spec = cfg.model(key)
    if spec.provider == "stub" or cfg.has_key(spec.provider):
        return None
    env = cfg.provider(spec.provider).key_env or f"{spec.provider.upper()}_API_KEY"
    return StackError(
        f"no API key for {cfg.provider_display(spec.provider)} (needed by {key})",
        hint=f"put {env}=... in D:\\Development\\caap\\.env (it is git-ignored)",
        next_cmd=f"caap ping --role coder",
    )


def _default_make_llm(cfg: Config, run_dir: Path, bus: EventBus) -> Any:
    from caap.llm import LLM, PATIENT_ATTEMPTS

    return LLM(cfg, run_dir=run_dir, bus=bus, max_attempts=PATIENT_ATTEMPTS)


def _default_make_sim(cfg: Config, run_dir: Path, bus: EventBus, speed_scale: float | None) -> Any:
    try:
        from caap.sim_runner import SimSuiteRunner
    except ImportError as exc:
        raise StackError(
            f"the simulator runner is not available ({exc})",
            hint="caap/sim_runner.py (SimSuiteRunner) has not been merged yet",
        ) from exc
    from caap.skills import load_config as skills_config

    # No `poses` here on purpose: config/poses.yaml holds the poses taught on the REAL arm (its camera
    # mount), and the simulator keeps its own HOME/LOOK/CHECK (caap.backend_sim.sim_poses). Feeding it
    # the taught ones would make the simulated camera miss the cube as soon as the arm is taught.
    wanted = {
        "config": skills_config(cfg.config_dir),
        "speed_scale": speed_scale,
        "bus": bus,
        "run_dir": run_dir,
    }
    accepted = inspect.signature(SimSuiteRunner).parameters
    return SimSuiteRunner(**{k: v for k, v in wanted.items() if k in accepted})


def _default_make_backend(opts: Any, out: Any, speed_scale: float | None) -> Any:
    from caap.commands.robot_cmds import _make_backend

    return _make_backend(opts, out, speed_scale=speed_scale)


def _default_make_skills(cfg: Config, backend: Any) -> Callable[[Any], Any]:
    """A fresh Skills per episode over the REAL arm: taught poses only, the bowl from the BOWL pose."""
    from caap.skills import Skills
    from caap.skills import load_config as skills_config
    from caap.skills import load_poses as skills_poses

    config = dict(skills_config(cfg.config_dir))
    taught_bowl = getattr(backend, "taught_bowl_xy", None)
    xy = taught_bowl() if callable(taught_bowl) else None
    if xy:
        scene = dict(config.get("scene") or {})
        scene["bowl_xy"] = [float(xy[0]), float(xy[1])]
        config["scene"] = scene
    poses = skills_poses(cfg.config_dir)
    return lambda b: Skills(b, config=config, poses=poses, speed_scale=b.speed_scale)


def _episode_timeout(cfg: Config) -> float:
    """Seconds one episode may take: the safety watchdog and the sandbox kill use the same number."""
    return float((cfg.so101.get("watchdogs") or {}).get("episode_timeout_s", 40.0))


def _default_make_host(cfg: Config) -> Callable[[], Any]:
    from caap.policy_host import PolicyHost

    timeout = _episode_timeout(cfg)
    return lambda: PolicyHost(timeout_s=timeout)


def _drop_typed_ahead() -> int:
    """Empty the console's key buffer (Windows console only) and say how many keys went. A key
    pressed before a prompt is on the screen (a second r, an r typed while the model was still
    revising) must never start the arm: only a key pressed at the prompt counts."""
    if sys.platform != "win32" or not _interactive():
        return 0
    import msvcrt

    dropped = 0
    while dropped < 4096 and msvcrt.kbhit():
        if msvcrt.getwch() == "\x03":
            raise KeyboardInterrupt
        dropped += 1
    return dropped


def _default_ask(bus: EventBus) -> Callable[..., Any]:
    from caap.ui.keys import prompt_operator, read_key

    def fresh(keys: Any, **kw: Any) -> Any:
        if "r" in keys or "s" in keys:  # the prompts that move the arm; a verdict typed early is harmless
            _drop_typed_ahead()
        return read_key(keys, **kw)

    return lambda keys, message: prompt_operator(list(keys), message, bus=bus, read=fresh)


class _ArmNotices:
    """Stands in for robot_cmds.Out as the arm's publisher. While the loop runs, the arm's notices
    (safety stops, warnings) go through the run's event bus: the Live view prints them above itself
    instead of being overwritten by them, and events.jsonl keeps them. Before and after the loop
    they go to the console, as in every arm command."""

    def __init__(self, out: Any) -> None:
        self.out = out
        self.bus: EventBus | None = None

    def event(self, ev: Any) -> None:
        bus = self.bus
        if bus is not None:
            bus.publish(ev)
        else:
            self.out.event(ev)


def _ctrl_c_stop(backend: Any) -> bool:
    """The stop latched in the arm's safety layer is Ctrl-C (not the e-stop keys, not a watchdog).
    The session then does what every arm command does on Ctrl-C: hold, return to rest, exit 130."""
    stopped = getattr(getattr(backend, "safety", None), "stopped", None)
    return getattr(stopped, "reason", "") == "sigint"


# ------------------------------------------------------------------------------------ `caap run`
def execute_run(opts: Any, args: RunArgs, factories: Factories | None = None) -> int:
    f = factories or Factories()
    from caap.ui.console import make_console

    console = make_console(opts)
    try:
        cfg = load_config(
            opts.config_dir,
            overrides={"coder": args.coder, "judge": args.judge},
            strict=bool(args.coder or args.judge),
        )
        task = cfg.task(args.task)
        phases = parse_phases(args.phases)
        deadline_text = args.deadline or task.budgets.get("deadline")  # a typo fails here, not
        parse_deadline(None if deadline_text is None else str(deadline_text), f.now())  # on a live arm
    except (ConfigError, ValueError) as exc:
        _error(console, "Cannot start the run", str(exc), next_cmd="caap doctor")
        return int(Exit.USAGE)

    do_real = "real" in phases and not args.sim_only
    coder_key = cfg.resolve_role("coder")
    missing_key = None if f.make_llm else _key_missing(cfg, coder_key)
    if missing_key is not None:
        _error(console, "Cannot reach the coder model", str(missing_key), missing_key.hint, missing_key.next_cmd)
        return int(Exit.USAGE)
    if do_real:
        absent = missing_poses({name: cfg.pose(name) for name in ("home", "look", "bowl", "check")})
        if absent:
            _error(
                console,
                "The arm's poses are not taught yet",
                "missing: " + ", ".join(absent),
                "the real arm must never fall back to the simulation's default poses",
                "caap robot teach --name " + absent[0],
            )
            return int(Exit.USAGE)
        why = real_refusal(f)
        if why is not None:  # before anything connects, and whatever --yes says
            return _refuse_real(console, why)

    if do_real and not args.yes and _interactive():
        import typer

        if not typer.confirm(
            "The arm will move during this run (trials need you to reset the cube). Start the loop?",
            default=False,
        ):
            console.print("Cancelled: nothing moved.")
            return int(Exit.OK)

    if not do_real:
        return _loop(opts, console, cfg, task, args, phases, f, backend=None)

    from caap.commands.robot_cmds import Out, _run_session

    out = Out(opts)
    notices = _ArmNotices(out)
    try:
        backend = (f.make_backend or _default_make_backend)(opts, notices, args.speed_scale)
    except StackError as exc:
        _error(console, "Cannot build the arm stack", str(exc), exc.hint, exc.next_cmd)
        return int(Exit.USAGE)

    def body(connected: Any) -> dict[str, Any]:
        code = _loop(opts, console, cfg, task, args, phases, f, backend=connected, notices=notices)
        return {"exit_code": code}

    return _run_session(out, backend, body, command="run", camera=True)


def _loop(
    opts: Any,
    console: Any,
    cfg: Config,
    task: Any,
    args: RunArgs,
    phases: tuple[str, ...],
    f: Factories,
    *,
    backend: Any,
    notices: _ArmNotices | None = None,
) -> int:
    from caap.ui.renderers import make_renderer

    run_dir = paths.new_run_dir(task.name)
    renderer = make_renderer(opts, console, run_dir=run_dir)
    writer = JsonlWriter(run_dir / "events.jsonl")
    bus = EventBus([renderer, writer])
    code = int(Exit.FAILED)
    try:
        if notices is not None:
            notices.bus = bus
        try:
            llm = (f.make_llm or _default_make_llm)(cfg, run_dir, bus)
            control = cfg.so101.get("control") or {}
            speed_scale = args.speed_scale or (backend.speed_scale if backend is not None else None)
            speed_scale = speed_scale or float(control.get("speed_scale", 0.5))
            sim = (f.make_sim or _default_make_sim)(cfg, run_dir, bus, speed_scale)
            real = None
            if backend is not None:
                make_skills = (f.make_skills or _default_make_skills)(cfg, backend)
                ask = (f.ask or _default_ask)(bus)
                judge_key = cfg.resolve_role("judge")
                judge_ok = _key_missing(cfg, judge_key) is None
                import caap.prompts as prompts_mod

                real = RealTrialRunner(
                    backend,
                    make_skills=make_skills,
                    make_host=(f.make_host or _default_make_host)(cfg),
                    ask=ask,
                    llm=llm if judge_ok else None,
                    prompts=prompts_mod if judge_ok else None,
                    task_text=task.text,
                    judge=judge_ok,
                    timeout_s=_episode_timeout(cfg),
                )
        except StackError as exc:
            _error(console, "Cannot build the run", str(exc), exc.hint, exc.next_cmd)
            return int(Exit.USAGE)

        import caap.prompts as prompts

        opt = _options(cfg, task, args, phases, speed_scale, f.now())
        if args.params_only:
            opt.seed_source = (paths.policies_dir() / "seed_policy.py").read_text(encoding="utf-8")
        deps = LoopDeps(
            llm=llm,
            sim=sim,
            run_dir=run_dir,
            bus=bus,
            prompts=prompts,
            real=real,
            notes_path=f.notes_path or Path(os.environ.get("CAAP_NOTES") or paths.repo_root() / "memory" / "notes.md"),
            now=f.now,
        )
        try:
            result = run_loop(opt, deps)
        except KeyboardInterrupt:
            return int(Exit.INTERRUPTED)
        code = exit_code_for(result)
        if result.stopped_by == "estop" and backend is not None and _ctrl_c_stop(backend):
            code = int(Exit.INTERRUPTED)  # Ctrl-C in the middle of a move: rest and exit 130, not 3
        bus.flush()  # events.jsonl holds everything, RunFinished included, before the report reads it
        _write_report(run_dir)
        return code
    finally:
        if notices is not None:
            notices.bus = None
        bus.close()
        for closer in (renderer, writer):
            try:
                closer.close()
            except Exception:
                pass


def _options(
    cfg: Config, task: Any, args: RunArgs, phases: tuple[str, ...], speed_scale: float, now: datetime
) -> LoopOptions:
    b = task.budgets
    seeds = args.seeds or int(b.get("seeds", 10))
    default_seeds = int(b.get("seeds", 10)) or 10
    deadline_text = args.deadline or b.get("deadline")
    deadline = parse_deadline(None if deadline_text is None else str(deadline_text), now)
    if deadline is not None and deadline <= now:
        deadline = None  # a deadline that has already passed would end the run at once
    control = cfg.so101.get("control") or {}
    return LoopOptions(
        task_name=task.name,
        task_text=task.text,
        phases=phases,
        seeds=seeds,
        max_iters=args.max_iters or int(b.get("max_iters", 8)),
        real_trials=args.real_trials or int(b.get("real_trials", 5)),
        speed_iters=args.speed_iters if args.speed_iters is not None else int(b.get("speed_iters", 2)),
        sim_pass_fraction=float(b.get("sim_pass_correctness", 9)) / default_seeds,
        speed_pass_fraction=float(b.get("sim_pass_speed", default_seeds)) / default_seeds,
        budget_usd=args.budget_usd if args.budget_usd is not None else float(b.get("budget_usd", 10.0)),
        deadline=deadline,
        sim_only=args.sim_only,
        params_only=args.params_only,
        vmax_deg_s=float(control.get("vmax_deg_s", 120.0)),
        speed_scale=speed_scale,
        coder_label=cfg.describe_model(cfg.resolve_role("coder")),
        judge_label=cfg.describe_model(cfg.resolve_role("judge")),
        provider_label=cfg.model(cfg.resolve_role("coder")).provider,
        task_facts=task_facts(task),
    )


def _write_report(run_dir: Path) -> None:
    """report.json for the hand-built site and slides, when the report module is there."""
    try:
        from caap.report import build_report

        build_report(run_dir).save(run_dir / "report.json")
    except Exception:
        pass


def _interactive() -> bool:
    try:
        return bool(sys.stdin and sys.stdin.isatty())
    except Exception:
        return False


def real_refusal(f: Factories) -> str | None:
    """None when a person can press the keys of a real run; otherwise why the arm must not be
    driven. Every real trial waits for the operator's r, so without a terminal on stdin there is
    nobody to ask (tests inject `Factories.ask` instead). `--yes` does not get past this: it only
    skips the start prompt."""
    if f.ask is not None or _interactive():
        return None
    return REAL_REFUSAL


def _refuse_real(console: Any, why: str) -> int:
    _error(console, "Refusing to drive the real arm", why)
    return int(Exit.SAFETY)


# -------------------------------------------------------------------------------- `caap real run`
def _load_supervisor(spec: str | None, cfg: Config, f: Factories, live: dict[str, Any], out: Any) -> Any:
    """Who may take over when the policy cannot finish, or None. Called before the arm connects: a spec that
    cannot be used is a ConfigError (exit 2), a missing key is one warning and a run without a supervisor.
    The model client is only built when a takeover starts. `none` does not even import a supervisor."""
    if (spec or "").strip().lower() in ("", "none", "off"):
        return None

    def make_llm(model_cfg: Config) -> Any:
        llm = (f.make_llm or _default_make_llm)(model_cfg, live.get("run_dir"), live.get("bus"))
        return StoppableLLM(llm, live.get("backend"))

    load = f.make_supervisor
    if load is None:
        try:
            from caap.supervisor import load_supervisor as load
        except ImportError as exc:
            out.warn(f"Running WITHOUT a supervisor: {exc}")
            return None
    try:
        return load(spec, cfg, make_llm)
    except ConfigError as exc:
        if not any(cls.__name__ == "SupervisorKeyMissing" for cls in type(exc).__mro__):
            raise
        out.warn(f"Running WITHOUT a supervisor: {exc}. A trial the policy cannot finish just counts as failed.")
        return None


def execute_real_run(
    opts: Any,
    policy: Path,
    trials: int,
    speed_scale: float | None,
    yes: bool,
    factories: Factories | None = None,
    *,
    judge: bool = False,
    supervisor: str | None = "none",
    supervisor_turns: int = MAX_TURNS,
    supervisor_s: float = MAX_S,
) -> int:
    """Run a sim-validated policy on the arm for N trials. The policy makes no LLM call, and the
    operator's y/n is the verdict. `judge=True` adds an advisory vision verdict per trial (tokens and
    time). `supervisor` ("auto", a model key, "module:factory") may continue an episode the policy could
    not finish, each time only after the operator pressed s; "none" guarantees that it calls no model."""
    f = factories or Factories()
    from caap.ui.console import make_console

    console = make_console(opts)
    try:
        src = policy.read_text(encoding="utf-8-sig")  # an editor's byte-order mark is not policy text
    except (OSError, UnicodeError) as exc:
        _error(console, "Cannot read the policy", str(exc), "save the file as UTF-8 text")
        return int(Exit.USAGE)
    if not gate.is_validated(src):
        _error(
            console,
            "This policy has not passed the sim gate",
            "the exact text of the file must have scored 90% or better in simulation",
            "the real arm only runs policies the simulator has validated",
            f"caap sim run {policy} --seeds 10",
        )
        return int(Exit.SAFETY)
    try:
        cfg = load_config(opts.config_dir)
        task = cfg.task(None)
    except ConfigError as exc:
        _error(console, "Cannot start", str(exc), next_cmd="caap doctor")
        return int(Exit.USAGE)
    absent = missing_poses({name: cfg.pose(name) for name in ("home", "look", "bowl", "check")})
    if absent:
        _error(
            console,
            "The arm's poses are not taught yet",
            "missing: " + ", ".join(absent),
            "the real arm must never fall back to the simulation's default poses",
            "caap robot teach --name " + absent[0],
        )
        return int(Exit.USAGE)
    why = real_refusal(f)
    if why is not None:  # before anything connects, and whatever --yes says
        return _refuse_real(console, why)

    from caap.commands.robot_cmds import Out, _run_session

    out = Out(opts)
    live: dict[str, Any] = {}  # what a takeover needs and only exists once the run is on
    try:
        helper = _load_supervisor(supervisor, cfg, f, live, out)
    except ConfigError as exc:
        _error(console, "Cannot use this supervisor", str(exc), "--supervisor none runs the policy alone")
        return int(Exit.USAGE)
    if not yes and _interactive():
        import typer

        if not typer.confirm(f"The arm will move for {trials} trial(s). Start?", default=False):
            console.print("Cancelled: nothing moved.")
            return int(Exit.OK)

    notices = _ArmNotices(out)
    backend = (f.make_backend or _default_make_backend)(opts, notices, speed_scale)

    def body(connected: Any) -> dict[str, Any]:
        live["backend"] = connected
        code = _real_trials(
            opts, console, cfg, task, policy, src, trials, f, connected, notices, judge=judge,
            supervisor=helper, supervisor_turns=supervisor_turns, supervisor_s=supervisor_s, live=live,
        )  # fmt: skip
        return {"exit_code": code}

    return _run_session(out, backend, body, command="real run", camera=True)


def _real_trials(
    opts: Any,
    console: Any,
    cfg: Config,
    task: Any,
    policy: Path,
    src: str,
    trials: int,
    f: Factories,
    backend: Any,
    notices: _ArmNotices | None = None,
    *,
    judge: bool = False,
    supervisor: Any = None,
    supervisor_turns: int = MAX_TURNS,
    supervisor_s: float = MAX_S,
    live: dict[str, Any] | None = None,
) -> int:
    from caap.ui.renderers import make_renderer

    run_dir = paths.new_run_dir("real-" + task.name)
    (run_dir / "policy.py").write_text(src, encoding="utf-8", newline="\n")  # `caap report` matches its hash
    renderer = make_renderer(opts, console, run_dir=run_dir)
    writer = JsonlWriter(run_dir / "events.jsonl")
    bus = EventBus([renderer, writer])
    if live is not None:
        live.update(run_dir=run_dir, bus=bus)
    version = policy_version(policy)
    successes = supervised = rescued = 0
    stopped = ""
    try:
        if notices is not None:
            notices.bus = bus
        bus.publish(
            RunStarted(
                task=task.name,
                task_text=task.text,
                coder=(
                    "a frozen policy: no LLM calls at run time (plus an advisory vision verdict per trial)"
                    if judge
                    else "a frozen policy: no LLM calls at run time"
                ),
                budgets={"real_trials": trials, "speed_scale": backend.speed_scale},
                sim_only=False,
                run_dir=str(run_dir),
            )
        )
        bus.publish(PhaseStarted(name="real", index=1, total=1))
        if supervisor is not None:
            bus.publish(
                Notice(
                    level="info",
                    message=f"Supervisor: {supervisor.name}. It only takes over when the policy cannot finish "
                    "AND you press s.",
                )
            )
        import caap.prompts as prompts_mod

        llm = None
        judge_ok = bool(judge) and _key_missing(cfg, cfg.resolve_role("judge")) is None
        if judge_ok:
            llm = (f.make_llm or _default_make_llm)(cfg, run_dir, bus)
        runner = RealTrialRunner(
            backend,
            make_skills=(f.make_skills or _default_make_skills)(cfg, backend),
            make_host=(f.make_host or _default_make_host)(cfg),
            ask=(f.ask or _default_ask)(bus),
            llm=llm,
            prompts=prompts_mod if judge_ok else None,
            task_text=task.text,
            judge=judge_ok,
            timeout_s=_episode_timeout(cfg),
            supervisor=supervisor,
            supervisor_turns=supervisor_turns,
            supervisor_s=supervisor_s,
            bus=bus,
            on_takeover=lambda line: append_jsonl(run_dir / "supervisor.jsonl", line),
        )
        durations: list[float] = []
        for index in range(1, trials + 1):
            try:
                trial = runner.run_trial(src, version=version, index=index, budget=trials)
            except OperatorQuit as quit_:
                stopped = "operator"
                trial = getattr(quit_, "trial", None)  # q after the policy had failed: that trial counts
            except SafetyStop as stop:
                stopped = "estop"
                bus.publish(Notice(level="error", message=f"safety stop: {stop}"))
                trial = getattr(stop, "trial", None)  # so does a trial that a takeover had begun to finish
            if trial is None:
                break
            if trial.record is not None:  # caap report reads the real episodes from here
                append_jsonl(run_dir / "episodes.jsonl", trial.record)
                supervised += int(trial.record.supervisor is not None)
                rescued += int(trial.record.rescued)
            successes += int(trial.success)
            if trial.success and trial.duration_s:
                durations.append(trial.duration_s)
            bus.publish(
                RealTrial(
                    version=version,
                    index=index,
                    budget=trials,
                    success=trial.success,
                    human=trial.human,
                    vision_ok=trial.vision_ok,
                    duration_s=trial.duration_s,
                    track_err_deg=trial.track_err_deg,
                    xy_offset_cm=trial.xy_offset_cm,
                    recoveries=trial.recoveries,
                    segments=dict(trial.segments),
                )
            )
            if stopped:
                break
        ok = successes > 0 and not stopped  # the policy alone: a rescue never makes it look better
        median = sorted(durations)[len(durations) // 2] if durations else None
        message = (
            f"{successes} of {trials} by the policy alone, {rescued} more with the supervisor"
            if supervised
            else f"{successes} of {trials} real trials succeeded"
        )
        bus.publish(
            RunFinished(
                ok=ok,
                policy_path=str(policy),
                totals={
                    "real_success": successes,
                    "real_total": trials,
                    "median_time_s": median,
                    "rescued": rescued,
                    "supervised": supervised,
                },
                message=message + (f" ({stopped})" if stopped else ""),
            )
        )
        if stopped == "estop":
            return int(Exit.INTERRUPTED if _ctrl_c_stop(backend) else Exit.SAFETY)
        return int(Exit.OK if ok else Exit.FAILED)
    finally:
        if notices is not None:
            notices.bus = None
        bus.close()
        for closer in (renderer, writer):
            try:
                closer.close()
            except Exception:
                pass
