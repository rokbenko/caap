import math

PARAMS = {
    "hover_z": 0.10,        # m, safe height above the table for approach/lift
    "grasp_z": 0.02,        # m, gripper tip height when grasping the cube
    "place_z": 0.05,        # m, height to release the cube into the bowl
    "t_approach": 4.0,      # s, move to hover above the cube
    "t_descend": 0.8,       # s, descend to grasp height
    "t_lift": 0.8,          # s, lift back to hover height
    "t_transport": 3.0,     # s, move from cube to bowl
    "t_place": 0.8,         # s, lower into the bowl
    "t_home": 1.5,          # s, return to HOME
    "grip_force": 60.0,     # %, closing force for grasping the cube
    "x_off": 0.0,           # m, x correction from refine feedback
    "y_off": 0.0,           # m, y correction from refine feedback
}


def go(s, waypoints):
    """Plan, repair a refusal at most twice by giving every step more time, then execute."""
    for _ in range(3):
        plan = s.plan(waypoints)
        if plan.ok:
            return s.execute(plan)
        s.log(f"plan refused: {plan.reason} step {plan.step}")
        if plan.reason == "too_fast":
            waypoints = [(x, y, z, yaw, t * 1.5, g) for (x, y, z, yaw, t, g) in waypoints]
        else:
            return False
    return False


def run(s):
    """Pick up the cube and put it in the bowl, then return to HOME."""
    s.mark("detect")
    if not s.look(1.0):
        return "failed: look failed"
    det = s.detect_cube()
    if det is None:
        return "failed: cube not detected"
    cx, cy, cyaw = det

    s.mark("detect")
    ref = s.refine_cube(hover_z=PARAMS["hover_z"])
    if ref is not None:
        rx, ry, ryaw = ref
    else:
        rx, ry, ryaw = cx, cy, cyaw
    gx = rx + PARAMS["x_off"]
    gy = ry + PARAMS["y_off"]

    # Make sure the gripper is open before approaching
    if s.gripper() < 50.0:
        s.open_gripper(width=100.0, duration=0.3)

    s.mark("approach")
    if not go(s, [(gx, gy, PARAMS["hover_z"], ryaw, PARAMS["t_approach"], 0)]):
        st = s.status()
        if not st.get("ok", True):
            s.recover()
        return "failed: move above cube refused"

    s.mark("grasp")
    grasped = False
    for _ in range(3):
        if not go(s, [(gx, gy, PARAMS["grasp_z"], ryaw, PARAMS["t_descend"], 0)]):
            return "failed: descend refused"
        s.open_gripper(width=100.0, duration=0.3)
        s.close_gripper(force_pct=PARAMS["grip_force"], duration=0.4)
        if s.is_holding():
            grasped = True
            break
        # Grasp failed: lift back to hover, re-open, and retry
        if not go(s, [(gx, gy, PARAMS["hover_z"], ryaw, PARAMS["t_lift"], 0)]):
            return "failed: lift after missed grasp refused"
        s.open_gripper(width=100.0, duration=0.3)
    if not grasped:
        return "failed: grasp failed"

    s.mark("lift")
    if not go(s, [(gx, gy, PARAMS["hover_z"], ryaw, PARAMS["t_lift"], 1)]):
        return "failed: lift refused"

    s.mark("transport")
    bx, by = s.bowl_pose()
    if not go(s, [(bx + PARAMS["x_off"], by + PARAMS["y_off"], PARAMS["hover_z"], ryaw, PARAMS["t_transport"], 1)]):
        return "failed: transport refused"

    s.mark("release")
    if not go(s, [(bx + PARAMS["x_off"], by + PARAMS["y_off"], PARAMS["place_z"], ryaw, PARAMS["t_place"], 1)]):
        return "failed: place refused"
    s.open_gripper(width=100.0, duration=0.3)
    if not go(s, [(bx + PARAMS["x_off"], by + PARAMS["y_off"], PARAMS["hover_z"], ryaw, PARAMS["t_place"], 0)]):
        return "failed: retract refused"

    s.mark("home")
    s.go_home()

    if not s.cube_in_bowl():
        return "failed: cube not in bowl"
    return "done"
