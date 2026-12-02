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


def _confirm(out: Out, kb: Keyboard, yes: bool, what: str) -> None:
    """Ask before moving, unless --yes or there is no console to ask on."""
    if yes or not kb.interactive:
        return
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
        return {**{k: v for k, v in status.items() if k not in ("ok", "errors")}, "errors": status["errors"], "exit_code": 0 if status["ok"] else 1}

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
    kb = _keyboard()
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
    kb = _keyboard()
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
        _confirm(out, kb, yes, f"Only {joint} will move.")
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
) -> None:
    """Teach a pose by keyboard jog with torque ON: pick a joint, +/- to move, Enter saves it.

    The arm is never limped. Saved to config/poses.yaml as a named block, one value per joint. The
    arm returns to its rest pose when the command ends.
    """
    from caap.backend_real import POSE_NAMES, save_pose

    opts = get_opts(ctx)
    out = Out(opts)
    kb = _keyboard()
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
        for v in bad:
            out.warn(f"{v}. Motions will be clamped; move away from the limit and save again.")
        return {"pose": name, "joints": {j: round(obs[j], 1) for j in JOINTS}, "path": str(path), "warnings": bad}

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
) -> None:
    """Teach ONE cube spot without vision: jog the jaws onto the cube, Enter records its xy.

    Writes `fixed_cube_xy` (forward kinematics of the jaw pocket, metres), `fixed_cube_yaw_deg: 0`
    and the taught joints into config/camera.yaml. Until `calib spots` exists, detect_cube() at the
    LOOK pose returns this spot (confidence 0.5) and `robot status` says "fixed spot (no vision)".
    """
    from caap.backend_real import save_yaml_keys, tcp_pose

    opts = get_opts(ctx)
    out = Out(opts)
    kb = _keyboard()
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
    speed_scale: Annotated[Optional[float], typer.Option("--speed-scale", help="1.0 = full speed. Default 0.5.")] = None,
    yes: Annotated[bool, typer.Option("--yes", "-y", help="Do not ask before moving.")] = False,
) -> None:
    """Move to the taught LOOK pose, save one camera frame under runs/ and say how bright it is.

    A black frame (mean brightness under 8 of 255) means a wrong camera index (CAAP_CAMERA), a lens
    cap or a camera that is still starting: the command then exits 1.
    """
    from datetime import datetime

    from caap import paths
    from caap.perception import frame_stats, save_image

    opts = get_opts(ctx)
    out = Out(opts)
    kb = _keyboard()
    backend = _make_backend(opts, out, speed_scale=_check_speed(speed_scale))
    if backend.poses.get("look") is None:
        out.error("LOOK is not taught yet. Run: caap robot teach --name look")
        raise typer.Exit(int(Exit.USAGE))

    def body(b: Any) -> dict[str, Any]:
        target = b.poses["look"]
        plan = b.describe_move(target)
        _print_plan(out, plan, "Move to LOOK")
        if plan["violations"]:
            for v in plan["violations"]:
                out.error(v)
            out.error("LOOK lies outside the safe range: re-teach it away from the limits (caap robot teach --name look).")
            return {"exit_code": int(Exit.USAGE)}
        _confirm(out, kb, yes, "The arm will move to LOOK and take one picture.")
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
        path = save_image(paths.runs_dir() / "frames" / f"look-{stamp}.jpg", frame)
        out.say(
            f"Saved {path}: {stats.width}x{stats.height}, mean brightness {stats.mean:.0f} of 255 "
            f"(spread {stats.std:.0f}, 99th percentile {stats.peak:.0f})."
        )
        fields: dict[str, Any] = {
            "path": str(path),
            "width": stats.width,
            "height": stats.height,
            "mean": stats.mean,
            "std": stats.std,
            "black": stats.black,
        }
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


@calib_app.command("bg")
def calib_bg(ctx: typer.Context) -> None:
    """Store an empty-table frame at the LOOK pose for background subtraction."""
    not_built(ctx, "calib bg", "S3 robot: after the first-contact milestone")


@calib_app.command("spots")
def calib_spots(ctx: typer.Context) -> None:
    """Fit pixel -> table xy (a plain affine) from the cube at 3-4 taped spots."""
    not_built(ctx, "calib spots", "S3 robot: after the first-contact milestone")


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
