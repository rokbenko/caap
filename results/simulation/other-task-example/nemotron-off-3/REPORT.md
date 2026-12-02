# CaaP report: pick_place_bowl

generated 2026-12-02T12:31:17+01:00 · run `results/simulation/other-task-example/nemotron-off-3`

Task: Pick up the cube and put it in the bowl.

## Result

| metric | value |
| --- | --- |
| Policy | `runs/20261202-122204-pick_place_bowl/policy_final.py` |
| Simulation | 9/10 |
| Real arm | - |
| Time per episode (median, motion only) | 16.8 s |
| First correct version | 16.8 s |
| Physical floor at vmax | - |
| LLM calls at run time | 0 |
| Cost per episode at run time | $0 |

## One-time synthesis cost

| metric | value |
| --- | --- |
| Wall-clock | 1.7 min |
| Iterations (versions written) | 5 |
| Simulation batches | 5 |
| Real trials | 0 |
| LLM calls | 5 |
| Tokens in / out | 25.6k / 6.4k |
| Dollars | $0.013 |

### Versions

| version | phase | sim | real | median | refusals | $ | what changed | kept |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| v1 | correctness | 0/10 | - | - | joint_limit @ step 0 ×10 | $0.002 | look() then detect_cube() to get the cube pose, then refine_cube() for a precise grasp target; approach the cube from above at a safe hover height, then descend to grasp; close the gripper, verify with is_holding(), lift the cube straight up; move to the bowl centre, lower the cube into the bowl, open the gripper; return to HOME and confirm cube_in_bowl() before returning "done" | yes |
| v2 | correctness | 0/10 | - | - | joint_limit @ step 0 ×20 | $0.002 | Removed the initial move to current TCP hover that hit joint_limit@0; now go straight from HOME to above the cube; Added a fallback: if refine_cube() returns None, use the raw detect_cube() result as the grasp target; Kept the rest of the sequence: descend, grasp, lift, transport to bowl, release, retract, go_home, verify cube_in_bowl() | yes |
| v3 | correctness | 9/10 | - | 16.8 s | too_fast @ step 0 ×32 | $0.003 | Added a pre-grasp safety check: if the gripper is not open, open it before moving; Reduced hover_z to 0.10 m to keep the arm in a safer joint configuration; Increased t_approach to 2.5 s to give the planner more time and avoid joint_limit refusals; Added a status check after the approach move; if an error is reported, call recover() once and continue | yes |
| v4 | correctness | 9/10 | - | 17.7 s | too_fast @ step 0 ×30 | $0.003 | Increased t_approach to 3.0 s and t_transport to 2.0 s to eliminate too_fast refusals; Added a fallback: if the grasp fails, lift back to hover, re-open the gripper, and try descending to grasp once more; Kept the rest of the sequence unchanged: descend, grasp, lift, transport to bowl, release, retract, go_home, verify cube_in_bowl() | yes |
| v5 | correctness | 9/10 | - | 19.5 s | too_fast @ step 0 ×31 | $0.003 | Increased t_approach to 4.0 s and t_transport to 3.0 s to eliminate too_fast refusals; Added a second grasp retry (3 total attempts) with lift and re-open between attempts; Kept the rest of the sequence unchanged: descend, grasp, lift, transport to bowl, release, retract, go_home, verify cube_in_bowl() | yes |

## Models

| key | id | provider | weights | role | $ in / 1M | $ out / 1M |
| --- | --- | --- | --- | --- | --- | --- |
| nemotron_super_vl_nebius:none | nemotron_super_vl_nebius:none |  | closed | coder | - | - |

## Assets

- Run directory: `results/simulation/other-task-example/nemotron-off-3`
- Events: `results/simulation/other-task-example/nemotron-off-3/events.jsonl`

## Notes

- no live-agent baseline found: comparison A is omitted (run `caap baseline agent`)
- Seconds are medians over successful episodes; tokens and dollars per episode are means over every attempt.
- Break-even = synthesis cost / (agent cost per episode - policy cost per episode), rounded up to a whole episode, undefined when the policy saves nothing.
- Projections reuse the agent's measured token counts at list prices from config/models.yaml and are not measurements.
