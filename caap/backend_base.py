"""The one interface between Skills and a robot, simulated or real."""

from __future__ import annotations

from typing import Any, Protocol, runtime_checkable

import numpy as np

from caap.types import Arm, Detection, SceneInfo


@runtime_checkable
class RobotBackend(Protocol):
    """Implemented by backend_sim.py (S2), backend_real.py (S3) and test fakes.

    All joint values are degrees (gripper 0 closed .. 100 open) in the order of caap.types.JOINTS.
    Backends must be safe to use from one thread only. The real backend is the only thing that
    may open the serial port or the camera, and only one process may do so at a time."""

    name: str  # "sim" | "real" | "fake"
    dt: float  # control tick in seconds (0.02 = 50 Hz)

    def reset(self, seed: int | None = None) -> SceneInfo:
        """Put the scene in a fresh state. Sim: randomise the cube from `seed`. Real: no-op that
        returns the configured scene (the operator resets the cube by hand)."""
        ...

    def get_joints(self) -> Arm: ...

    def set_joints(self, target: Arm) -> Arm:
        """Command one control tick and BLOCK until it has elapsed (real: sleep to the tick;
        sim: step the physics). Returns the observed joints afterwards. The real backend runs
        the safety layer here and raises caap.types.SafetyStop."""
        ...

    def now(self) -> float:
        """Backend clock in seconds (sim time or time.monotonic())."""
        ...

    def capture(self) -> np.ndarray | None:
        """Newest RGB frame as uint8 HxWx3, or None if there is no camera or the frame is stale."""
        ...

    def detect_cube(self) -> Detection | None:
        """Cube pose in the base frame. Only valid while the arm is at the LOOK pose."""
        ...

    def cube_in_bowl(self) -> bool: ...

    def is_holding(self) -> bool: ...

    def status(self) -> dict[str, Any]:
        """{"ok": bool, "errors": [str], "track_err_deg": float, ...}"""
        ...

    def close(self) -> None: ...
