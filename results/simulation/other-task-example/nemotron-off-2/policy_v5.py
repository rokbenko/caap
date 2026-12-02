import math

PARAMS = {
    "hover_z": 0.10,        # m, height above cube for approach
    "grasp_z": 0.02,        # m, gripper tip height at grasp
    "lift_z": 0.08,         # m, height after picking up cube (reduced to avoid joint_limit)
    "bowl_z": 0.10,         # m, height above bowl for release (reduced)
    "release_z": 0.03,      # m, height to release cube into bowl (reduced)
    "t_approach": 3.5,      # s (increased to address too_fast@0)
    "t_grasp": 2.5,         # s (increased for gripper close time)
    "t_lift": 2.0,          # s
    "t_transport": 3.5,     # s (increased to address too_fast)
    "t_release": 1.5,       # s
    "t_home": 2.5,          # s
    "grip_force": 95.0,     # % force to close gripper (increased for secure grasp)
    "x_off": 0.0,           # m, x correction for grasp
    "y_off": 0.0,           # m, y correction for grasp
}


def go(s, waypoints):
    """Plan, repair a refusal once by adding time, then execute."""
    for _ in range(2):
        plan = s.plan(waypoints)
        if plan.ok:
            return s.execute(plan)
        s.log(f"plan refused: {plan.reason} step {plan.step}")
        waypoints = [(x, y, z, yaw, t * 1.5, g) for (x, y, z, yaw, t, g) in waypoints]
    return False


def run(s):
    s.mark("detect")
    if not s.look(1.0):
        return "failed: look failed"
    cube = s.detect_cube()
    if cube is None:
        return "failed: cube not found"
    cx, cy, cyaw = cube

    refined = s.refine_cube(hover_z=PARAMS["hover_z"])
    if refined is None:
        return "failed: refine failed"
    rx, ry, ryaw = refined
    gx = rx + PARAMS["x_off"]
    gy = ry + PARAMS["y_off"]

    s.mark("approach")
    if not go(s, [(gx, gy, PARAMS["hover_z"], ryaw, PARAMS["t_approach"], 0)]):
        return "failed: approach refused"

    s.mark("grasp")
    if not go(s, [(gx, gy, PARAMS["grasp_z"], ryaw, PARAMS["t_grasp"], 0)]):
        return "failed: grasp descend refused"
    s.close_gripper(force_pct=PARAMS["grip_force"], duration=0.4)
    if not s.is_holding():
        return "failed: grasp did not hold cube"

    s.mark("lift")
    if not go(s, [(gx, gy, PARAMS["lift_z"], ryaw, PARAMS["t_lift"], 1)]):
        return "failed: lift refused"

    s.mark("transport")
    bx, by = s.bowl_pose()
    if not go(s, [(bx, by, PARAMS["bowl_z"], ryaw, PARAMS["t_transport"], 1)]):
        return "failed: transport refused"

    s.mark("release")
    if not go(s, [(bx, by, PARAMS["release_z"], ryaw, PARAMS["t_release"], 1)]):
        return "failed: release descend refused"
    s.open_gripper(width=100.0, duration=0.3)

    s.mark("home")
    s.go_home()
    st = s.status()
    if not st["ok"]:
        s.recover()
        s.go_home()

    if not s.cube_in_bowl():
        return "failed: cube not in bowl"
    return "done"
