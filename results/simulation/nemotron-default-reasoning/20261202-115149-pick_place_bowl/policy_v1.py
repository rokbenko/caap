import math

PARAMS = {
    "hover_z": 0.08,
    "grasp_z": 0.02,
    "lift_z": 0.15,
    "release_z": 0.03,
    "t_approach": 1.0,
    "t_descend": 0.8,
    "t_lift": 0.8,
    "t_transport": 1.5,
    "t_release": 0.8,
    "t_lift_after": 0.6,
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
        waypoints = [(wx, wy, wz, wyaw, wt * 1.5, wg) for (wx, wy, wz, wyaw, wt, wg) in waypoints]
    return False


def run(s):
    recovered = [False]

    def check_status(segment):
        st = s.status()
        if not st["ok"]:
            s.log(f"status error after {segment}: {st.get('errors')}")
            if not recovered[0]:
                s.recover()
                recovered[0] = True
                return True
            return False
        return True

    s.mark("detect")
    if not s.look():
        return "failed: no cube in view from the look pose"
    hint = s.detect_cube()
    if hint is None:
        return "failed: detect_cube returned None"
    refined = s.refine_cube(PARAMS["hover_z"])
    if refined is None:
        return "failed: refine_cube lost the cube"
    x = refined[0] + PARAMS["x_off"]
    y = refined[1] + PARAMS["y_off"]
    yaw = refined[2]

    s.mark("approach")
    if not go(s, [(x, y, PARAMS["hover_z"], yaw, PARAMS["t_approach"], 0)]):
        return "failed: approach refused"
    if not check_status("approach"):
        return "failed: approach error"

    s.mark("grasp")
    if not go(s, [(x, y, PARAMS["grasp_z"], yaw, PARAMS["t_descend"], 0)]):
        return "failed: descent refused"
    if not check_status("grasp"):
        return "failed: grasp error"
    s.close_gripper(PARAMS["grip_force"])
    if not s.is_holding():
        return "failed: the gripper closed on nothing"

    s.mark("lift")
    if not go(s, [(x, y, PARAMS["lift_z"], yaw, PARAMS["t_lift"], 1)]):
        return "failed: lift refused"
    if not check_status("lift"):
        return "failed: lift error"

    s.mark("transport")
    bx, by = s.bowl_pose()
    if not go(s, [(bx, by, PARAMS["lift_z"], 0.0, PARAMS["t_transport"], 1)]):
        return "failed: transport refused"
    if not check_status("transport"):
        return "failed: transport error"

    s.mark("release")
    if not go(s, [(bx, by, PARAMS["release_z"], 0.0, PARAMS["t_release"], 1)]):
        return "failed: release descent refused"
    if not check_status("release"):
        return "failed: release error"
    s.open_gripper()
    if not go(s, [(bx, by, PARAMS["lift_z"], 0.0, PARAMS["t_lift_after"], 0)]):
        return "failed: post-release lift refused"
    if not check_status("post-release"):
        return "failed: post-release error"

    s.mark("home")
    s.go_home()
    if not check_status("home"):
        return "failed: home error"

    return "done" if s.cube_in_bowl() else "failed: the cube is not in the bowl"
