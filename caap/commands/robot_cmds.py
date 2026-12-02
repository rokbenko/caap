"""Owner: S3 (robot). robot, calib, real. Hardware code: agents never run these against the arm.

Milestone 1 (built): ``robot status | home | jog | teach``.  Later: ``robot look``, ``calib bg|spots``,
``real run``.  Every command that moves the arm

* says what will move before it moves,
* runs through ``caap.backend_real.RealBackend`` (quackd's adapter + ``caap.safety``), so the e-stop
  (Esc or Space, works without console focus) is installed before any motion and the pose is held
  first,
* ends by returning the arm to its recorded rest pose through the adapter, which releases torque
  only there.  After an e-stop it holds where it stopped instead and says so.  Ctrl-C holds, then
  returns to rest at reduced speed and exits 130,
* supports ``--json`` (one JSON object per line: ``Notice`` events and a final ``Result``).

``robot status`` is read-only: it opens the port and reads registers, nothing more.
"""

from __future__ import annotations

import json
import sys
import time
from pathlib import Path
from typing import Annotated, Any, Callable, Optional

import typer

from caap.commands.common import GlobalOptions, get_opts, not_built
from caap.events import Event, Notice
from caap.exitcodes import Exit
from caap.types import JOINTS, Arm

robot_app = typer.Typer(
    help="Drive and teach the real arm (always through the safety layer).",
    rich_markup_mode="rich",
    no_args_is_help=True,
)
calib_app = typer.Typer(
    help="Calibrate the camera and the look pose.", rich_markup_mode="rich", no_args_is_help=True
)
real_app = typer.Typer(
    help="Run a sim-validated policy on the arm.", rich_markup_mode="rich", no_args_is_help=True
)

ESTOP_TEXT = "E-stop: press Esc or Space (works without console focus); the power switch is the real stop."
MAX_JOG_DEG = 30.0
MAX_JOG_GRIPPER = 50.0
JOG_STEPS = (0.5, 1.0, 2.0, 5.0, 10.0, 20.0)
TEACH_KEYS = (
    "  1-6  pick the joint: 1 shoulder_pan  2 shoulder_lift  3 elbow_flex  4 wrist_flex  5 wrist_roll  6 gripper\n"
    "  + / -  (or the arrow keys)  jog the picked joint up / down by the step\n"
    "  [ / ]  smaller / larger step (0.5, 1, 2, 5, 10, 20)\n"
    "  h l b c  go to the taught HOME / LOOK / BOWL / CHECK pose\n"
    "  p  print the joints      Enter  SAVE this pose      q  quit without saving      ? this help\n"
    "  Esc or Space is the E-STOP: the arm holds and the command ends."
)


# --------------------------------------------------------------------------------------- output
class Out:
    """What a command says. ``--json``: one JSON object per line on stdout. Library code never
    prints; backend events arrive through ``event()``."""

    def __init__(self, opts: GlobalOptions) -> None:
        from rich.console import Console

        self.json = opts.json
        plain = opts.ui == "plain" or opts.no_color or opts.json
        self.console = Console(no_color=plain, highlight=False, soft_wrap=True)

    def _emit(self, obj: dict[str, Any]) -> None:
        sys.stdout.write(json.dumps(obj, ensure_ascii=False) + "\n")
        sys.stdout.flush()

    def say(self, text: str, style: str | None = None) -> None:
        if self.json:
            self._emit(Notice(level="info", message=text).to_dict())
        else:
            self.console.print(text, style=style, markup=False)

    def warn(self, text: str) -> None:
        if self.json:
            self._emit(Notice(level="warn", message=text).to_dict())
        else:
            self.console.print(f"WARNING: {text}", style="bold yellow", markup=False)

    def error(self, text: str) -> None:
        if self.json:
            self._emit(Notice(level="error", message=text).to_dict())
        else:
            self.console.print(f"ERROR: {text}", style="bold red", markup=False)

    def event(self, ev: Event) -> None:
        """Subscriber for backend events (Notice)."""
        if isinstance(ev, Notice):
            {"info": self.say, "warn": self.warn, "error": self.error}.get(ev.level, self.say)(ev.message)
        elif self.json:
            self._emit(ev.to_dict())

    def table(self, title: str, columns: list[str], rows: list[list[Any]]) -> None:
        if self.json:
            return  # the final Result carries the same numbers
        from rich.table import Table

        table = Table(title=title, title_justify="left", show_header=True, header_style="bold")
        for column in columns:
            table.add_column(column, justify="left" if column in ("Joint", "Pose", "Item") else "right")
        for row in rows:
            table.add_row(*[str(v) for v in row])
        self.console.print(table)

    def result(self, command: str, ok: bool, **fields: Any) -> None:
        if self.json:
            self._emit({"type": "Result", "command": command, "ok": ok, **fields})


# ------------------------------------------------------------------------------------- keyboard
class Keyboard:
    """Console keys without Enter (Windows msvcrt); line input where there is no console."""

    ARROWS = {"H": "up", "P": "down", "K": "left", "M": "right"}

    def __init__(self) -> None:
        try:
            self.interactive = bool(sys.stdin.isatty())
        except Exception:
            self.interactive = False

    def read(self, timeout: float | None = None) -> str | None:
        """One key, or None after ``timeout`` seconds. Enter is ``"\\n"``; arrows are up/down/left/right."""
        if sys.platform == "win32" and self.interactive:
            import msvcrt

            end = None if timeout is None else time.monotonic() + timeout
            while True:
                if msvcrt.kbhit():
                    ch = msvcrt.getwch()
                    if ch in ("\x00", "\xe0"):
                        return self.ARROWS.get(msvcrt.getwch(), "")
                    if ch == "\x03":
                        raise KeyboardInterrupt
                    return "\n" if ch == "\r" else ch
                if end is not None and time.monotonic() >= end:
                    return None
                time.sleep(0.01)
        line = sys.stdin.readline()
        if line == "":
            raise EOFError("no more input")
        return line[0] if line.strip() else "\n"

    def wait_enter(self) -> None:
        while self.read() != "\n":
            pass

    def read_line(self, prompt: str = "") -> str:
        """A typed line (for a ruler measurement)."""
        if prompt:
            sys.stdout.write(prompt)
            sys.stdout.flush()
        line = sys.stdin.readline()
        if line == "":
            raise EOFError("no more input")
        return line.strip()


def _keyboard() -> Keyboard:  # a seam: tests replace it with scripted keys
    return Keyboard()


def _make_backend(opts: GlobalOptions, out: Out, *, speed_scale: float | None = None) -> Any:
    """Build the RealBackend for this command (a seam: tests replace it with a fake-arm backend)."""
    from caap.backend_real import RealBackend

    return RealBackend(config_dir=opts.config_dir, speed_scale=speed_scale, publish=out.event)


class _Abort(Exception):
    """The operator declined; nothing moved."""

    def __init__(self, code: int = int(Exit.OK), message: str = "") -> None:
        super().__init__(message)
        self.code = code


# --------------------------------------------------------------------------------- the session
def _run_session(
    out: Out,
    backend: Any,
    body: Callable[[Any], dict[str, Any] | None],
    *,
    command: str,
    readonly: bool = False,
    camera: bool = False,
) -> int:
    """Connect, run ``body(backend)``, then always leave the arm safe. Returns the exit code."""
    from caap.backend_real import HardwareError
    from caap.safety import SafetyTrip

    code = int(Exit.OK)
    fields: dict[str, Any] = {}
    rest = True
    try:
        if not readonly:
            out.say(
                "Connecting energises the servos: the arm stiffens and holds the pose it lies in. "
                "Keep a hand near it and one on the power switch."
            )
            out.say(ESTOP_TEXT)
        backend.connect(camera=camera, readonly=readonly)
        fields = body(backend) or {}
        code = int(fields.pop("exit_code", Exit.OK))
    except SafetyTrip as trip:
        code = trip.exit_code
        out.error(f"{trip}")
        rest = code == 130
    except KeyboardInterrupt:
        code = int(Exit.INTERRUPTED)
        out.warn("Ctrl-C: holding the pose.")
    except _Abort as stop:
        code = stop.code
        if str(stop):
            out.say(str(stop))
    except HardwareError as exc:
        code = exc.exit_code
        out.error(str(exc))
        rest = False
    except BaseException:
        _finish(out, backend, int(Exit.FAILED), rest=False, readonly=readonly)
        raise
    code = _finish(out, backend, code, rest=rest, readonly=readonly)
    out.result(command, code == int(Exit.OK), exit_code=code, **fields)
    return code


def _finish(out: Out, backend: Any, code: int, *, rest: bool, readonly: bool) -> int:
    """Leave the arm safe: hold after a stop, rest at reduced speed otherwise. Never drops the arm."""
    try:
        if readonly:
            backend.close()
        elif code == int(Exit.SAFETY):
            out.warn(
                "The arm is held where it stopped and its torque stays on. Cut the power at the switch "
                "to release it, or run `caap robot home` once the way is clear."
            )
            backend.close(rest=False)
        elif code == int(Exit.INTERRUPTED):
            out.warn("Holding, then returning to the rest pose at reduced speed (Ctrl-C again to just hold).")
            for step in (backend.hold, backend.clear_stop):  # hold first, then re-arm for the rest move
                try:
                    step()
                except Exception:
                    pass
            backend.close(rest=True)
        else:
            if rest and backend.connected:
                out.say("Returning to the rest pose (reduced speed). Esc or Space stops it.")
            backend.close(rest=rest)
    except KeyboardInterrupt:
        out.warn("Second Ctrl-C: the arm stays held where it is.")
        try:
            backend.close(rest=False)
        except BaseException:
            pass
        code = int(Exit.INTERRUPTED)
    note = getattr(backend, "close_note", None)
    if note:
        out.say(str(note))
    return code


REFUSE_TEXT = (
    "Refusing to move the arm: stdin is not a terminal and --yes was not passed. "
    "Only the operator runs this, from a terminal, with a hand on the e-stop."
)


def _moving_keyboard(out: Out, yes: bool) -> Any:
    """The keyboard of a command that MOVES the arm. Without a terminal to ask on, the command is
    refused (exit 3) before anything connects, unless --yes says the owner opts in explicitly."""
    kb = _keyboard()
    if not yes and not getattr(kb, "interactive", False):
        out.error(REFUSE_TEXT)
        raise typer.Exit(int(Exit.SAFETY))
    return kb


def _confirm(out: Out, kb: Keyboard, yes: bool, what: str) -> None:
    """Ask before moving. --yes skips the question; without a terminal the move is refused."""
    if yes:
        return
    if not kb.interactive:
        out.error(REFUSE_TEXT)
        raise typer.Exit(int(Exit.SAFETY))
    out.say(f"{what}  Press Enter to move, q to cancel.")
    while True:
        key = kb.read()
        if key == "\n":
            return
        if key in ("q", "Q"):
            raise _Abort(int(Exit.OK), "Cancelled: nothing moved.")


def _print_plan(out: Out, plan: dict[str, Any], title: str) -> None:
    out.table(
        title,
        ["Joint", "Now", "Target", "Change"],
        [[r["joint"], f"{r['from']:.1f}", f"{r['to']:.1f}", f"{r['delta']:+.1f}"] for r in plan["rows"]],
    )
    out.say(
        f"About {plan['duration_s']:.1f} s at speed scale {plan['speed_scale']:g} "
        f"(peak {plan['speed_scale'] * 120:.0f} deg/s on the fastest joint). {ESTOP_TEXT}"
    )


def _idle_poll(backend: Any) -> None:
    """While waiting for a key no ticks run, so look at the e-stop keys here too."""
    if backend.safety.poll_estop() >= 1:
        raise backend.safety.trip("E-STOP pressed: the pose is held", "estop")


def _tcp_cm(joints: Any) -> tuple[float, float, float] | None:
    """Forward kinematics of the jaw pocket in centimetres (x forward, y left, z up of the base), or
    None when caap.kinematics is not available or the joints are incomplete."""
    from caap.backend_real import tcp_pose

    try:
        tcp = tcp_pose({j: float(joints[j]) for j in JOINTS})
    except (KeyError, TypeError, ValueError):
        return None
    return None if tcp is None else (tcp[0] * 100.0, tcp[1] * 100.0, tcp[2] * 100.0)


def _tcp_line(joints: Any) -> str | None:
    """The line an operator can hold a ruler to."""
    cm = _tcp_cm(joints)
    if cm is None:
        return None
    return f"tcp x={cm[0]:.1f} y={cm[1]:.1f} z={cm[2]:.1f} cm (x forward, y left, z up of the base)"


def _check_speed(value: float | None) -> float | None:
    if value is not None and not (0.0 < value <= 1.0):
        raise typer.BadParameter("--speed-scale must be above 0 and at most 1.0")
    return value


# ---------------------------------------------------------------------------------------- status
@robot_app.command("status")
def robot_status(ctx: typer.Context) -> None:
    """Show joint angles, gripper opening, torque and servo errors. Read-only: nothing moves.

    Opens the serial port and reads registers. It never calls the adapter's connect(), so it does
    not configure the servos, does not change torque and writes no goal.
    """
    opts = get_opts(ctx)
    out = Out(opts)
    backend = _make_backend(opts, out)
    out.say("Read-only: opens the port and reads registers. Nothing will move and no torque changes.")

    def body(b: Any) -> dict[str, Any]:
        status = b.status()
        joints = status.get("joints", {})
        travel = status.get("travel_deg", {})
        temps = status.get("temperature_c", {})
        poses = b.poses
        out.table(
            f"Arm {b.cfg.robot_id} on {b.cfg.port}",
            ["Joint", "Angle", "Travel", "Temp C"],
            [
                [
                    j,
                    f"{joints[j]:.1f}" if j in joints else "?",
                    f"{travel[j][0]:.0f}..{travel[j][1]:.0f}" if j in travel else "?",
                    temps.get(j, "?"),
                ]
                for j in JOINTS
            ],
        )
        tcp_text = _tcp_line(joints)
        if tcp_text:
            out.say(tcp_text)
        torque = status.get("torque")
        torque_text = "unknown" if torque is None else ("on" if torque else "off (normal at rest: commands release the arm there)")
        out.say(
            f"torque: {torque_text}   holding: {status.get('holding')}   "
            f"bus call p50/p99: {status.get('bus_call', {}).get('p50_ms', '?')}/{status.get('bus_call', {}).get('p99_ms', '?')} ms"
        )
        taught = [n for n, p in poses.items() if p is not None]
        missing = [n for n, p in poses.items() if p is None]
        out.say(f"taught poses: {', '.join(taught) or 'none'}" + (f"   missing: {', '.join(missing)}" if missing else ""))
        out.say(f"rest pose: {'recorded' if b.cfg.rest_pose else 'NONE (the close will keep torque on)'}")
        out.say(f"perception: {status.get('perception')}")
        for tick_line in _tick_lines(status.get("tick") or {}):
            out.say(tick_line)
        for err in status["errors"]:
            out.error(err)
        if status["ok"]:
            out.say("Status OK.")
        tcp = _tcp_cm(joints)
        return {
            **{k: v for k, v in status.items() if k not in ("ok", "errors")},
            "errors": status["errors"],
            "tcp_cm": None if tcp is None else [round(v, 2) for v in tcp],
            "exit_code": 0 if status["ok"] else 1,
        }

    code = _run_session(out, backend, body, command="robot status", readonly=True)
    raise typer.Exit(code)


# ------------------------------------------------------------------------------------------ home
@robot_app.command("home")
def robot_home(
    ctx: typer.Context,
    speed_scale: Annotated[Optional[float], typer.Option("--speed-scale", help="1.0 = full speed. Default 0.5.")] = None,
    yes: Annotated[bool, typer.Option("--yes", "-y", help="Do not ask before moving.")] = False,
) -> None:
    """Move to the taught HOME pose at the reduced speed scale, then return to rest."""
    opts = get_opts(ctx)
    out = Out(opts)
    kb = _moving_keyboard(out, yes)
    backend = _make_backend(opts, out, speed_scale=_check_speed(speed_scale))
    if backend.poses.get("home") is None:
        out.error("HOME is not taught yet. Run: caap robot teach --name home")
        raise typer.Exit(int(Exit.USAGE))

    def body(b: Any) -> dict[str, Any]:
        target = b.poses["home"]
        plan = b.describe_move(target)
        _print_plan(out, plan, "Move to HOME")
        if plan["violations"]:
            for v in plan["violations"]:
                out.error(v)
            out.error("HOME lies outside the safe range: re-teach it away from the limits (caap robot teach --name home).")
            return {"exit_code": int(Exit.USAGE)}
        _confirm(out, kb, yes, "The arm will move to HOME.")
        final = b.move_joints(target)
        out.say("At HOME. " + ("Press Enter to return to rest." if kb.interactive and not yes else "Returning to rest."))
        if kb.interactive and not yes:
            while True:
                _idle_poll(b)
                if kb.read(0.1) == "\n":
                    break
        return {"joints": final, "target": target, "plan": plan["rows"]}

    code = _run_session(out, backend, body, command="robot home")
    raise typer.Exit(code)


# ------------------------------------------------------------------------------------------- jog
@robot_app.command("jog")
def robot_jog(
    ctx: typer.Context,
    joint: Annotated[str, typer.Option("--joint", help="Joint name, e.g. shoulder_pan.")],
    delta: Annotated[float, typer.Option("--delta", help="Degrees to move (gripper: units). One safe jog.")],
    speed_scale: Annotated[Optional[float], typer.Option("--speed-scale", help="1.0 = full speed. Default 0.5.")] = None,
    duration: Annotated[Optional[float], typer.Option("--duration", help="Take at least this many seconds (6 gives time to test the e-stop).")] = None,
    yes: Annotated[bool, typer.Option("--yes", "-y", help="Do not ask before moving.")] = False,
) -> None:
    """One safe jog of one joint with the e-stop armed, then back to rest."""
    opts = get_opts(ctx)
    out = Out(opts)
    kb = _moving_keyboard(out, yes)
    if joint not in JOINTS:
        out.error(f"unknown joint {joint!r}; use one of: {', '.join(JOINTS)}")
        raise typer.Exit(int(Exit.USAGE))
    limit = MAX_JOG_GRIPPER if joint == "gripper" else MAX_JOG_DEG
    if abs(delta) > limit or delta == 0:
        out.error(f"--delta must be non-zero and at most {limit:g} (one safe jog); got {delta:g}")
        raise typer.Exit(int(Exit.USAGE))
    if duration is not None and duration <= 0:
        raise typer.BadParameter("--duration must be above 0")
    backend = _make_backend(opts, out, speed_scale=_check_speed(speed_scale))

    def body(b: Any) -> dict[str, Any]:
        now = b.read_joints()
        target = dict(now, **{joint: now[joint] + delta})
        plan = b.describe_move(target)
        _print_plan(out, plan, f"Jog {joint} by {delta:+g}")
        if plan["violations"]:
            for v in plan["violations"]:
                out.error(v)
            return {"exit_code": int(Exit.USAGE)}
        _confirm(out, kb, yes, f"Only {joint} will move. Then the arm returns to rest.")
        after = b.move_joints(target, min_duration_s=duration or 1.0)
        out.say(f"{joint}: {now[joint]:.1f} -> {after[joint]:.1f}")
        b._sleep(0.5)  # a moment to look at it before the arm goes back to rest
        return {"joint": joint, "before": now[joint], "after": after[joint], "plan": plan["rows"]}

    code = _run_session(out, backend, body, command="robot jog")
    raise typer.Exit(code)


# ------------------------------------------------------------------------------------------ teach
@robot_app.command("teach")
def robot_teach(
    ctx: typer.Context,
    name: Annotated[str, typer.Option("--name", help="home | look | bowl | check")],
    speed_scale: Annotated[Optional[float], typer.Option("--speed-scale", help="Jog speed. Default 0.5.")] = None,
    yes: Annotated[bool, typer.Option("--yes", "-y", help="Let a script drive this (stdin is not a terminal). Only the owner opts in.")] = False,
) -> None:
    """Teach a pose by keyboard jog with torque ON: pick a joint, +/- to move, Enter saves it.

    The arm is never limped. Saved to config/poses.yaml as a named block, one value per joint. The
    arm returns to its rest pose when the command ends.
    """
    from caap.backend_real import POSE_NAMES, save_pose

    opts = get_opts(ctx)
    out = Out(opts)
    kb = _moving_keyboard(out, yes)
    if name not in POSE_NAMES:
        out.error(f"--name must be one of {', '.join(POSE_NAMES)}")
        raise typer.Exit(int(Exit.USAGE))
    backend = _make_backend(opts, out, speed_scale=_check_speed(speed_scale))
    out.say(f"Teaching {name.upper()}. The arm holds where it lies and moves only when you press a jog key.")
    out.say(TEACH_KEYS)

    def body(b: Any) -> dict[str, Any]:
        obs = _jog_session(out, kb, b)
        bad = b.safety.limit_violations(obs)
        path = save_pose(name, obs, b.cfg.config_dir)
        b.poses[name] = {j: round(obs[j], 3) for j in JOINTS}
        out.say(f"Saved {name.upper()} to {path}: " + ", ".join(f"{k} {obs[k]:.1f}" for k in JOINTS))
        tcp_text = _tcp_line(obs)
        if tcp_text:
            out.say(tcp_text)
        for v in bad:
            out.warn(f"{v}. Motions will be clamped; move away from the limit and save again.")
        tcp = _tcp_cm(obs)
        return {
            "pose": name,
            "joints": {j: round(obs[j], 1) for j in JOINTS},
            "tcp_cm": None if tcp is None else [round(v, 2) for v in tcp],
            "path": str(path),
            "warnings": bad,
        }

    code = _run_session(out, backend, body, command="robot teach")
    raise typer.Exit(code)


def _jog_session(
    out: Out,
    kb: Any,
    b: Any,
    *,
    check: Callable[[Arm], str | None] | None = None,
) -> Arm:
    """Keyboard jog with torque ON. Returns the joints when the operator presses Enter (a ``check``
    that returns a message asks for a second Enter), raises ``_Abort`` on q. Esc or Space is the
    e-stop and raises a SafetyTrip, here as everywhere."""
    state: dict[str, Any] = {"joint": 0, "step": 2.0, "warned": False}
    obs = b.read_joints()
    scale = min(b.speed_scale, 0.5)

    def line(prefix: str = "") -> None:
        j = JOINTS[state["joint"]]
        vals = "  ".join(f"{k[:5]} {obs[k]:6.1f}" for k in JOINTS)
        out.say(f"{prefix}[{state['joint'] + 1}:{j}  step {state['step']:g}]  {vals}")

    line("ready ")
    tcp_text = _tcp_line(obs)
    if tcp_text:
        out.say(tcp_text)
    while True:
        _idle_poll(b)
        key = kb.read(0.1)
        if key is None:
            continue
        if key != "\n":
            state["warned"] = False
        joint = JOINTS[state["joint"]]
        if key in "123456" and key != "":
            state["joint"] = int(key) - 1
            line()
        elif key in ("+", "=", "up", "right", "-", "_", "down", "left"):
            sign = 1.0 if key in ("+", "=", "up", "right") else -1.0
            step = state["step"] * (2.0 if joint == "gripper" else 1.0)
            target = dict(obs, **{joint: obs[joint] + sign * step})
            obs = b.move_joints(target, speed_scale=scale, min_duration_s=0.25, settle_s=0.2)
            if abs(obs[joint] - target[joint]) > 1.0:
                out.warn(
                    f"{joint} stopped at {obs[joint]:.1f}, not {target[joint]:.1f}: the safe limit "
                    "(5 deg inside the calibrated travel), or the servo is loaded"
                )
            line()
        elif key == "[":
            smaller = [s for s in JOG_STEPS if s < state["step"]]
            state["step"] = smaller[-1] if smaller else JOG_STEPS[0]
            line()
        elif key == "]":
            larger = [s for s in JOG_STEPS if s > state["step"]]
            state["step"] = larger[0] if larger else JOG_STEPS[-1]
            line()
        elif key in ("h", "l", "b", "c"):
            pose_name = {"h": "home", "l": "look", "b": "bowl", "c": "check"}[key]
            pose = b.poses.get(pose_name)
            if pose is None:
                out.warn(f"{pose_name.upper()} is not taught yet")
            else:
                plan = b.describe_move(pose)
                out.say(f"Going to {pose_name.upper()} (about {plan['duration_s']:.1f} s).")
                obs = b.move_joints(pose, speed_scale=scale)
                line()
        elif key == "p":
            obs = b.read_joints()
            line()
            tcp_text = _tcp_line(obs)
            if tcp_text:
                out.say(tcp_text)
        elif key == "?":
            out.say(TEACH_KEYS)
        elif key == "\n":
            obs = b.read_joints()
            message = check(obs) if check is not None else None
            if message and not state["warned"]:
                state["warned"] = True
                out.warn(f"{message} Press Enter again to record it anyway, or keep jogging.")
                continue
            return obs
        elif key in ("q", "Q"):
            raise _Abort(int(Exit.OK), "Quit without saving.")


# -------------------------------------------------------------------------------------- calib fixed
FIXED_TEXT = (
    "Teaching the FIXED cube spot (no vision). Put the cube on the taped spot, then jog the open jaws\n"
    "down until the cube sits in the middle between them (jaw tips at the cube's height). Press Enter:\n"
    "the position of the jaw pocket from forward kinematics becomes the spot. Tip: press l to go to the\n"
    "LOOK pose first, then jog down and in."
)


@calib_app.command("fixed")
def calib_fixed(
    ctx: typer.Context,
    speed_scale: Annotated[Optional[float], typer.Option("--speed-scale", help="Jog speed. Default 0.5.")] = None,
    yes: Annotated[bool, typer.Option("--yes", "-y", help="Let a script drive this (stdin is not a terminal). Only the owner opts in.")] = False,
) -> None:
    """Teach ONE cube spot without vision: jog the jaws onto the cube, Enter records its xy.

    Writes `fixed_cube_xy` (forward kinematics of the jaw pocket, metres), `fixed_cube_yaw_deg: 0`
    and the taught joints into config/camera.yaml. Until `calib spots` exists, detect_cube() at the
    LOOK pose returns this spot (confidence 0.5) and `robot status` says "fixed spot (no vision)".
    """
    from caap.backend_real import save_yaml_keys, tcp_pose

    opts = get_opts(ctx)
    out = Out(opts)
    kb = _moving_keyboard(out, yes)
    backend = _make_backend(opts, out, speed_scale=_check_speed(speed_scale))
    out.say(FIXED_TEXT)
    out.say(TEACH_KEYS)

    def too_high(joints: Arm) -> str | None:
        tcp = tcp_pose(joints)
        if tcp is not None and tcp[2] > MAX_CUBE_TCP_Z_M:
            return (
                f"The jaw pocket is {tcp[2] * 100:.0f} cm above the table; at the cube it should be "
                "about 1.5 cm."
            )
        return None

    def body(b: Any) -> dict[str, Any]:
        if b.poses.get("look") is None:
            out.warn("LOOK is not taught yet: detect_cube() only works at the LOOK pose (caap robot teach --name look).")
        joints = _jog_session(out, kb, b, check=too_high)
        tcp = tcp_pose(joints)
        if tcp is not None:
            x, y, z = tcp[0], tcp[1], tcp[2]
            out.say(f"Forward kinematics: jaw pocket at x {x:.4f} m, y {y:.4f} m, height {z:.4f} m.")
        else:
            out.warn("caap.kinematics is not available: measure the cube centre with a ruler instead.")
            x, y = _ask_ruler_xy(out, kb)
            z = None
        path = save_yaml_keys(
            b.cfg.config_dir / "camera.yaml",
            {
                "fixed_cube_xy": [round(x, 4), round(y, 4)],
                "fixed_cube_yaw_deg": 0.0,
                "fixed_cube_z_m": None if z is None else round(z, 4),
                "fixed_cube_joints": {j: round(joints[j], 2) for j in JOINTS},
            },
        )
        b.reload_calibration()
        out.say(f"Saved fixed_cube_xy = [{x:.4f}, {y:.4f}] to {path}.")
        out.say(f"Perception is now: {b.perception_text()}.")
        return {"fixed_cube_xy": [round(x, 4), round(y, 4)], "z_m": z, "path": str(path)}

    code = _run_session(out, backend, body, command="calib fixed")
    raise typer.Exit(code)


MAX_CUBE_TCP_Z_M = 0.05


def _ask_ruler_xy(out: Out, kb: Any) -> tuple[float, float]:
    """Typed fallback when forward kinematics is missing: x and y in cm from the arm base."""
    for _ in range(3):
        text = kb.read_line("cube centre in cm from the arm base, forward then left (for example 21.5 4.0): ")
        try:
            fx, fy = (float(v) / 100.0 for v in text.replace(",", " ").split())
        except ValueError:
            out.warn("type two numbers, forward and left, in cm")
            continue
        if abs(fx) > 1.0 or abs(fy) > 1.0:
            out.warn("that is more than a metre from the base: type centimetres")
            continue
        return fx, fy
    raise _Abort(int(Exit.USAGE), "No usable position typed: nothing saved.")


@robot_app.command("freedrive", hidden=True)
def robot_freedrive(
    ctx: typer.Context,
    name: Annotated[str, typer.Option("--name", help="Use `caap robot teach --name NAME`.")] = "",
) -> None:
    """Gone: the arm is never limped. Use `caap robot teach`."""
    Out(get_opts(ctx)).error(
        "freedrive is gone: the arm is never put limp away from its rest pose. "
        f"Use: caap robot teach --name {name or 'home|look|bowl|check'}"
    )
    raise typer.Exit(int(Exit.USAGE))


# -------------------------------------------------------------------------- later milestones (stubs)
LOOK_SETTLE_S = 0.4
"""Seconds the image gets to settle after the arm arrives (the same as Skills.look())."""


def _tick_lines(tick: dict[str, Any]) -> list[str]:
    """Text for `robot status`: the control tick and the bus timing, because the simulation policies
    assume dt = 0.02 s and a slower bus stretches every motion."""
    if not tick:
        return []
    dt = float(tick.get("dt_s", 0.02))
    stretch = dt / 0.02
    where = (
        f"measured: send + read p50 {tick.get('send_plus_read_p50_ms')} ms, p90 {tick.get('send_plus_read_p90_ms')} ms"
        if tick.get("measured")
        else f"estimated from {tick.get('samples')} read-only cycles (a tick is two reads and a write): "
        f"{tick.get('estimated_tick_ms')} ms"
    )
    lines = [
        f"bus: one position read p50 {tick.get('read_p50_ms', '?')} ms, p90 {tick.get('read_p90_ms', '?')} ms",
        f"control tick {where} -> dt = {dt * 1000:.0f} ms "
        + ("(50 Hz reachable)" if tick.get("nominal_hz_reached") else f"(NOT 50 Hz: motions take about {stretch:.1f}x as long as the simulation assumes)"),
    ]
    if not tick.get("measured"):
        lines.append("The real tick is measured with hold sends at the start of every control command (jog, home, teach).")
    return lines


@robot_app.command("look")
def robot_look(
    ctx: typer.Context,
    annotate: Annotated[
        bool,
        typer.Option(
            "--annotate",
            help="Also save a copy with what the detector sees drawn on it: the spawn region, the detected "
            "cube, the bowl region and the pixels that changed in it.",
        ),
    ] = False,
    pose: Annotated[str, typer.Option("--pose", help="look (default) or check: the pose to take the picture from.")] = "look",
    speed_scale: Annotated[Optional[float], typer.Option("--speed-scale", help="1.0 = full speed. Default 0.5.")] = None,
    yes: Annotated[bool, typer.Option("--yes", "-y", help="Do not ask before moving.")] = False,
) -> None:
    """Move to the taught LOOK pose, save one camera frame under runs/ and say how bright it is.

    A black frame (mean brightness under 8 of 255) means a wrong camera index (CAAP_CAMERA), a lens
    cap or a camera that is still starting: the command then exits 1. `--annotate` saves a second
    image, `<pose>-<stamp>-annotated.jpg`, with the detector's view drawn on it.
    """
    from datetime import datetime

    from caap import paths
    from caap.perception import annotate_check, annotate_look, frame_stats, save_image

    opts = get_opts(ctx)
    out = Out(opts)
    kb = _moving_keyboard(out, yes)
    if pose not in ("look", "check"):
        out.error("--pose must be look or check")
        raise typer.Exit(int(Exit.USAGE))
    label = pose.upper()
    backend = _make_backend(opts, out, speed_scale=_check_speed(speed_scale))
    if backend.poses.get(pose) is None:
        out.error(f"{label} is not taught yet. Run: caap robot teach --name {pose}")
        raise typer.Exit(int(Exit.USAGE))

    def body(b: Any) -> dict[str, Any]:
        target = b.poses[pose]
        plan = b.describe_move(target)
        _print_plan(out, plan, f"Move to {label}")
        if plan["violations"]:
            for v in plan["violations"]:
                out.error(v)
            out.error(f"{label} lies outside the safe range: re-teach it away from the limits (caap robot teach --name {pose}).")
            return {"exit_code": int(Exit.USAGE)}
        _confirm(out, kb, yes, f"The arm will move to {label} and take one picture.")
        b.move_joints(target)
        frame = b.capture_fresh(settle_s=LOOK_SETTLE_S)
        if frame is None:
            out.error(
                f"The camera gave no fresh frame ({b.camera_error or 'no camera'}). Check the USB cable and "
                "CAAP_CAMERA (the index in Device Manager > Cameras); no other program may hold the camera."
            )
            return {"exit_code": int(Exit.HARDWARE)}
        stats = frame_stats(frame)
        stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
        frames_dir = paths.runs_dir() / "frames"
        path = save_image(frames_dir / f"{pose}-{stamp}.jpg", frame)
        out.say(
            f"Saved {path}: {stats.width}x{stats.height}, mean brightness {stats.mean:.0f} of 255 "
            f"(spread {stats.std:.0f}, 99th percentile {stats.peak:.0f})."
        )
        fields: dict[str, Any] = {
            "path": str(path),
            "pose": pose,
            "width": stats.width,
            "height": stats.height,
            "mean": stats.mean,
            "std": stats.std,
            "black": stats.black,
        }
        if annotate:
            per = b.perception()
            if pose == "look":
                fixed = b.fixed_spot()
                image, info = annotate_look(
                    frame,
                    per,
                    mode_text=b.perception_text(),
                    why=b.perception_why(),
                    fixed_xy=None if fixed is None else (fixed.x, fixed.y),
                )
            else:
                image, info = annotate_check(frame, per)
            annotated = save_image(frames_dir / f"{pose}-{stamp}-annotated.jpg", image)
            for line in info["lines"]:
                out.say(line)
            out.say(f"Saved {annotated}: yellow = spawn region, cyan = bowl region, green = the cube the detector found, red = changed pixels.")
            fields.update(annotated=str(annotated), detector=info)
        if stats.black:
            out.error(
                "BLACK FRAME: wrong camera index (set CAAP_CAMERA), a lens cap, or the camera is still starting. "
                "Run it again; if it stays black, `lerobot-find-cameras opencv` shows which index is which."
            )
            fields["exit_code"] = int(Exit.FAILED)
        else:
            out.say("Open the image and check that the spawn box and the bowl are in view.")
        return fields

    code = _run_session(out, backend, body, command="robot look", camera=True)
    raise typer.Exit(code)


# ---------------------------------------------------------------------------------------- calib bg
BG_FRAMES = 5
BG_DIR = "calib"


def _parse_rect(text: str) -> list[int]:
    try:
        u0, v0, u1, v1 = (int(float(v)) for v in text.replace(";", ",").split(","))
    except ValueError:
        raise typer.BadParameter("give four pixel numbers: u0,v0,u1,v1") from None
    if not (u0 < u1 and v0 < v1 and min(u0, v0) >= 0):
        raise typer.BadParameter("the rectangle needs u0 < u1, v0 < v1 and no negative numbers")
    return [u0, v0, u1, v1]


@calib_app.command("bg")
def calib_bg(
    ctx: typer.Context,
    bowl: Annotated[
        bool,
        typer.Option("--bowl/--no-bowl", help="Also store the empty bowl at the CHECK pose (the bowl check needs it)."),
    ] = True,
    bowl_roi: Annotated[
        Optional[str],
        typer.Option("--bowl-roi", help="Bowl rectangle in pixels at the CHECK pose, u0,v0,u1,v1. Default: the middle 70 percent."),
    ] = None,
    reset_roi: Annotated[bool, typer.Option("--reset-roi", help="Overwrite the spawn region of interest in camera.yaml.")] = False,
    speed_scale: Annotated[Optional[float], typer.Option("--speed-scale", help="1.0 = full speed. Default 0.5.")] = None,
    yes: Annotated[bool, typer.Option("--yes", "-y", help="Do not ask before moving.")] = False,
) -> None:
    """Store the empty table at LOOK (and the empty bowl at CHECK): the reference for the detector.

    The table must be EMPTY: no cube, an empty bowl, nothing of yours in view, the gripper open as
    taught. Takes 5 pictures at each pose and keeps their per-pixel median. Writes `background`,
    `roi`, `bowl_background` and `bowl_roi` into config/camera.yaml and the images into config/calib/.
    """
    from caap.backend_real import save_yaml_keys
    from caap.perception import DetectorParams, default_bowl_polygon, default_roi, frame_stats, median_frame, save_image

    opts = get_opts(ctx)
    out = Out(opts)
    kb = _moving_keyboard(out, yes)
    rect = _parse_rect(bowl_roi) if bowl_roi else None
    backend = _make_backend(opts, out, speed_scale=_check_speed(speed_scale))
    if backend.poses.get("look") is None:
        out.error("LOOK is not taught yet. Run: caap robot teach --name look")
        raise typer.Exit(int(Exit.USAGE))
    out.say(
        "The table must be EMPTY: take the cube away, empty the bowl, keep your hands and tools out of view. "
        "The gripper stays open as taught."
    )

    def take(b: Any, label: str) -> Any:
        frames = []
        for i in range(BG_FRAMES):
            frame = b.capture_fresh(settle_s=LOOK_SETTLE_S if i == 0 else 0.15)
            if frame is None:
                raise _CameraGone(f"the camera gave no fresh frame ({b.camera_error or 'stale'}) at {label}")
            frames.append(frame)
        image = median_frame(frames)
        stats = frame_stats(image)
        if stats.black:
            raise _CameraGone(f"the {label} frame is black (wrong CAAP_CAMERA index, a lens cap, or the camera is starting)")
        return image, stats

    def body(b: Any) -> dict[str, Any]:
        look = b.poses["look"]
        plan = b.describe_move(look)
        _print_plan(out, plan, "Move to LOOK")
        if plan["violations"]:
            for v in plan["violations"]:
                out.error(v)
            return {"exit_code": int(Exit.USAGE)}
        _confirm(out, kb, yes, "The arm will move to LOOK and take 5 pictures of the EMPTY table.")
        b.move_joints(look)
        try:
            image, stats = take(b, "LOOK")
        except _CameraGone as exc:
            out.error(str(exc))
            return {"exit_code": int(Exit.HARDWARE)}
        calib_dir = b.cfg.config_dir / BG_DIR
        save_image(calib_dir / "background.png", image)
        keys: dict[str, Any] = {"background": f"{BG_DIR}/background.png"}
        if reset_roi or not b.cfg.camera.get("roi"):
            keys["roi"] = default_roi(stats.width, stats.height)
        out.say(
            f"Stored the empty table: {stats.width}x{stats.height}, mean brightness {stats.mean:.0f}, "
            f"region of interest {keys.get('roi', b.cfg.camera.get('roi'))}."
        )
        fields: dict[str, Any] = {"background": str(calib_dir / "background.png"), "width": stats.width, "height": stats.height}
        if bowl:
            if b.poses.get("check") is None:
                out.warn("CHECK is not taught: no empty-bowl frame. Run `caap robot teach --name check`, then `caap calib bg` again.")
            else:
                check_plan = b.describe_move(b.poses["check"])
                if check_plan["violations"]:
                    for v in check_plan["violations"]:
                        out.error(v)
                    return {"exit_code": int(Exit.USAGE)}
                out.say("Now the CHECK pose: the bowl must be EMPTY.")
                b.move_joints(b.poses["check"])
                try:
                    bowl_image, bowl_stats = take(b, "CHECK")
                except _CameraGone as exc:
                    out.error(str(exc))
                    return {"exit_code": int(Exit.HARDWARE)}
                save_image(calib_dir / "bowl_empty.png", bowl_image)
                polygon = (
                    [[rect[0], rect[1]], [rect[2], rect[1]], [rect[2], rect[3]], [rect[0], rect[3]]]
                    if rect
                    else default_bowl_polygon(bowl_stats.width, bowl_stats.height)
                )
                keys["bowl_background"] = f"{BG_DIR}/bowl_empty.png"
                keys["bowl_roi"] = polygon
                keys["bowl_min_fraction"] = float(b.cfg.camera.get("bowl_min_fraction") or DetectorParams().bowl_min_fraction)
                out.say(
                    f"Stored the empty bowl: bowl region {polygon[0]} to {polygon[2]}; a cube is a change covering "
                    f"{keys['bowl_min_fraction'] * 100:.1f} percent of it (edit bowl_roi and bowl_min_fraction in camera.yaml)."
                )
                fields["bowl_background"] = str(calib_dir / "bowl_empty.png")
        path = save_yaml_keys(b.cfg.config_dir / "camera.yaml", keys)
        b.reload_calibration()
        out.say(f"Saved to {path}.")
        out.say(f"Perception: {b.perception_text()} ({b.perception_why()}).")
        out.say(f"Bowl check: {b.bowl_check_text()}.")
        return {**fields, "perception": b.perception_text(), "bowl_check": b.bowl_check_text(), "path": str(path)}

    code = _run_session(out, backend, body, command="calib bg", camera=True)
    raise typer.Exit(code)


class _CameraGone(Exception):
    """The camera gave nothing usable during a calibration."""


# ------------------------------------------------------------------------------------- calib spots
SPOTS_TEXT = (
    "Calibrating pixel -> table with taped spots. For each spot: (1) put the cube on a taped spot and\n"
    "keep your hands clear: the arm is at LOOK and the camera finds the cube; (2) jog the OPEN jaws onto\n"
    "the cube with the teach keys (torque stays on) and press Enter. Spread the spots over the whole\n"
    "spawn box: the four corners and one off the middle, never three in a line. Do not push the cube\n"
    "while the jaws go round it."
)


@calib_app.command("spots")
def calib_spots(
    ctx: typer.Context,
    spots: Annotated[int, typer.Option("--spots", min=5, max=8, help="How many spots (5 to 8). Default 5.")] = 5,
    model: Annotated[str, typer.Option("--model", help="affine (default, needs 5 spots) or homography (needs 6 or more).")] = "affine",
    speed_scale: Annotated[Optional[float], typer.Option("--speed-scale", help="Jog speed. Default 0.5.")] = None,
    yes: Annotated[bool, typer.Option("--yes", "-y", help="Let a script drive this (stdin is not a terminal). Only the owner opts in.")] = False,
) -> None:
    """Fit pixel -> table from the cube at 5 taped spots; refuse to save above 8 mm leave-one-out error.

    The operator puts the cube on a spot, the detector finds its pixel at LOOK, the operator jogs the
    open jaws onto the cube and the forward kinematics xy of the jaw pocket is the table position
    (typed ruler xy if kinematics is missing). The map is stored as `homography` (3x3; an affine
    map has the last row 0 0 1) with the error report in config/camera.yaml. Needs `calib bg` first.
    """
    from datetime import datetime

    from caap.backend_real import save_yaml_keys
    from caap.perception import MAX_LOO_MM, MIN_SPOTS, MIN_TRIANGLE_MM2, fit_map, table_to_pixel

    opts = get_opts(ctx)
    out = Out(opts)
    kb = _moving_keyboard(out, yes)
    if model not in MIN_SPOTS:
        out.error(f"--model must be one of {', '.join(MIN_SPOTS)}")
        raise typer.Exit(int(Exit.USAGE))
    if spots < MIN_SPOTS[model]:
        out.error(f"the {model} map needs at least {MIN_SPOTS[model]} spots: use --spots {MIN_SPOTS[model]}")
        raise typer.Exit(int(Exit.USAGE))
    backend = _make_backend(opts, out, speed_scale=_check_speed(speed_scale))
    if backend.poses.get("look") is None:
        out.error("LOOK is not taught yet. Run: caap robot teach --name look")
        raise typer.Exit(int(Exit.USAGE))
    if not backend.perception().has_background:
        out.error("There is no empty-table frame yet. Run: caap calib bg")
        raise typer.Exit(int(Exit.USAGE))
    out.say(SPOTS_TEXT)
    out.say(TEACH_KEYS)

    def body(b: Any) -> dict[str, Any]:
        look = b.poses["look"]
        per = b.perception()
        records: list[dict[str, Any]] = []
        size: tuple[int, int] | None = None
        for i in range(1, spots + 1):
            b.move_joints(look)
            out.say(f"Spot {i} of {spots}: put the cube on a taped spot, hands clear, then press Enter (q stops).")
            _wait_enter(b, kb, "Stopped: nothing saved.")
            blob = None
            for _attempt in range(3):
                frame = b.capture_fresh(settle_s=LOOK_SETTLE_S)
                if frame is None:
                    out.error(f"The camera gave no fresh frame ({b.camera_error or 'stale'}).")
                    return {"exit_code": int(Exit.HARDWARE)}
                size = (frame.shape[1], frame.shape[0])
                try:
                    blob = per.find_blob(frame)
                except ValueError as exc:
                    out.error(str(exc))
                    return {"exit_code": int(Exit.USAGE)}
                if blob is not None:
                    break
                out.warn("No cube found in the region of interest. Check that it is on the table inside the camera's view.")
                if _attempt < 2:
                    _wait_enter(b, kb, "Stopped: nothing saved.")
            if blob is None:
                out.error("Still no cube found. Check `caap robot look`, the region of interest (roi in camera.yaml) and the lighting.")
                return {"exit_code": int(Exit.FAILED)}
            out.say(f"The camera sees the cube at pixel ({blob.u:.0f}, {blob.v:.0f}), {blob.area_px:.0f} px.")
            out.say("Now jog the open jaws onto the cube and press Enter.")
            joints = _jog_session(out, kb, b, check=_cube_height_check)
            x, y, z = _tcp_xy(out, kb, joints)
            records.append({"px": [round(blob.u, 2), round(blob.v, 2)], "xy": [round(x, 5), round(y, 5)], "z_m": z})
            out.say(f"Spot {i}: pixel ({blob.u:.0f}, {blob.v:.0f}) <-> table ({x:.4f}, {y:.4f}) m.")

        fit = fit_map([r["px"] for r in records], [r["xy"] for r in records], model, size)
        out.table(
            f"{fit.model} map from {len(records)} spots",
            ["Spot", "Pixel", "Table x, y (m)", "Fit mm", "Leave-one-out mm"],
            [
                [
                    i + 1,
                    f"{r['px'][0]:.0f}, {r['px'][1]:.0f}",
                    f"{r['xy'][0]:.4f}, {r['xy'][1]:.4f}",
                    f"{fit.in_sample_mm[i]:.1f}",
                    f"{fit.loo_mm[i]:.1f}",
                ]
                for i, r in enumerate(records)
            ],
        )
        out.say(f"Leave-one-out error: mean {fit.loo_mean_mm:.1f} mm, worst {fit.loo_max_mm:.1f} mm (limit {MAX_LOO_MM:g} mm).")
        if fit.min_triangle_mm2 < MIN_TRIANGLE_MM2:
            a, c, d = (k + 1 for k in fit.triangle)
            out.warn(f"Spots {a}, {c} and {d} are nearly in a line: spread the spots over the whole box.")
        if fit.hull_frac and fit.hull_frac < 0.05:
            out.warn("The spots cover a small part of the image: spread them out.")
        result = {"saved": False, **fit.to_dict(), "spots_detail": records}
        if fit.loo_max_mm > MAX_LOO_MM:
            out.error(
                f"REFUSED: the worst leave-one-out error is {fit.loo_max_mm:.1f} mm, above {MAX_LOO_MM:g} mm; nothing was saved. "
                f"Spot {fit.worst + 1} is the likeliest culprit (jaws not on the cube, or the cube was pushed). "
                "Run `caap calib spots` again."
            )
            return {**result, "exit_code": int(Exit.FAILED)}
        keys: dict[str, Any] = {
            "homography": [[round(float(v), 10) for v in row] for row in fit.H],
            "calibration": {**fit.to_dict(), "date": datetime.now().strftime("%Y-%m-%d %H:%M")},
            "spots": [{**r, "loo_mm": round(fit.loo_mm[i], 2)} for i, r in enumerate(records)],
        }
        scene = (b.cfg.task.get("scene") or {})
        region = scene.get("spawn_region")
        if region and size and not b.cfg.camera.get("roi_locked"):
            roi = _roi_from_spawn(fit.H, region, size, table_to_pixel)
            if roi is not None:
                keys["roi"] = roi
                out.say(f"Region of interest set to {roi}: the spawn box plus 3 cm (edit roi in camera.yaml to change it).")
        path = save_yaml_keys(b.cfg.config_dir / "camera.yaml", keys)
        b.reload_calibration()
        out.say(f"Saved the map to {path}.")
        out.say(f"Perception: {b.perception_text()} ({b.perception_why()}).")
        return {**result, "saved": True, "path": str(path)}

    code = _run_session(out, backend, body, command="calib spots", camera=True)
    raise typer.Exit(code)


def _cube_height_check(joints: Arm) -> str | None:
    from caap.backend_real import tcp_pose

    tcp = tcp_pose(joints)
    if tcp is not None and tcp[2] > MAX_CUBE_TCP_Z_M:
        return f"The jaw pocket is {tcp[2] * 100:.0f} cm above the table; at the cube it should be about 1.5 cm."
    return None


def _tcp_xy(out: Out, kb: Any, joints: Arm) -> tuple[float, float, float | None]:
    """The jaw pocket's table position from forward kinematics, or typed from a ruler without it."""
    from caap.backend_real import tcp_pose

    tcp = tcp_pose(joints)
    if tcp is not None:
        out.say(f"Forward kinematics: jaw pocket at x {tcp[0]:.4f} m, y {tcp[1]:.4f} m, height {tcp[2]:.4f} m.")
        return tcp[0], tcp[1], tcp[2]
    out.warn("caap.kinematics is not available: measure the cube centre with a ruler instead.")
    x, y = _ask_ruler_xy(out, kb)
    return x, y, None


def _wait_enter(b: Any, kb: Any, stop_text: str) -> None:
    """Wait for Enter (q stops the command, Esc or Space is the e-stop)."""
    while True:
        _idle_poll(b)
        key = kb.read(0.1)
        if key == "\n":
            return
        if key in ("q", "Q"):
            raise _Abort(int(Exit.OK), stop_text)


def _roi_from_spawn(H: Any, region: Any, size: tuple[int, int], table_to_pixel: Any, margin_m: float = 0.03) -> list[int] | None:
    """The spawn box plus a margin as a pixel rectangle clipped to the image, or None if it is silly."""
    try:
        xmin, xmax, ymin, ymax = (float(v) for v in region)
    except (TypeError, ValueError):
        return None
    corners = [
        table_to_pixel(H, x, y)
        for x in (xmin - margin_m, xmax + margin_m)
        for y in (ymin - margin_m, ymax + margin_m)
    ]
    us, vs = [c[0] for c in corners], [c[1] for c in corners]
    u0, v0 = max(0, int(min(us))), max(0, int(min(vs)))
    u1, v1 = min(size[0], int(max(us)) + 1), min(size[1], int(max(vs)) + 1)
    if u1 - u0 < 0.1 * size[0] or v1 - v0 < 0.1 * size[1]:
        return None
    return [u0, v0, u1, v1]


@real_app.command("run")
def real_run(
    ctx: typer.Context,
    policy: Annotated[Path, typer.Argument(help="Policy file validated in sim.")],
    trials: Annotated[int, typer.Option("--trials")] = 1,
    speed_scale: Annotated[
        Optional[float], typer.Option("--speed-scale", help="1.0 = full speed.")
    ] = None,
) -> None:
    """Run a sim-validated policy on the arm. Refuses an unvalidated hash (exit 3)."""
    not_built(ctx, "real run", "S3 robot: after the first-contact milestone")


def register(app: typer.Typer) -> None:
    app.add_typer(robot_app, name="robot", rich_help_panel="Robot")
    app.add_typer(calib_app, name="calib", rich_help_panel="Robot")
    app.add_typer(real_app, name="real", rich_help_panel="Policy loop")
