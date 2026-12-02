"""The only API an LLM-written policy may call.

THE DOCSTRINGS IN THIS FILE ARE THE PROMPT: they are extracted by `skills_docs()` and shown to the
coder and to the live agent. Keep them short, precise and in the units below. Signatures are frozen;
S2 fills in the bodies (Skills runs inside the parent process; the sandbox proxies calls to it).

Units: metres, degrees, seconds. Base frame: x forward, y left, z up. The gripper is 0 (closed) to
100 (open). A policy file holds a PARAMS dict (numbers only) and `def run(s) -> str` that returns
"done" or "failed: <reason>"."""

from __future__ import annotations

import inspect
from typing import Any

from caap.types import PlanResult

WaypointT = tuple[float, float, float, float, float, int]
"""(x, y, z, yaw_deg, t_arrive_s, grip): t_arrive_s is cumulative from now; grip 0=open 1=closed."""

SKILL_NAMES: tuple[str, ...] = (
    "look",
    "detect_cube",
    "refine_cube",
    "bowl_pose",
    "tcp",
    "gripper",
    "plan",
    "execute",
    "move_to",
    "open_gripper",
    "close_gripper",
    "is_holding",
    "go_home",
    "cube_in_bowl",
    "status",
    "recover",
    "log",
    "mark",
)
"""Whitelist of methods the sandbox will forward from a policy to a Skills instance."""


class Skills:
    """Robot skills. All motions are validated and rate-limited; a refused motion never moves the arm."""

    # ---- sensing ---------------------------------------------------------------------------
    def look(self, duration: float = 1.0) -> bool:
        """Move to the taught LOOK pose (the camera looks down at the work area), let the image
        settle and detect the cube. Call this before detect_cube(). True if the cube was found."""
        raise NotImplementedError

    def detect_cube(self) -> tuple[float, float, float] | None:
        """(x, y, yaw_deg) of the cube from the last look(), or None. Never call it while moving."""
        raise NotImplementedError

    def refine_cube(self, hover_z: float = 0.05) -> tuple[float, float, float] | None:
        """Hover hover_z metres above the last detection, re-detect and correct x, y and yaw
        (closed loop). Returns the refined (x, y, yaw_deg) or None. Use it before grasping."""
        raise NotImplementedError

    def bowl_pose(self) -> tuple[float, float]:
        """(x, y) of the bowl centre. Fixed by configuration."""
        raise NotImplementedError

    def tcp(self) -> tuple[float, float, float, float]:
        """Current gripper tip pose (x, y, z, yaw_deg)."""
        raise NotImplementedError

    def gripper(self) -> float:
        """Current gripper opening, 0 closed to 100 open."""
        raise NotImplementedError

    # ---- motion: timed waypoints with minimum-jerk timing ----------------------------------
    def plan(self, waypoints: list[WaypointT]) -> PlanResult:
        """Validate a path WITHOUT moving. Each waypoint is (x, y, z, yaw_deg, t_arrive_s, grip);
        t_arrive_s is cumulative from now; grip 0=open, 1=closed. Check `.ok`. If refused, read
        `.reason` ('unreachable' | 'too_fast' | 'joint_limit' | 'workspace'), `.step` (waypoint
        index) and `.joint`, then repair: move the target, give it more time, or change the yaw."""
        raise NotImplementedError

    def execute(self, plan: PlanResult) -> bool:
        """Run a plan returned by plan(). True if it finished without a safety stop."""
        raise NotImplementedError

    # ---- assistive shortcuts -----------------------------------------------------------------
    def move_to(
        self, x: float, y: float, z: float, yaw_deg: float = 0.0, duration: float = 1.0
    ) -> bool:
        """plan() + execute() of one waypoint, keeping the gripper as it is. False if refused."""
        raise NotImplementedError

    def open_gripper(self, width: float = 100.0, duration: float = 0.3) -> None:
        """Open the gripper to `width` (0-100)."""
        raise NotImplementedError

    def close_gripper(self, force_pct: float = 60.0, duration: float = 0.4) -> float:
        """Close until contact or the force limit. Returns the final opening: a small value means
        the gripper closed on nothing."""
        raise NotImplementedError

    def is_holding(self) -> bool:
        """True if the gripper is closed on an object (opening above a minimum, arm not stalled)."""
        raise NotImplementedError

    def go_home(self, duration: float = 1.0) -> None:
        """Move to the taught HOME pose with the gripper open."""
        raise NotImplementedError

    # ---- checks, recovery, logging -----------------------------------------------------------
    def cube_in_bowl(self) -> bool:
        """True if the cube is inside the bowl. Moves to the bowl check pose if needed (about 1 s)."""
        raise NotImplementedError

    def status(self) -> dict[str, Any]:
        """{"ok": bool, "errors": [...]}. Call after a motion if something looks wrong."""
        raise NotImplementedError

    def recover(self) -> bool:
        """Hold, clear servo errors and re-home. Use once, then continue or fail."""
        raise NotImplementedError

    def log(self, msg: str) -> None:
        """Record a message in the run log."""
        raise NotImplementedError

    def mark(self, segment: str) -> None:
        """Mark the start of a segment: detect, approach, grasp, lift, transport, release, home."""
        raise NotImplementedError


def skills_docs() -> str:
    """Render the public API as text for prompts: one signature line plus the docstring each."""
    lines: list[str] = []
    for name in SKILL_NAMES:
        fn = getattr(Skills, name)
        sig = str(inspect.signature(fn)).replace("(self, ", "(").replace("(self)", "()")
        doc = inspect.getdoc(fn) or ""
        lines.append(f"s.{name}{sig}\n    " + doc.replace("\n", "\n    "))
    return "\n".join(lines)
