import math

PARAMS = {
    "hover_z": 0.07,
    "grasp_z": 0.014,
    "lift_z": 0.13,
    "release_z": 0.10,
    "t_approach": 1.2,
    "t_descend": 0.9,
    "t_lift": 0.8,
    "t_transport": 1.6,
    "t_look": 1.0,
    "grip_force": 60.0,
    "open_width": 100.0,
    "x_off": 0.0,
    "y_off": 0.0,
    "time_stretch": 1.4,
    "attempts": 2,
}


def go(s, waypoints):
    """plan(), repair a refusal by giving more time (max twice), then fall back to move_to."""
    for _ in range(3):
        plan = s.plan(waypoints)
        if plan.ok:
            return s.execute(plan)
        s.log(f"plan refused: {plan.reason} step {plan.step} joint {plan.joint}")
        if plan.reason == "too_fast":
            waypoints = [(x, y, z, yaw, t * PARAMS["time_stretch"], g)
                         for (x, y, z, yaw, t, g) in waypoints]
    x, y, z, yaw, t, g = waypoints[-1]
    return s.move_to(x, y, z, yaw, t)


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
        s.open_gripper(PARAMS["open_width"])
        cube = s.refine_cube(PARAMS["hover_z"])
        if cube is None:
            return "failed: refine_cube lost the cube"
        x = cube[0] + PARAMS["x_off"]
        y = cube[1] + PARAMS["y_off"]
        yaw = cube[2]
        s.mark("grasp")
        if not go(s, [(x, y, PARAMS["grasp_z"], yaw, PARAMS["t_descend"], 0)]):
            return "failed: descent refused"
        s.close_gripper(PARAMS["grip_force"])
        if s.is_holding():
            got = True
            break
        s.log("grasp missed, retrying")
        s.open_gripper(PARAMS["open_width"])
        go(s, [(x, y, PARAMS["hover_z"], yaw, PARAMS["t_lift"], 0)])
    if not got:
        return "failed: the gripper closed on nothing"
    s.mark("lift")
    if not go(s, [(x, y, PARAMS["lift_z"], yaw, PARAMS["t_lift"], 1)]):
        return "failed: lift refused"
    st = s.status()
    if not st["ok"]:
        s.recover()
        return "failed: servo error after lift"
    s.mark("transport")
    bx, by = s.bowl_pose()
    if not go(s, [(bx, by, PARAMS["release_z"], 0.0, PARAMS["t_transport"], 1)]):
        return "failed: transport refused"
    s.mark("release")
    s.open_gripper(PARAMS["open_width"])
    s.mark("home")
    s.go_home()
    if s.cube_in_bowl():
        return "done"
    return "failed: the cube is not in the bowl"
