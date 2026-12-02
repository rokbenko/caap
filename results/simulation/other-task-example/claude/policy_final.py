import math

PARAMS = {
    "hover_z": 0.08,      # m, tip height at refine hover
    "grasp_z": 0.014,     # m, tip height when grasping the cube
    "lift_z": 0.08,       # m, tip height right after grasp (reachable near the base)
    "carry_z": 0.11,      # m, tip height while carrying over bowl walls
    "release_z": 0.085,   # m, tip height at release over bowl
    "z_step": 0.02,       # m, lowering per joint_limit repair
    "z_min": 0.05,        # m, floor for repaired z
    "x_off": 0.0,         # grasp corrections
    "y_off": 0.0,
    "bowl_x_off": 0.0,
    "bowl_y_off": 0.0,
    "t_look": 1.5,
    "t_approach": 2.4,
    "t_descend": 1.2,
    "t_lift": 1.0,
    "t_transport": 2.4,
    "t_lower": 0.7,
    "t_home": 2.0,
    "open_width": 100.0,
    "grip_force": 60.0,
    "min_hold_open": 5.0,
    "attempts": 2,
}


def go(s, waypoints):
    """plan(), repair refusals (max twice): too_fast -> more time, joint_limit -> lower z; then move_to."""
    P = PARAMS
    for _ in range(3):
        plan = s.plan(waypoints)
        if plan.ok:
            return s.execute(plan)
        s.log(f"plan refused: {plan.reason} step={plan.step} joint={plan.joint}")
        if plan.reason == "too_fast":
            waypoints = [(x, y, z, yaw, t * 1.4, g) for (x, y, z, yaw, t, g) in waypoints]
        elif plan.reason == "joint_limit":
            waypoints = [(x, y, max(P["z_min"], z - P["z_step"]), yaw, t * 1.2, g)
                         for (x, y, z, yaw, t, g) in waypoints]
        else:
            break
    x, y, z, yaw, t, g = waypoints[-1]
    return s.move_to(x, y, z, yaw, t)


def check(s, what):
    st = s.status()
    if not st["ok"]:
        s.log(f"status error after {what}: {st['errors']}")
        s.recover()
        return False
    return True


def try_pick(s):
    """Look, refine, approach, grasp. Returns (ok, info)."""
    P = PARAMS
    s.mark("detect")
    found = False
    for _ in range(3):
        if s.look(P["t_look"]):
            found = True
            break
    if not found:
        return False, "cube not found"
    det = s.detect_cube()
    if det is None:
        return False, "no detection"
    s.mark("approach")
    ref = s.refine_cube(P["hover_z"])
    if ref is None:
        return False, "refine failed"
    cx, cy, cyaw = ref
    cx += P["x_off"]
    cy += P["y_off"]
    s.open_gripper(P["open_width"])
    if not go(s, [(cx, cy, P["hover_z"], cyaw, P["t_approach"], 0)]):
        return False, "approach refused"
    s.mark("grasp")
    if not go(s, [(cx, cy, P["grasp_z"], cyaw, P["t_descend"], 0)]):
        return False, "descend refused"
    opening = s.close_gripper(P["grip_force"])
    s.log(f"closed opening={opening}")
    if opening < P["min_hold_open"] or not s.is_holding():
        s.open_gripper(P["open_width"])
        go(s, [(cx, cy, P["hover_z"], cyaw, P["t_lift"], 0)])
        return False, "missed cube"
    return True, (cx, cy, cyaw)


def run(s):
    P = PARAMS
    held = False
    info = None
    for _ in range(P["attempts"]):
        ok, info = try_pick(s)
        if ok:
            held = True
            break
        s.log(f"pick attempt failed: {info}")
    if not held:
        s.mark("home")
        s.go_home(P["t_home"])
        return f"failed: {info}"

    cx, cy, cyaw = info
    s.mark("lift")
    if not go(s, [(cx, cy, P["lift_z"], cyaw, P["t_lift"], 1)]):
        s.mark("home")
        s.go_home(P["t_home"])
        return "failed: lift refused"
    check(s, "lift")

    s.mark("transport")
    bx, by = s.bowl_pose()
    bx += P["bowl_x_off"]
    by += P["bowl_y_off"]
    if not go(s, [(bx, by, P["carry_z"], cyaw, P["t_transport"], 1),
                  (bx, by, P["release_z"], cyaw, P["t_transport"] + P["t_lower"], 1)]):
        s.mark("home")
        s.go_home(P["t_home"])
        return "failed: transport refused"
    check(s, "transport")

    s.mark("release")
    s.open_gripper(P["open_width"])
    go(s, [(bx, by, P["carry_z"], cyaw, P["t_lift"], 0)])

    s.mark("home")
    s.go_home(P["t_home"])
    if s.cube_in_bowl():
        return "done"
    return "failed: cube not in bowl"
