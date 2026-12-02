import math

PARAMS = {
    "hover_z": 0.05,
    "grasp_z": 0.02,
    "lift_z": 0.10,
    "t_approach": 1.2,
    "t_descend": 0.8,
    "t_lift": 0.8,
    "t_transport": 1.2,
    "grip_force": 60.0,
    "x_off": 0.0,
    "y_off": 0.0,
}


def plan_and_execute(s, waypoints):
    for _ in range(3):
        plan = s.plan(waypoints)
        if plan.ok:
            return s.execute(plan)
        s.log(f"plan refused: {plan.reason} step {plan.step} joint {plan.joint}")
        if plan.reason == "too_fast":
            waypoints = [(w[0], w[1], w[2], w[3], w[4] * 1.4, w[5]) for w in waypoints]
        else:
            return False
    return False


def run(s):
    s.mark("detect")
    if not s.look():
        return "failed: no cube in view from the look pose"
    cube = s.detect_cube()
    if cube is None:
        return "failed: detect_cube returned None"
    cube = s.refine_cube(PARAMS["hover_z"])
    if cube is None:
        return "failed: refine_cube lost the cube"

    x = cube[0] + PARAMS["x_off"]
    y = cube[1] + PARAMS["y_off"]
    yaw = cube[2]

    s.mark("approach")
    if not s.move_to(x, y, PARAMS["hover_z"], yaw, PARAMS["t_approach"]):
        return "failed: approach refused"

    s.mark("grasp")
    if not plan_and_execute(s, [(x, y, PARAMS["grasp_z"], yaw, PARAMS["t_descend"], 0)]):
        return "failed: descent refused"
    s.close_gripper(PARAMS["grip_force"])
    if not s.is_holding():
        return "failed: the gripper closed on nothing"

    s.mark("lift")
    if not plan_and_execute(s, [(x, y, PARAMS["lift_z"], yaw, PARAMS["t_lift"], 1)]):
        return "failed: lift refused"

    s.mark("transport")
    bx, by = s.bowl_pose()
    if not plan_and_execute(s, [(bx, by, PARAMS["lift_z"], 0.0, PARAMS["t_transport"], 1)]):
        return "failed: transport refused"

    s.mark("release")
    s.open_gripper()

    s.mark("home")
    s.go_home()

    return "done" if s.cube_in_bowl() else "failed: the cube is not in the bowl"
