# CaaP report: pick_place_bowl

generated 2026-12-02T12:31:15+01:00 · run `results/simulation/other-task-example/nemotron-off-2`

Task: Pick up the cube and put it in the bowl.

## Result

| metric | value |
| --- | --- |
| Policy | `runs/20261202-122010-pick_place_bowl/policy_final.py` |
| Simulation | 9/10 |
| Real arm | - |
| Time per episode (median, motion only) | 19.1 s |
| First correct version | 19.1 s |
| Physical floor at vmax | - |
| LLM calls at run time | 0 |
| Cost per episode at run time | $0 |

## One-time synthesis cost

| metric | value |
| --- | --- |
| Wall-clock | 1.9 min |
| Iterations (versions written) | 5 |
| Simulation batches | 5 |
| Real trials | 0 |
| LLM calls | 6 |
| Tokens in / out | 30.5k / 6.5k |
| Dollars | $0.015 |

### Versions

| version | phase | sim | real | median | refusals | $ | what changed | kept |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| v1 | correctness | 0/10 | - | - | too_fast @ step 0 ×7 | $0.002 | look() to find the cube, then refine_cube() for a precise grasp target; approach above the cube, descend to grasp height, close the gripper; lift the cube, move to the bowl centre, release the cube; return to HOME and verify the cube is in the bowl with cube_in_bowl(); plan each segment once, repair a refusal once by adding time, then fall back to move_to | yes |
| v2 | correctness | 0/10 | - | - | joint_limit @ step 0 ×18, too_fast @ step 0 ×7 | $0.002 | Fixed go() signature to take only (s, waypoints) and use label from waypoints context; Increased all movement durations to avoid too_fast refusals; Added status check after motions and recover on error; Kept the same reliable pick-and-place sequence | yes |
| v3 | correctness | 9/10 | - | 19.1 s | too_fast @ step 0 ×7 | $0.003 | Reduced lift_z from 0.15 to 0.08 m to avoid joint_limit on the lift waypoint; Reduced bowl_z from 0.15 to 0.10 m and release_z from 0.04 to 0.03 m for safer bowl approach; Increased all durations further to prevent too_fast refusals; Added status check after go_home and recover on error before cube_in_bowl check | yes |
| v4 | correctness | 9/10 | - | 19.6 s | too_fast @ step 0 ×7 | $0.005 | Fixed typo: s.dectect_cube → s.detect_cube; Increased grip_force from 60 to 80 to ensure a secure grasp (gripper@grasp=1.1 means it closed on nothing); Increased t_grasp from 1.5 to 2.0 s to allow the gripper more time to close before lifting; Kept reduced heights (lift_z=0.08, bowl_z=0.10, release_z=0.03) to avoid joint_limit | yes |
| v5 | correctness | 9/10 | - | 21.1 s | too_fast @ step 0 ×7 | $0.003 | Increased grip_force from 80 to 95 to ensure a secure grasp (gripper@grasp=1.1 means it closed on nothing); Increased t_grasp from 2.0 to 2.5 s to allow more time for gripper close before lift; Increased t_approach from 3.0 to 3.5 s to address too_fast@0 refusals; Increased t_transport from 3.0 to 3.5 s to address too_fast refusals | yes |

## Models

| key | id | provider | weights | role | $ in / 1M | $ out / 1M |
| --- | --- | --- | --- | --- | --- | --- |
| nemotron_super_vl_nebius:none | nemotron_super_vl_nebius:none |  | closed | coder | - | - |

## Assets

- Run directory: `results/simulation/other-task-example/nemotron-off-2`
- Events: `results/simulation/other-task-example/nemotron-off-2/events.jsonl`

## Notes

- no live-agent baseline found: comparison A is omitted (run `caap baseline agent`)
- Seconds are medians over successful episodes; tokens and dollars per episode are means over every attempt.
- Break-even = synthesis cost / (agent cost per episode - policy cost per episode), rounded up to a whole episode, undefined when the policy saves nothing.
- Projections reuse the agent's measured token counts at list prices from config/models.yaml and are not measurements.
