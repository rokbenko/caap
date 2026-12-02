# What the supervisor did, takeover by takeover

`caap --json sim run policy_final.py --seeds 50 --seed-start 100 --speed-scale 0.5 --supervisor auto`

The policy is `results/simulation/nemotron-reasoning-off/20261202-120222-pick_place_bowl/policy_final.py`. The supervisor is Nemotron 3.5 Super VL on Nebius Token Factory with its default reasoning. It continues the same simulated episode from where the policy left the arm. The run used the code of commit 388dbb4 and happened once. The paths in the command were shortened. Nothing else was edited, and the failed takeover is in here too. Every number is also in `summary.json`, `episodes.jsonl` and `llm.jsonl`.

**policy alone 41/50, with supervisor 49/50 (rescued 8 of 9, 35 turns, 707 s, $0.156)**

Seconds are model time plus robot time.

| placement | why the policy needed help | result | turns | seconds | USD |
|---|---|---|---|---|---|
| 103 | failed: failed: the gripper closed on nothing | rescued | 5 | 71 | 0.0213 |
| 104 | failed: failed: the gripper closed on nothing | rescued | 3 | 42 | 0.0105 |
| 113 | failed: failed: lift refused | rescued | 2 | 30 | 0.0066 |
| 116 | failed: failed: the gripper closed on nothing | rescued | 3 | 71 | 0.0166 |
| 126 | failed: failed: the gripper closed on nothing | rescued | 4 | 57 | 0.0147 |
| 137 | failed: failed: the gripper closed on nothing | rescued | 4 | 42 | 0.0140 |
| 139 | failed: failed: the gripper closed on nothing | not rescued (time limit) | 6 | 185 | 0.0328 |
| 142 | failed: failed: the gripper closed on nothing | rescued | 4 | 142 | 0.0257 |
| 148 | failed: failed: the gripper closed on nothing | rescued | 4 | 67 | 0.0135 |

## Placement 103: rescued

- Trigger: failed
- Reason: failed: the gripper closed on nothing
- Diagnosis by the supervisor: The gripper closed at the detected cube coordinates but closed on nothing, indicating a small position error between the camera detection and the actual cube location.
- 5 turns, 71.2 s (48.3 s model, 22.9 s robot), $0.0213

Turn 1 (9.0 s model, 5.5 s robot)

```python
s.open_gripper()
s.move_to(0.184, 0.045, 0.08, -25.0, 1.5)
ok = s.look()
if ok:
    cube = s.detect_cube()
    if cube is not None:
        cube = s.refine_cube(0.05)
        s.log(f"refined cube: {cube}")
```

```text
ok
log:
  [t=2.04s] move stretched from 1.00 s to 1.41 s (speed limit)
  [t=3.86s] look: cube at (0.186, 0.039) yaw -25.7
  [t=3.86s] plan refused: refused too_fast at step 0 (wrist_roll): wrist_roll would move at 78 deg/s (limit 60 = vmax 120 x speed scale 0.50); give the segment more time: step 0 needs >= 1.30 s
  [t=5.52s] refine_cube: cube at (0.186, 0.039) yaw -25.7
  [t=5.52s] refined cube: [0.18604185524716974, 0.038631790226088494, -25.688449717897257]
plan refusals this turn (reason@step): too_fast@0
robot time this turn: 5.5 s
```

Turn 2 (7.6 s model, 2.1 s robot)

```python
# Descend to the refined cube position with extra time to avoid wrist_roll too_fast refusal
ok = s.move_to(0.186, 0.039, 0.02, -25.7, 1.5)
s.log(f"move_to_grasp: {ok}")
s.close_gripper(60.0, 0.4)
held = s.is_holding()
s.log(f"holding_after_grasp: {held}")
```

```text
ok
log:
  [t=7.02s] move_to_grasp: True
  [t=7.62s] close_gripper: opening 18.9
  [t=7.62s] holding_after_grasp: True
robot time this turn: 2.1 s
```

Turn 3 (8.2 s model, 4.0 s robot)

```python
bx, by = s.bowl_pose()
s.log(f"bowl at ({bx:.3f}, {by:.3f})")

ok = s.move_to(0.186, 0.039, 0.10, -26.0, 1.5)
s.log(f"lift ok={ok}")

ok = s.move_to(bx, by, 0.10, 0.0, 1.5)
s.log(f"transport ok={ok}")

s.open_gripper(100.0, 0.3)

s.go_home()
```

```text
ok
log:
  [t=7.62s] bowl at (0.220, -0.080)
  [t=9.12s] lift ok=True
  [t=9.12s] plan refused: refused too_fast at step 0 (wrist_roll): wrist_roll would move at 87 deg/s (limit 60 = vmax 120 x speed scale 0.50); give the segment more time: step 0 needs >= 2.19 s
  [t=9.12s] transport ok=False
  [t=9.66s] move stretched from 1.00 s to 1.81 s (speed limit)
plan refusals this turn (reason@step): too_fast@0
robot time this turn: 4.0 s
```

Turn 4 (12.4 s model, 5.1 s robot)

```python
# Re-grasp the cube: hover above it with generous time for yaw change from 9 to -25.7
ok1 = s.move_to(0.186, 0.039, 0.05, -25.7, 3.0)
s.log(f"hover_over_cube: {ok1}")

# Descend to grasp height (same yaw as before, which worked)
ok2 = s.move_to(0.186, 0.039, 0.02, -25.7, 1.5)
s.log(f"descend_to_grasp: {ok2}")

# Close gripper on cube
s.close_gripper(60.0, 0.4)

# Verify grasp before lifting
held = s.is_holding()
s.log(f"holding_cube: {held}")
```

```text
ok
log:
  [t=14.58s] hover_over_cube: True
  [t=16.08s] descend_to_grasp: True
  [t=16.68s] close_gripper: opening 18.9
  [t=16.68s] holding_cube: True
robot time this turn: 5.1 s
```

Turn 5 (11.1 s model, 6.3 s robot)

```python
# Lift the held cube, keeping the grasp yaw
ok_lift = s.move_to(0.186, 0.039, 0.10, -26.0, 1.5)
s.log(f"lift_ok={ok_lift}")

# Transport to the bowl with generous time for the wrist roll from -26 to 0 deg
bx, by = s.bowl_pose()
ok_transport = s.move_to(bx, by, 0.10, 0.0, 3.0)
s.log(f"transport_ok={ok_transport}")

# Release the cube over the bowl
s.open_gripper(100.0, 0.3)

# Return to home with the gripper open
s.go_home()
```

```text
ok
log:
  [t=18.18s] lift_ok=True
  [t=21.18s] transport_ok=True
  [t=21.72s] move stretched from 1.00 s to 1.12 s (speed limit)
robot time this turn: 6.3 s
```

## Placement 104: rescued

- Trigger: failed
- Reason: failed: the gripper closed on nothing
- Diagnosis by the supervisor: The policy closed the gripper at a slightly inaccurate x/y position (within the 5 mm detection error) and did not re-localize after the miss, so it grasped empty space; it also approached too quickly, triggering too_fast refusals.
- 3 turns, 41.8 s (27.8 s model, 14.0 s robot), $0.0105

Turn 1 (13.4 s model, 4.8 s robot)

```python
s.open_gripper(width=100.0, duration=0.3)
s.look(duration=1.0)
cube = s.detect_cube()
refined = None
if cube is not None:
    refined = s.refine_cube(hover_z=0.05)
    s.log(f"refined cube: x={refined[0]:.3f} y={refined[1]:.3f} yaw={refined[2]:.1f}")
else:
    s.log("cube not detected after look")
```

```text
ok
log:
  [t=0.54s] move stretched from 1.00 s to 1.54 s (speed limit)
  [t=2.50s] look: cube at (0.228, 0.075) yaw -12.3
  [t=2.50s] plan refused: refused too_fast at step 0 (shoulder_lift): shoulder_lift would move at 99 deg/s (limit 60 = vmax 120 x speed scale 0.50); give the segment more time: step 0 needs >= 1.64 s
  [t=2.50s] plan refused: refused too_fast at step 0 (shoulder_lift): shoulder_lift would move at 71 deg/s (limit 60 = vmax 120 x speed scale 0.50); give the segment more time: step 0 needs >= 1.65 s
  [t=4.76s] refine_cube: cube at (0.228, 0.075) yaw -12.3
  [t=4.76s] refined cube: x=0.228 y=0.075 yaw=-12.3
plan refusals this turn (reason@step): too_fast@0, too_fast@0
robot time this turn: 4.8 s
```

Turn 2 (8.7 s model, 4.1 s robot)

```python
bx, by = s.bowl_pose()
s.log(f"bowl at ({bx:.3f}, {by:.3f})")

ok = s.move_to(0.228, 0.075, 0.02, -12.3, duration=2.0)
if ok:
    s.close_gripper(force_pct=60.0, duration=0.4)
    if s.is_holding():
        s.move_to(0.228, 0.075, 0.10, -12.3, duration=1.5)
    else:
        s.log("grasp missed, not holding")
else:
    s.log("descend refused")
```

```text
ok
log:
  [t=4.76s] bowl at (0.220, -0.080)
  [t=7.36s] close_gripper: opening 18.9
robot time this turn: 4.1 s
```

Turn 3 (5.6 s model, 5.1 s robot)

```python
plan = s.plan([(0.220, -0.080, 0.10, 0.0, 2.5, 1)])
if plan.ok:
    s.execute(plan)
    s.open_gripper(width=100.0, duration=0.3)
    s.go_home(duration=2.0)
else:
    s.log(f"transport refused: {plan.reason} step {plan.step} joint {plan.joint}")
```

```text
ok
robot time this turn: 5.1 s
```

## Placement 113: rescued

- Trigger: failed
- Reason: failed: lift refused
- Diagnosis by the supervisor: The policy failed at lift because the 0.8 s duration made wrist_roll and elbow_flex exceed their speed limits; the gripper is holding the cube at the grasp position (0.155, 0.030, 0.020).
- 2 turns, 30.0 s (20.3 s model, 9.7 s robot), $0.0066

Turn 1 (11.6 s model, 3.5 s robot)

```python
bx, by = s.bowl_pose()
s.log(f"bowl at ({bx:.3f}, {by:.3f})")
ok = s.move_to(0.155, 0.030, 0.10, -37.0, duration=3.5)
s.log(f"lift ok={ok}")
```

```text
ok
log:
  [t=0.00s] bowl at (0.220, -0.080)
  [t=3.50s] lift ok=True
robot time this turn: 3.5 s
```

Turn 2 (8.7 s model, 6.2 s robot)

```python
ok = s.move_to(0.220, -0.080, 0.100, 0.0, duration=3.0)
s.log(f"transport to bowl ok={ok}")
if ok:
    s.open_gripper(100.0, duration=0.5)
    s.go_home(duration=2.5)
else:
    s.log("transport refused, will adjust next turn")
```

```text
ok
log:
  [t=6.50s] transport to bowl ok=True
robot time this turn: 6.2 s
```

## Placement 116: rescued

- Trigger: failed
- Reason: failed: the gripper closed on nothing
- Diagnosis by the supervisor: The wrist roll on the approach exceeded the 60 deg/s speed limit (74 deg/s needed) and the subsequent grasp closed on nothing because the nominal grasp point missed the cube.
- 3 turns, 70.6 s (57.3 s model, 13.3 s robot), $0.0166

Turn 1 (9.3 s model, 2.4 s robot)

```python
s.open_gripper()
look_ok = s.look()
if look_ok:
    cube = s.detect_cube()
    if cube is not None:
        s.log(f"cube detected: x={cube[0]:.3f} y={cube[1]:.3f} yaw={cube[2]:.1f}")
    else:
        s.log("detect_cube returned None")
else:
    s.log("look failed")
```

```text
ok
log:
  [t=0.54s] move stretched from 1.00 s to 1.45 s (speed limit)
  [t=2.40s] look: cube at (0.167, 0.090) yaw -15.6
  [t=2.40s] cube detected: x=0.167 y=0.090 yaw=-15.6
robot time this turn: 2.4 s
```

Turn 2 (17.7 s model, 3.8 s robot)

```python
cube = s.refine_cube(hover_z=0.05)
if cube is not None:
    x, y, yaw = cube
    s.log(f"refined cube: x={x:.3f} y={y:.3f} yaw={yaw:.1f}")
    ok = s.move_to(x, y, 0.02, yaw, duration=1.5)
    if ok:
        s.close_gripper(force_pct=60.0, duration=0.4)
        holding = s.is_holding()
        s.log(f"grasp: holding={holding}")
    else:
        s.log("move_to grasp refused")
else:
    s.log("refine_cube returned None")
```

```text
ok
log:
  [t=2.40s] plan refused: refused too_fast at step 0 (elbow_flex): elbow_flex would move at 75 deg/s (limit 60 = vmax 120 x speed scale 0.50); give the segment more time: step 0 needs >= 1.25 s
  [t=4.06s] refine_cube: cube at (0.167, 0.090) yaw -15.6
  [t=4.06s] refined cube: x=0.167 y=0.090 yaw=-15.6
  [t=6.16s] close_gripper: opening 18.9
  [t=6.16s] grasp: holding=True
plan refusals this turn (reason@step): too_fast@0
robot time this turn: 3.8 s
```

Turn 3 (30.3 s model, 7.1 s robot)

```python
bx, by = s.bowl_pose()
s.log(f"bowl=({bx:.3f},{by:.3f})")
waypoints = [
    (0.167, 0.090, 0.10, -16.0, 2.5, 1),
    (bx, by, 0.10, -16.0, 5.0, 1),
]
plan = s.plan(waypoints)
if plan.ok:
    s.execute(plan)
    s.open_gripper(width=100.0, duration=0.3)
    s.go_home(duration=1.5)
else:
    s.log(f"refused {plan.reason} step {plan.step} joint {plan.joint}")
```

```text
ok
log:
  [t=6.16s] bowl=(0.220,-0.080)
robot time this turn: 7.1 s
```

## Placement 126: rescued

- Trigger: failed
- Reason: failed: the gripper closed on nothing
- Diagnosis by the supervisor: The policy closed the gripper at the uncorrected detection point and missed the cube by a few millimetres, then gave up instead of re-detecting and adjusting.
- 4 turns, 57.3 s (44.9 s model, 12.3 s robot), $0.0147

Turn 1 (6.4 s model, 2.5 s robot)

```python
s.open_gripper()
if s.look():
    cube = s.detect_cube()
    if cube is not None:
        s.log(f"cube detected at x={cube[0]:.3f} y={cube[1]:.3f} yaw={cube[2]:.1f}")
    else:
        s.log("detect_cube returned None")
else:
    s.log("look did not find cube")
```

```text
ok
log:
  [t=0.54s] move stretched from 1.00 s to 1.53 s (speed limit)
  [t=2.48s] look: cube at (0.153, 0.090) yaw 22.2
  [t=2.48s] cube detected at x=0.153 y=0.090 yaw=22.2
robot time this turn: 2.5 s
```

Turn 2 (16.6 s model, 3.6 s robot)

```python
if s.move_to(0.153, 0.090, 0.05, 22.2, 2.0):
    s.move_to(0.153, 0.090, 0.02, 22.2, 1.0)
    s.close_gripper()
bowl = s.bowl_pose()
holding = s.is_holding()
```

```text
ok
log:
  [t=6.08s] close_gripper: opening 18.9
robot time this turn: 3.6 s
```

Turn 3 (12.0 s model, 0.0 s robot)

```python
bx, by = s.bowl_pose()
plan = s.plan([
    (0.153, 0.090, 0.10, 22.2, 1.5, 1),
    (bx, by, 0.10, 0.0, 2.5, 1),
])
if plan.ok and s.execute(plan):
    s.open_gripper()
    s.go_home()
else:
    s.log("lift/transport plan refused or failed")
```

```text
ok
log:
  [t=6.08s] plan refused: refused too_fast at step 1 (shoulder_pan): shoulder_pan would move at 133 deg/s (limit 60 = vmax 120 x speed scale 0.50); give the segment more time: step 1 needs >= 2.21 s
  [t=6.08s] lift/transport plan refused or failed
plan refusals this turn (reason@step): too_fast@1
robot time this turn: 0.0 s
```

Turn 4 (9.9 s model, 6.3 s robot)

```python
bx, by = s.bowl_pose()
plan = s.plan([
    (0.153, 0.090, 0.10, 22.2, 1.5, 1),
    (bx, by, 0.10, 0.0, 4.5, 1),
])
if plan.ok and s.execute(plan):
    s.open_gripper()
    s.go_home()
else:
    s.log("lift/transport plan refused or failed")
```

```text
ok
log:
  [t=11.12s] move stretched from 1.00 s to 1.12 s (speed limit)
robot time this turn: 6.3 s
```

## Placement 137: rescued

- Trigger: failed
- Reason: failed: the gripper closed on nothing
- Diagnosis by the supervisor: The gripper closed on nothing at the detected cube position, leaving the arm at grasp height with an empty closed gripper, so the grasp point was offset from the actual cube.
- 4 turns, 42.4 s (28.2 s model, 14.3 s robot), $0.0140

Turn 1 (7.1 s model, 2.6 s robot)

```python
s.open_gripper()
ok = s.look()
cube = s.detect_cube() if ok else None
s.log(f"re-detected cube: {cube}")
```

```text
ok
log:
  [t=0.54s] move stretched from 1.00 s to 1.70 s (speed limit)
  [t=2.64s] look: cube at (0.237, 0.045) yaw -27.3
  [t=2.64s] re-detected cube: [0.2371972940236999, 0.0448222664667309, -27.3437796439797]
robot time this turn: 2.6 s
```

Turn 2 (10.8 s model, 4.9 s robot)

```python
cube = s.refine_cube(0.05)
if cube is not None:
    x, y, yaw = cube
    s.log(f"refined cube: ({x:.3f}, {y:.3f}) yaw {yaw:.1f}")
    plan = s.plan([(x, y, 0.02, yaw, 2.0, 0)])
    if plan.ok:
        s.execute(plan)
        s.close_gripper(60.0, 0.4)
        holding = s.is_holding()
        s.log(f"is_holding: {holding}")
    else:
        s.log(f"descent refused: {plan.reason} step {plan.step} joint {plan.joint}")
bx, by = s.bowl_pose()
s.log(f"bowl pose: ({bx:.3f}, {by:.3f})")
```

```text
ok
log:
  [t=2.64s] plan refused: refused too_fast at step 0 (shoulder_lift): shoulder_lift would move at 99 deg/s (limit 60 = vmax 120 x speed scale 0.50); give the segment more time: step 0 needs >= 1.65 s
  [t=2.64s] plan refused: refused too_fast at step 0 (shoulder_lift): shoulder_lift would move at 71 deg/s (limit 60 = vmax 120 x speed scale 0.50); give the segment more time: step 0 needs >= 1.65 s
  [t=4.90s] refine_cube: cube at (0.237, 0.045) yaw -27.3
  [t=4.90s] refined cube: (0.237, 0.045) yaw -27.3
  [t=7.50s] close_gripper: opening 18.9
  [t=7.50s] is_holding: True
  [t=7.50s] bowl pose: (0.220, -0.080)
plan refusals this turn (reason@step): too_fast@0, too_fast@0
robot time this turn: 4.9 s
```

Turn 3 (6.2 s model, 2.0 s robot)

```python
plan_lift = s.plan([(0.237, 0.045, 0.10, -27.3, 2.0, 1)])
if plan_lift.ok:
    s.execute(plan_lift)
    plan_transport = s.plan([(0.220, -0.080, 0.10, 0.0, 2.0, 1)])
    if plan_transport.ok:
        s.execute(plan_transport)
        s.open_gripper()
        s.go_home()
    else:
        s.log(f"transport refused: {plan_transport.reason} step {plan_transport.step} joint {plan_transport.joint}")
else:
    s.log(f"lift refused: {plan_lift.reason} step {plan_lift.step} joint {plan_lift.joint}")
```

```text
ok
log:
  [t=9.50s] plan refused: refused too_fast at step 0 (wrist_roll): wrist_roll would move at 64 deg/s (limit 60 = vmax 120 x speed scale 0.50); give the segment more time: step 0 needs >= 2.14 s
  [t=9.50s] transport refused: too_fast step 0 joint wrist_roll
plan refusals this turn (reason@step): too_fast@0
robot time this turn: 2.0 s
```

Turn 4 (4.0 s model, 4.8 s robot)

```python
plan_transport = s.plan([(0.220, -0.080, 0.10, 0.0, 3.0, 1)])
if plan_transport.ok:
    s.execute(plan_transport)
    s.open_gripper()
    s.go_home()
else:
    s.log(f"transport refused: {plan_transport.reason} step {plan_transport.step} joint {plan_transport.joint}")
```

```text
ok
log:
  [t=13.04s] move stretched from 1.00 s to 1.12 s (speed limit)
robot time this turn: 4.8 s
```

## Placement 139: not rescued, time limit

- Trigger: failed
- Reason: failed: the gripper closed on nothing
- Diagnosis by the supervisor: The gripper closed on nothing at the detected cube location (0.180, 0.070, z=0.02), so the grasp point was slightly off the cube; the arm is still there with the gripper shut on empty space.
- 6 turns, 184.9 s (163.8 s model, 21.2 s robot), $0.0328

Turn 1 (9.5 s model, 4.0 s robot)

```python
s.open_gripper()
if s.look():
    cube = s.detect_cube()
    if cube is not None:
        refined = s.refine_cube(0.05)
        s.log(f"cube={cube} refined={refined}")
```

```text
ok
log:
  [t=0.54s] move stretched from 1.00 s to 1.44 s (speed limit)
  [t=2.38s] look: cube at (0.190, 0.075) yaw -39.0
  [t=2.38s] plan refused: refused too_fast at step 0 (elbow_flex): elbow_flex would move at 68 deg/s (limit 60 = vmax 120 x speed scale 0.50); give the segment more time: step 0 needs >= 1.13 s
  [t=4.04s] refine_cube: cube at (0.190, 0.075) yaw -39.0
  [t=4.04s] cube=[0.18998733127239087, 0.07477156978711769, -38.968819285874005] refined=[0.18998733127239087, 0.07477156978711769, -38.968819285874005]
plan refusals this turn (reason@step): too_fast@0
robot time this turn: 4.0 s
```

Turn 2 (13.2 s model, 2.1 s robot)

```python
bx, by = s.bowl_pose()
s.log(f"bowl=({bx:.3f},{by:.3f})")
plan = s.plan([(0.190, 0.075, 0.02, -39.0, 1.5, 0)])
if plan.ok:
    s.execute(plan)
    s.close_gripper(60.0, 0.4)
    s.log(f"holding={s.is_holding()}")
else:
    s.log(f"descent refused: {plan.reason} step {plan.step} joint {plan.joint}")
```

```text
ok
log:
  [t=4.04s] bowl=(0.220,-0.080)
  [t=6.14s] close_gripper: opening 1.1
  [t=6.14s] holding=False
robot time this turn: 2.1 s
```

Turn 3 (14.6 s model, 2.9 s robot)

```python
s.move_to(0.190, 0.075, 0.05, -39.0, 1.5)
if s.look():
    cube = s.detect_cube()
    if cube is not None:
        x, y, yaw = cube
        plan = s.plan([(x, y, 0.025, yaw, 1.2, 0)])
        if plan.ok:
            s.execute(plan)
            s.close_gripper(60.0, 0.4)
```

```text
ok
log:
  [t=9.04s] look: cube at (0.184, 0.071) yaw -36.9
  [t=9.04s] plan refused: refused too_fast at step 0 (elbow_flex): elbow_flex would move at 76 deg/s (limit 60 = vmax 120 x speed scale 0.50); give the segment more time: step 0 needs >= 1.52 s
plan refusals this turn (reason@step): too_fast@0
robot time this turn: 2.9 s
```

Turn 4 (9.5 s model, 7.2 s robot)

```python
if s.look():
    refined = s.refine_cube(0.05)
    if refined is not None:
        x, y, yaw = refined
        s.log(f"cube at ({x:.3f}, {y:.3f}) yaw {yaw:.1f}")
        if s.move_to(x, y, 0.05, yaw, 2.0):
            plan = s.plan([(x, y, 0.02, yaw, 1.5, 0)])
            if plan.ok:
                s.execute(plan)
                s.close_gripper(60.0, 0.4)
            else:
                s.log(f"descent refused: {plan.reason} step {plan.step} joint {plan.joint}")
        else:
            s.log("hover move failed")
    else:
        s.log("refine_cube returned None")
else:
    s.log("look failed")
```

```text
ok
log:
  [t=10.44s] look: cube at (0.185, 0.072) yaw -40.3
  [t=10.44s] plan refused: refused too_fast at step 0 (elbow_flex): elbow_flex would move at 70 deg/s (limit 60 = vmax 120 x speed scale 0.50); give the segment more time: step 0 needs >= 1.17 s
  [t=12.10s] refine_cube: cube at (0.185, 0.072) yaw -40.3
  [t=12.10s] cube at (0.185, 0.072) yaw -40.3
  [t=16.20s] close_gripper: opening 1.1
plan refusals this turn (reason@step): too_fast@0
robot time this turn: 7.2 s
```

Turn 5 (65.1 s model, 5.0 s robot)

```python
s.open_gripper()
if s.look():
    cube = s.detect_cube()
    if cube is not None:
        x, y, yaw = cube
        plan = s.plan([(x, y, 0.02, yaw, 2.0, 0)])
        if plan.ok:
            s.execute(plan)
            s.close_gripper(60.0, 0.4)
```

```text
ok
log:
  [t=16.74s] move stretched from 1.00 s to 1.44 s (speed limit)
  [t=18.58s] look: cube at (0.189, 0.068) yaw -40.4
  [t=21.18s] close_gripper: opening 18.9
robot time this turn: 5.0 s
```

Turn 6 (51.9 s model, 0.0 s robot)

```python
bx, by = s.bowl_pose()
ok = s.move_to(0.188, 0.068, 0.10, -40.0, 2.0)
s.log(f"lift ok={ok} holding={s.is_holding()} bowl=({bx:.3f},{by:.3f})")
```

```text
not run: the time limit was reached
```

## Placement 142: rescued

- Trigger: failed
- Reason: failed: the gripper closed on nothing
- Diagnosis by the supervisor: The policy closed the gripper at the detected cube position but missed the cube (likely ~5 mm detection error), closing on empty space with the gripper still at grasp height.
- 4 turns, 141.9 s (124.5 s model, 17.5 s robot), $0.0257

Turn 1 (36.3 s model, 4.3 s robot)

```python
s.open_gripper()
s.look()
cube = s.detect_cube()
bowl = s.bowl_pose()
if cube is not None:
    x, y, yaw = cube
    bx, by = bowl
    p = s.plan([(x, y, 0.05, yaw, 1.5, 0)])
    if p.ok:
        s.execute(p)
    else:
        s.log(f"approach refused: {p.reason} step {p.step} joint {p.joint}")
else:
    s.log("cube not detected after look")
```

```text
ok
log:
  [t=0.54s] move stretched from 1.00 s to 1.81 s (speed limit)
  [t=2.76s] look: cube at (0.157, 0.033) yaw -36.4
robot time this turn: 4.3 s
```

Turn 2 (64.2 s model, 3.5 s robot)

```python
cube = s.refine_cube(hover_z=0.05)
moved = False
if cube is not None:
    x, y, yaw = cube
    # Previous grasp closed on nothing: cube sits to the right of the TCP in the image.
    # With +y = robot left, image right is robot -y, so shift the TCP toward the cube.
    p = s.plan([(x, y - 0.010, 0.02, yaw, 1.6, 0)])
    if p.ok:
        moved = s.execute(p)
    else:
        s.log(f"grasp plan refused: {p.reason} step {p.step} joint {p.joint}")
if moved:
    s.close_gripper(60.0)
s.log(f"grasp offset y-0.01 holding={s.is_holding()}")
```

```text
ok
log:
  [t=5.52s] refine_cube: cube at (0.157, 0.033) yaw -36.4
  [t=7.72s] close_gripper: opening 18.9
  [t=7.72s] grasp offset y-0.01 holding=True
robot time this turn: 3.5 s
```

Turn 3 (11.6 s model, 0.0 s robot)

```python
ok = s.move_to(0.156, 0.023, 0.10, -36.0, 1.5)
s.log(f"lift ok={ok}")
bowl = s.bowl_pose()
if ok:
    ok2 = s.move_to(bowl[0], bowl[1], 0.10, 0.0, 1.5)
    s.log(f"transport ok={ok2}")
    if ok2:
        s.open_gripper()
        s.go_home()
        done = s.cube_in_bowl()
        s.log(f"cube_in_bowl={done}")
```

```text
ok
log:
  [t=7.72s] plan refused: refused too_fast at step 0 (wrist_roll): wrist_roll would move at 118 deg/s (limit 60 = vmax 120 x speed scale 0.50); give the segment more time: step 0 needs >= 2.96 s
  [t=7.72s] lift ok=False
plan refusals this turn (reason@step): too_fast@0
robot time this turn: 0.0 s
```

Turn 4 (12.4 s model, 9.8 s robot)

```python
bowl = s.bowl_pose()
ok1 = s.move_to(0.156, 0.023, 0.10, -36.0, 4.0)
if ok1:
    ok2 = s.move_to(bowl[0], bowl[1], 0.10, 0.0, 4.0)
    if ok2:
        s.open_gripper()
        s.go_home()
```

```text
ok
log:
  [t=16.26s] move stretched from 1.00 s to 1.12 s (speed limit)
robot time this turn: 9.8 s
```

## Placement 148: rescued

- Trigger: failed
- Reason: failed: the gripper closed on nothing
- Diagnosis by the supervisor: The policy closed the gripper at the detected cube position but missed due to the ~5 mm detection error, closing on empty space instead of the cube.
- 4 turns, 66.6 s (54.9 s model, 11.7 s robot), $0.0135

Turn 1 (12.0 s model, 4.1 s robot)

```python
s.open_gripper()
s.look()
cube = s.detect_cube()
if cube is not None:
    refined = s.refine_cube(0.05)
    s.log(f"cube refined at {refined}")
else:
    s.log("cube not detected")
```

```text
ok
log:
  [t=0.54s] move stretched from 1.00 s to 1.52 s (speed limit)
  [t=2.48s] look: cube at (0.212, 0.064) yaw -5.4
  [t=2.48s] plan refused: refused too_fast at step 0 (shoulder_lift): shoulder_lift would move at 80 deg/s (limit 60 = vmax 120 x speed scale 0.50); give the segment more time: step 0 needs >= 1.34 s
  [t=4.14s] refine_cube: cube at (0.212, 0.064) yaw -5.4
  [t=4.14s] cube refined at [0.21199037640529406, 0.06392510235408302, -5.3743721912847064]
plan refusals this turn (reason@step): too_fast@0
robot time this turn: 4.1 s
```

Turn 2 (18.4 s model, 2.1 s robot)

```python
# Descend to grasp height at the refined cube position, then close and check hold
waypoints = [(0.212, 0.064, 0.02, -5.4, 1.5, 0)]
plan = s.plan(waypoints)
if plan.ok:
    s.execute(plan)
    s.close_gripper()
    s.log(f"holding after close: {s.is_holding()}")
else:
    s.log(f"descent refused: {plan.reason} step {plan.step} joint {plan.joint}")
```

```text
ok
log:
  [t=6.24s] close_gripper: opening 18.9
  [t=6.24s] holding after close: True
robot time this turn: 2.1 s
```

Turn 3 (17.7 s model, 1.2 s robot)

```python
# Lift the held cube, carry it over the bowl, release, and return home.
bx, by = s.bowl_pose()
if s.move_to(0.212, 0.064, 0.10, -5.4, 1.2):
    if s.move_to(bx, by, 0.10, 0.0, 1.5):
        s.open_gripper()
        s.go_home()
```

```text
ok
log:
  [t=7.44s] plan refused: refused too_fast at step 0 (wrist_roll): wrist_roll would move at 69 deg/s (limit 60 = vmax 120 x speed scale 0.50); give the segment more time: step 0 needs >= 1.72 s
plan refusals this turn (reason@step): too_fast@0
robot time this turn: 1.2 s
```

Turn 4 (6.7 s model, 4.3 s robot)

```python
bx, by = s.bowl_pose()
s.log(f"bowl at ({bx:.3f}, {by:.3f})")
waypoints = [(bx, by, 0.10, 0.0, 2.5, 1)]
plan = s.plan(waypoints)
if plan.ok:
    s.execute(plan)
    s.open_gripper()
    s.go_home()
else:
    s.log(f"transport refused: {plan.reason} step {plan.step} joint {plan.joint}")
```

```text
ok
log:
  [t=7.44s] bowl at (0.220, -0.080)
  [t=10.48s] move stretched from 1.00 s to 1.12 s (speed limit)
robot time this turn: 4.3 s
```
