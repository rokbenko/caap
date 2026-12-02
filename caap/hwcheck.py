"""Read-only hardware rows for `caap doctor` (group "Robot and camera").

Nothing here moves the arm, changes torque or connects the arm: it only looks. With ``touch=True``
(the default `caap doctor` uses) it also opens the serial port for an instant, to learn that no other
program holds it, and opens the camera for a second or two, to learn that it delivers a frame of the
expected size that is not black. With ``touch=False`` it reads files and the port list only.

Every probe can be replaced (``list_ports``, ``open_serial``, ``open_camera``) so the rows are tested
without a port or a camera.
"""

from __future__ import annotations

import json
import os
import threading
from importlib.metadata import PackageNotFoundError, version
from pathlib import Path
from typing import Any, Callable

from caap.types import JOINTS, CheckResult

GROUP = "Robot and camera"
CAMERA_OPEN_TIMEOUT_S = 25.0
SERIAL_BAUD = 1_000_000


def calibration_path(robot_id: str) -> Path:
    """Where LeRobot keeps the calibration of an SO follower (robots/so_follower/<id>.json)."""
    explicit = os.environ.get("HF_LEROBOT_CALIBRATION")
    if explicit:
        root = Path(explicit)
    else:
        home = os.environ.get("HF_LEROBOT_HOME")
        if home:
            base = Path(home)
        else:
            hf = Path(os.environ.get("HF_HOME") or Path(os.environ.get("XDG_CACHE_HOME") or Path.home() / ".cache") / "huggingface")
            base = hf / "lerobot"
        root = base / "calibration"
    return root / "robots" / "so_follower" / f"{robot_id}.json"


def _row(name: str, status: str, detail: str = "", hint: str = "") -> CheckResult:
    return CheckResult(group=GROUP, name=name, status=status, detail=detail, hint=hint)  # type: ignore[arg-type]


# ------------------------------------------------------------------------------- default probes
def _list_ports() -> list[tuple[str, str]]:
    from serial.tools import list_ports

    return [(p.device, p.description or "") for p in list_ports.comports()]


def _open_serial(port: str) -> None:
    """Open the port for an instant and close it: no read, no write. Raises if another program holds it."""
    import serial

    ser = serial.Serial()
    ser.port = port
    ser.baudrate = SERIAL_BAUD
    ser.timeout = 0.05
    ser.dtr = False
    ser.rts = False
    ser.open()
    ser.close()


def _open_camera(camera_url: str) -> dict[str, Any]:
    """Open the arm's webcam the way the adapter does, read a second of frames, close it. Returns
    ``{"frame": ndarray, "fps": float | None}``. Raises on any failure."""
    from quackd_lerobot.real import LeRobotReal, parse_camera_url

    spec = parse_camera_url(camera_url)
    camera = LeRobotReal(None)._build_camera(spec)
    try:
        camera.connect()
        import time

        first = camera.read_latest(max_age_ms=2000)
        stamps: list[float] = []
        end = time.perf_counter() + 1.0
        while time.perf_counter() < end:
            stamp = getattr(camera, "latest_timestamp", None)
            if stamp is not None and (not stamps or stamp != stamps[-1]):
                stamps.append(float(stamp))
            time.sleep(0.004)
        fps = (len(stamps) - 1) / (stamps[-1] - stamps[0]) if len(stamps) >= 3 and stamps[-1] > stamps[0] else None
        try:
            frame = camera.read_latest(max_age_ms=2000)
        except Exception:
            frame = first
        return {"frame": frame, "fps": fps}
    finally:
        try:
            camera.disconnect()
        except Exception:
            pass


def _with_timeout(fn: Callable[[], Any], timeout_s: float) -> Any:
    """Run ``fn`` in a daemon thread; a camera that hangs on open must not hang the doctor."""
    box: dict[str, Any] = {}

    def run() -> None:
        try:
            box["value"] = fn()
        except BaseException as exc:  # noqa: BLE001
            box["error"] = exc

    thread = threading.Thread(target=run, daemon=True, name="caap-hwcheck")
    thread.start()
    thread.join(timeout_s)
    if thread.is_alive():
        raise TimeoutError(f"did not finish within {timeout_s:g} s")
    if "error" in box:
        raise box["error"]
    return box.get("value")


# ------------------------------------------------------------------------------------------ rows
def check_hardware(
    touch: bool = True,
    *,
    config_dir: Path | None = None,
    list_ports: Callable[[], list[tuple[str, str]]] | None = None,
    open_serial: Callable[[str], None] | None = None,
    open_camera: Callable[[str], dict[str, Any]] | None = None,
) -> list[CheckResult]:
    """The rows. Never raises; a probe that crashes becomes a failing row."""
    rows: list[CheckResult] = []
    try:
        from caap.backend_real import POSE_NAMES, RealBackend, RealConfig, load_poses, read_registry, tcp_pose
    except Exception as exc:  # noqa: BLE001
        return [_row("Robot support", "fail", f"cannot import the real-arm code: {type(exc).__name__}: {exc}", "uv pip install -e .[real]")]
    cfg = RealConfig.load(config_dir)
    rows.append(_check_adapter())
    rows.append(_check_port(cfg, touch, list_ports or _list_ports, open_serial or _open_serial))
    rows.append(_check_registry(cfg, read_registry))
    rows.append(_check_calibration_file(cfg))
    poses = load_poses(cfg.config_dir)
    rows.append(_check_poses(poses, POSE_NAMES))
    rows.append(_check_kinematics(cfg, tcp_pose))
    rows.append(_check_camera(cfg, touch, open_camera or _open_camera))
    try:
        backend = RealBackend(config=cfg, use_windows_keys=False, install_sigint=False)
        rows.append(_check_perception(backend))
        rows.append(_check_bowl(backend))
    except Exception as exc:  # noqa: BLE001
        rows.append(_row("Perception", "fail", f"{type(exc).__name__}: {exc}", "Check config/camera.yaml"))
    return rows


def _check_adapter() -> CheckResult:
    from caap.backend_real import PINNED_ADAPTER

    try:
        have = version("quackd-lerobot")
    except PackageNotFoundError:
        return _row("quackd adapter", "fail", "quackd-lerobot is not installed", "uv pip install quackd-lerobot==" + PINNED_ADAPTER)
    if have != PINNED_ADAPTER:
        return _row(
            "quackd adapter",
            "warn",
            f"quackd-lerobot {have}; caap was written against {PINNED_ADAPTER} and uses its private per-tick calls",
            f"uv pip install quackd-lerobot=={PINNED_ADAPTER}",
        )
    return _row("quackd adapter", "pass", f"quackd-lerobot {have}")


def _check_port(
    cfg: Any,
    touch: bool,
    list_ports: Callable[[], list[tuple[str, str]]],
    open_serial: Callable[[str], None],
) -> CheckResult:
    if not cfg.port:
        return _row("Serial port", "fail", "no port configured", "Set CAAP_ROBOT_PORT (Device Manager > Ports), for example COM3")
    try:
        ports = list_ports()
    except Exception as exc:  # noqa: BLE001
        return _row("Serial port", "warn", f"cannot list ports: {type(exc).__name__}: {exc}", "uv pip install pyserial")
    found = {device.upper(): description for device, description in ports}
    if cfg.port.upper() not in found:
        present = ", ".join(sorted(found)) or "none"
        return _row(
            "Serial port",
            "fail",
            f"{cfg.port} ({cfg.port_source}) is not present; present: {present}",
            "Power and plug in the arm; the COM number changes on replug: update CAAP_ROBOT_PORT",
        )
    description = found[cfg.port.upper()]
    if not touch:
        return _row("Serial port", "pass", f"{cfg.port} present ({description or 'no description'}); not opened")
    try:
        open_serial(cfg.port)
    except Exception as exc:  # noqa: BLE001
        text = f"{type(exc).__name__}: {exc}"
        return _row(
            "Serial port",
            "warn",
            f"{cfg.port} is present but cannot be opened: {text}",
            "Another program holds it (quackd, LeRobot, another caap): close it or run scripts\\killpy.ps1",
        )
    return _row("Serial port", "pass", f"{cfg.port} present and free ({description or 'no description'})")


def _check_registry(cfg: Any, read_registry: Callable[[str], dict[str, Any]]) -> CheckResult:
    entry = read_registry(cfg.robot_id)
    if not entry:
        return _row(
            "Arm registry",
            "warn",
            f"no entry for {cfg.robot_id} in quackd's robots.json" + ("" if cfg.rest_pose else "; no rest pose recorded"),
            "Without a rest pose the arm is never let go of at the end of a command (torque stays on)",
        )
    if not entry.get("rest_pose") and not cfg.rest_pose:
        return _row("Arm registry", "warn", f"{cfg.robot_id} has no rest pose recorded", "quackd robot rest-pose")
    return _row("Arm registry", "pass", f"{cfg.robot_id} at {entry.get('address', cfg.port)}; rest pose recorded")


def _check_calibration_file(cfg: Any) -> CheckResult:
    path = calibration_path(cfg.robot_id)
    if not path.exists():
        return _row(
            "Calibration file",
            "fail",
            f"{path} does not exist",
            f"lerobot-calibrate --robot.type=so101_follower --robot.port={cfg.port or 'COMx'} --robot.id={cfg.robot_id}",
        )
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        missing = [j for j in JOINTS if j not in data]
    except (OSError, ValueError) as exc:
        return _row("Calibration file", "fail", f"{path} is unreadable: {exc}", "Calibrate the arm again with LeRobot")
    if missing:
        return _row("Calibration file", "fail", f"{path} lacks {', '.join(missing)}", "Calibrate the arm again with LeRobot")
    return _row("Calibration file", "pass", f"{cfg.robot_id}: {path.name} with all {len(JOINTS)} joints")


def _check_poses(poses: dict[str, Any], names: tuple[str, ...]) -> CheckResult:
    missing = [n for n in names if poses.get(n) is None]
    if missing:
        commands = "; ".join(f"caap robot teach --name {n}" for n in missing)
        return _row("Taught poses", "warn", f"missing: {', '.join(missing)}", commands)
    return _row("Taught poses", "pass", ", ".join(names))


def _check_kinematics(cfg: Any, tcp_pose: Callable[..., Any]) -> CheckResult:
    rest = cfg.rest_pose
    if not rest:
        tcp = tcp_pose({j: 0.0 for j in JOINTS})
        where = "the zero pose"
    else:
        tcp = tcp_pose(rest)
        where = "the rest pose"
    if tcp is None:
        return _row("Kinematics", "warn", "caap.kinematics cannot be imported", "calib fixed and calib spots then ask for ruler-measured positions")
    return _row("Kinematics", "pass", f"forward kinematics works: tcp x={tcp[0] * 100:.1f} y={tcp[1] * 100:.1f} z={tcp[2] * 100:.1f} cm at {where}")


def _check_camera(cfg: Any, touch: bool, open_camera: Callable[[str], dict[str, Any]]) -> CheckResult:
    from caap.perception import frame_stats

    want = (int(cfg.so101.get("camera", {}).get("width", 1280)), int(cfg.so101.get("camera", {}).get("height", 720)))
    if not touch:
        return _row("Camera", "warn", f"index {cfg.camera_index}: not opened (touch is off)", "caap robot look opens it and saves a frame")
    try:
        result = _with_timeout(lambda: open_camera(cfg.camera_url), CAMERA_OPEN_TIMEOUT_S)
    except TimeoutError as exc:
        return _row("Camera", "fail", f"index {cfg.camera_index} {exc}", "Close other programs using the camera; replug it")
    except Exception as exc:  # noqa: BLE001
        text = str(exc).strip().splitlines()[0] if str(exc).strip() else type(exc).__name__
        return _row(
            "Camera",
            "fail",
            f"index {cfg.camera_index} did not open: {text}",
            "Set CAAP_CAMERA (Device Manager > Cameras, or `lerobot-find-cameras opencv`); no other program may hold it",
        )
    frame = result.get("frame")
    if frame is None:
        return _row("Camera", "fail", f"index {cfg.camera_index} opened but gave no frame", "Replug the camera; try another USB port")
    stats = frame_stats(frame)
    fps = result.get("fps")
    note = f"{stats.width}x{stats.height}, mean brightness {stats.mean:.0f}" + (f", {fps:.0f} fps" if fps else "")
    if stats.black:
        return _row("Camera", "fail", f"index {cfg.camera_index}: BLACK frame ({note})", "Wrong CAAP_CAMERA index, a lens cap, or the camera is still starting")
    if (stats.width, stats.height) != want:
        return _row(
            "Camera",
            "warn",
            f"index {cfg.camera_index}: {note}; config asks for {want[0]}x{want[1]}",
            "The camera ignored the size; calib bg stores whatever size it gives, keep it the same afterwards",
        )
    if fps is not None and fps < 10:
        return _row("Camera", "warn", f"index {cfg.camera_index}: {note}", "A low frame rate usually means the camera fell back from MJPG; use a USB 3 port")
    return _row("Camera", "pass", f"index {cfg.camera_index}: {note}")


def _check_perception(backend: Any) -> CheckResult:
    mode = backend.perception_mode()
    text, why = backend.perception_text(), backend.perception_why()
    if mode == "vision":
        return _row("Perception", "pass", f"{text}: {why}")
    if mode == "fixed":
        return _row("Perception", "warn", f"{text}: {why}", "caap calib bg, then caap calib spots, for the camera detector")
    return _row("Perception", "warn", f"{text}: {why}", "caap calib fixed is the quickest way to a first pick and place")


def _check_bowl(backend: Any) -> CheckResult:
    if backend.perception().has_bowl:
        return _row("Bowl check", "pass", "empty-bowl frame stored: cube_in_bowl() looks at the bowl")
    return _row(
        "Bowl check",
        "warn",
        "no empty-bowl frame: cube_in_bowl() is inferred from the grip history",
        "caap calib bg stores the empty bowl at the CHECK pose",
    )
