import math

PARAMS = {
    "hover_z": 0.05,
    "grasp_z": 0.015,
    "lift_z": 0.10,
    "t_approach": 1.5,
    "t_grasp": 1.0,
    "t_lift": 1.0,
    "t_transport": 1.5,
    "t_release": 1.0,
    "t_home": 1.5,
    "grip_force": 60.0,
    "x_off": 0.0,
    "y_off": 0.0,
}


def plan_and_execute(s, waypoints, label):
    """Plan, repair a refusal once by adding time, then execute."""
    for _ in range(2):
        plan = s.plan(waypoints)
        if plan.ok:
            return s.execute(plan)
        s.log(f"plan refused for {label}: {plan.reason} step {plan.step}")
        waypoints = [(x, y, z, yaw, t * 1.5, g) for (x, y, z, yaw, t, g) in waypoints]
    return False


def run(s):
    s.mark("detect")
    if not s.look():
        return "failed: look found nothing"
    cube = s.detect_cube()
    if cube is None:
        return "failed: cube not detected"
    cx, cy, cyaw = cube

    refined = s.refine_cube(hover_z=PARAMS["hover_z"])
    if refined is None:
        return "failed: refine failed"
    gx, gy, gyaw = refined
    gx += PARAMS["x_off"]
    gy += PARAMS["y_off"]

    tx, ty, tz, tyaw = s.tcp()

    s.mark("approach")
    if not plan_and_execute(s, [
        (gx, gy, PARAMS["hover_z"], gyaw, PARAMS["t_approach"], 0),
        (gx, gy, PARAMS["grasp_z"], gyaw, PARAMS["t_grasp"], 0),
    ], "approach"):
        return "failed: approach refused"

    s.mark("grasp")
    close_result = s.close_gripper(force_pct=PARAMS["grip_force"], duration=0.4)
    if not s.is_holding():
        return "failed: grasp did not hold"

    s.mark("lift")
    if not plan_and_execute(s, [
        (gx, gy, PARAMS["lift_z"], gyaw, PARAMS["t_lift"], 1),
    ], "lift"):
        return "failed: lift refused"

    s.mark("transport")
    bx, by = s.bowl_pose()
    if not plan_and_execute(s, [
        (bx + PARAMS["x_off"], by + PARAMS["y_off"], PARAMS["lift_z"], gyaw, PARAMS["t_transport"], 1),
        (bx + PARAMS["x_off"], by + PARAMS["y_off"], PARAMS["grasp_z"], gyaw, PARAMS["t_release"], 1),
    ], "transport"):
        return "failed: transport refused"

    s.mark("release")
    s.open_gripper(width=100.0, duration=0.3)

    s.mark("home")
    s.go_home()

    if not s.cube_in_bowl():
        return "failed: cube not in bowl"

    return "done"
