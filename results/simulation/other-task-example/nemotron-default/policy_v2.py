import math

PARAMS = {
    "look_duration": 1.5,
    "refine_hover_z": 0.06,
    "approach_z": 0.12,
    "grasp_z": 0.02,
    "lift_z": 0.18,
    "bowl_z": 0.12,
    "t_approach": 3.0,
    "t_grasp": 2.0,
    "t_lift": 2.5,
    "t_transport": 3.0,
    "t_release": 2.0,
    "t_home": 3.0,
    "grip_force": 60.0,
    "x_off": 0.0,
    "y_off": 0.0,
}


def go(s, waypoints):
    for _ in range(3):
        plan = s.plan(waypoints)
        if plan.ok:
            return s.execute(plan)
        s.log(f"plan refused: {plan.reason} step {plan.step}")
        if plan.reason == "too_fast":
            waypoints = [(x, y, z, yaw, t * 1.6, g) for (x, y, z, yaw, t, g) in waypoints]
        else:
            break
    return False


def run(s):
    s.mark("detect")
    if not s.look(PARAMS["look_duration"]):
        return "failed: look failed"
    cube = s.detect_cube()
    if cube is None:
        return "failed: cube not detected"

    refined = s.refine_cube(PARAMS["refine_hover_z"])
    if refined is None:
        return "failed: refine failed"
    rx, ry, ryaw = refined

    gx = rx + PARAMS["x_off"]
    gy = ry + PARAMS["y_off"]

    s.open_gripper(100.0, 0.4)

    s.mark("approach")
    if not go(s, [(gx, gy, PARAMS["approach_z"], ryaw, PARAMS["t_approach"], 0)]):
        return "failed: approach refused"

    s.mark("grasp")
    if not go(s, [(gx, gy, PARAMS["grasp_z"], ryaw, PARAMS["t_grasp"], 0)]):
        return "failed: grasp descend refused"
    s.close_gripper(PARAMS["grip_force"], 0.5)
    if not s.is_holding():
        return "failed: not holding cube"

    s.mark("lift")
    if not go(s, [(gx, gy, PARAMS["lift_z"], ryaw, PARAMS["t_lift"], 1)]):
        return "failed: lift refused"

    s.mark("transport")
    bx, by = s.bowl_pose()
    if not go(s, [(bx + PARAMS["x_off"], by + PARAMS["y_off"], PARAMS["bowl_z"], ryaw, PARAMS["t_transport"], 1)]):
        return "failed: transport refused"

    s.mark("release")
    if not go(s, [(bx + PARAMS["x_off"], by + PARAMS["y_off"], PARAMS["grasp_z"], ryaw, PARAMS["t_release"], 1)]):
        return "failed: release descend refused"
    s.open_gripper(100.0, 0.4)

    s.mark("home")
    s.go_home()

    if s.cube_in_bowl():
        return "done"
    return "failed: cube not in bowl"
