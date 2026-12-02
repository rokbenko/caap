"""Seed policy for pick_place_bowl: a hand-written baseline that uses only the Skills API.

Look at the work area, hover over the detected cube, descend, grasp and verify (look again and
retry once if the grasp missed), lift, carry the cube over the bowl, lower a little, release,
retreat, check the bowl and go home. It is also what the stub LLM returns, so every number lives
in PARAMS (metres, degrees, seconds)."""

import math

PARAMS = {
    "look_s": 1.2,  # time to reach the LOOK pose
    "hover_z": 0.07,  # gripper tip height above the cube before the descent
    "hover_s": 2.0,
    "x_off": 0.0,  # grasp offsets added to the detected cube position (sim-to-real fixes)
    "y_off": 0.0,
    "grasp_z": 0.016,  # tip height at the grasp: the centre of a 3 cm cube
    "descend_s": 1.5,  # gentler on the real table
    "close_s": 1.2,  # the real gripper needs about a second to shut: 0.4 s lifted while it was still closing
    "grip_force": 60.0,
    "lift_z": 0.08,  # tip height while carrying (the cube bottom clears the 4 cm bowl wall)
    "lift_s": 1.4,
    "transport_s": 2.3,
    "release_z": 0.07,  # tip height above the bowl at release: the cube falls about 5 cm
    "lower_s": 0.8,
    "open_width": 100.0,
    "open_s": 0.3,
    "retreat_z": 0.10,
    "retreat_s": 0.9,
    "home_s": 1.5,
    "retries": 2,  # extra grasp attempts after a miss (each re-detects from the LOOK pose)
}


def move(s, x, y, z, yaw, t, grip):
    """One timed waypoint: plan it, repair a too_fast refusal by giving it more time, run it."""
    plan = s.plan([(x, y, z, yaw, t, grip)])
    for factor in (1.5, 2.2):
        if plan.ok or plan.reason != "too_fast":
            break
        plan = s.plan([(x, y, z, yaw, t * factor, grip)])
    if not plan.ok:
        s.log(f"giving up: {plan}")
        return False
    return s.execute(plan)


def run(s):
    p = PARAMS
    held = False
    x = y = yaw = 0.0
    for attempt in range(1 + int(p["retries"])):
        if attempt == 0:
            s.mark("detect")
        if not s.look(p["look_s"]):
            return "failed: cube not found"
        cube = s.detect_cube()
        if cube is None:
            return "failed: cube lost"
        x = cube[0] + p["x_off"]
        y = cube[1] + p["y_off"]
        yaw = cube[2]

        if attempt == 0:
            s.mark("approach")
        if not move(s, x, y, p["hover_z"], yaw, p["hover_s"], 0):
            return "failed: approach refused"

        if attempt == 0:
            s.mark("grasp")
        if not move(s, x, y, p["grasp_z"], yaw, p["descend_s"], 0):
            return "failed: descent refused"
        opening = s.close_gripper(p["grip_force"], p["close_s"])
        if s.is_holding():
            held = True
            break
        s.log(f"grasp {attempt + 1} missed (opening {opening:.1f}); opening and looking again")
        s.open_gripper(p["open_width"], p["open_s"])
        move(s, x, y, p["hover_z"], yaw, 0.8, 0)
    if not held:
        return "failed: could not grasp the cube"

    s.mark("lift")
    if not move(s, x, y, p["lift_z"], yaw, p["lift_s"], 1):
        return "failed: lift refused"

    s.mark("transport")
    bx, by = s.bowl_pose()
    s.log(f"carrying the cube {math.hypot(bx - x, by - y):.3f} m to the bowl")
    if not move(s, bx, by, p["lift_z"], yaw, p["transport_s"], 1):
        return "failed: transport refused"
    if not move(s, bx, by, p["release_z"], yaw, p["lower_s"], 1):
        return "failed: lowering refused"

    s.mark("release")
    s.open_gripper(p["open_width"], p["open_s"])
    move(s, bx, by, p["retreat_z"], yaw, p["retreat_s"], 0)

    s.mark("home")
    in_bowl = s.cube_in_bowl()
    s.go_home(p["home_s"])
    if in_bowl:
        return "done"
    return "failed: the cube is not in the bowl"
