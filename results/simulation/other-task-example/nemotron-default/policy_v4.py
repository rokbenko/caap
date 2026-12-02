import math

PARAMS = {
    "look_duration": 1.5,
    "refine_hover_z": 0.06,
    "safe_z": 0.20,
    "approach_z": 0.10,
    "grasp_z": 0.02,
    "lift_z": 0.18,
    "bowl_z": 0.12,
    "t_move": 4.0,
    "t_grasp": 3.0,
    "t_lift": 3.5,
    "t_transport": 4.0,
    "t_release": 3.0,
    "t_home": 4.0,
    "grip_force": 60.0,
    "x_off": 0.0,
    "y_off": 0.0,
}


def normalize_yaw(yaw_deg):
    yaw = yaw_deg % 90.0
    if yaw > 45.0:
        yaw -= 90.0
    return yaw


def go(s, waypoints):
    for _ in range(3):
        plan = s.plan(waypoints)
        if plan.ok:
            return s.execute(plan)
        s.log(f"plan refused: {plan.reason} step {plan.step}")
        if plan.reason == "too_fast":
            waypoints = [(x, y, z, yaw, t * 1.8, g) for (x, y, z, yaw, t, g) in waypoints]
        elif plan.reason == "joint_limit":
            idx = plan.step
            if idx < len(waypoints):
                x, y, z, yaw, t, g = waypoints[idx]
                waypoints[idx] = (x, y, z, normalize_yaw(yaw), t * 1.4, g)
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
    grasp_yaw = normalize_yaw(ryaw)

    s.open_gripper(100.0, 0.4)

    # Reset to HOME for a known-safe starting configuration
    s.go_home(PARAMS["t_home"])

    s.mark("approach")
    if not go(s, [(gx, gy, PARAMS["safe_z"], grasp_yaw, PARAMS["t_move"], 0)]):
        return "failed: safe approach refused"
    if not go(s, [(gx, gy, PARAMS["approach_z"], grasp_yaw, PARAMS["t_move"], 0)]):
        return "failed: approach refused"

    s.mark("grasp")
    if not go(s, [(gx, gy, PARAMS["grasp_z"], grasp_yaw, PARAMS["t_grasp"], 0)]):
        return "failed: grasp descend refused"
    s.close_gripper(PARAMS["grip_force"], 0.5)
    if not s.is_holding():
        return "failed: not holding cube"

    s.mark("lift")
    if not go(s, [(gx, gy, PARAMS["lift_z"], grasp_yaw, PARAMS["t_lift"], 1)]):
        return "failed: lift refused"

    s.mark("transport")
    bx, by = s.bowl_pose()
    if not go(s, [(bx + PARAMS["x_off"], by + PARAMS["y_off"], PARAMS["lift_z"], grasp_yaw, PARAMS["t_transport"], 1)]):
        return "failed: transport to safe height refused"
    if not go(s, [(bx + PARAMS["x_off"], by + PARAMS["y_off"], PARAMS["bowl_z"], grasp_yaw, PARAMS["t_transport"], 1)]):
        return "failed: transport to bowl refused"

    s.mark("release")
    if not go(s, [(bx + PARAMS["x_off"], by + PARAMS["y_off"], PARAMS["grasp_z"], grasp_yaw, PARAMS["t_release"], 1)]):
        return "failed: release descend refused"
    s.open_gripper(100.0, 0.4)

    s.mark("home")
    s.go_home()

    if s.cube_in_bowl():
        return "done"
    return "failed: cube not in bowl"
