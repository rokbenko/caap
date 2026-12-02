import math

PARAMS = {
    "hover_z": 0.04,
    "grasp_z": 0.014,
    "lift_z": 0.08,
    "lift_z_fallbacks": [0.065, 0.10],
    "release_z": 0.09,
    "t_descend": 0.5,
    "t_lift": 0.5,
    "t_transport": 1.1,
    "t_look": 0.6,
    "t_home": 0.8,
    "grip_force": 60.0,
    "open_width": 60.0,
    "open_time": 0.2,
    "close_time": 0.3,
    "x_off": 0.0,
    "y_off": 0.0,
    "time_stretch": 1.25,
    "attempts": 2,
}


def go(s, waypoints):
    """plan(), repair a refusal at most twice, then fall back to move_to."""
    for _ in range(3):
        plan = s.plan(waypoints)
        if plan.ok:
            return s.execute(plan)
        s.log(f"plan refused: {plan.reason} step {plan.step} joint {plan.joint}")
        if plan.reason == "too_fast":
            waypoints = [(x, y, z, yaw, t * PARAMS["time_stretch"], g)
                         for (x, y, z, yaw, t, g) in waypoints]
        elif plan.reason == "joint_limit":
            waypoints = [(x, y, max(0.05, z - 0.015), yaw, t, g)
                         for (x, y, z, yaw, t, g) in waypoints]
    x, y, z, yaw, t, g = waypoints[-1]
    return s.move_to(x, y, z, yaw, t)


def lift_go(s, x, y, yaw, bx, by):
    """Lift and carry to the bowl in one plan, opening on the final approach."""
    zs = [PARAMS["lift_z"]] + list(PARAMS["lift_z_fallbacks"])
    for zl in zs:
        wps = [
            (x, y, zl, yaw, PARAMS["t_lift"], 1),
            (bx, by, PARAMS["release_z"], 0.0,
             PARAMS["t_lift"] + PARAMS["t_transport"], 0),
        ]
        for _ in range(3):
            plan = s.plan(wps)
            if plan.ok:
                return s.execute(plan)
            s.log(f"lift refused at z={zl}: {plan.reason} step {plan.step} joint {plan.joint}")
            if plan.reason == "too_fast":
                wps = [(a, b, c, d, t * PARAMS["time_stretch"], g)
                       for (a, b, c, d, t, g) in wps]
            else:
                break
    return False


def run(s):
    got = False
    x = 0.0
    y = 0.0
    yaw = 0.0
    for _ in range(int(PARAMS["attempts"])):
        s.mark("detect")
        if not s.look(PARAMS["t_look"]):
            return "failed: no cube in view from the look pose"
        s.detect_cube()
        s.mark("approach")
        s.open_gripper(PARAMS["open_width"], PARAMS["open_time"])
        cube = s.refine_cube(PARAMS["hover_z"])
        if cube is None:
            return "failed: refine_cube lost the cube"
        x = cube[0] + PARAMS["x_off"]
        y = cube[1] + PARAMS["y_off"]
        yaw = cube[2]
        s.mark("grasp")
        if not go(s, [(x, y, PARAMS["grasp_z"], yaw, PARAMS["t_descend"], 0)]):
            return "failed: descent refused"
        s.close_gripper(PARAMS["grip_force"], PARAMS["close_time"])
        if s.is_holding():
            got = True
            break
        s.log("grasp missed, retrying")
        s.open_gripper(PARAMS["open_width"], PARAMS["open_time"])
        go(s, [(x, y, PARAMS["hover_z"], yaw, PARAMS["t_lift"], 0)])
    if not got:
        return "failed: the gripper closed on nothing"
    bx, by = s.bowl_pose()
    s.mark("lift")
    if not lift_go(s, x, y, yaw, bx, by):
        return "failed: lift refused"
    st = s.status()
    if not st["ok"]:
        s.recover()
        return "failed: servo error after lift"
    s.mark("release")
    if s.gripper() < 40.0:
        s.open_gripper(PARAMS["open_width"], PARAMS["open_time"])
    s.mark("home")
    s.go_home(PARAMS["t_home"])
    if s.cube_in_bowl():
        return "done"
    return "failed: the cube is not in the bowl"
