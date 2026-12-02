"""Reachability sweep and default-pose search for the SO-101 model (offline tool, prints to stdout).

    python tools/reach.py                          # spawn-region and bowl reach for several pitches
    python tools/reach.py --tilt 0 15 --margin 5   # chosen pitches and joint-limit margin
    python tools/reach.py --poses                  # search the default LOOK and CHECK poses

"Top-down pitch" is the angle of the approach axis (wrist to fingertips) from straight down: 0 is
vertical, positive tilts the fingertips forward. Reachable means the damped-least-squares IK
converges to 1 mm with every joint inside its limit (minus the margin)."""

from __future__ import annotations

import argparse
import math
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import numpy as np  # noqa: E402

from caap.kinematics import ARM_JOINTS, Kinematics, default  # noqa: E402
from caap.skills import load_config  # noqa: E402

PAN_AXIS_X = 0.0388353  # the shoulder_pan axis sits this far in front of the base origin


def seeds_for(x: float, y: float, yaw_deg: float) -> list[np.ndarray]:
    pan = -math.degrees(math.atan2(y, x - PAN_AXIS_X))
    roll = yaw_deg + 93.2 + pan
    base = [
        (-15.0, 30.0, 75.0),
        (-45.0, 55.0, 80.0),
        (10.0, 0.0, 80.0),
        (-60.0, 60.0, 85.0),
        (30.0, -20.0, 75.0),
    ]
    return [np.array([pan, a, b, c, roll, 100.0]) for a, b, c in base]


def reachable(
    kin: Kinematics,
    limits: dict[str, list[float]],
    x: float,
    y: float,
    z: float,
    yaw_deg: float = 0.0,
    tilt_deg: float = 0.0,
    margin: float = 5.0,
) -> np.ndarray | None:
    """Joint degrees if (x, y, z, yaw) is reachable at this pitch inside the limits, else None."""
    for seed in seeds_for(x, y, yaw_deg):
        q, err = kin.ik(x, y, z, yaw_deg, seed, tilt_deg=tilt_deg)
        if err > 1e-3:
            continue
        ok = all(
            limits[j][0] + margin <= q[i] <= limits[j][1] - margin for i, j in enumerate(ARM_JOINTS)
        )
        if ok:
            return q
    return None


def fraction(
    kin, limits, region, z, tilt, margin, step=0.01, yaws=(0.0,)
) -> tuple[float, int, int]:
    xmin, xmax, ymin, ymax = region
    xs = np.arange(xmin, xmax + 1e-9, step)
    ys = np.arange(ymin, ymax + 1e-9, step)
    n = ok = 0
    for x in xs:
        for y in ys:
            for yaw in yaws:
                n += 1
                if reachable(kin, limits, float(x), float(y), z, yaw, tilt, margin) is not None:
                    ok += 1
    return ok / max(n, 1), ok, n


def sweep(tilts: list[float], margin: float) -> dict[float, dict[str, float]]:
    cfg = load_config()
    kin = default()
    limits = cfg["limits"]
    spawn = tuple(cfg["scene"]["spawn_region"])
    bx, by = cfg["scene"]["bowl_xy"]
    bowl_region = (bx - 0.03, bx + 0.03, by - 0.03, by + 0.03)
    results: dict[float, dict[str, float]] = {}
    print(f"spawn region {spawn}, bowl {bx, by}, joint-limit margin {margin} deg")
    print(
        f"{'tilt':>5} | {'grasp z=.015':>14} | {'grasp 4 yaws':>13} | {'hover z=.07':>12} | {'bowl z=.10':>11} | {'bowl z=.07':>11}"
    )
    for tilt in tilts:
        row = {}
        row["grasp"] = fraction(kin, limits, spawn, 0.015, tilt, margin)[0]
        row["grasp_yaws"] = fraction(
            kin, limits, spawn, 0.015, tilt, margin, 0.02, (-40.0, -20.0, 0.0, 20.0, 40.0)
        )[0]
        row["hover"] = fraction(kin, limits, spawn, 0.07, tilt, margin)[0]
        row["bowl10"] = fraction(kin, limits, bowl_region, 0.10, tilt, margin, 0.03)[0]
        row["bowl07"] = fraction(kin, limits, bowl_region, 0.07, tilt, margin, 0.03)[0]
        results[tilt] = row
        print(
            f"{tilt:5.0f} | {row['grasp'] * 100:13.0f}% | {row['grasp_yaws'] * 100:12.0f}% | "
            f"{row['hover'] * 100:11.0f}% | {row['bowl10'] * 100:10.0f}% | {row['bowl07'] * 100:10.0f}%"
        )
    return results


# ------------------------------------------------------------------------------- pose search
def _camera_cost(
    kin: Kinematics, q5: np.ndarray, target_xy, height, corners, fov_px=(640, 480)
) -> float:
    q = np.append(q5, 100.0)
    pos, rot = kin.camera_pose(q)
    axis = -rot[:, 2]
    if axis[2] > -0.5:
        return 1e3
    hit = pos + (-pos[2] / axis[2]) * axis
    cost = 40.0 * float(np.sum((hit[:2] - np.asarray(target_xy)) ** 2))
    cost += 40.0 * (pos[2] - height) ** 2
    up = rot[:, 1]
    cost += 0.02 * (1.0 - up[0] / max(math.hypot(up[0], up[1]), 1e-6))  # image up = forward
    cost += 0.5 * max(0.0, -axis[2] * 0 + (1.0 - (-axis[2])) - 0.25) ** 2  # prefer looking down
    # every corner of the region of interest must project inside the image with a margin
    f = (fov_px[1] / 2) / math.tan(math.radians(61.0) / 2)
    for cx, cy in corners:
        d = np.array([cx, cy, 0.0]) - pos
        xc, yc, zc = rot.T @ d
        if zc >= -1e-6:
            cost += 10.0
            continue
        u = fov_px[0] / 2 + f * xc / -zc
        v = fov_px[1] / 2 - f * yc / -zc
        margin = 40.0
        cost += 1e-4 * (max(0.0, margin - u) ** 2 + max(0.0, u - (fov_px[0] - margin)) ** 2)
        cost += 1e-4 * (max(0.0, margin - v) ** 2 + max(0.0, v - (fov_px[1] - margin)) ** 2)
    return cost


def search_camera_pose(kin, limits, target_xy, height, corners, margin=8.0, seed=0, iters=60000):
    rng = np.random.default_rng(seed)
    lo = np.array([limits[j][0] + margin for j in ARM_JOINTS])
    hi = np.array([limits[j][1] - margin for j in ARM_JOINTS])
    lo[0], hi[0] = -35.0, 35.0
    lo[4], hi[4] = -60.0, 120.0
    best, best_c = None, 1e9
    for _ in range(iters):
        q = rng.uniform(lo, hi)
        c = _camera_cost(kin, q, target_xy, height, corners)
        if c < best_c:
            best, best_c = q, c
    step = 8.0
    for it in range(6000):
        cand = np.clip(best + rng.normal(0, step, 5), lo, hi)
        c = _camera_cost(kin, cand, target_xy, height, corners)
        if c < best_c:
            best, best_c = cand, c
        if it % 1500 == 1499:
            step *= 0.4
    return np.append(best, 100.0), best_c


def pose_search() -> None:
    cfg = load_config()
    kin = default()
    limits = cfg["limits"]
    xmin, xmax, ymin, ymax = cfg["scene"]["spawn_region"]
    bx, by = cfg["scene"]["bowl_xy"]
    half = 0.5 * float(cfg["objects"]["bowl"]["inner_xy_m"][0])
    spawn_corners = [(xmin, ymin), (xmin, ymax), (xmax, ymin), (xmax, ymax)]
    bowl_corners = [
        (bx - half, by - half),
        (bx - half, by + half),
        (bx + half, by - half),
        (bx + half, by + half),
    ]
    for name, target, height, corners in (
        ("look", ((xmin + xmax) / 2, (ymin + ymax) / 2), 0.27, spawn_corners),
        ("check", (bx, by), 0.25, bowl_corners),
    ):
        best, cost = None, 1e9
        for seed in range(6):
            q, c = search_camera_pose(kin, limits, target, height, corners, seed=seed)
            if c < cost:
                best, cost = q, c
        pos, rot = kin.camera_pose(best)
        axis = -rot[:, 2]
        hit = pos + (-pos[2] / axis[2]) * axis
        print(
            f"{name}: {np.round(best, 1).tolist()}  cost {cost:.4f}  camera z {pos[2]:.3f}  "
            f"axis hits table at ({hit[0]:.3f}, {hit[1]:.3f})  tcp {np.round(kin.fk(best), 3).tolist()}"
        )


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawTextHelpFormatter)
    ap.add_argument("--tilt", type=float, nargs="*", default=[0.0, 10.0, 20.0, 30.0])
    ap.add_argument("--margin", type=float, default=5.0)
    ap.add_argument("--poses", action="store_true", help="search the default LOOK and CHECK poses")
    args = ap.parse_args()
    if args.poses:
        pose_search()
    else:
        sweep(args.tilt, args.margin)


if __name__ == "__main__":
    main()
