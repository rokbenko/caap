# CaaP report: pick_place_bowl

generated 2026-12-02T12:31:13+01:00 · run `results/simulation/other-task-example/nemotron-default`

Task: Pick up the cube and put it in the bowl.

## Result

| metric | value |
| --- | --- |
| Policy | - |
| Simulation | 0/10 |
| Real arm | - |
| Time per episode (median, motion only) | - |
| First correct version | - |
| Physical floor at vmax | - |
| LLM calls at run time | 0 |
| Cost per episode at run time | $0 |

## One-time synthesis cost

| metric | value |
| --- | --- |
| Wall-clock | 6.6 min |
| Iterations (versions written) | 12 |
| Simulation batches | 12 |
| Real trials | 0 |
| LLM calls | 11 |
| Tokens in / out | 48.7k / 46.5k |
| Dollars | $0.056 |

### Versions

| version | phase | sim | real | median | refusals | $ | what changed | kept |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| v1 | correctness | 0/10 | - | - | too_fast @ step 0 ×14, joint_limit @ step 0 ×9 | $0.011 | Look at the work area and detect the cube, then refine the grasp position using refine_cube(); Open the gripper, approach the cube at a safe height, descend to grasp depth, and close the gripper; Verify the grasp with is_holding(), then lift the cube to a safe transport height; Move to the bowl center, descend to release height, and open the gripper; Return to HOME and verify the cube is in the bowl with cube_in_bowl() | yes |
| v2 | correctness | 0/10 | - | - | too_fast @ step 0 ×14, joint_limit @ step 0 ×9 | $0.003 | Increased all motion durations to avoid too_fast refusals; Kept the same segment structure but made timing more conservative; Added a small safety margin by starting approach from refine hover and giving each move more time | yes |
| v3 | correctness | 0/10 | - | - | too_fast @ step 0 ×14, joint_limit @ step 0 ×30 | $0.007 | Added yaw normalization to [-45, 45] to avoid wrist joint limits from extreme grasp angles; Added a safe_z intermediate waypoint before descending to approach, reducing joint strain; Increased all durations further (3.5s+ for moves, 2.5s+ for grasp/release); Enhanced go() repair logic: for joint_limit, adjust yaw by 45° and slightly increase time; Split transport into two steps: lift to safe height, then move over bowl, then descend | yes |
| v4 | correctness | 0/10 | - | - | too_fast @ step 0 ×14, joint_limit @ step 0 ×30 | $0.006 | Added s.go_home() after refine_cube to reset to a known safe pose before planning, eliminating joint_limit@0 on the first waypoint; Increased all durations further (4.0s+ for moves, 3.0s+ for grasp/release); Simplified joint_limit repair to just normalize yaw and increase time; Kept the two-step descent (safe_z then approach_z) for safety | yes |
| v5 | correctness | 0/10 | - | - | too_fast @ step 0 ×14, joint_limit @ step 0 ×27 | $0.007 | Removed the s.go_home() call before approach; the arm is already at the refine_cube hover pose, so starting from there avoids the HOME→cube joint limit; Split the approach into two smaller moves: horizontal reposition at hover height, then vertical descent—this avoids large combined position+yaw changes that trigger joint limits; Increased all durations further (5.0s+ for moves, 3.5s+ for grasp/release); Kept yaw normalization to [-45, 45] for wrist safety | yes |
| v6 | correctness | 0/10 | - | - | too_fast @ step 0 ×14, joint_limit @ step 0 ×27 | $0.007 | Split the lift into two smaller vertical steps (grasp→mid→lift) to avoid joint limits on the path interpolation; Use yaw=0 for all post-grasp movements (lift, transport, release) to keep the wrist in a safe, central configuration; Increased all durations further (6.0s+ for moves, 4.0s+ for grasp/release); Added status check after close_gripper to confirm grasp before lifting | yes |
| v7 | correctness | 0/10 | - | - | too_fast @ step 0 ×14, joint_limit @ step 0 ×27 | $0.004 | Separated vertical lift from yaw change: lift vertically keeping grasp_yaw first, then reorient to yaw=0 at safe height; Increased all durations significantly (8.0s+ for moves, 5.0s+ for grasp/release); Added s.status() check after close_gripper and s.recover() on error; Kept x_off/y_off at 0.0 for now since grasp is confirmed working | yes |
| v8 | correctness | 0/10 | - | - | too_fast @ step 0 ×15, joint_limit @ step 0 ×18 | $0.004 | Broke the lift into 4 small vertical increments instead of one big move to avoid joint limits at the grasp pose; Increased all durations substantially (10s for moves, 6s for grasp/release, 3s per lift step); Kept yaw constant during the entire lift, only reorienting to 0° at safe height; Added status check after close_gripper with recover on error | yes |
| v9 | correctness | 0/10 | - | - | too_fast @ step 0 ×14, joint_limit @ step 0 ×9 | $0 | start from the seed policy | yes |
| v10 | correctness | 0/10 | - | - | too_fast @ step 0 ×14, joint_limit @ step 0 ×9 | $0.003 | PARAMS edit 1 | yes |
| v11 | correctness | 0/10 | - | - | too_fast @ step 0 ×14, joint_limit @ step 0 ×9 | $0.002 | PARAMS edit 2 | yes |
| v12 | correctness | 0/10 | - | - | too_fast @ step 0 ×14, joint_limit @ step 0 ×9 | $0.003 | PARAMS edit 3 | yes |

## Models

| key | id | provider | weights | role | $ in / 1M | $ out / 1M |
| --- | --- | --- | --- | --- | --- | --- |
| nemotron_super_vl_nebius | nvidia/Nemotron-3.5-Super-VL | nebius | open | coder | $0.30 | $0.90 |

## Assets

- Run directory: `results/simulation/other-task-example/nemotron-default`
- Events: `results/simulation/other-task-example/nemotron-default/events.jsonl`

## Notes

- no live-agent baseline found: comparison A is omitted (run `caap baseline agent`)
- Seconds are medians over successful episodes; tokens and dollars per episode are means over every attempt.
- Break-even = synthesis cost / (agent cost per episode - policy cost per episode), rounded up to a whole episode, undefined when the policy saves nothing.
- Projections reuse the agent's measured token counts at list prices from config/models.yaml and are not measurements.
