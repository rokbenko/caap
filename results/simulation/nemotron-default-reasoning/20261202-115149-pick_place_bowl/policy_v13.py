import math

PARAMS = {
    "hover_z": 0.05,
    "grasp_z": 0.015,
    "lift_z": 0.12,
    "release_z": 0.02,
    "t_look": 1.0,
    "t_descend": 1.5,
    "t_lift": 1.0,
    "t_transport": 2.0,
    "t_release": 1.0,
    "t_home": 2.0,
    "grip_force": 60.0,
    "x_off": 0.0,
    "y_off": 0.0,
}


def normalize_yaw(yaw_deg):
    yaw_deg = yaw_deg % 90.0
    if yaw_deg > 45.0:
        yaw_deg -= 90.0
    return yaw_deg


def go(s, waypoints):
    for _ in range(3):
        plan = s.plan(waypoints)
        if plan.ok:
            return s.execute(plan)
        s.log(f"plan refused: {plan.reason} step {plan.step}")
        repaired = []
        for i, (wx, wy, wz, wyaw, wt, wg) in enumerate(waypoints):
            if i == plan.step:
                if plan.reason == "too_fast":
                    wt *= 1.5
                elif plan.reason == "joint_limit":
                    wz += 0.05
                    wyaw = 0.0
                elif plan.reason in ("unreachable", "workspace"):
                    wz += 0.05
            repaired.append((wx, wy, wz, wyaw, wt, wg))
        waypoints = repaired
    return False


def run(s):
    s.mark("detect")
    if not s.look(PARAMS["t_look"]):
        return "failed: no cube in view from the look pose"
    refined = s.refine_cube(PARAMS["hover_z"])
    if refined is None:
        return "failed: refine_cube lost the cube"
    x = refined[0] + PARAMS["x_off"]
    y = refined[1] + PARAMS["y_off"]
    yaw = normalize_yaw(refined[2])

    s.mark("approach")
    s.open_gripper()

    s.mark("grasp")
    if not go(s, [(x, y, PARAMS["grasp_z"], yaw, PARAMS["t_descend"], 0)]):
        return "failed: descent refused"
    s.close_gripper(PARAMS["grip_force"])
    if not s.is_holding():
        return "failed: the gripper closed on nothing"

    s.mark("lift")
    if not go(s, [(x, y, PARAMS["lift_z"], yaw, PARAMS["t_lift"], 1)]):
        return "failed: lift refused"

    s.mark("transport")
    bx, by = s.bowl_pose()
    if not go(s, [(bx, by, PARAMS["lift_z"], yaw, PARAMS["t_transport"], 1)]):
        return "failed: transport refused"

    s.mark("release")
    if not go(s, [(bx, by, PARAMS["release_z"], yaw, PARAMS["t_release"], 0)]):
        return "failed: release descent refused"
    s.open_gripper()

    s.mark("home")
    s.go_home(PARAMS["t_home"])

    return "done" if s.cube_in_bowl() else "failed: the cube is not in the bowl"
