"""The tests never depend on what was taught, measured or calibrated at the arm on this machine, and they
never open a real camera or a real serial port.

`config/poses.yaml`, `camera.yaml`, `so101.yaml` and `task_pick_place.yaml` (and `config/calib/`) belong to
the operator and change during a session: poses, the taped cube spot, timeouts, the size of the real cube. The
tests run on a copy of `config/` in which those four files are the snapshots in `tests/operator_config/`: the
defaults, nothing taught, nothing calibrated. Everything else, models.yaml above all, is the live file.

This module is imported before any test module, so `caap.paths.config_dir()` already points at the copy."""

from __future__ import annotations

import atexit
import os
import shutil
import tempfile
from pathlib import Path

_TESTS = Path(__file__).resolve().parent
_COPY = Path(tempfile.mkdtemp(prefix="caap-test-config-"))
atexit.register(shutil.rmtree, _COPY, ignore_errors=True)

shutil.copytree(_TESTS.parent / "config", _COPY / "config", ignore=shutil.ignore_patterns("calib"))
for _snapshot in (_TESTS / "operator_config").glob("*.yaml"):
    shutil.copyfile(_snapshot, _COPY / "config" / _snapshot.name)
os.environ["CAAP_CONFIG_DIR"] = str(_COPY / "config")


# ------------------------------------------------------------------ no test may touch real hardware
def _no_hardware(what: str):  # type: ignore[no-untyped-def]
    def refuse(*args: object, **kwargs: object) -> None:
        raise OSError(f"a test tried to open {what}: use the fakes in tests/robot_fakes.py")

    return refuse


try:  # a test once switched on the webcam of the person at the laptop
    import cv2

    cv2.VideoCapture = _no_hardware("a real camera")  # type: ignore[assignment,misc]
except ImportError:
    pass
try:
    import serial

    serial.Serial.open = _no_hardware("a real serial port")  # type: ignore[method-assign]
except ImportError:
    pass
